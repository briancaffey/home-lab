# home-lab

Brian's home cluster: a GPU inference fleet **and** a stack of self-hosted
services, all on **k3s**, deployed by **Argo CD** from this repo. Seven machines
on one home LAN, from a DGX Spark down to an old ThinkPad.

📖 Docs site: [briancaffey.github.io/home-lab](https://briancaffey.github.io/home-lab)
(also served in-cluster at `docs.lan`).

## Nodes

| node  | hardware                              | arch  | role |
|-------|---------------------------------------|-------|------|
| a3    | desktop, RTX 4090                     | amd64 | k3s server (control plane) + workloads |
| a1    | desktop, RTX 4090                     | amd64 | agent: image generation (FLUX 3 Klein) |
| a2    | desktop, RTX 4090                     | amd64 | agent: Forgejo, Harbor, Argo CD, Pi-hole, media; LTX-2.5 / TRELLIS.2 runs |
| spark | NVIDIA DGX Spark (GB10, 128 GB unified) | arm64 | agent: the big-model box (vLLM LLM slot, music, speech-to-text) |
| blade | laptop, RTX 5090 Laptop (24 GB)       | amd64 | agent: Magpie TTS + Studio Voice |
| x1    | ThinkPad, CPU only                    | amd64 | agent: Hermes Agent, CPU services |
| t430  | ThinkPad, CPU only                    | amd64 | agent: small CPU services |

a2 and blade dual-boot into Windows, and spark is sometimes powered off, so
those three come and go. Everything else is always on.

## How it fits together

- **GitOps:** push to `main` on Forgejo (mirrored to GitHub) → **Argo CD**
  (app-of-apps, ~60 apps) syncs the cluster. **Renovate** opens dependency PRs.
- **Images:** app images are built by a **Forgejo Actions** runner and pushed to
  **Harbor**, which also proxy-caches Docker Hub / GHCR for every node.
- **LAN access:** every web UI is `https://<name>.lan/` through **Traefik**,
  with a local mkcert CA. **Pi-hole** resolves `*.lan`, and **Homepage**
  (`home.lan`) auto-discovers every ingress.
- **Remote access:** the **Tailscale** operator publishes a chosen handful of
  services on the tailnet. Nothing is exposed to the public internet.
- **Secrets:** stored in **Vaultwarden** and synced into the cluster by
  **External Secrets**, so no secret values live in git.
- **Storage:** node-local disks (local-path) plus **Longhorn** for replicated
  volumes. **RustFS** (S3) holds media and backups, and **restic** backs up
  the important apps nightly.

## What runs here

### AI inference (`services/`)
| service | where | what |
|---|---|---|
| **spark-llm** (vLLM) | spark | one swappable LLM "slot" (`services/vllm/active`), the cluster's local brain for agents |
| FLUX 3 Klein | a1 | text-to-image |
| ACE-Step | spark | music generation |
| Nemotron ASR | spark | speech-to-text |
| Magpie TTS, Studio Voice | blade | NVIDIA NIM text-to-speech and audio enhancement |
| Dia, Piper, nano-edge-tts | a3, x1, t430 | more TTS voices (GPU and CPU) |
| TRELLIS.2, LTX-2.5 | a2 | image-to-3D and audio+video generation, started on demand |

These register with **[inference.club](https://inference.club)** through the
inference-club agent; `club.lan` is the in-cluster instance.

### Agents & AI tooling
**Hermes Agent** (`hermes.lan`), the **LiteLLM** gateway (`litellm.lan`) in
front of local and cloud models, **Rampart** (PII guard for cloud calls),
**Open WebUI**, **Firecrawl**, MCP backends for Claude (SearXNG, Excalidraw,
Browserless), and a shelf of LLM-observability backends (Langfuse, Phoenix,
SigNoz, Jaeger, Tempo, OpenObserve, Uptrace, Parseable…).

### Media & home
Jellyfin, Immich (photos), Navidrome (`music.lan`), Audiobookshelf, Paperless
(documents), Manyfold (3D models), **Stow** (home inventory), qBittorrent,
and **hn.fm** (`hnfm.lan`), a Hacker News radio station with AI voices and
generated video.

### Dev & data platform
Forgejo, Harbor, Argo CD, code-server, JupyterLab, InvokeAI, **Dagster**
pipelines, n8n, IT-Tools, plus shared Postgres, Redis, Qdrant, Milvus and RustFS.

### Watching the cluster
Prometheus + Grafana (with Loki logs and DCGM GPU dashboards), Alertmanager →
Telegram with a **Karma** board, Gatus uptime checks, Scrutiny (disk health),
Netdata, Dozzle (logs), Headlamp, kube-ops-view, Tetragon and Trivy, and
**[clusterscape](https://github.com/briancaffey/clusterscape)**
(`clusterscape.lan`), a 3D Three.js explorer of the whole cluster.

## Repo layout

```
clusters/home/  LAN services, one directory each, plus argocd/ (the Application CRs)
services/       AI inference workloads (vllm/, flux3-klein/, magpie-tts/, …)
observability/  LiteLLM gateway + LLM tracing backends
platform/       shared Postgres, Redis, Qdrant, Milvus, object storage
mcp/            MCP backends for Claude
scripts/        node bootstrap and node-*.sh host config, lan-certs.sh, vault-secret.sh
docs/           numbered guides and runbooks; docs-site/ is the public Docusaurus site
```

## Related repos

- [inference-club-agent](https://github.com/briancaffey/inference-club-agent):
  the agent that registers this cluster's models with inference.club.
- [inference.club](https://github.com/inference-club/inference.club): the platform.
- [clusterscape](https://github.com/briancaffey/clusterscape): 3D cluster explorer.
