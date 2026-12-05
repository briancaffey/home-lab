#!/usr/bin/env python3
"""Tie report findings to Forgejo issues so fixes can be measured.

  track.py open  <finding-id> [<finding-id>...] --title T --body-file F
        one issue (label: health) covering those finding IDs
  track.py note  <issue#> --body-file F          add a progress comment
  track.py close <issue#> --body-file F          comment with before/after, close
  track.py list                                  tracked findings and their issues

The mapping lives in tracking.json at the root of the reports repo; evaluate.py
reads it, so the next report shows the issue number beside each finding and
drops the finding once the check passes.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

API = "https://forgejo.lan/api/v1/repos/brian/home-lab"
REPORTS = os.environ.get("CH_REPORTS_DIR", os.path.expanduser("~/git/cluster-health-reports"))
TRACK = os.path.join(REPORTS, "tracking.json")


def token():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=forgejo.lan\n\n",
                       capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    m = re.search(r"^password=(.+)$", p.stdout, re.M)
    if not m:
        sys.exit("no Forgejo credential in the git credential helper")
    return m.group(1)


def api(method, path, payload=None):
    cmd = ["curl", "-sk", "-m", "30", "-X", method, "-H", f"Authorization: token {token()}",
           "-H", "Content-Type: application/json", API + path]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except Exception:
        sys.exit(f"Forgejo API error on {method} {path}: {out[:200]}")


def load():
    return json.load(open(TRACK)) if os.path.exists(TRACK) else {}


def save(t):
    json.dump(t, open(TRACK, "w"), indent=1, sort_keys=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["open", "note", "close", "list"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--title")
    ap.add_argument("--body-file")
    a = ap.parse_args()
    body = open(a.body_file).read() if a.body_file else ""
    t = load()
    if a.cmd == "list":
        for fid, v in sorted(t.items(), key=lambda kv: kv[1]["issue"]):
            print(f"#{v['issue']:<5} {v['state']:<7} {fid}")
        return
    if a.cmd == "open":
        labels = [l["id"] for l in api("GET", "/labels?limit=100") if l["name"] == "health"]
        ids = "\n".join(f"- `{i}`" for i in a.args)
        issue = api("POST", "/issues", {"title": a.title, "labels": labels,
                                        "body": f"{body}\n\n**Report finding IDs**\n{ids}\n"})
        for fid in a.args:
            t[fid] = {"issue": issue["number"], "state": "open", "opened": time.strftime("%Y-%m-%d")}
        save(t)
        print(f"opened #{issue['number']}: https://forgejo.lan/brian/home-lab/issues/{issue['number']}")
        return
    n = int(a.args[0])
    api("POST", f"/issues/{n}/comments", {"body": body})
    if a.cmd == "close":
        api("PATCH", f"/issues/{n}", {"state": "closed"})
        for v in t.values():
            if v["issue"] == n:
                v["state"], v["closed"] = "closed", time.strftime("%Y-%m-%d")
        save(t)
    print(f"{'closed' if a.cmd == 'close' else 'commented on'} #{n}")


if __name__ == "__main__":
    main()
