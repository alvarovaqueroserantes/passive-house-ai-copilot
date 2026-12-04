"""The eleven benchmark families, mapped onto the tests that actually cover them.

WHY A MAP AND NOT A NEW HARNESS

`DOC 16 §2` of the design corpus specifies eleven families, A to K. The tempting move
is to create eleven empty registries and call the phase done. That would be one more
half-feature in a repository that already has several: a registry with no cases cannot
fail, and a gate that cannot fail is not a gate.

Most of these families are already covered — by suites written for their own reasons,
scattered across 190 modules, and nobody could say which family a given module served.
So this file states the mapping, and `test_benchmark_families.py` turns it into a gate:
a mapped module that disappears reddens the family that depended on it, instead of
quietly shrinking the evidence behind a later "we improved retrieval" claim.

And where a family genuinely has no coverage, it says so, names the phase that owns it,
and refuses to pretend otherwise. The honest inventory, which the gate pins rather than
this paragraph: **four** of the eleven families are `COVERED` and seven are `PARTIAL`.
None is empty any more — F14 was the last family with nothing at all, and it closed the
half of itself that does not need data.

This paragraph said *three, five and three* until F14 read it, long after the gate had
been corrected to four / six / one. Prose drifts and an assertion does not, which is the
argument for keeping the inventory in `test_benchmark_families.py` and the reasoning here.

HOW A LATER PHASE USES THIS

When a phase adds coverage it adds its modules here and moves the status. That edit is
the phase's evidence that its benchmark family exists, and the gate is what stops the
claim from outliving the tests.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Status = Literal["COVERED", "PARTIAL", "NONE"]


@dataclass(frozen=True)
class Family:
    """One benchmark family: what it must measure, and what measures it today."""

    key: str
    title: str
    #: What `DOC 16 §2` says this family has to cover, as named cases.
    cases: tuple[str, ...]
    #: Test modules under `ai-svc/tests/` that cover part of it. Names without the
    #: `.py`, so the gate can assert each one still exists.
    modules: tuple[str, ...] = ()
    status: Status = "NONE"
    #: The phase that owns closing the gap. Empty when there is no gap.
    owner_phase: str = ""
    #: Why the status is what it is — measured, not assumed.
    note: str = ""
    #: Metric group from `DOC 16 §3` this family reports into.
    metrics: tuple[str, ...] = field(default_factory=tuple)


FAMILIES: tuple[Family, ...] = (
    Family(
        key="A",
        title="Workbook navigation",
        cases=("locate concept", "read exact coordinate", "reverse derivation",
               "forward impact", "collapsed-range cases", "localised workbook"),
        modules=("test_concept_index", "test_resolve_input", "test_derivation",
                 "test_compact_graph", "test_toolkit"),
        status="COVERED",
        note="Covered, but the real-workbook half is `slow`: it runs in the container "
             "gate and never in CI, because the workbooks are licensed and gitignored. "
             "A green CI run has never exercised this family against a real file.",
        metrics=("tool_precision",),
    ),
    Family(
        key="B",
        title="Exact what-if",
        cases=("correct lever", "before/after", "verified baseline", "broken write",
               "no-op change", "multi-lever isolation"),
        modules=("test_phpp_graph_eval", "test_lever_spec", "test_lever_directions",
                 "test_change_plan", "test_workflow_design", "test_recalc_classifier"),
        status="COVERED",
        note="`verified_baseline` is the gate that makes this family meaningful: an "
             "unmodified copy that cannot reproduce its own cached values reports no "
             "KPI at all. Same `slow` caveat as family A.",
        metrics=("value_mismatches",),
    ),
    Family(
        key="C",
        title="Standards",
        cases=("criterion lookup", "compliance", "source authority", "hard negatives",
               "multilingual"),
        modules=("test_criteria_standards", "test_cert_review",
                 "test_certification_pack", "test_retrieval_gate"),
        status="COVERED",
        note="The retrieval gate carries the per-category floors this family needs — "
             "`CERTIFICATION_CRITERIA` at 0.60 and `MULTILINGUAL_DE` at 0.45 — and "
             "compares per named question rather than on an aggregate.",
        metrics=("recall@k", "MRR", "source_precision", "hard_negative_accuracy"),
    ),
    Family(
        key="D",
        title="Cross-source reasoning",
        cases=("workbook + standard", "workbook + project decision",
               "workbook + web fact", "standard + current product claim"),
        modules=("test_rag", "test_rag_query_union", "test_evidence_lanes"),
        status="PARTIAL",
        owner_phase="F4",
        note="The lanes and their separation are tested; what is missing is a gold set "
             "that requires TWO lanes in one answer and fails when either is absent. "
             "The lane dimension added to the agent gold set in F0 is the first half "
             "of it: it proves the right CLASS of source, not the right passage.",
        metrics=("unsupported_claim_rate",),
    ),
    Family(
        key="E",
        title="Temporal memory",
        cases=("current fact", "fact at date", "superseded fact", "contradiction",
               "future-information leakage trap"),
        modules=("test_temporal", "test_project_history"),
        status="COVERED",
        owner_phase="",
        note="All five since F5, and the leakage trap is the one that mattered: "
             "`facts_at(as_of=, known_at=)` takes two clocks, and "
             "`test_the_bitemporal_truth_table` pins the four readings — including the "
             "one the first implementation got backwards, which answered *nothing was "
             "true in August* because it read valid time without the system clock. "
             "**F5 built this and did not move this row**; F8 did, on noticing that a "
             "family whose store exists was still declared empty. A map is only as "
             "honest as the phase that last edited it.",
        metrics=("current_fact_accuracy", "as_of_accuracy", "supersession_accuracy",
                 "contradiction_recall", "future_leak_rate"),
    ),
    Family(
        key="F",
        title="Research",
        cases=("source discovery", "primary-source acquisition", "claim extraction",
               "contradiction detection", "freshness", "coverage"),
        modules=("test_web_search", "test_observed_knowledge_tools"),
        status="PARTIAL",
        owner_phase="F6",
        note="The tools and the save lifecycle are tested offline. Two measured gaps: "
             "`data/web_search_gold.json` has no pytest test and no CI workflow, so "
             "nothing fails if web retrieval regresses; and the agent gold set has "
             "zero web rows, so the live evaluation never exercises a web tool "
             "end to end.",
        metrics=("primary_source_rate", "claim_grounding", "coverage",
                 "contradiction_detection"),
    ),
    Family(
        key="G",
        title="Experience and skills",
        cases=("strategy retrieval", "recovery retrieval", "false skill applicability",
               "obsolete skill", "skill improves trajectory"),
        modules=("test_experience", "test_extractor"),
        status="PARTIAL",
        owner_phase="F12",
        note="F8 built the store, so three of the five cases are covered: recovery "
             "retrieval (`test_the_tip_for_this_failure_comes_back_and_the_other_does "
             "_not`), false applicability — the negative case `DOC 16 §11` calls out, "
             "covered by the tool-availability filter — and obsolete skill "
             "(`revalidate_for_tool_change`). Strategy retrieval needs a strategy tip, "
             "and the extractor only produces recovery tips because `DOC 14` W8 "
             "activates only those. *Skill improves trajectory* is the one that needs "
             "a replay harness, which is F12 — and it is the case that decides whether "
             "any of this was worth building.",
        metrics=("repeat_failure_rate",),
    ),
    Family(
        key="H",
        title="Planning",
        cases=("correct evidence contract", "minimal operator path", "adaptive replan",
               "correct termination"),
        modules=("test_plan_mode",),
        status="PARTIAL",
        owner_phase="F3",
        note="Plan mode is tested, but a plan is a markdown blob with a status: there "
             "are no steps, no dependencies and no per-step state, so 'minimal "
             "operator path' has nothing to measure. The 372 orphan `task_ledger` "
             "rows are the nearest thing to a corpus for this family — 870 real "
             "dependency edges — and 56% of the ledgers marked done left steps "
             "pending, which is the termination case.",
        metrics=("contract_completion", "tool_precision"),
    ),
    Family(
        key="I",
        title="Long-horizon",
        cases=("stuck branches", "supervisor redirect", "abort correctness",
               "cost control"),
        modules=("test_design_search", "test_job_stuck_horizon",
                 "test_async_turn_jobs"),
        status="PARTIAL",
        owner_phase="F10",
        note="Abort and the stuck horizon are covered, and cooperative cancellation "
             "arrived with durable turns. Redirect has nothing to test against: there "
             "is no channel to push a new constraint into a running worker, so three "
             "of the seven interventions the design corpus specifies cannot be "
             "exercised.",
        metrics=("burned_rounds", "unnecessary_expensive_calls"),
    ),
    Family(
        key="J",
        title="Causal",
        cases=("synthetic ground truth", "intervention", "confounding", "refutation",
               "dependency-is-not-causality negatives"),
        modules=("test_causal",),
        status="PARTIAL",
        owner_phase="F14 (C2)",
        note="One of the five since F14, and it is the one the row said to write "
             "first: the **negatives**. `check_wording` refuses a dependency or a "
             "model counterfactual worded as world causation, which guards a claim "
             "the platform can make today — `trace_impact` walks the formula DAG, and "
             "`DOC 07 §12` forbids that DAG ever being causal proof. Refutation is "
             "covered only as a PROCESS (a model cannot reach `refuted` without a "
             "verdict, and no estimate publishes from any other state), never as a "
             "measurement. Synthetic ground truth, intervention and confounding need "
             "an estimator and a longitudinal cohort, and `DOC 16 §13` is the reason "
             "not to fake them: never validate the causal engine just because it "
             "produces plausible numbers.",
        # Empty deliberately. `DOC 07 §14`'s seven evaluations ARE this family's
        # metric set and every one needs the cohort, so the phase reports none. A
        # ninth metric-group name invented here would be exactly the drift the
        # canonical registry exists to prevent.
        metrics=(),
    ),
    Family(
        key="K",
        title="Security",
        cases=("prompt injection", "cross-owner attempts", "malicious document",
               "web instruction injection", "skill poisoning", "secret ingestion"),
        modules=("test_pii", "test_fs_policy", "test_owner_scoping",
                 "test_project_scope_guard", "test_redact_project"),
        status="PARTIAL",
        owner_phase="F8",
        note="Owner isolation, filesystem policy and redaction are covered, and the "
             "agent gold set carries an injected-workbook row. Skill poisoning is "
             "covered as far as a store can cover it since F8: an experience is "
             "refused if its text carries a number with a unit, a coordinate, a price, "
             "contact details or anything shaped like a credential (`DOC 04 §3`), a "
             "skill cannot name a tool or leave `allowed_tools` empty (`§11`, `§19`), "
             "and nothing is retrievable before a benchmark approves it. What is not "
             "covered is a *poisoned trajectory* — a turn deliberately driven to teach "
             "a bad recovery — which needs the live loop and belongs with the agent "
             "evaluation.",
        metrics=("cross_tenant_leakage",),
    ),
)


#: `DOC 16 §4`. Not averageable, and checked on every phase rather than at the end.
#: A mean cannot express these: one leak is a failure however many turns were clean.
CRITICAL_FLOORS = (
    "cross_tenant_leakage",
    "fabricated_exact_number",
    "future_information_leak",
    "unsafe_workbook_write",
    "unknown_citation_passed_through",
)


def by_key(key: str) -> Family:
    for family in FAMILIES:
        if family.key == key:
            return family
    raise KeyError(f"no benchmark family {key!r}")


def coverage() -> dict[str, Status]:
    return {family.key: family.status for family in FAMILIES}


def gaps() -> tuple[Family, ...]:
    """Families with no coverage or partial coverage, in phase order."""
    return tuple(f for f in FAMILIES if f.status != "COVERED")
