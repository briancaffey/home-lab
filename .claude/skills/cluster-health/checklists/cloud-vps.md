# Cloud VPS (vps = the inference.club host)

The only machine with a public IP. Runs the inference.club stack in Docker
Compose (Caddy, backend, Celery, Postgres, Redis, Tailscale). Everything in the
cyber column is graded one step harder here.

| # | Check | Healthy | Finding when |
|---|---|---|---|
| 1 | SSH password authentication | off | on = high |
| 2 | Brute-force guard | fail2ban active, or SSH reachable only over Tailscale | none and > 500 failed logins/week = high |
| 3 | Host firewall | default-deny, allow 22/80/443 | none = medium |
| 4 | Listening publicly | 22, 80, 443 only | anything else = medium |
| 5 | Security updates / unattended-upgrades | 0 / on | any = high / off = high |
| 6 | Reboot owed | no | owed and up > 90 days = high |
| 7 | Accepted logins from internet addresses | only yours | review the count each run |
| 8 | Compose containers | all Up / healthy | any down = high |
| 9 | Disk | < 80% | as elsewhere; unused Docker images are the usual cause |
| 10 | https://inference.club answers | 200 | else high |

Not applicable: GPU, k3s, lockup guard, WiFi, SMART.
