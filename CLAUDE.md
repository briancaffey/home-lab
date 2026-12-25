# CLAUDE.md — home-lab working context

Context and conventions for working in this repo. Read this before acting on
general home-lab requests. (Cross-tool note: this is the Claude-native file;
symlink `AGENTS.md → CLAUDE.md` if you also use other agents.)

## What this is
Brian's home cluster: a GPU inference fleet **and** a growing set of self-hosted
services, all on **k3s**. Seven Ubuntu machines on one home LAN, registered to
inference.club via the `inference-club-agent`. The repo is the source of truth
for everything that runs on the cluster.

**⚠️ This repository is PUBLIC.** Never commit secrets or environment-specific
private values (see "Secrets & privacy").

## Cluster topology
| node  | LAN IP        | arch  | GPU / hardware                          | k3s role · main jobs |
|-------|---------------|-------|-----------------------------------------|----------------------|
| a3    | 192.168.5.173 | amd64 | RTX 4090                                | **server (sole control plane)** + workloads (dia-a3, firecrawl) |
| a1    | 192.168.4.25  | amd64 | RTX 4090                                | agent · FLUX 3 Klein (flux3-klein-4090) · **wired** |
| a2    | 192.168.5.96  | amd64 | RTX 4090                                | agent · Forgejo, Harbor, Argo CD, Pi-hole, media; LTX-2.5 / TRELLIS.2 runs · **dual-boots Windows** |
| spark | 192.168.6.19  | arm64 | DGX Spark GB10 (128 GB unified)         | agent · spark-llm vLLM slot (Mistral 5 Nano), acestep, nemotron-asr · sometimes off |
| blade | 192.168.6.3   | amd64 | RTX 5090 Laptop (24 GB, Blackwell)      | agent · magpie-tts + studio-voice (pinned) · laptop, WiFi, **dual-boots** |
| x1    | 192.168.5.174 | amd64 | ThinkPad, CPU only                      | agent · Hermes Agent, piper-tts |
| t430  | 192.168.4.35  | amd64 | ThinkPad, CPU only                      | agent · nano-edge-tts · **wired** |

Node selector convention: pin pods with `nodeSelector: { inference-club.com/box: <a1|a2|a3|spark|blade|x1|t430> }`.

**Network paths:** a1 + t430 are wired on 192.168.4.x behind eero → **Netgear router** → TP-Link switch; if
both drop at once, power-cycle the Netgear (it hung for ~4.5 days in Dec 2026). Everything else is WiFi.
a2, spark and blade are often offline on purpose (alerts wait 24 h for them; always-on nodes page at 5 min).

**Known constraints (factor these into recommendations):**
- **a3 is the only control plane**, on **SQLite** (not HA etcd) — single point of
  failure for the API. HA (3-server embedded etcd) is a known future step.
- **a1 is wired since 2026-11** (its old USB WiFi corrupted multi-GB pulls). Still
  build images on the Forgejo runner / CI, not on a1.
- **a3 had a kernel-lockup thermal runaway (2026-09-22, docs/22):** two CPUs
  spun in the kernel for 9h on 6.17.0-14, box hot + unreachable. Every node
  now runs `scripts/node-lockup-guard.sh` (lockup ⇒ panic-reboot, iTCO
  watchdog, microcode). Keep nodes on a kernel *meta-package* so they get
  fixes; a3 is on the 24.04 HWE (7.0) line like a1.
- **a2 GPU** has periodically hit an NVML driver mismatch (needs reboot) — dcgm
  is scoped to a1+a3 for that reason.
- **spark** is arm64 + on a different subnet (192.168.6.x); keep it as an agent,
  not a control-plane/etcd/storage member.
- **blade** (ex-hostname `razer`) is a WiFi laptop on 192.168.6.x: agent only. Its NVIDIA
  kernel module comes from `linux-modules-nvidia-580-open-<kernel>`; after a kernel bump check
  `nvidia-smi` (on 2026-11-08 it had booted 7.0.0-42 with no module and the GPU was gone).
  Its NVIDIA user-space packages are marked manual: `nvidia-driver-580-open` can't install
  there (`libnvidia-egl-gbm1` is pinned to -1), so an `apt autoremove` once purged them.
- **Kernel + NVIDIA updates are held out of unattended-upgrades** on all GPU nodes
  (`scripts/node-gpu-update-hold.sh`): they move together, by hand, one node at a time
  (drain → `apt full-upgrade` → check nvidia.ko for the new kernel → reboot → `nvidia-smi` →
  uncordon). Before any `apt autoremove` on a GPU node, `apt-get -s autoremove | grep -i nvidia`
  must be empty.
- **SSH is key-only on every node** (`scripts/node-ssh-keyonly.sh`). The Mac is the admin hub;
  node-to-node SSH is intentionally not set up, and nodes don't resolve each other's short names.

## Repo layout
- `clusters/home/<service>/` — LAN / cluster services (Homepage, Grafana, Jellyfin,
  Harbor, Tailscale operator ingresses, monitoring, etc.). Aggregated by
  `clusters/home/kustomization.yaml`.
- `services/<name>/` — AI inference workloads (vLLM models, flux3-klein, ltx2, dia,
  nemotron-*, etc.).
- `observability/`, `platform/`, `mcp/` — gateway/data layer, observability,
  MCP backends.
- `scripts/` — helpers (e.g. `scripts/lan-certs.sh` mints the mkcert `home-tls`
  wildcard cert). `docs/` — guides incl. `docs/05-service-directory.md`.

## How services are deployed & exposed
- **GitOps is the deploy path:** push to `main` (Forgejo, mirrored to GitHub) and
  **Argo CD** (~60 apps, app-of-apps) syncs within minutes. Charts inflated via
  kustomize `helmCharts` need the **standalone** kustomize. A few things are still
  applied by hand: `observability/litellm/` (`kubectl apply -f`, then restart),
  `services/flux3-klein/a1/` (its `server.py` ConfigMap does come from Argo's
  `svc-flux3-klein`), `platform/**`, `clusters/home/gpu/**`. Check for an Argo
  tracking-id annotation before assuming.
- **Inference is reached through Inference Club (`https://club.lan`)**: one UI and one
  OpenAI-style API (chat, images, audio, catalog) with a club token, picked by model id.
  The per-service `.lan` hostnames (llm/asr/magpie/klein/…) were **retired 2026-12-05**;
  don't add new ones. In-cluster callers use Service DNS
  (`<svc>.inference-club.svc.cluster.local`); LiteLLM (`litellm.lan`) stays as the
  agents' LLM gateway. The Mac's Hermes uses club.lan with the token from
  `~/.config/inference-club/club-lan.token`.
- **LAN access:** each (non-inference) web UI gets a Traefik ingress at `https://<name>.lan/` with
  the mkcert `home-tls` wildcard cert (`*.lan`). Add `gethomepage.dev/*`
  annotations on the ingress so Homepage auto-discovers it.
- **Remote access (Tailscale):** the Tailscale Kubernetes operator exposes select
  services at `https://<name>.<tailnet>.ts.net` (trusted Let's Encrypt certs,
  tailnet-only). One Ingress per service in `clusters/home/tailscale/` with
  `ingressClassName: tailscale` and `tls.hosts: [<short-name>]` (operator appends
  the suffix). Each = one proxy pod + one tagged tailnet device — expose only the
  handful you actually want remote, not everything.
- **Homepage** is the dashboard/front door (auto-discovers `.lan` ingresses; a
  static "Tailnet" group provides the `*.ts.net` links).
- **Tailnet ACL is default-deny.** Reaching the *nodes* over their tailnet IPs
  (NodePort services, SSH, host VNC) requires an explicit grant —
  `autogroup:member -> autogroup:member` is in place for device-to-device access;
  the operator proxies use a `tag:k8s` grant. `tailscale ping` can succeed while
  TCP is still ACL-blocked, so test with an actual `nc <tailnet-ip> <port>`.

## GPU conventions
- GPU pods set `runtimeClassName: nvidia` (RuntimeClass in `clusters/home/gpu/`).
- NFD + gpu-feature-discovery publish `nvidia.com/gpu.*` node labels.
- **No time-slicing/MPS.** Two sharing patterns:
  - **Exclusive:** `resources.limits["nvidia.com/gpu"]: 1` — one pod owns a GPU.
  - **Shared/unmanaged:** `NVIDIA_VISIBLE_DEVICES=all` with **no** `nvidia.com/gpu`
    request — multiple pods share a GPU; the scheduler is blind to contention
    (accounted for out-of-band by the `vram-reporter`).

## Storage
- **`local-path`** (node-local disk) only. PVCs are therefore **pinned to a node**
  via `nodeSelector` (e.g. Grafana/Prometheus on a3). No mobility, no redundancy.
  On **a3** the local-path dir is a bind mount from the SSD (`/opt/k3s-storage`);
  four bulk PVs (platform MinIO, audiobookshelf media, langfuse S3, dia-models-a3)
  bind back to the HDD (`storage.hdd/`). Add the bind while NO pod mounts the PV
  (cordon a3 + delete the pod): a kubelet unmount propagates and tears it down. New bulk PVs on a3 need the same treatment or
  they land on the 228 GB SSD next to the cluster DB — see docs/22 addendum.
- **No replicated storage and no NAS.** Free disk: a2 ~527 GB, a3 ~75 GB,
  a1 ~49 GB (small). Longhorn was tried (2026-07) and **PARKED 2026-12-05**
  (#163): it served one re-downloadable volume. Revive from
  `clusters/home/longhorn/` (README + `argocd-application.parked.yaml`) when
  there is real data to replicate.

## Secrets & privacy (PUBLIC repo)
- **Never commit secrets or personal/sensitive data.** No passwords, tokens, API
  keys, OAuth client secrets, bearer/claim tokens (`tskey-…`), TLS private keys
  (`BEGIN … PRIVATE KEY`), kubeconfigs, or personal info (emails, etc.).
  `.gitignore` covers `*.env`, `.env*`, `*secret*.yaml`, `*-secret.yaml`,
  `*.key/.pem/.crt`, `*kubeconfig*`, and `*.local.yaml`.
- **OK to commit:** private LAN IPs (`192.168.x`) and node names — already in the
  README. **NOT OK:** the tailnet MagicDNS suffix and tailnet `100.x` IPs.
- Credentials (e.g. the Tailscale OAuth client) go in via `helm --set` or
  in-cluster secrets, never files. TLS secrets are created in-cluster by
  `scripts/lan-certs.sh` (private keys never touch the repo). Future: adopt
  Sealed Secrets / External Secrets so secrets can be safely committed.
- **Keep the tailnet name out of committed files.** The MagicDNS suffix lives
  only in gitignored `*.local.yaml` overlays (committed `*.local.yaml.example`
  templates use a `<your-tailnet>` placeholder). In docs/manifests use
  `<tailnet>.ts.net`.
- **Before every commit, scan the staged diff** for leaks — e.g.
  `git diff --cached | grep -niE 'tailb|PRIVATE KEY|tskey-|BEGIN .*KEY|password:|token:'`
  — and confirm nothing sensitive is staged.

## Gotchas (learned the hard way)
- **`kubectl kustomize --enable-helm` is broken with Helm v4** (it calls the v3
  `helm version -c`). Use the **standalone `kustomize` v5** binary instead.
- **There are NO helm-CLI releases anymore** (since 2026-07-07). Everything
  that was helm-CLI (homepage, netdata, loki) is an **Argo CD Application**
  (Loki adopted 2026-12-05 as `home-loki`, 14-day retention) — edit values in
  git and push; `helm upgrade` anywhere is WRONG. Homepage's tailnet bits arrive via the
  out-of-band `homepage-tailnet` Secret ({{HOMEPAGE_VAR_TAILNET}} placeholders
  in committed values); the tailnet name is in Vaultwarden (`tailnet-name`).
- **Homepage host validation:** any host serving Homepage must be in
  `HOMEPAGE_ALLOWED_HOSTS` or it returns "Host validation failed".
- **Monitoring is hand-rolled** (`clusters/home/monitoring/`): plain Prometheus
  with **static_configs** (no Operator/ServiceMonitors) + Grafana with
  file-provisioned dashboards (add JSON to `dashboards/` + the
  `grafana-dashboards` configMapGenerator, then rollout restart). dcgm-exporter
  (a1+a3) + node-exporter (all) + a custom `vram-reporter` (per-pod GPU VRAM).
- **Image builds** go through the `inference-club-agent` repo's CI → GHCR (push to
  its `main` triggers a multi-arch build). Don't build on a1. App images
  (GitOps loop) are built by the in-cluster Forgejo Actions runner
  (`clusters/home/forgejo/runner/`, dind on a2) and pushed to `harbor.lan/apps/`
  — these are **amd64-only**, so pin consumers off spark
  (`kubernetes.io/arch: amd64`).
- **Argo CD** (`clusters/home/argocd/`, https://argocd.lan): apply with
  `kubectl apply -k --server-side` (CRDs too big for client-side), then re-run
  `scripts/lan-certs.sh` — every apply **resets `argocd-tls-certs-cm`** (the
  mkcert CA for cloning forgejo.lan) to upstream's empty version. Application
  CRs live in `clusters/home/argocd/apps/` (applied separately). Webhook:
  Forgejo → `http://argocd-server.argocd.svc.cluster.local/api/webhook`
  (needs `FORGEJO__webhook__ALLOWED_HOST_LIST=private`).
- **In-cluster `*.lan` DNS** comes from `clusters/home/coredns/` (coredns-custom
  forwards the `lan` zone to Pi-hole). Pods could NOT resolve `.lan` before
  that existed — remember it when a pod can't reach forgejo.lan/harbor.lan.

## Documentation site
- `docs-site/` = the public Docusaurus site (briancaffey.github.io/home-lab +
  docs.lan in-cluster). After any session that changes services/architecture,
  run the **docs-scribe** agent (`.claude/agents/docs-scribe.md`) with a
  change summary — it updates pages in BOTH locales and drafts blog posts at
  milestones. Content rules live in the agent file; never paste YAML walls
  into the site; MDX comments (`{/* */}`) not HTML comments in docs pages.

## Working style / preferences
- **Goal: bin-packing** — maximize service density; move workloads to nodes with
  headroom. Reliability hardening (HA control plane, Longhorn, backups, secrets
  mgmt) is on the roadmap.
- Learning-oriented: Brian likes standing up real infrastructure pieces and
  understanding them; **opinionated, ranked recommendations are welcome** (lead
  with a clear pick, not an exhaustive survey).
- Privacy-conscious about the public repo (tailnet name, secrets).
- Confirm before committing/pushing; prefer clean, logically-grouped commits.
