#!/usr/bin/env python3
"""Decode speed on answers the model ends by itself. Standard library only.

llm-bench.py forces a fixed output length, which suits engine comparisons but
can push a model past its natural end into repetition, where speculative
decoding looks impossibly fast. This asks for real code, prose and maths, one
request at a time, and lets the model stop.
"""
import json, statistics as st, sys, time, urllib.request
url, model = sys.argv[1:3]
extra = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
ASKS = {"code": "Write a Python LRU cache class with TTL support, plus five pytest tests. Code only.",
        "prose": "Explain to a curious adult, in about 400 words, how tides work and why there are two a day.",
        "maths": "A tank fills through pipe A in 6 h and pipe B in 9 h, and drains through C in 12 h. All are open. How long to fill? Show the steps."}
speeds = []
for name, q in ASKS.items():
    for _ in range(2):
        body = {"model": model, "stream": True, "stream_options": {"include_usage": True}, "max_tokens": 1500,
                "messages": [{"role": "user", "content": q}], **extra}
        t = first = last = None; usage = fin = None; t = time.perf_counter(); text = ""
        with urllib.request.urlopen(urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=600) as r:
            for l in r:
                if not l.startswith(b"data: ") or b"[DONE]" in l: continue
                d = json.loads(l[6:]); usage = d.get("usage") or usage
                for c in d.get("choices", []):
                    fin = c.get("finish_reason") or fin; x = c.get("delta", {})
                    if x.get("content") or x.get("reasoning_content") or x.get("reasoning"):
                        last = time.perf_counter(); first = first or last; text += x.get("content") or ""
        s = (usage["completion_tokens"] - 1) / (last - first); speeds.append((name, s))
        print(f"{name:6} {usage['completion_tokens']:5} tokens {s:6.1f} tok/s  {fin}", flush=True)
print(json.dumps({"model": model, **{n: round(st.mean(v for k, v in speeds if k == n), 1) for n in ASKS}, "all": round(st.mean(v for _, v in speeds), 1)}))
