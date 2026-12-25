---
name: llm-swap
description: >-
  Change the language model the home cluster runs (the spark-llm vLLM slot on
  the DGX Spark) and update everything that names it: Inference Club (club.lan),
  LiteLLM, Hermes in the cluster and on the Mac, Open WebUI, hn.fm, Firecrawl
  and the FLUX prompt rewriter. Use when Brian says "swap the model", "switch to
  <model>", "try <model> as the main LLM", "what needs updating when I change
  models", "go back to Qwen", or when something fails with an unknown model name
  after a swap.
---

# Swap the cluster's language model

One model runs at a time, in the `spark-llm` slot. Changing it is one line, but
the callers know the model **by name**, so a swap isn't finished until each of
them has the new one.

Start and finish with the check. It reads every place below live and prints
which ones name something else:

```bash
python3 .claude/skills/llm-swap/check.py            # expects whatever is loaded now
```

## Where the name lives

| Place | Where to change it | How it goes live |
|---|---|---|
| **The slot** | `services/vllm/active/kustomization.yaml` | push (Argo), ~4 min offline |
| **Inference Club** | nothing: it reads the `inference-club.com/models` annotation in the overlay's `service.yaml` | by itself, within a minute |
| **LiteLLM** | `observability/litellm/litellm.yaml`: both `spark-llm` routes. `nemotron-omni` is a fixed alias, so only its `model:` changes | **by hand**: `kubectl apply -f`, then restart |
| **Open WebUI** | its database: default model and the picker's `model_ids` (Admin > Settings > Connections) | the UI, or edit the database and restart |
| **Hermes, cluster** | `/opt/data/config.yaml` and `/opt/data/profiles/{director,hnfm,minimal}/config.yaml` on its volume | edit, then restart |
| Hermes, first-boot seed | `clusters/home/hermes/configmap.yaml` | push (only used if the volume is empty) |
| Hermes, sandboxed | `/sandbox/.hermes/config.yaml` on its volume; seed in `clusters/home/openshell/hermes/boot.sh` | next time it's resumed |
| **Hermes, Mac** | `~/.hermes/config.yaml` (provider `spark-llm`) and `~/.hermes/profiles/{hnfm,filmmaker,filmdemo}/config.yaml` | next run |
| **hn.fm** | `clusters/home/hnfm/values.yaml` (3 names), plus `llm.models.allow` in the hn.fm repo's `config.yaml` | push both |
| **Firecrawl** | `MODEL_NAME` in `services/firecrawl/firecrawl.yaml` | push |
| **FLUX prompt rewriter** | `PUP_MODEL` in `services/flux3-klein/a1/flux3-klein-4090.yaml` | **by hand**: `kubectl apply -f` |
| Docs | `CLAUDE.md`, `docs/05-service-directory.md`, docs site (docs-scribe agent) | push |

**Not affected:** Stow and Supreme Opinions (hosted NVIDIA models), Dagster
(uses the `nemotron-omni` alias), speech, images, music, embeddings.

`git grep -i <old-model-id>` in this repo and in `~/git/hn.fm` finds anything
added since this was written. If you find a new place, add it to the table and to
`check.py`.

## Steps

1. **Is it free?** `curl -s http://192.168.6.19:8001/metrics | grep num_requests_running`.
   The swap takes the model away from everyone for about four minutes. If
   someone scales the old one back up meanwhile, stop and ask Brian.
2. **Overlay.** Add or pick `services/vllm/models/<name>/` (`services/vllm/README.md`).
   The image must be in a registry, not only on the Spark.
3. **Test before switching.** Run it as a separate `spark-llm-trial` Deployment,
   with `spark-llm` scaled to 0, then:
   ```bash
   python3 scripts/llm-callers.py http://192.168.6.19:8001 <model-id>
   ```
   It sends what each app really sends. Everything must pass. A new model
   usually fails on "thinking off", tiny token limits, mid-chat system messages
   or the Responses API. Fix those **once, at the server**, as
   `services/vllm/models/mistral-5-nano/compat.py` does, not in each app.
4. **Switch.** Edit the table's repo files, commit, push, delete the trial,
   scale `spark-llm` to 1. Then the by-hand rows. Back up each live config
   first (`<file>.bak-<old-model>-<date>`).
5. **Check.** `check.py` until it's clean, `scripts/llm-callers.py` against the
   live slot, one real Hermes task, one image with `"upsample": true`, one Open
   WebUI chat, and `deploy/check-local-inference.sh` in the hn.fm repo.
6. **Record it.** Memory (`qwen4-spark-slot` and friends), docs, and keep the old
   weights until Brian is happy.

**Rollback** is the same list with the old name: `git revert` the swap commit,
push, apply the by-hand rows, restore the `.bak-` files.

## Things that have bitten us

- **A forgotten profile fails quietly.** The cluster's `hnfm` profile named a
  model removed two swaps earlier; every call failed with a 400 until 2026-12-25.
- **Open WebUI ignores its environment.** Settings saved in its database win
  over `OPENAI_API_BASE_URL`, so changing the manifest does nothing.
- **api.inference.club isn't local.** It's the public site. When it can't reach
  home it can pass a request to a cloud provider. Use club.lan or LiteLLM.
- **LiteLLM drops `reasoning_effort`** for models it doesn't know, unless the
  route has `allowed_openai_params: ["reasoning_effort"]`.
- **Old Hermes and Open WebUI chats** remember the model they started with. Pick
  the new one in the chat, or start a new chat.
- **Context length** is written next to the name in Hermes and LiteLLM. Change
  both together.
