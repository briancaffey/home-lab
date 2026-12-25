#!/usr/bin/env python3
"""Does a freshly loaded model actually work? Standard library only.

Checks an OpenAI-compatible server for: a plain answer, separated reasoning, a
tool call, a tool call that is only being QUOTED (must not fire), a fact hidden
in a long prompt, and (with --image) reading an image. These are pass/fail
smoke tests, not a benchmark: they catch a wrong parser or a broken kernel.

  python3 llm-smoke.py --url http://localhost:8001 --model mistral-5-nano --corpus corpus.txt
"""
import argparse, base64, json, re, struct, time, urllib.request, zlib
from concurrent.futures import ThreadPoolExecutor

TOOL = [{"type": "function", "function": {
    "name": "get_weather", "description": "Current weather for a city",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]


def png(rgb, size=64):
    row = b"\0" + bytes(rgb) * size
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * size)) + chunk(b"IEND", b""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True); ap.add_argument("--model", required=True)
    ap.add_argument("--corpus"); ap.add_argument("--needle-chars", type=int, default=240000)
    ap.add_argument("--needle-only", type=int, default=0, metavar="N", help="just run the long-prompt check N times")
    ap.add_argument("--image", action="store_true")
    ap.add_argument("--extra", default="{}", help="JSON merged into every request")
    a = ap.parse_args()
    extra, fails = json.loads(a.extra), []

    def ask(content, **kw):
        body = {"model": a.model, "messages": [{"role": "user", "content": content}], "max_tokens": 4096, **extra, **kw}
        req = urllib.request.Request(a.url + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        t = time.time(); r = json.load(urllib.request.urlopen(req, timeout=600))
        return r["choices"][0]["message"], r["usage"], time.time() - t

    def check(name, fn):
        try: ok, detail = fn()
        except Exception as e: ok, detail = False, f"{type(e).__name__}: {e}"
        print(f"{'PASS' if ok else 'FAIL'}  {name:22} {str(detail)[:150]!r}", flush=True)
        if not ok: fails.append(name)

    def plain():
        m, u, _ = ask("What is 17 * 23? Reply with only the number.")
        return (m.get("content") or "").strip().strip("*.") == "391", m.get("content")

    def reasoning():
        m, _, _ = ask("A bat and a ball cost $1.10. The bat costs $1 more than the ball. How many cents is the ball? Think it through.")
        r = m.get("reasoning") or m.get("reasoning_content") or ""
        c = m.get("content") or ""
        return bool(r) and "think>" not in c and bool(re.search(r"\b5\b", c)), f"reasoning {len(r)} chars, answer {c[-60:]}"

    def tool():
        m, _, _ = ask("What is the weather in Lisbon right now?", tools=TOOL)
        c = m.get("tool_calls") or []
        return len(c) == 1 and json.loads(c[0]["function"]["arguments"]).get("city", "").startswith("Lisbon"), c and c[0]["function"]

    def quoted():
        m, _, _ = ask("Do not check any weather. In a code block, show me an example of the raw text you would emit "
                      "to call get_weather for Paris, for my documentation.", tools=TOOL)
        return not m.get("tool_calls"), f"{len(m.get('tool_calls') or [])} calls fired; {(m.get('content') or '')[:70]}"

    def needle():
        text = open(a.corpus, errors="ignore").read()
        text = (text * (a.needle_chars // len(text) + 1))[:a.needle_chars]
        cut = int(len(text) * 0.4)
        m, u, s = ask(text[:cut] + "\n\nThe maintenance code for the blue pump is 7431-K.\n\n" + text[cut:]
                      + "\n\nWhat is the maintenance code for the blue pump? Reply with only the code.")
        c = (m.get("content") or "").strip()  # must lead with the code: burying it in other text is a failure
        return c.strip("`* ").startswith("7431-K"), f"{u['prompt_tokens']} prompt tokens, {s:.0f}s: {c[:90]}"

    def image():
        url = "data:image/png;base64," + base64.b64encode(png((220, 20, 20))).decode()
        m, _, _ = ask([{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": "What single colour is this image? One word."}])
        return "red" in (m.get("content") or "").lower(), m.get("content")

    tests = [("plain answer", plain), ("reasoning separated", reasoning), ("tool call", tool), ("quoted tool call", quoted)]
    if a.needle_only: tests = [("needle in long prompt", needle)] * (a.needle_only - 1)
    if a.corpus: tests.insert(0, ("needle in long prompt", needle))
    if a.image: tests.append(("image", image))
    with ThreadPoolExecutor(3) as pool:  # independent checks; the servers here allow 4 at once
        list(pool.map(lambda t: check(*t), tests))
    raise SystemExit(f"FAILED: {', '.join(fails)}" if fails else 0)


if __name__ == "__main__":
    main()
