"""Offline negative controls for the final answer publication boundary.

The checker covers unresolved citations and the existing conservative adjacent
number/ref grammar. It is deliberately NOT a proof of all prose or arithmetic.
"""
from __future__ import annotations

import json
import hashlib
from pathlib import Path

import pytest

from app import brain, evidence
from tests.test_brain import (  # noqa: F401 -- pytest fixtures are deliberately imported
    _chunk, _clean_carry, _read_file_data, _tc, ask as scripted_ask, store,
)


@pytest.fixture
def ask(scripted_ask, store):
    """Every stream has a real isolated conversation, including its turn log."""
    def run(rounds, *, ctx=None, **kwargs):
        context = ({"file_path": __file__} if ctx is None else dict(ctx))
        if not context.get("conversation_id"):
            context["conversation_id"] = store.create("Publication", owner="test-owner")["id"]
        return scripted_ask(rounds, ctx=context, **kwargs)
    return run


def _ref():
    return evidence.cell_ref("Verification!I36", label="Heating demand", value=57.5,
                             unit="kWh/(m2a)")


def _dispatch(*args, **kwargs):
    return evidence.result(_read_file_data(
        kpis=[("heating", "Verification!I36", "Heating demand", 57.5)]), [_ref()])


def _answer_events(result):
    return [event["text"] for event in result if event["type"] == "text"]


def _assert_blocked(result, *, mismatch=0, unknown=0, source="model"):
    texts = _answer_events(result)
    assert len(texts) == 1
    assert texts[0] and "150.0" not in texts[0] and "[?]" not in texts[0]
    assert not brain._CITATION_RE.search(texts[0])
    usage = result[-1]["usage"]
    assert usage["answer_publication_blocked"] is True
    assert usage["answer_source"] == "integrity_fallback"
    assert usage["attempted_answer_source"] == source
    assert usage["citation_value_mismatches"] == mismatch
    assert usage["unresolved_citations"] == unknown
    assert usage["published_citation_value_mismatches"] == 0
    assert usage["published_unresolved_citations"] == 0
    return usage


@pytest.mark.parametrize("figure,unit,reason", [
    ("150.0", "kWh/(m2a)", None),
    ("57.5", "m", "unit_mismatch"),
    ("57.5", "bananas", "unit_unknown"),
])
def test_contradicted_candidate_never_reaches_any_text_event(ask, figure, unit, reason):
    rid = _ref().ref_id
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=f"The heating demand is {figure} {unit} [{rid}].")],
    ], dispatch=_dispatch)
    usage = _assert_blocked(result, mismatch=1)
    assert usage["citation_value_mismatch_details"][0]["figure"] == float(figure)
    if reason:
        assert usage["citation_value_mismatch_details"][0]["reason"] == reason
    assert len(llm.calls) == 2, "containment must not buy an unbounded repair loop"


@pytest.mark.parametrize("citation,unknown", [("[cdeadbeef01]", 1), ("[?]", 0)])
def test_unresolved_marker_is_withheld_even_without_a_numeric_claim(ask, citation, unknown):
    llm, result = ask([[_chunk(content=f"The supporting source is {citation}.")]])
    usage = _assert_blocked(result, unknown=unknown)
    assert usage["answer_publication_unresolved_markers"] == 1
    assert len(llm.calls) == 1


def _bound_reading():
    from app import claim_binding
    path = str(Path(__file__).resolve())
    ctx = {"owner": "test-owner", "project_id": None, "file_id": "fixture",
           "file_path": path, "material_context": {"owner": "test-owner", "project_id": None,
           "workbooks": {"fixture": hashlib.sha256(Path(path).read_bytes()).hexdigest()}}}
    result = claim_binding.bind_result("read_file", _dispatch(),
                                      claim_binding.capture(ctx, path, "fixture"))
    return ctx, result, result["evidence"][0]["ref_id"]


def test_valid_legacy_answer_is_rendered_from_bound_facts(ask):
    ctx, reading, rid = _bound_reading()
    text = f"The heating demand is 57.5 kWh/(m2a) [{rid}]."
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=text)],
    ], dispatch=lambda *args: reading, ctx=ctx)
    published = _answer_events(result)[0]
    assert "57.5" in published and "Heating demand" in published and f"[{rid}]" in published
    assert result[-1]["publication"]["status"] == "partial"
    assert result[-1]["publication"]["claims"][0]["value"] == "57.5"
    assert result[-1]["usage"]["answer_publication_blocked"] is False
    assert result[-1]["usage"]["published_citation_value_mismatches"] == 0
    assert len(llm.calls) == 2


def test_valid_citation_only_repair_still_publishes_same_number(ask):
    ctx, reading, rid = _bound_reading()
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content="The heating demand is 57.5 kWh/(m2a) [cdeadbeef01].")],
        [_chunk(content=json.dumps({"0": rid}))],
    ], dispatch=lambda *args: reading, ctx=ctx)
    assert result[-1]["publication"]["claims"][0]["value"] == "57.5"
    assert f"[{rid}]" in _answer_events(result)[0]
    assert result[-1]["usage"]["citation_repair_original_unknown"] == 1
    assert result[-1]["usage"]["answer_publication_blocked"] is False
    assert len(llm.calls) == 3


def test_failed_citation_repair_is_not_published(ask):
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content="The heating demand is 57.5 kWh/(m2a) [cdeadbeef01].")],
        [_chunk(content="{}")],
    ], dispatch=_dispatch)
    _assert_blocked(result, unknown=1)
    assert len(llm.calls) == 3


@pytest.mark.parametrize("fallback", [False, True])
def test_recovery_and_platform_fallback_share_the_boundary(ask, monkeypatch, fallback):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    monkeypatch.setattr(brain, "MAX_STALL_RETRIES", 0)
    wrong = f"The heating demand is 150.0 kWh/(m2a) [{_ref().ref_id}]."

    async def closing(*args, **kwargs):
        return "" if fallback else wrong

    monkeypatch.setattr(brain, "_closing_pass", closing)
    if fallback:
        # A future formatter bug must not acquire immunity merely because the
        # platform, rather than the model, wrote the candidate.
        monkeypatch.setattr(brain, "_fallback_text", lambda brief: wrong)
    _, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(reasoning="Compose the result.", finish_reason="length")],
    ], dispatch=_dispatch)
    assert any(event["type"] == "tool_result" and event["name"] == "read_file" and event["ok"]
               for event in result), "this fixture must actually gather its numeric evidence"
    _assert_blocked(result, mismatch=1, source="ledger_fallback" if fallback else "recovery")


def test_language_rewrite_is_checked_after_it_replaces_the_draft(ask):
    rid = _ref().ref_id
    llm, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=f"Die Heizlast beträgt 57,5 kWh/(m2a) [{rid}].")],
        [_chunk(content=f"The heating demand is 150.0 kWh/(m2a) [{rid}].")],
    ], dispatch=_dispatch)
    _assert_blocked(result, mismatch=1)
    assert result[-1]["usage"]["language_fixed"] is True
    assert len(llm.calls) == 3


def test_cut_turn_ledger_close_is_not_exempt_from_publication(ask, monkeypatch):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    wrong = f"The heating demand is 150.0 kWh/(m2a) [{_ref().ref_id}]."
    monkeypatch.setattr(brain, "_brief", lambda *args, **kwargs: wrong)
    _, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content="The baseline is available. Now let me run the sweep")],
    ], dispatch=_dispatch)
    _assert_blocked(result, mismatch=1, source="model+ledger_close")


def test_platform_closeout_cannot_bypass_reference_resolution(ask, monkeypatch):
    monkeypatch.setattr(brain, "MAX_ROUNDS", 2)
    monkeypatch.setattr(brain, "_brief", lambda *args, **kwargs: "The supporting source is [cdeadbeef01].")
    _, result = ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content="The baseline is available. Now let me run the sweep")],
    ], dispatch=_dispatch)
    _assert_blocked(result, unknown=1, source="model+ledger_close")


def test_carried_evidence_is_checked_without_claiming_it_was_published(ask, store):
    cid = store.create("Carry", owner="test-owner")["id"]
    context = {"conversation_id": cid, "file_path": __file__}
    ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=f"The heating demand is 57.5 kWh/(m2a) [{_ref().ref_id}].")],
    ], dispatch=_dispatch, ctx=context)
    _, result = ask([[_chunk(content=f"The heating demand is 150.0 kWh/(m2a) [{_ref().ref_id}].")]],
                    ctx=context)
    _assert_blocked(result, mismatch=1)
    assert result[-1]["usage"]["carried_citations"] == 0
    assert result[-1]["ledger"] == []


def test_spanish_containment_is_honest_and_in_the_users_language(ask):
    _, result = ask([[_chunk(content="La fuente de la demanda es [cdeadbeef01].")]],
                    history=[{"role": "user", "content": "¿Cuál es la demanda de calefacción del edificio?"}])
    _assert_blocked(result, unknown=1)
    text = _answer_events(result)[0]
    assert "verific" in text.lower() and brain._detect_lang(text) == "es"
    assert "guardado" not in text.lower() and "recalculado" not in text.lower()


def test_rejected_plan_is_neither_approvable_nor_durable(ask, store):
    cid = store.create("Plan", owner="publication-owner")["id"]
    plan = "# Plan\nThe supporting source is [cdeadbeef01]."
    _, result = ask([[_chunk(tool_calls=[_tc(0, "plan", brain.EXIT_PLAN_MODE,
                                           json.dumps({"plan": plan}))])]],
                    ctx={"conversation_id": cid, "plan_mode": True})
    _assert_blocked(result, unknown=1)
    assert result[-1].get("review") is None
    assert not brain.known_plan(cid).get("plan")


def test_legitimate_hypothetical_plan_keeps_approval_flow(ask, store):
    cid = store.create("Plan", owner="publication-owner")["id"]
    plan = "# Plan\nTest an insulation alternative; measure before claiming an improvement."
    _, result = ask([[_chunk(tool_calls=[_tc(0, "plan", brain.EXIT_PLAN_MODE,
                                           json.dumps({"plan": plan}))])]],
                    ctx={"conversation_id": cid, "plan_mode": True})
    assert _answer_events(result)[0].endswith(plan)
    assert _answer_events(result)[0] == plan
    assert result[-1]["publication"]["status"] == "unverified"
    assert result[-1].get("review") == brain.REVIEW_PLAN
    assert brain.known_plan(cid)["plan"] == _answer_events(result)[0]


# ── Brain C: a recorded project statement is a QUALITATIVE material claim ────────
#
# C1-a. A ``project_context`` ref (a decision, an assumption, a target the team
# recorded) publishes as a citable QUALITATIVE claim — it may state WHAT THE
# PROJECT RECORDED, never what the workbook computes. The bright line: it can
# answer "what did we decide our airtightness target was?" and can NEVER be used
# to assert "my heating demand is X"; that authority stays workbook/exact_recalc.

from app.material_claims import descriptor_for_ref, finalize_answer  # noqa: E402

_PC_CTX = {"owner": "alice", "project_id": "proj-a", "workbooks": {}}


def _pc_ref(value, *, label="decisions_log: recorded", record_id="fact-1",
            owner="alice", project="proj-a"):
    return evidence.project_context_ref(
        record_id, label=label, value=value, source_owner=owner,
        project_id=project, author=owner, valid_from="2026-09-01T00:00:00Z",
        valid_to=None, recorded_at="2026-09-02T00:00:00Z",
        approval_state="candidate_external", source_episode="ep-1").to_dict()


def _publish_fact(row, ctx=_PC_CTX):
    claim_id = descriptor_for_ref(row, ctx)["claim_id"]
    proposal = json.dumps({"platform_result": 1,
                           "items": [{"kind": "fact", "claim_id": claim_id}]})
    return finalize_answer(proposal, [row], ctx, "", "en")


def test_gc1_1_a_numeric_project_statement_is_recorded_never_measured():
    """G-C1.1 — a numeric value + a KPI-like label stays a RECORDED STATEMENT and
    never renders with workbook/measured exactness.

    Break-on-purpose: give the ``project_context`` branch of
    ``material_claims.descriptor_for_ref`` a workbook authority (e.g.
    ``authority="workbook_recalculated"``) and this test goes red.
    """
    row = _pc_ref("15.0", label="Heating demand target")
    claim = descriptor_for_ref(row, _PC_CTX)
    assert claim is not None
    assert claim["authority"] == "recorded_project_statement"
    assert claim["authority"] not in {"workbook_recalculated", "workbook_cached",
                                      "derived", "structured_reference"}
    # the number is carried as quoted recorded text — never as a measured value
    assert claim["quote"] == "15.0" and "value" not in claim

    published = _publish_fact(row)
    assert published["status"] == "validated"
    assert "Recorded project statement" in published["rendered_text"]
    assert "Recalculated workbook value" not in published["rendered_text"]
    assert "Workbook cached value" not in published["rendered_text"]


def test_gc1_4_a_recorded_statement_publishes_qualitatively_but_states_no_kpi():
    """G-C1.4 — strict material mode. A recorded statement is selectable as a
    ``fact`` and renders with its qualitative authority; the same ref can never be
    used to assert a KPI number — that is withheld, and a derivation over it is
    blocked."""
    row = _pc_ref("n50 target 0.45 1/h", label="decisions_log: n50 target 0.45 1/h")

    # (1) selectable as a fact; rendered as the qualitative recorded statement
    published = _publish_fact(row)
    assert published["status"] == "validated"
    assert published["claims"][0]["authority"] == "recorded_project_statement"
    assert "Recorded project statement" in published["rendered_text"]
    assert "n50 target 0.45 1/h" in published["rendered_text"]

    # (2) used to assert a measured KPI in prose — the KPI figure is WITHHELD
    rid = row["ref_id"]
    withheld = finalize_answer(f"The heating demand is 15.0 kWh/(m2a) [{rid}].",
                               [row], _PC_CTX, "", "en")
    codes = {item["code"] for item in withheld["unresolved"]}
    assert "UNTYPED_CANDIDATE_WITHHELD" in codes
    assert "15.0" not in withheld["rendered_text"]
    assert withheld["status"] == "partial"

    # (3) and it can never be DERIVED into a measured number
    row2 = _pc_ref("assume 2.8 m floor height", label="assumptions: floor height",
                   record_id="fact-2")
    ids = [descriptor_for_ref(item, _PC_CTX)["claim_id"] for item in (row, row2)]
    blocked = finalize_answer(
        json.dumps({"platform_result": 1, "items": [
            {"kind": "derive", "operation": "difference", "input_claim_ids": ids}]}),
        [row, row2], _PC_CTX, "", "en")
    assert blocked["status"] == "blocked" and blocked["claims"] == []


def _overheating_margin_refs():
    """`toolkit.read_file`'s overheating refs: value, fallback limit, and the margin."""
    value_ref = evidence.cell_ref("Verification!I40", label="Overheating Frequency",
                                  value=0.273972602739726, unit="%")
    limit_ref = evidence.record_ref(
        "platform BODYE Classic fallback limits", "overheating_frequency_pct",
        label="Overheating Frequency fallback limit (not from workbook)", value=10.0, unit="%")
    margin_ref = evidence.computed_ref(
        "kpi_limit_minus_value", label="Overheating Frequency margin (limit minus value)",
        inputs=[limit_ref, value_ref], value=10.0 - 0.273972602739726, unit="%")
    return [value_ref, limit_ref, margin_ref]


def _margin_turn(ask, question, answer):
    refs = _overheating_margin_refs()
    payload = _read_file_data(
        kpis=[("overheating", "Verification!I40", "Overheating Frequency", 0.273972602739726)])
    return ask([
        [_chunk(tool_calls=[_tc(0, "read", "read_file", "{}")])],
        [_chunk(content=answer.format(rid=refs[-1].ref_id))],
    ], dispatch=lambda *args, **kwargs: evidence.result(payload, refs),
        history=[{"role": "user", "content": question}])


@pytest.mark.parametrize("question,answer", [
    ("¿Cuál es el margen de sobrecalentamiento?",
     "El margen de frecuencia de sobrecalentamiento es 9,726 % [{rid}]."),
    ("Wie groß ist die Überhitzungsmarge?",
     "Die Marge der Überhitzungshäufigkeit ist 9,726 % [{rid}]."),
])
def test_a_decimal_comma_in_the_answer_language_is_not_withheld(ask, question, answer):
    """Agent eval v2 (2026-09-30), C2-es/C2-de: "9,726 %" read as 9726, answer withheld."""
    llm, result = _margin_turn(ask, question, answer)
    usage = result[-1]["usage"]
    assert usage["citation_value_mismatches"] == 0, usage.get("citation_value_mismatch_details")
    assert usage["answer_source"] != "integrity_fallback"
    assert "9,726" in _answer_events(result)[0]


@pytest.mark.parametrize("question,answer,stated", [
    # The same shape, wrong: read as 9.126 and compared, not skipped.
    ("¿Cuál es el margen de sobrecalentamiento?",
     "El margen de frecuencia de sobrecalentamiento es 9,126 % [{rid}].", 9.126),
    ("Wie groß ist die Überhitzungsmarge?",
     "Die Marge der Überhitzungshäufigkeit ist 9,5 % [{rid}].", 9.5),
    # English keeps the grouping reading: an English reader sees 9726 %.
    ("What is the overheating margin?",
     "The overheating frequency margin is 9,726 % [{rid}].", 9726.0),
])
def test_a_wrong_figure_is_still_withheld_in_every_language(ask, question, answer, stated):
    llm, result = _margin_turn(ask, question, answer)
    usage = _assert_blocked(result, mismatch=1)
    assert usage["citation_value_mismatch_details"][0]["figure"] == pytest.approx(stated)
