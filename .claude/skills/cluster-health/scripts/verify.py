#!/usr/bin/env python3
"""Re-measure specific findings after a fix: is each one gone?

  verify.py <finding-id> [<finding-id>...]

Re-probes only the machines those findings live on (plus the cluster probe
when an id starts with `cluster.`), re-evaluates, and prints FIXED or STILL
OPEN per id with the current title. Exit code 1 if anything is still open.
Uses the last full run for every machine it did not re-probe.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ids = sys.argv[1:]
if not ids:
    sys.exit(__doc__)
last = open(os.path.join(os.environ.get("TMPDIR", "/tmp"), "cluster-health-last-run")).read().strip()
tmp = tempfile.mkdtemp(prefix="ch-verify-")
shutil.copytree(f"{last}/raw", f"{tmp}/raw")
nodes = {i.split(".")[0] for i in ids}
inv = {}
for line in open(f"{HERE}/../inventory.tsv"):
    if line.strip() and not line.startswith("#"):
        p = line.rstrip("\n").split("\t")
        inv[p[0]] = p[1]
procs = []
for n in nodes:
    out = open(f"{tmp}/raw/{n}.json", "w")
    if n == "cluster":
        procs.append(subprocess.Popen([sys.executable, f"{HERE}/cluster_probe.py"], stdout=out, stderr=subprocess.DEVNULL))
    elif inv.get(n) == "local":
        procs.append(subprocess.Popen([sys.executable, f"{HERE}/mac_probe.py"], stdout=out))
    elif n in inv:
        procs.append(subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", inv[n], "sudo -n python3 -"],
                                      stdin=open(f"{HERE}/node_probe.py"), stdout=out, stderr=subprocess.DEVNULL))
for p in procs:
    p.wait()
subprocess.run([sys.executable, f"{HERE}/evaluate.py", tmp], stdout=subprocess.DEVNULL, check=True)
now = {f["id"]: f for f in json.load(open(f"{tmp}/findings.json"))["findings"]}
open_count = 0
for i in ids:
    if i in now:
        open_count += 1
        print(f"STILL OPEN  {i}: {now[i]['title']}")
    else:
        print(f"FIXED       {i}")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if open_count else 0)
