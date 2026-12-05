#!/usr/bin/env bash
# node-ssh-keyonly.sh — SSH logins by key only (no passwords) on a node.
#
# Ubuntu's sshd defaults to PasswordAuthentication yes when nothing sets it.
# This drop-in is named 00- so it wins over later files such as
# 50-cloud-init.conf (sshd takes the FIRST value it reads for each option).
#
# Safe to re-run. Validates with `sshd -t` and only then RELOADS sshd, so
# existing sessions stay up; if validation fails the drop-in is removed.
# Prove a NEW key login works before closing the session you ran this from.
#
# Usage (from the Mac):  ssh <node> 'sudo bash -s' < scripts/node-ssh-keyonly.sh
# Undo:                  sudo rm /etc/ssh/sshd_config.d/00-keyonly.conf && sudo systemctl reload ssh
set -euo pipefail

CONF=/etc/ssh/sshd_config.d/00-keyonly.conf
mkdir -p /etc/ssh/sshd_config.d

cat > "$CONF" <<'EOF'
# Managed by home-lab scripts/node-ssh-keyonly.sh — keys only, no passwords.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
EOF
chmod 0644 "$CONF"

if ! sshd -t; then
  echo "$(hostname): sshd -t FAILED, removing $CONF" >&2
  rm -f "$CONF"
  exit 1
fi

systemctl reload ssh 2>/dev/null || systemctl reload sshd
echo "$(hostname): $(sshd -T | grep -E '^passwordauthentication ')"
