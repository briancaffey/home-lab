#!/usr/bin/env bash
# node-agent-status.sh — publish "is the coding agent usable here?" as metrics.
#
# Installs, on each node, a tiny reporter + a 5-minute systemd USER timer that
# writes /var/lib/node_exporter/textfile/agents.prom. node-exporter's textfile
# collector (clusters/home/monitoring/node-exporter.yaml) serves it, Prometheus
# alerts on it (config/homelab-alerts.yml: ClaudeCodeLoggedOut,
# ClaudeRemoteControlDown).
#
#   homelab_agent_cli_installed{tool}      1 if the CLI is on the user's PATH
#   homelab_agent_cli_logged_in{tool}      1/0 (claude, codex; only if installed)
#   homelab_agent_cli_info{tool,version}   1
#   homelab_agent_remote_control_up        1 if `claude remote-control` is running
#   homelab_agent_status_timestamp_seconds last successful write
#
# Runs as the login user (the CLIs keep their credentials in $HOME); only the
# one-time creation of the textfile directory needs sudo. No secret, account
# name or email is ever written: only booleans and version strings.
#
# Usage (from the Mac):  scripts/node-agent-status.sh            # all nodes
#                        scripts/node-agent-status.sh a3 x1      # some nodes
set -euo pipefail

NODES=("$@")
[ ${#NODES[@]} -eq 0 ] && NODES=(a1 a2 a3 spark blade x1)

read -r -d '' REPORTER <<'EOS' || true
#!/usr/bin/env bash
# Written by home-lab scripts/node-agent-status.sh — edit there, not here.
set -u
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin"
OUT=/var/lib/node_exporter/textfile/agents.prom
TMP=$(mktemp "$OUT.XXXXXX") || exit 1
trap 'rm -f "$TMP"' EXIT

ver() { "$@" 2>/dev/null | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1; }

{
  echo '# HELP homelab_agent_cli_installed 1 if the agent CLI is installed for the login user.'
  echo '# TYPE homelab_agent_cli_installed gauge'
  echo '# HELP homelab_agent_cli_logged_in 1 if the agent CLI reports a signed-in account.'
  echo '# TYPE homelab_agent_cli_logged_in gauge'
  echo '# HELP homelab_agent_cli_info Installed agent CLI version.'
  echo '# TYPE homelab_agent_cli_info gauge'

  if command -v claude >/dev/null; then
    echo 'homelab_agent_cli_installed{tool="claude"} 1'
    echo "homelab_agent_cli_info{tool=\"claude\",version=\"$(ver claude --version)\"} 1"
    if timeout 30 claude auth status 2>/dev/null | tr -d '\n ' | grep -q '"loggedIn":true'; then
      echo 'homelab_agent_cli_logged_in{tool="claude"} 1'
    else
      echo 'homelab_agent_cli_logged_in{tool="claude"} 0'
    fi
  else
    echo 'homelab_agent_cli_installed{tool="claude"} 0'
  fi

  if command -v codex >/dev/null; then
    echo 'homelab_agent_cli_installed{tool="codex"} 1'
    echo "homelab_agent_cli_info{tool=\"codex\",version=\"$(ver codex --version)\"} 1"
    if timeout 30 codex login status >/dev/null 2>&1; then
      echo 'homelab_agent_cli_logged_in{tool="codex"} 1'
    else
      echo 'homelab_agent_cli_logged_in{tool="codex"} 0'
    fi
  else
    echo 'homelab_agent_cli_installed{tool="codex"} 0'
  fi

  if command -v hermes >/dev/null; then
    echo 'homelab_agent_cli_installed{tool="hermes"} 1'
    echo "homelab_agent_cli_info{tool=\"hermes\",version=\"$(ver hermes --version)\"} 1"
  else
    echo 'homelab_agent_cli_installed{tool="hermes"} 0'
  fi

  echo '# HELP homelab_agent_remote_control_up 1 if a claude remote-control server process is running.'
  echo '# TYPE homelab_agent_remote_control_up gauge'
  # Oldest matching process must be >60 s old: a logged-out server that
  # systemd restarts every 10 s is not "up".
  RC_PID=$(pgrep -o -u "$(id -u)" -f 'claude remote-contro[l]' || true)
  if [ -n "$RC_PID" ] && [ "$(ps -o etimes= -p "$RC_PID" 2>/dev/null | tr -d ' ')" -gt 60 ] 2>/dev/null; then
    echo 'homelab_agent_remote_control_up 1'
  else
    echo 'homelab_agent_remote_control_up 0'
  fi

  echo '# HELP homelab_agent_status_timestamp_seconds When this file was last written.'
  echo '# TYPE homelab_agent_status_timestamp_seconds gauge'
  echo "homelab_agent_status_timestamp_seconds $(date +%s)"
} > "$TMP"

chmod 644 "$TMP"
mv "$TMP" "$OUT"
trap - EXIT
EOS

read -r -d '' SERVICE <<'EOS' || true
[Unit]
Description=Report coding-agent status (claude/codex/hermes) to node-exporter

[Service]
Type=oneshot
ExecStart=%h/.local/bin/agent-status
EOS

read -r -d '' TIMER <<'EOS' || true
[Unit]
Description=Report coding-agent status every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
EOS

for n in "${NODES[@]}"; do
  echo "== $n"
  ssh -o ConnectTimeout=8 -o BatchMode=yes "$n" "
    set -e
    sudo -n install -d -o \"\$(id -un)\" -g \"\$(id -gn)\" -m 755 /var/lib/node_exporter/textfile
    mkdir -p ~/.local/bin ~/.config/systemd/user
    printf '%s\n' $(printf '%q' "$REPORTER") > ~/.local/bin/agent-status
    chmod 755 ~/.local/bin/agent-status
    printf '%s\n' $(printf '%q' "$SERVICE") > ~/.config/systemd/user/agent-status.service
    printf '%s\n' $(printf '%q' "$TIMER") > ~/.config/systemd/user/agent-status.timer
    systemctl --user daemon-reload
    systemctl --user enable --now agent-status.timer >/dev/null 2>&1
    systemctl --user start agent-status.service
    grep -vE '^#|timestamp' /var/lib/node_exporter/textfile/agents.prom
  " || echo "   FAILED on $n (offline?)"
done
