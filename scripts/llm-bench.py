#!/usr/bin/env python3
"""Engine-neutral speed benchmark for an OpenAI-compatible LLM server.

Only uses /v1/chat/completions (streaming), so the same command gives comparable
numbers for vLLM and SGLang. If /metrics exposes vLLM counters, speculative
decoding acceptance is recorded too. Standard library only.

  python3 scripts/llm-bench.py --url http://localhost:8001 --model mistral-5-nano \
      --corpus some-text.txt --label "Mistral 5 Nano / vLLM" --out result.json

What each phase measures
  context : one request at a time, growing prompt, cold cache -> TTFT, prefill, decode
  cached  : the same long prompt sent again                   -> prefix cache benefit
  load    : N requests at once, short prompt                  -> total throughput

Every cold prompt starts with a random nonce, so the prefix cache can't help.
Output length is forced (ignore_eos). A model that wants to stop early may repeat
itself, and speculative decoding then looks several times too fast: cross-check
surprising decode numbers with llm-natural.py.

TTFT is the first generated token of any kind, reasoning included. The text
picked from the corpus is the same on every run, because speculative decoding
speeds up or slows down with what is being written.

The DGX Spark can slow its GPU several-fold for a minute at a time under
sustained load, with nvidia-smi reporting no throttling. So: long requests are
followed by a rest, and each row keeps its fastest prefill next to the median.
"throttled": true means the two differ by more than 25%, or the whole row ran at
under 60% of the best prefill speed seen; don't quote that median.
"""
import argparse, json, random, statistics as st, threading, time, urllib.request, uuid

p = argparse.ArgumentParser()
p.add_argument("--url", required=True)
p.add_argument("--model", required=True)
p.add_argument("--corpus", required=True, help="plain text used as prompt filler")
p.add_argument("--label", required=True)
p.add_argument("--out", required=True)
p.add_argument("--contexts", default="1000,8000,32000,100000")
p.add_argument("--concurrency", default="2,4")
p.add_argument("--output-tokens", type=int, default=256)
p.add_argument("--repeats", type=int, default=3)
p.add_argument("--rest", type=float, default=0.75, help="idle this fraction of each request's duration (max 25 s)")
a = p.parse_args()
corpus = open(a.corpus, encoding="utf-8").read()
random.seed(7)
chars_per_token = 4.0


def request(prompt, max_tokens):
    body = {"model": a.model, "stream": True, "stream_options": {"include_usage": True},
            "max_tokens": max_tokens, "temperature": 0, "ignore_eos": True,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(a.url + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    start = time.perf_counter()
    first = last = usage = None
    with urllib.request.urlopen(req, timeout=1800) as r:
        for line in r:
            if not line.startswith(b"data: ") or b"[DONE]" in line:
                continue
            d = json.loads(line[6:])
            if "error" in d:
                raise RuntimeError(d["error"])
            usage = d.get("usage") or usage
            for c in d.get("choices", []):
                delta = c.get("delta", {})
                if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                    last = time.perf_counter()
                    first = first or last
    n_in, n_out = usage["prompt_tokens"], usage["completion_tokens"]
    ttft = first - start
    return {"prompt_tokens": n_in, "output_tokens": n_out, "ttft_s": ttft,
            "e2e_s": last - start, "prefill_tok_s": n_in / ttft,
            "decode_tok_s": (n_out - 1) / (last - first) if last > first else None,
            "start": start, "end": last}


def prompt(tokens):
    n = int(tokens * chars_per_token)
    text = corpus
    while len(text) < n * 2:
        text += corpus
    off = random.randrange(len(text) - n)
    return (f"Run {uuid.uuid4()}.\n\n{text[off:off + n]}\n\n"
            "Write a detailed technical explanation of the main ideas in the text above.")


def counters():
    want = ("spec_decode_num_draft_tokens_total", "spec_decode_num_accepted_tokens_total",
            "spec_decode_num_drafts_total")
    out = {}
    try:
        for l in urllib.request.urlopen(a.url + "/metrics", timeout=10).read().decode().splitlines():
            for w in want:
                if l.startswith("vllm:" + w):
                    out[w] = out.get(w, 0) + float(l.rsplit(" ", 1)[1])
    except OSError:
        pass
    return out


def rested(*args):
    got = request(*args)
    time.sleep(min(25, a.rest * got["e2e_s"]))
    return got


def med(rows, k):
    v = [r[k] for r in rows if r[k] is not None]
    return round(st.median(v), 3) if v else None


KEYS = ("prompt_tokens", "ttft_s", "prefill_tok_s", "decode_tok_s", "e2e_s")
warm = request(prompt(1000), 64)
chars_per_token *= 1000 / warm["prompt_tokens"]  # calibrate to this tokenizer
result = {"label": a.label, "model": a.model, "date": time.strftime("%Y-%m-%d"),
          "output_tokens": a.output_tokens, "repeats": a.repeats, "context": [], "load": []}
before = counters()
for size in map(int, a.contexts.split(",")):
    rows = [rested(prompt(size), a.output_tokens) for _ in range(a.repeats)]
    row = {"target": size, **{k: med(rows, k) for k in KEYS},
           "decode_min": round(min(r["decode_tok_s"] for r in rows), 2),
           "decode_max": round(max(r["decode_tok_s"] for r in rows), 2),
           "ttft_best_s": round(min(r["ttft_s"] for r in rows), 3)}
    row["throttled"] = size >= 8000 and row["ttft_s"] > 1.25 * row["ttft_best_s"]
    result["context"].append(row)
    print(json.dumps(row), flush=True)
# A row where every repeat was slow has no spread, so also compare across sizes.
peak = max(r["prompt_tokens"] / r["ttft_best_s"] for r in result["context"])
for r in result["context"]:
    if r["target"] >= 8000 and r["prefill_tok_s"] < 0.6 * peak:
        r["throttled"] = True
        print(f"throttled: {r['target']} ({r['prefill_tok_s']:.0f} vs peak {peak:.0f} tok/s)", flush=True)
same = prompt(32000)
cold, hot = request(same, 32), request(same, 32)
result["cached"] = {"prompt_tokens": cold["prompt_tokens"], "cold_ttft_s": round(cold["ttft_s"], 3),
                    "warm_ttft_s": round(hot["ttft_s"], 3)}
print(json.dumps(result["cached"]), flush=True)
for n in map(int, a.concurrency.split(",")):
    totals, rows = [], []
    for _ in range(a.repeats):
        got = []
        ts = [threading.Thread(target=lambda: got.append(request(prompt(1000), a.output_tokens)))
              for _ in range(n)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        if len(got) != n:
            raise SystemExit(f"{n - len(got)} of {n} requests failed")
        rows += got
        totals.append(sum(r["output_tokens"] for r in got) /
                      (max(r["end"] for r in got) - min(r["start"] for r in got)))
    row = {"concurrency": n, "total_tok_s": round(st.median(totals), 2),
           "per_request_decode_tok_s": med(rows, "decode_tok_s"), "ttft_s": med(rows, "ttft_s")}
    result["load"].append(row)
    print(json.dumps(row), flush=True)
after = counters()
if after.get("spec_decode_num_draft_tokens_total", 0) > before.get("spec_decode_num_draft_tokens_total", 0):
    d = {k: after[k] - before.get(k, 0) for k in after}
    result["speculative"] = {
        "acceptance": round(d["spec_decode_num_accepted_tokens_total"] / d["spec_decode_num_draft_tokens_total"], 3),
        "accepted_per_draft": round(d["spec_decode_num_accepted_tokens_total"] / d["spec_decode_num_drafts_total"], 2)}
    print(json.dumps(result["speculative"]), flush=True)
json.dump(result, open(a.out, "w"), indent=1)
