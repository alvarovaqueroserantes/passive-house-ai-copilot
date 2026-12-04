"""The plan body's validation, which is the whole reason it is a structure.

Today's plan is a markdown blob with a status: nothing can ask whether step 3 is
finished, and nothing can ask whether the plan covers the obligation at all. These
tests are the questions that become askable once it is typed — and each one is a
refusal, because a validator that only accepts is a formality.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pytest

from app.cognition import logical_form as lf
from app.cognition import types as T

REQ_CURRENT = T.EvidenceRequirement(
    name="current_value", allowed_lanes=frozenset({"file_graph"}))
REQ_LIMIT = T.EvidenceRequirement(
    name="the_limit", allowed_lanes=frozenset({"corpus"}))
REQ_MEASURED = T.EvidenceRequirement(
    name="modified_kpi", allowed_lanes=frozenset({"exact_recalc"}),
    exact_required=True)


def _explain_form() -> lf.LogicalForm:
    """The corpus's own worked example, in the shape this module validates."""
    return lf.LogicalForm(
        objective="explain_heating_demand",
        variables={"file": "current"},
        steps=(
            lf.Step(id="locate", op="LOCATE_CONCEPT",
                    args={"concept": "heating_demand", "file": "$file"},
                    emits=("cell_ref",), requires=("current_value",)),
            lf.Step(id="trace", op="TRACE_BACKWARD",
                    args={"target": "$locate.cell_ref"}, emits=("chain",)),
        ))


# ── what a valid plan looks like ─────────────────────────────────────────────

def test_the_worked_example_validates():
    form = lf.validate(_explain_form(), requirements=(REQ_CURRENT,))
    assert form.ops == ("LOCATE_CONCEPT", "TRACE_BACKWARD")
    assert form.writes_workbook() is False
    assert form.requires_web() is False


def test_a_plan_that_writes_says_so_before_it_runs():
    """What the plan gate has to know first."""
    form = lf.validate(lf.LogicalForm(
        objective="what_if",
        steps=(lf.Step(id="run", op="EXACT_RECALC",
                       args={"changes": [{"lever": "wall_u", "to": 0.10}]},
                       emits=("kpi",), requires=("modified_kpi",)),)),
        requirements=(REQ_MEASURED,))
    assert form.writes_workbook() is True


def test_a_plan_that_needs_the_web_says_so():
    form = lf.validate(lf.LogicalForm(
        objective="find_a_product",
        steps=(lf.Step(id="s", op="SEARCH_WEB", args={"query": "certified window"},
                       emits=("results",)),)))
    assert form.requires_web() is True


# ── the refusals ─────────────────────────────────────────────────────────────

def test_an_empty_plan_is_refused():
    with pytest.raises(lf.InvalidForm, match="discharges nothing"):
        lf.validate(lf.LogicalForm(objective="x"))


def test_an_operator_outside_the_algebra_is_refused():
    with pytest.raises(lf.InvalidForm, match="RECALCULATE_EVERYTHING"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="RECALCULATE_EVERYTHING"),)))


def test_a_control_plane_step_is_not_an_operator():
    """`SYNTHESIZE` and `VERIFY_EVIDENCE` appear in the corpus's plan sketches."""
    for name in ("SYNTHESIZE", "VERIFY_EVIDENCE"):
        with pytest.raises(lf.InvalidForm, match="control-plane"):
            lf.validate(lf.LogicalForm(
                objective="x", steps=(lf.Step(id="a", op=name),)))


def test_an_alias_from_the_corpus_examples_resolves():
    """Nine names appear only in worked examples; they map rather than extend."""
    form = lf.validate(lf.LogicalForm(
        objective="x", steps=(lf.Step(id="a", op="LOCATE", args={"concept": "n50"},
                                      emits=("cell",)),)))
    assert form.steps[0].operator.name == "LOCATE_CONCEPT"


def test_an_unimplemented_operator_is_refused_and_names_what_blocks_it():
    """A plan that plans for a capability the platform lacks cannot run.

    THE EXPECTED TEXT IS READ FROM THE REGISTRY, NEVER WRITTEN HERE, and this test has
    now been through two rounds of exactly why. The first version spelled `"F5"`, and
    F5 reassigned these four operators to F6 — it built the store behind them and found
    what they were still missing was an evidence lane, not a schema. So the assertion
    became `op.owner_phase in str(...)`.

    Then the phase was cleared. F6 shipped without taking the lane decision, and the
    honest value of `owner_phase` for a blocked operator is empty: no phase owes it.
    Had the refusal kept reading `owner_phase`, it would now say *it belongs to a later
    phase* — vaguer than before and untrue. It names `BLOCKED` instead, which is the
    only thing in the registry that knows why, and this asserts that.
    """
    from app.cognition import operators as ops

    op = ops.get("RETRIEVE_TEMPORAL_FACT")
    assert not op.implemented, (
        "if this operator gained a tool, this test needs a different unimplemented one")
    assert not op.owner_phase and op.name in ops.BLOCKED, (
        "this operator is no longer blocked-with-no-owner; assert on whichever of the "
        "three classifications it has now")
    with pytest.raises(lf.InvalidForm) as caught:
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="RETRIEVE_TEMPORAL_FACT",
                           args={"entity": "Product X"}),)))
    assert ops.BLOCKED[op.name] in str(caught.value)


def test_a_pure_operator_is_allowed_even_though_it_has_no_tool():
    """They run in the solver — that is why `implemented` is False for them."""
    form = lf.validate(lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="READ_CELL", args={"coord": "I36"},
                       emits=("row",)),
               lf.Step(id="b", op="ARITHMETIC",
                       args={"operation": "sum", "inputs": "$a.row"},
                       emits=("total",)))))
    assert form.ops == ("READ_CELL", "ARITHMETIC")


def test_a_duplicate_step_id_is_refused():
    with pytest.raises(lf.InvalidForm, match="duplicate step id"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="READ_CELL"), lf.Step(id="a", op="READ_CELL"))))


def test_a_reference_to_a_step_that_does_not_exist_is_refused():
    with pytest.raises(lf.InvalidForm, match=r"\$nowhere"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="TRACE_BACKWARD",
                           args={"target": "$nowhere.cell"}),)))


def test_a_forward_reference_is_refused_which_makes_a_cycle_impossible():
    """`seen` holds only the steps above, so a cycle cannot be expressed at all."""
    with pytest.raises(lf.InvalidForm, match=r"\$later"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="early", op="TRACE_BACKWARD",
                           args={"target": "$later.cell"}),
                   lf.Step(id="later", op="LOCATE_CONCEPT", emits=("cell",)))))

    # And a self-reference is the degenerate case of the same rule.
    with pytest.raises(lf.InvalidForm):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="TRACE_BACKWARD", args={"target": "$a.cell"},
                           emits=("cell",)),)))


def test_a_reference_to_an_emit_the_step_does_not_produce_is_refused():
    with pytest.raises(lf.InvalidForm, match="emits"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="LOCATE_CONCEPT", emits=("cell_ref",)),
                   lf.Step(id="b", op="TRACE_BACKWARD",
                           args={"target": "$a.chain"}))))


def test_a_reference_is_found_at_any_nesting_depth():
    """An argument is a tree; a validator that only reads the top level is theatre."""
    with pytest.raises(lf.InvalidForm, match=r"\$nowhere"):
        lf.validate(lf.LogicalForm(
            objective="x",
            steps=(lf.Step(id="a", op="SWEEP",
                           args={"variants": [{"changes": {"to": "$nowhere.v"}}]}),)))


def test_a_variable_reference_resolves():
    form = lf.validate(lf.LogicalForm(
        objective="x", variables={"file": "/tmp/x.xlsx"},
        steps=(lf.Step(id="a", op="READ_CELL", args={"file": "$file"}),)))
    assert form.variables["file"] == "/tmp/x.xlsx"


def test_too_many_steps_is_refused():
    steps = tuple(lf.Step(id=f"s{i}", op="READ_CELL")
                  for i in range(lf.MAX_STEPS + 1))
    with pytest.raises(lf.InvalidForm, match=str(lf.MAX_STEPS)):
        lf.validate(lf.LogicalForm(objective="x", steps=steps))


# ── the contract check, which is the part with teeth ─────────────────────────

def test_a_plan_that_does_not_discharge_the_contract_is_refused():
    """The 56% case, arriving one layer earlier than the task graph."""
    with pytest.raises(lf.InvalidForm, match="the_limit"):
        lf.validate(_explain_form(), requirements=(REQ_CURRENT, REQ_LIMIT))


def test_a_plan_claiming_a_requirement_the_contract_lacks_is_refused():
    """A typo that would otherwise pass as coverage — and it reports BOTH faults.

    A misspelt claim has two consequences and they are the same mistake: an obligation
    nobody covers, and a name nobody asked for. Naming only the first sends a reader
    looking for a step to add, when the step is there and misspelt.
    """
    form = lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="READ_CELL", emits=("row",),
                       requires=("currnet_value",)),))
    with pytest.raises(lf.InvalidForm) as caught:
        lf.validate(form, requirements=(REQ_CURRENT,))
    message = str(caught.value)
    assert "currnet_value" in message, "the typo itself must be named"
    assert "current_value" in message, "and so must the obligation left uncovered"


def test_an_unknown_claim_alone_is_still_refused():
    """With the contract fully covered, the spurious claim is the only fault left."""
    form = lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="READ_CELL", emits=("row",),
                       requires=("current_value", "invented")),))
    with pytest.raises(lf.InvalidForm, match="invented"):
        lf.validate(form, requirements=(REQ_CURRENT,))


def test_a_step_cannot_claim_an_obligation_its_operator_cannot_satisfy():
    """The lane check. A name comparison alone would accept this.

    `RETRIEVE_STANDARD` mints `corpus`. It cannot discharge an obligation that allows
    only `exact_recalc`, however confidently the plan says it does — the same rule the
    platform already enforces when it refuses to let a file tool be the source of a
    standard's limit.
    """
    form = lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="RETRIEVE_STANDARD", emits=("passages",),
                       requires=("modified_kpi",)),))
    with pytest.raises(lf.InvalidForm) as caught:
        lf.validate(form, requirements=(REQ_MEASURED,))
    assert "cannot discharge" in str(caught.value)
    assert "exact_recalc" in str(caught.value) and "corpus" in str(caught.value)


def test_the_right_operator_discharges_the_same_obligation():
    form = lf.validate(lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="EXACT_RECALC", emits=("kpi",),
                       requires=("modified_kpi",)),)),
        requirements=(REQ_MEASURED,))
    assert form.steps[0].requires == ("modified_kpi",)


def test_a_requirement_with_no_lanes_accepts_any_operator():
    """Unconstrained means unconstrained, not secretly constrained."""
    lf.validate(lf.LogicalForm(
        objective="x",
        steps=(lf.Step(id="a", op="SEARCH_WEB", emits=("r",), requires=("anything",)),)),
        requirements=(T.EvidenceRequirement(name="anything"),))


def test_no_requirements_means_no_contract_check():
    """A plan may legitimately be built before its contract is."""
    lf.validate(_explain_form())


# ── cost, read from the same numbers the affordability gate uses ─────────────

def test_the_cost_estimate_comes_from_the_measured_cost_classes():
    from app import tool_schemas
    from app.settings import settings

    cheap = lf.LogicalForm(
        objective="x", steps=(lf.Step(id="a", op="READ_CELL"),))
    dear = lf.LogicalForm(
        objective="x", steps=(lf.Step(id="a", op="EXACT_RECALC"),))

    assert tool_schemas.cost_class("read_file") == "cheap"
    assert tool_schemas.cost_class("evaluate_change") == "recalc"
    assert lf.estimated_cost_s(cheap) == pytest.approx(
        float(settings.BRAIN_TOOL_COST_DEFAULT_S))
    assert lf.estimated_cost_s(dear) == pytest.approx(
        float(settings.BRAIN_RECALC_COST_S))
    assert lf.estimated_cost_s(dear) > lf.estimated_cost_s(cheap), (
        "the cost rule `READ_CELL before EXACT_RECALC` has to be visible in the "
        "numbers, or it is a preference rather than a rule")


def test_a_warm_recalculation_is_priced_lower_than_a_cold_one():
    from app.settings import settings

    form = lf.LogicalForm(objective="x", steps=(lf.Step(id="a", op="EXACT_RECALC"),))
    assert lf.estimated_cost_s(form, warm=True) == pytest.approx(
        float(settings.BRAIN_RECALC_COST_WARM_S))
    assert lf.estimated_cost_s(form, warm=True) < lf.estimated_cost_s(form)


def test_a_pure_step_costs_nothing_measurable():
    form = lf.LogicalForm(objective="x", steps=(lf.Step(id="a", op="ARITHMETIC"),))
    assert lf.estimated_cost_s(form) == 0.0


def test_describe_names_every_step_and_its_emits():
    text = lf.describe(_explain_form())
    assert "locate:LOCATE_CONCEPT->cell_ref" in text
    assert "trace:TRACE_BACKWARD->chain" in text
