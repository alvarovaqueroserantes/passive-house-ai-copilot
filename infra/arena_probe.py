"""Measure the ONNX Runtime CPU-EP arena's memory cost for the shipped reranker.

This is the measurement unit the reranker-quantisation study (docs/rag.md) left
open: does ``enable_cpu_mem_arena=False`` cap the converged working set?

Methodology mirrors that study: real corpus passages (30 per call), three
successive rerank calls with different pools, RSS read from /proc/self/status after
each call. The arena grows on demand and is never returned for the life of the
process, so the converged number after the third call is the one that governs OOM
risk — never the cold floor.

Run twice: ARENA=1 (fastembed default) and ARENA=0 (enable_cpu_mem_arena=False).
"""
from __future__ import annotations

import json
import os

from fastembed.rerank.cross_encoder import TextCrossEncoder


def rss_mb() -> float:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return -1.0


def main() -> int:
    chunks: list[str] = []
    with open("/srv/data/knowledge/chunks.jsonl", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("text"):
                chunks.append(d["text"])
            if len(chunks) >= 90:
                break
    if len(chunks) < 90:
        raise SystemExit(f"only {len(chunks)} chunks")

    arena = os.environ.get("ARENA", "1") == "1"
    queries = [
        "airtightness n50 target for Passive House",
        "thermal bridge psi value at a junction",
        "ventilation heat recovery efficiency",
    ]

    print(f"ARENA={arena}  chunks={len(chunks)}", flush=True)
    print(f"cold RSS before load:            {rss_mb():.1f} MB", flush=True)

    reranker = TextCrossEncoder(
        model_name="BAAI/bge-reranker-base",
        enable_cpu_mem_arena=arena,
    )
    print(f"RSS after load (cold floor):     {rss_mb():.1f} MB", flush=True)

    for i, q in enumerate(queries):
        pool = chunks[i * 30 : (i + 1) * 30]
        scores = list(reranker.rerank(q, pool))
        print(
            f"RSS after call {i + 1} ({len(pool)} passages, "
            f"{sum(len(p) for p in pool)} chars): {rss_mb():.1f} MB",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
