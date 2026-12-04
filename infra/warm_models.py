"""Download the three retrieval models into the image, at build time.

Run by ``infra/ai-svc.Dockerfile``. Without it the first user question triggers a
~1.2 GB fetch from huggingface.co *inside* the startup lifespan — a cold start
measured in minutes, and a hard failure on any host without egress to that
domain.

Only the models the runtime actually uses, read from the same defaults
``app/settings.py`` declares so this file cannot drift from them:

* ``PLATFORM_RAG_MODEL``          the dense encoder      (~64 MB quantised ONNX)
* ``PLATFORM_RAG_RERANK_MODEL``   the cross-encoder      (~1.1 GB)
* ``PLATFORM_RAG_SPARSE_MODEL``   the BM25 vocabulary    (~88 KB)

Deliberately NOT the 8.8 GB of reranker variants the licence sweep left in the
developer's cache — none of them is in use, and one of them
(jina-reranker-v2-base-multilingual) is CC-BY-NC-4.0 and must not ship in a
commercial image at all.
"""
from __future__ import annotations

import os
import sys

DENSE = os.environ.get("PLATFORM_RAG_MODEL", "BAAI/bge-small-en-v1.5")
RERANK = os.environ.get("PLATFORM_RAG_RERANK_MODEL", "BAAI/bge-reranker-base")
SPARSE = os.environ.get("PLATFORM_RAG_SPARSE_MODEL", "Qdrant/bm25")

#: Licences that must never be baked into a commercial build. The sweep that
#: chose the shipped reranker recorded why (see the table in app/settings.py):
#: jina measures better and is non-commercial, so it stays an opt-in the operator
#: makes knowingly, never a default that arrives inside an image.
NON_COMMERCIAL = ("jina-reranker",)


def main() -> int:
    for name in (DENSE, RERANK, SPARSE):
        if any(bad in name for bad in NON_COMMERCIAL):
            print(f"REFUSED: {name} is non-commercially licensed and must not be "
                  f"baked into an image. Set PLATFORM_RAG_RERANK_MODEL to a "
                  f"commercially usable model.", file=sys.stderr)
            return 2

    from fastembed import SparseTextEmbedding, TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    print(f"warming dense encoder: {DENSE}")
    TextEmbedding(model_name=DENSE)
    print(f"warming reranker: {RERANK}")
    TextCrossEncoder(model_name=RERANK)
    print(f"warming sparse model: {SPARSE}")
    SparseTextEmbedding(model_name=SPARSE)
    print("models warmed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
