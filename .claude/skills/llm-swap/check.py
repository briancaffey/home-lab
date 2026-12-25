#!/usr/bin/env python3
"""Which model does every caller of the spark-llm slot name? Read-only.

    python3 check.py [expected-model-id]     exit 1 if any place disagrees
"""
import glob, json, os, re, subprocess, sys

REMOTE = r'''
import json, subprocess
def k(*a, stdin=None):
    r = subprocess.run(["sudo", "-n", "k3s", "kubectl", *a], capture_output=True, text=True, input=stdin, timeout=60)
    return r.stdout.strip()
o = {}
o["slot"] = k("-n", "inference-club", "exec", "deploy/spark-llm", "--", "python3", "-c",
  "import json,urllib.request as u; print(' '.join(m['id'] for m in json.load(u.urlopen('http://localhost:8000/v1/models',timeout=9))['data']))")
o["club"] = k("-n", "inference-club", "get", "svc", "spark-llm", "-o", r"jsonpath={.metadata.annotations.inference-club\.com/models}")
o["litellm"] = k("-n", "observability", "get", "cm", "litellm-config", "-o", r"jsonpath={.data.config\.yaml}")
o["hnfm"] = k("-n", "hnfm", "get", "cm", "hnfm-env", "-o", "json")
for name, d, var in (("firecrawl", "firecrawl-api", "MODEL_NAME"), ("flux", "flux3-klein-4090", "PUP_MODEL")):
    o[name] = k("-n", "inference-club", "get", "deploy", d, "-o", 'jsonpath={.spec.template.spec.containers[0].env[?(@.name=="%s")].value}' % var)
o["hermes"] = k("-n", "hermes", "exec", "deploy/hermes", "-c", "hermes", "--", "sh", "-c",
  "grep -HE '^  default: ' /opt/data/config.yaml /opt/data/profiles/*/config.yaml")
o["webui"] = k("-n", "open-webui", "exec", "-i", "open-webui-0", "-c", "open-webui", "--", "python3", "-", stdin="""
import sqlite3, json
c = sqlite3.connect("file:/app/backend/data/webui.db?mode=ro", uri=True)
g = lambda n: json.loads(c.execute("select value from config where key=?", (n,)).fetchone()[0])
print(json.dumps({"default": [json.loads(r[0] or "[]") for r in c.execute("select json_extract(settings,'$.ui.models') from user")],
  "connections": [[u, (g("openai.api_configs").get(str(i)) or {}).get("model_ids")] for i, u in enumerate(g("openai.api_base_urls"))]}))
""")
print(json.dumps(o))
'''

r = subprocess.run(["ssh", "a3", "python3", "-"], input=REMOTE, capture_output=True, text=True, timeout=150)
if r.returncode:
    sys.exit("couldn't read the cluster through a3:\n" + r.stderr[-600:])
o = json.loads(r.stdout)
want = sys.argv[1] if len(sys.argv) > 1 else (o["slot"].split() or [""])[0]
if not want:
    sys.exit("nothing is loaded in the slot; pass the model id you expect")
bad = 0


def line(place, value, ok):
    global bad
    bad += not ok
    print(f"{'ok   ' if ok else 'WRONG'} {place:34} {value or '(nothing)'}")


print(f"expecting: {want}\n")
line("slot (spark-llm)", o["slot"], want in o["slot"].split())
ids = re.findall(r"id: *(\S+)", o["club"])
line("Inference Club", " ".join(ids), want in ids)
routes = re.findall(r"model_name: (\S+)\n\s+litellm_params:\n\s+model: openai/(\S+)\n\s+api_base: http://spark-llm\.", o["litellm"])
for name, model in routes:
    line(f"LiteLLM route {name}", model, model == want)
line("LiteLLM route with its own name", " ".join(n for n, _ in routes), want in [n for n, _ in routes])
w = json.loads(o["webui"] or '{"default":[],"connections":[]}')
line("Open WebUI default", str(w["default"]), bool(w["default"]) and all(d == [want] for d in w["default"]))
for url, models in w["connections"]:
    if "litellm" in url:
        line("Open WebUI picker", str(models), not models or want in models)
for l in o["hermes"].splitlines():
    path, model = re.match(r"(.*?):\s+default: *(\S+)", l).groups()
    name = path.split("/")[-2] if "profiles" in path else "main"
    # `minimal` is meant to use NVIDIA's hosted model.
    line(f"Hermes in the cluster: {name}", model, model == want or name == "minimal")
env = json.loads(o["hnfm"] or "{}").get("data", {})
for v in ("LLM_MODEL", "TRIAGE_LLM_MODEL", "LLM_VISION_MODEL"):
    line(f"hn.fm {v}", env.get(v), env.get(v) == want)
line("Firecrawl", o["firecrawl"], o["firecrawl"] == want)
line("FLUX prompt rewriter", o["flux"], o["flux"] == want)
home = os.path.expanduser("~/.hermes/")
for p in [home + "config.yaml", *sorted(glob.glob(home + "profiles/*/config.yaml"))]:
    s = open(p).read()
    m = re.search(r"^model:\n(?:  .*\n)*?  default: *(\S+)", s, re.M)
    name = p[len(home):].replace("/config.yaml", "").replace("config.yaml", "main")
    local = re.search(r"^  - name: spark-llm\n(?:    .*\n)*?    model: *(\S+)", s, re.M)
    if local:
        line(f"Hermes on the Mac: {name}, spark-llm", local[1], local[1] == want)
    elif m and re.search(r"^  base_url: *\S*(club\.lan|192\.168\.6\.19)", s, re.M):
        line(f"Hermes on the Mac: {name}", m[1], m[1] == want)
print(f"\n{'all places agree' if not bad else str(bad) + ' to fix; see SKILL.md'}")
sys.exit(bool(bad))
