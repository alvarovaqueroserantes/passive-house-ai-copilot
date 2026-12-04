"""The retrieval gate, enforced — because until now nothing asserted a score.

`data/rag/eval.py` prints `gate (recall@6>=0.8, MRR>=0.6): PASS|FAIL` and
`CLAUDE.md` names it a quality gate. **Zero tests asserted a retrieval score**, so
the threshold was a sentence rather than a gate: an index that silently lost half
its chunks, a corpus rebuild that inverted a scoring change, an encoder swapped
for one that does not match the index — none of it would have failed anything.

HISTORICAL FLOOR DECISION (2026-09-01); THE CURRENT RERANKED FLOOR IS 88/109.

Measured 2026-09-01 on the committed index: **recall@6 = 0.79 (86/109), MRR =
0.648**. The harness's own gate wants 0.80 and therefore FAILS, by one question,
which the then-current `data/knowledge/retrieval_env.json` recorded in `corpus_notes`.

Asserting 0.80 here would ship a red suite. Lowering the harness's printed gate to
0.79 would be moving the goalposts to meet the ball. So this does neither: it
asserts the FLOOR that is real today, and the aspiration stays where it is, in the
harness, printed on every run.

**That distinction is the whole design.** A floor catches a regression, which is
what nothing was catching. A target says where the corpus should get to, and it is
not this test's job to pretend it is already there.

WHY 0.80 WAS NOT MET IN THAT RUN, DIAGNOSED RATHER THAN TUNED AROUND. Five of the six
`CERTIFICATION_CRITERIA` and `MULTILINGUAL_DE` misses were traced to the retrieval
pool, not to ranking:

* `"Que valor n50 de hermeticidad exige el estandar Passivhaus?"` — the first-stage
  pool is **150 of 150 BODYE building records**, and the criterion chunk is not in it
  at any depth. `"Wie hoch ist der Grenzwert fuer den Heizwaermebedarf…"` — 116 of
  150, gold absent. **No reranking can reach a chunk the retriever never returns.**
* The cause is structural: 1,606 of 5,998 current chunks (27%) are certified-building
  records, each of which *has* an n50 and a heating demand, and a query asking what
  the standard *requires* embeds close to all of them. This is the two-brain
  confusion — a building's measured value is not the standard's limit — living
  inside the corpus rather than in the answer.
* It is worse across languages because `bge-small-en-v1.5` is an English encoder
  and the criteria text is English, while a building record's place names and
  standardised phrasing are closer to language-neutral. A corpus grep finds 103
  chunks carrying German criteria vocabulary and none of them states the criterion.

A per-source cap on the pool was measured and REJECTED as the fix: it rescues one
of the five misses, and only at an aggressive cap (2 building records) that would
distort every query legitimately about built projects.

**The real repair is a multilingual encoder and a re-index**, which is a deliberate
decision with a recorded cost — the portable vector archive is about 10 MB and a
re-index still writes new binary blobs into git history under the
no-force-push rule. It is not something to slip into a test file.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
#: EITHER artefact is a corpus this gate can evaluate. `vectors.npz` is what the
#: image ships since R2.4; the Qdrant directory survives in a developer's tree and
#: is what `rag._open_store` falls back to. Requiring the directory alone would
#: skip this gate on exactly the checkout production is built from.
VECTORS = REPO / "data" / "knowledge" / "vectors"
VECTORS_NPZ = REPO / "data" / "knowledge" / "vectors.npz"

#: The floor, measured on the committed index, both halves. A REGRESSION test:
#: these are what retrieval does today, not what it should eventually do.
#:
#: WRITTEN AS THE FRACTION IT IS, and the first version was not. It said `0.79` —
#: the figure the harness PRINTS — and failed on its first run, because the harness
#: prints two decimals and the measurement is 86/109 = 0.78899…, which is below
#: 0.79. A displayed number is rounded; a floor has to be the measurement, or the
#: gate fails on the very run it was written from.
#:
#: AND THERE ARE TWO FLOORS, BECAUSE THERE ARE TWO CONFIGURATIONS. The second
#: version of this file had one — the reranked figure, measured on the developer's
#: machine — and it failed in the container, which is the environment that
#: actually runs the gate. Pinning a floor to one machine without checking the one
#: that enforces it is the same mistake as reading a rounded number off a report.
#:
#: The reranker earns 11 of 109 questions (86 against 75) and costs 1.04 GB, and a
#: run without it is not a regression — it is a different measurement, and saying
#: so is the point. `reranked` comes back from the harness as a FACT observed after
#: the run, so the gate compares like with like instead of averaging two
#: populations into one threshold that catches neither.
#:
#: LOWERED FROM 86/109 TO 85/109 ON 2026-09-13, DELIBERATELY, AND THIS IS THE
#: RECORD OF WHY. A floor that moves without an entry here is a guard someone
#: weakened, and this repository has found four of those.
#:
#: What moved it: splicing the redacted extract of the certification project
#: into the corpus (5,740 -> 5,998 chunks). Paired against the previous frozen
#: vector, 108 of 109 questions came back identical, none improved, and ONE was
#: lost — MULTILINGUAL_OTHER, in Korean, on the first Passive House public
#: building in Suncheon, whose gold chunk went from rank 1 to outside the top-12.
#: Only 2 of the new top-6 were extract chunks; the rest were sources already
#: present, so this is corpus-wide BM25 re-weighting (258 more documents shift
#: every term's IDF), to which a query of rare Korean tokens is the most fragile.
#:
#: Why it was accepted rather than refused: the extract is not a generic magnet
#: — 4 of 654 top-6 slots (0.6%) at 4.3% of the corpus, 3 of 109 questions
#: touched, two of them topically relevant — and it answers when asked, reaching
#: 7 of 8 targeted questions, 5 at rank 1. The gold set has no question about the
#: extract's content, so it can only ever measure the cost of adding it.
#:
#: WHAT THIS DID NOT WEAKEN, and a reviewer should check it: the per-question
#: gates below compare against `retrieval_hits.json`, which moved in the same
#: commit as the corpus — as that file's own rule requires — so on THIS change
#: they compared the new corpus against itself and could not fail. This floor was
#: the only independent check, it caught the drop, and lowering it by exactly the
#: one question named above is the whole of the change. It is still pinned to the
#: measurement with no margin, so the next lost question fails it again.
#:
#: RAISED FROM 85/109 TO 88/109 ON 2026-09-17, feat/retrieval-diagnosis.
#:
#: What moved it: enabling MaxP window reranking (PLATFORM_RAG_RERANK_MAXP, now on
#: by default). Per-question attribution traced 11 of 24 misses to reranker
#: drops — gold chunks IN the 30-candidate pool whose relevant text sat beyond
#: the ~1,800 chars the cross-encoder could read without windowing. MaxP splits
#: long passages into overlapping windows, scores each against the query, and
#: takes the maximum — so a criterion buried in paragraph 3 of a 4,000-char
#: chunk competes on equal footing with its opening header. Measured on the
#: 5,998-chunk corpus: fixed=4 (heating demand limit, cooling-demand variable
#: allowance, EnerPHit+i threshold, extensive blower-door leak detection),
#: broken=1 (LEB "missed the criteria" question, previously rank 3, now a pool-
#: pollution miss), net=+3. All category floors maintained; no category paid for
#: another. The harness gate (recall >= 0.80) passes for the first time.
#: Cost: 2.29x reranking latency (6.1 s -> 14.1 s at 30-candidate pool shape,
#: measured 2026-09-11 on the prior corpus — cost is corpus-size-independent
#: once the window distribution is set).
FLOOR_RECALL_RERANKED = 88 / 109
FLOOR_RECALL_FIRST_STAGE = 75 / 109
FLOOR_MRR_RERANKED = 0.60
FLOOR_MRR_FIRST_STAGE = 0.50


def _floors(evaluated) -> tuple:
    """(recall floor, mrr floor, label) for the configuration that actually ran."""
    if evaluated["_combined"].get("reranked"):
        return FLOOR_RECALL_RERANKED, FLOOR_MRR_RERANKED, "with the reranker"
    return FLOOR_RECALL_FIRST_STAGE, FLOOR_MRR_FIRST_STAGE, "first-stage only"

#: What the harness itself prints and what `retrieval_env.json` records. Held here
#: so the gap between the floor and the target is visible in one place instead of
#: being rediscovered.
TARGET_RECALL = 0.80

#: The gold set's own size, asserted so a corpus change that silently drops
#: questions cannot make recall look better by shrinking the denominator.
SCORED_QUERIES = 109

pytestmark = [
    pytest.mark.slow,
    # Run the expensive shared model evaluation after the broad offline suite,
    # so an unrelated failure is reported before spending ~36 minutes here.
    pytest.mark.retrieval_eval,
    # All score assertions consume the one module-scoped 109-query evaluation;
    # the full gate runs this marked module in one dedicated process.
    pytest.mark.xdist_group("retrieval_gate"),
    pytest.mark.skipif(
        not (VECTORS.exists() or VECTORS_NPZ.exists()),
        reason="no vector index in this checkout — data/rag/embed_index.py builds it"),
]


@pytest.fixture(scope="module")
def evaluated():
    """One full evaluation, shared by every assertion below.

    It is expensive — 109 queries through the encoder and the reranker — so it runs
    once. The harness opens the live store, or a read-only copy when a backend
    holds the write lock; either way it never stops the backend and never writes.
    """
    sys.path.insert(0, str(REPO))
    try:
        from data.rag import eval as harness
    except Exception as exc:  # noqa: BLE001 — the models may not be installed
        pytest.skip(f"retrieval harness unavailable: {type(exc).__name__}: {exc}")
    return harness.run()


def test_recall_has_not_regressed_below_the_measured_floor(evaluated):
    combined = evaluated["_combined"]
    floor, _mrr, label = _floors(evaluated)
    assert combined["recall"] >= floor, (
        f"recall@6 fell to {combined['recall']:.4f}, below the {label} floor of "
        f"{floor:.4f}. This is the check nothing was making: a lost index, an "
        "encoder that no longer matches it, or a corpus rebuild that undid a "
        "scoring change all look exactly like this.")


def test_mrr_has_not_regressed(evaluated):
    combined = evaluated["_combined"]
    _recall, floor, label = _floors(evaluated)
    assert combined["mrr"] >= floor, (
        f"MRR fell to {combined['mrr']:.3f}, below the {label} floor of {floor}")


def test_the_run_says_which_configuration_produced_it(evaluated):
    """The label has to be a fact, or the score means nothing.

    `reranker_available` in the harness HEADER is `reranker_state() is not False`,
    and `reranker_state()` returns `None` until the model is built — so the header
    reads `reranker=True` to mean "not yet proven missing". A container run printed
    exactly that over a score identical to the measured reranker-OFF result.

    `reranked` is read AFTER the run instead, so it is what happened.

    THE FIRST VERSION OF THIS TEST ASSERTED `in (True, False)` AND WAS WRONG, and
    the container is what proved it. Its reasoning was "`None` is legitimate only
    if no search ever ran, which the assertions above would have caught" — but the
    container returned `None` after a full 109-query run whose recall cleared the
    first-stage floor. Searches ran, returned results, and never reached the
    reranker. On this machine `None` becomes `True` after exactly ONE search, so
    that container state is not explained; `data/rag/eval.py` records the open
    question beside the normalisation.

    What this test can honestly hold: the harness reports a configuration the
    floor selection can act on, and it never reports the tri-state's "don't know"
    as if it were a measurement.
    """
    reranked = evaluated["_combined"].get("reranked")
    assert reranked in (True, False), (
        f"the harness recorded {reranked!r} for whether the reranker ran. After a "
        "full evaluation that must be a definite fact — a published retrieval "
        "score whose configuration is unknown describes nobody's machine.")
    floor, _mrr, label = _floors(evaluated)
    assert (label == "with the reranker") == reranked, (
        "the floor chosen and the configuration reported disagree, which means "
        "the score is being judged against the wrong population")


def test_the_denominator_did_not_shrink(evaluated):
    """Recall is a ratio, and the cheapest way to improve one is to remove the
    questions it fails. The gold set's size is asserted for that reason."""
    assert evaluated["_combined"]["n"] == SCORED_QUERIES


def test_retrieval_clears_chance_by_a_wide_margin(evaluated):
    """An index that returns nothing, or one whose ids no longer match the gold
    set's, scores zero — and so does a random draw. Both floors above would still
    be *compared against*, so this is the check that says the numbers are about
    retrieval at all.

    The harness prints ~0.00 for the random baseline. CLAUDE.md told operators for
    three harness generations to check the score was "well clear of the printed
    random baseline (~0.71)" — a figure from a keyword-matching scorer that no
    longer exists. The margin is eighty points, not eight.
    """
    combined = evaluated["_combined"]
    assert combined["random_recall"] < 0.05
    assert combined["recall"] - combined["random_recall"] > 0.5



def test_the_weakest_categories_are_the_ones_on_record(evaluated):
    """Named so a regression somewhere else cannot hide behind an unchanged total.

    109 questions across 13 categories means a category of six moves the combined
    figure by half a point; a collapse in one can be masked by noise in another.
    These two are where the misses are concentrated, and both matter more than
    their size: `CERTIFICATION_CRITERIA` failures include "What is the Passive
    House heating demand limit?", about as basic as this product gets.
    """
    cert = evaluated.get("CERTIFICATION_CRITERIA")
    de = evaluated.get("MULTILINGUAL_DE")
    assert cert and de, sorted(evaluated)
    assert cert["recall"] >= 0.60, f"CERTIFICATION_CRITERIA fell to {cert['recall']:.2f}"
    assert de["recall"] >= 0.45, f"MULTILINGUAL_DE fell to {de['recall']:.2f}"


# ═══════════════════════════════════════════════════════════════════════════
# THE SWAP THE AGGREGATE CANNOT SEE (R2.5, 2026-09-07)
# ═══════════════════════════════════════════════════════════════════════════
#
# Every assertion above is an aggregate, and **an aggregate cannot see a swap**.
# recall@6 reads 86/109 whether the same 86 questions are answered or a different
# 86 are, so a change that fixes four questions and breaks four others clears every
# floor in this file, matches the target-gap marker exactly, and moves no number
# anyone looks at. The categories narrow it but do not close it: a category of six
# hides a one-for-one trade just as well.
#
# `data/rag/eval.py` now writes the rank each gold question came back at into
# `data/knowledge/retrieval_hits.json`, committed beside the corpus it was measured
# on the way `retrieval_env.json` is. These two tests compare a fresh run against
# that frozen vector and report WHICH questions moved.

import json  # noqa: E402  — kept with the section it belongs to

HITS = REPO / "data" / "knowledge" / "retrieval_hits.json"


def _frozen() -> dict:
    if not HITS.exists():
        pytest.skip(f"{HITS.name} has not been recorded — run data/rag/eval.py")
    return json.loads(HITS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def per_question(evaluated) -> dict:
    """The rank vector the shared evaluation above produced.

    Depends on `evaluated` rather than running its own evaluation: the run is 109
    queries through the encoder and the reranker, and doing it twice to read a
    different view of the same result would double the slowest test in the suite.
    """
    from data.rag import eval as harness

    if not harness._PER_QUESTION:
        pytest.skip("the harness recorded no per-question ranks")
    return {"ranks": {q["query"]: q["rank"] for q in harness._PER_QUESTION},
            "categories": {q["query"]: q["category"] for q in harness._PER_QUESTION}}


def test_no_question_regresses_without_another_taking_its_place(per_question):
    """Fixed minus broken must be >= 0, and both lists are printed either way.

    "Broken" is a question whose answer was retrievable in the frozen run and is
    not now. Named rather than counted, because the useful output of a retrieval
    gate is not a verdict — it is the list of what moved.
    """
    frozen = _frozen()["ranks"]
    now = per_question["ranks"]
    shared = set(frozen) & set(now)
    assert shared, ("the frozen vector and this run share no questions — the gold "
                    "set was rewritten, so re-record the baseline deliberately")

    broken = sorted(q for q in shared if frozen[q] and not now[q])
    fixed = sorted(q for q in shared if not frozen[q] and now[q])
    demoted = sorted(q for q in shared if frozen[q] and now[q] and now[q] > frozen[q])

    report = "\n".join([
        "retrieval moved:",
        f"  fixed   ({len(fixed)}): " + ("; ".join(q[:60] for q in fixed) or "none"),
        f"  broken  ({len(broken)}): " + ("; ".join(q[:60] for q in broken) or "none"),
        f"  demoted ({len(demoted)}): "
        + ("; ".join(f"{q[:50]} {frozen[q]}->{now[q]}" for q in demoted) or "none"),
    ])
    print(report)

    assert len(fixed) - len(broken) >= 0, report + (
        "\n\nMore questions lost their answer than gained one. If that is the right "
        "trade, re-record data/knowledge/retrieval_hits.json in the same commit and "
        "say in the message which questions were given up and why.")


def test_no_category_pays_for_another(per_question):
    """A multilingual gain that costs certification answers is a real trade.

    A combined recall that did not move is not the place to discover it, and the
    category floors above are absolute rather than relative to the last run — so a
    category can lose an answer and still clear its floor.
    """
    frozen = _frozen()
    was_cats, now_cats = frozen["categories"], per_question["categories"]

    def by_cat(ranks: dict, cats: dict) -> dict:
        out: dict[str, list[int]] = {}
        for q, r in ranks.items():
            cat = cats.get(q)
            if cat is not None:
                out.setdefault(cat, []).append(1 if r else 0)
        return {c: (sum(v), len(v)) for c, v in out.items()}

    was = by_cat(frozen["ranks"], was_cats)
    now = by_cat(per_question["ranks"], now_cats)
    regressions = []
    for cat, (hits_was, n_was) in sorted(was.items()):
        hits_now, n_now = now.get(cat, (0, 0))
        if n_now != n_was:
            continue          # the category changed size; the swap test covers it
        print(f"  {cat:26s} {hits_now}/{n_now}  (was {hits_was}/{n_was})")
        if hits_now < hits_was:
            regressions.append(f"{cat}: {hits_was}/{n_was} -> {hits_now}/{n_now}")
    assert not regressions, (
        "categories lost answers: " + "; ".join(regressions)
        + ". A gain elsewhere does not pay for this — re-record the baseline in the "
          "same commit if the trade is deliberate.")


def test_the_frozen_vector_describes_the_corpus_it_was_measured_on():
    """A baseline recorded against a different index compares a run with a stranger.

    Cheap and independent of the evaluation, so it fails fast and says which of the
    two artefacts is stale rather than reporting a hundred spurious regressions.
    """
    frozen = _frozen()
    chunks = REPO / "data" / "knowledge" / "chunks.jsonl"
    if not chunks.exists():
        pytest.skip("corpus not built in this checkout")
    live = sum(1 for line in chunks.open(encoding="utf-8") if line.strip())
    assert frozen.get("corpus_chunks") == live, (
        f"the frozen vector was measured on {frozen.get('corpus_chunks')} chunks "
        f"and the corpus now holds {live}. Re-record "
        "data/knowledge/retrieval_hits.json with the change that moved it.")
    assert frozen.get("ranks"), "the frozen vector records no questions"
    assert frozen.get("reranked") is True, (
        "the frozen vector was recorded with the reranker OFF, which measures a "
        "different pipeline than production runs — the floors above already split "
        "on that, and a baseline must not straddle both")
