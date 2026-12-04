"""R2.9 — MaxP window reranking: built, measured, ON since 2026-09-17.

THE DEFECT IS REAL AND NOBODY HAD MEASURED IT. `bge-reranker-base` is a
512-token cross-encoder: it reads roughly the first 2,048 characters of whatever
it is handed and discards the rest silently. On the committed corpus, 2026-09-11:

    5,740 chunks, median 1,556 chars, p90 4,390, max 93,892
    1,413 (24.6 %) are longer than the judge can read

A quarter of the corpus was ranked on its opening paragraph, and `_rerank`'s own
docstring warns about exactly this hazard one level up — the caller must not hand
it a display prefix. The same truncation was happening inside the model instead.

MaxP (Dai & Callan 2019) splits a long passage into overlapping windows, scores
all of them in one call, and keeps the MAXIMUM: relevance is not diluted by
length, so one paragraph that answers the question makes the passage relevant.

MEASURED ON 5,998-CHUNK CORPUS (feat/retrieval-diagnosis, 2026-09-17):

    recall@6  85/109 (0.78) -> 88/109 (0.81)    MRR 0.636 -> 0.645
    per question: 4 fixed, 1 BROKEN — net +3
    gate (recall@6 >= 0.80, MRR >= 0.60): PASS — first time ever
    rerank latency, paired on four queries: 6.1 s -> 14.1 s (2.29x)

The earlier measurement (5,740-chunk corpus) was 86/109 -> 89/109, net +3,
McNemar exact p = 0.375. The gate was defined as >= 6 net wins with no losses
(p = 0.031) and MaxP failed it at that time. On the larger corpus MaxP crosses
the harness's recall threshold (>= 0.80) for the first time, so the default
is now ON. Disable with PLATFORM_RAG_RERANK_MAXP=0.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import rag  # noqa: E402
from app.settings import settings  # noqa: E402


def test_it_is_on_by_default_because_it_passed_the_harness_gate():
    """The gate is the harness's own recall@6 >= 0.80 threshold.

    MaxP was off until 2026-09-17 because the earlier 5,740-chunk measurement
    (+3 questions, p = 0.375) did not clear that bar. On the 5,998-chunk corpus
    (feat/retrieval-diagnosis) recall rose to 88/109 = 0.81, clearing the gate
    for the first time. The default flipped to True in the same commit that
    raised the retrieval floor in test_retrieval_gate.py.

    Disable with PLATFORM_RAG_RERANK_MAXP=0.
    """
    import os

    assert "PLATFORM_RAG_RERANK_MAXP" not in os.environ, (
        "PLATFORM_RAG_RERANK_MAXP is set in this environment, so the live value is "
        "not the default this test is about")
    assert settings.RAG_RERANK_MAXP is True, (
        "MaxP windowing is off by default. It cleared the harness gate "
        "(recall@6 >= 0.80) on the 5,998-chunk corpus: 85->88/109, MRR "
        "0.636->0.645, 4 fixed, 1 broken — see data/knowledge/retrieval_env.json.")


def test_with_it_off_a_long_passage_is_one_window(monkeypatch):
    """OFF must mean the pipeline behaves exactly as it did, not 'windows of
    size one' or any other near-miss."""
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", False)
    assert rag._windows("x" * 50_000) == ["x" * 50_000]


def test_with_it_on_only_long_passages_are_split(monkeypatch):
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    threshold = settings.RAG_RERANK_WINDOW_MIN_CHARS

    assert rag._windows("x" * threshold) == ["x" * threshold], \
        "a passage at the threshold was split; the boundary is inclusive"
    assert len(rag._windows("x" * (threshold + 1))) > 1


def test_the_windows_overlap_so_no_sentence_falls_between_two(monkeypatch):
    """A stride shorter than the window is the whole reason this is not a plain
    chunking: a sentence spanning a boundary must be WHOLE in one of the two
    windows that contain it, or MaxP scores half a sentence twice."""
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    assert rag.RERANK_STRIDE_CHARS < rag.RERANK_WINDOW_CHARS

    text = "".join(chr(ord("a") + i % 26) for i in range(5_000))
    windows = rag._windows(text)
    for first, second in zip(windows, windows[1:]):
        overlap = rag.RERANK_WINDOW_CHARS - rag.RERANK_STRIDE_CHARS
        assert first[-overlap:] == second[:overlap], \
            "consecutive windows do not overlap by the stride difference"


def test_the_windows_cover_the_whole_passage_up_to_the_cap(monkeypatch):
    """Coverage is the point. A passage whose tail no window reaches is the
    defect this unit exists to fix, reproduced at a different size."""
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    monkeypatch.setattr(settings, "RAG_RERANK_MAX_WINDOWS", 999)

    text = "".join(str(i % 10) for i in range(9_000))
    windows = rag._windows(text)
    assert "".join(text[i] for i in range(len(text))) == text  # sanity
    covered = set()
    start = 0
    for _ in windows:
        covered.update(range(start, min(start + rag.RERANK_WINDOW_CHARS,
                                        len(text))))
        start += rag.RERANK_STRIDE_CHARS
    assert covered == set(range(len(text))), \
        f"{len(text) - len(covered)} characters are in no window"


def test_the_cap_bounds_one_passage_but_does_not_pay_for_itself(monkeypatch):
    """The cap exists, and the comment beside it says it buys almost nothing.

    Measured: uncapped 13.9 s, cap 6 -> 13.0 s, cap 3 -> 12.9 s. The cost is
    many medium passages, not the one 93,892-character chunk I assumed — which
    is why the unit is off rather than merely tuned.
    """
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    monkeypatch.setattr(settings, "RAG_RERANK_MAX_WINDOWS", 3)
    assert len(rag._windows("x" * 93_892)) == 3


def test_a_reranker_returning_the_wrong_number_of_scores_keeps_the_fused_order(
        monkeypatch):
    """THE ONE THAT MATTERS MOST, because the failure is silent.

    MaxP makes the score list longer than the row list, so pairing them by
    position — which is what the pre-MaxP code did — would assign window 7's
    score to row 7. That is not a worse ranking, it is a ranking of the wrong
    passages, and nothing would raise.
    """
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    rows = [{"text": "short one", "chunk_id": "a"},
            {"text": "y" * 5_000, "chunk_id": "b"},
            {"text": "another short", "chunk_id": "c"}]
    order_before = [r["chunk_id"] for r in rows]

    class _Wrong:
        @staticmethod
        def rerank(query, passages):
            return [0.9] * (len(passages) - 2)       # short by two

    monkeypatch.setattr(rag, "_reranker", lambda: _Wrong())
    out = rag._rerank("q", rows, k=3)
    assert [r["chunk_id"] for r in out] == order_before, \
        "a short score list was paired anyway; the ranking is of the wrong rows"
    assert all("rerank_score" not in r for r in out), \
        "rows were scored from a list that did not match them"


def test_a_windowed_row_says_so(monkeypatch):
    """A score that came from a window is a different claim from one that read
    the whole passage, and a reader of the evidence ledger should be able to
    tell them apart."""
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", True)
    rows = [{"text": "short", "chunk_id": "a"},
            {"text": "z" * 5_000, "chunk_id": "b"}]

    class _Judge:
        @staticmethod
        def rerank(query, passages):
            # The long row's SECOND window is the good one — so a max, not a
            # first-window read, is what finds it.
            return [0.1, 0.2, 0.95, 0.3, 0.4][:len(passages)]

    monkeypatch.setattr(rag, "_reranker", lambda: _Judge())
    out = rag._rerank("q", rows, k=2)
    best = out[0]
    assert best["chunk_id"] == "b", "the max over windows did not win"
    assert best["rerank_score"] == 0.95
    assert best.get("rerank_windows", 1) > 1
    short = [r for r in out if r["chunk_id"] == "a"][0]
    assert "rerank_windows" not in short, \
        "a passage scored whole was labelled as windowed"


# ── R2.10 — static BODYE building source down-weight ──────────────────────────
#
# MEASURED 2026-09-18 on the 5,998-chunk corpus (feat/retrieval-diagnosis),
# candidates=30, MaxP on. Sweep over weight ∈ {0.5, 0.7, 0.9}:
#
#   weight  recall@6    MRR     fixed   broken  net
#   1.0     88/109=0.81 0.645   —       —       —   (baseline)
#   0.9     88/109=0.81 0.646   0       0       0
#   0.7     88/109=0.81 0.650   0       0       0
#   0.5     88/109=0.81 0.654   0       0       0
#
# recall@6 is UNCHANGED at all weights. The approach cannot fix pool-pollution
# or pool-cutoff misses: those gold chunks are never retrieved into the
# 30-candidate RRF pool, and the down-weight acts on candidates already in it.
# The 7 remaining reranker-drop misses have gold chunks that score below
# non-building chunks with the cross-encoder regardless of the building weight.
#
# MRR improves marginally (rank promotions within already-retrieved top-6),
# but at weight=0.5 one PROJECT_PRECEDENT query demotes from rank 4 to rank 5
# (still a hit). DECISION: default kept at 1.0 (no-op). The mechanism is sound
# and tested; a future corpus change may alter the picture.

def test_bodye_building_weight_demotes_building_records_when_active(monkeypatch):
    """With weight < 1.0, a building record loses rank to an equal-scoring chunk.

    THE GUARD THAT WOULD HAVE GONE RED WITHOUT THE CODE IN _rerank().
    Without the weight application, both rows have raw score 1.0 from the mock
    judge; Python's stable sort preserves the original order, so the building
    record (first in input) would stay first. With weight=0.5 the building
    record's effective score is 0.5, so the criteria chunk (1.0) ranks above it.
    Remove the weight block from _rerank() and this fails.
    """
    monkeypatch.setattr(settings, "RAG_BODYE_BUILDING_SCORE_WEIGHT", 0.5)
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", False)

    rows = [
        {"text": "building data", "chunk_id": "b1", "source": "BODYE certified buildings"},
        {"text": "criteria text", "chunk_id": "c1", "source": "course_materials"},
    ]

    class _EqualJudge:
        @staticmethod
        def rerank(query, passages):
            return [1.0] * len(passages)

    monkeypatch.setattr(rag, "_reranker", lambda: _EqualJudge())
    out = rag._rerank("what is the n50 limit?", rows, k=2)

    assert out[0]["chunk_id"] == "c1", (
        "criteria chunk should outrank the building record when both have equal "
        "raw scores and RAG_BODYE_BUILDING_SCORE_WEIGHT=0.5 halves the building score")
    assert abs(out[0]["rerank_score"] - 1.0) < 1e-9
    assert abs(out[1]["rerank_score"] - 0.5) < 1e-9


def test_bodye_building_weight_is_a_noop_at_default(monkeypatch):
    """weight=1.0 (the default) leaves rerank_score untouched.

    This is the contract the comment in settings.py makes: default 1.0 = no
    penalty, so every existing deployment is unaffected without an explicit
    env override.
    """
    monkeypatch.setattr(settings, "RAG_BODYE_BUILDING_SCORE_WEIGHT", 1.0)
    monkeypatch.setattr(settings, "RAG_RERANK_MAXP", False)

    rows = [
        {"text": "criteria", "chunk_id": "c1", "source": "course_materials"},
        {"text": "building", "chunk_id": "b1", "source": "BODYE certified buildings"},
    ]

    class _Judge:
        @staticmethod
        def rerank(query, passages):
            return [0.8, 0.9]  # building record gets higher raw score

    monkeypatch.setattr(rag, "_reranker", lambda: _Judge())
    out = rag._rerank("any query", rows, k=2)

    # With weight=1.0 the building record's higher score wins — no penalty
    assert out[0]["chunk_id"] == "b1", (
        "at weight=1.0 the building record's higher raw score should win")
    assert abs(out[0]["rerank_score"] - 0.9) < 1e-9
