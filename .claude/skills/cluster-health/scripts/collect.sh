#!/usr/bin/env bash
# Collect raw health data for every computer + the cluster, in parallel.
#   scripts/collect.sh [run-dir]
# Writes <run-dir>/raw/<name>.json (one per inventory row) and cluster.json.
# Read-only everywhere. A box that is off or unreachable gets
# {"unreachable": true} so the report can say so instead of failing.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPORTS="${CH_REPORTS_DIR:-$HOME/git/cluster-health-reports}"
RUN="${1:-$REPORTS/runs/$(date +%Y-%m-%d-%H%M)}"
mkdir -p "$RUN/raw"
echo "run dir: $RUN"

probe() { # name ssh
  local name="$1" target="$2" out="$RUN/raw/$1.json" t0=$SECONDS
  if [ "$target" = local ] && [ "$(uname)" != Darwin ]; then
    # Run from Hermes (or any non-Mac host): the Mac can't be probed remotely.
    printf '{"skipped": true, "reason": "not probed: report ran on %s, not on the Mac"}\n' "$(hostname)" > "$out"
    echo "  $name: skipped (not on the Mac)"; return
  elif [ "$target" = local ]; then
    python3 "$HERE/mac_probe.py" > "$out" 2> "$RUN/raw/$name.err"
  else
    ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=15 "$target" \
      sudo -n python3 - < "$HERE/node_probe.py" > "$out" 2> "$RUN/raw/$name.err"
  fi
  if ! python3 -c "import json,sys; json.load(open(sys.argv[1]))" "$out" 2>/dev/null; then
    printf '{"unreachable": true, "error": %s}\n' \
      "$(head -c 300 "$RUN/raw/$name.err" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')" > "$out"
    echo "  $name: UNREACHABLE"
  else
    echo "  $name: ok ($((SECONDS - t0))s)"
  fi
  [ -s "$RUN/raw/$name.err" ] || rm -f "$RUN/raw/$name.err"
}

while IFS=$'\t' read -r name target _rest; do
  case "$name" in ''|\#*) continue ;; esac
  probe "$name" "$target" &
done < "$HERE/../inventory.tsv"

( python3 "$HERE/cluster_probe.py" > "$RUN/raw/cluster.json" 2> "$RUN/raw/cluster.err" \
    && echo "  cluster: ok" || echo "  cluster: FAILED (see raw/cluster.err)" ) &
wait
cp "$HERE/../inventory.tsv" "$RUN/raw/inventory.tsv"
echo "$RUN" > "${TMPDIR:-/tmp}/cluster-health-last-run"
echo "done: $RUN"
