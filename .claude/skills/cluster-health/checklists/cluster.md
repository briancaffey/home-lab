# Cluster-wide checks

| Area | Check | Finding when |
|---|---|---|
| Nodes | Ready, no pressure conditions, scraped by Prometheus | NotReady = critical (info if dual-boot); not scraped = medium |
| Workloads | pods healthy, Argo apps Synced/Healthy, no alert firing | each = medium (critical alerts = high) |
| Slow crash loops | restarts in 24 h | ≥ 10 = medium (the PodCrashLooping alert misses these) |
| Backups | every `backup-*` CronJob succeeded within 36 h | stale = high |
| Hygiene | failed Job objects older than 3 days, suspended CronJobs, dead scrape targets | low |
| RBAC | no web UI bound to cluster-admin | any = high |
| Exposure | NodePorts ≤ 6, tailnet ingresses ≤ 12, no Funnel | medium / low / high |
| Isolation | namespaces with a NetworkPolicy ≥ 25% | below = medium |
| Images | Trivy criticals, `:latest` tags | ≥ 100 criticals = high; ≥ 5 unpinned = low |
| Certificates | `*.lan` cert and k3s certs | < 60 days medium, < 30 days high |
| Public repo | no tailnet name, 100.x address, key or token committed | any = critical |
| k3s version | patch level of the current minor | ≥ 3 behind = medium |
| Dependencies | Renovate PRs, Dependabot | PR older than 10 days = medium; Dependabot off = medium; open critical/high alerts = high |
| Inference Club | every service with replicas > 0 is ready; club.lan and inference.club answer; agents registered; VPS containers up | medium / high |

Standing controls that change slowly (HA control plane, Secrets encryption,
Secure Boot, Pod Security, NetworkPolicy coverage) live on the page-3
scorecard instead of being repeated as findings every day.
