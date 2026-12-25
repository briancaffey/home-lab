---
title: "FLUX 3 Image Klein: One Model, Two Placements"
description: Black Forest Labs' 5.6B image model, with edits from ten references, layout boxes, and a 9B prompt upsampler in front. It runs bf16 on spark, and an fp8 variant fits an RTX 4090, with BFL's upsampler recipe running on the spark LLM instead.
tags: [ai, inference, image, spark, flux]
repo_path: services/flux3-klein/
---

# FLUX 3 Image Klein

:::info[Served from a1 since December 2026]
The spark build on this page is parked (`replicas: 0`), and so is the third build, NVIDIA's FLUX 3 Klein NIM, also on spark. Both made room for the [local LLM](./inference-fleet.md), which needs about two thirds of spark's memory. FLUX 3 Klein is now served by the **fp8 build on a1's 4090**, which you reach through Inference Club at club.lan as `flux-3-image-klein-fp8`. Prompt upsampling is back too: since 2026-12-05 the a1 build runs [BFL's upsampler recipe on the LLM in the spark-llm slot](#the-upsampler-on-the-local-llm) instead of the 9B model that lived in the spark pod. That LLM was Qwen4 at first and is Mistral 5 Nano since 2026-12-25.
:::

**What it is:** [FLUX 3 Image Klein](https://huggingface.co/black-forest-labs/flux-3-image-klein), Black Forest Labs' October 2026 image model, served by a small FastAPI wrapper around BFL's own reference package and reached through Inference Club at club.lan, by model id. One model does text-to-image, editing against up to ten reference images, and bounding-box layout ("put the mug here, the laptop there"). A **prompt upsampler** sits in front of it, so a short prompt becomes a full scene caption before the image model sees it.

**Why I run it:** one model covers generation, multi-reference edits and layout, and it's the first image model I've run with an official answer to "my prompts are too short." BFL's model card says plainly that the upsampler belongs in front of the model. Klein is a 16-step distilled flow model sampled without classifier-free guidance, which makes it fast per image, but it expects a detailed caption. The upsampler (`flux-3-image-klein-pup`, a 9B Qwen3.5 vision-language model) writes that caption. For edits, it reads the references and the instruction and describes the target image. So the upsampler isn't optional here, and the hard part of placing Klein was fitting it.

{/* screenshot: ai/flux3-klein-upsample-before-after.png — the same short prompt with upsampling off vs on, plus the upsampled caption */}

## What's in the box

- A **5.6B flow-map DiT**, about 11 GB in bf16. The repo also ships a rowwise **fp8** export (6.3 GB, which runs on Ada and newer) and an **NVFP4** one (5.3 GB, Blackwell only).
- A **Qwen3-VL-4B** text encoder, about 9 GB in bf16.
- The autoencoder.
- The **prompt upsampler**, 18.8 GB, served by vLLM inside the spark pod. The a1 build doesn't load it (see [below](#the-upsampler-on-the-local-llm)).

License: FLUX Kommunity License, which is free under $5M revenue. The repo is gated, and the license is accepted on the Hugging Face account behind the cluster's `hf-token` secret.

## Two placements (plus a NIM)

```mermaid
flowchart LR
    subgraph spark["spark · GB10, 128 GB unified"]
        S["flux3-klein<br/>bf16 DiT + encoder<br/>+ upsampler on vLLM<br/>~45 GB resident<br/>(parked)"]
    end
    subgraph a1["a1 · RTX 4090, 24 GB"]
        A["flux3-klein-4090<br/>fp8 DiT + bf16 encoder<br/>~16 GB resident<br/>(serving since Dec 2026)"]
    end
    subgraph slot["spark · spark-llm slot"]
        Q["Mistral 5 Nano<br/>(already running)"]
    end
    A -->|"BFL recipe over<br/>/v1/chat/completions"| Q
    A -. "spark away: prompt as typed" .-> A
    C(("club.lan")) --> A
```

**Home: spark.** Everything is resident in unified memory: the bf16 DiT, the encoder, and the upsampler on vLLM (given about 22% of the GB10). That's roughly 45 GB in total, and it [took Qwen-Image's slot](./qwen-image.md), because both models plus LM Studio, acestep and nemotron-asr don't fit together. There's no custom image. The pod reuses the arm64 `vllm/vllm-openai:nightly` image spark already had, which has a recent enough vLLM for Qwen3.5, and pip-installs BFL's package at start, pinned to a commit SHA, through a hostPath pip cache. Manifest: [`services/flux3-klein/flux3-klein.yaml`](https://github.com/briancaffey/home-lab/blob/main/services/flux3-klein/flux3-klein.yaml).

**The 4090 variant: a1.** This is the "does it fit a consumer GPU" answer. The fp8 DiT and the bf16 encoder take about 16 GB, which leaves the rest of the 24 GB card for activations. The 9B upsampler doesn't fit next to them. It used to borrow the spark pod's upsampler over the network, and now it borrows the local LLM instead (next section). It used to ship at `replicas: 0`, because a1's card belonged to the speech stack. The speech models have since moved to blade, and since December 2026 this is the build that serves FLUX 3 Klein. The manifest is in [`services/flux3-klein/a1/`](https://github.com/briancaffey/home-lab/tree/main/services/flux3-klein/a1).

**The third build: the NIM on spark.** NVIDIA also packages this model as a NIM ([`services/flux3-klein-nim/`](https://github.com/briancaffey/home-lab/tree/main/services/flux3-klein-nim)), served with SGLang Diffusion in fp8. NVIDIA's support matrix asks for at least 48 GB of GPU memory, so spark is the only supported fit here. I measured about 8.5 s per 1024² image in fp8. It's parked too, since December 2026, for the same reason as the bf16 build.

The a1 variant also avoids a1's hard disk entirely. Its weights are a pre-assembled directory on the SSD, verified with sha256, because a1's 6 TB HDD was silently corrupting large writes: three copies of the 6.3 GB fp8 file came out with three different wrong checksums.

:::warning[🔥 War story]
The model does native 4K, so on day one I asked spark for a 4K image, and the whole node wedged. BFL's reference code decodes the entire latent in fp32 in one pass, so decode memory grows with the pixel count. At 8.3 MP that meant tens of GB on top of Klein's 45 GB and everything else living on spark. The GB10's unified memory is also the operating system's memory, so when the decode overran it, the GPU didn't just get an out-of-memory error. The OS ran out of memory too. The fix is a pixel budget in [`server.py`](https://github.com/briancaffey/home-lab/blob/main/services/flux3-klein/server.py): about 4.4 MP per image, which covers the 2K presets and returns a polite 400 above that. The Service also doesn't advertise the `4k` feature, so the inference.club playground never shows 4K presets for this model. The lesson I took: **on unified memory, "the GPU has room" and "the machine has room" are the same question.** Budget for the node's other tenants, not just your own weights.
:::

## The upsampler, on the local LLM

When I parked the spark build, the upsampler went with it, and for a few days prompts reached Klein as typed. Running BFL's 9B pup somewhere else wasn't an option. It is 18.8 GB of bf16 weights and took about 27 GB as it ran on spark (`PUP_MEMORY` 0.22). That doesn't fit on a1 next to the image model, and it doesn't fit on spark next to the LLM.

My fix: keep BFL's recipe and swap the model under it. The server has a `PUP_MODE=openai` mode that takes everything from BFL's `flux3` package except the weights:

- the four system prompts (`t2i`, `i2i`, `t2i_bbox`, `i2i_bbox`)
- the reference preprocessing (a pixel budget, then JPEG at quality 92)
- the i2i scaffolds that frame the references and the instruction
- the sampling settings (temperature 0, up to 3584 tokens, presence penalty 1.5 for t2i)
- the bounding-box plan and reconcile steps, so layout boxes survive the rewrite

It sends that to the model in the spark-llm slot over the OpenAI chat API, using in-cluster Service DNS. Since 2026-12-25 that's Mistral 5 Nano; before that it was Qwen4. Changing it took one line, `PUP_MODEL`. BFL's recipe wants thinking turned off, which Mistral can't do by itself, so [the slot takes care of that](./inference-fleet.md#swapping-the-model-without-touching-every-app). The model is already loaded for everything else, so upsampling costs **zero extra VRAM**. If spark is away, or the call fails for any reason, the server uses the prompt as typed rather than failing the image. The mode is documented in the [`server.py`](https://github.com/briancaffey/home-lab/blob/main/services/flux3-klein/server.py) docstring, and the a1 manifest header in [`services/flux3-klein/a1/`](https://github.com/briancaffey/home-lab/tree/main/services/flux3-klein/a1) explains the placement.

{/* screenshot: ai/flux3-klein-upsample.png — a short prompt and the caption the local LLM wrote for it, next to the rendered image */}

## Serving

One generation at a time behind an asyncio lock. In the spark build the upsampler has its own lock, so another caller could borrow it while spark was rendering. A warm-up render at startup means `/health` only turns green after a real image has come out. The first start can include a ~40 GB download plus vLLM initialization, so the startup probe allows two hours.

| Endpoint | Shape | Who uses it |
|---|---|---|
| `POST /v1/generate` | native JSON: prompt, base64 refs, boxes, size, steps, seed, upsample | me, scripts |
| `POST /v1/upsample` | prompt (+ refs, + boxes) → the caption the DiT will see | the spark build only (`PUP_MODE=local`) |
| `POST /v1/images/generations` | OpenAI images API, plus seed/steps/upsample/boxes | the inference.club agent |
| `POST /v1/images/edits` | OpenAI multipart, `image[]` + `prompt` | same |
| `GET /files/{name}` | a saved PNG | browsing outputs |

The Service carries the same `inference-club.com/type: image` discovery labels as the other image models, and its model annotation lists `prompt-upsampling` and `layout-boxes` as features. Those switch on the matching controls in the inference.club playground, so the agent routes images to it with no code change. There is no per-service `.lan` hostname anymore: you reach it through club.lan, and in-cluster callers use its Service DNS name. It deploys as the `svc-flux3-klein` Argo CD Application in [`clusters/home/argocd/apps/home-services.yaml`](https://github.com/briancaffey/home-lab/blob/main/clusters/home/argocd/apps/home-services.yaml), with the fleet-wide `ignoreDifferences` on replicas, so I decide which image model is awake.

Manifests: [`services/flux3-klein/`](https://github.com/briancaffey/home-lab/tree/main/services/flux3-klein).
