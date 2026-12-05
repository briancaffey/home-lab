# MacBook (m1)

Not a cluster node, but it holds the SSH key, kubeconfig and the Keychain
entries that unlock Vaultwarden - compromise or loss of this laptop is
compromise of the cluster.

| # | Check | Healthy | Finding when |
|---|---|---|---|
| 1 | FileVault | on | off = high |
| 2 | System Integrity Protection, Gatekeeper | enabled | off = high / medium |
| 3 | Firewall | on | off = medium (lists how many services listen on all interfaces) |
| 4 | macOS / Safari updates | none pending | pending = medium |
| 5 | Homebrew | < 40 outdated | more = low |
| 6 | Startup disk | < 90% | 90 medium, 95 high |
| 7 | Time Machine | configured, recent | none = medium |
| 8 | Kernel panics, 30 days | 0 | any = high |
| 9 | kubectl reaches the API | yes | blocked = low (report falls back to a3) |
| 10 | Reclaimable (caches, venvs / node_modules idle 90+ days) | < 5 GB | more = low; medium if the disk is ≥ 90% |

Things the probe cannot see without admin rights (Remote Login, sharing
services) are worth a manual look in System Settings → General → Sharing.
