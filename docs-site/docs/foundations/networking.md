---
title: "The .lan Fabric"
tags: [foundations, networking, dns, tls, tailscale]
---

# The .lan Fabric

**What it is:** every service in this lab has a memorable HTTPS address — `https://grafana.lan`, `https://jellyfin.lan`, `https://vault.lan` — with a real green padlock, on the home network, with zero cloud involvement.

**Why I recommend building this early:** URLs are the user interface of a homelab. The moment services stopped being `192.168.5.96:30283` and became `immich.lan`, the lab went from "infrastructure project" to "something my browser and my family can actually use." It's also the foundation everything else assumes: dashboards link to each other, agents fetch APIs, CI clones repos — all by name.

## How a request finds its way

```mermaid
sequenceDiagram
    participant B as Browser
    participant P as Pi-hole (DNS)
    participant T as Traefik (ingress)
    participant S as Service pod
    B->>P: what is grafana.lan?
    P->>B: 192.168.5.173 (any node — Traefik listens everywhere)
    B->>T: HTTPS + Host grafana.lan
    Note over B,T: TLS: mkcert cert, trusted per-device
    T->>S: route by hostname
```

Three layers, each simple:

- **DNS** — Pi-hole answers `*.lan` with a wildcard pointing at the cluster's ingress. (It also blocks ads, which is a nice salary for a DNS server.)
- **Ingress** — Traefik (bundled with k3s) routes by hostname to the right service.
- **TLS** — a [mkcert](https://github.com/FiloSottile/mkcert) certificate authority I generated once; each device that should trust the lab installs it once.

The one gotcha that costs everyone an evening: **browsers refuse wildcard certificates directly under a top-level name.** A cert for `*.lan` looks like it should cover `grafana.lan` — Chrome disagrees. So [`scripts/lan-certs.sh`](https://github.com/briancaffey/home-lab/tree/main/scripts) lists every hostname *explicitly*, and adding a service means adding its name and re-minting. Corollary: a typo'd `.lan` name still *resolves* (wildcard DNS!) but fails TLS — which is the correct failure, once you know to expect it.

The cluster's nodes get the same treatment via split DNS: only the `lan` zone routes to Pi-hole, so a Pi-hole outage can never take a node's *general* DNS down with it.

The weak spot is where Pi-hole lives. It runs on a2, the node that also dual-boots Windows, and in-cluster `*.lan` resolution forwards to it. In November 2026 that combination produced a boot-time deadlock on a2 (the story is on the [nodes page](/hardware/nodes)). The fixes I've queued: CoreDNS answers `*.lan` itself instead of forwarding to Pi-hole, a2's own resolver points at the router rather than at the Pi-hole on the same box, and a2 gets some disk space back.

## Remote access without opening ports

Away from home, a chosen set of services are reachable over [Tailscale](https://tailscale.com) — each exposed service gets its own tailnet hostname with a real Let's Encrypt certificate. The tailnet ACL is **default-deny**: nothing is reachable until explicitly granted, and only the few services worth remote access are exposed at all. Nothing is open to the public internet. For a while that sentence had an exception I had forgotten about: an old Cloudflare tunnel (`cloudflared`) was still running on a2. I removed it in December 2026, so Tailscale is now the only way in from outside, and the sentence is true again.

Eighteen services are on the tailnet today, and the catalog (short name, backend Service, which node it actually runs on) is the table in [`clusters/home/tailscale/README.md`](https://github.com/briancaffey/home-lab/blob/main/clusters/home/tailscale/README.md). Homepage's static "Tailnet" group has one tile per row, the latest additions being LiteLLM, Langfuse and Phoenix, and each tile has a live status dot. I wanted the dots because of a2: it dual-boots Windows for gaming, and while it's away every a2-hosted tailnet name returns 502. The proxy pods float on other nodes and stay up, so "the tailnet hostname answers" is not the same as "the app is up". Now the red dot tells me which one I'm looking at before I go debugging.

One thing the second hostname taught me: **an Ingress is only half of exposing a service on two names.** The other half is the app itself. When I put [hn.fm](../media/hnfm.md) on the tailnet, the tailnet page loaded and then broke three ways at once — the frontend called the API on an absolute `https://hnfm.lan` URL, CORS allowed only that origin, and the object store's presigned media URLs (MinIO at the time, RustFS now) were signed for that host and rejected on any other. Every fix was in the app, not the cluster: relative same-origin URLs, a server-side proxy for SSR, and signed URLs derived from the host the request arrived on. My rule now for anything I write that might get a second name: never bake a public hostname into an environment variable; derive it from the request.

And the decision I keep *not* making, on purpose: pointing the household router's DHCP at Pi-hole so every family device resolves `.lan` automatically. It sounds obviously good until you notice the CA is per-device anyway — family phones would resolve the names and then hit certificate warnings. `.lan` is an operator fabric; the day it should be a household one, the answer is a real domain with Let's Encrypt, not router surgery.

## Daily life with it

- Every new service costs two lines: a hostname in the cert script, an ingress in its manifests
- The Homepage dashboard at `home.lan` auto-discovers everything — the front door to the whole lab
- In-cluster pods resolve `.lan` too (CoreDNS forwards the zone), so CI can clone from `forgejo.lan` and agents can call `vault.lan`

{/* screenshot: foundations/homepage-front-door.png */}
