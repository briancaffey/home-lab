---
title: The Seven Machines
description: The seven nodes that make up the cluster — three RTX 4090 towers, an RTX 5090 gaming laptop, two repurposed ThinkPads, and an arm64 DGX Spark.
tags: [hardware, nodes, k3s]
---

# The Seven Machines

The cluster grew around GPUs first. The main goal was to run AI inference at home, so the machines were chosen for that, and the other services — media, photos, documents, Git — were added later because the hardware was already running.

It is seven different computers on one home network, mostly on WiFi, running k3s. They are not identical, and several design decisions in this lab exist to work around the specific limits of a specific machine.

| node | role | CPU arch | GPU | notes |
|------|------|----------|-----|-------|
| **a3** | control plane + worker | amd64 | RTX 4090 | i9-14900K; runs the single k3s server |
| **a2** | worker | amd64 | RTX 4090 | the busiest node; most disk |
| **a1** | worker | amd64 | RTX 4090 | image generation (FLUX 3 Klein); wired, on the .4.x subnet |
| **blade** | worker | amd64 | RTX 5090 Laptop (24 GB) | gaming laptop; speech models; dual-boots |
| **x1** | worker | amd64 | none | CPU-only laptop |
| **t430** | worker | amd64 | none | CPU-only ThinkPad; wired, on the .4.x subnet; runs the CPU-only TTS |
| **spark** | worker | arm64 | GB10 (128 GB unified) | arm64; the local LLM; often offline |

a2, blade and spark come and go on purpose: a2 and blade dual-boot into Windows, and spark is sometimes powered off. The other four are expected to be up all the time, and since December 2026 [the alerts](/observability/alerting) treat the two groups differently.

```mermaid
flowchart LR
  subgraph lan["192.168.5.x — main LAN (WiFi)"]
    a3["a3 · .173<br/>control plane"]
    a2["a2 · .96<br/>RTX 4090"]
    x1["x1 · .174<br/>ThinkPad"]
  end
  subgraph lan4["192.168.4.x — wired"]
    a1["a1 · .25<br/>RTX 4090"]
    t430["t430 · .35<br/>ThinkPad, CPU"]
  end
  subgraph lan6["192.168.6.x — other subnet"]
    spark["spark · .19<br/>DGX Spark"]
    blade["blade · .3<br/>RTX 5090 Laptop"]
  end
  lan <--> router(("eero mesh"))
  lan4 <--> netgear["Netgear router<br/>+ TP-Link switch"] <--> router
  lan6 <--> router
```

## a3 — control plane

a3 runs the single k3s server, so if it goes down the cluster's API goes with it. The server uses SQLite rather than an HA setup, which is a known and accepted risk. a3 also has an RTX 4090, a 2.6 TB data disk, and hosts the services that most need stable leadership: the password vault, Prometheus, and the platform's object storage.

It is an i9-14900K on an ASUS Z790 board, and in September 2026 it taught me the most expensive lesson in this lab so far.

:::warning[🔥 War story]
On 2026-09-22 I found a3 hot to the touch, blowing hot air, and unreachable over SSH. It had been like that for **nine hours**, and because a3 is the only control plane, the cluster API had been degraded the whole time. My first guess was a fan or a runaway GPU job. It was neither. A Linux kernel bug on the old 6.17 kernel had put two CPU cores into an infinite loop *inside the kernel*: a `fuser` process reading `/proc/*/maps` and a `kubectl` taking a page fault had both got stuck walking the same memory-map tree. Two cores at full turbo clock in a spin loop for nine hours *is* the heat. The same stuck path held the kernel's networking lock, so SSH, NetworkManager and k3s wedged with it. The kernel knew exactly what was happening — `soft lockup - CPU#12 stuck for 30629s` was the last line in the journal — but nothing on the box was configured to do anything about it. A headless machine in a kernel lockup is a space heater until a human walks over.

Why was a3 on a buggy kernel? It had a bare kernel package with no meta-package, so it never received point releases, while a1 had quietly moved on to the 7.0 HWE line without a single lockup. And the `intel-microcode` package had been removed at some point, so the 14900K was running 2023 BIOS microcode — the kernel had been tainting itself `CPU_OUT_OF_SPEC` at every boot and I had never looked. Not the cause, but exactly the CPU you do not want running stale microcode.
:::

The fix has three layers, all in [`scripts/node-lockup-guard.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-lockup-guard.sh), which now runs on every amd64 node as part of standard prep: the kernel is told to **panic and reboot** on a soft or hard lockup instead of spinning (about 75 seconds from stuck to booting again), the Intel chipset's **hardware watchdog** is loaded at boot and armed by systemd so the board resets itself even if PID 1 dies, and `intel-microcode` is back so the CPU boots on current microcode. On a3 the script also installed the HWE kernel meta-package, which moved it to 7.0 and, more importantly, means it keeps getting updates. A matching set of [alerts](/observability/alerting) now fires on a CPU pinned in kernel mode, a hot core, an I/O stall, or an unexpected reboot. The full postmortem, traces included, is [`docs/22`](https://github.com/briancaffey/home-lab/blob/main/docs/22-a3-thermal-runaway-postmortem.md) in the repo.

The guard got its first real test in November 2026. I tried the [TRELLIS.2](/ai/trellis2) image-to-3D model on a3's 4090, and both test generations hit a different kernel bug (`kernel BUG at fs/namei.c:934` on 7.0.0-42) during their heavy compile and IO burst. Panic-on-oops rebooted a3 each time and the cluster was back in about five minutes, with no one touching it. The journal had nothing, so the traces came from `/var/lib/systemd/pstore` instead. The outcome is a placement rule: bursty GPU jobs stay off the control plane, and TRELLIS runs on a2.

The investigation also surfaced a slower problem: a3's k3s data directory — containerd's image store plus about 14 GB of node-local database volumes — lives on a 5400 rpm hard disk, so every reboot is followed by roughly fifteen minutes of saturated I/O while everything restarts. That was not the cause of the heat, but it is why pods on a3 look flaky after a reboot. Since then the cluster database and the node-local volumes have moved onto the SSD, and bulk data (object storage, audiobook media) stays on the HDD on purpose, so the 228 GB SSD only holds what needs to be fast. The details are in the addendum to [`docs/22`](https://github.com/briancaffey/home-lab/blob/main/docs/22-a3-thermal-runaway-postmortem.md). A BIOS update is still on a3's list.

## a2 — the busiest node

a2 runs the most services, by a wide margin: the household DNS (Pi-hole), the Git forge, the container registry, the CI runner, every media service, and the backup target. It handles this because it has the most disk — two 2 TB NVMe drives plus 6 TB and 4 TB hard drives, and a nearly empty 5.5 TB disk used as the landing zone for downloads, backups, and storage replicas. New services usually go here.

a2 is also my gaming PC. It dual-boots Windows, so it shows up as `NotReady` often, and that's expected. The trouble is everything else it hosts: Argo CD, Forgejo, Harbor, and Pi-hole, which in-cluster `*.lan` DNS forwards to. Most of the time a2 comes back from Windows and everything just reconnects. In November 2026 it didn't.

:::warning[🔥 War story]
After a routine update and reboot, a2 deadlocked against itself. Pi-hole's pod binds `hostPort: 53`, which means the node's own DNS lookups get DNAT'd into the Pi-hole pod. That pod had no image to run. Meanwhile the kubelet's image garbage collector had cleared the image cache, because the root disk was at 85% and that is exactly the kubelet's default high threshold. It removed everything, including the `pause` image every pod sandbox needs. Harbor runs on a2 too, so a2 had to pull Harbor's images through Harbor, which wasn't running, and every pull needed DNS, which was a pod with no image. Each piece was waiting on another. I broke the loop by hand: I scaled Pi-hole to 0 so a2's DNS fell through to something that answered, pulled the missing images straight into containerd with `k3s ctr`, and brought Pi-hole back once Harbor was up. It's the [July Pi-hole deadlock](/blog/2026/07/07/the-pihole-deadlock) again in a new form, and the lesson is the same: **a node should never depend on a pod it hosts in order to start that pod.** Three follow-ups: CoreDNS answering `*.lan` itself, a2's resolver pointed at the router, and enough free disk on a2 that image GC never kicks in during a boot.
:::

## a1 — image generation

The third RTX 4090 machine. It used to host the speech stack, but in November 2026 its card went to [FLUX 3 Image Klein](/ai/flux3-klein) in fp8 (`flux3-klein-4090`), and the speech models moved to [blade](#blade--the-gaming-laptop). Since December 2026 a1 is where FLUX 3 Klein is actually served from. It runs fewer standing services than a2 or a3. It has an ethernet cable now and sits on the wired 192.168.4.x subnet alongside t430. It was also the control group in the a3 story above: same hardware class, HWE kernel, weeks of uptime, zero lockups.

:::warning[🔥 War story]
For about nineteen days a1's RTX 4090 did nothing, and nothing told me. a1 gets its NVIDIA driver from Ubuntu's prebuilt `linux-modules-nvidia-595-open-*` packages, a kernel module built for one exact kernel, rather than DKMS compiling it on the box. The meta package that's supposed to track the newest kernel got stuck on an old one, while newer kernels kept installing and becoming the default. So a1 booted a kernel without `nvidia.ko`. The node was `Ready`, the pods that didn't need a GPU ran fine, and the GPU workloads went quiet. That looks the same as being parked, and "parked is not down" is a rule I built into [alerting](/observability/alerting) on purpose. Installing the module meta package for the running kernel brought the card back. a2 and a3 use `nvidia-dkms`, which rebuilds the module on every kernel install, so they don't have this failure mode. The lesson: with prebuilt kernel modules, **the driver and the kernel are two packages that have to move together**, and I need a check for "this GPU node has no GPU," not only for "this pod is down."
:::

## blade — the gaming laptop

A Razer Blade 16 with an RTX 5090 Laptop GPU (24 GB, Blackwell). It joined the cluster on 2026-11-08 as an agent. It's a WiFi laptop on the 192.168.6.x subnet next to spark, and it dual-boots Windows for games, so like a2 it is sometimes simply not there. That's acceptable for what it runs: the NVIDIA speech NIMs, [Magpie TTS](/ai/inference-fleet#voices-live-on-blade) and Studio Voice. Since December 2026 both are pinned to blade, which keeps a2's 4090 free for the LTX-2.5 video server and [TRELLIS.2](/ai/trellis2). If blade is booted into Windows, the lab's GPU voices are offline, and I accept that.

Its NVIDIA driver comes from Ubuntu's prebuilt `linux-modules-nvidia-580-open-<kernel>` packages, which is the same setup that cost a1 nineteen days (story below). blade had its own small version on the day it joined: it had booted a newer kernel with no matching module, and the GPU wasn't there. So after any kernel change on blade, the first thing I run is `nvidia-smi`. Since December, unattended upgrades can't change the kernel or the driver at all (see [Holding the kernel and the driver together](#holding-the-kernel-and-the-driver-together)).

## x1 — the laptop node

A ThinkPad X1 Carbon, CPU-only, added to the cluster to host [Hermes](/ai/hermes) — the in-cluster AI agent — and the browser-based code editor. A laptop works well as an agent host: it is quiet and low-power, and its battery acts as a built-in UPS. One caveat is that the battery can also mask a power problem: if the power cable comes loose, the machine keeps running until the battery drains and then shuts down. It now has a battery alert for this reason.

## t430 — the second laptop node

An old ThinkPad T430: four cores, 8 GB of RAM, a ~108 GB SATA SSD, and no GPU. It's the weakest machine in the fleet by a wide margin, which is exactly the point — it's here to soak up small CPU-only services and free the 4090 machines to do GPU work. Like x1, it is deliberately **not** a Longhorn storage member and holds no GPU role: a weak old laptop is a bad home for replicated storage or model weights. It also sits on its own subnet (192.168.4.x), so it was a useful test that a node doesn't have to share the main LAN to join. Since November 2026 it is wired, on the same switch as a1.

For months it had no workloads at all. In November 2026 it got its first one, and to my surprise it's an inference service: [nano-edge-tts](/ai/nano-edge-tts), a text-to-speech model small enough that this 2012 i5-3320M runs it about 7 times faster than real time. The weights are baked into the image, so the "no model weights on a weak laptop" rule still holds in spirit: there's no volume and nothing to lose if the node dies.

Onboarding it is where the interesting part happened.

:::warning[🔥 War story]
t430 showed up as `Ready` in `kubectl get nodes`, and I very nearly ticked the box and moved on. But *joining* a cluster and being *prepped* for one are different things. The join only needs a token; everything that actually keeps a laptop node healthy is separate host prep — masking sleep and suspend, telling it to ignore the lid closing, turning off WiFi power-save (the single change that stops a laptop node flapping to `NotReady`), raising the inotify limits so file-watching pods don't crashloop, trusting the LAN certificate authority, and pinning `harbor.lan`. On t430, all of that had been silently skipped. (The list has since grown by one: the kernel lockup guard from the a3 story above is now mandatory prep too.) It was `Ready` by luck, not by readiness. The lesson I keep relearning: a green node status only tells you the kubelet is talking to the API — it says nothing about whether the prep took. Verify the prep, don't trust the status.
:::

## spark — the arm64 node

An NVIDIA DGX Spark: arm64, a GB10 chip, and **128 GB of unified memory** shared between the GPU and CPU, which lets it hold models that do not fit on the 4090s. It differs from the other nodes in several ways: a different CPU architecture (images must be multi-arch to run on it), a different subnet, and frequent downtime. The cluster treats it as a specialist and runs nothing critical on it. Its main job is the lab's local LLM slot, which since December 2026 holds [Qwen4-35B-A3B in FP8](/ai/inference-fleet), the model [Hermes](/ai/hermes) uses when it isn't on my ChatGPT subscription. That model needs about 70% of spark's memory, so the big image models that used to live here are parked: [Qwen-Image 2.1](/ai/qwen-image) since November, and [FLUX 3 Image Klein](/ai/flux3-klein) (both the bf16 build and the NVIDIA NIM) since December, when Klein's serving moved to a1. Music generation and speech-to-text still run on spark next to the LLM. spark is still on WiFi, which truncates multi-GB downloads, so model weights and images are staged on the node before a swap rather than pulled at startup.

In December I also deleted the old model generations from spark's disk: Ripple-65B, Nemotron 3 Nano, Nemotron Omni, Bolt, Qwen-Image 2.1 and Qwen3.6-27B, about 420 GB. Their overlays are still in git, but bringing one back now means downloading it again.

## Patch day

On 2026-11-07 I fully updated and rebooted a1, a2 and a3. a1 and a3 are now on the 7.0.0-42 HWE kernel and a2 on 6.8.0-149, all through kernel meta packages so they keep receiving fixes (the a3 story above is why). I skipped spark on purpose: it's the arm64 odd one out and was busy serving. The two stories above both came out of that one patch day. Rebooting everything at once is how I find out which nodes have been running on luck.

## Holding the kernel and the driver together

Two of the stories on this page, a1's missing module and a2's occasional NVML mismatch, have the same root: the kernel and the NVIDIA driver changed at different times. In December 2026 it happened again, to a3. Ubuntu's unattended upgrades installed a newer NVIDIA user space (580.196) one morning while the old 580.178 kernel module stayed loaded, and a3's GPU refused new work with "Driver/library version mismatch" until a reboot.

So the GPU nodes (a1, a2, a3, blade, spark) now run [`scripts/node-gpu-update-hold.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-gpu-update-hold.sh). It adds an apt drop-in that keeps kernel and NVIDIA packages out of unattended upgrades. Everything else, such as OpenSSL and sudo, still updates by itself. The kernel is held *with* the driver on purpose: on the nodes with prebuilt modules, letting the kernel move alone is exactly how a1 booted without `nvidia.ko`. Those two now move together, by hand, one node at a time: drain, `apt full-upgrade`, check the new kernel has its module, reboot, `nvidia-smi`, uncordon. The daily health report keeps listing held updates and "reboot required", so they don't get forgotten.

The same day, [`scripts/node-ssh-keyonly.sh`](https://github.com/briancaffey/home-lab/blob/main/scripts/node-ssh-keyonly.sh) made SSH key-only on every node. Ubuntu's sshd allows passwords unless something says otherwise, so I now set it explicitly instead of assuming. The Mac is the admin hub, and I deliberately did not set up SSH between nodes: a node that gets compromised shouldn't come with keys to the others.

## Cleanup day

The same week I removed things nobody was using. An old Cloudflare tunnel (`cloudflared`) on a2 is gone, so nothing in the lab is reachable from the public internet anymore; [remote access](/foundations/networking#remote-access-without-opening-ports) is Tailscale only. local-studio, an experiment I had ported to Kubernetes, is gone entirely. And about 730 GB of disk that could all be re-created came back across the nodes: Docker images, Python venv volumes and caches. That is on top of the ~420 GB of retired models on spark.

## Mostly WiFi, and the first cable lesson

For most of this lab's life no machine had a live ethernet cable, and storage replication, CI image pushes and multi-GB model downloads all ran over consumer WiFi. In November 2026 a1 and t430 got cables: the eero feeds a Netgear router, which feeds a TP-Link switch, and the two nodes sit behind it on 192.168.4.x. a2, a3, x1, spark and blade are still on WiFi, and cabling a3 next is the highest-value upgrade on [the wishlist](/hardware/the-rest-of-the-fleet).

:::warning[🔥 War story]
The cable introduced a failure WiFi never had: one box in the middle. Around 2026-12-01 the Netgear hung. a1 and t430 were both fine, but neither could reach anything, and they stayed cut off for about four and a half days, until I power-cycled the Netgear on 2026-12-05 (restarting the switch alone didn't help). The `NodeDown` alert fired on time. I didn't notice it, because a2 dual-boots and spark is often off, so `NodeDown` fired for one of them most days and I had learned to ignore it. An alert that is usually noise hides the one time it isn't. The fix was in the alerts, not the network: `NodeDown` now pages only for the nodes that should always be up, and the ones that are often offline get a gentler alert after a day. The details are on the [alerting page](/observability/alerting#always-on-nodes-and-expected-offline-ones).
:::
