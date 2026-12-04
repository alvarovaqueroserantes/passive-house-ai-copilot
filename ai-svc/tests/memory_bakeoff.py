"""`DOC 09 §10`'s memory bake-off, against the native baseline only.

The document lists five contenders and nine cases:

    Platform-native baseline · Graphiti retrieval · Mem0 · LightMem ·
    StructMem-inspired hierarchy

**Only the first is here, and that is the document's own instruction.** `DOC 09 §16`:
*respuesta: benchmark primero.* `DOC 09 §12`: the chosen backend must show
`quality gain > operational complexity + memory cost` **on the platform's own corpus**, and
*dado el VPS actual, eficiencia importa*. Installing three libraries to benchmark them
on a machine that has neither the corpus nor the workbooks would be the opposite: the
cost would be real and the measurement would not.

So M2 of `DOC 09 §17` is what this closes — *Platform-native baseline benchmark* — and M3
(*adapters in lab*) is deferred with its reason.

WHY A MAP RATHER THAN A SCORE

Same shape as `tests/benchmark_families.py`, for the same reason F0 gave: a registry
that claims coverage it does not have is worse than no registry, because a later phase
builds against the claim. Each case names the module that answers it and the test that
proves it, and a case nothing answers says so.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    """One of `DOC 09 §10`'s nine cases."""

    id: str
    name: str
    #: COVERED · PARTIAL · NONE
    coverage: str
    #: What answers it today, or what would have to.
    answered_by: str
    #: The test module that proves the claim. Empty when the claim is NONE.
    proof: str = ""
    note: str = ""
    owner_phase: str = ""


CASES: tuple[Case, ...] = (
    Case("current_fact", "What is true now", "COVERED",
         "cognition.temporal.facts_at(as_of=now, known_at=now)",
         "tests/test_temporal.py::test_a_fact_holds_only_inside_its_validity_window"),
    Case("past_fact", "What was true then", "COVERED",
         "cognition.temporal.facts_at(as_of=then, known_at=then)",
         "tests/test_temporal.py::test_the_bitemporal_truth_table",
         note="The two-argument form. A single `as_of` answers this case wrongly and "
              "convincingly."),
    Case("changed_fact", "What changed, and when", "COVERED",
         "cognition.temporal.history",
         "tests/test_temporal.py::test_a_later_value_supersedes_and_the_old_row_survives"),
    Case("multi_event", "Reasoning across several events", "PARTIAL",
         "cognition.consolidation._link_same_origin",
         "tests/test_consolidation.py::test_facts_from_one_origin_are_linked_and_the_link_is_not_inferred",
         note="Facts sharing an origin episode are linked, which is `DOC 09 §4`'s "
              "structure for one event. Chaining across *different* events — window "
              "strategy changed, supplier became unavailable, design reverted — needs "
              "a traversal nothing performs, and a topical grouping is `DOC 02 §2.2`'s "
              "learned layer.",
         owner_phase="F11"),
    Case("decision_rationale", "Why the project decided this", "COVERED",
         "cognition.project_history.block_history",
         "tests/test_project_history.py::test_the_value_the_overwrite_used_to_destroy_is_still_there",
         note="The question `memory.upsert_block` used to make unanswerable."),
    Case("recovery_strategy", "How a similar failure was recovered", "NONE",
         "Brain D — cognition.experience", "",
         note="`cognition.recovery` holds a table of error code to authorised "
              "recovery, but nothing *learns* from a trajectory. `DOC 09 §1` puts "
              "this in experience memory and `memory_policy.store_for` refuses it by "
              "name.",
         owner_phase="F8"),
    Case("stale_memory_trap", "Refusing an answer that has gone stale", "PARTIAL",
         "cognition.research.is_stale + FRESHNESS_DAYS",
         "tests/test_research.py::test_availability_goes_stale_quickly_and_a_specification_does_not",
         note="Freshness is classed and enforced inside a research mission's "
              "coverage. A Brain C read does not check it: `facts_at` answers what "
              "held, not whether it is still worth believing. Wiring staleness into "
              "the read needs the lane decision that F6 left open.",
         owner_phase="F6"),
    Case("contradictory_sources", "Two sources disagreeing", "COVERED",
         "cognition.temporal.contradictions + prefers",
         "tests/test_temporal.py::test_overlapping_disagreement_keeps_both_and_names_the_cause",
         note="Both kept, the cause named, and which is the higher authority depends "
              "on the claim."),
    Case("cross_project_isolation", "One project never contaminating another",
         "COVERED", "cognition.temporal._visible",
         "tests/test_temporal.py::test_one_project_never_contaminates_another",
         note="A critical floor of `DOC 16 §4`, so it is not averageable."),
)


#: `DOC 09 §11`'s ten metrics, and whether this machine can produce each.
#:
#: `cross_tenant_leakage = 0` is the only one that is a floor rather than a number,
#: and it is the only one asserted rather than measured — `DOC 16 §4` makes it a
#: critical floor, and a floor you average is not a floor.
METRICS: dict[str, str] = {
    "temporal_accuracy": "measurable here — the bitemporal truth table",
    "multi_hop_memory_accuracy": "needs the traversal of `multi_event`",
    "memory_precision": "needs a labelled retrieval set",
    "memory_recall": "needs a labelled retrieval set",
    "stale_memory_rate": "needs staleness on the read path",
    "context_tokens": "measurable here — `assembler.Assembled.total_tokens`",
    "retrieval_latency": "measurable, but a number from this machine is not the VPS's",
    "write_amplification": "measurable here — runs per episode, which is why the "
                           "episode threshold exists",
    "LLM_calls_per_episode": "zero: nothing in F7 calls a model",
    "cross_tenant_leakage": "asserted, not measured — a critical floor",
}


def by_coverage() -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {"COVERED": [], "PARTIAL": [], "NONE": []}
    for case in CASES:
        out[case.coverage].append(case.id)
    return {k: tuple(v) for k, v in out.items()}
