"""Shadow mode, and the F3 gate it makes measurable.

`DOC 14` Wave 3's exit criterion is a comparison: the solver must improve contract
completion and reduce tool misuse without raising critical regressions. None of those
three is a claim anyone can check until the planner runs beside the loop, so these
tests are about the comparison being honest — including about what it cannot say.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from app import brain, conversations, events, jobs_runner, main, otel
from app.cognition import planner, shadow, turn_tasks
from app.settings import settings


@pytest.fixture(autouse=True)
def _tracing_off():
    otel.reset_for_test(exporter="none")
    yield
    otel.reset_for_test(exporter="none")


# ── mapping observed tools onto operators ────────────────────────────────────

def test_observed_tools_map_to_operators():
    mapped, unmapped = shadow.observed_operators(
        ["read_file", "search_knowledge", "evaluate_change"])
    assert mapped == ("READ_CELL", "RETRIEVE_STANDARD", "EXACT_RECALC")
    assert unmapped == ()


def test_a_tool_with_no_operator_stays_visible_rather_than_being_folded_in():
    """Folding it into the nearest operator would report a disagreement that is
    really a vocabulary gap."""
    mapped, unmapped = shadow.observed_operators(
        ["read_file", "remember", "read_result", "export_answer"])
    assert mapped == ("READ_CELL",)
    assert unmapped == ("remember", "read_result", "export_answer")


def test_a_repeated_tool_appears_once_in_first_call_order():
    mapped, _ = shadow.observed_operators(
        ["search_knowledge", "read_file", "search_knowledge"])
    assert mapped == ("RETRIEVE_STANDARD", "READ_CELL")


def test_an_empty_tool_name_is_not_an_unmapped_tool():
    mapped, unmapped = shadow.observed_operators(["", None, "read_file"])
    assert mapped == ("READ_CELL",) and unmapped == ()


# ── the comparison ───────────────────────────────────────────────────────────

def test_a_turn_that_discharged_its_contract_has_nothing_left_to_plan():
    """The outcome the whole programme is aiming at, and it is not a failure."""
    c = shadow.compare(
        intent_signals={"certification_intent": True}, has_workbook=True,
        tool_names=["read_file", "check_compliance", "search_knowledge"],
        admitted_lanes=["file_graph", "corpus"])
    assert c.route == "compliance"
    assert c.planned == () and c.unmet == ()
    assert "complete" in c.notes[0]
    assert "CHECK_COMPLIANCE" in c.observed


def test_an_obligation_left_open_shows_up_as_planned_and_not_run():
    """The contract-completion half of Wave 3's gate.

    A turn that answered a compliance question off the workbook alone never cited the
    standard, whatever its prose said.
    """
    c = shadow.compare(
        intent_signals={"certification_intent": True}, has_workbook=True,
        tool_names=["read_file", "check_compliance"],
        admitted_lanes=["file_graph"])
    assert c.unmet == ("the_limit",)
    assert c.planned == ("RETRIEVE_STANDARD",)
    assert c.planned_not_run == ("RETRIEVE_STANDARD",)
    assert c.agreed == ()


def test_a_tool_no_obligation_asked_for_shows_up_as_unplanned():
    """Wave 3's tool-misuse number — a question, not an accusation."""
    c = shadow.compare(
        intent_signals={}, has_workbook=True,
        tool_names=["read_file", "compare_files", "audit_file"],
        admitted_lanes=[])
    assert "COMPARE_WORKBOOKS" in c.run_not_planned
    assert "audit_file" in c.unmapped_tools, (
        "a tool outside the algebra is not tool misuse, it is a vocabulary gap")


def test_agreement_is_reported_without_being_called_correctness():
    c = shadow.compare(
        intent_signals={"optimization": True}, has_workbook=True,
        tool_names=["evaluate_change"], admitted_lanes=[])
    assert c.route == "optimization"
    assert c.planned == ("EXACT_RECALC",)
    assert c.agreed == ("EXACT_RECALC",)
    assert c.planned_not_run == () and c.run_not_planned == ()


def test_the_planned_cost_is_carried_so_it_can_be_compared():
    c = shadow.compare(
        intent_signals={"optimization": True}, has_workbook=True,
        tool_names=[], admitted_lanes=[])
    assert c.planned_cost_s > 50.0, (
        "an optimisation plan costs a real recalculation and the shadow must say so")

    cheap = shadow.compare(
        intent_signals={}, has_workbook=True, tool_names=[], admitted_lanes=[])
    assert cheap.planned_cost_s < c.planned_cost_s


def test_an_unsolvable_route_says_so_instead_of_reporting_an_empty_plan(monkeypatch):
    """Silence and "nothing to do" must not look the same."""
    from app.cognition import solver

    def explode(_plan, **_kw):
        raise solver.Unsolvable("nothing implemented mints ['x']")

    monkeypatch.setattr(solver, "solve", explode)
    c = shadow.compare(intent_signals={}, has_workbook=True,
                       tool_names=["read_file"], admitted_lanes=[])
    assert c.unsolvable and "mints" in c.unsolvable
    assert c.planned == ()
    assert "unsolvable" in c.summary()


def test_the_summary_is_one_line_and_names_the_numbers():
    c = shadow.compare(
        intent_signals={"certification_intent": True}, has_workbook=True,
        tool_names=["read_file"], admitted_lanes=["file_graph"])
    text = c.summary()
    assert "compliance" in text and "planned" in text and "cost~" in text
    assert "\n" not in text


@pytest.mark.parametrize("intent", planner.INTENTS)
def test_every_route_produces_a_comparison_rather_than_raising(intent):
    """A shadow that can raise is a shadow that can cost a turn its answer."""
    signals = {
        "explanation": {},
        "compliance": {"certification_intent": True},
        "cross_source": {},
        "project_context": {"project_context": True},
        "research": {"supplier_research": True},
        "optimization": {"optimization": True},
    }[intent]
    c = shadow.compare(intent_signals=signals,
                       has_workbook=(intent != "cross_source"),
                       tool_names=["read_file"], admitted_lanes=[])
    assert isinstance(c, shadow.Comparison)
    assert c.summary()


# ── the spans F2 declared and nothing emitted ────────────────────────────────

def test_the_shadow_emits_the_two_spans_f2_left_unemitted():
    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)
    c = shadow.compare(
        intent_signals={"certification_intent": True}, has_workbook=True,
        tool_names=["read_file"], admitted_lanes=["file_graph"])
    shadow.record(c, turn_id="t1", task_id="k1")

    names = [s.name for s in otel.exported_spans()]
    assert otel.ROUTE in names and otel.PLAN in names
    attrs = {s.name: dict(s.attributes or {}) for s in otel.exported_spans()}
    assert attrs[otel.ROUTE]["arx.task_intent"] == "compliance"
    assert attrs[otel.ROUTE]["turn_id"] == "t1"
    assert attrs[otel.PLAN]["arx.evidence_contract"] == "the_limit"


def test_recording_a_shadow_never_raises(monkeypatch):
    """It is an observation. A turn is the product."""
    def explode(*_a, **_k):
        raise RuntimeError("exporter on fire")

    monkeypatch.setattr(otel, "record", explode)
    c = shadow.compare(intent_signals={}, has_workbook=True,
                       tool_names=[], admitted_lanes=[])
    shadow.record(c, turn_id="t1")      # must not raise


def test_recording_with_tracing_off_is_a_no_op():
    c = shadow.compare(intent_signals={}, has_workbook=True,
                       tool_names=[], admitted_lanes=[])
    shadow.record(c, turn_id="t1")
    assert otel.exported_spans() == ()


# ── the wiring, and what it must not touch ───────────────────────────────────

def test_the_durable_turn_records_a_shadow_after_answer_and_job_done(
        tmp_path, monkeypatch):
    """A blocked shadow cannot hold the answer, parent status or user job list."""
    owner = "alice@example.com"
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "shadow.sqlite3"))
    monkeypatch.setattr(conversations, "_conn", None)
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    entered = threading.Event()
    release = threading.Event()
    roots = []

    async def answer(history, ctx=None, *, request_id=None):
        yield events.text("Durable answer")
        yield events.done(usage={"prompt": 1, "completion": 1})

    def slow_shadow(root_id, **kwargs):
        roots.append(root_id)
        entered.set()
        assert release.wait(10), "test shadow was never released"
        return "recorded"

    monkeypatch.setattr(brain, "stream_reply", answer)
    monkeypatch.setattr(turn_tasks, "record_shadow", slow_shadow)
    with TestClient(main.app) as client:
        try:
            response = client.post(
                "/ask/jobs", json={"message": "shadow after answer"},
                headers={"X-Platform-Owner": owner})
            assert response.status_code == 200, response.text
            body = response.json()
            assert entered.wait(10), "shadow was not dispatched"
            parent_id = body["job"]["id"]
            cid = body["conversation_id"]
            assert conversations.get_job(parent_id)["status"] == conversations.JOB_DONE
            assert [m["content"] for m in conversations.messages(cid)] == [
                "shadow after answer", "Durable answer"]
            output = client.get(
                f"/jobs/{parent_id}/output?timeout_ms=0",
                headers={"X-Platform-Owner": owner}).json()
            assert output["status"] == conversations.JOB_DONE
            shadows = [j for j in conversations.list_jobs(None, conversation_id=cid)
                       if j["name"] == jobs_runner.JOB_AGENT_TURN_SHADOW]
            assert len(shadows) == 1
            assert shadows[0]["status"] == conversations.JOB_RUNNING
            assert shadows[0]["args"]["after_job_id"] == parent_id
            visible = client.get(
                "/jobs", headers={"X-Platform-Owner": owner}).json()["jobs"]
            assert all(j["name"] != jobs_runner.JOB_AGENT_TURN_SHADOW
                       for j in visible)
            assert client.get(
                f"/jobs/{shadows[0]['id']}",
                headers={"X-Platform-Owner": owner}).status_code == 404
        finally:
            release.set()
        assert jobs_runner.drain(10)
        assert len(roots) == 1
    if conversations._conn is not None:
        conversations._conn.close()
    conversations._conn = None


def test_the_agent_loop_does_not_import_the_planner():
    """`DOC 01 §40` keeps the answer path unchanged; `DOC 03 §13` R3 keeps the solver
    in shadow. Both say the loop must not consult it yet."""
    from pathlib import Path

    brain = (Path(__file__).resolve().parents[1] / "app" / "brain.py").read_text(
        encoding="utf-8")
    for forbidden in ("cognition.planner", "cognition.solver", "cognition import planner",
                      "cognition import solver"):
        assert forbidden not in brain, (
            f"brain.py references {forbidden} — the solver is in shadow in this wave, "
            "and a loop that consults it is a loop whose behaviour changed")
