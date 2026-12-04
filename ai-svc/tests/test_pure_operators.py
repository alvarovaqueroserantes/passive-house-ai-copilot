"""The seven pure operators, and the one rule that matters.

`ARITHMETIC` is the reason this file is long. Every other operator here reshapes rows
the turn already holds, which cannot launder provenance it never touched. Arithmetic
creates a number that did not exist, and a created number with no inputs is the defect
the whole platform is built to refuse — one that hides well, because the number is
usually right and the sentence reads normally.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pytest

from app import evidence
from app.cognition import operators as ops
from app.cognition import pure
from app.cognition import types as T


def _row(ref_id: str, value=None, unit=None, **extra) -> dict:
    return {"ref_id": ref_id, "value": value, "unit": unit, **extra}


# ── the registry and the algebra agree ───────────────────────────────────────

def test_every_pure_operator_in_the_algebra_has_an_implementation():
    """Otherwise a plan validates and then cannot run."""
    declared = {o.name for o in ops.by_family("pure")}
    implemented = set(pure.DISPATCH)
    assert declared == implemented, (
        f"declared but not implemented: {sorted(declared - implemented)}; "
        f"implemented but not declared: {sorted(implemented - declared)}")
    assert len(declared) == 7


def test_no_pure_operator_claims_a_tool():
    """They run in-process. A tool call would be a round trip for a comprehension."""
    for operator in ops.by_family("pure"):
        assert operator.primary is None, operator.name
        assert operator.alternates == (), operator.name


# ── ARITHMETIC: the refusals ─────────────────────────────────────────────────

def test_arithmetic_mints_evidence_naming_its_inputs():
    a = evidence.cell_ref("Verification!I36", label="Heating demand", value=14.8,
                          unit="kWh/(m2a)")
    b = evidence.cell_ref("Verification!I55", label="Limit", value=15.0,
                          unit="kWh/(m2a)")
    ref = pure.op_arithmetic(
        operation="excess_over", label="Margin",
        inputs=[_row(a.ref_id, 14.8, "kWh/(m2a)"), _row(b.ref_id, 15.0, "kWh/(m2a)")])

    assert isinstance(ref, evidence.EvidenceRef)
    assert ref.kind == "computed" and ref.lane == "derived"
    assert ref.inputs == (a.ref_id, b.ref_id)
    assert ref.value == pytest.approx(-0.2)
    assert ref.unit == "kWh/(m2a)"
    assert ref.method == "arithmetic.excess_over"


def test_arithmetic_returns_a_ref_and_not_a_number():
    """So a caller cannot use the value without carrying where it came from."""
    ref = pure.op_arithmetic(operation="sum", label="Total",
                             inputs=[_row("c1", 1.0), _row("c2", 2.0)])
    assert not isinstance(ref, (int, float))
    assert ref.value == 3.0


def test_an_input_with_no_ref_id_is_refused():
    """The core refusal: a number somebody typed is not evidence."""
    with pytest.raises(pure.PureOperatorError) as caught:
        pure.op_arithmetic(operation="sum", label="Total",
                           inputs=[_row("c1", 1.0), {"value": 2.0}])
    assert "ref_id" in str(caught.value)
    assert "fabrication" in str(caught.value) or "credibility" in str(caught.value)


def test_no_inputs_at_all_is_refused_twice_over():
    """Here, and again by `evidence.computed_ref`. Two layers, neither added by us."""
    with pytest.raises(pure.PureOperatorError):
        pure.op_arithmetic(operation="sum", label="Total", inputs=[])
    with pytest.raises(ValueError, match="fabrication"):
        evidence.computed_ref("arithmetic.sum", label="Total", inputs=[])


def test_a_non_numeric_value_is_refused():
    for bad in ("14.8", None, True, [1]):
        with pytest.raises(pure.PureOperatorError, match="numeric"):
            pure.op_arithmetic(operation="sum", label="T",
                               inputs=[_row("c1", 1.0), _row("c2", bad)])


def test_mixed_units_are_refused_for_additive_operations():
    """The failure that produces a plausible wrong answer rather than an error."""
    with pytest.raises(pure.PureOperatorError) as caught:
        pure.op_arithmetic(
            operation="sum", label="Nonsense",
            inputs=[_row("c1", 14.8, "kWh/(m2a)"), _row("c2", 0.12, "W/(m2K)")])
    assert "mixed units" in str(caught.value)

    # A ratio across units is legitimate — that is what a ratio is for.
    ref = pure.op_arithmetic(
        operation="ratio", label="Per unit",
        inputs=[_row("c1", 14.8, "kWh/(m2a)"), _row("c2", 0.12, "W/(m2K)")])
    assert ref.value == pytest.approx(123.333333, rel=1e-6)


def test_an_unknown_operation_is_refused_and_there_is_no_eval():
    with pytest.raises(pure.PureOperatorError, match="not an arithmetic"):
        pure.op_arithmetic(operation="__import__('os').system", label="x",
                           inputs=[_row("c1", 1.0)])
    for name in pure.OPERATIONS:
        assert name.replace("_", "").isalpha(), name


def test_the_wrong_number_of_operands_is_refused():
    with pytest.raises(pure.PureOperatorError, match="operands"):
        pure.op_arithmetic(operation="ratio", label="x", inputs=[_row("c1", 1.0)])
    with pytest.raises(pure.PureOperatorError, match="operands"):
        pure.op_arithmetic(operation="percent_of", label="x",
                           inputs=[_row("c1", 1.0), _row("c2", 2.0), _row("c3", 3.0)])


def test_division_by_zero_is_named_rather_than_raised():
    with pytest.raises(pure.PureOperatorError, match="by zero"):
        pure.op_arithmetic(operation="ratio", label="x",
                           inputs=[_row("c1", 1.0), _row("c2", 0.0)])
    with pytest.raises(pure.PureOperatorError, match="by zero"):
        pure.op_arithmetic(operation="percent_of", label="x",
                           inputs=[_row("c1", 1.0), _row("c2", 0)])


def test_every_declared_operation_has_an_arity_and_runs():
    """A table with a gap would be an operation that raises KeyError at plan time."""
    assert set(pure.OPERATIONS) == set(pure._ARITY)
    for name in pure.OPERATIONS:
        lo, _hi = pure._ARITY[name]
        rows = [_row(f"c{i}", float(i + 2)) for i in range(max(lo, 2))]
        ref = pure.op_arithmetic(operation=name, label=name, inputs=rows)
        assert isinstance(ref.value, float), name


def test_the_minted_ref_survives_ledger_admission():
    """End to end: the O3 check the platform already runs must accept it."""
    a = evidence.cell_ref("A1", label="a", value=2.0)
    b = evidence.cell_ref("A2", label="b", value=4.0)
    derived = pure.op_arithmetic(operation="sum", label="a+b",
                                inputs=[_row(a.ref_id, 2.0), _row(b.ref_id, 4.0)])

    faults = evidence.unresolved_computed_inputs(
        [derived.to_dict()], also_resolvable=[a.to_dict(), b.to_dict()])
    assert faults == [], faults

    # And without the inputs present, the same check refuses it.
    orphaned = evidence.unresolved_computed_inputs([derived.to_dict()])
    assert orphaned, "a derived ref whose inputs are absent must not be admitted"


# ── the six that reshape ─────────────────────────────────────────────────────

def test_filter_selects_without_touching_refs():
    rows = [_row("c1", 10.0, sheet="A"), _row("c2", 20.0, sheet="B")]
    assert [r["ref_id"] for r in pure.op_filter(rows, key="sheet", equals="A")] == ["c1"]
    assert [r["ref_id"] for r in pure.op_filter(rows, key="value", at_least=15)] == ["c2"]
    assert pure.op_filter(rows, key="value", at_most=5) == []
    # A non-numeric value never satisfies a numeric bound.
    assert pure.op_filter([_row("c3", "big")], key="value", at_least=1) == []


def test_compare_states_two_values_and_does_not_subtract_them():
    """A difference is arithmetic, and arithmetic mints evidence."""
    out = pure.op_compare([_row("c1", 14.8)], [_row("c2", 15.0)], key="value")
    assert out == {"key": "value", "left": 14.8, "right": 15.0,
                   "left_ref": "c1", "right_ref": "c2"}
    assert "difference" not in out and "delta" not in out


def test_compare_refuses_more_than_one_row_a_side():
    with pytest.raises(pure.PureOperatorError, match="one row each side"):
        pure.op_compare([_row("c1", 1.0), _row("c2", 2.0)], [_row("c3", 3.0)],
                        key="value")


def test_group_buckets_by_a_key():
    rows = [_row("c1", 1.0, sheet="A"), _row("c2", 2.0, sheet="A"),
            _row("c3", 3.0, sheet="B")]
    grouped = pure.op_group(rows, by="sheet")
    assert sorted(grouped) == ["A", "B"] and len(grouped["A"]) == 2


def test_rank_drops_rows_with_no_value_rather_than_ordering_them():
    """A row with no ranking value has no position; inventing one invents an order."""
    rows = [_row("c1", 3.0), _row("c2", None), _row("c3", 9.0)]
    ranked = pure.op_rank(rows, key="value")
    assert [r["ref_id"] for r in ranked] == ["c3", "c1"]
    assert [r["ref_id"] for r in pure.op_rank(rows, key="value", descending=False)] \
        == ["c1", "c3"]
    assert len(pure.op_rank(rows, key="value", limit=1)) == 1


def test_set_difference_is_by_key_not_by_identity():
    left = [_row("c1", 1.0, coord="A1"), _row("c2", 2.0, coord="A2")]
    right = [_row("c9", 99.0, coord="A2")]
    assert [r["coord"] for r in pure.op_set_difference(left, right, key="coord")] \
        == ["A1"]


def test_check_completeness_reports_the_gap_and_mints_nothing():
    """What closes the PIKE loop: the gap is what the planner proposes against next."""
    reqs = (
        T.EvidenceRequirement(name="current_value",
                              allowed_lanes=frozenset({"file_graph"})),
        T.EvidenceRequirement(name="the_limit",
                              allowed_lanes=frozenset({"corpus"})),
    )
    out = pure.op_check_completeness(["file_graph"], requirements=reqs)
    assert out["complete"] is False and out["unmet"] == ["the_limit"]
    assert out["lanes_seen"] == ["file_graph"]

    done = pure.op_check_completeness(["file_graph", "corpus"], requirements=reqs)
    assert done["complete"] is True and done["unmet"] == []

    assert not isinstance(out, evidence.EvidenceRef)


# ── shape guards ─────────────────────────────────────────────────────────────

def test_a_row_list_that_is_not_rows_is_refused():
    with pytest.raises(pure.PureOperatorError, match="list of rows"):
        pure.op_filter("not rows", key="value")


def test_an_oversized_input_is_refused_rather_than_processed():
    rows = [_row(f"c{i}", float(i)) for i in range(pure.MAX_ROWS + 1)]
    with pytest.raises(pure.PureOperatorError, match=str(pure.MAX_ROWS)):
        pure.op_filter(rows, key="value", at_least=0)
