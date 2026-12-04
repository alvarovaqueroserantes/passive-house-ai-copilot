"""The agent plane: six specialists, and the routing is a lookup.

`DOC 15 §3` names six and `docs/cognitive-contracts.md §12` resolved the conflict with
`DOC 01 §23`'s seven — the Evidence Verifier is **not an agent**, because `DOC 01 §23.7`
says it is *principalmente determinista* and *no debería ser simplemente otro LLM
opinando sobre la respuesta*.

The tests that matter are the per-agent prohibitions of `DOC 01 §23`, because F9's whole
claim is that they are **arithmetic rather than instructions**: an agent may claim
exactly the lanes its own operators mint, so the Standards Agent cannot invent a workbook
value — not because it was told not to, but because no operator it owns mints
`file_graph`.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import agents as A
from app.cognition import operators as ops
from app.cognition import types as T


# ── six, not seven, and not one per tool ──────────────────────────────────

def test_there_are_six_agents_and_they_are_the_documents():
    assert A.AGENTS == ("workbook_intelligence", "standards", "research", "design",
                        "knowledge_curator", "synthesis")
    assert set(A.PROFILES) == set(A.AGENTS)


def test_the_verifier_is_not_an_agent_and_the_orchestrator_is_not_either():
    """`DOC 01 §23.7`: deterministic, trust plane. `DOC 01 §23.1`: it delegates."""
    assert A.VERIFIER not in A.AGENTS
    assert A.ORCHESTRATOR not in A.AGENTS
    for name in (A.VERIFIER, A.ORCHESTRATOR):
        with pytest.raises(A.AgentError, match="not an agent"):
            A.profile(name)


def test_no_persona_per_tool():
    """`DOC 14` W9: *no crear una "persona" por cada tool.*"""
    from app import tool_schemas

    assert len(A.AGENTS) == 6
    assert len(tool_schemas.TOOLS) > 5 * len(A.AGENTS), (
        "six agents over 35 tools; if the ratio ever approaches one, this stopped "
        "being specialisation")


def test_every_verifier_check_of_the_document_names_the_code_that_performs_it():
    """The verifier is already built. This is an inventory, and an honest one."""
    assert set(A.VERIFIER_CHECKS) == {
        "lanes", "refs", "scope", "freshness", "authority", "derived_inputs",
        "exact_recalc_when_required", "conflicts"}
    for check, where in A.VERIFIER_CHECKS.items():
        assert where.strip(), check
    # And the two that are not fully owned say so rather than claiming a module.
    assert "does not check it" in A.VERIFIER_CHECKS["freshness"]


# ── the operator subset, which is the open item this closes ───────────────

def test_every_operator_belongs_to_an_agent_or_is_declared_unowned():
    """`DOC 03 §6` makes an agent the executor of a subset of operators, and
    `docs/cognitive-contracts.md §15` recorded the subsets as never enumerated. An
    operator outside every subset is one nothing would run."""
    A.validate()
    algebra = {op.name for op in ops.OPERATORS}
    assert set(A._OWNER) | set(A._UNOWNED) == algebra
    assert not (set(A._OWNER) & set(A._UNOWNED))


def test_the_unowned_operators_are_the_pure_ones_and_the_graph_path():
    """They run in the solver, in process, over evidence the turn already holds.
    Giving them an owner would imply a delegation that never happens."""
    pure = {op.name for op in ops.OPERATORS if op.family == "pure"}
    assert pure <= set(A._UNOWNED)
    assert "SEMANTIC_GRAPH_PATH" in A._UNOWNED
    for name, why in A._UNOWNED.items():
        assert why.strip(), name


def test_an_operator_claimed_by_two_agents_is_refused():
    original = dict(A._OWNER)
    A._OWNER["ARITHMETIC"] = "design"
    try:
        with pytest.raises(RuntimeError, match="both owned and declared unowned"):
            A.validate()
    finally:
        A._OWNER.clear()
        A._OWNER.update(original)


def test_an_operator_belonging_to_nobody_is_refused():
    original = dict(A._OWNER)
    A._OWNER.pop("EXACT_RECALC")
    try:
        with pytest.raises(RuntimeError, match="belong to no agent"):
            A.validate()
    finally:
        A._OWNER.clear()
        A._OWNER.update(original)


def test_an_agent_with_no_boundary_is_a_persona_and_is_refused():
    original = A.PROFILES["design"]
    A.PROFILES["design"] = A.AgentProfile(
        name="design", responsibilities=("x",), brains=("A",),
        operators=original.operators, refusals=())
    try:
        with pytest.raises(RuntimeError, match="names nothing it must not do"):
            A.validate()
    finally:
        A.PROFILES["design"] = original


# ── `DOC 01 §23`'s prohibitions, as arithmetic ────────────────────────────

def test_the_standards_agent_cannot_invent_a_workbook_value():
    """`DOC 01 §23.4`. Not because it was told not to: no operator it owns mints
    `file_graph`."""
    assert not A.may_claim("standards", "file_graph")
    assert not A.may_claim("standards", "exact_recalc")
    assert A.may_claim("standards", "corpus")
    assert A.may_claim("standards", "reference_data")


def test_the_workbook_agent_cannot_define_a_bodye_norm():
    """`DOC 01 §23.2`. The corpus is the only source that may cite what the standard
    requires, and the workbook agent owns no operator that reads it."""
    assert A.may_claim("workbook_intelligence", "file_graph")
    assert not A.may_claim("workbook_intelligence", "corpus")
    assert not A.may_claim("workbook_intelligence", "reference_data")


def test_the_design_agent_cannot_publish_a_surrogate_as_exact():
    """`DOC 01 §23.3`. The only operators that mint `exact_recalc` are the three that
    write a lever into a copy and pay LibreOffice to recalculate it."""
    design = A.profile("design")
    assert design.may_claim == frozenset({"exact_recalc"})
    assert design.writes_workbook is True
    for name in design.operators:
        assert ops.get(name).exactness == "exact", name
    # And nothing outside Design mints it.
    minters = {op.name for op in ops.OPERATORS if "exact_recalc" in op.mints_lanes}
    assert minters == set(design.operators)


def test_the_research_agent_is_the_only_one_that_reaches_the_web():
    assert A.profile("research").requires_web is True
    for name in A.AGENTS:
        if name != "research":
            assert A.profile(name).requires_web is False, name
            assert not A.may_claim(name, "web"), name


def test_the_synthesis_agent_owns_no_operator_and_claims_no_lane():
    """`DOC 15 §3`: *no hace retrieval ad hoc que el Task Graph no registre.* An empty
    operator set is that sentence as a type."""
    synthesis = A.profile("synthesis")
    assert synthesis.operators == ()
    assert synthesis.may_claim == frozenset()
    assert synthesis.tools == ()


def test_the_curator_works_in_background_by_preference():
    """`DOC 01 §23.6`, and it is the only one: everything else answers a turn."""
    assert A.profile("knowledge_curator").background is True
    assert [n for n in A.AGENTS if A.profile(n).background] == ["knowledge_curator"]


def test_brain_d_has_no_agent_of_its_own():
    """`DOC 04 §13`: Brain D needs no resident Experience Agent — the curator or the
    optimizer maintains it offline."""
    curator = A.profile("knowledge_curator")
    assert "D" in curator.brains
    for name in ("RETRIEVE_STRATEGY", "RETRIEVE_RECOVERY",
                 "RETRIEVE_OPTIMIZATION_TIP"):
        assert A.agent_for(name) == "knowledge_curator", name
    assert "experience" not in A.AGENTS


def test_an_agents_tools_are_derived_from_its_operators():
    """Declared tools would drift from the operator mapping the moment one changed."""
    workbook = A.profile("workbook_intelligence")
    assert "read_file" in workbook.tools or "trace_cell" in workbook.tools
    for name in A.AGENTS:
        item = A.profile(name)
        derived: set[str] = set()
        for operator in item.operators:
            derived |= set(ops.get(operator).tools)
        assert set(item.tools) == derived, name


# ── routing is a lookup ───────────────────────────────────────────────────

def test_the_agent_is_a_function_of_the_operator():
    assert A.agent_for("EXACT_RECALC") == "design"
    assert A.agent_for("RETRIEVE_STANDARD") == "standards"
    assert A.agent_for("TRACE_FACT_HISTORY") == "knowledge_curator"
    assert A.agent_for("SEARCH_WEB") == "research"
    assert A.agent_for("READ_CELL") == "workbook_intelligence"


def test_a_pure_operator_routes_to_nobody():
    assert A.agent_for("ARITHMETIC") is None
    assert A.agent_for("CHECK_COMPLETENESS") is None


def test_an_example_alias_routes_like_the_operator_it_names():
    """`operators.get` follows the nine example-only aliases, so routing does too."""
    assert A.agent_for("LOCATE") == A.agent_for("LOCATE_CONCEPT")


def test_a_task_routes_from_the_operator_it_already_records():
    """F1 wrote `CognitiveTask.operator` for the span's `operator_id`. It turns out to
    be the whole of the routing, which is why there is no router."""
    task = T.CognitiveTask(conversation_id="c", owner="o", objective="recalc",
                           kind="operation", operator="EXACT_RECALC")
    assert A.agent_for_task(task) == "design"
    assert A.agent_for_task(T.CognitiveTask(operator=None)) is None
    assert A.agent_for_task(T.CognitiveTask(operator="NOT_AN_OPERATOR")) is None


def test_an_unknown_operator_raises_rather_than_routing_to_a_default():
    with pytest.raises(KeyError):
        A.agent_for("RECALCULATE_EVERYTHING")


# ── typed messages (`DOC 01 §24`) ─────────────────────────────────────────

def _report(**kw) -> A.AgentReport:
    base = dict(agent="workbook_intelligence",
                objective="identify the drivers of heating demand",
                status=T.GROUNDED,
                findings=(A.Finding(concept_id="phpp.transmission_loss",
                                    relationship="contributor",
                                    evidence_refs=("ref-1",)),))
    base.update(kw)
    return A.AgentReport(**base)


def test_a_report_is_the_shape_the_document_writes_out():
    payload = _report().to_dict()
    assert set(payload) == {"agent", "objective", "status", "findings", "missing",
                            "next_actions", "task_ids"}
    assert payload["findings"][0]["concept_id"] == "phpp.transmission_loss"


def test_a_report_status_reuses_the_task_states():
    """Two enums for one thing drift, and F1 already paid for the closed transition
    table."""
    with pytest.raises(A.AgentError, match="not a task state"):
        _report(status="pretty_sure")
    assert _report(status=T.GROUNDED)


def test_a_grounded_report_with_nothing_to_show_is_refused():
    with pytest.raises(A.AgentError, match="shows nothing for it"):
        _report(findings=())


def test_an_insufficient_report_must_name_what_is_missing():
    """That is the whole difference between insufficient and failed."""
    with pytest.raises(A.AgentError, match="name what is missing"):
        _report(status=T.INSUFFICIENT, findings=())
    assert _report(status=T.INSUFFICIENT, findings=(),
                   missing=("the workbook states no limit for this KPI",))


def test_a_report_with_no_objective_cannot_be_checked_against_one():
    with pytest.raises(A.AgentError, match="no objective"):
        _report(objective="  ")


def test_a_finding_about_nothing_is_prose_in_a_structure():
    with pytest.raises(A.AgentError, match="prose in a structure"):
        _report(findings=(A.Finding(concept_id="", relationship="contributor"),))


def test_a_report_from_something_that_is_not_an_agent_is_refused():
    with pytest.raises(A.AgentError, match="not one of the six"):
        _report(agent=A.VERIFIER)


# ── the lane check, which is the prohibition enforced ─────────────────────

def test_a_report_resting_on_a_lane_its_agent_cannot_mint_is_caught():
    report = _report(agent="standards",
                     findings=(A.Finding(concept_id="phpp.heating_demand_limit",
                                         relationship="limit",
                                         evidence_refs=("ref-9",)),))
    assert A.check_report(report, admitted_lanes=["corpus"]) == ()
    violations = A.check_report(report, admitted_lanes=["file_graph"])
    assert violations and "file_graph" in violations[0]


def test_synthesis_admitting_any_evidence_is_caught():
    """`DOC 15 §3`: it builds the answer from evidence already admitted."""
    report = _report(agent="synthesis", objective="write the answer",
                     findings=(A.Finding(concept_id="phpp.heating_demand",
                                         relationship="answered"),))
    assert A.check_report(report, admitted_lanes=[]) == ()
    violations = A.check_report(report, admitted_lanes=["corpus"])
    assert any("admits no evidence of its own" in v for v in violations)


def test_the_union_of_what_the_agents_may_claim_leaves_two_lanes_to_nobody():
    """Measured, and each absence is a phase rather than an oversight.

    The name said *three* while the assertion said one, because the docstring was
    written about the three lanes that were once absent and only one of them still
    is: `derived` is minted by the pure operators in the solver and by one
    Standards operator, and `web` belongs to Research alone.

    So the set is `supplied_doc`, which has no minter anywhere in production and
    which the plan records as such — joined by `causal_analysis`, for the same
    reason and deliberately: `DOC 07 §11` refuses to offer a causal tool before a
    compatible dataset exists, so F14 registered the lane and offered no operator
    that can mint it. An agent that gained one would have to be named here.
    """
    from app import evidence

    claimable: set[str] = set()
    for name in A.AGENTS:
        claimable |= A.profile(name).may_claim
    lanes = set(evidence.Lane.__args__)
    unclaimed = lanes - claimable
    assert unclaimed == {"supplied_doc", "causal_analysis"}, (
        f"{sorted(unclaimed)} belong to no agent. `project_context` is owned by the "
        "Knowledge Curator; supplied documents have no live minter and causal estimates "
        "remain deliberately unavailable until a compatible dataset exists.")


# ── the wiring: the agent rides the span F2 already emits ─────────────────

def test_a_recorded_operation_carries_the_agent_that_owns_its_operator(monkeypatch):
    """`DOC 14` W9's gate is that specialisation improves success and efficiency
    against the single-loop baseline, which is a per-agent reading of `DOC 08 §11`'s
    seven trajectory metrics. It is computable only if the span says which agent.

    A lookup, not a decision: F1 was already recording the operator.
    """
    from app import otel
    from app.cognition import task_graph, turn_tasks

    task_graph.init_db()
    seen: list[dict] = []
    monkeypatch.setattr(otel, "record",
                        lambda name, **attrs: seen.append({"name": name, **attrs}))

    root = turn_tasks.open_turn(conversation_id="c-agent", owner="o", message="q")
    assert root
    turn_tasks.record_operation(root, tool="evaluate_change", ok=True,
                                conversation_id="c-agent", owner="o")
    recorded = [s for s in seen if s["name"] == otel.TASK]
    assert recorded and recorded[-1]["agent"] == "design"
    assert recorded[-1]["operator"] == "EXACT_RECALC"


def test_a_tool_belonging_to_no_operator_carries_no_agent(monkeypatch):
    """Six live tools map to no operator. A false agent on a span is worse than none,
    for the same reason F1 gave about `operator_id`: a trace is worth less than nothing
    once it is confidently wrong."""
    from app import otel
    from app.cognition import task_graph, turn_tasks

    task_graph.init_db()
    seen: list[dict] = []
    monkeypatch.setattr(otel, "record",
                        lambda name, **attrs: seen.append({"name": name, **attrs}))

    root = turn_tasks.open_turn(conversation_id="c-none", owner="o", message="q")
    turn_tasks.record_operation(root, tool="remember", ok=True,
                                conversation_id="c-none", owner="o")
    recorded = [s for s in seen if s["name"] == otel.TASK]
    assert recorded[-1]["agent"] == "none"
    assert recorded[-1]["operator"] == "none"


def test_the_agent_attribute_is_a_label_and_not_a_payload():
    """`DOC 08 §6`: a span attribute is a label. Six names from a closed set are safe
    under every privacy mode; a free string would not be."""
    from app import otel

    assert "agent" in otel.SUMMARY_ATTRIBUTES
    for name in A.AGENTS:
        assert len(name) < otel.MAX_VALUE_CHARS


def test_a_profile_that_disagrees_with_the_routing_is_refused():
    """Found by breaking the mapping on purpose: moving an operator to `synthesis` in
    `_OWNER` left `agent_for` routing there while `may_claim` said synthesis claimed
    nothing, because that profile declares `operators=()` as a literal rather than a
    derivation. Two answers to one question, and the coverage check above could not see
    it — every operator was still assigned exactly once.
    """
    original = dict(A._OWNER)
    A._OWNER["EXACT_RECALC"] = "synthesis"
    try:
        with pytest.raises(RuntimeError, match="disagrees with the routing|profile lists"):
            A.validate()
    finally:
        A._OWNER.clear()
        A._OWNER.update(original)
