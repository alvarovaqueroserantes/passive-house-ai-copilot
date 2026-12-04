"""Executable T3 contract: model selections, server facts, one publication record."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

from app import evidence
from app.material_claims import (
    build_catalog, descriptor_for_ref, finalize_answer, validate_stored_publication,
)
from tests.test_toolkit import workbook  # noqa: F401 — real tool producer's fixture


CTX = {"owner": "alice", "project_id": "project-a", "workbooks": {"file-a": "a" * 64}}


def cell(value="20.5", *, field="heating", unit="kWh/(m2a)", scenario="baseline",
         exact=False, label="Heating demand", coordinate="Verification!I36"):
    row = evidence.cell_ref(coordinate, label=label, value=value, unit=unit,
                            exact=exact, group_id=scenario, field=field).to_dict()
    row["material_binding"] = {
        "owner": "alice", "project_id": "project-a", "file_id": "file-a",
        "workbook_hash": "a" * 64, "scenario_id": scenario,
        "calculation_id": "calc-run" if exact else "calc-" + scenario, "calculation_version": "test-v1",
        "tool": "evaluate_change" if exact else "read_file",
    }
    return row


def finish(items, refs, *, analysis=None, questions=None, user_text="", locale="en"):
    proposal = {"platform_result": 1, "items": items}
    if analysis is not None:
        proposal["analysis"] = analysis
    if questions is not None:
        proposal["questions"] = questions
    return finalize_answer(json.dumps(proposal), refs, CTX, user_text, locale)


def selection(row, context=CTX):
    return {"kind": "fact", "claim_id": descriptor_for_ref(row, context)["claim_id"]}


def codes(publication):
    return {item["code"] for item in publication["unresolved"]}


def test_valid_fact_is_rendered_from_trusted_subject_value_unit_and_identity():
    row = cell()
    result = finish([selection(row)], [row])
    assert result["status"] == "validated"
    assert "Heating demand" in result["rendered_text"]
    assert "20.5" in result["rendered_text"]
    assert "kWh/(m2a)" in result["rendered_text"]
    assert "baseline" in result["rendered_text"]
    assert result["claims"][0]["context"]["workbook_hash"] == "a" * 64
    assert result["claims"][0]["authority"] == "workbook_cached"
    assert validate_stored_publication(result, result["rendered_text"], [row]) == result


def test_carry_presentation_badge_does_not_change_snapshot_or_reject_a_valid_reuse():
    row = cell()
    carried = {**row, "carried": True}
    assert descriptor_for_ref(row, CTX) == descriptor_for_ref(carried, CTX)
    result = finish([selection(row)], [row])
    assert validate_stored_publication(result, result["rendered_text"], [carried]) == result


@pytest.mark.parametrize("override,value", [
    ("value", "-20.5"), ("unit", "W/K"), ("subject", "Cooling demand"),
    ("authority", "normative_limit"), ("scenario_id", "improved"),
    ("source", "BODYE"), ("evidence", []),
])
def test_model_cannot_override_any_material_fact(override, value):
    row = cell()
    result = finish([{**selection(row), override: value}], [row])
    assert result["status"] == "blocked"
    assert result["claims"] == []
    assert "INVALID_ITEM" in codes(result)


@pytest.mark.parametrize("change", [
    {"value": "-20.5"}, {"unit": "W/K"}, {"label": "Cooling demand"},
    {"material_binding": {"scenario_id": "improved"}},
])
def test_complete_snapshot_identity_changes_even_if_legacy_ref_id_does_not(change):
    first = cell()
    second = copy.deepcopy(first)
    if "material_binding" in change:
        second["material_binding"].update(change["material_binding"])
    else:
        second.update(change)
    assert first["ref_id"] == second["ref_id"]
    assert descriptor_for_ref(first, CTX)["claim_id"] != descriptor_for_ref(second, CTX)["claim_id"]
    result = finish([selection(first)], [second])
    assert result["status"] == "blocked"
    assert "UNKNOWN_CLAIM" in codes(result)


@pytest.mark.parametrize("key,value", [
    ("owner", "bob"), ("project_id", "project-b"), ("file_id", "file-b"),
    ("workbook_hash", "b" * 64), ("scenario_id", ""),
])
def test_missing_or_mismatched_workbook_binding_is_not_a_validated_claim(key, value):
    row = cell()
    row["material_binding"][key] = value
    assert descriptor_for_ref(row, CTX) is None
    assert build_catalog([row], CTX) == {}


def test_absent_binding_and_incomplete_recalculation_are_not_upgraded():
    row = cell()
    row.pop("material_binding")
    assert descriptor_for_ref(row, CTX) is None
    exact = cell(exact=True)
    exact["material_binding"].pop("calculation_id")
    assert descriptor_for_ref(exact, CTX) is None


def test_quotation_is_attributed_source_text_not_an_inferred_normative_limit():
    row = evidence.web_ref("https://example.org", label="Manufacturer claim",
                           text="Our declared value is 15 W/K.", value=15, unit="W/K",
                           content_hash="b" * 64).to_dict()
    result = finish([selection(row)], [row])
    claim = result["claims"][0]
    assert claim["authority"] == "source_quotation"
    assert claim["quote"] == row["text"]
    assert "value" not in claim
    assert "quotation" in result["rendered_text"].lower()
    assert "Manufacturer claim" in result["rendered_text"]


def _project_statement(value="n50 target 0.45 1/h", *, owner="alice",
                       project="project-a", label="decisions_log: n50 target 0.45 1/h",
                       record_id="fact-1"):
    return evidence.project_context_ref(
        record_id, label=label, value=value, source_owner=owner,
        project_id=project, author=owner, valid_from="2026-09-01T00:00:00Z",
        valid_to=None, recorded_at="2026-09-02T00:00:00Z",
        approval_state="candidate_external", source_episode="ep-1").to_dict()


def test_project_context_is_a_recorded_statement_not_a_measured_or_normative_result():
    """Brain C — the recorded team statement is an attributed QUALITATIVE claim.

    It mirrors the supplied-document quotation contract: an authority of its own,
    the recorded text carried as a quote, no measured ``value`` field, and a
    stored publication that round-trips against its own ledger.
    """
    row = _project_statement()
    result = finish([selection(row)], [row])
    claim = result["claims"][0]
    assert claim["authority"] == "recorded_project_statement"
    assert claim["quote"] == "n50 target 0.45 1/h"
    assert "value" not in claim
    assert "Recorded project statement" in result["rendered_text"]
    assert "n50 target 0.45 1/h" in result["rendered_text"]
    assert "Recalculated workbook value" not in result["rendered_text"]
    assert validate_stored_publication(result, result["rendered_text"], [row]) == result


def test_supplied_input_is_exact_user_text_and_never_a_measured_result():
    result = finish([{"kind": "input", "quote": "120 m²"}], [],
                    user_text="Assume an area of 120 m² for this example.")
    assert result["status"] == "validated"
    assert result["claims"][0]["authority"] == "supplied_input"
    assert result["claims"][0]["value"] == "120"
    assert result["claims"][0]["unit"] == "m²"
    assert "user" in result["rendered_text"].lower()
    assert "not measured" in result["rendered_text"].lower()


@pytest.mark.parametrize("quote", ["121 m²", "120 m² and 30 W/K", "NaN W/K"])
def test_input_forgery_or_ambiguous_number_is_rejected(quote):
    result = finish([{"kind": "input", "quote": quote}], [], user_text="120 m² and 30 W/K")
    assert result["status"] == "blocked"


@pytest.mark.parametrize("user_text", ["Assume 2–5 W/K.", "Use ≤5 W/K.", "Use ±5 W/K.", "Use ≈5 W/K."])
def test_supplied_scalar_cannot_discard_a_range_bound_or_uncertainty(user_text):
    result = finish([{"kind": "input", "quote": "5 W/K"}], [], user_text=user_text)
    assert result["status"] == "blocked"


def test_denied_nonworkbook_binding_cannot_gain_quotation_authority():
    row = evidence.web_ref("https://example.org", label="Rejected binding",
                           text="External information", content_hash="b" * 64).to_dict()
    row["material_binding_error"] = "context_mismatch"
    assert descriptor_for_ref(row, CTX) is None


@pytest.mark.parametrize("quote,user_text", [
    ("20 m²", "The input is 120 m²."), ("5", "The input is -5."),
    ("2", "The input is 1.2."), ("20", "The input is 20 m²."),
    ("20 m", "The input is 20 m²."), ("5", "The input is 5e3."),
])
def test_input_substring_cannot_strip_a_sign_digit_exponent_or_unit(quote, user_text):
    result = finish([{"kind": "input", "quote": quote}], [], user_text=user_text)
    assert result["status"] == "blocked"


def test_difference_is_computed_and_publishes_both_exact_inputs():
    before, after = cell("20", exact=True), cell("15", exact=True, scenario="improved")
    ids = [descriptor_for_ref(row, CTX)["claim_id"] for row in [after, before]]
    result = finish([{"kind": "derive", "operation": "difference", "input_claim_ids": ids}],
                    [before, after])
    assert result["status"] == "validated"
    assert len(result["claims"]) == 3
    derived = result["claims"][-1]
    assert derived["value"] == "-5"
    assert derived["unit"] == "kWh/(m2a)"
    assert derived["derivation"]["input_claim_ids"] == ids
    assert all(item in result["rendered_text"] for item in ["baseline", "improved", "20", "15", "-5"])


def test_real_evaluate_change_before_phase_and_after_coordinate_share_quantity(workbook, monkeypatch):
    """Use the real producer, not a made-up matching field on both measurements."""
    from app import toolkit

    ctx = {**workbook.ctx, "owner": "alice", "project_id": "project-a", "file_id": "file-a"}
    ctx["material_context"] = {"owner": "alice", "project_id": "project-a", "workbooks": {
        "file-a": hashlib.sha256(Path(ctx["file_path"]).read_bytes()).hexdigest()}}
    monkeypatch.setattr(toolkit.phpp_bridge, "soffice_available", lambda: True)
    monkeypatch.setattr(toolkit.phpp_graph_eval, "evaluate_design", lambda path, changes, **kwargs: {
        "recalc": {"status": "exact", "baseline_checked": 6},
        "exact_outputs": {"specific_heating_demand": 15.0},
        "baseline_outputs": {"specific_heating_demand": 20.0},
        "deltas": {"specific_heating_demand": -5.0}, "applied": ["n50"], "not_writable": []})
    result = toolkit.dispatch("evaluate_change", {"changes": {"n50": 0.4}}, ctx)
    assert not result.get("error")
    kpis = [row for row in result["evidence"] if row.get("coordinate") == "Verification!I36"]
    before = next(row for row in kpis if row.get("field") == "before")
    after = next(row for row in kpis if not row.get("field"))
    ids = [descriptor_for_ref(row, ctx["material_context"])["claim_id"] for row in [before, after]]
    proposal = json.dumps({"platform_result": 1, "items": [{"kind": "derive", "operation": "percent_change", "input_claim_ids": ids}]})
    publication = finalize_answer(proposal, result["evidence"], ctx["material_context"], "", "en")
    assert publication["status"] == "validated"
    assert publication["claims"][-1]["value"] == "-25"
    assert publication["claims"][-1]["unit"] == "%"
    assert validate_stored_publication(publication, publication["rendered_text"], result["evidence"]) == publication


@pytest.mark.parametrize("operation,values,expected,unit", [
    ("sum", ["0.1", "0.2"], "0.3", "W/K"),
    ("ratio", ["10", "4"], "2.5", "1"),
    ("percent_change", ["20", "15"], "-25", "%"),
])
def test_allowlisted_arithmetic_is_decimal_and_order_is_explicit(operation, values, expected, unit):
    rows = [cell(value, unit="W/K", label=f"Transmission contributor {index}",
                 coordinate=f"Losses!A{index + 1}" if operation != "percent_change" else "Losses!A1",
                 scenario=("baseline" if index == 0 else "improved") if operation == "percent_change" else "baseline",
                 exact=True)
            for index, value in enumerate(values)]
    ids = [descriptor_for_ref(row, CTX)["claim_id"] for row in rows]
    result = finish([{"kind": "derive", "operation": operation, "input_claim_ids": ids}], rows)
    assert result["status"] == "validated"
    assert result["claims"][-1]["value"] == expected
    assert result["claims"][-1]["unit"] == unit


@pytest.mark.parametrize("case", ["zero", "unit", "subject", "unknown", "operator", "scenario_sum"])
def test_unsound_derivation_is_not_published(case):
    first, second = cell("20"), cell("0", label="Second heating value")
    operation = "ratio"
    if case == "unit":
        second["unit"] = "W/K"
        second["value"] = "2"
    elif case == "subject":
        second["field"] = "cooling"
        second["value"] = "2"
    elif case == "operator":
        operation = "eval"
    elif case == "scenario_sum":
        operation = "sum"
        second["material_binding"]["scenario_id"] = "improved"
    ids = [descriptor_for_ref(row, CTX)["claim_id"] for row in [first, second]]
    if case == "unknown":
        ids[1] = "mc_missing"
    result = finish([{"kind": "derive", "operation": operation, "input_claim_ids": ids}], [first, second])
    assert result["status"] == "blocked"
    assert result["claims"] == []


def test_analysis_is_separately_unverified_and_cannot_contain_material_numbers():
    row = cell()
    safe = finish([selection(row)], [row], analysis="Consider comparing the envelope options.")
    assert safe["status"] == "partial"
    assert "unverified" in safe["rendered_text"].lower()
    unsafe = finish([selection(row)], [row], analysis="The reduction is 99 percent.")
    assert unsafe["status"] == "partial"
    assert "99" not in unsafe["rendered_text"]
    assert "UNVERIFIED_NUMERIC_TEXT" in codes(unsafe)


def test_legacy_cited_wrong_subject_and_number_are_withheld_but_real_fact_remains_useful():
    row = cell()
    candidate = f"Cooling demand is -999 W/K [{row['ref_id']}]."
    result = finalize_answer(candidate, [row], CTX, "", "en")
    assert result["status"] == "partial"
    assert "Cooling" not in result["rendered_text"]
    assert "999" not in result["rendered_text"]
    assert "Heating demand" in result["rendered_text"]
    assert "20.5" in result["rendered_text"]
    assert "UNTYPED_CANDIDATE_WITHHELD" in codes(result)


def test_legacy_uncited_arithmetic_is_blocked_not_replaced_by_unrequested_ledger_dump():
    result = finalize_answer("The saving is 20 minus 15 = 10.", [cell()], CTX, "", "en")
    assert result["status"] == "blocked"
    assert result["claims"] == []
    assert "20 minus" not in result["rendered_text"]


def test_legacy_numeric_draft_recovers_only_exact_recalculation_values():
    before = cell("20", exact=True)
    after = cell("15", exact=True, scenario="improved")
    result = finalize_answer(
        "The exact recalculation completed but its narrative was interrupted: 15.",
        [before, after], CTX, "", "en",
    )
    assert result["status"] == "partial"
    assert result["claims"]
    assert all(claim["authority"] == "workbook_recalculated" for claim in result["claims"])
    assert "15" in result["rendered_text"]
    assert "UNTYPED_CANDIDATE_WITHHELD" in codes(result)
    assert "recovered directly from the workbook contract" in " ".join(result["limitations"])


def test_legacy_qualitative_text_remains_usable_but_unverified():
    result = finalize_answer("Which envelope options would you like to compare?", [], CTX, "", "en")
    assert result["status"] == "unverified"
    assert "Which envelope" in result["rendered_text"]
    assert result["claims"] == []


def test_platform_control_notice_is_not_wrongly_certified_or_removed():
    text = "Source 42 is pending confirmation; nothing has been saved."
    result = finalize_answer(text, [], CTX, "", "en", control_kind="knowledge_confirmation")
    assert result["status"] == "unverified"
    assert result["rendered_text"] == text


@pytest.mark.parametrize("locale,prefix", [("en", "Unverified proposed plan"), ("es", "Plan propuesto no verificado")])
def test_plan_keeps_approval_body_but_explicitly_disclaims_material_validation(locale, prefix):
    text = "# Proposal\n\nTry n50 = 0.4; this has not been measured."
    result = finalize_answer(text, [], CTX, "", locale, control_kind="plan")
    assert result["status"] == "unverified"
    assert result["rendered_text"] == text
    assert text in result["rendered_text"]
    assert result["claims"] == []
    assert len(result["limitations"]) == 2


def test_prior_integrity_failure_stays_blocked_at_the_shared_boundary():
    text = "A conflicting figure was withheld."
    result = finalize_answer(text, [], CTX, "", "en", control_kind="integrity_blocked")
    assert result["status"] == "blocked"
    assert result["rendered_text"] == text
    assert result["claims"] == []
    assert "INTEGRITY_CHECK_FAILED" in codes(result)


@pytest.mark.parametrize("case", ["duplicate", "contradictory", "separate_calculation"])
def test_sum_cannot_double_count_a_source_or_mix_conflicting_measurements(case):
    first = cell("0.1", unit="W/K", field="transmission", coordinate="Walls!A1", exact=True)
    second = cell("0.2", unit="W/K", field="transmission", coordinate="Walls!A1",
                  label="Another reading of the same contributor", exact=True)
    if case == "duplicate":
        second = first
    elif case == "separate_calculation":
        second = cell("0.2", unit="W/K", field="transmission", coordinate="Windows!A1", exact=True)
        second["material_binding"]["calculation_id"] = "unrelated-run"
    ids = [descriptor_for_ref(row, CTX)["claim_id"] for row in [first, second]]
    result = finish([{"kind": "derive", "operation": "sum", "input_claim_ids": ids}], [first, second])
    assert result["status"] == "blocked"
    assert result["claims"] == []


@pytest.mark.parametrize("candidate", [
    '{"platform_result":1,"items":[],"value":"99"}',
    '{"platform_result":1,"items":[',
    '{"platform_result":true,"items":[]}',
    json.dumps({"platform_result": 1, "items": [{"kind": "input", "quote": "5"}] * 25}),
])
def test_malformed_or_overlarge_envelope_fails_closed(candidate):
    result = finalize_answer(candidate, [], CTX, "5", "en")
    assert result["status"] == "blocked"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, {"value": 20}])
def test_nonscalar_nonfinite_or_boolean_numeric_refs_are_not_claims(value):
    assert descriptor_for_ref(cell(value), CTX) is None


@pytest.mark.parametrize("tamper", ["text", "value", "status", "evidence", "ledger", "extra"])
def test_stored_publication_is_bound_to_exact_text_and_ledger(tamper):
    row = cell()
    result = finish([selection(row)], [row])
    text, ledger = result["rendered_text"], [copy.deepcopy(row)]
    bad = copy.deepcopy(result)
    if tamper == "text":
        text += " Invented saving is 99 %."
    elif tamper == "value":
        bad["claims"][0]["value"] = "99"
    elif tamper == "status":
        bad["status"] = "unverified"
    elif tamper == "evidence":
        bad["claims"][0]["evidence"][0]["snapshot_hash"] = "bad"
    elif tamper == "ledger":
        ledger[0]["value"] = "99"
    else:
        bad["untrusted_extra"] = True
    assert validate_stored_publication(bad, text, ledger) is None


def test_labels_and_quotations_cannot_inject_markdown_links_or_html():
    row = cell(label='<script>alert()</script> [Fake](https://evil.example)')
    result = finish([selection(row)], [row])
    assert "<script>" not in result["rendered_text"]
    assert "[Fake](" not in result["rendered_text"]


def test_spanish_material_render_and_limitations_are_server_controlled():
    row = cell()
    result = finish([selection(row)], [row], locale="es")
    assert result["status"] == "validated"
    assert "Heating demand" in result["rendered_text"]  # source label is not guessed translation
    assert any("valid" in value.lower() for value in result["limitations"])
