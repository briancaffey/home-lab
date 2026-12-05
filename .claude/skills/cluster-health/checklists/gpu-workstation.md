# GPU workstation (a1, a2, a3)

Desktop boxes with an RTX 4090 that run most of the cluster. a3 is also the
only control plane, so its findings are graded one step harder.

| # | Check | Healthy | Finding when |
|---|---|---|---|
| 1 | Unclean shutdowns (journal: boot ended with no shutdown sequence) | 0 in 30 days | 1–2 medium; 3+ high, critical on the control plane |
| 2 | Kernel log, 7 days: BUG/Oops, lockup/RCU stall, MCE/EDAC, disk I/O error, GPU Xid | none | any = high |
| 3 | GPU answers `nvidia-smi` | yes | no = critical |
| 4 | NVIDIA module exists for the newest *installed* kernel | yes | no = high (next reboot loses the GPU) |
| 5 | Lockup guard (`softlockup_panic=1`, hardware watchdog) | armed | off = low |
| 6 | Peak temperature, 24 h | < 90 °C | 90–97 low, 98+ high; GPU ≥ 85 °C medium |
| 7 | Uplink | wired | WiFi = medium (high on control plane); USB WiFi = high |
| 8 | Link flaps (carrier changes per day) | ≤ 5 | more = medium |
| 9 | SMART (probe or Scrutiny) | passed, 0 bad sectors | failing = critical; reallocated/pending > 0 = high |
| 10 | Security updates waiting / unattended-upgrades | 0 / on | 1–19 medium, 20+ high / off = medium |
| 11 | Reboot owed, kernel meta-package present | no / yes | owed = medium; no meta-package = medium |
| 12 | SSH | keys only, no root password login | passwords accepted = medium |
| 13 | Listening on the LAN | ssh, kubelet, node-exporter, flannel, tailscale only | VNC = medium; unknown service = medium; host Docker / Samba = low |
| 14 | Tunnel daemons (cloudflared, ngrok…) | none | any = high |
| 15 | Disk usage | < 80% | 80 medium, 90 high, 95 critical (kubelet GC starts at 85%) |
| 16 | Reclaimable (Docker, venvs idle 90+ days, package caches, old kernels, journal) | < 15 GB | more = low; medium if the disk is ≥ 75% or ≥ 100 GB |

**Control plane only (a3):** k3s certificates > 60 days from expiry; kubeconfig
`0600`; Secrets encrypted at rest; datastore type (SQLite = no HA, shown on the
scorecard).

**a2** dual-boots: being offline is reported as info, and its unclean
shutdowns are capped at medium because hard switches to Windows look the same.
