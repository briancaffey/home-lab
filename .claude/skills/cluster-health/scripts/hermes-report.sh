#!/usr/bin/env bash
# hermes-report.sh — run the cluster health report from the Hermes pod.
#
# Same scripts Claude runs on the Mac; this only supplies what the pod lacks:
# fresh clones, credentials fetched at time of use (never written to disk),
# and a run name ending in -hermes so its reports are easy to tell apart.
#
#   hermes-report.sh collect     # pull repos, probe everything, grade → prints the run dir + summary
#   hermes-report.sh render      # report.html + report.pdf for the last run (after narrative.json)
#   hermes-report.sh publish     # Paperless + private Forgejo repo
#
# Node access: SSH key /etc/health-probe/id_ed25519, which every machine pins
# to the read-only probe (scripts/health-probe-install.sh). The Mac can't be
# reached from the cluster and shows up as "not probed".
set -euo pipefail
GIT_ROOT=/opt/data/git
HOMELAB=$GIT_ROOT/home-lab
REPORTS=$GIT_ROOT/cluster-health-reports
S=$HOMELAB/.claude/skills/cluster-health/scripts
LAST=${TMPDIR:-/tmp}/cluster-health-last-run
export CH_REPORTS_DIR=$REPORTS

git_auth() { # forgejo-gitops can read home-lab and push to cluster-health-reports
  local tok; tok=$(vault-secret forgejo-gitops)
  [ -n "$tok" ] || { echo "vault-secret forgejo-gitops returned nothing" >&2; exit 1; }
  export GIT_CONFIG_COUNT=2 \
    GIT_CONFIG_KEY_0=http.extraHeader GIT_CONFIG_VALUE_0="Authorization: Basic $(printf 'hermes:%s' "$tok" | base64 -w0)" \
    GIT_CONFIG_KEY_1=http.sslCAInfo GIT_CONFIG_VALUE_1=/etc/mkcert/rootCA.pem \
    GIT_AUTHOR_NAME="Hermes (cluster-health)" GIT_AUTHOR_EMAIL="hermes@hermes.lan" \
    GIT_COMMITTER_NAME="Hermes (cluster-health)" GIT_COMMITTER_EMAIL="hermes@hermes.lan"
}

sync_repo() { # url dir
  if [ -d "$2/.git" ]; then git -C "$2" pull -q --ff-only; else git clone -q "$1" "$2"; fi
}

case "${1:-}" in
  collect)
    git_auth; mkdir -p $GIT_ROOT
    sync_repo https://forgejo.lan/brian/home-lab.git "$HOMELAB"
    sync_repo https://forgejo.lan/brian/cluster-health-reports.git "$REPORTS"
    export FORGEJO_TOKEN; FORGEJO_TOKEN=$(vault-secret forgejo-api)
    RUN=$REPORTS/runs/$(date +%Y-%m-%d-%H%M)-hermes
    "$S/collect.sh" "$RUN"
    "$S/evaluate.py" "$RUN"
    python3 - "$RUN" <<'EOF'
import json, sys
run = sys.argv[1]
f = json.load(open(f"{run}/findings.json"))
items = f.get("findings", f) if isinstance(f, dict) else f
print(f"\nRUN DIR: {run}")
print("Write the narrative to:", f"{run}/narrative.json")
order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
for x in sorted(items, key=lambda x: order.get(x.get("severity"), 9)):
    if x.get("severity") in ("critical", "high", "medium"):
        print(f'[{x["severity"]}] group {x.get("group")} · {x.get("id")} ({x.get("who")}): {x.get("title")} — {x.get("evidence","")[:160]} | fix: {x.get("fix","")[:100]} | state: {x.get("state","")}')
if isinstance(f, dict):
    print("counts:", f.get("counts")); print("previous run:", f.get("previous_run"))
    print("resolved since previous:", f.get("resolved_since_previous", [])[:15])
EOF
    python3 "$S/hermes_context.py" "$RUN" "$HOMELAB"
    ;;
  render)
    RUN=$(cat "$LAST")
    [ -f "$RUN/narrative.json" ] || { echo "write $RUN/narrative.json first" >&2; exit 1; }
    python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$RUN/narrative.json"
    "$S/render.py" "$RUN"
    ;;
  publish)
    git_auth
    export PAPERLESS_TOKEN; PAPERLESS_TOKEN=$(vault-secret paperless-api)
    "$S/publish.sh" "$(cat "$LAST")"
    ;;
  *) echo "usage: $0 collect|render|publish" >&2; exit 2 ;;
esac
