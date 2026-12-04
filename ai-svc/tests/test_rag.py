"""RAG retriever tests — graceful degradation + a tiny built-from-scratch store.

The retrieval test builds a 3-doc Qdrant store in a tmp dir (no network beyond the
one-time fastembed model fetch) and points app.rag at it, so it's deterministic and
independent of the real corpus. Skipped if fastembed/qdrant aren't installed."""
import importlib
import json
import re
from pathlib import Path

import pytest

# The repository root FIRST, so `import data.rag` resolves to the package at
# `data/__init__.py` and not to `ai-svc/data/` — a real directory (uploads, spills,
# the graph cache) with no `__init__.py`. With only `ai-svc/` on the path, `import
# data` makes a NAMESPACE package out of that directory and caches it under the name
# for the rest of the process, after which five tests in this module fail with
# ModuleNotFoundError when they run after another module and pass when they run
# alone. Order-dependent, therefore intermittent, therefore the worst kind of true.
import sys as _sys
from pathlib import Path as _Path

_REPO = _Path(__file__).resolve().parents[2]
if str(_REPO) not in _sys.path:
    _sys.path.insert(0, str(_REPO))

from app import rag
from app.settings import settings


def _reset(monkeypatch, path):
    monkeypatch.setattr(rag, "VECTORS", path)
    # keep retrieval tests offline/deterministic (no cross-encoder model download)
    monkeypatch.setattr(rag.settings, "RAG_RERANK", False)
    # These tests open the store they built, directly — pinned so a machine with
    # PLATFORM_RAG_VECTORS_PRIVATE_COPY exported does not silently test a copy instead.
    monkeypatch.setattr(rag.settings, "RAG_VECTORS_PRIVATE_COPY", False)
    rag._LOADED = None
    rag._LOAD_STATE = None
    rag._reranker.cache_clear()


def test_rag_device_defaults_to_cpu_and_needs_explicit_cuda(monkeypatch):
    monkeypatch.setattr(rag.settings, "RAG_DEVICE", "cpu")
    assert rag._fastembed_provider_options() == {}

    monkeypatch.setattr(rag.settings, "RAG_DEVICE", "tpu")
    with pytest.raises(rag.RAGDeviceError, match="must be 'cpu' or 'cuda'"):
        rag._fastembed_provider_options()


def test_cuda_mode_requires_and_preloads_the_onnx_cuda_provider(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(rag.settings, "RAG_DEVICE", "cuda")
    loaded = []
    monkeypatch.setitem(
        _sys.modules,
        "onnxruntime",
        SimpleNamespace(
            get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
            preload_dlls=lambda: loaded.append(True),
        ),
    )
    assert rag._fastembed_provider_options() == {
        "providers": ["CUDAExecutionProvider"]}
    assert loaded == [True]

    monkeypatch.setitem(
        _sys.modules,
        "onnxruntime",
        SimpleNamespace(get_available_providers=lambda: ["CPUExecutionProvider"]),
    )
    with pytest.raises(rag.RAGDeviceError, match="does not expose CUDAExecutionProvider"):
        rag._fastembed_provider_options()


def test_cuda_mode_rejects_a_session_that_fell_back_to_cpu():
    from types import SimpleNamespace

    session = SimpleNamespace(get_providers=lambda: ["CPUExecutionProvider"])
    model = SimpleNamespace(model=SimpleNamespace(model=session))
    with pytest.raises(rag.RAGDeviceError, match="did not activate CUDAExecutionProvider"):
        rag._require_cuda_session(model, "test encoder")


def test_cuda_reranker_inference_cannot_silently_fall_back_to_fused_order(monkeypatch):
    class BrokenReranker:
        def rerank(self, query, passages):
            raise RuntimeError("CUDA session failed")

    monkeypatch.setattr(rag.settings, "RAG_DEVICE", "cuda")
    monkeypatch.setattr(rag, "_reranker", lambda: BrokenReranker())
    rows = [{"text": "first"}, {"text": "second"}]
    with pytest.raises(rag.RAGDeviceError, match="CUDA cross-encoder inference failed"):
        rag._rerank("query", rows, 2)


def test_graceful_when_store_missing(tmp_path, monkeypatch):
    _reset(monkeypatch, tmp_path / "does-not-exist")
    assert rag.available() is False
    assert rag.search("anything") == []
    rag._LOADED = None


def test_retrieval_ranks_expected_doc(tmp_path, monkeypatch):
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")
    from fastembed import TextEmbedding
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    store = tmp_path / "vectors"
    store.mkdir()
    docs = [
        {"text": "The Passive House heating demand limit is 15 kWh per m2 per year.",
         "title": "Heating limit", "source": "Test", "url": "u1", "section": "", "licence": "t",
         "chunk_id": "c0", "doc_id": "d0"},
        {"text": "Overheating frequency is the percentage of hours above 25 degrees Celsius.",
         "title": "Overheating", "source": "Test", "url": "u2", "section": "", "licence": "t",
         "chunk_id": "c1", "doc_id": "d1"},
        {"text": "A green roof lowers the surface solar absorptivity of the building.",
         "title": "Green roof", "source": "Test", "url": "u3", "section": "", "licence": "t",
         "chunk_id": "c2", "doc_id": "d2"},
    ]
    emb = TextEmbedding(rag.MODEL)
    # The prefix belongs to the MODEL, and this fixture must mirror what
    # `embed_index.py` and `app/data.py` do rather than hard-code E5's protocol on
    # a BGE encoder — which is the defect R2.11 removed from the component index.
    # `settings.RAG_DOC_INSTRUCTION` is "" for BGE and "passage: " for E5, and its
    # query-side twin is what `rag._points` prepends.
    vecs = list(emb.embed([f"{rag.settings.RAG_DOC_INSTRUCTION}{d['text']}"
                           for d in docs]))
    client = QdrantClient(path=str(store))
    client.create_collection(rag.COLLECTION,
                             vectors_config=VectorParams(size=len(vecs[0]), distance=Distance.COSINE))
    client.upsert(rag.COLLECTION,
                  [PointStruct(id=i, vector=v.tolist(), payload=docs[i]) for i, v in enumerate(vecs)])
    del client  # release the on-disk lock before app.rag opens it

    _reset(monkeypatch, store)
    assert rag.available() is True
    hits = rag.search("what is the overheating criterion", k=1)
    assert hits and hits[0]["title"] == "Overheating"
    assert hits[0]["url"] == "u2"
    rag._LOADED = None


def test_hybrid_retrieval_ranks_exact_terms(tmp_path, monkeypatch):
    """Build a named-vector store (dense + BM25 sparse) and verify that
    exact-term queries rank the correct document at top.

    Uses distinctive tokens (abbreviations, symbols, numbers) that semantic
    (dense-only) embeddings would blur but BM25 sparse vectors catch precisely.
    """
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")
    from fastembed import SparseTextEmbedding, TextEmbedding
    from qdrant_client import QdrantClient
    from qdrant_client.models import (
        Distance, Modifier, PointStruct, SparseVector, SparseVectorParams, VectorParams,
    )

    store = tmp_path / "vectors"
    store.mkdir()

    # Doc 0: PHPP clause about n50 airtightness — uses exact token "n50" + numeric "0.6"
    # Doc 1: About MVHR — uses abbreviation + percentage "75%"
    # Doc 2: About thermal bridge psi — uses Greek letter "psi" + unit "W/(mK)"
    docs = [
        {"text": "The n50 airtightness requirement for Passive House is 0.6 ACH at 50 Pa. "
                 "This is a hard limit; lower values should be strived for.",
         "title": "Airtightness n50", "source": "Test", "url": "u1", "section": "", "licence": "t",
         "chunk_id": "c0", "doc_id": "d0"},
        {"text": "MVHR units must achieve at least 75% heat recovery efficiency "
                 "to meet the BodyE certification criteria.",
         "title": "MVHR heat recovery", "source": "Test", "url": "u2", "section": "", "licence": "t",
         "chunk_id": "c1", "doc_id": "d1"},
        {"text": "The linear thermal bridge psi (W/(mK)) must be ≤ 0.01 W/(mK) "
                 "for Passive House certified construction details.",
         "title": "Thermal bridge psi", "source": "Test", "url": "u3", "section": "", "licence": "t",
         "chunk_id": "c2", "doc_id": "d2"},
    ]

    dense = TextEmbedding(rag.MODEL)
    sparse = SparseTextEmbedding(rag.settings.RAG_SPARSE_MODEL)
    # E5-family: "passage: " prefix for dense (sparse/BM25 stays raw).
    dvecs = list(dense.embed([f"passage: {d['text']}" for d in docs]))
    svecs = list(sparse.embed([d["text"] for d in docs]))

    client = QdrantClient(path=str(store))
    client.create_collection(
        rag.COLLECTION,
        vectors_config={"dense": VectorParams(size=len(dvecs[0]), distance=Distance.COSINE)},
        sparse_vectors_config={"bm25": SparseVectorParams(modifier=Modifier.IDF)},
    )
    points = []
    for i, (doc, dv, sv) in enumerate(zip(docs, dvecs, svecs)):
        points.append(PointStruct(
            id=i,
            vector={
                "dense": dv.tolist(),
                "bm25": SparseVector(indices=sv.indices.tolist(), values=sv.values.tolist()),
            },
            payload=doc,
        ))
    client.upsert(rag.COLLECTION, points)
    del client  # release the on-disk lock

    # Enable hybrid in settings; clear caches so _load rebuilds
    monkeypatch.setattr(rag.settings, "RAG_HYBRID", True)
    monkeypatch.setattr(rag.settings, "RAG_RERANK", False)
    _reset(monkeypatch, store)

    assert rag.available() is True
    assert rag.hybrid() is True, "hybrid() should be True when sparse vectors + model are present"
    health = rag.check_health()
    assert health["store_available"] is True
    assert health["hybrid_sparse_available"] is True, f"health={health}"
    assert health["reranker_available"] is False  # reranker disabled for speed

    # Exact-term query: "n50 ≤ 0.6" should hit doc 0 (Airtightness n50)
    hits = rag.search("n50 <= 0.6", k=3)
    assert len(hits) >= 1
    assert hits[0]["title"] == "Airtightness n50", f"got {hits[0]['title']}"

    # Exact-term query: "MVHR 75%" should hit doc 1
    hits2 = rag.search("MVHR 75%", k=3)
    assert len(hits2) >= 1
    assert hits2[0]["title"] == "MVHR heat recovery", f"got {hits2[0]['title']}"

    # Exact-term query: "psi W/(mK)" should hit doc 2
    hits3 = rag.search("psi W/(mK)", k=3)
    assert len(hits3) >= 1
    assert hits3[0]["title"] == "Thermal bridge psi", f"got {hits3[0]['title']}"

    # Proximity query: "0.6 h" should still find the n50 doc even though
    # it's a partial match — BM25 should match "0.6" token
    hits4 = rag.search("0.6 h", k=3)
    assert len(hits4) >= 1
    titles = [h["title"] for h in hits4]
    assert "Airtightness n50" in titles, f"n50 doc not found in results: {titles}"

    # Verify hybrid flag persists across multiple searches
    assert rag.hybrid() is True
    health2 = rag.check_health()
    assert health2["hybrid_sparse_available"] is True

    rag._LOADED = None


# ── Retrieve-Check-Route: classify() grounding levels ──────────────────────────

def test_classify_grounded_weak_none(monkeypatch):
    """classify() deterministically maps search results to grounded/weak/none."""
    # grounded: ≥1 passage with a post-rerank logit at/above the high threshold
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "heating limit is 15 kWh/m2a", "title": "Heating limit",
         "source": "T", "url": "u1", "section": "", "score": 0.9,
         "rerank_score": 8.5},
        {"text": "unrelated chunk", "title": "Other", "source": "T",
         "url": "u2", "section": "", "score": 0.1, "rerank_score": -9.4},
    ])
    out = rag.classify("heating limit")
    assert out["level"] == "grounded"
    assert out["top_score"] == 8.5
    assert len(out["passages"]) == 2

    # weak: passages returned but all below the high threshold
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "airtightness n50 0.6", "title": "n50", "source": "T",
         "url": "u2", "section": "", "score": 0.2, "rerank_score": -9.5},
    ])
    out = rag.classify("pizza topping")
    assert out["level"] == "weak"
    assert out["top_score"] == -9.5

    # none vs unavailable: an empty result means different things depending on
    # whether the corpus could be searched at all, so pin `available` explicitly —
    # leaving it unpatched made this assertion depend on whether the backend
    # happened to hold the Qdrant single-writer lock while the suite ran.
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [])
    monkeypatch.setattr(rag, "available", lambda: True)
    out = rag.classify("anything")
    assert out["level"] == "none"

    monkeypatch.setattr(rag, "available", lambda: False)
    assert rag.classify("anything")["level"] == "unavailable"
    assert out["top_score"] == 0.0
    assert out["passages"] == []


def test_classify_dense_cosine_fallback(monkeypatch):
    """Without a rerank_score, a DENSE cosine is compared to the cosine threshold.

    This test used to supply rows with a bare `score` and call it "the fused
    (cosine) score", which is an object the hybrid path never produces: with
    dense+BM25 the score is Qdrant's RRF rank artefact, not a cosine. Rows now
    carry `score_kind`, exactly as `search` emits it, so the fixture and
    production agree about what is being compared.
    """
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "heating limit is 15", "title": "H", "source": "T",
         "url": "u1", "section": "", "score": 0.95,
         "score_kind": rag.SCORE_COSINE},
    ])
    assert rag.classify("heating limit")["level"] == "grounded"

    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "unrelated", "title": "U", "source": "T",
         "url": "u1", "section": "", "score": 0.2,
         "score_kind": rag.SCORE_COSINE},
    ])
    assert rag.classify("pizza")["level"] == "weak"


def test_an_rrf_rank_artefact_is_not_evidence_of_grounding(monkeypatch):
    """THE DEFECT, as an assertion. It was green for the life of the gate.

    Qdrant's reciprocal-rank fusion scores the rank-1 point of any prefetch at
    `1/((0+1)/1 + 2 - 1)` = **exactly 0.5** — read from
    `qdrant_client/hybrid/fusion.py`, where DEFAULT_RANKING_CONSTANT_K is 2 —
    however irrelevant that point is. `RAG_GROUNDED_SCORE_COSINE` is also 0.5,
    and `top_score >= thr` made `0.5 >= 0.5` true, so with the reranker
    unavailable EVERY non-empty hybrid result was "grounded". The gate could not
    return "weak", and `retrieval_env.json` records a deployment that runs with
    the reranker off.

    A query about nothing in the corpus still ranks something first. That is
    what makes an RRF score unusable as a quality threshold, and why the fix
    measures a dense cosine instead of trusting the number it was handed.
    """
    # What RRF actually returns for a rank-1 point, computed rather than quoted.
    from qdrant_client.hybrid.fusion import DEFAULT_RANKING_CONSTANT_K as K
    rank1 = 1 / ((0 + 1.0) / 1.0 + K - 1.0)
    assert rank1 == 0.5, f"RRF rank-1 is no longer 0.5 ({rank1}) — re-derive this gate"
    assert rank1 >= rag.settings.RAG_GROUNDED_SCORE_COSINE, (
        "the threshold moved above the RRF rank-1 artefact, which would make "
        "this test vacuous — assert the new relationship instead of deleting it")

    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "a passage about something else entirely", "title": "X",
         "source": "T", "url": "u1", "section": "", "score": rank1,
         "score_kind": rag.SCORE_RRF},
    ])
    # The dense measurement is what decides now; make it say "not similar".
    monkeypatch.setattr(rag, "_dense_top_score", lambda q, *, k, source: 0.11)

    assert rag.classify("pizza")["level"] == "weak", (
        "an RRF rank-1 artefact of 0.5 was accepted as grounding")


def test_an_unmeasurable_cosine_is_not_grounding(monkeypatch):
    """If the dense probe cannot run, the honest answer is `weak`.

    A score that cannot be measured is not evidence; defaulting the other way
    would put the gate back where it was, only with more machinery.
    """
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "anything", "title": "X", "source": "T", "url": "u1",
         "section": "", "score": 0.99, "score_kind": rag.SCORE_RRF},
    ])
    monkeypatch.setattr(rag, "_dense_top_score", lambda q, *, k, source: None)
    assert rag.classify("anything")["level"] == "weak"


def test_the_reranked_path_is_untouched(monkeypatch):
    """The ordinary production path must not pay for the degraded one.

    With a rerank_score present the cross-encoder logit decides, on its own
    scale, and no extra dense query is made — asserted by making that query
    explode if it is called.
    """
    def _must_not_run(*a, **k):
        raise AssertionError("the reranked path measured a dense cosine it does not need")

    monkeypatch.setattr(rag, "_dense_top_score", _must_not_run)
    monkeypatch.setattr(rag, "search", lambda q, k=6, source=None: [
        {"text": "heating limit is 15", "title": "H", "source": "T", "url": "u1",
         "section": "", "score": 0.5, "score_kind": rag.SCORE_RRF,
         "rerank_score": 3.2},
    ])
    assert rag.classify("heating limit")["level"] == "grounded"


# ── query rewrite tests ────────────────────────────────────────────────────────
import asyncio


class _FakeRewriteResponse:
    """Minimal fake for an async OpenAI chat completion response."""
    def __init__(self, content: str, prompt_tokens: int = 50,
                 completion_tokens: int = 30):
        self.content = content
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens

    @property
    def choices(self):
        return [type("C", (), {"message": type("M", (), {"content": self.content})()})()]

    @property
    def usage(self):
        return type("U", (), {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        })()


class _FakeRewriteClient:
    """Fake async OpenAI client whose .chat.completions.create() returns a
    scripted response."""
    def __init__(self, response: _FakeRewriteResponse):
        self._response = response
        self.create_calls: list[dict] = []

    @property
    def chat(self):
        return type("C", (), {"completions": type("Co", (), {
            "create": self._create,
        })()})()

    async def _create(self, **kwargs):
        self.create_calls.append(kwargs)
        return self._response


def test_rewrite_query_empty():
    """Empty query returns as-is with empty meta."""
    q, meta = asyncio.run(rag.rewrite_query(""))
    assert q == ""
    assert meta == {}


def test_rewrite_query_whitespace_only():
    """Whitespace-only query returns as-is."""
    q, meta = asyncio.run(rag.rewrite_query("   "))
    assert q == "   "
    assert meta == {}


def test_rewrite_query_degraded_no_key(monkeypatch):
    """Without an API key, rewrite_query returns the original query."""
    monkeypatch.setattr(rag.settings, "LLM_KEY_ENV", "NONEXISTENT_KEY")
    q, meta = asyncio.run(rag.rewrite_query("MVHR efficiency"))
    assert q == "MVHR efficiency"
    assert "note" in meta


def test_rewrite_query_with_mock_client():
    """A mock client rewriting a typical PH query — verifies expansion + metadata."""
    response = _FakeRewriteResponse(
        content="Mechanical Ventilation with Heat Recovery efficiency Passive House standard",
        prompt_tokens=52,
        completion_tokens=18,
    )
    client = _FakeRewriteClient(response)

    q, meta = asyncio.run(rag.rewrite_query("MVHR efficiency", client=client))

    assert "Mechanical Ventilation" in q
    assert "MVHR" not in q  # expanded
    assert meta["model"] == rag.settings.LLM_MODEL_FAST
    assert meta["prompt_tokens"] == 52
    assert meta["completion_tokens"] == 18


def test_rewrite_query_empty_response_falls_back():
    """Empty LLM response falls back to the original query."""
    response = _FakeRewriteResponse(content="   ")
    client = _FakeRewriteClient(response)

    q, meta = asyncio.run(rag.rewrite_query("n50 limit", client=client))
    assert q == "n50 limit"
    assert meta["prompt_tokens"] == 50


def test_rewrite_query_uses_correct_prompt():
    """The rewrite prompt contains the user query and asks for a concise rewrite."""
    response = _FakeRewriteResponse(content="airtightness n50 requirement Passive House")
    client = _FakeRewriteClient(response)

    asyncio.run(rag.rewrite_query("n50 airtightness", client=client))
    prompt_text = client.create_calls[0]["messages"][0]["content"]
    assert "n50 airtightness" in prompt_text
    assert "Rewrite" in prompt_text
    assert client.create_calls[0]["model"] == rag.settings.LLM_MODEL_FAST
    assert client.create_calls[0]["max_tokens"] == 80


# ── U22 regression tests (2026-08-17) ──────────────────────────────────────────
# A real client's certification project (Titus Brandsmalaan, Example City — names,
# personal emails/phones, invoice offers) was ingested into the generic reference
# corpus under two source labels and served to every user as "the standard, not
# this file". These tests pin the fix so it cannot silently regress.

def test_corpus_has_no_project_identifiers():
    """The shipped corpus must never carry the real client project's name,
    address, or personal names."""
    chunks_path = Path(__file__).resolve().parents[2] / "data" / "knowledge" / "chunks.jsonl"
    if not chunks_path.exists():
        pytest.skip("chunks.jsonl not built")
    banned = re.compile(
        r"Titus Brandsmalaan|Client Timmer|Adna Hasic|Louise Otto|"
        r"Margerita PHPP Certification Project",
        re.IGNORECASE,
    )
    offenders = []
    with chunks_path.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if banned.search(d.get("text", "")) or banned.search(d.get("source", "")):
                offenders.append(d.get("chunk_id"))
    assert not offenders, f"project-identifying chunks leaked back into the corpus: {offenders[:10]}"


def test_build_corpus_refuses_project_scoped_source(tmp_path, monkeypatch):
    """build_corpus.py must exclude (and loudly report) chunks that look like a
    real, identifiable client project rather than generic PH reference material —
    the guard added after U22 (data/rag/build_corpus.py::_is_project_scoped)."""
    import sys as _sys
    repo_root = Path(__file__).resolve().parents[2]
    _sys.path.insert(0, str(repo_root))
    from data.rag import build_corpus, common

    normalized_dir = tmp_path / "normalized"
    normalized_dir.mkdir()
    monkeypatch.setattr(common, "NORMALIZED", normalized_dir)
    monkeypatch.setattr(common, "CHUNKS", tmp_path / "chunks.jsonl")
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")

    project_doc = {
        "doc_id": "test:client_project_overview",
        "title": "Project overview",
        "source": "synthetic_client_project",
        "url": "",
        "licence": "internal",
        "text": (
            "Client: Alex Rivertown\nDesigner: Sam Lakeview\n"
            "Street: Musterstraße 42\nContact: user-e762a0@example.com "
            "for questions about the specific building at Musterstraße 42, Springfield. "
            + ("Generic filler text about this one specific project. " * 20)
        ),
    }
    generic_doc = {
        "doc_id": "test:generic_reference",
        "title": "PH reference",
        "source": "generic_reference",
        "url": "https://passipedia.org/example",
        "licence": "passipedia-free",
        "text": "The Passive House heating demand limit is 15 kWh/(m2a) for the Classic standard. " * 10,
    }
    with (normalized_dir / "synthetic.jsonl").open("w", encoding="utf-8") as f:
        f.write(json.dumps(project_doc) + "\n")
        f.write(json.dumps(generic_doc) + "\n")

    n = build_corpus.run()
    assert n > 0

    written = [json.loads(l) for l in common.CHUNKS.read_text(encoding="utf-8").splitlines()]
    sources = {r["source"] for r in written}
    assert "synthetic_client_project" not in sources, (
        "build_corpus did not refuse the project-scoped synthetic source"
    )
    assert "generic_reference" in sources, "build_corpus incorrectly refused generic reference content"


def test_build_corpus_drops_exact_duplicate_docs(tmp_path, monkeypatch):
    """Docs whose normalized text is byte-identical must be written once, under
    the lexicographically smallest doc_id — found live 2026-08-21: 11 groups /
    50 redundant chunks (whole course modules under two filenames, twin
    building records), with the twins taking two of six answer slots for one
    passage (data/rag/build_corpus.py::_dedupe_exact)."""
    import sys as _sys
    repo_root = Path(__file__).resolve().parents[2]
    _sys.path.insert(0, str(repo_root))
    from data.rag import build_corpus, common

    normalized_dir = tmp_path / "normalized"
    normalized_dir.mkdir()
    monkeypatch.setattr(common, "NORMALIZED", normalized_dir)
    monkeypatch.setattr(common, "CHUNKS", tmp_path / "chunks.jsonl")
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")

    shared = "Thermal bridges at module junctions are assessed via psi values. " * 12
    docs = [
        {"doc_id": "test:module_b-2", "title": "B copy", "source": "s", "url": "",
         "licence": "internal", "text": shared},
        {"doc_id": "test:module_b", "title": "B", "source": "s", "url": "",
         "licence": "internal", "text": shared},
        {"doc_id": "test:unique", "title": "U", "source": "s", "url": "",
         "licence": "internal", "text": "Airtightness tape must lap the membrane by 30 mm. " * 12},
    ]
    with (normalized_dir / "synthetic.jsonl").open("w", encoding="utf-8") as f:
        for d in docs:
            f.write(json.dumps(d) + "\n")

    build_corpus.run()
    written = [json.loads(l) for l in common.CHUNKS.read_text(encoding="utf-8").splitlines()]
    doc_ids = {r["doc_id"] for r in written}
    assert "test:module_b" in doc_ids, "the keeper twin went missing"
    assert "test:module_b-2" not in doc_ids, "the duplicate twin was not dropped"
    assert "test:unique" in doc_ids, "dedupe removed unique content"


def test_bodye_fact_header_states_database_facts_only():
    """The English fact header on BODYE building records may contain only exact
    enum translations and verbatim scalars — an unmapped enum is omitted, never
    guessed, and the header must not embellish beyond the record (the
    '(e.g. supermarket)' example was cut for exactly that reason)."""
    import sys as _sys
    repo_root = Path(__file__).resolve().parents[2]
    _sys.path.insert(0, str(repo_root))
    from data.rag.acquire_bodye_pages import _fact_header

    rec = {
        "buildType": "Passivhaus Neubau",
        "objectType": "Geschäfts- + Gewerbebau I Verkaufsstätte",
        "constructionType": "Massivbau",
        "city": "Hohenems", "land": "A", "baujahr": "2020",
        "klima": "Kühl-gemäßigt", "squareMeters": "1006",
        "heizwaermebedarf": "9", "luftdichtheit": "0.26", "zertifiziert": True,
    }
    h = _fact_header(rec)
    assert "new-build Passive House" in h
    assert "commercial building / retail store" in h
    assert "supermarket" not in h, "header embellished beyond the database enum"
    assert "cool-temperate climate" in h and "heating demand 9" in h and "certified" in h

    sparse = {"buildType": "???unknown???", "objectType": "", "klima": "0",
              "squareMeters": "0", "zertifiziert": False}
    hs = _fact_header(sparse)
    assert "???" not in hs and "unknown" not in hs, "unmapped enum leaked into the header"
    assert "climate" not in hs and "m2 treated" not in hs and "certified" not in hs


def test_criteria_header_attach_ignores_footnote_digits():
    """The header-attach rule in the criteria-card extractor must treat a
    footnote superscript glued to a word ("(PER)5", "allowance4") as noise, not
    as a number — v10c's Table 1 group headers 'Renewable Primary Energy (PER)5
    Classic Plus Premium' and 'Cooling ... allowance4' were both dropped for
    that digit alone, so the corpus' most authoritative card said '60 45 30'
    with Classic/Plus/Premium nowhere in it. Standalone numbers must still
    disqualify a header candidate (data/rag/ingest_criteria_tables.py)."""
    import sys as _sys
    repo_root = Path(__file__).resolve().parents[2]
    _sys.path.insert(0, str(repo_root))
    from data.rag.ingest_criteria_tables import _FOOTNOTE_DIGIT_RE, _NUMBER_RE

    def qualifies(head: str) -> bool:
        return not _NUMBER_RE.search(_FOOTNOTE_DIGIT_RE.sub("", head))

    # real header lines from pages 10/41/15 that the old rule rejected
    assert qualifies("(PER)5 Renewable Primary Energy Classic Plus Premium")
    assert qualifies("Renewable Primary Energy (PER)5 Classic Plus Premium")
    assert qualifies("Cooling Cooling + dehumidification demand allowance4")
    assert qualifies("Criteria1 Criteria2 Alternative")
    # value-carrying lines must still be rejected as headers
    assert not qualifies("±15 kWh/(m²a) deviation demand6")
    assert not qualifies("Arctic 35")
    assert not qualifies("PER [kWh/(m²a)] ≤ 60 45 30 from criteria...")


def test_rerank_receives_full_text_not_snippet(tmp_path, monkeypatch):
    """search() must feed the FULL passage text to the cross-encoder reranker, not
    the RAG_SNIPPET_CHARS display-truncated prefix — otherwise the one precision
    component in the pipeline is judging a prefix (MR fix, 2026-08-17)."""
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")
    from fastembed import TextEmbedding
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    # Sized off the setting, not a literal: this fixture was hard-coded to 20
    # repeats against a 700-char cap and silently stopped exercising the case
    # the moment the cap moved.
    unit = "Heating demand discussion for Passive House certification. "
    long_text = unit * (rag.settings.RAG_SNIPPET_CHARS // len(unit) + 10)
    assert len(long_text) > rag.settings.RAG_SNIPPET_CHARS

    store = tmp_path / "vectors"
    store.mkdir()
    # _rerank() short-circuits (skips the reranker) for a single-candidate result
    # set, so a second, unrelated doc is required to actually exercise reranking.
    docs = [
        {"text": long_text, "title": "Long passage", "source": "Test", "url": "u1",
         "section": "", "licence": "t", "chunk_id": "c0", "doc_id": "d0"},
        {"text": "A green roof lowers the surface solar absorptivity of the building.",
         "title": "Unrelated", "source": "Test", "url": "u2", "section": "", "licence": "t",
         "chunk_id": "c1", "doc_id": "d1"},
    ]
    emb = TextEmbedding(rag.MODEL)
    vecs = list(emb.embed([f"passage: {d['text']}" for d in docs]))
    client = QdrantClient(path=str(store))
    client.create_collection(rag.COLLECTION,
                             vectors_config=VectorParams(size=len(vecs[0]), distance=Distance.COSINE))
    client.upsert(rag.COLLECTION,
                  [PointStruct(id=i, vector=v.tolist(), payload=docs[i]) for i, v in enumerate(vecs)])
    del client  # release the on-disk lock before app.rag opens it

    _reset(monkeypatch, store)
    monkeypatch.setattr(rag.settings, "RAG_RERANK", True)

    captured: dict = {}

    class _FakeReranker:
        def rerank(self, query, texts):
            captured["texts"] = list(texts)
            return [1.0 for _ in texts]

    monkeypatch.setattr(rag, "_reranker", lambda: _FakeReranker())

    hits = rag.search("heating demand certification", k=2)
    assert hits, "expected at least one hit"
    assert captured.get("texts"), "reranker was not invoked"

    # THE PROPERTY, NOT THE MECHANISM. The defect this test was written against
    # (2026-08-17) was the reranker judging a display-truncated PREFIX, so the
    # tail of a long passage was never read. It asserted that by requiring the
    # whole passage as one string — true while one chunk meant one reranker pair.
    #
    # MaxP windows (on since 2026-09-17) deliberately pass the same passage as
    # overlapping windows instead: measured [1600, 1600, 550] for this 2,950-char
    # fixture, i.e. 0-1600, 1200-2800, 2400-2950. Every character still reaches
    # the judge — that is the point of the change, and it was worth +3 questions
    # precisely BECAUSE 11 gold chunks were losing their tail to the 512-token
    # window. So the invariant is coverage, and asserting it as coverage is what
    # keeps this test alive under either setting.
    seen = "".join(captured["texts"])
    head, tail = long_text[:200], long_text[-200:]
    assert head in seen, "the reranker never saw the START of the passage"
    assert tail in seen, (
        f"the reranker never saw the END of the {len(long_text)}-char passage — it "
        f"was given a truncated prefix: {[len(t) for t in captured['texts']]}")
    assert rag.settings.RAG_SNIPPET_CHARS not in {len(t) for t in captured["texts"]}, (
        "a reranker input is exactly RAG_SNIPPET_CHARS long, which is the display "
        "truncation this test exists to forbid")
    top = next(h for h in hits if h["chunk_id"] == "c0")
    assert len(top["text"]) <= rag.settings.RAG_SNIPPET_CHARS, (
        "returned text must still be truncated for display"
    )
    assert top["licence"] == "t"
    rag._LOADED = None


# ── encoder / index agreement ────────────────────────────────────────────────

def test_the_indexer_reads_the_runtime_model_rather_than_its_own_constant():
    """One source of truth for the encoder.

    ``data/rag/embed_index.py`` declared ``MODEL = "BAAI/bge-small-en-v1.5"`` as a
    constant while ``settings.RAG_MODEL`` declared it separately. The two could drift
    without anything failing: an index built with one encoder and queried with
    another returns plausible neighbours in the wrong vector space, which reads as
    mediocre retrieval rather than as a misconfiguration.
    """
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from data.rag import embed_index

    from app.settings import settings

    assert embed_index.MODEL == settings.RAG_MODEL


def test_health_reports_whether_the_index_was_built_with_this_encoder():
    from app import rag as rag_mod

    health = rag_mod.check_health()

    assert "index_model" in health
    assert "model_matches_index" in health
    # A missing manifest is not a mismatch — but it is not a match either, and
    # reporting it as True asserted a verification that never ran.
    if health["index_model"] is None:
        assert health["model_matches_index"] == "unknown"
    else:
        assert isinstance(health["model_matches_index"], bool)


def test_a_divergent_index_is_reported_not_averaged_over(monkeypatch):
    from app import rag as rag_mod

    monkeypatch.setattr(rag_mod, "_index_model", lambda collection=None: "some/other-encoder")
    health = rag_mod.check_health()

    assert health["model_matches_index"] is False


def test_a_versioned_collection_names_its_own_encoder():
    """The collection name is the authority, not the manifest.

    The manifest records the LAST index built. Once a second index exists beside the
    first that is a different thing: after building an e5 index next to the bge one
    the manifest said e5 while the runtime queried bge, so a check trusting it
    reported a mismatch that was not real.
    """
    from app import rag as rag_mod

    versioned = rag_mod._collection_for(rag_mod.MODEL)

    assert rag_mod._index_model(versioned) == rag_mod.MODEL


def test_a_manifest_of_the_wrong_width_is_not_quoted(monkeypatch, tmp_path):
    """A legacy collection has no name to read, so the manifest is the only source —
    and it must be refused when it describes an index of a different dimension. An
    index of the wrong width is provably not this encoder's, and saying nothing is
    honest where naming the wrong encoder is not."""
    from app import rag as rag_mod

    import json
    from pathlib import Path

    manifest = Path(rag_mod.__file__).resolve().parents[2] / "data" / "knowledge" / "manifest.json"
    recorded = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    real_dim = int(recorded.get("dim") or 384)

    # Pin the disagreement instead of relying on the manifest happening to be stale:
    # this assertion used to depend on the repo's manifest recording a 1024-d e5
    # index, and went green-to-red the moment the manifest was rebuilt correctly.
    monkeypatch.setattr(rag_mod, "_model_dim", lambda model: real_dim + 640)
    assert rag_mod._index_model(rag_mod._LEGACY_COLLECTION) is None

    # ...and a manifest of the RIGHT width is quoted rather than discarded.
    monkeypatch.setattr(rag_mod, "_model_dim", lambda model: real_dim)
    assert rag_mod._index_model(rag_mod._LEGACY_COLLECTION) == recorded.get("embedding_model")


# ── where the store is opened (2026-08-24) ────────────────────────────────────
# Qdrant's local mode takes an exclusive flock on the store directory. The path
# was hard-coded at app/rag.py:31, so the SECOND process to reach it got a
# RuntimeError, `_load()` returned None, and every search returned zero passages
# with nothing said — which is why `--workers 1` was mandatory and why
# `data/rag/eval.py` needs the backend stopped. The store is 55 MB and read-only
# at runtime; copying it was measured at 0.0 s.

import os
import subprocess
import sys
import tempfile
import time


_SETTINGS_PROBE = """
import json
from pathlib import Path
from app.settings import REPO_DIR, settings as s
from app import rag
print("PROBE" + json.dumps({
    "path": s.RAG_VECTORS_PATH,
    "today": str(REPO_DIR / "data" / "knowledge" / "vectors"),
    "private_copy": s.RAG_VECTORS_PRIVATE_COPY,
    "rag_device": s.RAG_DEVICE,
    "rag_vectors": str(rag.VECTORS),
}))
"""


def _settings_in_a_clean_process(**overrides: str) -> dict:
    """`app.settings` as a process that does not inherit this shell would read it."""
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("PLATFORM_RAG_VECTORS_") and k != "PLATFORM_RAG_DEVICE"
    }
    env.update(overrides)
    proc = subprocess.run(
        [sys.executable, "-c", _SETTINGS_PROBE],
        cwd=str(Path(rag.__file__).resolve().parents[1]),
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, f"child failed:\n{proc.stdout}\n{proc.stderr}"
    line = next(l for l in proc.stdout.splitlines() if l.startswith("PROBE"))
    return json.loads(line[len("PROBE"):])


def test_the_store_path_default_is_todays_path():
    """The setting must change nothing for a deployment that does not set it.

    Read in a child with `PLATFORM_RAG_VECTORS_*` cleared, not from this process:
    asserting the EFFECTIVE value would go red on exactly the machine this unit
    exists to enable — one that legitimately exports PLATFORM_RAG_VECTORS_PATH or
    PLATFORM_RAG_VECTORS_PRIVATE_COPY and then runs the suite.
    """
    out = _settings_in_a_clean_process()
    assert out["path"] == out["today"]
    assert out["rag_vectors"] == out["today"]
    # ...and the private copy is opt-in: a single-worker deployment pays nothing.
    assert out["private_copy"] is False
    assert out["rag_device"] == "cpu"


def test_cuda_rag_device_is_opt_in_and_normalized():
    out = _settings_in_a_clean_process(PLATFORM_RAG_DEVICE="CUDA")
    assert out["rag_device"] == "cuda"


def test_a_set_but_empty_path_falls_back_instead_of_becoming_the_cwd():
    """`PLATFORM_RAG_VECTORS_PATH=` resolved to `Path(".")`, which EXISTS — so the store
    check passed and Qdrant would have been handed the process CWD and created a
    store inside the repo. A blank field in a compose file or a Render dashboard is
    the normal way to produce it, and the hard-coded constant could not."""
    out = _settings_in_a_clean_process(PLATFORM_RAG_VECTORS_PATH="")
    assert out["path"] == out["today"]
    assert out["rag_vectors"] == out["today"]


def test_private_copy_off_opens_the_shared_store_untouched(tmp_path, monkeypatch):
    """Default OFF ⇒ `_store_path` is the identity and no copy is ever made."""
    monkeypatch.setattr(rag.settings, "RAG_VECTORS_PRIVATE_COPY", False)
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)
    src = tmp_path / "vectors"
    src.mkdir()
    assert rag._store_path(src) == src
    assert rag._PRIVATE_COPY is None


def test_a_failed_copy_leaves_nothing_behind_and_is_not_retried(tmp_path, monkeypatch):
    """A half-copy is unreclaimable, so it must never be left, and never repeated.

    `_load()` is retried on every `search()` and twice per `/ready` probe, so a
    copy that fails and leaves its directory leaks once per query and once per
    30 s health check — and the sweep provably cannot collect it, because the
    owning PID (ours) is alive. Measured before the fix: 3 `_load()` iterations
    left 6 orphan directories, `_reap_stale_copies()` returned 0, and all 6
    outlived the process. The production shape is ENOSPC mid-copy in a worker with
    the private copy on — which then fills the disk it already ran out of, taking
    LibreOffice (and so the exact_recalc lane) down with the RAG lane.
    """
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(rag.settings, "RAG_VECTORS_PRIVATE_COPY", True)
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)
    monkeypatch.setattr(rag, "_PRIVATE_COPY_SRC", None)
    monkeypatch.setattr(rag, "_COPY_FAILED_FOR", None)
    monkeypatch.setattr(rag, "_COPY_REAPED", True)  # not what this test is about

    src = tmp_path / "vectors"
    (src / "collection").mkdir(parents=True)

    attempts = []

    def out_of_space(source, dest, **kw):
        attempts.append(dest)
        Path(dest, "half-a-store").write_bytes(b"x" * 4096)  # copytree got part-way
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(rag.shutil, "copytree", out_of_space)

    for _ in range(3):  # a query, then two health probes
        assert rag._store_path(src) == src, "a failed copy must degrade to the shared store"

    assert len(attempts) == 1, f"the failed copy was retried: {len(attempts)} attempts"
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(rag._COPY_PREFIX)]
    assert leftovers == [], f"a partial copy was left where no sweep can reach it: {leftovers}"
    assert rag._PRIVATE_COPY is None


def test_the_copy_is_made_while_the_source_store_is_held_open(tmp_path, monkeypatch):
    """The production shape exactly: a running backend holds the store, and a second
    reader copies it anyway. No embeddings, so this stays a fast test.

    `copytree` used to copy the source's `.lock` too, and on Windows that one file
    is uncopyable while its owner holds it — measured: `shutil.Error [Errno 13]
    Permission denied` naming `.lock` ALONE, every other file having copied. The
    private copy was therefore dead on the developer machine and the full gate
    stopped at 68% in `test_a_second_process_can_search_when_it_reads_its_own_copy`
    below. The lock is not wanted in a read-only copy in any case: Qdrant creates
    its own on open.

    Not platform-gated. On Windows this is the failure; on Linux it asserts the
    property that makes the fix safe there — the copy carries every file EXCEPT the
    lock, and still opens.
    """
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(rag.settings, "RAG_VECTORS_PRIVATE_COPY", True)
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)
    monkeypatch.setattr(rag, "_PRIVATE_COPY_SRC", None)
    monkeypatch.setattr(rag, "_COPY_FAILED_FOR", None)
    monkeypatch.setattr(rag, "_COPY_REAPED", True)

    store = tmp_path / "vectors"
    seed = QdrantClient(path=str(store))
    seed.create_collection("t", vectors_config=VectorParams(size=4, distance=Distance.COSINE))
    seed.upsert("t", [PointStruct(id=0, vector=[0.1, 0.2, 0.3, 0.4], payload={"text": "x"})])
    del seed

    held = QdrantClient(path=str(store))  # the running backend
    assert (store / ".lock").exists(), "fixture assumption: Qdrant locks with a .lock file"
    try:
        copy = rag._store_path(store)
        assert copy != store, (
            "the copy failed and silently degraded to the shared store — which is "
            "single-writer, so this worker would have no corpus lane")
        assert not (copy / ".lock").exists(), "the source's lock was copied"

        want = {p.relative_to(store).as_posix() for p in store.rglob("*") if p.is_file()}
        got = {p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file()}
        assert want - got == {".lock"}, f"the copy is missing more than the lock: {want - got}"

        # ...and it is a store, not just a directory of bytes: it opens and answers
        # while the original is still held.
        reader = QdrantClient(path=str(copy))
        try:
            assert reader.count("t").count == 1
        finally:
            del reader
    finally:
        del held
        rag._drop_private_copy()


def _build_dense_store(store: Path, docs: list[dict]) -> None:
    """A 3-doc dense-only Qdrant store, released before the caller opens it."""
    from fastembed import TextEmbedding
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    store.mkdir(parents=True, exist_ok=True)
    emb = TextEmbedding(rag.MODEL)
    vecs = list(emb.embed([f"passage: {d['text']}" for d in docs]))
    client = QdrantClient(path=str(store))
    client.create_collection(
        rag.COLLECTION,
        vectors_config=VectorParams(size=len(vecs[0]), distance=Distance.COSINE))
    client.upsert(rag.COLLECTION,
                  [PointStruct(id=i, vector=v.tolist(), payload=docs[i])
                   for i, v in enumerate(vecs)])
    del client  # release the on-disk lock


_CHILD_PROBE = """
import json, sys
from app import rag
hits = rag.search("what is the overheating criterion", k=2)
print("PROBE" + json.dumps({
    "state": rag.store_state(),
    "titles": [h["title"] for h in hits],
    "copied": rag._PRIVATE_COPY is not None,
    "degradation": rag.store_degradation(),
}))
"""


def _probe_in_a_second_process(store: Path, tmpdir: Path, private_copy: bool) -> dict:
    env = dict(os.environ)
    env.update({
        "PLATFORM_RAG_VECTORS_PATH": str(store),
        "PLATFORM_RAG_VECTORS_PRIVATE_COPY": "1" if private_copy else "0",
        "PLATFORM_RAG_RERANK": "0",       # no 1.04 GB cross-encoder for a lock test
        "PLATFORM_RAG_HYBRID": "0",       # the fixture store is dense-only
        "TMPDIR": str(tmpdir),       # any copy lands under the test's tmp_path
    })
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_PROBE],
        cwd=str(Path(rag.__file__).resolve().parents[1]),
        env=env, capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, f"child failed:\n{proc.stdout}\n{proc.stderr}"
    line = next(l for l in proc.stdout.splitlines() if l.startswith("PROBE"))
    return json.loads(line[len("PROBE"):])


def test_a_second_process_can_search_when_it_reads_its_own_copy(tmp_path, monkeypatch):
    """THE point of the unit: two processes, one store, both answer.

    This test holds the store open in the parent — exactly what a running backend
    does — and then asks a real second process the same question. With the private
    copy OFF it comes back locked and empty (today's silent failure, now named);
    with it ON it comes back with the passage. Nothing about retrieval changes:
    the copy is byte-identical, so the answer is the same answer.
    """
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")

    store = tmp_path / "vectors"
    _build_dense_store(store, [
        {"text": "The Passive House heating demand limit is 15 kWh per m2 per year.",
         "title": "Heating limit", "source": "Test", "url": "u1", "section": "",
         "licence": "t", "chunk_id": "c0", "doc_id": "d0"},
        {"text": "Overheating frequency is the percentage of hours above 25 degrees Celsius.",
         "title": "Overheating", "source": "Test", "url": "u2", "section": "",
         "licence": "t", "chunk_id": "c1", "doc_id": "d1"},
        {"text": "A green roof lowers the surface solar absorptivity of the building.",
         "title": "Green roof", "source": "Test", "url": "u3", "section": "",
         "licence": "t", "chunk_id": "c2", "doc_id": "d2"},
    ])

    # The parent takes the lock and keeps it for the rest of this test.
    _reset(monkeypatch, store)
    assert rag.available() is True, "parent could not open the store it just built"
    assert rag.store_state() == "available"
    parent_hits = rag.search("what is the overheating criterion", k=2)
    assert parent_hits and parent_hits[0]["title"] == "Overheating"

    try:
        shared = _probe_in_a_second_process(store, tmp_path / "shared_tmp", private_copy=False)
        assert shared["state"] == "locked", (
            f"a locked store must say so, not look like an empty corpus: {shared}")
        assert shared["titles"] == [], "the second process should not have reached the store"
        assert "rag_store_locked" in (shared["degradation"] or "")

        private = _probe_in_a_second_process(store, tmp_path / "private_tmp", private_copy=True)
        assert private["state"] == "available", f"private copy did not open: {private}"
        assert private["copied"] is True
        # Same store, same ranking — the copy is byte-identical, so this is the
        # parent's answer arriving in a second process, not a different one.
        assert private["titles"] == [h["title"] for h in parent_hits], (
            f"the copy ranked differently: {private['titles']} vs "
            f"{[h['title'] for h in parent_hits]}")
        assert private["degradation"] is None
    finally:
        rag._LOADED = None


def test_a_child_leaves_no_copy_behind(tmp_path, monkeypatch):
    """The copy is per-process disk, so a clean exit must give it back."""
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")

    store = tmp_path / "vectors"
    _build_dense_store(store, [
        {"text": "Overheating frequency is the percentage of hours above 25 degrees Celsius.",
         "title": "Overheating", "source": "Test", "url": "u2", "section": "",
         "licence": "t", "chunk_id": "c1", "doc_id": "d1"},
    ])
    child_tmp = tmp_path / "child_tmp"
    child_tmp.mkdir()
    out = _probe_in_a_second_process(store, child_tmp, private_copy=True)
    assert out["state"] == "available"
    leftovers = [p for p in child_tmp.iterdir() if p.name.startswith(rag._COPY_PREFIX)]
    assert leftovers == [], f"atexit did not remove the private copy: {leftovers}"


# ── the stale-copy sweep ──────────────────────────────────────────────────────
# Modelled on phpp-graph/phpp/recalc.py::_reap_stale (the 615-profile leak), with
# one deliberate difference: a copy is reaped because its OWNER IS GONE, not
# because it is old. A worker up for a day still owns its 55 MB, and deleting
# that out from under a live Qdrant client is a corrupted read, not a tidy-up.

def _dead_pid() -> int:
    """A pid whose process has exited AND been collected on both platforms.

    `wait()` reaps it on POSIX (so it is not a zombie, which legitimately reads as
    alive) and `del` drops the Windows handle `Popen` holds. Exposure, small and
    the same as it was before this helper existed: the OS may recycle the number
    between here and the assertion, which would read as alive and go red.
    """
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    pid = proc.pid
    del proc
    return pid


def test_a_dead_pid_reads_as_dead_and_a_live_one_as_alive():
    """The whole sweep rests on this one question, so ask it directly.

    Deliberately NOT platform-gated: the contract is identical everywhere, and it
    was the ANSWER that differed. On Windows `os.kill(pid, 0)` never raised
    `ProcessLookupError` — CPython maps signal 0 onto `CTRL_C_EVENT`, the same
    number in `wincon.h`, so it took the `GenerateConsoleCtrlEvent` branch and
    reported success for a pid that was gone. `_pid_alive` therefore said True for
    every dead pid, `_reap_stale_copies` reaped nothing, and each abandoned ~52 MB
    copy stayed until the temp directory was emptied by hand. This test is the one
    that says so out loud on the platform where it is false.
    """
    dead = _dead_pid()
    assert rag._pid_alive(dead) is False, (
        f"pid {dead} has exited and is still reported alive — the sweep is a no-op "
        f"on this platform and every abandoned store copy leaks")

    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert rag._pid_alive(live.pid) is True
        assert rag._pid_alive(os.getpid()) is True, "we are running; we are alive"
    finally:
        live.kill()
        live.wait()

    # The contract's floor: a pid we cannot even parse is never an argument to delete.
    assert rag._pid_alive(0) is True
    assert rag._pid_alive(-1) is True


@pytest.mark.skipif(os.name != "nt", reason=(
    "asserts the behaviour of the Windows kernel branch; the POSIX path is the "
    "`os.kill` one and is covered by the un-gated test above"))
def test_the_windows_probe_survives_the_cases_that_fool_the_posix_one():
    """WINDOWS ONLY, and each case is here because it is one the sweep can meet.

    The retained-handle case is the reason `_pid_alive_windows` reads the exit code
    rather than trusting `OpenProcess` to fail: a process that has exited while
    somebody still holds a handle to it stays openable by pid, and `Popen` holds one
    until it is collected. It is stated Windows-only because on POSIX the same
    arrangement is a ZOMBIE, which reads as alive and correctly so — the two
    platforms genuinely disagree here, so one shared assertion would be a lie on
    one of them.
    """
    held = subprocess.Popen([sys.executable, "-c", "pass"])
    held.wait()  # exited, but `held` keeps the handle open
    assert rag._pid_alive_windows(held.pid) is False, (
        "an exited process whose handle is still held read as alive — OpenProcess "
        "succeeds for it, so the GetExitCodeProcess check is what catches it")

    # Access denied is not death. System (pid 4) exists and is not ours to open.
    assert rag._pid_alive_windows(4) is True

    # And the platform fact the branch exists for. If a future CPython makes signal
    # 0 a real liveness probe on Windows this goes red — which is the point: read
    # `_pid_alive` again before deleting the branch.
    gone = _dead_pid()
    try:
        os.kill(gone, 0)
        raised = None
    except BaseException as exc:  # noqa: BLE001 — the type IS the measurement
        raised = exc
    assert not isinstance(raised, ProcessLookupError), (
        f"os.kill(dead, 0) now reports death on Windows (raised {raised!r}); the "
        f"ctypes branch in _pid_alive may no longer be needed")


def test_the_sweep_removes_an_abandoned_copy_and_never_a_live_one(tmp_path, monkeypatch):
    """The sweep's contract, and it must hold on the machine running it.

    This assertion is not new; being reachable on Windows is. It failed here for as
    long as `_pid_alive` used signal 0, because `assert rag._reap_stale_copies() == 1`
    got 0 — a permanently empty sweep that looked exactly like having nothing to do.
    """
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)

    abandoned = tmp_path / f"{rag._COPY_PREFIX}{_dead_pid()}_gone"
    live = tmp_path / f"{rag._COPY_PREFIX}{os.getpid()}_mine"
    unrelated = tmp_path / "recalc_something_else"
    for d in (abandoned, live, unrelated):
        (d / "collection").mkdir(parents=True)

    assert rag._reap_stale_copies() == 1
    assert not abandoned.exists(), "an abandoned copy was left to leak 55 MB"
    assert live.exists(), "the sweep deleted a copy whose owner is still running"
    assert unrelated.exists(), "the sweep touched a directory that is not ours"

    # Idempotent: nothing left to reap, and the live copy survives a second pass.
    assert rag._reap_stale_copies() == 0
    assert live.exists()


def test_a_copy_with_no_readable_pid_falls_back_to_age(tmp_path, monkeypatch):
    """A directory whose name carries no PID is the only case where age decides."""
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)

    old = tmp_path / f"{rag._COPY_PREFIX}nopid_old"
    fresh = tmp_path / f"{rag._COPY_PREFIX}nopid_fresh"
    for d in (old, fresh):
        d.mkdir()
    stale_by = rag.settings.RAG_VECTORS_COPY_MAX_AGE_S + 60
    os.utime(old, (time.time() - stale_by, time.time() - stale_by))

    assert rag._reap_stale_copies() == 1
    assert not old.exists()
    assert fresh.exists()


def test_the_process_never_sweeps_its_own_copy(tmp_path, monkeypatch):
    """Belt and braces: the live-PID rule already protects it, but the copy this
    process is READING must not depend on that rule being right."""
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    mine = tmp_path / f"{rag._COPY_PREFIX}nopid_mine"
    mine.mkdir()
    stale_by = rag.settings.RAG_VECTORS_COPY_MAX_AGE_S + 60
    os.utime(mine, (time.time() - stale_by, time.time() - stale_by))
    monkeypatch.setattr(rag, "_PRIVATE_COPY", mine)

    assert rag._reap_stale_copies() == 0
    assert mine.exists()


# ── locked is not the same failure as missing ─────────────────────────────────

def test_health_names_a_locked_store_apart_from_a_missing_one(monkeypatch):
    """Two processes and a corpus-less image both read as `store_available: False`
    today. One is a config change, the other is a rebuild — so the health record
    has to tell them apart before an operator can act on either."""
    monkeypatch.setattr(rag, "_load", lambda: None)

    monkeypatch.setattr(rag, "_LOAD_STATE", "missing")
    health = rag.check_health()
    assert health["store_available"] is False
    assert health["store_state"] == "missing"
    assert health["store_locked"] is False
    # unchanged wording, so main._degradations keeps saying exactly what it said
    assert health["store_degradation"] == (
        "rag_store_unavailable: no corpus lane, so no citable BODYE source")

    monkeypatch.setattr(rag, "_LOAD_STATE", "locked")
    health = rag.check_health()
    assert health["store_available"] is False
    assert health["store_state"] == "locked"
    assert health["store_locked"] is True
    assert health["store_degradation"].startswith("rag_store_locked:")
    assert "PLATFORM_RAG_VECTORS_PRIVATE_COPY" in health["store_degradation"]

    monkeypatch.setattr(rag, "_LOAD_STATE", "error: ValueError")
    health = rag.check_health()
    assert health["store_state"] == "error: ValueError"
    assert health["store_degradation"].startswith("rag_store_unavailable:")
    assert "ValueError" in health["store_degradation"]


def test_a_healthy_store_reports_no_degradation_and_names_its_path(monkeypatch, tmp_path):
    monkeypatch.setattr(rag, "_load", lambda: {"has_sparse": False, "sparse": None,
                                               "collection": rag.COLLECTION,
                                               "path": tmp_path / "vectors"})
    health = rag.check_health()
    assert health["store_available"] is True
    assert health["store_state"] == "available"
    assert health["store_degradation"] is None
    # `as_posix()`, not `str()`: the field is a wire format with ONE spelling, so
    # the expectation must be written the way the wire carries it. On Linux the two
    # are byte-identical, so this asserts exactly what it asserted before.
    assert health["vectors_path"] == (tmp_path / "vectors").as_posix()


def test_the_reported_path_does_not_publish_the_install_root(monkeypatch):
    """`/status` is rate-limited but NOT api-key guarded, and it spreads this record
    verbatim — so the default path published the operator's home directory to
    anyone who asked. Relative to the repo it still answers the only question the
    key is for: which store am I reading."""
    from app.settings import REPO_DIR

    monkeypatch.setattr(rag, "_load", lambda: {
        "has_sparse": False, "sparse": None, "collection": rag.COLLECTION,
        "path": REPO_DIR / "data" / "knowledge" / "vectors"})
    health = rag.check_health()
    assert health["vectors_path"] == "data/knowledge/vectors"
    assert str(REPO_DIR) not in health["vectors_path"]

    # A path the operator set themselves is their own string, and is left alone.
    monkeypatch.setattr(rag, "_load", lambda: {
        "has_sparse": False, "sparse": None, "collection": rag.COLLECTION,
        "path": Path("/mnt/vectors")})
    assert rag.check_health()["vectors_path"] == "/mnt/vectors"


def test_the_reported_path_has_one_spelling_on_every_platform(monkeypatch, tmp_path):
    """`vectors_path` is a WIRE FORMAT, so it must not be spelled by whoever answered.

    `/status` publishes this field and a client may compare it, key on it, or diff
    two deployments' records against one another. `str(Path(...))` uses the host
    separator, so the same store reported `data/knowledge/vectors` from the Linux
    VPS and `data\\knowledge\\vectors` from a developer box — one field, two values,
    nothing different behind them.

    Every path here is built natively, so the question is asked identically on both
    platforms rather than gated off on one: on Windows these are the assertions that
    were red, and on Linux they are true already and cost a millisecond to keep
    asking. The `locked` degradation line interpolates the same helper, and it goes
    out over the same endpoint, so it is checked too.
    """
    from app.settings import REPO_DIR

    native = REPO_DIR / "data" / "knowledge" / "vectors"
    monkeypatch.setattr(rag, "_load", lambda: {
        "has_sparse": False, "sparse": None, "collection": rag.COLLECTION,
        "path": native})
    reported = rag.check_health()["vectors_path"]
    assert "\\" not in reported, f"the wire value carries a host separator: {reported!r}"
    assert reported == "data/knowledge/vectors"

    # An operator-set path outside the repo keeps its own text, still one spelling.
    outside = tmp_path / "vectors"
    monkeypatch.setattr(rag, "_load", lambda: {
        "has_sparse": False, "sparse": None, "collection": rag.COLLECTION,
        "path": outside})
    reported = rag.check_health()["vectors_path"]
    assert "\\" not in reported, f"the wire value carries a host separator: {reported!r}"
    assert reported == outside.as_posix()

    # The same helper fills {path} in the locked-store degradation, which `/status`
    # and `/ready` both publish verbatim.
    monkeypatch.setattr(rag, "_PRIVATE_COPY", None)
    monkeypatch.setattr(rag, "VECTORS", native)
    line = rag.store_degradation("locked")
    assert line.startswith("rag_store_locked:")
    assert "\\" not in line, f"the degradation line carries a host separator: {line!r}"
    assert "data/knowledge/vectors" in line


# ── licensed material is quoted, not reproduced (R2.6, 2026-09-07) ────────────
#
# `data/knowledge/SOURCES.md` has always said the PHPP manual and the MosArt course
# material are licensed rather than owned, surfaced "only as short, attributed
# snippets with a link back" and "never reproduced wholesale". It said that to
# readers. The retrieval path spent the same 2,400-character budget on a page of the
# PHPP manual as on a public certified-building record, and nothing anywhere in the
# code knew the difference.

def _row(licence: str, chars: int, *, cid: str = "c") -> dict:
    return {"chunk_id": cid, "text": "x" * chars, "licence": licence,
            "source": "s", "title": "t", "section": "", "url": "", "score": 1.0}


def test_a_licensed_passage_is_cut_shorter_than_an_unrestricted_one():
    from app import rag as rag_mod

    licensed = [_row("bodye-licensed-internal", 6000)]
    free = [_row("public", 6000)]
    rag_mod._allocate_snippets(licensed)
    rag_mod._allocate_snippets(free)

    assert len(licensed[0]["text"]) < len(free[0]["text"]), (
        "a 6,000-character page of the licensed PHPP manual was allowed as much "
        "text as a public building record")
    assert len(licensed[0]["text"]) <= settings.RAG_SNIPPET_CHARS_LICENSED
    assert licensed[0]["snippet_truncated"] is True


def test_one_answer_cannot_show_a_whole_chapter_by_splitting_it_across_passages():
    """The per-passage ceiling alone does not bound the ANSWER.

    Six passages at the per-passage limit is six times the limit in one reply, which
    is exactly the shape "never reproduced wholesale" is about.
    """
    from app import rag as rag_mod

    rows = [_row("bodye-licensed-internal", 6000, cid=f"c{i}") for i in range(6)]
    rag_mod._allocate_snippets(rows)

    # The floor is excluded from the sum on purpose. Every citation keeps
    # RAG_SNIPPET_MIN_CHARS whatever the budget says (see
    # `test_no_citation_is_ever_cut_to_nothing`), so counting those characters
    # against the budget would make this assertion depend on how many passages
    # happened to rank — and a total that grows with the number of citations is not
    # a budget. What the budget bounds is the text granted ABOVE that floor.
    floor = settings.RAG_SNIPPET_MIN_CHARS
    granted = sum(len(r["text"]) for r in rows if len(r["text"]) > floor)
    assert granted <= settings.RAG_SNIPPET_LICENCE_BUDGET_CHARS, (
        f"one answer showed {granted} characters of one licensed source above the "
        f"floor; the per-answer budget is "
        f"{settings.RAG_SNIPPET_LICENCE_BUDGET_CHARS}")
    # Measured 2026-09-07: [1000, 1000, 400, 320, 320, 320]. Three passages spend
    # the 2,400 exactly and the rest fall to the floor.
    assert sum(len(r["text"]) for r in rows) == 3360


def test_the_budget_is_per_licence_not_shared():
    """BODYE's allowance is not spent by quoting MosArt. Two licensors, two budgets."""
    from app import rag as rag_mod

    rows = ([_row("bodye-licensed-internal", 6000, cid=f"p{i}") for i in range(3)]
            + [_row("mosart-licensed-internal", 6000, cid=f"m{i}") for i in range(3)])
    rag_mod._allocate_snippets(rows)
    floor = settings.RAG_SNIPPET_MIN_CHARS

    # "> 0" would be satisfied by the floor alone, which every citation gets
    # regardless — so the question is whether the second licensor got any ALLOWANCE,
    # not whether its passages exist. With one shared budget the first three
    # passages spend all 2,400 and the MosArt three come back at exactly the floor.
    def granted(lic: str) -> int:
        return sum(len(r["text"]) for r in rows
                   if r["licence"] == lic and len(r["text"]) > floor)

    assert granted("bodye-licensed-internal") > 0
    assert granted("mosart-licensed-internal") > 0, (
        "every MosArt passage came back at the floor — BODYE's quotations spent "
        "MosArt's allowance, so the two licensors share one budget")


def test_no_citation_is_ever_cut_to_nothing():
    """The floor beats the budget, deliberately.

    A passage trimmed to zero is a citation the reader cannot check, and the
    platform's whole claim is that a number is traceable to the text it came from.
    An exhausted licence budget shortens a quote; it never removes it.

    THIS INVARIANT IS DEFENDED TWICE and that is not an accident: the budget grants
    at least the floor, and the truncation step below it clamps to the floor again.
    Neither single line can be removed to make this test red — which is exactly the
    property wanted for the one rule that keeps a citation checkable. The line that
    CAN be broken in isolation is pinned by the test below.
    """
    from app import rag as rag_mod

    rows = [_row("bodye-licensed-internal", 6000, cid=f"c{i}") for i in range(6)]
    rag_mod._allocate_snippets(rows)
    for r in rows:
        assert len(r["text"]) >= settings.RAG_SNIPPET_MIN_CHARS, (
            f"{r['chunk_id']} was cut to {len(r['text'])} characters — below the "
            "floor a reader needs to check the quote")


def test_the_licence_budget_itself_never_grants_less_than_the_floor():
    """The budget half of the double defence, on its own.

    Called directly, because end to end the truncation step would hide a zero
    grant behind its own clamp — and a rule defended only by the thing downstream
    of it is a rule that disappears the moment the two are separated.
    """
    from app import rag as rag_mod

    rows = [_row("bodye-licensed-internal", 6000, cid=f"c{i}") for i in range(6)]
    alloc = [1200] * len(rows)
    rag_mod._spend_licence_budget(rows, alloc, floor=320)
    assert min(alloc) >= 320, (
        f"the licence budget granted {min(alloc)} characters to a passage — below "
        "the floor, so a citation would arrive with no quote at all")
    assert sum(a for a in alloc if a > 320) <= settings.RAG_SNIPPET_LICENCE_BUDGET_CHARS


@pytest.mark.parametrize("licence", ["public", "passipedia-free", "internal"])
def test_an_unrestricted_passage_is_untouched_by_the_licence_rules(licence):
    """Rank-matched, because rank is the other thing that shortens a passage.

    Comparing three unrestricted rows against the licensed ceiling would fail on the
    third for a reason that has nothing to do with licensing: `_allocate_snippets`
    decays the budget geometrically, so rank 3 of 3 gets ~995 characters whatever its
    licence. Each row is given the same rank — first, and only — so the sole
    difference between the two calls is the label.
    """
    from app import rag as rag_mod

    free = [_row(licence, 6000)]
    licensed = [_row("bodye-licensed-internal", 6000)]
    rag_mod._allocate_snippets(free)
    rag_mod._allocate_snippets(licensed)

    assert len(free[0]["text"]) > len(licensed[0]["text"]), (
        f"{licence} carries no quoting restriction and was clamped like one")
    assert len(free[0]["text"]) > settings.RAG_SNIPPET_CHARS_LICENSED


def test_a_licence_label_nobody_declared_is_treated_as_unrestricted_on_purpose():
    """A guessed ceiling is a policy nobody chose.

    The safety net is `test_wiring_invariants.py::
    test_every_licence_label_the_corpus_carries_is_a_decision`, which fails when the
    corpus grows a label no policy names — so the permissive default is only ever
    reached for a label a human has already looked at.
    """
    from app import rag as rag_mod

    assert rag_mod._snippet_ceiling("some-new-source") == settings.RAG_SNIPPET_CHARS
    assert rag_mod._snippet_ceiling(None) == settings.RAG_SNIPPET_CHARS
    assert (rag_mod._snippet_ceiling("bodye-licensed-internal")
            == settings.RAG_SNIPPET_CHARS_LICENSED)


# ── the portable index (R2.4, 2026-09-07) ─────────────────────────────────────
#
# `data/knowledge/vectors.npz` replaced the on-disk Qdrant directory as the thing
# the image ships. The directory was 55 MB of tracked binary under an exclusive
# flock, and the lock is why this service could only ever run one worker: the
# private-copy mechanism, the reaper, the PID-keyed naming and four degradation
# states in this module are all answers to "two processes, one writer".
#
# The archive holds vectors and nothing else. Point `i` is line `i` of
# `chunks.jsonl`, which ships beside it — so the ONE hazard is a corpus that has
# moved on by a line, which would pair every vector with the wrong passage and keep
# working: plausible neighbours, plausible scores, citations pointing somewhere
# else. Refusing that is the whole reason the archive carries a digest.

def _write_npz(path, chunks_path, docs, *, model=None, chunks_sha=None,
               claimed_count=None):
    """Write a portable index for `docs`, using the real encoder."""
    import hashlib

    import numpy as np
    from fastembed import SparseTextEmbedding, TextEmbedding

    chunks_path.write_text(
        "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in docs),
        encoding="utf-8", newline="")

    dense = np.asarray(list(TextEmbedding(rag.MODEL).embed([d["text"] for d in docs])),
                       dtype=np.float32)
    sp = list(SparseTextEmbedding("Qdrant/bm25").embed([d["text"] for d in docs]))
    offsets = np.zeros(len(sp) + 1, dtype=np.int64)
    for i, s in enumerate(sp):
        offsets[i + 1] = offsets[i] + len(s.indices)
    meta = {
        "format": 1,
        "model": model or rag.MODEL,
        "sparse_model": "Qdrant/bm25",
        "dim": int(dense.shape[1]),
        "collection": rag.COLLECTION,
        "chunks": claimed_count if claimed_count is not None else len(docs),
        "chunks_sha256": chunks_sha or hashlib.sha256(
            chunks_path.read_bytes()).hexdigest(),
    }
    with path.open("wb") as fh:
        np.savez_compressed(
            fh, dense=dense,
            bm25_indices=np.concatenate([np.asarray(s.indices, dtype=np.uint32)
                                         for s in sp]),
            bm25_values=np.concatenate([np.asarray(s.values, dtype=np.float32)
                                        for s in sp]),
            bm25_offsets=offsets, meta=np.array(json.dumps(meta)))
    return meta


def _portable_docs():
    return [
        {"chunk_id": "c0", "doc_id": "d0", "title": "Heating limit", "source": "Test",
         "url": "u1", "section": "", "licence": "public",
         "text": "The Passive House heating demand limit is 15 kWh per m2 per year."},
        {"chunk_id": "c1", "doc_id": "d1", "title": "Overheating", "source": "Test",
         "url": "u2", "section": "", "licence": "public",
         "text": "Overheating frequency is the percentage of hours above 25 degrees."},
        {"chunk_id": "c2", "doc_id": "d2", "title": "Green roof", "source": "Test",
         "url": "u3", "section": "", "licence": "public",
         "text": "A green roof lowers the surface solar absorptivity of the building."},
    ]


@pytest.fixture
def portable(tmp_path, monkeypatch):
    """A knowledge directory holding a portable index and its corpus."""
    importlib.util.find_spec("fastembed") or pytest.skip("fastembed not installed")
    importlib.util.find_spec("qdrant_client") or pytest.skip("qdrant-client not installed")
    know = tmp_path / "knowledge"
    know.mkdir()
    _reset(monkeypatch, know / "vectors")
    rag._NPZ_REJECTED = None
    yield know
    rag._LOADED = None
    rag._NPZ_REJECTED = None


def test_the_portable_index_answers_without_a_lock(portable):
    _write_npz(portable / "vectors.npz", portable / "chunks.jsonl", _portable_docs())

    loaded = rag._load()
    assert loaded is not None, f"the archive was refused: {rag.npz_rejected()}"
    assert loaded["mode"] == "memory"
    assert rag.check_health()["store_mode"] == "memory"
    assert not (portable / "vectors").exists(), (
        "nothing was written to disk — no directory, so no lock and nothing to reap")

    hits = rag.search("What is the heating demand limit?", k=2)
    assert hits and hits[0]["chunk_id"] == "c0", [h["chunk_id"] for h in hits]
    assert hits[0]["licence"] == "public", "the payload did not come through"


def test_a_corpus_that_moved_on_by_one_line_is_refused_not_served(portable):
    """The failure this whole digest exists for.

    Mismatched vectors do not error. They return the NEIGHBOURING passage with a
    plausible score and a citation pointing somewhere else — on a platform whose
    entire claim is that a number is traceable to the text it came from.
    """
    docs = _portable_docs()
    _write_npz(portable / "vectors.npz", portable / "chunks.jsonl", docs)

    # One more passage arrives in the corpus. The vectors know nothing about it.
    with (portable / "chunks.jsonl").open("a", encoding="utf-8", newline="") as fh:
        fh.write(json.dumps({
            "chunk_id": "c3", "doc_id": "d3", "title": "New", "source": "Test",
            "url": "u4", "section": "", "licence": "public",
            "text": "A late arrival."}) + "\n")

    loaded = rag._load()
    assert loaded is None or loaded.get("mode") != "memory"
    reason = rag.npz_rejected()
    assert reason and "does not match the corpus" in reason, reason


def test_an_archive_built_by_another_encoder_is_refused(portable):
    """A different vector space, with no error anywhere to say so."""
    _write_npz(portable / "vectors.npz", portable / "chunks.jsonl", _portable_docs(),
               model="intfloat/multilingual-e5-small")
    rag._load()
    reason = rag.npz_rejected()
    assert reason and "different vector space" in reason, reason


def test_an_archive_whose_own_count_disagrees_is_refused(portable):
    _write_npz(portable / "vectors.npz", portable / "chunks.jsonl", _portable_docs(),
               claimed_count=99)
    rag._load()
    reason = rag.npz_rejected()
    assert reason and "the three must agree" in reason, reason


def test_a_refused_archive_falls_back_to_the_store_that_is_there(portable):
    """A bad archive is a reason to use the index that works, not to have none.

    And the refusal is REPORTED: a service quietly running on the slower
    single-writer path is the state an operator is most likely to be wrong about.
    """
    from fastembed import TextEmbedding
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, PointStruct, VectorParams

    docs = _portable_docs()
    _write_npz(portable / "vectors.npz", portable / "chunks.jsonl", docs,
               chunks_sha="0" * 64)

    store = portable / "vectors"
    store.mkdir()
    vecs = list(TextEmbedding(rag.MODEL).embed([d["text"] for d in docs]))
    client = QdrantClient(path=str(store))
    client.create_collection(
        rag.COLLECTION,
        vectors_config={"dense": VectorParams(size=len(vecs[0]),
                                              distance=Distance.COSINE)})
    client.upsert(rag.COLLECTION, [
        PointStruct(id=i, vector={"dense": v.tolist()}, payload=d)
        for i, (d, v) in enumerate(zip(docs, vecs))])
    client.close()

    loaded = rag._load()
    assert loaded is not None and loaded["mode"] == "disk", (
        "a refused archive left the service with no corpus at all")
    assert rag.npz_rejected(), "the refusal was not kept, so nothing can report it"
    assert "portable_index_rejected" in str(rag.check_health())


def test_no_archive_at_all_is_not_an_error(portable):
    """The developer case: a working tree with a Qdrant directory and no archive."""
    assert not (portable / "vectors.npz").exists()
    rag._load()
    assert rag.npz_rejected() is None, (
        "an absent archive was reported as a refusal — those are different facts")
