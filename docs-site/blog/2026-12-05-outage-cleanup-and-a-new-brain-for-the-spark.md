---
title: "Outage, cleanup and a new brain for the Spark"
slug: outage-cleanup-and-a-new-brain-for-the-spark
authors: brian
tags: [ai, inference, alerting, incident, hardware, lessons]
description: "Two of my nodes were cut off for four and a half days and the alert that fired was one I had learned to ignore. Fixing that turned into a full day of work: a new local LLM on the DGX Spark, a 38-minute TTS restart cut to 77 seconds, a vault bridge that failed quietly, and about 1.1 TB of disk I didn't need."
draft: true
---

The quick honest take: two of my always-on nodes were offline for four and a half days, and I didn't notice. The alert fired on time. I ignored it, because that alert fired almost every day for machines that are supposed to be off. Fixing that turned into a long Saturday of other fixes: a new model in the Spark's LLM slot, a speech server that now restarts in 77 seconds instead of 38 minutes, a secrets bridge that failed without telling anyone, and a lot of deleted disk.

<!-- truncate -->

## The outage I didn't see

a1 and t430 are the two nodes I've wired so far. They sit behind a Netgear router and a TP-Link switch, on their own 192.168.4.x subnet off the eero. Around December 1st the Netgear hung. Both nodes were fine. They just couldn't reach anything.

`NodeDown` fired for both within five minutes. But a2 dual-boots into Windows for games, blade (the gaming laptop) does the same, and spark is often powered off, so `NodeDown` fired for one of them most days. I had stopped reading it. The rule worked, and I had trained myself to ignore it.

The fix was in the alert rules, not the network. `NodeDown` now pages only for the nodes that should always be up: a1, a3, x1 and t430. a2, spark and blade get a gentler `ExpectedHostOfflineLong` after 24 hours. And `TargetDown` stopped repeating the same news: one dead host is one alert, not one per exporter running on it. The [alerting page](/observability/alerting#always-on-nodes-and-expected-offline-ones) has the details.

## A new brain for the Spark

The DGX Spark runs one LLM at a time in a slot that Hermes, hn.fm and my LiteLLM gateway all call. As of today that's **Qwen4-35B-A3B in FP8**: a hybrid mixture-of-experts model with 35B parameters, 3B active per token, a 20B n-gram embedding table and an MTP head for speculative decoding. It takes text, images and video, and I serve it with 256K of context.

Getting it to start took three tries, and the lesson was about unified memory. vLLM's `gpu_memory_utilization` sets the engine's share of memory. The weights are about 38 GiB, so my first try was 0.42, and the engine refused to start. On a normal GPU, the 20 GB n-gram table sits in pinned host memory, outside that budget. On the Spark, host memory and GPU memory are the same memory, so it counts, and so does the page cache from reading a 56 GB checkpoint. At 0.62 it still refused, because the KV cache it had left couldn't hold even one full-length request. At 0.70 it has about 11 GiB of KV cache, roughly 704K tokens. To make room I parked the FLUX 3 Klein NIM on the Spark. FLUX 3 Klein is now served from a1's 4090 instead, and its prompt upsampler now runs BFL's own recipe on Qwen4, so it costs no extra VRAM.

I also learned from the model before this one, Inkling 2 Mini, which held the slot for three days. An image larger than vLLM's scheduler budget doesn't fail cleanly: it hangs or returns a 400. So Qwen4 caps images at 4 MP on the way in. Before switching anything over I ran a 17-case test set, then a stress run with a 12 MP image, pure noise, a panorama, 8 images in one request, 6 concurrent requests and a needle in 150K tokens. No restarts. Then LiteLLM, Hermes, hn.fm and club.lan moved over. One gotcha for clients: reasoning effort takes `low`, `high`, `xhigh` or `off`, and there is no `medium`.

The [inference fleet page](/ai/inference-fleet) has the full story.

## 38 minutes to 77 seconds

Magpie, NVIDIA's TTS NIM, compiled its TensorRT engines from scratch on every start. On a cold node that took up to 38 minutes, which meant hn.fm's radio had no voice for half an hour after any restart. Now that Magpie is pinned to blade, an init container builds the engines once and saves them as tarballs on blade's disk, stamped with the NIM version, profile and GPU. Every start after that just unpacks them. A restart takes 77 seconds now, and a rebuild, when something does change, takes about 4 minutes on the 5090. Studio Voice is pinned to blade too, so a2's 4090 stays free for video and 3D.

## The bridge that was up but locked

After a reschedule, the pod that connects External Secrets to Vaultwarden came up logged in but locked. Its startup script ran `export BW_SESSION="$(bw unlock …)"`, and `export` succeeds even when the command inside it fails, so the failed unlock was invisible. Every secret refresh got a 400, and four Argo CD apps went Degraded. Now a failed unlock crashes the pod so it gets restarted, and a five-minute loop unlocks the vault if it ever relocks. It's the second time this bridge has failed quietly, which is why the [Vaultwarden page](/platform/vaultwarden) now has two war stories.

## Host config that should have existed already

- **Kernel and NVIDIA driver move together.** Unattended upgrades installed a newer NVIDIA user space on a3 while the old kernel module stayed loaded, and the GPU refused work until a reboot. `scripts/node-gpu-update-hold.sh` now keeps kernel and NVIDIA packages out of unattended upgrades on every GPU node. Everything else still updates automatically.
- **SSH is key-only, and I checked.** I had assumed it already was. Ubuntu's sshd accepts passwords unless told otherwise, so `scripts/node-ssh-keyonly.sh` now sets it explicitly. The Mac is the only admin hub, and nodes can't SSH to each other.

## Cleanup

An old Cloudflare tunnel on a2 is gone, so nothing in the lab is reachable from the public internet now. local-studio is gone. So are the per-service inference hostnames (`trellis.lan`, `nano.lan` and a dozen more): Inference Club at club.lan is the one way in to every model now. The retired model generations on the Spark are gone too (Ripple-65B, Nemotron 3 Nano, Nemotron Omni, Bolt, Qwen-Image 2.1 and Qwen3.6-27B), about 420 GB. Docker images, venv volumes and caches across the other nodes added up to about 730 GB more.

## What I'm taking away

The outage is the lesson I'll remember. Nothing broke in a way monitoring couldn't see. Monitoring saw it, said so, and I had already decided not to listen. If an alert fires for something that's normal, the fix is to change the alert, not to get used to it.
