"""The gate behind the benchmark-family map.

A map of families to modules is a document until something checks it. These tests are
that check: a mapped module that disappears reddens the family that claimed it, so the
evidence behind a later "this phase improved family C" cannot quietly shrink.

Offline, no key, no workbook. This gate always has an opinion.
"""
from __future__ import annotations

from pathlib import Path

from tests import benchmark_families as bf

TESTS_DIR = Path(__file__).resolve().parent
DOC_FAMILIES = tuple("ABCDEFGHIJK")


def test_all_eleven_families_are_declared():
    """`DOC 16 §2` specifies eleven. Eleven is not a target — it is the spec."""
    keys = tuple(f.key for f in bf.FAMILIES)
    assert keys == DOC_FAMILIES, (
        f"families are {keys}, the design corpus specifies {DOC_FAMILIES}")
    assert len({f.title for f in bf.FAMILIES}) == len(bf.FAMILIES), "duplicate titles"


def test_every_mapped_module_exists():
    """The load-bearing assertion.

    A family claiming a module that is gone is a family whose coverage evaporated
    while its status still said COVERED.
    """
    missing: list[str] = []
    for family in bf.FAMILIES:
        for module in family.modules:
            if not (TESTS_DIR / f"{module}.py").is_file():
                missing.append(f"{family.key} ({family.title}) -> {module}.py")
    assert not missing, (
        "benchmark families name test modules that do not exist:\n  "
        + "\n  ".join(missing)
        + "\nEither the module moved and the map must follow, or the coverage is gone "
          "and the family's status is now a false claim.")


def test_a_family_with_no_modules_admits_it_has_no_coverage():
    """Status has to follow the modules, not the intention."""
    for family in bf.FAMILIES:
        if not family.modules:
            assert family.status == "NONE", (
                f"family {family.key} claims {family.status} with no test modules")
        if family.status == "COVERED":
            assert family.modules, f"family {family.key} is COVERED by nothing"


def test_every_gap_names_the_phase_that_owns_it():
    """A gap without an owner is a gap nobody closes."""
    for family in bf.gaps():
        assert family.owner_phase, (
            f"family {family.key} ({family.title}) is {family.status} and names no "
            "owning phase")
        assert family.note and len(family.note) > 40, (
            f"family {family.key} does not explain why it is {family.status}")


def test_the_coverage_inventory_is_honest():
    """Pins today's measured state, so improving it is a deliberate edit.

    **Four of eleven families are COVERED** as of F8. Seven are short, and as of F14
    all seven are PARTIAL: no family is empty any more. The number of gaps going DOWN
    is the programme working; it going up without an edit here means a family lost its
    tests.

    F14 moved the last empty one. Family J is PARTIAL rather than COVERED on purpose:
    it closed the negatives — dependency is not causality — and refutation as a
    process, and left synthetic ground truth, intervention and confounding open
    because they need a cohort that does not exist. A phase that had moved it to
    COVERED would have been claiming a causal engine it cannot measure, which
    `DOC 16 §13` names directly.

    This assertion caught its own author three times. First it claimed five gaps by
    counting only the empty families. Then it split the eight the wrong way round. Then
    F8 found that **F5 had built the bitemporal store and left family E declared
    empty**, and F6 had shipped research missions without widening family F — a map is
    only as honest as the phase that last edited it, which is the argument for pinning
    it rather than describing it.
    """
    coverage = bf.coverage()
    assert coverage == {
        "A": "COVERED", "B": "COVERED", "C": "COVERED",
        "D": "PARTIAL", "E": "COVERED", "F": "PARTIAL", "G": "PARTIAL",
        "H": "PARTIAL", "I": "PARTIAL", "J": "PARTIAL", "K": "PARTIAL",
    }, (f"coverage moved to {coverage}. If a phase closed a gap, say so here and in "
        "docs/HANDOFF.md; if a family lost its tests, that is a regression.")

    assert len(bf.gaps()) == 7, "four of eleven are COVERED, so seven are short"
    assert sum(1 for f in bf.FAMILIES if f.status == "NONE") == 0, (
        "a family went back to having no coverage at all")
    assert sum(1 for f in bf.FAMILIES if f.status == "PARTIAL") == 7


def test_the_critical_floors_are_the_five_that_cannot_be_averaged():
    """`DOC 16 §4`. A mean cannot express 'one leak is a failure'."""
    assert bf.CRITICAL_FLOORS == (
        "cross_tenant_leakage",
        "fabricated_exact_number",
        "future_information_leak",
        "unsafe_workbook_write",
        "unknown_citation_passed_through",
    ), bf.CRITICAL_FLOORS


def test_by_key_refuses_an_unknown_family():
    """Anti-vacuity: the lookup must not invent a family."""
    import pytest

    assert bf.by_key("C").title == "Standards"
    with pytest.raises(KeyError):
        bf.by_key("Z")
