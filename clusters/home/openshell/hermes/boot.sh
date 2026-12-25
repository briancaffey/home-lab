#!/bin/sh
# Main process of the sandboxed Hermes (runs INSIDE the OpenShell sandbox as
# the unprivileged sandbox user; everything it writes lives on the workspace
# PVC at /sandbox). Idempotent: seeds config and tools on first boot only,
# then supervises the Hermes gateway (OpenAI-compatible API on 127.0.0.1:8642)
# and dashboard (:9119); OpenShell's service routing fronts both.
set -eu
# The image's defaults point Hermes at /opt/data (read-only here); everything
# Hermes owns lives on the workspace volume instead.
export HOME=/sandbox
export HERMES_HOME=/sandbox/.hermes
export HERMES_WRITE_SAFE_ROOT=/sandbox
H=$HERMES_HOME
mkdir -p "$H" "$H/logs" /sandbox/.local/bin /sandbox/.kube /sandbox/work /sandbox/outbox

if [ ! -f "$H/config.yaml" ]; then
  cat > "$H/config.yaml" <<'CFG'
# Seeded by clusters/home/openshell/hermes/boot.sh on first boot; Hermes owns
# this file afterwards (delete it to re-seed).
model:
  default: mistral-5-nano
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
      mistral-5-nano:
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
security:
  # OpenShell answers DNS for hosts outside the policy with placeholder
  # addresses in 198.18.0.0/15. Declaring that range stops Hermes's own
  # private-address guard from refusing ordinary public URLs before they are
  # handed to Firecrawl. Real private ranges stay blocked.
  fake_ip_ranges: ["198.18.0.0/15"]
CFG
fi

# kubectl talks to the kube-api helper (plain HTTP, no token in the sandbox).
# Re-downloads when the pinned version changes (keep it at the server version).
KUBECTL_VERSION=v1.37.3
if ! /sandbox/.local/bin/kubectl version --client 2>/dev/null | grep -q "$KUBECTL_VERSION"; then
  curl -fsSL -o /sandbox/.local/bin/kubectl.tmp https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl \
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

# Supervise both Hermes processes: each is restarted 5 s after it exits, so a
# crash, a `pkill`, or Hermes asking for a restart (e.g. after it installs an
# optional dependency) heals on its own. This script is the sandbox's main
# process and never exits; `openshell sandbox delete` stops everything.
run_forever() {
  name=$1; shift
  while true; do
    "$@" >> "$H/logs/$name.out" 2>&1 || true
    echo "$(date -u +%FT%TZ) $name exited; restarting in 5s" >> "$H/logs/boot.log"
    sleep 5
  done
}

# Dashboard (web UI, also what the Hermes iOS app talks to) on :9119. It binds
# 0.0.0.0 on purpose: Hermes only enforces its login on a non-loopback bind,
# and OpenShell publishes this port beyond the sandbox. Nothing else can reach
# it: the sandbox pod's NetworkPolicy admits only its supervisor.
run_forever dashboard hermes dashboard --host 0.0.0.0 --port 9119 --no-open &

# Gateway: OpenAI-compatible API on 127.0.0.1:8642, cron, messaging.
run_forever gateway hermes gateway run &

wait
