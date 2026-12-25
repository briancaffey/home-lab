#!/usr/bin/env python3
"""Check the embedder + reranker pair on real text. Standard library only.

Splits the markdown under --docs into chunks, embeds them, and asks questions
whose answer lives in a known file. Prints how often that file comes first with
the embedder alone and after reranking its top 10, plus throughput.
"""
import argparse, glob, json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

QUESTIONS = [  # (question, substring of the file that answers it)
    ("Why did the control plane machine overheat and lock up?", "22-"),
    ("How are Kubernetes Secrets encrypted on disk?", "24-"),
    ("What steps do I follow to join a new machine to the cluster?", "20-"),
    ("Argo CD itself is down, how do I still deploy?", "18-"),
    ("How do I read a password from the vault in a script?", "10-"),
    ("What is the plan for storing generated images and music?", "08-"),
    ("Which web page lists all the services I run?", "05-"),
]


def post(url, body):
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=120))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--embed", required=True); ap.add_argument("--rerank", required=True); ap.add_argument("--docs", required=True)
    a = ap.parse_args()
    chunks = [(os.path.basename(f), t[i:i + 1600]) for f in sorted(glob.glob(a.docs + "/*.md"))
              for t in [open(f, errors="ignore").read()] for i in range(0, len(t), 1400)]

    def embed(texts, kind):  # /v2/embed adds the query:/passage: prefix the model was trained with
        r = post(a.embed + "/v2/embed", {"model": "nemotron-3.5-embed-1b", "input_type": kind, "texts": texts,
                                         "embedding_types": ["float"]})
        return r["embeddings"]["float"]

    batches = [chunks[i:i + 16] for i in range(0, len(chunks), 16)]
    t = time.time()
    with ThreadPoolExecutor(4) as p: vecs = [v for b in p.map(lambda b: embed([c for _, c in b], "document"), batches) for v in b]
    s = time.time() - t
    print(f"{len(chunks)} chunks, {len(vecs[0])} dimensions, {s:.1f}s = {len(chunks) / s:.0f} chunks/s")

    def score(q, d):
        r = post(a.rerank + "/classify", {"model": "nemotron-3.5-rerank-1b", "add_special_tokens": False, "use_activation": False,
            "messages": [{"role": "query", "content": [{"type": "text", "text": q}]}, {"role": "document", "content": [{"type": "text", "text": d}]}]})
        return r["data"][0]["probs"][0]

    norm = lambda v: sum(x * x for x in v) ** 0.5
    vn = [norm(v) for v in vecs]
    hit = [0, 0]; rt = []; et = []
    for q, want in QUESTIONS:
        t = time.time(); qv = embed([q], "query")[0]; et.append(time.time() - t); qn = norm(qv)
        order = sorted(range(len(vecs)), key=lambda i: -sum(x * y for x, y in zip(qv, vecs[i])) / (qn * vn[i]))[:10]
        t = time.time()
        with ThreadPoolExecutor(4) as p: sc = list(p.map(lambda i: score(q, chunks[i][1]), order))
        rt.append(time.time() - t)
        best = order[max(range(len(order)), key=lambda k: sc[k])]
        e, r = chunks[order[0]][0], chunks[best][0]
        hit[0] += want in e; hit[1] += want in r
        print(f"  {q[:55]:55} embed: {e[:34]:34} rerank: {r[:34]}")
    n = len(QUESTIONS)
    print(f"right file first: embedder {hit[0]}/{n}, after reranking {hit[1]}/{n}; query embed {1000 * sorted(et)[n // 2]:.0f} ms, rerank 10 {1000 * sorted(rt)[n // 2]:.0f} ms")


if __name__ == "__main__":
    main()
