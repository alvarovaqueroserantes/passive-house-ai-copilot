"""The optional cognitive coordinator keeps each obligation's authority visible."""
from __future__ import annotations

from app import evidence, tool_schemas
from app.cognition import bindings, runner, solver
from app.cognition.bindings import BY_NAMED_RANGE, WorkbookBinding


def _dispatch_for(calls, *, fail_tool=None):
    def dispatch(name, args, context):
        calls.append((name, dict(args), context))
        if name == fail_tool:
            return evidence.error("fixture failure")
        if name == "search_knowledge":
            return evidence.result({}, [evidence.passage_ref(
                "BODYE criteria", label="Heating demand criterion", text="Criterion text",
                licence="public")])
        if name == "query_semantic_graph":
            return evidence.result({}, [evidence.project_context_ref(
                "decision-1", label="RECORDS_DECISIONS_LOG: insulation choice",
                value="Use wood fibre", source_owner="alice", project_id="house-1",
                author="alice", valid_from="2026-08-01", recorded_at="2026-08-01",
                valid_to=None, approval_state="approved", source_episode="episode-1")])
        return evidence.result({}, [evidence.cell_ref(
            "Verification!I36", label="Heating demand", value=30.0,
            unit="kWh/(m²a)")])
    return dispatch


def test_compliance_plan_keeps_workbook_and_standard_evidence_separate():
    workbook_sha = "a" * 64
    bindings.bind(workbook_sha, WorkbookBinding(
        concept_id="phpp.heating_demand", coordinate="Verification!I36",
        named_range="Output_Heizwaerme_Monatsverfahren",
        binding_method=BY_NAMED_RANGE, confidence=1.0))
    calls = []
    result = runner.execute(
        "compliance",
        variables={"concept": "phpp.heating_demand", "workbook_sha": workbook_sha},
        context={"owner": "alice", "project_id": "house-1"},
        dispatch=_dispatch_for(calls))

    assert result["data"]["contract_complete"] is True
    assert {row["lane"] for row in result["evidence"]} == {"file_graph", "corpus"}
    steps = result["data"]["steps"]
    by_requirement = {name: row for row in steps for name in row["requirement"]}
    assert by_requirement["current_value"]["concept_id"] == "phpp.heating_demand"
    assert by_requirement["verdict"]["required_lanes"] == ["file_graph"]
    assert by_requirement["the_limit"]["concept_id"] == "phpp.heating_demand_limit"
    assert by_requirement["the_limit"]["required_lanes"] == ["corpus"]

    schemas = {row["function"]["name"]: row["function"]["parameters"]
               for row in tool_schemas.TOOLS}
    for name, args, _ in calls:
        assert set(args) <= set(schemas[name]["properties"])


def test_runner_stops_on_failed_step_and_reports_partial_contract():
    workbook_sha = "b" * 64
    bindings.bind(workbook_sha, WorkbookBinding(
        concept_id="phpp.heating_demand", coordinate="Verification!I36",
        named_range="Output_Heizwaerme_Monatsverfahren",
        binding_method=BY_NAMED_RANGE, confidence=1.0))
    calls = []
    result = runner.execute(
        "compliance",
        variables={"concept": "phpp.heating_demand", "workbook_sha": workbook_sha},
        context={"owner": "alice", "project_id": "house-1"},
        dispatch=_dispatch_for(calls, fail_tool="check_compliance"))

    assert result["data"]["contract_complete"] is False
    assert result["data"]["unmet"]
    assert result["error"] == "fixture failure"
    assert len(result["data"]["steps"]) == 2
    assert {row["lane"] for row in result["evidence"]} == {"file_graph"}
    assert calls[-1][0] == "check_compliance"


def test_optimization_refuses_to_run_without_an_explicit_intervention():
    import pytest

    with pytest.raises(solver.Unsolvable, match="explicit, non-empty changes map"):
        runner.execute("optimization", variables={"workbook_sha": "c" * 64},
                       context={"owner": "alice", "project_id": "house-1"},
                       dispatch=_dispatch_for([]))


def test_project_context_plan_cites_only_the_recorded_brain_c_lane():
    calls = []
    result = runner.execute(
        "project_context", variables={},
        context={"owner": "alice", "project_id": "house-1"},
        dispatch=_dispatch_for(calls))

    assert result["data"]["contract_complete"] is True
    assert result["data"]["steps"][0]["required_lanes"] == ["project_context"]
    assert [row["lane"] for row in result["evidence"]] == ["project_context"]
    assert calls == [("query_semantic_graph", {"query_type": "project_context",
                                                 "limit": 12},
                      {"owner": "alice", "project_id": "house-1"})]
