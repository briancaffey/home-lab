# Hermes → cluster health report access

Lets Hermes run the cluster health report (`.claude/skills/cluster-health`,
driver `scripts/hermes-report.sh`) with the least access that works:

| Need | How Hermes gets it |
|---|---|
| Node probes (7 nodes + VPS) | SSH key pinned on each machine to a forced command that only runs the installed read-only probe (`restrict,command=…/ssh-dispatch`). No shell, no forwarding. Installed by `scripts/health-probe-install.sh`. |
| Cluster state | Hermes's existing read-only RBAC (`rbac.yaml`). The `home-tls` expiry is read from the cert Traefik serves, since Hermes can't read Secrets. |
| Forgejo / Paperless | Tokens fetched at time of use with `vault-secret` (`forgejo-api`, `forgejo-gitops`, `paperless-api`). |
| The Mac | Not reachable from the cluster: shown as "not probed" in Hermes runs. |

Files here: `id_ed25519.pub` (public key), `ssh_config` + `known_hosts`
(mounted at `/etc/ssh/ssh_config.d/health-probe.conf` and
`/etc/health-probe-ssh/`, host keys verified against the Mac's). Hermes's
tools run as uid 10000, not root: test access with
`kubectl exec … -- su hermes -s /bin/sh -c 'ssh x1 probe | head -c 80'`.

The private key is only in the in-cluster Secret `hermes/hermes-health-probe`
(mounted at `/etc/health-probe`). To rotate: generate a new pair, replace
`id_ed25519.pub`, run `scripts/health-probe-install.sh`, then
`kubectl -n hermes create secret generic hermes-health-probe --from-file=id_ed25519=<key> --dry-run=client -o yaml | kubectl apply -f -`.

Re-run `scripts/health-probe-install.sh` whenever `node_probe.py` changes, so
the installed copy matches git.
