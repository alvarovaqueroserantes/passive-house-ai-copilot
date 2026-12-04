"""The planner, the solver and the recovery table.

Two of these tests exist because running the solver over the six routes and reading
what it chose found real bugs — it picked `CHECK_COMPLIANCE` to answer "why is this
number what it is", and it picked `SEARCH_DESIGN` to produce a KPI because a tool that
returns a job handle is cheap. Both are pinned below so they cannot come back.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pytest

from app import evidence
from app.cognition import logical_form as lf
from app.cognition import operators as ops
from app.cognition import planner, recovery, solver
from app.cognition import types as T


# ── the contract table is doctrine ───────────────────────────────────────────

def test_the_routes_include_the_corpus_rollout_and_project_history():
    assert planner.INTENTS == (
        "explanation", "compliance", "cross_source", "project_context", "research",
        "optimization")
    assert set(planner.CONTRACTS) == set(planner.INTENTS)


def test_every_contract_names_lanes_the_platform_can_mint():
    """A requirement in an impossible lane is unsatisfiable by construction."""
    import typing

    live = set(typing.get_args(evidence.Lane))
    for intent, reqs in planner.CONTRACTS.items():
        for r in reqs:
            assert r.allowed_lanes <= live, f"{intent}/{r.name}: {r.allowed_lanes}"
            for name in r.operators:
                assert name in ops.names(), f"{intent}/{r.name} names {name}"


def test_compliance_keeps_the_verdict_and_the_limit_apart():
    """The flattening the platform refuses everywhere else, refused here as a type.

    A compliance answer makes two different claims: what this file's value is, and what
    the standard requires. `check_compliance` reads the workbook's own criteria cells,
    so the verdict is `file_graph` — but a limit printed by a file tool is never the
    source of that limit, and only the corpus may cite the standard.
    """
    reqs = {r.name: r for r in planner.CONTRACTS["compliance"]}
    assert len(reqs) == 3
    assert reqs["verdict"].allowed_lanes == frozenset({"file_graph"})
    assert reqs["the_limit"].allowed_lanes == frozenset({"corpus"})
    assert reqs["current_value"].concept_id == "phpp.heating_demand"
    assert reqs["verdict"].concept_id == "phpp.heating_demand"
    assert reqs["the_limit"].concept_id == "phpp.heating_demand_limit"
    assert "CHECK_COMPLIANCE" not in reqs["the_limit"].operators, (
        "a file tool must not be able to discharge the standard's own limit")


def test_optimization_admits_only_a_measured_source():
    req, = planner.CONTRACTS["optimization"]
    assert req.allowed_lanes == frozenset({"exact_recalc"})
    assert req.exact_required is True
    assert "file_graph" not in req.allowed_lanes, (
        "a cached workbook value is not a what-if measurement")


def test_project_history_is_a_separate_owner_scoped_evidence_obligation():
    requirement, = planner.CONTRACTS["project_context"]
    assert requirement.allowed_lanes == frozenset({"project_context"})
    assert requirement.operators == ("RETRIEVE_PROJECT_CONTEXT",)
    form = solver.solve(planner.plan("project_context"))
    step, = form.steps
    assert step.op == "RETRIEVE_PROJECT_CONTEXT"
    assert step.args["query_type"] == "project_context"


# ── routing ──────────────────────────────────────────────────────────────────

def test_routing_reads_the_signals_the_platform_already_classifies():
    assert planner.route({}, has_workbook=True) == "explanation"
    assert planner.route({"certification_intent": True},
                         has_workbook=True) == "compliance"
    assert planner.route({"optimization": True}, has_workbook=True) == "optimization"
    assert planner.route({"supplier_research": True}, has_workbook=True) == "research"
    assert planner.route({"project_context": True}, has_workbook=False) == "project_context"


def test_optimization_outranks_compliance_and_that_ordering_is_the_decision():
    """"Improve this and tell me the new demand" mentions a criterion and is not a
    compliance question: answering it from the criteria cells skips the recalculation
    the question is actually asking for."""
    both = {"optimization": True, "certification_intent": True}
    assert planner.route(both, has_workbook=True) == "optimization"


def test_with_no_workbook_there_is_nothing_to_explain_or_recalculate():
    assert planner.route({}, has_workbook=False) == "cross_source"
    assert planner.route({"optimization": True}, has_workbook=False) == "cross_source"
    assert planner.route({"web_requested": True}, has_workbook=False) == "research"


def test_the_signal_keys_are_the_ones_the_classifier_emits():
    """Reading a key the classifier never sets would be a route nothing reaches."""
    from app import brain

    signals = brain.classify_turn_intent("improve the wall u-value", {})
    for key in ("optimization", "certification_intent", "comparison",
                "supplier_research", "web_requested", "project_context"):
        assert key in signals, f"{key} is not in classify_turn_intent's output"


# ── comparison reaches cross_source; pass/fail phrasing reaches compliance ─────
#
# ADDED 2026-09-28. A 50-question honest-labelled cohort found cross_source
# unreachable with a workbook present and compliance deaf to non-keyword pass/fail
# phrasing. These pin the corrected routing end to end — the classifier's new
# `comparison` signal and broadened `certification_intent`, read by the router here.

def test_a_comparison_signal_routes_a_workbook_turn_to_cross_source():
    assert planner.route({"comparison": True}, has_workbook=True) == "cross_source"


@pytest.mark.parametrize("question", [
    "How do my U-values compare to the Passive House recommendations?",
    "How far is my n50 from the standard's limit?",
    "Relate my overheating result to the Passive House 10% guidance",
    "¿Cómo se compara mi demanda con el límite del estándar?",
])
def test_a_comparison_question_end_to_end_reaches_cross_source(question):
    from app import brain

    signals = brain.classify_turn_intent(question, {"web_mode": "off"})
    assert planner.route(signals, has_workbook=True) == "cross_source", question


@pytest.mark.parametrize("question", [
    "Does my building meet the Passive House heating demand limit?",
    "Does my n50 pass the 0.6 ACH limit?",
    "Will my design pass EnerPHit?",
    "¿Cumple mi edificio el criterio de sobrecalentamiento?",
])
def test_a_pass_fail_question_end_to_end_reaches_compliance(question):
    from app import brain

    signals = brain.classify_turn_intent(question, {"web_mode": "off"})
    assert planner.route(signals, has_workbook=True) == "compliance", question


def test_a_limit_that_is_compared_is_cross_source_and_a_limit_that_is_passed_is_compliance():
    """The discrimination the ordering exists for. Both name a limit; one relates a
    result to it (cross_source), the other asks a pass/fail verdict (compliance)."""
    from app import brain

    compared = brain.classify_turn_intent(
        "How far is my n50 from the standard's limit?", {"web_mode": "off"})
    passed = brain.classify_turn_intent(
        "Does my n50 pass the 0.6 ACH limit?", {"web_mode": "off"})
    assert compared["comparison"] is True and compared["certification_intent"] is False
    assert passed["certification_intent"] is True and passed["comparison"] is False
    assert planner.route(compared, has_workbook=True) == "cross_source"
    assert planner.route(passed, has_workbook=True) == "compliance"


def test_comparison_sits_below_optimization_and_research_and_above_compliance():
    """The precedence is the decision. Optimization and research still win over a
    comparison, and comparison wins over compliance when a phrasing sets both."""
    assert planner.route({"optimization": True, "comparison": True},
                         has_workbook=True) == "optimization"
    assert planner.route({"supplier_research": True, "comparison": True},
                         has_workbook=True) == "research"
    assert planner.route({"web_requested": True, "comparison": True},
                         has_workbook=True) == "research"
    assert planner.route({"comparison": True, "certification_intent": True},
                         has_workbook=True) == "cross_source"


@pytest.mark.parametrize("question,expected", [
    ("Is my building compliant with the Passive House standard?", "compliance"),
    ("Have I passed the airtightness requirement?", "compliance"),
    ("Does my design meet all five Passive House criteria?", "compliance"),
    ("¿Supera mi edificio el criterio de hermeticidad?", "compliance"),
    ("¿Estoy cumpliendo el requisito de energía primaria?", "compliance"),
    ("¿Cómo reduzco la demanda de calefacción sin cambiar ventanas?", "optimization"),
])
def test_inflected_compliance_and_optimization_phrasings_reach_their_lane(question, expected):
    """End to end for the round-3 inflection fixes: the broadened classifier plus the
    unchanged router send each phrasing to the lane its label names."""
    from app import brain

    signals = brain.classify_turn_intent(question, {"web_mode": "off"})
    assert planner.route(signals, has_workbook=True) == expected, question


def test_a_lowest_cost_path_recalculates_rather_than_checking_compliance():
    """A real mis-serve, end to end: "Find the lowest-cost path to certification" used
    to route compliance — optimization was False because "lower" is not a substring of
    "lowest", and then "certification" won. It is a cost-optimization ask, and the
    optimization-before-compliance ordering must send it to a recalculation."""
    from app import brain

    signals = brain.classify_turn_intent(
        "Find the lowest-cost path to certification", {"web_mode": "off"})
    assert signals["optimization"] is True and signals["certification_intent"] is True
    assert planner.route(signals, has_workbook=True) == "optimization"


def test_optimization_and_research_precedence_is_unchanged_by_the_new_branch():
    """ANTI-REGRESSION for the two routes tested before comparison. An optimization
    request that also names a limit still recalculates; a supplier discovery still
    researches — neither is pulled to cross_source or compliance."""
    from app import brain

    opt = brain.classify_turn_intent(
        "Reduce my heating demand to meet the Passive House limit", {"web_mode": "off"})
    assert opt["optimization"] is True and opt["certification_intent"] is True
    assert planner.route(opt, has_workbook=True) == "optimization"

    supplier = brain.classify_turn_intent(
        "Find a triple-glazed window supplier for my project", {"web_mode": "off"})
    assert planner.route(supplier, has_workbook=True) == "research"


# ── the gap, and the loop ────────────────────────────────────────────────────

def test_a_fresh_plan_is_all_gap():
    p = planner.plan("compliance")
    assert not p.complete
    assert set(p.unmet) == {"current_value", "verdict", "the_limit"}


def test_evidence_closes_the_obligations_it_covers_and_no_others():
    p = planner.plan("compliance", admitted_lanes=["file_graph"])
    # `current_value` and `verdict` both allow `file_graph`, so one ref closes both —
    # which is correct: the same read can discharge two obligations.
    assert p.unmet == ("the_limit",)
    assert planner.plan("compliance",
                        admitted_lanes=["file_graph", "corpus"]).complete


def test_replanning_re_measures_and_does_not_rewrite_the_contract():
    """A planner that changed its contract when it could not meet it would be marking
    its own homework — the shape of the previous store's 56%."""
    first = planner.plan("compliance")
    again = planner.replan(first, admitted_lanes=["file_graph", "corpus"])
    assert again.requirements == first.requirements
    assert again.complete and not first.complete


def test_the_gap_describes_itself_with_the_lanes_it_needs():
    text = planner.describe_gap(planner.plan("cross_source"))
    assert "current_value" in text and "file_graph" in text
    assert "the_limit" in text and "corpus" in text
    assert "complete" in planner.describe_gap(
        planner.plan("cross_source", admitted_lanes=["file_graph", "corpus"]))


def test_an_unknown_intent_raises_rather_than_planning_nothing():
    with pytest.raises(KeyError, match="no contract"):
        planner.plan("vibes")


# ── the two bugs the smoke test found ────────────────────────────────────────

def test_a_job_handle_operator_never_discharges_a_synchronous_obligation():
    """`SEARCH_DESIGN` mints `exact_recalc` and is `cheap` — because it returns a
    handle rather than a number. On price alone it wins, and the plan sees no KPI."""
    assert ops.get("SEARCH_DESIGN").asynchronous is True
    assert "exact_recalc" in ops.get("SEARCH_DESIGN").mints_lanes

    choice = solver.choose(planner.CONTRACTS["optimization"][0])
    assert choice.operator == "EXACT_RECALC", choice
    assert "SEARCH_DESIGN" not in choice.alternatives

    # And it is not excluded by cost — it is cheaper than what won.
    from app import tool_schemas
    assert tool_schemas.cost_class("search_design") == "cheap"
    assert choice.cost_s > 2.0


def test_a_cheap_operator_in_the_right_lane_cannot_answer_the_wrong_question():
    """`CHECK_COMPLIANCE` is cheap and mints `file_graph`; it is not a path."""
    reqs = {r.name: r for r in planner.CONTRACTS["explanation"]}
    choice = solver.choose(reqs["computational_path"])
    assert choice.operator in ("TRACE_BACKWARD", "KPI_BREAKDOWN"), choice
    candidates = [o.name for o in solver.candidates_for(reqs["computational_path"])]
    assert "CHECK_COMPLIANCE" not in candidates
    assert "LOCATE_CONCEPT" not in candidates


# ── the cost rule ────────────────────────────────────────────────────────────

def test_the_cost_rule_is_visible_in_the_numbers():
    """`READ_CELL` before `EXACT_RECALC` because 2 s is less than 55 s."""
    cheap = T.EvidenceRequirement(
        name="v", allowed_lanes=frozenset({"file_graph"}),
        operators=("READ_CELL", "EXACT_RECALC"))
    choice = solver.choose(cheap)
    assert choice.operator == "READ_CELL"
    assert choice.cost_s < 10.0


def test_when_the_obligation_demands_a_measurement_the_cheap_path_is_not_eligible():
    """The other half of the rule, and the more important half."""
    measured = T.EvidenceRequirement(
        name="m", allowed_lanes=frozenset({"exact_recalc"}),
        operators=("READ_CELL", "EXACT_RECALC"))
    candidates = [o.name for o in solver.candidates_for(measured)]
    assert candidates == ["EXACT_RECALC"], candidates


def test_a_warm_recalculation_changes_the_price_but_not_the_choice():
    req = planner.CONTRACTS["optimization"][0]
    cold = solver.choose(req)
    warm = solver.choose(req, warm=True)
    assert warm.operator == cold.operator
    assert warm.cost_s < cold.cost_s


def test_the_choice_is_reproducible_across_runs():
    """A solver that picks differently twice cannot be compared against itself."""
    req = planner.CONTRACTS["explanation"][0]
    assert [solver.choose(req).operator for _ in range(5)] == \
           [solver.choose(req).operator] * 5


def test_a_choice_records_what_it_could_have_chosen():
    """What an optimisation lab needs in order to second-guess it."""
    choice = solver.choose(planner.CONTRACTS["explanation"][0])
    assert choice.alternatives, "a choice with no recorded runners-up is unreviewable"
    assert choice.operator not in choice.alternatives


# ── solving ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("intent", planner.INTENTS)
def test_every_route_solves_to_a_validated_plan(intent):
    form = solver.solve(planner.plan(intent))
    assert isinstance(form, lf.LogicalForm)
    assert form.objective == intent
    # Validated on the way out, and validating again here is not redundant: it proves
    # the returned form stands on its own rather than only inside `solve`.
    lf.validate(form, requirements=planner.CONTRACTS[intent])


def test_only_the_open_obligations_become_steps():
    """Re-claiming a discharged obligation pays twice for evidence the turn holds.

    That is the `C3` gold row's failure: an 88-second recalculation to learn what the
    ledger already knew.
    """
    p = planner.plan("compliance", admitted_lanes=["file_graph"])
    form = solver.solve(p)
    assert len(form.steps) == 1
    assert form.steps[0].requires == ("the_limit",)
    assert form.steps[0].op == "RETRIEVE_STANDARD"
    assert form.steps[0].concept_id == "phpp.heating_demand_limit"


def test_solver_keeps_a_distinct_concept_per_step_without_a_binding():
    form = solver.solve(planner.plan("compliance"))
    by_requirement = {step.requires[0]: step for step in form.steps}
    assert by_requirement["current_value"].concept_id == "phpp.heating_demand"
    assert by_requirement["the_limit"].concept_id == "phpp.heating_demand_limit"


def test_solving_a_satisfied_contract_is_refused_rather_than_returning_nothing():
    p = planner.plan("cross_source", admitted_lanes=["file_graph", "corpus"])
    with pytest.raises(solver.Unsolvable, match="already satisfied"):
        solver.solve(p)


def test_an_unsatisfiable_obligation_names_itself():
    p = planner.Plan(
        intent="made_up",
        requirements=(T.EvidenceRequirement(
            name="temporal_fact", allowed_lanes=frozenset({"file_graph"}),
            operators=("RETRIEVE_TEMPORAL_FACT",)),),
        unmet=("temporal_fact",))
    with pytest.raises(solver.Unsolvable, match="temporal_fact"):
        solver.solve(p)


def test_a_plan_that_writes_is_visible_before_it_runs():
    form = solver.solve(planner.plan("optimization"))
    assert form.writes_workbook() is True
    assert lf.estimated_cost_s(form) > 50.0, (
        "an optimisation plan costs a real recalculation and the estimate must say so")


def test_optimization_requires_an_explicit_nonempty_intervention():
    with pytest.raises(solver.Unsolvable, match="explicit, non-empty changes map"):
        solver.solve(planner.plan("optimization"), variables={
            "concept": "phpp.heating_demand", "workbook_sha": "a" * 64})

    form = solver.solve(planner.plan("optimization"), variables={
        "concept": "phpp.heating_demand", "workbook_sha": "a" * 64,
        "changes": {"n50": 0.4}, "confirm_relabel": False})
    assert form.steps[0].args == {"changes": {"n50": 0.4}, "confirm_relabel": False}


def test_explain_says_what_it_would_pick_and_over_what():
    text = solver.explain(planner.plan("compliance"))
    assert "CHECK_COMPLIANCE" in text and "RETRIEVE_STANDARD" in text
    assert "@" in text and "s" in text


# ── recovery ─────────────────────────────────────────────────────────────────

def test_every_recovery_code_is_one_the_platform_actually_emits():
    """The failure of the old gold set: eight tools that did not exist."""
    live = set(evidence.ERROR_CODES)
    for entry in recovery.TABLE:
        assert entry.code in live, (
            f"{entry.code} is not in evidence.ERROR_CODES — a recovery for an error "
            "nothing emits can never fire")


def test_the_four_documented_codes_that_do_not_exist_are_accounted_for():
    """Half of `DOC 03 §10`'s list is names the platform never produces."""
    live = set(evidence.ERROR_CODES)
    for name, where in recovery.DOCUMENTED_BUT_ABSENT.items():
        assert name not in live, f"{name} exists now — update the mapping"
        assert where, f"{name} has no explanation of where it went"
    assert set(recovery.DOCUMENTED_BUT_ABSENT) == {
        "NO_MATCH", "WEAK_RETRIEVAL", "CONTRADICTED_EVIDENCE", "TEMPORAL_AMBIGUITY"}


def test_a_security_refusal_has_no_recovery_path_ever():
    """A recovery from a permission refusal is a bypass.

    Asserted over the set rather than one code at a time, so a security code added
    later inherits the rule instead of needing a new test nobody writes.
    """
    for code in recovery.SECURITY_CODES:
        entry = recovery.for_code(code)
        assert entry is not None, f"{code} has no entry at all"
        assert entry.terminal is True, code
        assert entry.operators == (), code
        assert recovery.is_recoverable(code) is False, code


def test_an_unverified_recalculation_is_terminal_because_there_is_nothing_to_report():
    entry = recovery.for_code("RECALC_UNVERIFIED")
    assert entry.terminal and entry.operators == ()
    assert "no kpi" in entry.rationale.lower() or "NO KPI" in entry.rationale


def test_the_documented_worked_example_recovers_the_way_the_corpus_describes():
    """`DOC 03 §10`: a concept that did not resolve is looked up, then read."""
    assert recovery.operators_for("UNKNOWN_TARGET") == ("LOCATE_CONCEPT", "READ_CELL")
    assert recovery.is_recoverable("UNKNOWN_TARGET")


def test_no_match_and_ambiguous_are_kept_apart():
    """The platform distinguishes "no such thing" from "several things"."""
    assert recovery.operators_for("AMBIGUOUS_TARGET") == ("LOCATE_CONCEPT",)
    assert recovery.operators_for("UNKNOWN_TARGET") != \
           recovery.operators_for("AMBIGUOUS_TARGET")


def test_every_recovery_operator_is_implemented():
    """A recovery that reaches for F5 is a recovery that cannot run."""
    for entry in recovery.TABLE:
        for name in entry.operators:
            operator = ops.get(name)
            assert operator.implemented, f"{entry.code} -> {name} has no tool"


def test_a_code_with_no_policy_is_reported_rather_than_improvised():
    """`None` and `terminal` are different answers."""
    assert recovery.for_code("VALUE_INVALID") is None
    assert recovery.for_code(None) is None
    assert recovery.is_recoverable("VALUE_INVALID") is False
    assert recovery.operators_for("VALUE_INVALID") == ()


def test_the_unhandled_codes_are_counted_honestly():
    unknown = recovery.unknown_codes()
    assert len(unknown) == len(set(evidence.ERROR_CODES)) - len(recovery.TABLE)
    assert "VALUE_INVALID" in unknown
    # Every handled code is handled once.
    assert len({e.code for e in recovery.TABLE}) == len(recovery.TABLE)


def test_a_recovery_cannot_be_both_terminal_and_have_operators():
    with pytest.raises(ValueError, match="nothing to try"):
        recovery.Recovery(code="X", operators=("READ_CELL",), terminal=True)


def test_a_recovery_that_does_nothing_is_refused():
    """Worse than a refusal, because the plan keeps going."""
    with pytest.raises(ValueError, match="does nothing"):
        recovery.Recovery(code="X")


def test_every_route_can_be_discharged_by_the_operators_that_exist():
    """`solvable_intents` had no caller and no test, and it answers a real question.

    It is the platform asking itself *which of my routes can I actually finish with
    the operators I have implemented* — a capability measurement, and the kind of
    thing a session picking this repository up wants before deciding what to build.

    Measured 2026-09-23: **all five, cold and warm.** Warm matters because
    `DOC 03 §11`'s rule — READ_CELL before EXACT_RECALC — makes the cheapest plan
    depend on whether a workbook is already loaded, so a route solvable only warm
    would be one that cannot be discharged on a cold turn.
    """
    from app.cognition import planner, solver

    assert solver.solvable_intents() == planner.INTENTS
    assert solver.solvable_intents(warm=True) == planner.INTENTS, (
        "a route that solves cold and not warm would mean the cheaper plan drops "
        "an operator the contract needs")
