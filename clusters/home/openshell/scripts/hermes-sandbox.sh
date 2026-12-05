#!/usr/bin/env bash
# Create (or re-create) the sandboxed Hermes agent on the cluster OpenShell
# gateway. Run from clusters/home/openshell after scripts/cli-connect.sh.
#
#   scripts/hermes-sandbox.sh            create if missing
#   scripts/hermes-sandbox.sh --recreate delete the sandbox first (its /sandbox
#                                        volume is deleted with it!)
#
# What it sets up, in order:
#   1. hermes-sandbox-secrets (ns openshell-helpers): the API bearer key and
#      dashboard login for this Hermes. Generated once; copy them into
#      Vaultwarden. These are INBOUND secrets Hermes itself must know, so they
#      are the only real secrets inside the sandbox.
#   2. openshell-gateway-ca ConfigMap for the hermes-bridge (public cert only).
#   3. The `litellm` provider: the LiteLLM key is read from the hermes-secrets
#      Secret (synced from Vaultwarden by External Secrets) and handed to
#      OpenShell, which injects it on the wire. It never enters the sandbox.
#   4. The sandbox itself, with hermes/policy.yaml and hermes/boot.sh.
#   5. Skills from hermes/skills/ (how the sandbox works, for the agent).
#   6. Two sandbox services (api, dash) that the hermes-bridge fronts.
set -euo pipefail
cd "$(dirname "$0")/.."
KUBECTL=${KUBECTL:-kubectl}
NAME=hermes
IMAGE=docker.io/nousresearch/hermes-agent:v0.23.1
NODE=a3

if [ "${1:-}" = "--recreate" ]; then
  openshell sandbox delete "$NAME" || true
fi

# 1. inbound secrets
if ! $KUBECTL -n openshell-helpers get secret hermes-sandbox-secrets >/dev/null 2>&1; then
  $KUBECTL -n openshell-helpers create secret generic hermes-sandbox-secrets \
    --from-literal=api-server-key="$(openssl rand -hex 32)" \
    --from-literal=dashboard-password="$(openssl rand -base64 24)" \
    --from-literal=dashboard-session-secret="$(openssl rand -hex 32)"
fi
secret() { $KUBECTL -n openshell-helpers get secret hermes-sandbox-secrets -o "jsonpath={.data.$1}" | base64 -d; }
export API_SERVER_KEY="$(secret api-server-key)"
export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD="$(secret dashboard-password)"
export HERMES_DASHBOARD_BASIC_AUTH_SECRET="$(secret dashboard-session-secret)"

# 2. gateway CA for the bridge
$KUBECTL -n openshell get secret openshell-server-tls -o 'jsonpath={.data.ca\.crt}' | base64 -d > /tmp/openshell-gateway-ca.crt
$KUBECTL -n openshell-helpers create configmap openshell-gateway-ca --from-file=ca.crt=/tmp/openshell-gateway-ca.crt \
  --dry-run=client -o yaml | $KUBECTL apply -f - >/dev/null
rm -f /tmp/openshell-gateway-ca.crt

# 3. provider (Vaultwarden -> External Secrets -> hermes-secrets -> OpenShell)
openshell provider profile import -f hermes/profiles/litellm-homelab.yaml --global >/dev/null 2>&1 || true
if ! openshell provider list 2>/dev/null | grep -q '^litellm '; then
  LITELLM_API_KEY="$($KUBECTL -n hermes get secret hermes-secrets -o 'jsonpath={.data.litellm-api-key}' | base64 -d)" \
    openshell provider create --name litellm --type litellm-homelab --credential LITELLM_API_KEY
fi

# 4. sandbox
if ! openshell sandbox list 2>/dev/null | grep -q "^$NAME "; then
  BOOT_B64=$(base64 < hermes/boot.sh | tr -d '\n')
  openshell sandbox create --name "$NAME" --from "$IMAGE" \
    --policy hermes/policy.yaml --provider litellm \
    --cpu 2 --memory 6Gi --detach --no-tty --restart-policy always \
    --driver-config-json "{\"kubernetes\":{\"pod\":{\"node_selector\":{\"inference-club.com/box\":\"$NODE\"}}}}" \
    --env PATH=/sandbox/.local/bin:/opt/hermes/bin:/opt/hermes/.venv/bin:/usr/local/bin:/usr/bin:/bin \
    --env KUBECONFIG=/sandbox/.kube/config \
    --env API_SERVER_ENABLED=true --env API_SERVER_HOST=127.0.0.1 \
    --env FIRECRAWL_API_URL=http://firecrawl.inference-club.svc.cluster.local:3002 \
    --env HERMES_DASHBOARD_BASIC_AUTH_USERNAME=brian \
    --env-from API_SERVER_KEY \
    --env-from HERMES_DASHBOARD_BASIC_AUTH_PASSWORD \
    --env-from HERMES_DASHBOARD_BASIC_AUTH_SECRET \
    -- sh -c "echo $BOOT_B64 | base64 -d > /tmp/boot.sh && exec sh /tmp/boot.sh"
fi

# 5. skills kept in this repo (the sandbox-orientation skill)
openshell sandbox upload "$NAME" hermes/skills /sandbox/.hermes >/dev/null

# 6. services the bridge fronts
openshell service list 2>/dev/null | grep -q "^$NAME  *api " || openshell service expose "$NAME" 8642 api --authorization-mode bearer-passthrough
openshell service list 2>/dev/null | grep -q "^$NAME  *dash " || openshell service expose "$NAME" 9119 dash --authorization-mode bearer-passthrough
openshell sandbox list
openshell service list
