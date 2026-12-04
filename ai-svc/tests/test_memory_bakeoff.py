"""The bake-off map has to be honest about what it does not cover.

F0's coverage assertion caught an overclaim twice, so this one is pinned the same way.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pathlib

from tests import memory_bakeoff as B


def test_the_nine_cases_are_the_documents():
    assert len(B.CASES) == 9
    assert len({c.id for c in B.CASES}) == 9


def test_the_coverage_is_pinned_so_it_cannot_drift_upwards():
    """Measured 2026-09-22 against the native implementation: F5's temporal store,
    F6's freshness and F7's consolidation.

    Pinned as exact counts. An overclaim here is a later phase building on a case
    nobody answers, and F0's equivalent assertion caught exactly that twice.
    """
    coverage = B.by_coverage()
    # 6 / 2 / 1, counted rather than estimated. The first version of this assertion
    # said 5, and the map said 6 — the same overclaim-in-the-other-direction F0's
    # equivalent caught twice, which is why both are pinned as exact numbers.
    assert len(coverage["COVERED"]) == 6
    assert len(coverage["PARTIAL"]) == 2
    assert len(coverage["NONE"]) == 1, (
        "if this moved, say which case changed and why in the same commit")
    assert sum(len(v) for v in coverage.values()) == 9


def test_every_covered_case_names_a_test_that_exists():
    """A proof that points at nothing is the overclaim this file exists to prevent."""
    root = pathlib.Path(__file__).resolve().parents[1]
    for case in B.CASES:
        if case.coverage == "NONE":
            assert not case.proof, case.id
            continue
        assert case.proof, case.id
        module, _, name = case.proof.partition("::")
        path = root / module
        assert path.exists(), f"{case.id} points at {module}, which does not exist"
        assert name in path.read_text(encoding="utf-8"), (
            f"{case.id} names {name}, which {module} does not contain")


def test_every_case_that_is_not_covered_names_a_phase():
    for case in B.CASES:
        if case.coverage == "COVERED":
            continue
        assert case.owner_phase, f"{case.id} is not covered and blames nobody"
        assert case.note, f"{case.id} is not covered and does not say why"


def test_the_four_contenders_are_absent_and_the_reason_is_recorded():
    """`DOC 09 §10` lists five. Only the native baseline is benchmarked, which is
    `DOC 09 §16`'s *benchmark primero* and `§12`'s selection rule."""
    source = pathlib.Path(B.__file__).read_text(encoding="utf-8")
    assert "benchmark primero" in source
    assert "M3" in source and "deferred" in source


def test_the_ten_metrics_are_the_documents_and_each_says_whether_it_can_be_taken():
    assert set(B.METRICS) == {
        "temporal_accuracy", "multi_hop_memory_accuracy", "memory_precision",
        "memory_recall", "stale_memory_rate", "context_tokens",
        "retrieval_latency", "write_amplification", "LLM_calls_per_episode",
        "cross_tenant_leakage"}
    for name, note in B.METRICS.items():
        assert note.strip(), name


def test_nothing_in_f7_calls_a_model():
    """`LLM_calls_per_episode` is claimed to be zero, so it is checked rather than
    asserted in prose."""
    import ast

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition"
    for name in ("memory_policy.py", "consolidation.py", "assembler.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        # Imports, not prose: `assembler.py`'s docstring explains that `brain.py`
        # still pins the memory blocks itself, and a substring search called that
        # explanation the defect. The same shape as two earlier detectors in this
        # programme.
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported.append(f"{'.' * (node.level or 0)}{node.module or ''}")
        for reached in imported:
            assert "brain" not in reached and "llm" not in reached, (
                f"{name} imports {reached}, which is a model")
