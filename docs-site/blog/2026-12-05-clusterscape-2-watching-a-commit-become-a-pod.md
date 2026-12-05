---
title: "Clusterscape 2.0: watching a commit become a pod"
slug: clusterscape-2-watching-a-commit-become-a-pod
authors: brian
tags: [3d, visualization, gitops, kubernetes, lessons]
description: "I rebuilt clusterscape, my 3D cluster explorer, around one idea: show where things come from. It now reads Forgejo, Harbor and Argo CD as well as Kubernetes, puts a GitOps district in front of the nodes, and replays a real change from commit to running pod as a guided tour."
draft: true
---

The quick honest take: the first version of clusterscape was a nice diorama. You could see which pods sat on which machine, and that was about it. It didn't show how anything got there. Version 2.0 is my attempt at a visualization that's ten times better in every way I care about. It's sharper, the sizes mean something, the data sources are obvious, and it can replay a real deployment from a commit on my laptop to a pod on a node. It's running locally, not deployed yet, and there's a lot left on the list. But the main idea works now.

{/* truncate */}

{/* screenshot: blog/clusterscape-2/hero.png — iso view of the whole archipelago with the GitOps district in front, night lighting */}

## What I asked for

I wrote the goal down before touching any code, because "make it better" is how you end up with more particles and nothing else. The list:

- **Crisp, a bit realistic, sci-fi neon.** Real metal and glass, lit like a scene and not a debug view.
- **Each service looks like itself.** A registry should look like a port, not like another glowing crystal.
- **Data flows you can follow,** without turning the scene into pipe spaghetti.
- **Obvious data sources.** If something is big or bright, I should be able to say which API made it so.
- **Sizes that mean something.**
- **A HUD** for hover and click, **guided tours**, and first-person, third-person and isometric cameras.
- Later: **narrated videos**, one per story (Inference Club, the Hermes agent, OpenShell policy).

## More than Kubernetes

Clusterscape 1.0 only read Kubernetes. That shows you where pods are, but not why they're there. On this cluster, the "why" is always the same chain: I push a commit, Forgejo Actions builds an image, Harbor stores it, CI bumps a tag in home-lab, and Argo CD syncs it. None of that is in the Kubernetes API.

So there's a new **systems collector** next to the cluster snapshot. It reads:

- **Forgejo:** repos, commits from the last 14 days, and Actions runs.
- **Harbor:** projects, repositories and image sizes, including the docker.io and ghcr.io pull-through caches.
- **Argo CD:** all 60 applications, with sync status, health and history.

Then it stitches them into **real rollouts**. It finds a "deploy: image abc123" commit in home-lab, looks up which Harbor image has that tag, which CI run built that commit, and which repo the commit came from. It's a join across three APIs that don't know about each other, and the git SHA is the only key they share.

The public site is a static build, and most of my Forgejo repos are private. The collector redacts private repo names, descriptions and commit messages, but only *after* stitching. If it redacted first, the joins would fail. Private repos keep their activity numbers and lose everything else. A final pass strips tailnet hostnames, tailnet IPs and keys, the same as the cluster snapshot. The collector is `scripts/systems.mjs` in the clusterscape repo, and it's short enough to read.

## The look

{/* screenshot: blog/clusterscape-2/island-closeup.png — close-up of one node platform: metal deck, neon trim, GPU reactor, RAM/disk tanks */}

Most of the visual upgrade is lighting and materials, not extra objects:

- **Environment lighting from Lightformers,** so the metal reflects something that looks like a studio, not a flat gray sky.
- **Physical metal platforms with neon trims** for nodes, plus corner pylons and a glow underneath.
- **Post-processing that stays out of the way:** AgX tone mapping (bright neon doesn't blow out to white the way it did with ACES), N8AO ambient occlusion, bloom only on things that should glow, and a small amount of chromatic aberration and grain.
- **A neon floor grid with subnet zones,** so the 192.168.4/5/6 split is something you can see.

**Sizes come from real numbers now.** The GPU reactor's height comes from GPU memory, so spark's GB10 with 128 GB of unified memory towers over the 24 GB cards. RAM and disk tanks scale with capacity. If something looks big, it is big.

**The layout doesn't collide anymore.** The control plane (a3) sits in the middle. Every other node goes on a ring, grouped by subnet, and the ring radius is solved from the island sizes, so islands never overlap however many nodes I add. In 1.0 I placed them by hand, and adding blade and t430 made a mess.

## The GitOps district

{/* screenshot: blog/clusterscape-2/gitops-district.png — the five stations in front of the archipelago, tethers back to a2 */}

In front of the nodes there's a new row of five stations, one per system in the deploy chain. Each one has its own shape:

- **MacBook:** a laptop with code typing itself on the screen. Every change starts here.
- **Forgejo:** a small skyline with one tower per repo. Tower height is commits over the last 14 days, so you can see at a glance which projects I've been busy with.
- **Actions runner:** an assembly ring, coloured by how the last run ended.
- **Harbor:** a container port. Container size follows image size. The docker.io and ghcr.io caches are piers, and there's a gantry crane.
- **Argo CD:** a control tower with one bead per application, coloured by sync and health, and a radar beam sweeping around it.

Every station except the MacBook has a tether back to the node whose pods actually run it. Today all four go to a2, and that matches something I already knew from experience: when a2 boots into Windows for games, Forgejo, Harbor and Argo CD all go down together. Now the scene shows it too.

## Flows without spaghetti

A rollout is drawn as seven legs: **push, trigger, build, bump, detect, sync, pull.** Each leg is a raised arc with its own kind of packet: a commit orb, a webhook spark, a shipping container, a sync ring. Only the current rollout is animated, and when nothing is happening the arcs stay quiet. That was the rule from 1.0 that I wanted to keep: calm by default, detail when you ask for it.

## Tours

{/* screenshot: blog/clusterscape-2/tour-step-3.png — GitOps tour, step 3 (build), camera on the runner ring with the caption panel open */}

Tours run on a small data-driven engine. A tour is a list of steps. Each step has a camera framing, things to highlight, a flow leg to play, and a caption built from the live data rather than written by hand. A cinematic camera moves between steps, beacons mark what to look at, and every step has a deep link: `?tour=gitops&step=3&play=1` opens the tour at the build step and plays it. Adding `&capture=1` hides the UI chrome for video recording.

The first tour is GitOps, and it doesn't use an example. It replays the newest rollout the collector found. Today that was a real hn.fm change: a commit at 13:16, run #65 on the runner, which took **11 min 52 s**, an **806 MB** image pushed to `apps/hnfm-hyperframes`, and the home-lab tag bump 15 seconds after the push. When tomorrow's commit lands, the tour will tell tomorrow's story.

:::warning[🔥 War story]
The stitch isn't perfect yet, and the tour shows it. For today's hn.fm rollout, the first five legs line up to the second. The Argo CD leg matched the wrong app. It picked `home-apps-root`, the app-of-apps, and reported that app's last sync time, which was days old, so the "commit to live" total at the end is wrong. Argo's history records the revision of home-lab it synced, and the root app and the hn.fm app both track that same repo. Matching on the SHA alone can't tell them apart. The fix is to match on the path the bump touched, and it's on the list. I'm leaving this here on purpose: when every arrow comes from real data, the bad joins show up too.
:::

## The dev loop

The thing that made a day like this possible was a fast loop. `next dev` runs on the Mac with hot reload, fed by a small local bridge. The bridge collects from the cluster through `ssh a3 k3s kubectl`, because macOS's Local Network privacy blocks the Mac's own kubectl from reaching the LAN while ssh works fine. It reads Forgejo and Harbor through their APIs, with tokens pulled from Vaultwarden when it starts, so nothing is written to disk. For visual checks, a headless Chrome script takes screenshots at fixed camera positions, and I compare them before and after a change. There's no image rebuild per change. The container build only happens when I push.

## What's next

The roadmap moved into Forgejo issues on the clusterscape repo: seven milestones and 22 issues.

1. **World 2.0:** the look and layout above.
2. **GitOps systems layer:** the collector and the district.
3. **Guided tours:** more tours, not just GitOps.
4. **Service dioramas:** walk into an app and see what's inside it (Harbor's port is a first taste).
5. **Video pipeline:** narrated videos made from tours.
6. **Agents and policy:** what Hermes does, and what OpenShell policy lets it do.
7. **Performance and live:** instancing, and the in-cluster live bridge.

I've already made one sample video with HyperFrames: an intro card, a screen recording of the GitOps tour in capture mode, and an outro. It's rough, but the pipeline works from start to finish, and that was the point.

{/* screenshot: blog/clusterscape-2/video-frame.png — a frame from the HyperFrames sample video (intro card or tour mid-flight) */}

## What I'm taking away

The biggest improvement wasn't bloom or metal. It was adding the data sources that explain *why* the cluster looks the way it does. Kubernetes tells you what's running. Git, the registry and the GitOps controller tell you how it got there, and joining them on a commit SHA turned a pretty picture into something that can tell a true story. It also shows where the story has gaps, which I didn't expect to find useful.
