#!/usr/bin/env python3
"""Cluster-wide probe: Kubernetes, alerts, updates, exposure, Inference Club.

Runs on the Mac. Read-only. Prints one JSON doc. Talks to the API with local
kubectl when that works and otherwise through `ssh a3 sudo k3s kubectl`
(macOS Local Network privacy sometimes blocks kubectl with "no route to
host" while ssh is fine). Prometheus/Scrutiny/Gatus are read through the API
server's service proxy, so no port-forwards and no extra credentials.
"""
import base64
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse

NOW = time.time()
REPO = subprocess.run("git rev-parse --show-toplevel", shell=True, capture_output=True,
                      text=True, cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
FORGEJO = "https://forgejo.lan/api/v1"
# Running inside a pod (Hermes): kubectl uses the service account, Services by DNS.
IN_CLUSTER = os.path.exists("/var/run/secrets/kubernetes.io/serviceaccount/token") and bool(os.environ.get("KUBERNETES_SERVICE_HOST"))
FORGEJO_REPO = "brian/home-lab"


def run(cmd, timeout=60, shell=False):
    try:
        p = subprocess.run(cmd, shell=shell, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return p.returncode, p.stdout
    except Exception:
        return -1, ""


_MODE = None


def kc(*args, timeout=90):
    """kubectl with fallback to the control-plane node over ssh."""
    global _MODE
    if _MODE is None:
        if IN_CLUSTER:
            _MODE = "local"  # in-cluster kubectl breaks on --request-timeout; just use it
        else:
            code, _ = run(["kubectl", "get", "--raw", "/version", "--request-timeout=6s"], 12)
            _MODE = "local" if code == 0 else "ssh"
    if _MODE == "local":
        code, out = run(["kubectl", *args], timeout)
    else:
        remote = "sudo k3s kubectl " + " ".join(shlex.quote(a) for a in args)
        code, out = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "a3", remote], timeout)
    return out if code == 0 else ""


_FAILED = []  # kubectl calls that returned nothing usable, even after a retry


def kj(*args, timeout=120):
    # One retry: a busy API server (SQLite control plane) drops a list call now
    # and then, and an empty list reads downstream as "there are none" - on
    # 2026-12-20 that produced a false "No backup CronJobs found".
    for attempt in (1, 2):
        out = kc(*args, "-o", "json", timeout=timeout)
        try:
            return json.loads(out)
        except Exception:
            if attempt == 1:
                time.sleep(3)
    _FAILED.append(" ".join(args))
    return {"items": []}


def svc_proxy(ns, svc, port, path):
    if IN_CLUSTER:
        # Pods reach Services directly; Hermes's RBAC has no services/proxy.
        code, out = run(["curl", "-s", "-m", "20", f"http://{svc}.{ns}.svc.cluster.local:{port}{path}"], 25)
        try:
            return json.loads(out)
        except Exception:
            return None
    out = kc("get", "--raw", f"/api/v1/namespaces/{ns}/services/{svc}:{port}/proxy{path}")
    try:
        return json.loads(out)
    except Exception:
        return None


def prom(query):
    d = svc_proxy("monitoring", "prometheus", 9090,
                  "/api/v1/query?query=" + urllib.parse.quote(query, safe=""))
    try:
        return d["data"]["result"]
    except Exception:
        return []


def prom_map(query, label):
    return {r["metric"].get(label, ""): float(r["value"][1]) for r in prom(query)}


def age_days(ts):
    try:
        t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        return round((NOW - t) / 86400, 1)
    except Exception:
        return None


# ── nodes, pods, workloads ─────────────────────────────────────────────────
def kube():
    nodes = []
    for n in kj("get", "nodes")["items"]:
        cond = {c["type"]: c["status"] for c in n["status"]["conditions"]}
        info = n["status"]["nodeInfo"]
        nodes.append({
            "name": n["metadata"]["name"], "ready": cond.get("Ready") == "True",
            "pressure": [k for k in ("MemoryPressure", "DiskPressure", "PIDPressure") if cond.get(k) == "True"],
            "kubelet": info["kubeletVersion"], "kernel": info["kernelVersion"],
            "roles": [k.split("/")[1] for k in n["metadata"]["labels"] if k.startswith("node-role.kubernetes.io/")],
            "unschedulable": n["spec"].get("unschedulable", False),
            "taints": [t["key"] for t in n["spec"].get("taints", [])],
            "alloc_cpu": n["status"]["allocatable"].get("cpu"),
            "alloc_mem": n["status"]["allocatable"].get("memory"),
            "gpus": n["status"]["allocatable"].get("nvidia.com/gpu", "0"),
        })
    pods = kj("get", "pods", "-A")["items"]
    bad, per_node, sec = [], {}, {"privileged": [], "host_network": [], "host_pid": [],
                                    "latest_tag": set(), "no_limits": 0, "containers": 0,
                                    "root_capable": 0, "hostpath_pods": 0}
    for p in pods:
        ns, name = p["metadata"]["namespace"], p["metadata"]["name"]
        phase = p["status"].get("phase")
        node = p["spec"].get("nodeName", "")
        per_node[node] = per_node.get(node, 0) + (phase == "Running")
        waiting = [cs.get("state", {}).get("waiting", {}).get("reason") for cs in
                   p["status"].get("containerStatuses", [])]
        restarts = sum(cs.get("restartCount", 0) for cs in p["status"].get("containerStatuses", []))
        owner = (p["metadata"].get("ownerReferences") or [{}])[0].get("kind", "")
        if phase not in ("Running", "Succeeded") or any(waiting):
            if not (phase == "Failed" and owner == "Job"):
                bad.append({"ns": ns, "pod": name, "phase": phase, "node": node,
                            "reason": next((w for w in waiting if w), p["status"].get("reason", "")),
                            "restarts": restarts, "age_d": age_days(p["metadata"]["creationTimestamp"])})
        if phase != "Running":
            continue
        spec = p["spec"]
        if spec.get("hostNetwork"):
            sec["host_network"].append(f"{ns}/{name}")
        if spec.get("hostPID"):
            sec["host_pid"].append(f"{ns}/{name}")
        if any("hostPath" in v for v in spec.get("volumes", [])):
            sec["hostpath_pods"] += 1
        psc = spec.get("securityContext", {})
        for c in spec.get("containers", []):
            sec["containers"] += 1
            csc = c.get("securityContext", {})
            if csc.get("privileged"):
                sec["privileged"].append(f"{ns}/{name}")
            if not (csc.get("runAsNonRoot") or psc.get("runAsNonRoot")):
                sec["root_capable"] += 1
            if not c.get("resources", {}).get("limits", {}).get("memory"):
                sec["no_limits"] += 1
            img = c["image"]
            if "@sha256" not in img and (":" not in img.split("/")[-1] or img.endswith(":latest")):
                sec["latest_tag"].add(f"{ns}: {img}")
    sec["latest_tag"] = sorted(sec["latest_tag"])
    sec["privileged"] = sorted(set(sec["privileged"]))

    apps = []
    for a in kj("get", "applications.argoproj.io", "-n", "argocd")["items"]:
        st = a.get("status", {})
        apps.append({"name": a["metadata"]["name"], "sync": st.get("sync", {}).get("status"),
                     "health": st.get("health", {}).get("status"),
                     "auto": bool(a["spec"].get("syncPolicy", {}).get("automated"))})
    crons = []
    for c in kj("get", "cronjobs", "-A")["items"]:
        st = c.get("status", {})
        crons.append({"ns": c["metadata"]["namespace"], "name": c["metadata"]["name"],
                      "schedule": c["spec"]["schedule"], "suspended": c["spec"].get("suspend", False),
                      "last_success_age_d": age_days(st.get("lastSuccessfulTime", "")),
                      "last_schedule_age_d": age_days(st.get("lastScheduleTime", ""))})
    failed_jobs = []
    for j in kj("get", "jobs", "-A")["items"]:
        if any(c["type"] == "Failed" and c["status"] == "True" for c in j.get("status", {}).get("conditions", [])):
            failed_jobs.append({"ns": j["metadata"]["namespace"], "name": j["metadata"]["name"],
                                "age_d": age_days(j["metadata"]["creationTimestamp"])})
    return {"nodes": nodes, "pods_total": len(pods), "pods_running_per_node": per_node,
            "pods_unhealthy": bad, "pod_security": sec,
            "argo_apps": apps, "cronjobs": crons, "failed_jobs": failed_jobs,
            "kubectl_mode": _MODE}


# ── exposure & k8s security posture ────────────────────────────────────────
def exposure():
    svcs = kj("get", "svc", "-A")["items"]
    nodeports = [{"ns": s["metadata"]["namespace"], "name": s["metadata"]["name"],
                  "ports": [p.get("nodePort") for p in s["spec"]["ports"] if p.get("nodePort")]}
                 for s in svcs if s["spec"]["type"] in ("NodePort", "LoadBalancer")]
    ings = kj("get", "ingress", "-A")["items"]
    tailnet = sorted(i["metadata"]["name"] for i in ings if i["spec"].get("ingressClassName") == "tailscale")
    funnel = [i["metadata"]["name"] for i in ings
              if i["metadata"].get("annotations", {}).get("tailscale.com/funnel") == "true"]
    lan = [i for i in ings if i["spec"].get("ingressClassName") != "tailscale"]
    crbs = []
    for b in kj("get", "clusterrolebindings")["items"]:
        if b["roleRef"]["name"] == "cluster-admin":
            for s in b.get("subjects", []) or []:
                if not (s.get("name", "").startswith("system:") or b["metadata"]["name"].startswith("system:")):
                    crbs.append(f'{b["metadata"]["name"]} -> {s["kind"]}:{s.get("namespace", "")}/{s["name"]}')
    namespaces = kj("get", "ns")["items"]
    netpol_ns = {n["metadata"]["namespace"] for n in kj("get", "networkpolicies", "-A")["items"]}
    psa = [n["metadata"]["name"] for n in namespaces
           if any(k.startswith("pod-security.kubernetes.io/enforce") for k in n["metadata"].get("labels", {}))]
    cert_days, cert_sans = None, None
    sec = kj("get", "secret", "-A", "--field-selector", "metadata.name=home-tls")["items"]
    pem = base64.b64decode(sec[0]["data"]["tls.crt"]).decode() if sec else ""
    if not pem:
        # No Secret read (Hermes's RBAC excludes Secrets): take the served cert from Traefik.
        p = subprocess.run("openssl s_client -connect traefik.kube-system.svc.cluster.local:443 "
                           "-servername grafana.lan </dev/null 2>/dev/null | openssl x509",
                           shell=True, capture_output=True, text=True, timeout=20)
        pem = p.stdout if "BEGIN CERTIFICATE" in p.stdout else ""
    if pem:
        p = subprocess.run(["openssl", "x509", "-noout", "-enddate"], input=pem, capture_output=True, text=True)
        m = re.search(r"notAfter=(.+)", p.stdout)
        if m:
            end = dt.datetime.strptime(m.group(1).strip(), "%b %d %H:%M:%S %Y %Z")
            cert_days = int((end.replace(tzinfo=dt.timezone.utc).timestamp() - NOW) / 86400)
    vulns = kj("get", "vulnerabilityreports.aquasecurity.github.io", "-A")["items"]
    # Count only what is actually running. Trivy keeps a report per scanned
    # resource, so old ReplicaSets left after every rollout (and each replica
    # / container of the same image) used to inflate the totals. A report
    # counts when its resource owns a live pod (or is a live pod / an active
    # CronJob), and each image (repo:tag) is counted once.
    live = set()
    for p in kj("get", "pods", "-A")["items"]:
        if p["status"].get("phase") not in ("Running", "Pending"):
            continue
        ns = p["metadata"]["namespace"]
        live.add((ns, "Pod", p["metadata"]["name"]))
        for o in p["metadata"].get("ownerReferences", []):
            live.add((ns, o["kind"], o["name"]))
    for c in kj("get", "cronjobs", "-A")["items"]:
        if not c["spec"].get("suspend"):
            live.add((c["metadata"]["namespace"], "CronJob", c["metadata"]["name"]))
    images = {}
    for v in vulns:
        lab = v["metadata"].get("labels", {})
        key = (v["metadata"]["namespace"], lab.get("trivy-operator.resource.kind"), lab.get("trivy-operator.resource.name"))
        if key not in live:
            continue
        s = v.get("report", {}).get("summary", {})
        art = v.get("report", {}).get("artifact", {})
        img = f'{art.get("repository", "")}:{art.get("tag", "")}'
        cur = images.get(img)
        crit, high = s.get("criticalCount", 0), s.get("highCount", 0)
        if cur is None or (crit, high) > (cur["critical"], cur["high"]):
            images[img] = {"ns": v["metadata"]["namespace"], "image": img, "critical": crit, "high": high,
                           "age_d": age_days(v["metadata"]["creationTimestamp"])}
    vsum = {"reports": len(images), "reports_total": len(vulns),
            "critical": sum(x["critical"] for x in images.values()),
            "high": sum(x["high"] for x in images.values()),
            "top": sorted(images.values(), key=lambda x: (-x["critical"], -x["high"]))[:10]}
    # Only hits that can be a real leak: a file in an image built here, outside
    # vendored dependencies. Triage 2026-12-10: all 58 distinct hits (401 counting
    # every report) were false positives - SDK example code in site-packages,
    # snakeoil / sample certs and bundled JS in upstream images - so upstream
    # images and third-party package dirs are not counted.
    vendored = ("/site-packages/", "/dist-packages/", "/node_modules/", "/.venv/", "/vendor/")
    own_hits = set()
    for r in kj("get", "exposedsecretreports.aquasecurity.github.io", "-A")["items"]:
        rep = r.get("report", {})
        repo = f"{rep.get('registry', {}).get('server', '')}/{rep.get('artifact', {}).get('repository', '')}"
        if not (repo.startswith("harbor.lan/apps/") or repo.startswith("ghcr.io/inference-club/")):
            continue
        for x in rep.get("secrets", []):
            tgt = x.get("target") or ""
            if not any(v in tgt for v in vendored):
                own_hits.add((repo, x.get("ruleID"), tgt))
    exposed_secrets = len(own_hits)
    return {"nodeports": nodeports, "tailnet_ingresses": tailnet, "tailnet_funnel": funnel,
            "lan_ingresses": len(lan),
            "lan_ingress_no_tls": sorted(i["metadata"]["name"] for i in lan if not i["spec"].get("tls")),
            "cluster_admin_bindings": crbs,
            "namespaces": len(namespaces), "namespaces_with_netpol": len(netpol_ns),
            "namespaces_with_psa": len(psa),
            "home_tls_days_left": cert_days,
            "trivy": vsum, "trivy_exposed_secrets": exposed_secrets}


# ── metrics & alerts ───────────────────────────────────────────────────────
def metrics():
    alerts = []
    d = svc_proxy("monitoring", "prometheus", 9090, "/api/v1/alerts")
    for a in (d or {}).get("data", {}).get("alerts", []):
        l = a["labels"]
        who = next((l[k] for k in ("deployment", "statefulset", "name", "node", "cronjob", "pod",
                                   "job_name", "instance") if k in l), "")
        alerts.append({"alert": l["alertname"], "target": who, "severity": l.get("severity"),
                       "state": a["state"], "since": a.get("activeAt", "")[:16]})
    mins = lambda w: {k: int(v) for k, v in prom_map(
        f'sum by (alertname) (count_over_time(ALERTS{{alertstate="firing"}}[{w}:1m]))', "alertname").items()}
    targets_down = [{"job": r["metric"].get("job"), "instance": r["metric"].get("instance")}
                    for r in prom("up == 0")]
    restarts = sorted(
        ({"ns": r["metric"].get("namespace"), "pod": r["metric"].get("pod"), "n": int(float(r["value"][1]))}
         for r in prom("sum by (namespace,pod) (increase(kube_pod_container_status_restarts_total[24h])) > 2")),
        key=lambda x: -x["n"])[:12]
    node = "node"
    per_node = {}

    def put(q, key, label=node, scale=1.0):
        for k, v in prom_map(q, label).items():
            per_node.setdefault(k, {})[key] = round(v * scale, 1)

    put('100 * (1 - avg by (node) (rate(node_cpu_seconds_total{mode="idle"}[24h])))', "cpu_avg_24h")
    put('100 * (1 - avg by (node) (rate(node_cpu_seconds_total{mode="idle"}[7d])))', "cpu_avg_7d")
    put('100 * max by (node) (1 - avg_over_time(node_memory_MemAvailable_bytes[24h]) / node_memory_MemTotal_bytes)',
        "mem_used_avg_24h")
    put('100 * avg by (node) (avg_over_time(up{job="node"}[7d]))', "up_pct_7d")
    put('max by (node) (changes(node_boot_time_seconds[7d]))', "reboots_7d")
    put('max by (node) (max_over_time(node_hwmon_temp_celsius[24h]))', "temp_max_24h")
    gpus = [{"labels": {k: v for k, v in r["metric"].items() if k not in ("__name__", "job")},
             "util_avg_24h": round(float(r["value"][1]), 1)}
            for r in prom("avg_over_time(gpu_util_percent[24h])")]
    vram = [{"labels": {k: v for k, v in r["metric"].items() if k not in ("__name__", "job", "instance")},
             "gib": round(float(r["value"][1]) / 2**30, 1)} for r in prom("vram_used_bytes > 0")]
    gmem = {}
    for r in prom("gpu_mem_used_bytes"):
        gmem.setdefault(r["metric"].get("instance", ""), {})["used_gib"] = round(float(r["value"][1]) / 2**30, 1)
    for r in prom("gpu_mem_total_bytes"):
        gmem.setdefault(r["metric"].get("instance", ""), {})["total_gib"] = round(float(r["value"][1]) / 2**30, 1)
    return {"alerts": alerts, "alert_minutes_24h": mins("24h"), "alert_minutes_7d": mins("7d"),
            "targets_down": targets_down, "restarts_24h": restarts, "per_node": per_node,
            "gpu_util": gpus, "vram_by_pod": vram, "gpu_mem_by_instance": gmem,
            "prometheus_reachable": d is not None}


def storage_and_uptime():
    out = {}
    s = svc_proxy("scrutiny", "scrutiny-web", 8080, "/api/summary")
    devs = []
    for wwn, d in ((s or {}).get("data", {}).get("summary", {}) or {}).items():
        dev, smart = d.get("device", {}), d.get("smart", {}) or {}
        devs.append({"host": dev.get("host_id"), "dev": dev.get("device_name"), "model": dev.get("model_name"),
                     "status": dev.get("device_status"), "temp": smart.get("temp"),
                     "power_on_hours": smart.get("power_on_hours")})
    out["scrutiny"] = devs
    g = svc_proxy("gatus", "gatus", 8080, "/api/v1/endpoints/statuses")
    eps = []
    for e in g or []:
        res = e.get("results", [])
        ok = [r.get("success") for r in res]
        eps.append({"name": e.get("name"), "group": e.get("group"),
                    "up_now": ok[-1] if ok else None,
                    "success_pct": round(100 * sum(1 for x in ok if x) / len(ok)) if ok else None})
    out["gatus"] = eps
    out["longhorn"] = []  # Longhorn parked 2026-12-05 (#163); CRD gone, so no list call
    return out


# ── updates: k3s, Renovate, Dependabot ─────────────────────────────────────
def forgejo_token():
    # Hermes: no git credential store; FORGEJO_TOKEN env, else its vault-secret tool.
    if os.environ.get("FORGEJO_TOKEN"):
        return os.environ["FORGEJO_TOKEN"]
    if shutil.which("vault-secret"):
        tok = subprocess.run(["vault-secret", "forgejo-api"], capture_output=True, text=True, timeout=60).stdout.strip()
        if tok:
            return tok
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=forgejo.lan\n\n",
                       capture_output=True, text=True, timeout=10, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    m = re.search(r"^password=(.+)$", p.stdout, re.M)
    return m.group(1) if m else ""


def forgejo(path):
    tok = forgejo_token()
    if not tok:
        return None
    code, out = run(["curl", "-sk", "-m", "20", "-H", f"Authorization: token {tok}", FORGEJO + path], 25)
    try:
        return json.loads(out)
    except Exception:
        return None


def updates():
    out = {}
    code, body = run(["curl", "-s", "-m", "15", "https://update.k3s.io/v1-release/channels"], 20)
    try:
        out["k3s_channels"] = {c["id"]: c.get("latest") for c in json.loads(body)["data"] if c.get("latest")}
    except Exception:
        pass
    prs = forgejo(f"/repos/{FORGEJO_REPO}/pulls?state=open&limit=50")
    if isinstance(prs, list):
        out["open_prs"] = [{"n": p["number"], "title": p["title"][:90],
                            "age_d": age_days(p["created_at"]), "renovate": p["user"]["login"] == "renovate"}
                           for p in prs]
    # Issues the cluster-health-fix skill opened carry the `health` label; the
    # API's label filter is unreliable for unknown labels, so filter here.
    for state in ("open", "closed"):
        issues = forgejo(f"/repos/{FORGEJO_REPO}/issues?state={state}&type=issues&limit=50")
        if isinstance(issues, list):
            out[f"health_issues_{state}"] = [
                {"n": i["number"], "title": i["title"][:100], "age_d": age_days(i["created_at"]),
                 "closed_age_d": age_days(i.get("closed_at") or "")}
                for i in issues if any(l["name"] == "health" for l in i.get("labels", []))]
    out["forgejo_reachable"] = isinstance(prs, list)
    # Dependabot: every non-archived GitHub repo pushed in the last year.
    code, body = run(["gh", "repo", "list", "--limit", "200", "--no-archived", "--source",
                      "--json", "nameWithOwner,pushedAt,isPrivate"], 40)
    dep = {"checked": 0, "disabled": [], "repos": []}
    try:
        repos = [r for r in json.loads(body) if (age_days(r["pushedAt"]) or 999) < 365]
    except Exception:
        repos = []
        dep["error"] = "gh not available or not logged in"
    for r in repos[:60]:
        code, body = run(["gh", "api", f"repos/{r['nameWithOwner']}/dependabot/alerts?state=open&per_page=100",
                          "--jq", '[.[] | .security_advisory.severity] | group_by(.) | map({(.[0]): length}) | add'], 25)
        dep["checked"] += 1
        if code != 0:
            dep["disabled"].append(r["nameWithOwner"])
            continue
        try:
            counts = json.loads(body) or {}
        except Exception:
            counts = {}
        if counts:
            dep["repos"].append({"repo": r["nameWithOwner"], **counts})
    dep["repos"].sort(key=lambda x: -(x.get("critical", 0) * 100 + x.get("high", 0)))
    out["dependabot"] = dep
    return out


# ── Inference Club ─────────────────────────────────────────────────────────
def inference():
    svcs = {s["metadata"]["name"]: s["metadata"].get("labels", {})
            for s in kj("get", "svc", "-n", "inference-club")["items"]}
    managed = {n: l for n, l in svcs.items() if l.get("inference-club.com/managed") == "true"}
    deps = []
    for d in kj("get", "deploy", "-n", "inference-club")["items"]:
        spec, t = d["spec"], d["spec"]["template"]["spec"]
        c = t["containers"][0]
        sel = t.get("nodeSelector", {}) or {}
        name = d["metadata"]["name"]
        svc = next((s for s in managed if name == s or name.startswith(s + "-") or s.startswith(name)), None)
        gpu_req = c.get("resources", {}).get("limits", {}).get("nvidia.com/gpu")
        deps.append({
            "name": name, "want": spec.get("replicas", 0), "ready": d["status"].get("readyReplicas", 0),
            "box": sel.get("inference-club.com/box") or sel.get("kubernetes.io/hostname") or "any",
            "gpu": "exclusive" if gpu_req else ("shared" if t.get("runtimeClassName") == "nvidia" else "none"),
            "image": c["image"], "type": (managed.get(svc) or {}).get("inference-club.com/type", ""),
            "service": svc or "",
        })
    def http(url):
        code, out = run(["curl", "-sk", "-m", "10", "-o", "/dev/null", "-w", "%{http_code} %{time_total}", url], 15)
        return out.strip()
    agents = {}
    for dep in ("agent-inference-club-agent", "agent-club-lan"):
        log = kc("logs", "-n", "inference-club", f"deploy/{dep}", "--tail=40", timeout=30)
        last = [l for l in log.splitlines() if l.strip()][-1:] or [""]
        agents[dep] = {"registration_errors": len(re.findall(r"registration failed|register.*error", log)),
                       "last_line": re.sub(r"\b100\.\d+\.\d+\.\d+\b|\S+\.ts\.net", "<tailnet>", last[0])[:160]}
    code, vps = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "inference-club",
                     "docker ps -a --format '{{.Names}}\t{{.Status}}'"], 25)
    return {"deployments": sorted(deps, key=lambda d: (d["box"], d["name"])),
            "managed_services": len(managed),
            "club_lan": http("https://club.lan/"), "inference_club_cloud": http("https://inference.club/"),
            "agents": agents,
            "cloud_containers": [l.split("\t") for l in vps.splitlines()]}


# ── repo hygiene (PUBLIC repo) ─────────────────────────────────────────────
def repo():
    pats = r"tskey-[A-Za-z0-9]{6,}|BEGIN [A-Z ]*PRIVATE KEY-----|[a-z0-9-]+\.ts\.net|\b100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.\d+\.\d+\b"
    code, out = run(f"git -C {shlex.quote(REPO)} grep -nIE '{pats}' -- . ':!*.pdf' | "
                    "grep -vE '<[a-z-]*tailnet[a-z-]*>\\.ts\\.net|example\\.ts\\.net|TAILNET|tailnet-name\\.ts\\.net' | head -20",
                    60, shell=True)
    code2, dirty = run(f"git -C {shlex.quote(REPO)} status --porcelain | wc -l", 20, shell=True)
    code3, ahead = run(f"git -C {shlex.quote(REPO)} rev-list --count origin/main..HEAD", 20, shell=True)
    return {"possible_leaks": [l[:160] for l in out.splitlines()],
            "uncommitted_files": int(dirty.strip() or 0), "unpushed_commits": int(ahead.strip() or 0)}


if __name__ == "__main__":
    doc = {"probe_version": 1, "collected_at": NOW}
    for name, fn in (("kube", kube), ("exposure", exposure), ("metrics", metrics),
                     ("storage", storage_and_uptime), ("updates", updates),
                     ("inference", inference), ("repo", repo)):
        t0 = time.time()
        try:
            doc[name] = fn()
        except Exception as e:
            doc[name] = {"probe_error": f"{type(e).__name__}: {e}"[:300]}
        doc.setdefault("timings_s", {})[name] = round(time.time() - t0, 1)
        print(f"  cluster probe: {name} {doc['timings_s'][name]}s", file=sys.stderr)
    doc["kubectl_failed"] = _FAILED
    print(json.dumps(doc))
