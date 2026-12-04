"""Latency and score-identity check for enable_cpu_mem_arena=False.

The memory probe (arena_probe.py) showed disabling the CPU-EP arena caps the
converged reranker at ~1.47 GB vs ~3.30 GB. Before that saving can be called an
improvement, the trade the quantisation doc named must be measured: peak
throughput. This probe times the same rerank calls under both settings in one
process and asserts the scores are byte-identical (the arena is an allocator, not
a numeric path — but assert, don't assume).
"""
from __future__ import annotations

import json
import time

from fastembed.rerank.cross_encoder import TextCrossEncoder


def load_chunks(n: int = 60) -> list[str]:
    out: list[str] = []
    with open("/srv/data/knowledge/chunks.jsonl", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("text"):
                out.append(d["text"])
            if len(out) >= n:
                break
    return out


def time_rerank(reranker, query: str, pool: list[str], warm: bool) -> tuple[float, list[float]]:
    if warm:
        list(reranker.rerank(query, pool[:10]))
    t0 = time.perf_counter()
    scores = list(reranker.rerank(query, pool))
    return time.perf_counter() - t0, scores


def main() -> int:
    chunks = load_chunks(60)
    query = "airtightness n50 target for Passive House"
    pool = chunks[:30]

    results = {}
    for arena in (True, False):
        reranker = TextCrossEncoder(
            model_name="BAAI/bge-reranker-base",
            enable_cpu_mem_arena=arena,
        )
        # warm-up call, then three timed reps
        time_rerank(reranker, query, pool, warm=True)
        times = [time_rerank(reranker, query, pool, warm=False)[0] for _ in range(3)]
        scores = list(reranker.rerank(query, pool))
        results[arena] = (times, scores)
        print(
            f"arena={arena}  times={[round(t, 3) for t in times]} s  "
            f"mean={sum(times)/3:.3f} s  first_scores={[round(s, 4) for s in scores[:3]]}",
            flush=True,
        )

    a, b = results[True][1], results[False][1]
    identical = a == b
    print(f"scores identical (arena on vs off): {identical}", flush=True)
    if not identical:
        diffs = [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y]
        print(f"  {len(diffs)} of {len(a)} scores differ; first: {diffs[:3]}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
