#!/bin/sh
# Main process of the sandboxed Hermes (runs INSIDE the OpenShell sandbox as
# the unprivileged sandbox user; everything it writes lives on the workspace
# PVC at /sandbox). Idempotent: seeds config and tools on first boot only,
# then hands over to the Hermes gateway (OpenAI-compatible API on
# 127.0.0.1:8642 — OpenShell's service routing fronts it).
set -eu
H=/sandbox/.hermes
mkdir -p "$H" "$H/logs" /sandbox/.local/bin /sandbox/.kube /sandbox/work /sandbox/outbox

if [ ! -f "$H/config.yaml" ]; then
  cat > "$H/config.yaml" <<'CFG'
# Seeded by clusters/home/openshell/hermes/boot.sh on first boot; Hermes owns
# this file afterwards (delete it to re-seed).
model:
  default: qwen4-35b-a3b
  provider: litellm
  base_url: http://litellm.observability.svc.cluster.local:4000/v1
  api_mode: chat_completions
  context_length: 131072
providers:
  litellm:
    api: http://litellm.observability.svc.cluster.local:4000/v1
    name: litellm
    # Inside the sandbox this env var holds an OpenShell placeholder, not the
    # key; the supervisor substitutes the real key on the way to LiteLLM.
    key_env: LITELLM_API_KEY
    transport: chat_completions
    models:
      qwen4-35b-a3b:
        context_length: 131072
      nvidia-nemotron-super:
        context_length: 131072
      groq-llama-3.3-70b:
        context_length: 131072
terminal:
  # OpenShell is the sandbox: commands run here, confined by its policy.
  backend: local
  cwd: /sandbox/work
web:
  backend: firecrawl
CFG
fi

# kubectl talks to the kube-api helper (plain HTTP, no token in the sandbox).
if [ ! -x /sandbox/.local/bin/kubectl ]; then
  curl -fsSL -o /sandbox/.local/bin/kubectl.tmp https://dl.k8s.io/release/v1.35.5/bin/linux/amd64/kubectl \
    && chmod +x /sandbox/.local/bin/kubectl.tmp && mv /sandbox/.local/bin/kubectl.tmp /sandbox/.local/bin/kubectl \
    || echo "WARN: kubectl download failed; continuing without it"
fi
cat > /sandbox/.kube/config <<'KUBE'
apiVersion: v1
kind: Config
clusters:
  - name: home
    cluster:
      server: http://kube-api.openshell-helpers.svc.cluster.local:8001
contexts:
  - name: home
    context: { cluster: home, user: sandbox }
users:
  - name: sandbox
    user: {}
current-context: home
KUBE

cd /sandbox/work

# Dashboard (web UI, also what the Hermes iOS app talks to) on loopback:9119,
# restarted if it exits. Basic auth is forced by the env the sandbox was
# created with, because OpenShell publishes this port beyond the sandbox.
(
  while true; do
    hermes dashboard --host 127.0.0.1 --port 9119 --no-open >> /sandbox/.hermes/logs/dashboard.out 2>&1 || true
    sleep 5
  done
) &

exec hermes gateway run
