#!/usr/bin/env bash
# Connect the local `openshell` CLI to the cluster gateway.
#   1. port-forward svc/openshell to 127.0.0.1:18080 (kept running in background)
#   2. copy the mTLS client certificate out of the cluster (once)
#   3. register the gateway as "homelab" and select it
# The client key is the admin credential for the gateway: it stays in
# ~/.config/openshell (mode 600) and is never committed.
# Usage: scripts/cli-connect.sh            (KUBECTL="kubectl --server …" to override)
set -euo pipefail
KUBECTL=${KUBECTL:-kubectl}
NAME=${OPENSHELL_GATEWAY_NAME:-homelab}
PORT=${OPENSHELL_LOCAL_PORT:-18080}
DIR="$HOME/.config/openshell/gateways/$NAME/mtls"

if ! pgrep -f "port-forward svc/openshell $PORT:8080" >/dev/null; then
  nohup $KUBECTL -n openshell port-forward svc/openshell "$PORT:8080" >/tmp/openshell-port-forward.log 2>&1 &
  sleep 3
fi

mkdir -p "$DIR"
chmod 700 "$DIR"
$KUBECTL -n openshell get secret openshell-client-tls -o 'jsonpath={.data.ca\.crt}'  | base64 -d > "$DIR/ca.crt"
$KUBECTL -n openshell get secret openshell-client-tls -o 'jsonpath={.data.tls\.crt}' | base64 -d > "$DIR/tls.crt"
$KUBECTL -n openshell get secret openshell-client-tls -o 'jsonpath={.data.tls\.key}' | base64 -d > "$DIR/tls.key"
chmod 600 "$DIR/tls.key"

openshell gateway list 2>/dev/null | grep -q "$NAME" || openshell gateway add "https://127.0.0.1:$PORT" --local --name "$NAME"
openshell gateway select "$NAME"
openshell status
