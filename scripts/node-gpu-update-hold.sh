#!/usr/bin/env bash
# node-gpu-update-hold.sh — keep unattended-upgrades away from the kernel and
# the NVIDIA driver on GPU nodes, so they only change in a planned window.
#
# Why (2026-12-05): unattended-upgrades bumped a3's NVIDIA user space to
# 580.196 at 06:33 while the 580.178 module stayed loaded, so a3's GPU refused
# new work until a reboot (NVML "Driver/library version mismatch"). a2 has hit
# the same mismatch before, and a1 once booted a kernel with no prebuilt
# module (GPU gone for 19 days).
#
# The kernel is held WITH the driver on purpose: a1/blade/spark use prebuilt
# linux-modules-nvidia-* packages that are built per kernel, so letting the
# kernel move alone can boot a kernel with no NVIDIA module.
#
# Everything else (OpenSSL, sudo, …) keeps updating automatically. Kernel and
# driver updates then happen in a maintenance window, one node at a time:
#   kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
#   sudo apt update && sudo apt full-upgrade     # kernel + nvidia move together
#   check the new kernel has nvidia.ko, reboot, nvidia-smi, kubectl uncordon
# The health report keeps flagging pending security updates and "reboot
# required", so held updates do not get forgotten.
#
# Usage (from the Mac):  for h in a1 a2 a3 blade spark; do
#   ssh $h 'sudo bash -s' < scripts/node-gpu-update-hold.sh; done
# Undo:  sudo rm /etc/apt/apt.conf.d/51unattended-upgrades-gpu-hold
set -euo pipefail

CONF=/etc/apt/apt.conf.d/51unattended-upgrades-gpu-hold

cat > "$CONF" <<'EOF'
// Managed by home-lab scripts/node-gpu-update-hold.sh — kernel + NVIDIA driver
// are updated by hand in a maintenance window, never by unattended-upgrades.
// Entries are Python regexes matched from the start of the package name.
Unattended-Upgrade::Package-Blacklist {
    "nvidia-";
    "libnvidia-";
    "xserver-xorg-video-nvidia-";
    "linux-image-";
    "linux-modules-";
    "linux-headers-";
    "linux-objects-nvidia-";
    "linux-signatures-nvidia-";
    "linux-generic";
    "linux-hwe-";
    "linux-nvidia";
    "linux-tools-";
};
EOF
chmod 0644 "$CONF"

echo "$(hostname): wrote $CONF"
apt-config dump | grep -c 'Unattended-Upgrade::Package-Blacklist::' | sed "s/^/$(hostname): blacklist entries now: /"
if command -v unattended-upgrade >/dev/null; then
  # Dry run: show which pending packages are now held back.
  unattended-upgrade --dry-run --debug 2>&1 | grep -iE 'blacklist' | head -5 || true
else
  echo "$(hostname): unattended-upgrades not installed (nothing automatic to hold)"
fi
