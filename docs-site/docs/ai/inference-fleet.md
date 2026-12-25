---
title: The Inference Fleet
description: A dozen AI model servers sharing three RTX 4090s, an RTX 5090 laptop and one exotic ARM box (plus a couple on old laptop CPUs) — and why half of them are asleep at any given moment.
tags: [ai, inference, vllm, gpu]
repo_path: services/
---

# The Inference Fleet

**What it is:** a namespace called `inference-club` where AI models live as Kubernetes services — a multimodal LLM, speech-to-text, text-to-speech, image generation, video generation, image-to-3D, speech enhancement, web scraping, and a bench of parked experiments. Each one is a container wrapping a model server (most are [vLLM](https://github.com/vllm-project/vllm), some are NVIDIA NIMs or custom servers). They all sit behind one front door: **Inference Club at club.lan**, which gives me one UI and one OpenAI-style API (`/v1/chat/completions`, `/v1/images/generations`, `/v1/audio/speech`, `/v1/catalog`, …) with a club token. You pick a service by model id. Each service used to have its own `https://<name>.lan` hostname too. I retired those on 2026-12-05: Inference Club is the one interface for inference now. In-cluster callers use Service DNS (`<svc>.inference-club.svc.cluster.local`), and [LiteLLM](./litellm.md) at litellm.lan stays as the in-cluster LLM gateway and admin UI.

**Why I run it:** because "call an API" and "own the API" are different hobbies. Running models at home means no per-token bills for experimentation, no rate limits, no data leaving the house — and a forcing function to actually understand GPUs, VRAM, and scheduling. The fleet is the *reason* this cluster exists; everything else on this site is supporting cast.

{/* screenshot: ai/inference-fleet-club-catalog.png — the model catalog at club.lan, one card per service */}

## The roster

```mermaid
flowchart LR
    subgraph spark["spark · GB10, 128 GB unified"]
        llm["spark-llm slot<br/>Mistral 5 Nano"]
        asr["nemotron-asr<br/>speech→text"]
        ace["acestep<br/>music"]
    end
    subgraph a1["a1 · RTX 4090"]
        klein["flux3-klein-4090<br/>images + edits, fp8"]
    end
    subgraph blade["blade · RTX 5090 Laptop"]
        magpie["magpie-tts<br/>text→speech"]
        sv["studio-voice<br/>audio cleanup"]
    end
    subgraph a3["a3 · RTX 4090"]
        dia["dia<br/>voice cloning"]
    end
    subgraph a2["a2 · RTX 4090, on demand"]
        trellis["trellis2<br/>image→3D mesh"]
        ltx["LTX-2.5<br/>video (host)"]
    end
    subgraph cpu["CPU only"]
        nano["nano-edge-tts<br/>(t430)"]
        piper["piper<br/>(x1)"]
    end
    subgraph parked["The bench (replicas: 0)"]
        kspark["flux3-klein bf16<br/>+ NIM (spark)"]
        qwen["qwen-image<br/>(weights deleted)"]
        ltx2["ltx2<br/>video"]
    end
    fc["firecrawl<br/>URL→markdown"]
```

## Daily drivers

The names in code below are model ids at club.lan.

- **Chat, reasoning, vision and agent work** from the spark LLM slot, almost always through [LiteLLM](./litellm.md) rather than called directly. Since 2026-12-25 the slot runs `mistral-5-nano`, which is also [Hermes](./hermes.md)'s local brain and what [hn.fm](../media/hnfm.md) uses to write, triage and look at images
- **Transcription** with `nvidia/nemotron-3.5-asr-streaming-0.6b` — audio in, text out, runs on spark's unified memory
- **Voices** from `magpie-tts-multilingual`, NVIDIA's Magpie TTS, the voice behind various projects, which [lives on blade](#voices-live-on-blade), and, since November 2026, from `nano-edge-tts`: [nano-edge-tts](./nano-edge-tts.md), an English-only Kokoro variant that needs no GPU at all. It runs on t430, a 2012 ThinkPad, at about 7x real time, and is ready about 20 seconds after it starts
- **Scraping** with `firecrawl` — URL in, clean markdown out, feeds agents
- **Images and edits** from [FLUX 3 Image Klein](./flux3-klein.md): text-to-image, edits from up to ten references and bounding-box layout. Since December 2026 it is served by the fp8 build on a1's 4090. The bf16 build and the NVIDIA NIM build on spark are both parked to make room for the LLM. The prompt upsampler [runs BFL's recipe on the same LLM](./flux3-klein.md#the-upsampler-on-the-local-llm), so it costs no extra VRAM
- **Images with words in them** from [Qwen-Image 2.1](./qwen-image.md), parked since November. Its weights were deleted from spark in December, so bringing it back now means a fresh download as well as finding the memory
- **3D meshes** from `trellis-2`: [TRELLIS.2](./trellis2.md): one image in, a textured GLB out in about a minute. It moved off spark onto a2's 4090 in November 2026 and claims that card exclusively, taking turns with the host-run LTX-2.5 video server. Both start on demand, and since December nothing else is scheduled on that card
- **Unparking something** when a project needs it: one `kubectl scale` and a model wakes up

## Voices live on blade

NVIDIA's speech NIMs, Magpie TTS and Studio Voice, have moved around a lot: a1 first, then blade, then floating between a2 and blade. Since December 2026 both are pinned to [blade](/hardware/nodes#blade--the-gaming-laptop), the RTX 5090 gaming laptop. Magpie claims the card (about 14 GiB of its 24) and Studio Voice shares it without a GPU request. Pinning them there keeps a2's 4090 free for the LTX-2.5 video server and TRELLIS.2. The cost is that the GPU voices are offline whenever blade is booted into Windows, and hn.fm's radio loses its voice until it's back. I accept that.

Pinning made one old annoyance worth fixing. Magpie is a Riva NIM, and on every start it compiled its TensorRT engines from scratch: about 17 minutes on a warm node and up to about 38 minutes cold. Any restart meant no voice for half an hour. Now a `build-engines` init container runs the NIM once with `NIM_EXPORT_PATH` set. In that mode the NIM builds the engines, packs the finished Triton model repository into tarballs in `/opt/nim/magpie-engines` on blade, and exits. The init container then writes a `.complete` stamp with the NIM version, the model profile and the GPU name. On every start after that, the main container runs with `NIM_DISABLE_MODEL_DOWNLOAD=true`, so it has nothing to build. It only unpacks the tarballs and starts Riva. A restart went from about 38 minutes to **77 seconds**, and the one-time build takes about 4 minutes on the 5090. A new image, a different profile or a different GPU changes the stamp and triggers exactly one rebuild. A build that gets interrupted never writes the stamp, so it starts over cleanly. The manifest and its header comment are [`services/magpie-tts/magpie-tts.yaml`](https://github.com/briancaffey/home-lab/blob/main/services/magpie-tts/magpie-tts.yaml).

## How it's configured (the interesting parts)

**GPUs are shared deliberately, not automatically.** A pod either claims a whole GPU (`nvidia.com/gpu: 1` — the scheduler enforces exclusivity) or joins the honor system (`NVIDIA_VISIBLE_DEVICES=all` with *no* GPU request — several pods share one card, and the scheduler is blind to it). There's no time-slicing or MPS; a custom `vram-reporter` keeps score out-of-band. One RTX 4090 has 24 GB of VRAM, and I know roughly what every model costs.

**Some models choose their own node.** Most of the fleet fits a 4090 and goes wherever there is VRAM, but Qwen-Image's 33 GB pipeline forced a placement story worth reading on its own: two attempts on a3 (CPU offload, then a 4-bit encoder) each traded away something I wanted, and spark's 128 GB of unified memory was the only honest answer. The details, including the edit that silently did nothing, are on the [Qwen-Image page](./qwen-image.md). Its successor, [FLUX 3 Image Klein](./flux3-klein.md), has three builds in git: bf16 on spark, the NVIDIA NIM on spark, and fp8 on a1's 4090. Since December 2026 only the a1 build runs, because spark's memory went to the LLM. And one model is banned from a node outright: [TRELLIS.2](./trellis2.md) panic-rebooted a3, the control plane, on both of its test generations, so it lives on a2 and never on a3. At the other end of the scale, [nano-edge-tts](./nano-edge-tts.md) is the first service here that needs no GPU, so it went to the idlest machine I have instead of taking room on a GPU box.

**spark has exactly one LLM slot.** spark has one GB10, so one vLLM Deployment, `spark-llm`, serves one model at a time. Each model is a small overlay under [`services/vllm/models/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models), and [`services/vllm/active/`](https://github.com/briancaffey/home-lab/blob/main/services/vllm/active/kustomization.yaml) points at the one that's loaded. Swapping models means changing that line and pushing. The slot has been busy. In November 2026 it went from Ripple-65B Preview to NVIDIA's Nemotron 3.5 Lightning, on 2026-12-02 to Inkling 2 Mini for a few days, on 2026-12-05 to Qwen4-35B-A3B in FP8, and on 2026-12-25 to **Mistral 5 Nano**, which is what it serves now.

Mistral 5 Nano's full name is NemoChonk Nano 95B-A7B Preview. It's a mixture-of-experts model with 95B parameters and 7B active per token. It takes text and images, reasons, calls tools, and I serve it with 128K of context. The experts stay in 4-bit as released, and the rest is converted to 8-bit while loading. It needs a patched vLLM to run on spark's driver, so it has its own image, kept in Harbor ([why](../spark/models.mdx#mistral-5-nano)). I chose it because it did the same agent jobs [in about half the time](../spark/benchmarks.mdx#my-own-agent-trial). At club.lan it's `mistral-5-nano`, also listed under its long name, `mistralai/nemochonk-nano-95b-a7b-preview`. The overlay is [`services/vllm/models/mistral-5-nano/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models/mistral-5-nano).

**Before it: Qwen4.** Its weights are still on spark, so going back doesn't need a download. Qwen4-35B-A3B is a hybrid mixture-of-experts model: 35B parameters in total with 3B active per token, plus a 20B n-gram embedding table and a multi-token-prediction (MTP) head that vLLM uses for speculative decoding. It takes text, images and video in. It ran on the vendor's `vllm/vllm-openai:qwen4` image with the vLLM DGX Spark recipe: the official FP8 checkpoint, an fp8 KV cache, and Qwen's own reasoning and tool-call parsers. I served 128K of context, cut from 256K the same day to give memory back to the machine; only 10 of its 40 layers use full attention, so the KV cache per token is small. One API quirk: reasoning effort accepts only `low`, `high`, `xhigh` and `off`. There is no `medium`, so clients that default to it need a different setting. The overlay is [`services/vllm/models/qwen4-35b-a3b-fp8/`](https://github.com/briancaffey/home-lab/tree/main/services/vllm/models/qwen4-35b-a3b-fp8), and its header comment has the memory math.

Inkling's overlay is gone. The overlays older than that are still in git, but their weights were deleted from spark (see [the nodes page](/hardware/nodes)).

:::warning[🔥 War story]
**On unified memory, everything counts against the GPU budget.** vLLM's `gpu_memory_utilization` is the share of memory the engine may use. Qwen4's FP8 weights are about 38 GiB on a 128 GB box, so my first boot used 0.42. The engine refused to start, short by about 24 GiB of KV cache. The 20 GB n-gram table lives in pinned *host* memory, and on a discrete GPU that would sit outside the budget. On the GB10, host memory and GPU memory are the same memory, so it counted. At 0.62 it still refused: only 1.5 GiB was left for KV cache, less than one full-length request needs. The page cache from reading the 56 GB checkpoint counts on unified memory too, which is why the recipe's own DGX Spark note uses 0.75. At **0.70** the engine has about 11 GiB of KV cache, which is roughly 704K tokens, or about 2.7 full 256K requests. That left spark with 2 GB free, so the same evening I settled on 0.65 and a 128K limit, which keeps room for almost two full-length requests. To make room I parked the FLUX 3 Klein NIM on spark. The lesson is the one [Klein's 4K render](./flux3-klein.md) taught me in November, from the other side: on this box, "how much GPU memory does the model need" really means "how much of the machine does it need."
:::

How fast these models really are, what I'd try next and how SGLang fits in are in [The Spark Lab](/spark).

**Big images need testing before a swap.** Inkling 2 Mini taught me that an image bigger than vLLM's scheduler and encoder budgets doesn't fail cleanly. It either hangs unscheduled or comes back as a 400. Qwen4's processor would accept images up to about 16.7 MP, so I capped them at 4 MP (about 4096 tokens) with `--mm-processor-kwargs`. With that cap, the batch and encoder budgets always fit the largest possible image, with up to 8 images and one video per request. Before switching callers over to Qwen4, I ran a 17-case test set (17/17 passed) and then a parallel stress run: a 12 MP image, pure noise, a panorama, 8 images in one request, 6 concurrent requests, and a needle hidden in 150K tokens of context. The pod didn't restart once. Mistral's overlay doesn't have that cap, so the pre-swap test described below includes a 12 MP image, a wide panorama and 8 images in one request.

:::warning[🔥 War story]
**spark's WiFi doesn't finish big downloads.** spark is still on WiFi, and multi-gigabyte pulls over it get truncated. During the November swap one 4.7 GB image layer was cut off partway and had to be retried. So I don't let the pod fetch anything at startup. The weights, the drafter and the vLLM image are staged on spark *before* the overlay goes active, and the pod starts offline from those local copies. This is the same lesson as a1's flaky USB WiFi: on a wireless node, assume the network will drop and stage files ahead of time.
:::

**Parking is a first-class lifestyle.** I can't run everything at once — video generation alone would eat a whole card — so services scale to zero and back constantly. This shaped two real architectural decisions:

- **GitOps ignores replica counts here.** The Argo CD Applications for `services/*` carry an `ignoreDifferences` rule on `/spec/replicas` — git owns *what* a service is, but *whether it's awake* belongs to me and to Hermes, and no sync ever resets a scale decision.
- **"Parked is not down"** in alerting. Presence alerts are disabled for the fleet; only *behavior* alerts (KV-cache pressure, request backlog, slow first tokens) can fire — and those are computed from live metrics, so a parked service is simply silent. See [Alerting](../observability/alerting.md).

The manifests live in [`services/`](https://github.com/briancaffey/home-lab/tree/main/services) — one directory per model server, plain YAML, each one an Argo Application.

## Swapping the model without touching every app

Changing the model is one line. The work is in the apps, because each of them names the model and each has habits from the last one. The Mistral swap showed me both problems.

**The habits.** Most of my apps turn thinking off for quick jobs, like naming a chat or scoring a story. They do it with `chat_template_kwargs`, which Qwen understands. Mistral has no off switch, and its tokenizer answers that field with a 400. I didn't want to patch every app, so I put one small file in front of the model: [`compat.py`](https://github.com/briancaffey/home-lab/blob/main/services/vllm/models/mistral-5-nano/compat.py), loaded with `vllm serve --middleware`.

- **Thinking off:** it starts the assistant's reply with a thinking block that's already closed, so the model goes straight to the answer. A chat title took about 0.8 seconds that way, against about 8.6 when it was allowed to think. The two tests didn't run under identical load, so take the size of the gap loosely.
- **System messages in the middle of a chat:** this model only allows them at the start, so they become user messages marked as notes.
- **The Responses API**, which Firecrawl uses: the text parts are joined into the plain form this tokenizer accepts. Thinking can't be skipped there, only set to low.

vLLM's `thinking_token_budget` looked like the proper tool for the first one. This build accepts it and then ignores it.

**The names.** LiteLLM (its own route and the `nemotron-omni` alias), Hermes and its profiles, Open WebUI, hn.fm, Firecrawl and the FLUX prompt rewriter all had to change. Inference Club didn't, because it reads the name from an annotation on the `spark-llm` Service. I wrote the whole list down as a Claude Code skill, [`llm-swap`](https://github.com/briancaffey/home-lab/blob/main/.claude/skills/llm-swap/SKILL.md), with a script that reads each place live and prints the ones that still name something else. A second script, [`llm-callers.py`](https://github.com/briancaffey/home-lab/blob/main/scripts/llm-callers.py), sends a new model what each app really sends, so I find the 400s before the apps do.

:::warning[🔥 War story]
**A forgotten profile fails quietly.** Hermes' `hnfm` profile in the cluster still named a model I had removed two swaps earlier. Every call it made failed with a 400 until I fixed it on 2026-12-25.
:::
