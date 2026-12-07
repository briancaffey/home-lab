#!/usr/bin/env python3
"""Context briefing for a health report written by Hermes.

Printed by `hermes-report.sh collect` after the findings. It gives the model
what a reader of the report already knows and the findings alone don't say:
exact counts to copy, the previous report's story, hands-on changes made
outside git (ops-log.md in the reports repo), recent commits, open health
issues, and the cluster's known constraints from CLAUDE.md.

  hermes_context.py <run-dir> <home-lab-checkout>
Read-only. FORGEJO_TOKEN (env) is used for the issue list if present.
"""
import collections
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.request

run, homelab = sys.argv[1].rstrip("/"), sys.argv[2]
reports = os.path.dirname(os.path.dirname(run))
f = json.load(open(f"{run}/findings.json"))
items = f["findings"]


def section(title):
    print(f"\n-- {title} --")


print("\n================ CONTEXT (read before judging the findings) ================")
try:
    import datetime as dt
    print("Generated:", dt.datetime.fromtimestamp(float(f.get("generated_at")), dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
          "(all times below are UTC)")
except Exception:
    print("Generated:", f.get("generated_at", ""))

section("Exact numbers (copy these, never recount)")
print("findings by severity:", f.get("counts"))
fix = collections.Counter(x["group"] for x in items if x.get("who") == "claude")
print("Claude-fixable per group:", dict(sorted(fix.items())))
unreach = [x["node"] for x in items if x["id"].endswith(".unreachable")]
if unreach:
    print("not probed this run:", ", ".join(unreach),
          "(a machine that is unreachable now may have been down only minutes: say 'unreachable at report time', not a duration)")

prev = f.get("previous_run")
section(f"Previous report: {prev or 'none'}")
p = os.path.join(reports, "runs", prev or "-", "narrative.json")
if prev and os.path.exists(p):
    n = json.load(open(p))
    print("headline:", n.get("headline"))
    for d in n.get("do_first", []):
        print("  do-first:", d.get("title"))
    print("'new' and 'resolved' in the findings are relative to this report; name it by its date.")
else:
    print("(no narrative saved for it)")

section("Hands-on changes outside git (ops-log.md, newest last)")
log = os.path.join(reports, "ops-log.md")
lines = [l.rstrip() for l in open(log)] if os.path.exists(log) else []
print("\n".join([l for l in lines if l.startswith("- ")][-15:]) or "(none)")

section("home-lab commits, last 72 h (newest first)")
out = subprocess.run(["git", "-C", homelab, "log", "--since=72.hours", "--date=format-local:%m-%d %H:%M",
                      "--format=%cd  %s"], capture_output=True, text=True, env={**os.environ, "TZ": "UTC"}).stdout.strip()
print("\n".join(out.splitlines()[:30]) or "(none)")

section("Open 'health' issues in Forgejo")
try:
    ctx = ssl.create_default_context(cafile="/etc/mkcert/rootCA.pem") if os.path.exists(
        "/etc/mkcert/rootCA.pem") else ssl._create_unverified_context()
    req = urllib.request.Request(
        "https://forgejo.lan/api/v1/repos/brian/home-lab/issues?state=open&labels=health&type=issues&limit=30",
        headers={"Authorization": f"token {os.environ['FORGEJO_TOKEN']}"} if os.environ.get("FORGEJO_TOKEN") else {})
    issues = json.load(urllib.request.urlopen(req, context=ctx, timeout=20))
    print("\n".join(f"#{i['number']} {i['title']}" for i in issues) or "(none)")
except Exception as e:
    print(f"(could not list issues: {type(e).__name__})")

section("Known constraints (from CLAUDE.md)")
md = open(os.path.join(homelab, "CLAUDE.md")).read()
m = re.search(r"\*\*Network paths:\*\*.*?(?=\n## )", md, re.S)
print(m.group(0).strip() if m else "(section not found)")
print("=============================================================================")
