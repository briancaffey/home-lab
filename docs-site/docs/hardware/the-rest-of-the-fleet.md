---
title: The Rest of the Fleet
description: The computers that aren't in the cluster — the operator machine, the spare hardware, and the wishlist.
tags: [hardware, laptops, wishlist]
---

# The Rest of the Fleet

Not every computer in the house is a cluster node. The machines outside the cluster shape it too, and one of them is arguably the most important machine in the whole system.

{/* screenshot: hardware/fleet-family-photo.jpg — Brian-provided photo slot */}

## MacBook Pro — the operator machine

My daily driver, and deliberately **not** a cluster node. This is the machine the lab is operated from: it holds the Git checkout, the kubeconfig, the certificate authority that the whole `.lan` TLS setup chains to, and the Keychain credentials that let AI agents open the password vault. When Claude Code works on the cluster, it works from here.

Keeping it separate from the cluster is intentional. The cluster should survive any of its own machines failing, and the operator machine should survive the cluster failing. That way there is always a working place to fix things from — the [break-glass runbook](/gitops/the-trio) assumes this machine exists. It does make the laptop its own single point of failure, which is why everything it uniquely holds is being copied into the vault, one credential at a time.

It could join the cluster, but it won't: a machine used to control and repair the cluster shouldn't also be subject to the cluster's own reboots and maintenance.

## Razer Blade 16 — no longer spare

This section used to describe a GPU laptop that did nothing for the lab. That changed on 2026-11-08: the Blade joined the cluster as **blade**, the seventh node, and its RTX 5090 Laptop now runs the speech models. It still dual-boots Windows for games, so it's a part-time node, and that's fine for what it hosts. Its entry is on [the nodes page](/hardware/nodes#blade--the-gaming-laptop).

## Laptops as nodes

Three laptops are cluster nodes now: two old ThinkPads, [x1](/hardware/nodes) and [t430](/hardware/nodes), and the gaming laptop, [blade](/hardware/nodes#blade--the-gaming-laptop). Converting a laptop takes several changes it doesn't come with: passwordless sudo, sleep and lid-switch disabled, WiFi power-save off, trust certificates installed, and a battery alert. A laptop can run as a server, but it still behaves like a laptop in ways you have to account for — and, as t430 taught me, a laptop that has *joined* the cluster hasn't necessarily had any of that prep applied. It can look `Ready` and still be one closed lid away from dropping out.

## Raspberry Pis — unused

A small stack of Pis, currently doing nothing. The most useful jobs they could take on:

- **Second DNS resolver** — the household currently depends on one Pi-hole on one node. A Pi in a separate failure domain is the standard fix, and it's a prerequisite for pointing the router's DHCP at Pi-hole network-wide.
- **Watchdog** — a small always-on box that pings the main machines and sends wake-on-LAN packets would handle waking spark when it goes offline.
- **Offsite backup target** — a Pi at a relative's house receiving nightly restic snapshots is the cheapest way to stop keeping all backups in one building.

None of these exist yet, but each is a small project.

## The wishlist

1. **Ethernet cabling** — the highest priority, and started. a1 and t430 have been wired since November 2026, behind a Netgear router and a TP-Link switch. The rest are still on WiFi, and every hard problem in this lab (storage replication, CI transfer speed, large image pulls, spark's instability) gets easier with cables. a3 is next, because the control plane's API is the thing that flaps. The first cables also taught me that a wired path has its own single points of failure: in December the Netgear hung and cut both wired nodes off for four and a half days ([the story](/hardware/nodes#mostly-wifi-and-the-first-cable-lesson)).
2. **A second Pi-hole / DNS failure domain** — see above; also enables household-wide ad-blocking.
3. **Offsite backups** — the remaining gap in the disaster-recovery plan.
4. **a3's storage and firmware** — the control plane's data disk is the fullest in the fleet, and the [September 2026 lockup](/hardware/nodes#a3--control-plane) added two more items: move the k3s data directory off the 5400 rpm hard disk onto the SSD, and flash a current BIOS on the Z790 board (it is on a 2023 release; newer ones ship the 14900K stability microcode natively). Both are hands-on-the-box jobs, which is why they are still on this list.
5. **More nodes from hardware I already own** — done twice now: an old ThinkPad (t430) joined as the sixth node, and the gaming laptop (blade) as the seventh. It cost nothing and added CPU headroom, which is the right kind of expansion. It now earns its keep, too: it runs the lab's [CPU-only text-to-speech service](/ai/nano-edge-tts). New computers are still not the priority — cables are.

{/* screenshot: hardware/wishlist-cables.jpg — optional: unused ethernet cable, Brian-provided */}
