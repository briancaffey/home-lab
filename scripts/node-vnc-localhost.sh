#!/usr/bin/env bash
# node-vnc-localhost.sh — VNC on a node listens on localhost only.
#
# a3 and spark mirror the physical console with x11vnc (wrappers
# /usr/local/bin/x11vnc-console on a3, /usr/local/bin/x11vnc-seat0 on spark).
# By default x11vnc listens on every interface, so the desktop was one VNC
# password away from anything on the LAN. This adds `-localhost` to whichever
# wrapper exists and restarts its service; TigerVNC configs (docs/07) get
# `localhost=yes` too, in case a virtual desktop is started again.
#
# Connect through an SSH tunnel instead (keys only, see node-ssh-keyonly.sh):
#   ssh -N -L 5900:localhost:5900 a3     then open vnc://localhost:5900
#
# Safe to re-run. Usage (from the Mac):
#   ssh <node> 'sudo bash -s' < scripts/node-vnc-localhost.sh
# Undo: remove the `-localhost` line from the wrapper and restart its service.
set -euo pipefail

changed=0
for w in /usr/local/bin/x11vnc-console /usr/local/bin/x11vnc-seat0; do
  [ -f "$w" ] || continue
  if grep -q -- '-localhost' "$w"; then
    echo "$(hostname): $w already localhost-only"
    continue
  fi
  cp -p "$w" "$w.bak-$(date +%Y%m%d)"
  # add `-localhost` right after the x11vnc binary in its invocation
  sed -i -E 's#^([[:space:]]*(exec[[:space:]]+)?(/usr/bin/)?x11vnc)([[:space:]]+)#\1 -localhost\4#' "$w"
  grep -q -- '-localhost' "$w" || { echo "$(hostname): could not patch $w" >&2; exit 1; }
  echo "$(hostname): patched $w"
  changed=1
done

for cfg in /home/*/.vnc/config /root/.vnc/config; do
  [ -f "$cfg" ] || continue
  if grep -q '^localhost=no' "$cfg"; then
    sed -i 's/^localhost=no/localhost=yes/' "$cfg"
    echo "$(hostname): $cfg -> localhost=yes"
  fi
done

if [ "$changed" = 1 ]; then
  for u in x11vnc-console.service x11vnc.service; do
    systemctl is-active --quiet "$u" && systemctl restart "$u" && echo "$(hostname): restarted $u"
  done
fi

sleep 8
echo "$(hostname): VNC listeners now:"
ss -ltnH | awk '$4 ~ /:59[0-9][0-9]$/ {print "  " $4}'
