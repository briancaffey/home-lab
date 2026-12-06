#!/usr/bin/env bash
# health-probe-install.sh — let Hermes run the cluster health probe, and nothing else.
#
# The health report (.claude/skills/cluster-health) normally runs from the Mac,
# which pipes node_probe.py into `ssh <node> sudo -n python3 -`. For Hermes
# (pod on x1) to run the same report, it gets its own SSH key, and this script
# pins that key on every machine to a forced command:
#
#   restrict,command="/usr/local/lib/cluster-health/ssh-dispatch" ssh-ed25519 … hermes-cluster-health-probe
#
# `restrict` = no shell, no pty, no port/agent/X11 forwarding. The dispatcher
# ignores whatever the client sends and only runs:
#   - the read-only node probe, from a root-owned copy installed here
#     (the stdin script the client pipes in is never executed)
#   - `docker ps -a` (names + status), which cluster_probe.py asks of the VPS
# Anything else is refused. So the key can read health data and nothing more.
#
# The private key lives only in the in-cluster Secret hermes/hermes-health-probe
# (mounted into Hermes at /etc/health-probe). The public key is committed:
# clusters/home/hermes/health-probe/id_ed25519.pub.
#
# Re-run after node_probe.py changes, so the installed copy matches git:
#   scripts/health-probe-install.sh               # every machine in inventory.tsv
#   scripts/health-probe-install.sh a1 x1         # just these
# Undo on a machine: delete the `hermes-cluster-health-probe` line from
# ~/.ssh/authorized_keys and remove /usr/local/lib/cluster-health.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SKILL="$ROOT/.claude/skills/cluster-health"
PUB="$ROOT/clusters/home/hermes/health-probe/id_ed25519.pub"
[ -s "$PUB" ] || { echo "missing $PUB" >&2; exit 1; }

if [ $# -eq 0 ]; then
  set -- $(awk -F'\t' '!/^#/ && $2 != "local" && NF {print $2}' "$SKILL/inventory.tsv")
fi

DISPATCH='#!/bin/sh
# Forced command for the hermes-cluster-health-probe SSH key (scripts/health-probe-install.sh).
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin; export PATH
SUDO="sudo -n"; [ "$(id -u)" = 0 ] && SUDO=
case "$SSH_ORIGINAL_COMMAND" in
  "sudo -n python3 -"|probe)
    exec $SUDO /usr/bin/python3 /usr/local/lib/cluster-health/node_probe.py ;;
  "docker ps -a --format"*)
    exec $SUDO docker ps -a --format "{{.Names}}\t{{.Status}}" ;;
  *)
    echo "cluster-health probe key: command not allowed" >&2; exit 1 ;;
esac'

for host in "$@"; do
  printf '%s: ' "$host"
  # 1) probe + dispatcher, root-owned, not writable by the login user
  { printf '%s\n' "$DISPATCH" | base64; echo ---; base64 < "$SKILL/scripts/node_probe.py"; } |
  ssh -o BatchMode=yes -o ConnectTimeout=10 "$host" 'set -e
    IN=$(cat); D=/usr/local/lib/cluster-health
    S="sudo -n"; [ "$(id -u)" = 0 ] && S=
    $S mkdir -p $D
    printf "%s" "$IN" | sed -n "1,/^---$/p" | sed "\$d" | base64 -d | $S tee $D/ssh-dispatch >/dev/null
    printf "%s" "$IN" | sed -n "/^---$/,\$p" | sed 1d | base64 -d | $S tee $D/node_probe.py >/dev/null
    $S chown -R root:root $D; $S chmod 755 $D $D/ssh-dispatch; $S chmod 644 $D/node_probe.py
    $S python3 -m py_compile $D/node_probe.py && $S rm -rf $D/__pycache__'
  # 2) the pinned key line (replace any older copy)
  line="restrict,command=\"/usr/local/lib/cluster-health/ssh-dispatch\" $(cat "$PUB")"
  printf '%s\n' "$line" | ssh -o BatchMode=yes "$host" 'set -e
    L=$(cat); mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys
    grep -v "hermes-cluster-health-probe" ~/.ssh/authorized_keys > ~/.ssh/authorized_keys.new || true
    printf "%s\n" "$L" >> ~/.ssh/authorized_keys.new
    chmod 600 ~/.ssh/authorized_keys.new && mv ~/.ssh/authorized_keys.new ~/.ssh/authorized_keys'
  echo installed
done
