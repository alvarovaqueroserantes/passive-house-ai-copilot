"""Tests for the honest gold-anchored RAG eval harness (U-unit, 2026-08-18).

These tests never touch the real on-disk Qdrant store and never require the
backend stopped: the corpus-integrity checks read ``chunks.jsonl`` directly
(the same file ``embed_index.py`` embeds from), and the scoring-logic checks
exercise ``data/rag/eval.py``'s pure functions with synthetic passages —
matching the "in-memory, never fight the lock" pattern ``test_rag.py`` uses
for its own store-building tests.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from data.rag import eval as rag_eval  # noqa: E402
from data.rag.gold.gold_queries import GOLD, categories, known_misses, scored_queries  # noqa: E402

CHUNKS_PATH = REPO / "data" / "knowledge" / "chunks.jsonl"


def test_progress_and_timing_do_not_change_retrieval_scoring(monkeypatch, capsys):
    query = scored_queries()[0]
    hit = next(iter(query.gold_chunk_ids))
    monkeypatch.setattr(rag_eval.rag, "search", lambda q, k: [{"chunk_id": hit, "source": "fixture"}])
    monkeypatch.setattr(rag_eval, "_PER_QUESTION", [])
    hits, mrr, detail = rag_eval._eval_set([query], 6)
    assert (hits, mrr) == (1, 1.0)
    assert detail == [(query.query, "fixture", 1)]
    assert rag_eval._PER_QUESTION[0]["seconds"] >= 0
    output = capsys.readouterr().out
    assert "retrieval [1/1]" in output and "completed in" in output


# ── gold-set integrity: every claimed answer chunk must genuinely exist ───────

def _real_chunk_ids() -> set[str]:
    if not CHUNKS_PATH.exists():
        pytest.skip("chunks.jsonl not built — corpus integrity check needs the real corpus")
    ids = set()
    with CHUNKS_PATH.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                ids.add(json.loads(line)["chunk_id"])
    return ids


def test_every_scored_gold_chunk_id_exists_in_the_real_corpus():
    """A gold id that doesn't exist in chunks.jsonl would silently score every
    query against it as an unreachable target — this is the guard against a
    typo'd or stale chunk_id ever entering the gold set undetected."""
    real_ids = _real_chunk_ids()
    for g in scored_queries():
        assert g.gold_chunk_ids, f"scored query has no gold_chunk_ids: {g.query!r}"
        missing = g.gold_chunk_ids - real_ids
        assert not missing, f"gold chunk_id(s) not found in corpus for {g.query!r}: {missing}"


def test_known_miss_queries_carry_no_gold_ids():
    """A known_miss query asserts 'I read the corpus and found no answer' — it
    must not also carry a gold_chunk_ids set (that would be self-contradictory)."""
    for g in known_misses():
        assert g.gold_chunk_ids == frozenset(), (
            f"known_miss query {g.query!r} unexpectedly carries gold_chunk_ids"
        )


def test_gold_set_has_no_duplicate_queries():
    queries = [g.query for g in GOLD]
    assert len(queries) == len(set(queries)), "duplicate query text in the gold set"


def test_gold_set_covers_multiple_categories():
    """A single dominant category could mask a broken one elsewhere — the whole
    point of per-category reporting (see eval.py docstring)."""
    cats = categories()
    assert len(cats) >= 5, f"expected meaningful category spread, got {cats}"
    for cat in cats:
        cat_queries = [g for g in GOLD if g.category == cat]
        n = len(cat_queries)
        # A category that is entirely known-miss (e.g. MULTILINGUAL_NL — the
        # corpus has ~zero Dutch content) is allowed a single query: adding
        # more wouldn't measure anything, since there is no answer to find.
        min_n = 1 if all(g.known_miss for g in cat_queries) else 2
        assert n >= min_n, f"category {cat} has only {n} quer{'y' if n == 1 else 'ies'}"


def test_gold_set_includes_multilingual_and_hard_negative_categories():
    cats = set(categories())
    assert any(c.startswith("MULTILINGUAL") for c in cats)
    assert "HARD_NEGATIVE" in cats


# ── pure scoring-logic tests (no store, no network) ────────────────────────

def test_hit_true_when_gold_chunk_present():
    passages = [{"chunk_id": "a"}, {"chunk_id": "b"}]
    assert rag_eval._hit(passages, frozenset({"b"})) is True


def test_hit_false_when_gold_chunk_absent():
    passages = [{"chunk_id": "a"}, {"chunk_id": "c"}]
    assert rag_eval._hit(passages, frozenset({"b"})) is False


def test_hit_false_on_empty_gold_set():
    """An empty gold set (e.g. misconfigured known_miss) must never accidentally
    score as a hit — that would silently reward 'no correct answer exists'."""
    passages = [{"chunk_id": "a"}]
    assert rag_eval._hit(passages, frozenset()) is False


def test_rank_returns_first_matching_position_1_indexed():
    passages = [{"chunk_id": "a"}, {"chunk_id": "b"}, {"chunk_id": "c"}]
    assert rag_eval._rank(passages, frozenset({"c"})) == 3
    assert rag_eval._rank(passages, frozenset({"a"})) == 1


def test_rank_zero_on_miss():
    passages = [{"chunk_id": "a"}, {"chunk_id": "b"}]
    assert rag_eval._rank(passages, frozenset({"z"})) == 0


def test_wilson_ci_widens_for_small_n():
    """The whole point of adding a CI: recall from 2 queries should carry a much
    wider interval than the same proportion from 30 queries."""
    lo_small, hi_small = rag_eval._wilson_ci(1, 2)
    lo_large, hi_large = rag_eval._wilson_ci(15, 30)
    assert (hi_small - lo_small) > (hi_large - lo_large)


def test_wilson_ci_bounds_are_valid_probabilities():
    for hits, n in [(0, 5), (5, 5), (3, 7), (0, 0)]:
        lo, hi = rag_eval._wilson_ci(hits, n)
        assert 0.0 <= lo <= hi <= 1.0


def test_random_baseline_zero_on_empty_corpus():
    recall, mrr = rag_eval._random_baseline(scored_queries()[:2], [], k=6)
    assert (recall, mrr) == (0.0, 0.0)


def test_random_baseline_deterministic_for_fixed_seed():
    rows = [{"chunk_id": f"c{i}"} for i in range(50)]
    queries = scored_queries()[:3]
    r1 = rag_eval._random_baseline(queries, rows, k=6, trials=5, seed=1)
    r2 = rag_eval._random_baseline(queries, rows, k=6, trials=5, seed=1)
    assert r1 == r2


# ── store-resolution guard (never requires the backend stopped) ────────────

def test_open_store_reports_missing_when_no_index_built(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_eval, "VECTORS_PATH", tmp_path / "does-not-exist")
    used_copy, note = rag_eval._open_store()
    assert used_copy is False
    assert "no store" in note


# ── a LOCAL source that produces nothing is a failure (R2.2, 2026-09-07) ──────
#
# `ingest_all` already refused to rebuild when a LOCAL module RAISED. It did not
# refuse when one ran cleanly over an empty directory and returned zero documents —
# which is the state every clone of this repository is in, because
# `data/knowledge/raw/` is gitignored and roughly 1.5 GB. In that state most local
# modules find no input, return 0, report `ok`, and the pipeline rebuilds a corpus of
# a few hundred chunks over the 5,700 that were there. Exit code 0.

def _ingest_all():
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    from data.rag import ingest_all
    return ingest_all


def test_a_local_source_that_returns_nothing_stops_the_rebuild(monkeypatch):
    """Zero documents from a source whose input is in this checkout is "the input
    is gone", not "nothing to do", and the two must not read alike."""
    ingest_all = _ingest_all()

    class _Empty:
        @staticmethod
        def run():
            return []          # ran fine, found nothing

    monkeypatch.setattr(ingest_all, "_MODULES",
                        [("data.rag.fake_local", "Fake local source", False)])
    monkeypatch.setitem(sys.modules, "data.rag.fake_local", _Empty)

    out = ingest_all.run()
    assert out.get("refused") is True, (
        "the pipeline rebuilt the corpus from a local source that produced nothing")
    assert out["total_chunks"] == 0
    statuses = {r["source"]: r["status"] for r in out["sources"]}
    assert statuses["Fake local source"] == "produced_nothing", statuses


def test_a_network_source_that_returns_nothing_is_still_allowed(monkeypatch):
    """An offline build is legitimate, and the previous material for that source stands.

    The distinction is the whole point: a NETWORK acquirer failing means no egress; a
    LOCAL one failing means a path in this repository went stale.
    """
    ingest_all = _ingest_all()

    class _Empty:
        @staticmethod
        def run():
            return []

    monkeypatch.setattr(ingest_all, "_MODULES",
                        [("data.rag.fake_net", "Fake network source", True)])
    monkeypatch.setitem(sys.modules, "data.rag.fake_net", _Empty)
    monkeypatch.setattr(ingest_all, "_run_build_corpus", lambda: 0)
    monkeypatch.setattr(ingest_all, "_run_embed_index", lambda: 0)

    out = ingest_all.run()
    assert not out.get("refused"), (
        "an offline build was refused — a network acquirer returning nothing is a "
        "legitimate build, not a broken path")


def test_the_zero_is_expected_list_is_empty_or_explained():
    """An exemption without a reason is an exemption nobody can review.

    Read out of the source rather than imported, because the list is a local inside
    `run()` — deliberately, so it sits beside the rule it exempts things from.
    """
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "data" / "rag"
           / "ingest_all.py").read_text(encoding="utf-8")
    tree = _ast.parse(src)
    found = None
    for node in _ast.walk(tree):
        if (isinstance(node, _ast.AnnAssign) and isinstance(node.target, _ast.Name)
                and node.target.id == "ZERO_IS_EXPECTED"):
            found = node.value
    assert found is not None, "ZERO_IS_EXPECTED is gone — the zero gate has no escape hatch"
    assert isinstance(found, _ast.Dict)
    for key, value in zip(found.keys, found.values):
        assert isinstance(value, _ast.Constant) and str(value.value).strip(), (
            f"{getattr(key, 'value', key)} is exempted from the zero gate with no reason")


# ── a rebuild may not quietly halve the corpus (2026-09-07) ───────────────────
#
# `build_corpus.run()` reads `normalized/`, which is produced from `raw/` — 1.5 GB of
# licensed PDFs and scrapes that are gitignored and in no clone. In a checkout without
# them it rewrites the tracked `chunks.jsonl` from whatever happens to be lying in
# `normalized/`, and that is not a hypothetical: on 2026-09-07 a `normalized/` holding
# one file (the repository's own documents, left there by `acquire_repo_docs` during an
# unrelated repair) turned a 5,740-chunk corpus into 220. Exit code 0, no message.
#
# The material it replaced cannot be regenerated from this repository at all. The only
# reason it came back is that `chunks.jsonl` is tracked and the loss was noticed within
# the hour — which is luck, not a control.

def test_a_rebuild_that_would_halve_the_corpus_refuses(tmp_path, monkeypatch):
    from data.rag import build_corpus, common

    normalized = tmp_path / "normalized"
    normalized.mkdir()
    chunks = tmp_path / "chunks.jsonl"
    monkeypatch.setattr(common, "NORMALIZED", normalized)
    monkeypatch.setattr(common, "CHUNKS", chunks)
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")
    monkeypatch.delenv(build_corpus.ALLOW_SHRINK_ENV, raising=False)

    # A corpus of 200 chunks, and a `normalized/` that can only produce a handful.
    chunks.write_text("".join(
        json.dumps({"chunk_id": f"c{i}", "doc_id": "d", "title": "", "source": "big",
                    "url": "", "section": "", "licence": "public", "text": "x"}) + "\n"
        for i in range(200)), encoding="utf-8", newline="")
    (normalized / "small.jsonl").write_text(json.dumps({
        "doc_id": "test:small", "title": "Small", "source": "small", "url": "",
        "licence": "public", "text": "One short paragraph of reference text."}) + "\n",
        encoding="utf-8", newline="")

    before = chunks.read_bytes()
    with pytest.raises(SystemExit) as exc:
        build_corpus.run()
    assert "REFUSING to replace 200 chunks" in str(exc.value)
    assert "rebuild_source.py" in str(exc.value), (
        "the refusal must name the tool that repairs one source in place, or the "
        "next person reaches for the escape hatch")
    assert chunks.read_bytes() == before, "the corpus was written anyway"


def test_the_escape_hatch_works_and_says_so(tmp_path, monkeypatch, capsys):
    """An intended shrink stays possible — as a typed decision, not a deleted guard."""
    from data.rag import build_corpus, common

    normalized = tmp_path / "normalized"
    normalized.mkdir()
    chunks = tmp_path / "chunks.jsonl"
    monkeypatch.setattr(common, "NORMALIZED", normalized)
    monkeypatch.setattr(common, "CHUNKS", chunks)
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")
    monkeypatch.setenv(build_corpus.ALLOW_SHRINK_ENV, "1")

    chunks.write_text("".join(
        json.dumps({"chunk_id": f"c{i}", "doc_id": "d", "title": "", "source": "big",
                    "url": "", "section": "", "licence": "public", "text": "x"}) + "\n"
        for i in range(200)), encoding="utf-8", newline="")
    (normalized / "small.jsonl").write_text(json.dumps({
        "doc_id": "test:small", "title": "Small", "source": "small", "url": "",
        "licence": "public", "text": "One short paragraph of reference text."}) + "\n",
        encoding="utf-8", newline="")

    n = build_corpus.run()
    assert n < 200
    assert build_corpus.ALLOW_SHRINK_ENV in capsys.readouterr().err, (
        "the guard was bypassed without saying so anywhere")


def test_a_rebuild_that_grows_the_corpus_is_not_blocked(tmp_path, monkeypatch):
    """The guard is about LOSS. A source that produces more chunks is normal work."""
    from data.rag import build_corpus, common

    normalized = tmp_path / "normalized"
    normalized.mkdir()
    chunks = tmp_path / "chunks.jsonl"
    monkeypatch.setattr(common, "NORMALIZED", normalized)
    monkeypatch.setattr(common, "CHUNKS", chunks)
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")
    monkeypatch.delenv(build_corpus.ALLOW_SHRINK_ENV, raising=False)

    chunks.write_text(json.dumps({
        "chunk_id": "c0", "doc_id": "d", "title": "", "source": "small", "url": "",
        "section": "", "licence": "public", "text": "x"}) + "\n",
        encoding="utf-8", newline="")
    (normalized / "big.jsonl").write_text("".join(
        json.dumps({"doc_id": f"test:d{i}", "title": "T", "source": "big", "url": "",
                    "licence": "public",
                    # DISTINCT per document: `_dedupe_exact` keeps one copy of
                    # byte-identical docs, so five clones make one chunk and this
                    # test would measure deduplication instead of the guard.
                    "text": f"Paragraph {i} about Passive House. " * 60}) + "\n"
        for i in range(5)), encoding="utf-8", newline="")

    assert build_corpus.run() > 1


def test_the_corpus_is_written_with_the_line_endings_git_stores(tmp_path, monkeypatch):
    """`chunks.jsonl` is tracked, so text mode on Windows makes every rebuild a
    whole-file diff with the real change buried in it."""
    from data.rag import build_corpus, common

    normalized = tmp_path / "normalized"
    normalized.mkdir()
    chunks = tmp_path / "chunks.jsonl"
    monkeypatch.setattr(common, "NORMALIZED", normalized)
    monkeypatch.setattr(common, "CHUNKS", chunks)
    monkeypatch.setattr(common, "RAW", tmp_path / "raw")
    monkeypatch.setattr(common, "VECTORS", tmp_path / "vectors")
    (normalized / "d.jsonl").write_text(json.dumps({
        "doc_id": "test:d", "title": "T", "source": "s", "url": "", "licence": "public",
        "text": "Reference paragraph about Passive House. " * 40}) + "\n",
        encoding="utf-8", newline="")

    build_corpus.run()
    assert b"\r\n" not in chunks.read_bytes(), (
        "the corpus was written with CRLF; git stores LF, so every rebuild on a "
        "developer machine would rewrite all 5,700 lines")


# ── a read-only checkout must not fail the evaluation (2026-09-08) ────────────
#
# The canonical gate mounts the working tree read-only (`infra/gate.compose.yml`:
# `..:/repo:ro`). `eval.run()` writes the per-question rank vector at the end, and
# on 2026-09-08 that raised `OSError: [Errno 30] Read-only file system` inside the
# module-scoped fixture of `test_retrieval_gate.py` — taking NINE of its ten tests
# down as setup errors after a 109-query evaluation that had run perfectly.
#
# The record is a BY-PRODUCT. The measurement is what `run()` returns, and the frozen
# vector the gate compares against is READ from the repository. Only refreshing it
# needs a writable tree, and a run that cannot refresh it has still measured.

def test_the_per_question_record_is_written_best_effort(tmp_path, monkeypatch):
    """A write failure is reported and survived, never raised."""
    from data.rag import eval as rag_eval

    unwritable = tmp_path / "nope" / "retrieval_hits.json"   # parent does not exist
    monkeypatch.setattr(rag_eval, "HITS_PATH", unwritable)
    monkeypatch.setattr(rag_eval, "_PER_QUESTION",
                        [{"category": "C", "query": "q", "rank": 1, "hit": True,
                          "top_source": "s"}])

    out = rag_eval._write_hits({"_combined": {"recall": 0.79, "mrr": 0.65, "n": 109}},
                               k=6, reranked=True)
    assert out is None, "a failed write must report itself through the return value"
    assert not unwritable.exists()


def test_a_successful_write_still_reports_the_path(tmp_path, monkeypatch):
    """The other half, so the guard above cannot be satisfied by never writing."""
    import json as _json

    from data.rag import eval as rag_eval

    target = tmp_path / "retrieval_hits.json"
    monkeypatch.setattr(rag_eval, "HITS_PATH", target)
    monkeypatch.setattr(rag_eval, "_PER_QUESTION",
                        [{"category": "CERT", "query": "q1", "rank": 2, "hit": True,
                          "top_source": "s"},
                         {"category": "CERT", "query": "q2", "rank": 0, "hit": False,
                          "top_source": "s"}])

    out = rag_eval._write_hits({"_combined": {"recall": 0.5, "mrr": 0.25, "n": 2}},
                               k=6, reranked=True)
    assert out == target
    doc = _json.loads(target.read_text(encoding="utf-8"))
    assert doc["ranks"] == {"q1": 2, "q2": 0}
    assert doc["categories"] == {"q1": "CERT", "q2": "CERT"}
    assert doc["reranked"] is True and doc["k"] == 6
    assert b"\r\n" not in target.read_bytes(), (
        "the record is tracked; text mode on Windows would make every refresh a "
        "whole-file line-ending diff")


def test_the_evaluation_does_not_depend_on_being_able_to_write():
    """Asserted against the parsed source, because the container proved that reading
    the intent off a comment is not the same as the call being guarded.

    `run()` must call `_write_hits` in a position where a raise cannot escape — which
    here means `_write_hits` itself swallows OSError. Checked by finding the handler
    rather than by trusting the prose around it.
    """
    import ast as _ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "data" / "rag"
           / "eval.py").read_text(encoding="utf-8")
    fn = next(n for n in _ast.walk(_ast.parse(src))
              if isinstance(n, _ast.FunctionDef) and n.name == "_write_hits")
    handlers = [h for node in _ast.walk(fn) if isinstance(node, _ast.Try)
                for h in node.handlers]
    caught = {getattr(h.type, "id", None) for h in handlers}
    assert "OSError" in caught, (
        "_write_hits no longer catches OSError — a read-only checkout would take "
        "every test in test_retrieval_gate.py down as a setup error again")


# ── the three paths an experiment redirects, and the one that was missed ──────

def test_every_path_the_harness_touches_follows_the_knowledge_dir():
    """`PLATFORM_KNOWLEDGE_DIR` exists so an experiment can build and score a SECOND
    corpus without destroying the live one. Two of the three paths honoured it.

    `HITS_PATH` was still hardcoded to `data/knowledge/retrieval_hits.json`, and
    `run()` writes that file unconditionally — so an experiment pointed at a side
    corpus wrote ITS per-question ranks over the frozen vector of the live one,
    overwriting the baseline in the act of measuring against it, with nothing to
    say so. Found 2026-09-12 while setting up X7.5, before running it.

    Runs in a SUBPROCESS with the override actually set, because the first
    version of this test could not fail: with `PLATFORM_KNOWLEDGE_DIR` unset — which
    is how the suite runs — `common.KNOWLEDGE` is `data/knowledge` and the
    hardcoded path was `data/knowledge/retrieval_hits.json`. The two were equal,
    so restoring the defect left the test green. A path that is configurable can
    only be tested with the configuration applied, and module constants are
    computed at import, so it takes a fresh interpreter. (Not `importlib.reload`:
    reloading `app.settings` in a test took 25 failures and 220 errors with it
    earlier in this work.)
    """
    import json
    import os
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as side:
        env = {**os.environ, "PLATFORM_KNOWLEDGE_DIR": side}
        out = subprocess.run(
            [sys.executable, "-c",
             "import sys, json;"
             f"sys.path.insert(0, {str(REPO)!r});"
             f"sys.path.insert(0, {str(REPO / 'ai-svc')!r});"
             "from data.rag import eval as e, common;"
             "print(json.dumps({'knowledge': str(common.KNOWLEDGE),"
             " 'CHUNKS_PATH': str(e.CHUNKS_PATH),"
             " 'VECTORS_PATH': str(e.VECTORS_PATH),"
             " 'HITS_PATH': str(e.HITS_PATH)}))"],
            env=env, capture_output=True, text=True, timeout=180)
        assert out.returncode == 0, out.stderr[-800:]
        paths = json.loads(out.stdout.strip().splitlines()[-1])

    knowledge = Path(paths.pop("knowledge")).resolve()
    assert knowledge == Path(side).resolve() or str(side) in str(knowledge), (
        f"the override did not take: KNOWLEDGE is {knowledge}")
    for name, raw in paths.items():
        path = Path(raw).resolve()
        assert path.parent == knowledge or knowledge in path.parents, (
            f"{name} is {path}, outside the configured knowledge directory "
            f"{knowledge} — an experiment would read or write the live corpus")


def test_eval_output_override_can_keep_gpu_runs_out_of_the_frozen_vector(tmp_path):
    """A local GPU run can report its own ranks without changing the CPU baseline."""
    import json
    import os
    import subprocess

    output = tmp_path / "gpu-retrieval-hits.json"
    env = {**os.environ, "PLATFORM_RAG_EVAL_OUTPUT": str(output)}
    probe = (
        "import sys, json;"
        f"sys.path.insert(0, {str(REPO)!r});"
        f"sys.path.insert(0, {str(REPO / 'ai-svc')!r});"
        "from data.rag import eval as e;"
        "print(json.dumps({'path': str(e.HITS_PATH)}))"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], env=env, cwd=str(REPO),
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    configured = Path(json.loads(result.stdout.strip().splitlines()[-1])["path"])
    assert configured == output
    assert not (REPO / "data" / "knowledge" / "retrieval_hits.json").resolve() == configured.resolve()


def test_the_hits_writer_is_reached_by_run_and_so_cannot_be_left_hardcoded():
    """The reason the above matters: the write is not opt-in.

    If `run()` ever stops calling `_write_hits`, the test above becomes a
    statement about an unused constant, and this one says so.
    """
    import inspect

    src = inspect.getsource(rag_eval.run)
    assert "_write_hits(" in src, (
        "run() no longer writes the per-question record; the HITS_PATH "
        "invariant above is now about a constant nothing uses")
