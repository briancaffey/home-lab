#!/usr/bin/env python3
"""Turn raw probe output into graded, grouped, stable-ID findings.

  evaluate.py <run-dir>      reads <run-dir>/raw/*.json, writes findings.json

Deterministic on purpose: the same raw data always yields the same findings,
so two reports are comparable and "did the fix work?" has a yes/no answer.
Thresholds live here and are explained per machine type in ../checklists/.
Judgment (what matters most today, what to do first) is Claude's job on top
of this file's output - see SKILL.md.
"""
import glob
import json
import os
import re
import sys
import time

G = 2**30
SEV_ORDER = ["critical", "high", "medium", "low", "info"]
GROUPS = {
    "S": "Stability & hardware",
    "U": "Updates & patching",
    "C": "Cyber posture",
    "D": "Disk & cleanup",
    "B": "Backups & recovery",
    "W": "Workloads & alerts",
    "I": "Inference Club",
}
# Listeners every k3s node is expected to have (proto, port) or process name.
EXPECTED_PORTS = {("tcp", 22), ("tcp", 9100), ("tcp", 10250), ("tcp", 6443),
                  ("udp", 8472), ("udp", 41641), ("udp", 5353), ("udp", 68)}
EXPECTED_PROCS = {"avahi-daemon", "netflow-plugin", "tailscaled", "node_exporter",
                  "k3s-server", "k3s-agent", "sshd", "dhclient", "systemd-resolve", "chronyd"}
# (process, port) pairs that are expected only on that exact port.
# tetragon (hostNetwork DaemonSet): 2112 = Prometheus metrics (scraped by the
# `tetragon` job), 6789 = health probe. Read-only; kept on purpose (2026-12-05).
EXPECTED_PROC_PORTS = {("tetragon", 2112), ("tetragon", 6789)}

findings = []


def add(group, sev, node, key, title, evidence="", fix="", who="claude"):
    """who: 'claude' = fixable remotely (git/Argo/ssh); 'you' = needs hands,
    a decision, or a credential only Brian has."""
    findings.append({"id": f"{node}.{key}", "group": group, "severity": sev, "node": node,
                     "title": title, "evidence": evidence, "fix": fix, "who": who})


def gb(n):
    return f"{n / G:.0f} GB" if n >= 10 * G else f"{n / G:.1f} GB"


def day(ts):
    return time.strftime("%b %d %H:%M", time.localtime(ts))


def parse_size(s):
    m = re.match(r"([\d.]+)\s*([kMGT]?)B", s.strip())
    return float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)] if m else 0


# ── Linux boxes ────────────────────────────────────────────────────────────
def eval_linux(name, d, inv, cluster):
    profile, role, expect = inv["profile"], inv["role"], inv["expect"]
    public = "public" in expect
    in_cluster = profile != "cloud-vps"
    i, u, c, s, n, g, cl = (d.get(k, {}) for k in
                            ("identity", "updates", "crashes", "security", "network", "gpu", "cleanup"))
    prom = cluster.get("metrics", {}).get("per_node", {}).get(name, {})
    facts = {
        "os": i.get("os"), "kernel": i.get("kernel"), "uptime_d": round(i.get("uptime_s", 0) / 86400, 1),
        "product": i.get("product"), "cpu_avg_24h": prom.get("cpu_avg_24h"),
        "mem_used_pct": round(100 * (1 - i.get("mem_avail_kb", 0) / max(i.get("mem_total_kb", 1), 1))),
        "mem_total_gb": round(i.get("mem_total_kb", 0) / 2**20),
        "temp_max_24h": prom.get("temp_max_24h"), "up_pct_7d": prom.get("up_pct_7d"),
        "boots_7d": c.get("boots_7d"), "unclean_boots_30d": len(c.get("unclean_boots", [])),
        "updates": u.get("upgradable"), "security_updates": u.get("security_upgradable"),
        "reboot_required": u.get("reboot_required"),
        "link": "wifi" if n.get("wifi") else "wired",
    }
    fss = [f for f in d.get("disks", {}).get("filesystems", []) if f["size"] > 5 * G]
    facts["disks"] = [{"mount": f["mount"], "pct": f["pct"], "free_gb": round(f["avail"] / G)} for f in fss]
    if g.get("gpus"):
        x = g["gpus"][0]
        facts["gpu"] = {"name": x["name"].replace("NVIDIA ", "").replace("GeForce ", ""), "temp": x["temp_c"],
                        "used_gb": round(x["mem_used_mb"] / 1024, 1) if x.get("mem_used_mb") is not None else None,
                        "total_gb": round(x["mem_total_mb"] / 1024) if x.get("mem_total_mb") else None}

    # S ── stability
    ub = c.get("unclean_boots", [])
    if ub:
        dual = "dual-boot" in expect
        # a2 is switched to Windows by holding the power button, so its unclean
        # shutdowns are expected; still listed (low) because a hard power-off
        # under k3s, Longhorn and four databases is a corruption risk.
        sev = "low" if dual else (("critical" if role == "control-plane" else "high") if len(ub) >= 3 else "medium")
        last = ub[-1]
        hint = (last.get("last_kernel_lines") or [""])[-1][:110]
        add("S", sev, name, "crash.unclean-boots",
            f"{len(ub)} unclean shutdown{'s' if len(ub) > 1 else ''} in 30 days",
            f"Boots that ended without a shutdown sequence: {', '.join(day(b['last']) for b in ub[-6:])}. "
            f"Last kernel line before the most recent: “{hint}”."
            + (" Dual-boot box: these match hard power-offs to switch to Windows." if dual else ""),
            "Pull the saved crash dumps (pstore), run an overnight memtest, then test with the NVIDIA module "
            "unloaded to split RAM from driver." if not dual else
            "Switch with a clean one-shot reboot into Windows (grub-reboot) instead of holding the power button.",
            "you" if not dual else "you")
    ke = c.get("kernel_events_7d", {})
    for key, sev, label in (("bug_oops", "high", "kernel BUG/Oops"), ("lockup_stall", "high", "CPU lockup / RCU stall"),
                            ("hardware_mce", "high", "hardware (MCE/EDAC) error"), ("io_error", "high", "disk I/O error"),
                            ("gpu_xid", "high", "GPU Xid error"), ("thermal", "medium", "thermal throttling"),
                            ("oom_host", "medium", "host out-of-memory kill")):
        if key in ke:
            e = ke[key]
            add("S", sev, name, f"kernel.{key}", f"{e['count']}× {label} in kernel log (7 days)",
                f"Latest {e['last_ts']}: {e['last'][-150:]}", "Read the surrounding journal and decide: hardware, driver or workload.", "claude")
    if ke.get("oom_container", {}).get("count", 0) >= 3:
        e = ke["oom_container"]
        proc = (re.search(r"Killed process \d+ \(([^)]+)\)", e["last"]) or [None, "?"])[1]
        add("W", "medium", name, "oom.container", f"A container hit its memory limit {e['count']}× this week ({proc})",
            f"Latest {e['last_ts']}. The kernel kills the process inside the pod; the pod keeps running degraded.",
            "Find the pod, then raise its memory limit or cap the workload's concurrency.", "claude")
    if ke.get("net_link", {}).get("count", 0) >= 5:
        add("S", "low", name, "net.link-events", f"{ke['net_link']['count']} network link drop events (7 days)",
            ke["net_link"]["last"][-140:], "See the link finding for this box.", "you")
    if c.get("failed_units"):
        add("S", "low", name, "systemd.failed", f"{len(c['failed_units'])} failed systemd unit(s)",
            ", ".join(c["failed_units"][:5]), "Reset or fix each unit (systemctl status <unit>).", "claude")
    if any(int(v or 0) > 0 for k, v in c.get("edac", {}).items() if k.endswith("ue_count")):
        add("S", "high", name, "ram.uncorrectable", "Uncorrectable memory errors reported (EDAC)", json.dumps(c["edac"]),
            "Replace the failing DIMM.", "you")
    if "gpu" in expect:
        if not g.get("ok"):
            add("S", "critical", name, "gpu.down", "GPU is not answering nvidia-smi", g.get("error", "")[:160],
                "Check the nvidia kernel module matches the running kernel; reboot if NVML mismatch.", "claude")
        elif g.get("module_for_newest_kernel") is False:
            add("S", "high", name, "gpu.module-drift",
                f"No NVIDIA module for the newest installed kernel ({g.get('newest_kernel')})",
                "The next reboot would come up without a GPU (this cost a1 19 days once).",
                "Install the matching linux-modules-nvidia package before rebooting.", "claude")
        for x in g.get("gpus", []):
            if (x.get("temp_c") or 0) >= 85:
                add("S", "medium", name, "gpu.hot", f"GPU at {x['temp_c']:.0f} °C", "", "Check fans, dust and airflow.", "you")
    t = prom.get("temp_max_24h")
    if t and t >= 98:
        add("S", "high", name, "thermal.max", f"Peaked at {t:.0f} °C in the last 24 h", "At the thermal limit.", "Check cooler mounting, fans, dust.", "you")
    elif t and t >= 90:
        add("S", "low", name, "thermal.max", f"Ran hot: {t:.0f} °C peak in the last 24 h", "Below the throttle point, but worth watching the trend.", "Check fan curve and dust when convenient.", "you")
    lg = c.get("lockup_guard", {})
    if in_cluster and lg.get("softlockup_panic") != "1":
        add("S", "low", name, "lockup-guard", "Lockup guard not active (a hung kernel would stay hung)",
            f"kernel.softlockup_panic={lg.get('softlockup_panic')}, runtime watchdog={lg.get('runtime_watchdog')}",
            "Run scripts/node-lockup-guard.sh on this node.", "claude")
    for x in d.get("disks", {}).get("smart", []):
        if x.get("model") == "VIRTUAL-DISK":
            continue
        if x.get("passed") is False or (x.get("nvme_critical_warning") or 0) > 0:
            add("S", "critical", name, f"smart.{x['dev']}.failing", f"Disk {x['dev']} ({x['model']}) fails SMART", "", "Replace the disk; move data off now.", "you")
        elif (x.get("reallocated") or 0) > 0 or (x.get("pending") or 0) > 0 or (x.get("nvme_media_errors") or 0) > 0:
            add("S", "high", name, f"smart.{x['dev']}.wear", f"Disk {x['dev']} ({x['model']}) shows bad sectors",
                f"reallocated={x.get('reallocated')} pending={x.get('pending')} media_errors={x.get('nvme_media_errors')}",
                "Plan a replacement; verify backups of anything on it.", "you")
        elif (x.get("nvme_pct_used") or 0) >= 80:
            add("S", "medium", name, f"smart.{x['dev']}.life", f"SSD {x['dev']} at {x['nvme_pct_used']}% of rated life", "", "Budget a replacement.", "you")
    if in_cluster:
        if u.get("k3s_active") != "active":
            add("S", "critical", name, "k3s.down", f"k3s service is {u.get('k3s_active')}", "", "systemctl status k3s / k3s-agent.", "claude")
        if n.get("wifi") and "wifi-ok" not in expect:
            sev = "high" if role == "control-plane" else "medium"
            add("S", sev, name, "net.wifi", "Uplink is WiFi" + (" - and this is the control plane" if role == "control-plane" else ""),
                f"{n.get('default_iface')} at {n.get('wifi_signal_dbm')} dBm, {n.get('wifi_bitrate')}; "
                f"wired port {', '.join(n.get('wired_ifaces_down', [])) or 'n/a'} is unplugged.",
                "Run an Ethernet cable to this box.", "you")
        if n.get("wifi_usb"):
            add("S", "high", name, "net.usb-wifi", "Uplink is a USB WiFi adapter", "Known to corrupt large image pulls.", "Cable it.", "you")
        per_day = int(n.get("carrier_changes") or 0) / max(i.get("uptime_s", 0) / 86400, 1)
        if per_day > 5:
            add("S", "medium", name, "net.flapping", f"Network link flaps about {per_day:.0f}× a day",
                f"{n.get('carrier_changes')} carrier changes in {facts['uptime_d']:.0f} days on {n.get('default_iface')}"
                f" ({'WiFi' if n.get('wifi') else 'wired'}).",
                "Cable the box, or pin it to one access point / band.", "you")
    if int(n.get("gw_loss_pct") or 0) > 0:
        add("S", "medium", name, "net.loss", f"{n['gw_loss_pct']}% packet loss to the gateway", "", "Check link quality.", "you")
    if u.get("ntp_synced") not in ("yes", ""):
        add("S", "medium", name, "ntp", "Clock is not NTP-synchronised", "", "Enable systemd-timesyncd.", "claude")

    # U ── updates
    sec_n, up_n = u.get("security_upgradable") or 0, u.get("upgradable") or 0
    if sec_n:
        add("U", "high" if (sec_n >= 20 or public) else "medium", name, "apt.security",
            f"{sec_n} security updates waiting", "e.g. " + ", ".join(u.get("upgradable_sample", [])[:6]),
            "Drain the node, apt full-upgrade, reboot if required, uncordon.", "claude")
    elif up_n >= 25:
        add("U", "low", name, "apt.pending", f"{up_n} package updates waiting (none flagged security)",
            "e.g. " + ", ".join(u.get("upgradable_sample", [])[:6]), "Roll into the next maintenance window.", "claude")
    if u.get("unattended_upgrades") is False:
        add("U", "high" if public else "medium", name, "apt.unattended-off", "Automatic security updates are off",
            "APT::Periodic::Unattended-Upgrade is not 1.", "Enable unattended-upgrades (security pocket only).", "claude")
    if u.get("reboot_required"):
        newest, running = u.get("kernel_newest_installed"), u.get("kernel_running")
        long_up = facts["uptime_d"] > 90
        add("U", "high" if (public and long_up) else "medium", name, "reboot-required",
            f"Reboot needed to finish updates (up {facts['uptime_d']:.0f} days)",
            f"Running kernel {running}; newest installed {newest}." if newest != running else
            f"Packages waiting on a restart: {', '.join(u.get('reboot_pkgs', [])[:4])}.",
            "Drain, reboot, verify GPU + k3s, uncordon." if in_cluster else "Schedule a reboot in a quiet hour.", "claude")
    if in_cluster and not [m for m in u.get("kernel_meta_packages", []) if "generic" in m or "nvidia" in m or "oem" in m]:
        add("U", "medium", name, "kernel.no-meta", "No kernel meta-package installed (kernel will never update)", "", "Install linux-generic-hwe-24.04.", "claude")
    if (u.get("firmware_updates") or 0) > 0:
        add("U", "low", name, "firmware", f"{u['firmware_updates']} firmware update(s) available (fwupd)", "",
            "fwupdmgr update during a maintenance window (needs a reboot).", "you")
    if (u.get("apt_lists_age_s") or 0) > 7 * 86400:
        add("U", "low", name, "apt.stale-lists", f"Package lists are {u['apt_lists_age_s'] / 86400:.0f} days old",
            "Pending-update counts above are therefore understated.", "Check apt-daily.timer.", "claude")

    # C ── cyber
    if s.get("ssh_password_auth") == "yes":
        f7, src = s.get("ssh_failed_7d", 0), s.get("ssh_failed_public_sources", 0)
        ev = (f"{f7:,} failed logins from {src} internet addresses this week. " if public else "") + \
            ("Root is key-only, so guessing cannot succeed today, but any future user account would be exposed."
             if s.get("ssh_root_login") in ("without-password", "prohibit-password", "no") else "")
        add("C", "high" if public else "medium", name, "ssh.password-auth", "SSH still accepts passwords", ev,
            "Set PasswordAuthentication no in sshd_config.d and reload sshd.", "claude")
    if s.get("ssh_root_login") == "yes":
        add("C", "high", name, "ssh.root-password", "Root can log in over SSH with a password", "", "PermitRootLogin prohibit-password.", "claude")
    if public and s.get("fail2ban") != "active" and s.get("ssh_failed_7d", 0) > 500:
        add("C", "high", name, "ssh.no-bruteforce-guard", f"No brute-force protection ({s['ssh_failed_7d']:,} failed SSH logins in 7 days)",
            f"From {s.get('ssh_failed_sources')} distinct addresses; fail2ban is {s.get('fail2ban') or 'not installed'}.",
            "Install fail2ban (sshd jail), or move SSH behind Tailscale and close port 22.", "claude")
    if public and not (s.get("ufw", "").endswith("active") and "inactive" not in s.get("ufw", "")) and int(s.get("nft_rules") or 0) == 0:
        add("C", "medium", name, "firewall.none", "No host firewall on an internet-facing box",
            "Only what happens to be listening is protecting it.", "ufw default deny incoming; allow 22, 80, 443.", "claude")
    vnc, smb, dockerp, other = [], [], [], []
    # inventory `expect` can name known listeners for this machine: port:8025
    known = {int(x[5:]) for x in expect.split(",") if x.startswith("port:") and x[5:].isdigit()}
    for l in s.get("listening", []):
        key = (l["proto"], l["port"])
        if l["port"] in known:
            continue
        if key in EXPECTED_PORTS or l["proc"] in EXPECTED_PROCS or (l["proc"], l["port"]) in EXPECTED_PROC_PORTS:
            continue
        if public and key in {("tcp", 80), ("tcp", 443)}:
            continue
        if l["proc"] in ("x11vnc", "Xtigervnc", "Xvnc") or (isinstance(l["port"], int) and 5900 <= l["port"] <= 5910):
            vnc.append(str(l["port"]))
        elif l["proc"] in ("smbd", "nmbd", "rpcbind", "rpc.statd", "rpc.mountd"):
            smb.append(f"{l['proc']}:{l['port']}")
        elif l["proc"] == "docker-proxy":
            dockerp.append(str(l["port"]))
        elif l["proc"] not in ("cloudflared",) and l["proto"] == "tcp":
            other.append(f"{l['proc']}:{l['port']}")
    if vnc:
        add("C", "medium", name, "exposed.vnc", f"VNC desktop open to the whole LAN (port {', '.join(sorted(set(vnc)))})",
            "VNC traffic is unencrypted and guarded by one shared password.", "Bind VNC to localhost and reach it through an SSH tunnel.", "claude")
    if dockerp:
        names = ", ".join(x.split("\t")[0] for x in cl.get("docker_containers", []) if "\tUp" in x)
        add("C", "low", name, "exposed.host-docker", f"Host Docker container published on the LAN (port {', '.join(sorted(set(dockerp)))})",
            f"Running outside Kubernetes and GitOps: {names or 'unknown'}.", "Remove it, or move it into the cluster.", "you")
    if other:
        add("C", "medium", name, "exposed.other", f"Unexpected service listening on the LAN: {', '.join(sorted(set(other))[:4])}", "",
            "Confirm it is wanted; otherwise stop it or bind it to localhost.", "you")
    if smb and name not in ("a2",):
        add("C", "low", name, "exposed.fileshare", "File-sharing daemons listening (Samba / rpcbind)", ", ".join(sorted(set(smb))[:5]),
            "Disable if unused (Longhorn only needs the NFS client, not rpcbind listening).", "you")
    tunnels = [p for p in s.get("remote_access_daemons", []) if p in
               ("cloudflared", "ngrok", "frpc", "zerotier-one", "teamviewerd", "anydesk", "rustdesk", "sunshine")]
    if tunnels:
        add("C", "high", name, "tunnel", f"Outbound tunnel daemon running: {', '.join(tunnels)}",
            "A tunnel can publish local services to the internet, bypassing the tailnet-only rule."
            + (" Its token is visible in the process list to every local user." if s.get("secrets_in_process_args") else ""),
            "Confirm what it publishes; remove it if stale, otherwise move the token into a root-only file.", "you")
    elif s.get("secrets_in_process_args"):
        add("C", "medium", name, "secret-in-args", "A credential is visible in a process command line", "", "Move it to an env file readable only by root.", "claude")
    if s.get("k3s_kubeconfig_mode") not in (None, "0o600"):
        add("C", "medium", name, "kubeconfig-perms", f"Cluster-admin kubeconfig is world-readable ({s['k3s_kubeconfig_mode']})",
            "/etc/rancher/k3s/k3s.yaml: any local user or compromised process on this node gets full cluster admin.",
            "Set write-kubeconfig-mode: \"0600\" in the k3s config.", "claude")
    if s.get("world_writable_etc"):
        add("C", "medium", name, "etc-world-writable", "World-writable files under /etc", ", ".join(s["world_writable_etc"][:3]), "chmod o-w.", "claude")
    ts = s.get("tailscale", {})
    if ts.get("backend") == "NeedsLogin":
        add("C", "low", name, "tailscale.logged-out", "Tailscale is installed but logged out", "The node is not reachable over the tailnet.",
            "Log it back in, or remove tailscaled if the operator ingresses are enough.", "you")
    if ts.get("key_expiry"):
        left = (time.mktime(time.strptime(ts["key_expiry"][:19], "%Y-%m-%dT%H:%M:%S")) - time.time()) / 86400
        if left < 21:
            add("C", "medium", name, "tailscale.key-expiry", f"Tailscale node key expires in {left:.0f} days", "", "Re-authenticate or disable key expiry for this node.", "you")

    # D ── disk
    e4 = (d.get("disks") or {}).get("ext4_errors") or {}
    for f in fss:
        slug = f["mount"].strip("/").replace("/", "-") or "root"
        if f.get("readonly"):
            err = e4.get(f["mount"], {})
            add("D", "critical", name, f"disk.{slug}.readonly", f"{f['mount']} has gone read-only",
                (f"ext4 recorded {err.get('FS Error count')} errors, last at {err.get('Last error time')}. " if err else "")
                + "Nothing on this filesystem can be written; services fail as they try.",
                "Reboot with fsck; check the drive's SMART data and plan a replacement.", "you")
        elif e4.get(f["mount"], {}).get("FS Error count"):
            err = e4[f["mount"]]
            add("D", "medium", name, f"disk.{slug}.fs-errors", f"{f['mount']} has recorded filesystem errors",
                f"{err.get('FS Error count')} errors, last at {err.get('Last error time')}.", "Schedule an fsck at the next reboot.", "claude")
        if f["pct"] >= 95:
            add("D", "critical", name, f"disk.{slug}", f"{f['mount']} is {f['pct']}% full ({gb(f['avail'])} free)", "", "Free space now (see cleanup list).", "claude")
        elif f["pct"] >= 90:
            add("D", "high", name, f"disk.{slug}", f"{f['mount']} is {f['pct']}% full ({gb(f['avail'])} free)", "", "Free space (see cleanup list).", "claude")
        elif f["pct"] >= 80 or (f["mount"] == "/" and f["avail"] < 30 * G):
            add("D", "medium" if f["pct"] >= 80 else "low", name, f"disk.{slug}", f"{f['mount']} is {f['pct']}% full ({gb(f['avail'])} free)",
                "Kubelet starts evicting images at 85%." if in_cluster else "", "Free space (see cleanup list).", "claude")
        if f.get("inode_pct", 0) >= 80:
            add("D", "medium", name, f"inodes.{slug}", f"{f['mount']} has used {f['inode_pct']}% of its inodes", "", "Find the directory with millions of small files.", "claude")
    safe, review, parts = 0, 0, []
    for line in cl.get("docker_df", []):
        p = line.split("\t")
        if len(p) == 3:
            r = parse_size(p[2].split(" (")[0])
            safe += r
            if r > 5e9:
                parts.append(f"Docker {p[0].lower()} {r / 1e9:.0f} GB")
    for it in cl.get("items", []):
        if it["kind"] == "python-env":
            if (it.get("idle_days") or 0) >= 90:
                safe += it["bytes"]
                parts.append(f"{os.path.basename(os.path.dirname(it['path'])) or it['path']} venv {gb(it['bytes'])} (idle {it['idle_days']} d)")
        elif it["kind"] in ("pip-cache", "uv-cache", "npm-cache", "apt-cache", "coredumps", "trash", "conda-pkgs"):
            safe += it["bytes"]
            if it["bytes"] > 3 * G:
                parts.append(f"{it['kind']} {gb(it['bytes'])}")
        elif it["kind"] in ("downloads", "hf-cache", "ollama"):
            review += it["bytes"]
    if (cl.get("journal_bytes") or 0) > 2e9:
        safe += cl["journal_bytes"] - 5e8
        parts.append(f"journal {cl['journal_bytes'] / 1e9:.1f} GB")
    old_k = len(cl.get("old_kernels", []))
    safe += old_k * 0.6e9
    if old_k >= 2:
        parts.append(f"{old_k} old kernels")
    exited = [x.split("\t")[0] for x in cl.get("docker_containers", []) if "\tExited" in x]
    facts["reclaim_safe_gb"], facts["reclaim_review_gb"] = round(safe / 1e9), round(review / 1e9)
    if safe >= 15e9:
        worst = max((f["pct"] for f in fss), default=0)
        add("D", "medium" if (worst >= 75 or safe >= 100e9) else "low", name, "cleanup",
            f"About {safe / 1e9:.0f} GB can be reclaimed safely",
            "; ".join(parts[:6]) + (f". Stopped containers: {', '.join(exited[:3])}." if exited else "")
            + (f" Another {review / 1e9:.0f} GB (Downloads, model caches) needs your eye first." if review > 20e9 else ""),
            "docker system prune, drop idle venvs and package caches, purge old kernels, vacuum the journal.", "claude")
    elif review >= 100e9:
        add("D", "low", name, "cleanup-review", f"{review / 1e9:.0f} GB of Downloads and model caches to review", "", "Prune models you no longer serve.", "you")

    # control plane extras
    cp = d.get("control_plane")
    if cp:
        facts["control_plane"] = cp
        if cp.get("cert_min_days") is not None and cp["cert_min_days"] < 60:
            add("C", "high" if cp["cert_min_days"] < 30 else "medium", name, "k3s.cert-expiry",
                f"k3s certificate expires in {cp['cert_min_days']} days ({cp.get('cert_min_name')})", "",
                "Restart k3s (certs within 90 days of expiry rotate on restart).", "claude")
        if "Disabled" in (cp.get("secrets_encryption") or ""):
            add("C", "medium", name, "k3s.secrets-plaintext", "Kubernetes Secrets are stored unencrypted in the cluster database",
                f"The {cp.get('db_bytes', 0) / 1e6:.0f} MB SQLite file (and every backup of it) holds every Secret in plain text.",
                "k3s secrets-encrypt enable + reencrypt (needs a control-plane restart).", "claude")

    # Coding agents: can work be delegated to this box right now?
    ag = d.get("agents") or {}
    if in_cluster and "probe_error" not in ag:
        claude = ag.get("tools", {}).get("claude", {})
        facts["claude_code"] = claude.get("version")
        if not ag.get("reporter"):
            add("W", "low", name, "agents.no-reporter", "Coding-agent status is not being reported",
                "No /var/lib/node_exporter/textfile/agents.prom on this node.",
                f"scripts/node-agent-status.sh {name}", "claude")
        elif ag.get("age_s", 0) > 1800:
            add("W", "low", name, "agents.reporter-stale", "Coding-agent status file is stale",
                f"Last written {ag['age_s'] // 60} min ago (timer runs every 5).",
                "systemctl --user status agent-status.timer; re-run scripts/node-agent-status.sh.", "claude")
        elif claude.get("installed") and not claude.get("logged_in"):
            add("W", "medium", name, "agents.claude-logged-out", "Claude Code is signed out",
                "claude auth status reports loggedIn=false, so Remote Control and delegated sessions cannot start here.",
                f"ssh -t {name} .local/bin/claude auth login", "you")
        elif claude.get("installed") and not ag.get("remote_control_up"):
            add("W", "low", name, "agents.remote-control-down", "Claude Code Remote Control server is not running",
                "No long-lived `claude remote-control` process.",
                "systemctl --user restart claude-rc.service", "claude")
    return facts


# ── the Mac ────────────────────────────────────────────────────────────────
def eval_mac(name, d):
    i, u, c, s, cl = (d.get(k, {}) for k in ("identity", "updates", "crashes", "security", "cleanup"))
    f = (d.get("disks", {}).get("filesystems") or [{}])[0]
    facts = {"os": i.get("os"), "product": f"{i.get('model')} · {i.get('chip')}", "uptime_d": round((i.get("uptime_s") or 0) / 86400, 1),
             "mem_total_gb": round(i.get("mem_total_kb", 0) / 2**20), "link": "wifi",
             "disks": [{"mount": "/", "pct": f.get("pct"), "free_gb": round(f.get("avail", 0) / G)}],
             "updates": len(u.get("os_updates", [])) + u.get("brew_outdated", 0), "security_updates": len(u.get("os_updates", []))}
    if f.get("pct", 0) >= 90:
        add("D", "high" if f["pct"] >= 95 else "medium", name, "disk.root", f"Startup disk is {f['pct']}% full ({gb(f['avail'])} free)",
            "macOS needs roughly 10% free for updates, swap and snapshots; builds and updates start failing below that.",
            "Clear the cleanup list below, then empty old iOS simulators and Docker images.", "you")
    safe, parts = 0, []
    for it in cl.get("items", []):
        idle = it.get("idle_days") or 0
        if it["kind"] in ("caches", "uv-cache", "pip-cache", "npm-cache", "homebrew-cache", "trash", "xcode-derived") or \
                (it["kind"] in ("python-env", "node_modules") and idle >= 90):
            safe += it["bytes"]
            if len(parts) < 6:
                parts.append(f"{it['path'].split('/')[-2] if it['kind'] in ('python-env', 'node_modules') else it['kind']} {gb(it['bytes'])}"
                             + (f" (idle {idle} d)" if idle >= 90 else ""))
    facts["reclaim_safe_gb"] = round(safe / 1e9)
    if safe > 5e9:
        add("D", "medium" if f.get("pct", 0) >= 90 else "low", name, "cleanup", f"About {safe / 1e9:.0f} GB can be reclaimed safely",
            "; ".join(parts), "Delete idle venvs / node_modules and package caches (all re-creatable).", "claude")
    if u.get("os_updates"):
        add("U", "medium", name, "os-updates", f"{len(u['os_updates'])} macOS / Safari update(s) pending",
            ", ".join(x.split("-")[0] for x in u["os_updates"][:3]), "Install from System Settings (needs a restart).", "you")
    if u.get("brew_outdated", 0) >= 40:
        add("U", "low", name, "brew", f"{u['brew_outdated']} Homebrew packages outdated", "e.g. " + ", ".join(u.get("brew_sample", [])[:6]),
            "brew upgrade (kubectl, bitwarden-cli and friends ride along).", "claude")
    if "disabled" in s.get("firewall", "").lower():
        n = len(s.get("listening", []))
        add("C", "medium", name, "firewall-off", "macOS firewall is off",
            f"{n} services are listening on every network this laptop joins (mostly Docker-published dev ports).",
            "System Settings → Network → Firewall → On.", "you")
    if "On" not in s.get("filevault", ""):
        add("C", "high", name, "filevault-off", "Disk encryption (FileVault) is off", "This laptop holds the SSH key and kubeconfig for the whole cluster.", "Turn on FileVault.", "you")
    if "enabled" not in s.get("sip", ""):
        add("C", "high", name, "sip-off", "System Integrity Protection is disabled", "", "Re-enable from Recovery.", "you")
    if c.get("kernel_panics_30d"):
        add("S", "high", name, "panics", f"{c['kernel_panics_30d']} kernel panic(s) in 30 days", "", "Read the .panic report.", "you")
    if not s.get("kubectl_local_ok"):
        add("W", "low", name, "kubectl-blocked", "kubectl cannot reach the cluster from this Mac (ssh can)",
            f"“{s.get('kubectl_local_error', '')[-70:]}” - macOS Local Network privacy is blocking the binary; this report fell back to running kubectl on a3.",
            "System Settings → Privacy & Security → Local Network: allow the terminal app.", "you")
    if not d.get("backup", {}).get("time_machine_configured"):
        add("B", "medium", name, "no-time-machine", "No Time Machine backup configured",
            "The laptop that holds the repos, SSH keys and Keychain vault credentials has no backup destination.",
            "Point Time Machine at an external disk or a share.", "you")
    return facts


# ── cluster-wide ───────────────────────────────────────────────────────────
def eval_cluster(cl, inv):
    k, e, m, st, up, inf, repo = (cl.get(x, {}) for x in ("kube", "exposure", "metrics", "storage", "updates", "inference", "repo"))
    N = "cluster"
    for n in k.get("nodes", []):
        short = n["name"].split("-")[0]
        if not n["ready"]:
            dual = "dual-boot" in inv.get(short, {}).get("expect", "")
            add("W", "info" if dual else "critical", short, "node.notready",
                "Node is NotReady" + (" (dual-boot: probably in Windows)" if dual else ""), "", "Power it on / check k3s-agent.", "you")
        if n["pressure"]:
            add("W", "high", short, "node.pressure", f"Node reports {', '.join(n['pressure'])}", "", "Free the resource.", "claude")
    unmon = [n["name"].split("-")[0] for n in k.get("nodes", [])
             if n["name"].split("-")[0] not in m.get("per_node", {}) and m.get("per_node")]
    if unmon:
        add("W", "medium", N, "monitoring.node-missing", f"Prometheus is not scraping {', '.join(unmon)}",
            "No host metrics, so NodeDown, disk-full and memory alerts can never fire for it.",
            "Add the node to the `node` job in clusters/home/monitoring/config/prometheus.yml.", "claude")
    bad = k.get("pods_unhealthy", [])
    if bad:
        add("W", "medium", N, "pods.unhealthy", f"{len(bad)} pod(s) not healthy",
            "; ".join(f"{p['ns']}/{p['pod'].rsplit('-', 2)[0]} {p['reason'] or p['phase']}" for p in bad[:6]),
            "Read each pod's events and previous logs.", "claude")
    apps = [a for a in k.get("argo_apps", []) if a["health"] not in ("Healthy", "Suspended") or a["sync"] != "Synced"]
    if apps:
        add("W", "medium", N, "argo.unhealthy", f"{len(apps)} Argo CD app(s) not Synced/Healthy",
            ", ".join(f"{a['name']} ({a['sync']}/{a['health']})" for a in apps[:8]), "Open the app in Argo CD.", "claude")
    for a in m.get("alerts", []):
        if a["state"] == "firing":
            add("W", "high" if a["severity"] == "critical" else "medium", N, f"alert.{a['alert']}.{a['target']}",
                f"Alert firing: {a['alert']} - {a['target']}", f"Since {a['since']}.", "Follow the alert's runbook.", "claude")
    for r in m.get("restarts_24h", []):
        if r["n"] >= 10:
            add("W", "medium", N, f"restarts.{r['ns']}.{r['pod'].rsplit('-', 2)[0]}",
                f"{r['ns']}/{r['pod'].rsplit('-', 2)[0]} restarted {r['n']}× in 24 h",
                "Crash-looping slowly enough that the PodCrashLooping alert never fires.", "Read the previous container log.", "claude")
    if m.get("targets_down"):
        add("W", "low", N, "scrape.down", f"{len(m['targets_down'])} Prometheus scrape target(s) down",
            ", ".join(f"{t['job']} {t['instance']}" for t in m["targets_down"][:5]), "Remove dead targets or fix the exporter.", "claude")
    old_failed = [j for j in k.get("failed_jobs", []) if (j["age_d"] or 0) > 3]
    if len(old_failed) >= 5:
        add("W", "low", N, "jobs.stale-failed", f"{len(old_failed)} old failed Job objects lying around",
            "Oldest " + f"{max(j['age_d'] for j in old_failed):.0f} days; they clutter kubectl output and hide new failures.",
            "Delete failed Jobs older than a week; set ttlSecondsAfterFinished on the CronJobs.", "claude")
    susp = [c for c in k.get("cronjobs", []) if c["suspended"]]
    if susp:
        add("W", "low", N, "cron.suspended", f"{len(susp)} CronJob(s) suspended for {max((c['last_success_age_d'] or 0) for c in susp):.0f} days",
            ", ".join(c["name"] for c in susp), "Fix and resume them, or delete them.", "you")
    if not m.get("prometheus_reachable"):
        add("W", "high", N, "prometheus.down", "Prometheus is unreachable", "", "Check the monitoring namespace.", "claude")

    backups = [c for c in k.get("cronjobs", []) if "backup" in c["name"] and not c["suspended"]]
    stale = [c for c in backups if c["last_success_age_d"] is None or c["last_success_age_d"] > 1.5]
    lost = cl.get("kubectl_failed") or []
    if lost:
        add("W", "medium", N, "probe.kubectl-failed", f"{len(lost)} cluster listing(s) failed during the probe",
            "The API server did not answer: " + "; ".join(lost[:4]) + ". Checks built on them are skipped, not passed.",
            "Re-run the report; if it repeats, look at a3 load and the k3s database size.", "claude")
    if any("cronjobs" in x for x in lost):
        pass  # unknown, not "none": the list call failed
    elif not backups:
        add("B", "high", N, "backup.none", "No backup CronJobs found", "", "Restore the backup jobs.", "claude")
    elif stale:
        add("B", "high", N, "backup.stale", f"{len(stale)} of {len(backups)} backups have not succeeded in over 36 h",
            ", ".join(f"{c['name']} ({c['last_success_age_d']} d)" for c in stale), "Read the failed Job's log.", "claude")

    sa = [b for b in e.get("cluster_admin_bindings", []) if "helm-" not in b and "support-bundle" not in b]
    if sa:
        exposed = [x for x in e.get("tailnet_ingresses", []) if any(x.startswith(b.split("/")[-1].split("-")[0]) for b in sa)]
        add("C", "high", N, "rbac.cluster-admin-ui", "A web UI runs with full cluster-admin rights",
            "; ".join(sa) + (f". It is also published on the tailnet ({', '.join(exposed)})." if exposed else ""),
            "Bind it to the built-in view role and drop its tailnet ingress.", "claude")
    if e.get("tailnet_funnel"):
        add("C", "high", N, "tailnet.funnel", "Tailscale Funnel is publishing a service to the public internet", ", ".join(e["tailnet_funnel"]), "Remove the funnel annotation.", "claude")
    tv = e.get("trivy", {})
    if tv.get("critical", 0) > 0:
        top = "; ".join(f"{t['image'].split('/')[-1]} ({t['critical']} crit)" for t in tv.get("top", [])[:4])
        add("C", "high" if tv["critical"] >= 100 else "medium", N, "vulns.images",
            f"{tv['critical']} critical and {tv['high']:,} high CVEs across {tv['reports']} running images",
            f"Worst: {top}. Most clear by bumping to a current tag.", "Upgrade the worst five images (Renovate PRs where they exist).", "claude")
    if e.get("trivy_exposed_secrets"):
        add("C", "medium", N, "vulns.secrets-in-images", f"Image scanner flags {e['trivy_exposed_secrets']} possible secret(s) inside images built here",
            "Counted only in harbor.lan/apps and inference-club images, outside vendored dependencies (upstream test keys are ignored).",
            "Check each hit; rebuild without the secret and rotate anything real.", "claude")
    np = e.get("nodeports", [])
    if len(np) > 6:
        add("C", "medium", N, "exposure.nodeports", f"{len(np)} services open on every node's IP (NodePort)",
            "Each bypasses Traefik, TLS and any auth in front: " + ", ".join(s["name"] for s in np[:9]) + "…",
            "Delete the NodePort wherever a .lan ingress already exists.", "claude")
    total, cov = e.get("namespaces", 0), e.get("namespaces_with_netpol", 0)
    if total and cov / total < 0.25:
        add("C", "medium", N, "netpol.coverage", f"Only {cov} of {total} namespaces have a NetworkPolicy",
            "Any compromised pod can reach every database and secret store in the cluster.",
            "Default-deny + explicit allows on vaultwarden, external-secrets, forgejo, harbor and platform first.", "claude")
    lt = k.get("pod_security", {}).get("latest_tag", [])
    if len(lt) >= 5:
        add("C", "low", N, "images.unpinned", f"{len(lt)} running images use :latest or no tag",
            "Unpinned images change under you and cannot be tracked by Renovate: " + ", ".join(x.split(": ")[1].split("/")[-1] for x in lt[:6]) + "…",
            "Pin each to a version tag or digest.", "claude")
    if len(e.get("tailnet_ingresses", [])) > 12:
        add("C", "low", N, "tailnet.sprawl", f"{len(e['tailnet_ingresses'])} services published on the tailnet",
            "Each is a proxy pod and a tailnet device; the stated rule is 'only the handful you actually use remotely'.",
            "Prune the ones you never open from outside the house.", "you")
    if e.get("home_tls_days_left") is not None and e["home_tls_days_left"] < 30:
        add("C", "high", N, "tls.home-expiry", f"The *.lan certificate expires in {e['home_tls_days_left']} days", "", "Re-run scripts/lan-certs.sh.", "claude")
    if repo.get("possible_leaks"):
        add("C", "critical", N, "repo.leak", "Possible secret or tailnet name committed to the PUBLIC repo", "; ".join(repo["possible_leaks"][:3]), "Remove, rotate, and scrub history.", "claude")

    kv = next((n["kubelet"] for n in k.get("nodes", [])), "")
    ch = up.get("k3s_channels", {})
    minor = ".".join(kv.split(".")[:2])
    if kv and ch.get(minor) and ch[minor] != kv:
        behind = int(re.findall(r"\d+", ch[minor])[2]) - int(re.findall(r"\d+", kv)[2])
        stable = ch.get("stable", "")
        add("U", "medium" if behind >= 3 else "low", N, "k3s.version", f"k3s is {behind} patch release(s) behind ({kv} → {ch[minor]})",
            f"Stable channel is {stable}; patch releases carry the Kubernetes CVE fixes.", "Upgrade agents first, then a3 (scripts/install-k3s-*.sh).", "claude")
    prs = up.get("open_prs")
    if prs:
        deps = [p for p in prs if p["title"].startswith("chore(deps)")]
        if deps:
            oldest = max(p["age_d"] or 0 for p in deps)
            add("U", "medium" if oldest > 10 else "low", N, "renovate.backlog", f"{len(deps)} dependency PR(s) open, oldest {oldest:.0f} days",
                "; ".join(f"#{p['n']} {p['title'].replace('chore(deps): ', '')}" for p in deps[:5]), "Run the renovate-deps skill.", "claude")
    dep = up.get("dependabot", {})
    if dep.get("checked") and len(dep.get("disabled", [])) >= 3:
        add("U", "medium", N, "dependabot.disabled", f"Dependabot alerts are off on {len(dep['disabled'])} of {dep['checked']} active GitHub repos",
            "Including " + ", ".join(r.split("/")[1] for r in dep["disabled"][:5]) + ". Nobody is told when a dependency gets a CVE.",
            "Enable Dependabot alerts + security updates on each (one gh api call per repo).", "claude")
    crit = sum(r.get("critical", 0) + r.get("high", 0) for r in dep.get("repos", []))
    if crit:
        add("U", "high", N, "dependabot.alerts", f"{crit} critical/high Dependabot alerts open",
            "; ".join(f"{r['repo'].split('/')[1]}: {r.get('critical', 0)} crit, {r.get('high', 0)} high" for r in dep["repos"][:4]),
            "Merge the Dependabot security PRs.", "claude")

    deps = inf.get("deployments", [])
    down = [d for d in deps if d["want"] > 0 and d["ready"] < d["want"]]
    if down:
        add("I", "medium", N, "inference.unready", f"{len(down)} inference service(s) should be running but are not ready",
            ", ".join(f"{d['name']} on {d['box']}" for d in down), "Check the pod: usually VRAM contention or an image pull.", "claude")
    for label, val in (("club.lan", inf.get("club_lan", "")), ("inference.club", inf.get("inference_club_cloud", ""))):
        if not val.startswith(("200", "30")):
            add("I", "high", N, f"inference.{label}.down", f"{label} is not answering (HTTP {val.split(' ')[0] or 'timeout'})", "", "Check the front end and its ingress.", "claude")
    for a, v in inf.get("agents", {}).items():
        if v.get("registration_errors"):
            add("I", "medium", N, f"inference.agent.{a}", f"Agent {a} is failing to register", v.get("last_line", ""), "Check the backend URL and API key.", "claude")
    not_up = [c[0] for c in inf.get("cloud_containers", []) if len(c) > 1 and not c[1].startswith("Up")]
    if not_up:
        add("I", "high", "vps", "inference.cloud-containers", f"{len(not_up)} inference.club container(s) not running", ", ".join(not_up), "docker compose up -d on the VPS.", "claude")


def posture(raw, cl):
    """Standing controls: slow-moving, shown as a scorecard rather than nagged daily."""
    linux = {n: d for n, d in raw.items() if "security" in d and d.get("platform") != "macos"}
    cp = next((d["control_plane"] for d in linux.values() if d.get("control_plane")), {}) or {}
    e, k, up = cl.get("exposure", {}), cl.get("kube", {}), cl.get("updates", {})
    n = len(linux)
    count = lambda fn: sum(1 for d in linux.values() if fn(d))
    backups = [c for c in k.get("cronjobs", []) if "backup" in c["name"] and not c["suspended"]]
    fresh = [c for c in backups if (9 if c["last_success_age_d"] is None else c["last_success_age_d"]) <= 1.5]
    dep = up.get("dependabot", {})
    rows = [
        ("SSH is key-only", count(lambda d: d["security"].get("ssh_password_auth") == "no"), n),
        ("Automatic security updates on", count(lambda d: d["updates"].get("unattended_upgrades")), n),
        ("No security updates waiting", count(lambda d: not d["updates"].get("security_upgradable")), n),
        ("No reboot owed", count(lambda d: not d["updates"].get("reboot_required")), n),
        ("Kernel lockup guard armed", count(lambda d: d["crashes"].get("lockup_guard", {}).get("softlockup_panic") == "1"), n),
        ("Secure Boot enabled", count(lambda d: "enabled" in d["security"].get("secure_boot", "")), n),
        ("Wired uplink (servers)", count(lambda d: not d["network"].get("wifi")), n),
        ("Nightly backups succeeded", len(fresh), len(backups)),
        ("Namespaces with a NetworkPolicy", e.get("namespaces_with_netpol", 0), e.get("namespaces", 0)),
        ("Namespaces enforcing Pod Security", e.get("namespaces_with_psa", 0), e.get("namespaces", 0)),
        ("GitHub repos with Dependabot alerts", dep.get("checked", 0) - len(dep.get("disabled", [])), dep.get("checked", 0)),
        ("Kubernetes Secrets encrypted at rest", 0 if "Disabled" in (cp.get("secrets_encryption") or "Disabled") else 1, 1),
        ("Highly-available control plane", 0 if cp.get("datastore") == "sqlite" else 1, 1),
        ("No cluster-admin web UI", 0 if [b for b in e.get("cluster_admin_bindings", []) if "helm-" not in b and "support" not in b] else 1, 1),
        ("No public tunnels / funnels", 0 if (e.get("tailnet_funnel") or any("cloudflared" in d["security"].get("remote_access_daemons", []) for d in linux.values())) else 1, 1),
    ]
    return [{"control": c, "have": h, "of": o} for c, h, o in rows]


def main(run):
    raw = {os.path.basename(p)[:-5]: json.load(open(p)) for p in glob.glob(f"{run}/raw/*.json")}
    cluster = raw.pop("cluster", {})
    inv = {}
    for line in open(f"{run}/raw/inventory.tsv"):
        if line.strip() and not line.startswith("#"):
            p = (line.rstrip("\n").split("\t") + [""] * 5)[:5]
            inv[p[0]] = {"ssh": p[1], "profile": p[2], "role": p[3], "expect": p[4]}
    computers = {}
    for name, meta in inv.items():
        d = raw.get(name, {"unreachable": True})
        if d.get("skipped"):
            add("S", "info", name, "skipped", "Not probed in this run", d.get("reason", "")[:120],
                "Run the report from the Mac to include it.", "claude")
            facts = {"unreachable": True, "skipped": True}
        elif d.get("unreachable"):
            dual = "dual-boot" in meta["expect"]
            add("S", "info" if dual else "high", name, "unreachable",
                "Offline" + (" (dual-boot: probably in Windows)" if dual else " - could not be probed"), d.get("error", "")[:120],
                "Power it on / check SSH.", "you")
            facts = {"unreachable": True}
        elif meta["profile"] == "mac":
            facts = eval_mac(name, d)
        else:
            facts = eval_linux(name, d, meta, cluster)
        computers[name] = {**meta, "facts": facts}
    eval_cluster(cluster, inv)

    findings.sort(key=lambda f: (SEV_ORDER.index(f["severity"]), f["group"], f["node"]))
    # Compare with the previous run and attach tracked Forgejo issues.
    runs = sorted(d for d in glob.glob(os.path.join(os.path.dirname(run.rstrip("/")), "*")) if os.path.isdir(d))
    # Baseline = the last run that was actually rendered (has report.pdf), so a
    # re-collect that was never published doesn't hide what changed since the
    # report Brian last read.
    prev_dirs = [d for d in runs if d < run.rstrip("/") and os.path.exists(f"{d}/findings.json")
                 and os.path.exists(f"{d}/report.pdf")]
    prev = json.load(open(f"{prev_dirs[-1]}/findings.json")) if prev_dirs else None
    prev_ids = {f["id"]: f for f in prev["findings"]} if prev else {}
    track_path = os.path.join(os.path.dirname(os.path.dirname(run.rstrip("/"))), "tracking.json")
    tracking = json.load(open(track_path)) if os.path.exists(track_path) else {}
    for f in findings:
        f["state"] = "new" if prev and f["id"] not in prev_ids else ("open" if prev else "first-run")
        if f["id"] in tracking:
            f["issue"] = tracking[f["id"]].get("issue")
    # A machine that wasn't probed this time (off, unreachable, skipped) didn't
    # get its findings fixed: don't count them as resolved.
    unprobed = {n for n, c in computers.items() if c["facts"].get("unreachable")}
    resolved = [f for i, f in prev_ids.items()
                if i not in {x["id"] for x in findings} and f.get("node") not in unprobed] if prev else []

    worst = {}
    for f in findings:
        if f["severity"] != "info":
            cur = worst.get(f["node"])
            if cur is None or SEV_ORDER.index(f["severity"]) < SEV_ORDER.index(cur):
                worst[f["node"]] = f["severity"]
    for name, c in computers.items():
        c["status"] = "offline" if c["facts"].get("unreachable") else worst.get(name, "ok")
        c["counts"] = {s: sum(1 for f in findings if f["node"] == name and f["severity"] == s) for s in SEV_ORDER}
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in SEV_ORDER}
    groups = {g: {"title": t, "counts": {s: sum(1 for f in findings if f["group"] == g and f["severity"] == s) for s in SEV_ORDER},
                  "claude": sum(1 for f in findings if f["group"] == g and f["who"] == "claude" and f["severity"] != "info"),
                  "you": sum(1 for f in findings if f["group"] == g and f["who"] == "you" and f["severity"] != "info")}
              for g, t in GROUPS.items()}
    out = {
        "run": os.path.basename(run.rstrip("/")), "generated_at": time.time(),
        "previous_run": os.path.basename(prev_dirs[-1]) if prev_dirs else None,
        "counts": counts, "groups": groups, "computers": computers, "findings": findings,
        "resolved_since_previous": [{"id": f["id"], "title": f["title"], "node": f["node"], "severity": f["severity"]} for f in resolved],
        "posture": posture({**raw}, cluster),
        "cluster": {
            "nodes": cluster.get("kube", {}).get("nodes", []), "pods_total": cluster.get("kube", {}).get("pods_total"),
            "argo_apps": len(cluster.get("kube", {}).get("argo_apps", [])),
            "alerts_firing": len([a for a in cluster.get("metrics", {}).get("alerts", []) if a["state"] == "firing"]),
            "alert_minutes_24h": cluster.get("metrics", {}).get("alert_minutes_24h", {}),
            "alert_minutes_7d": cluster.get("metrics", {}).get("alert_minutes_7d", {}),
            "per_node": cluster.get("metrics", {}).get("per_node", {}),
            "gatus": cluster.get("storage", {}).get("gatus", []),
            "kubectl_mode": cluster.get("kube", {}).get("kubectl_mode"),
            "trivy": cluster.get("exposure", {}).get("trivy", {}),
            "tailnet_ingresses": cluster.get("exposure", {}).get("tailnet_ingresses", []),
            "health_issues_open": cluster.get("updates", {}).get("health_issues_open", []),
            "health_issues_closed": cluster.get("updates", {}).get("health_issues_closed", []),
        },
        "inference": {**cluster.get("inference", {}), "vram_by_pod": cluster.get("metrics", {}).get("vram_by_pod", [])},
    }
    json.dump(out, open(f"{run}/findings.json", "w"), indent=1)
    print(f"{len(findings)} findings: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))
    for g, v in groups.items():
        c = v["counts"]
        print(f"  [{g}] {v['title']:<22} crit {c['critical']} high {c['high']} med {c['medium']} low {c['low']}   (claude {v['claude']} / you {v['you']})")
    if prev:
        print(f"vs {out['previous_run']}: {sum(1 for f in findings if f['state'] == 'new')} new, {len(resolved)} resolved")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else open(os.path.join(os.environ.get("TMPDIR", "/tmp"), "cluster-health-last-run")).read().strip())
