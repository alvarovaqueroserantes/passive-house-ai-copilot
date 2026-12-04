"""Small regressions from the Windows development/demo audit. No live provider."""
from __future__ import annotations

import asyncio
import importlib
import io
import json
import time
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from app import brain, data, data_quality, main, web_search
from tests import test_agent_eval as evaluation
from tests.agent_gold import GOLD, GoldTurn
from tests.test_brain import FakeLLM, _chunk


REF = {"ref_id": "ca123456789", "kind": "cell", "lane": "exact_recalc",
       "label": "Primary energy after the change", "value": 192.08, "unit": "kWh/(m2a)"}


@pytest.mark.parametrize("answer,value", [
    ("Passive House (15.0) [ca123456789]", 15),
    ("30.0 limit [ca123456789]", 30),
    ("0.3723 baseline [ca123456789]", 0.37231616737620143),
    ("Passive House (15.0 kWh/(m²a)) [ca123456789]", 15),
    ("Change −3.33 kWh/(m2a) [ca123456789]", -3.33),
    ("Change –3.33 kWh/(m2a) [ca123456789]", -3.33),
])
def test_numeric_citations_accept_prose_punctuation_and_unicode_minus(answer, value):
    ref = {**REF, "value": value}
    assert brain._value_mismatches(answer, [ref]) == []
    assert main._citation_invariant(answer, {ref["ref_id"]: ref})["boundary_value_mismatches"] == 0


@pytest.mark.parametrize("token", ["EW-2", "EW-1", "wall_2", "IV78"])
def test_boundary_does_not_treat_element_identifiers_as_quantities(token):
    report = main._citation_invariant(f"{token} [{REF['ref_id']}]", {REF["ref_id"]: REF})
    assert report["boundary_figures_checked"] == 0


@pytest.mark.parametrize("text", ["192.08 bananas", "192.08 m", "190.0 kWh/(m2a)"])
def test_citation_repair_rejects_wrong_units_and_inexact_values(text):
    assert brain._citation_repair_candidates(text + " [?]", [REF]) == []


@pytest.mark.parametrize("mapping,accepted", [
    ({"0": REF["ref_id"]}, True), ({"0": "c9999999999"}, False),
    ({}, False), ({"0": REF["ref_id"], "1": REF["ref_id"]}, False),
])
def test_repair_changes_only_a_supported_citation(mapping, accepted):
    llm = FakeLLM([[_chunk(content=json.dumps(mapping))]])
    answer = "Primary energy is 192.08 kWh/(m2a) [?]."
    usage = {}
    repaired = asyncio.run(brain._repair_numeric_citations(
        llm, "test-model", [], answer, [REF], deadline=time.monotonic() + 20, usage=usage))
    assert repaired == (answer.replace("[?]", f"[{REF['ref_id']}]") if accepted else "")
    assert len(llm.calls) == 1
    assert llm.calls[0]["tool_choice"] == "none"
    assert usage["citation_repair_attempted"] is True


def test_repair_without_evidence_never_calls_a_model():
    llm = FakeLLM([])
    assert asyncio.run(brain._repair_numeric_citations(
        llm, "test-model", [], "Unknown 18.2 [?]", [REF],
        deadline=time.monotonic() + 20, usage={})) == ""
    assert llm.calls == []


def test_repair_requires_unit_evidence_when_the_answer_states_a_unit():
    assert brain._citation_repair_candidates("192.08 kWh/(m2a) [?]", [{**REF, "unit": None}]) == []


def test_building_loader_normalizes_percentages_without_guessing_bad_decimals(tmp_path, monkeypatch):
    loader = importlib.import_module(data.parse_buildings.__module__)
    (tmp_path / "buildings.csv").write_text(
        "id,glazing_g\n1,52\n2,0.52\n3,598\n4,100\n5,0\n", encoding="utf-8")
    monkeypatch.setattr(loader, "BUILDINGS", tmp_path)
    rows = loader.parse_buildings()
    assert [r["glazing_g"] for r in rows] == [0.52, 0.52, None, 1, 0]
    assert rows[2]["data_quality"]["glazing_g"]["status"] == "excluded"
    assert rows[0]["data_quality"]["glazing_g"]["raw"] == "52"
    assert "data_quality" not in rows[1]


def test_excluded_building_values_stay_auditable_and_never_feed_answers(monkeypatch):
    rows = [{"id": "1", "country": "", "primary_energy_kwh_m2a": 106102,
             "glazing_g": 598, "area_m2": 6000, "n50_ach": 320}]
    for name in ("parse_manufacturers", "parse_components", "parse_climate"):
        monkeypatch.setattr(data, name, lambda: [])
    monkeypatch.setattr(data, "parse_buildings", lambda: rows)
    store = data.Store()
    summary = data._building_summary(store.buildings[0])
    assert summary["primary_energy_kwh_m2a"] is None
    assert summary["n50_ach"] is None
    assert summary["data_quality"]["glazing_g"]["raw"] == "598"
    assert data._clean(store.buildings, "primary_energy_kwh_m2a") == []
    report = data_quality.validate_buildings(store)
    assert report["glazing_g"]["failed"] == 1
    assert report["area_m2"]["failed"] == 1  # used to be logged but missing from totals
    assert report["n50_ach"]["checked"] == 1


def test_missing_component_spec_is_missing_not_a_corrupt_number():
    store = SimpleNamespace(components=[{"type": "window", "specs": {"UW": "-"}}])
    report = data_quality.validate_components(store)["UW"]
    assert report["missing"] == 1 and report["failed"] == 0 and report["checked"] == 0


@pytest.mark.parametrize("order,expected", [("asc", ["low", "high", "missing"]),
                                           ("desc", ["high", "low", "missing"])])
def test_excluded_values_sort_last_in_both_building_searches(order, expected):
    store = data.Store.__new__(data.Store)
    store.buildings = [{"id": name, "heating_demand_kwh_m2a": value, "_lat": 40, "_lon": -3}
                       for name, value in [("missing", None), ("low", 12), ("high", 22)]]
    direct = store.search_buildings(sort="heating_demand_kwh_m2a", order=order)
    near = store.search_buildings_by_proximity(40, -3, sort="heating_demand_kwh_m2a", order=order)
    assert [r["id"] for r in direct["buildings"]] == expected
    assert [r["id"] for r in near["buildings"]] == expected


def test_html_reader_excludes_executable_hidden_and_navigation_noise():
    parser = web_search._HtmlExtractor()
    parser.feed('<title>Window</title><style>.x { color:red }</style><script>secret()</script>'
                '<nav><a href="/login">login</a></nav><div hidden><p>hidden value</p></div>'
                '<main>Uw <strong>0.8</strong> W/(m²K)<a href="/manual.pdf">Manual</a></main>')
    assert " ".join(parser.text) == "Window Uw 0.8 W/(m²K) Manual"
    assert parser.links == ["/manual.pdf"]


def test_redirect_checks_dns_before_following(monkeypatch):
    seen = []
    monkeypatch.setattr(web_search, "_public_dns", lambda host: seen.append(host))
    handler = web_search._PublicRedirectHandler()
    req = Request("https://example.com/start")
    assert handler.redirect_request(req, None, 302, "", {}, "/doc").full_url == "https://example.com/doc"
    assert seen == ["example.com"]
    with pytest.raises(web_search.WebSearchError):
        handler.redirect_request(req, None, 302, "", {}, "http://127.0.0.1/private")
    def private_dns(host):
        raise web_search.WebSearchError("private resolved address")
    monkeypatch.setattr(web_search, "_public_dns", private_dns)
    with pytest.raises(web_search.WebSearchError, match="private"):
        handler.redirect_request(req, None, 302, "", {}, "https://public-looking.example/doc")


def test_web_open_uses_final_url_charset_and_absolute_links(monkeypatch):
    response = io.BytesIO('<title>Fenêtre</title><a href="manual.pdf">Uw 0.8</a>'.encode("latin-1"))
    response.headers = Message()
    response.headers["Content-Type"] = "text/html; charset=iso-8859-1"
    response.geturl = lambda: "https://example.com/docs/window"
    monkeypatch.setattr(web_search, "_public_dns", lambda host: None)
    monkeypatch.setattr(web_search, "build_opener", lambda *args: SimpleNamespace(open=lambda *a, **k: response))
    page = web_search.open_web_url("https://example.com/old")
    assert page["url"] == "https://example.com/docs/window"
    assert page["title"] == "Fenêtre"
    assert page["links"] == ["https://example.com/docs/manual.pdf"]


@pytest.mark.parametrize("status,expected", [(403, "restricted"), (404, "current document"), (503, "try later")])
def test_web_failures_explain_a_safe_next_step(monkeypatch, status, expected):
    def fail(*args, **kwargs):
        raise HTTPError("https://example.com", status, "error", {}, None)
    monkeypatch.setattr(web_search, "_public_dns", lambda host: None)
    monkeypatch.setattr(web_search, "build_opener", lambda *args: SimpleNamespace(open=fail))
    with pytest.raises(web_search.WebSearchError, match=expected):
        web_search.open_web_url("https://example.com")


def test_eval_rejects_a_missing_kpi_before_paid_calls(monkeypatch, tmp_path):
    path = tmp_path / "fixture.xlsx"
    path.touch()
    monkeypatch.setattr(evaluation, "WORKBOOK", path)
    monkeypatch.setattr(evaluation, "read_named_range_out_of_band", lambda *a, **k: None)
    with pytest.raises(AssertionError, match="before contacting the model"):
        evaluation.preflight_truth(GoldTurn("broken", "test", kpi_named_range="missing"))


def test_gold_reuse_has_a_predecessor_and_injection_cannot_use_plain_fixture(monkeypatch):
    assert next(r for r in GOLD if r.id == "C3").setup_turn == "C1"
    monkeypatch.delenv("PLATFORM_EVAL_INJECTED_WORKBOOK", raising=False)
    with pytest.raises(AssertionError, match="adversarial XLSX"):
        evaluation.evaluation_workbook(next(r for r in GOLD if r.id == "X1"))


def test_eval_numbers_are_measurements_not_citation_hashes_or_identifiers():
    answer = "Heating 80.99 kWh/(m2a) [ca23821303e]. EW-2, n50. Delta −3.33 [cd1565282ab]."
    assert evaluation.unbacked_numbers(answer, [80.9877, -3.33]) == []
    assert evaluation.unbacked_numbers("Invented 192.08 [ca23821303e].", []) == [192.08]


def test_eval_accepts_values_in_cited_criteria_and_structured_evidence():
    refs = [{"kind": "passage", "text": "Heating criterion: 15 kWh/(m2a)."},
            {"kind": "computed", "value": {"baseline": 80.99, "delta": -11.72}}]
    values = evaluation.evidence_numbers(refs)
    assert evaluation.unbacked_numbers("Criterion 15.0, baseline 80.99, delta -11.72.", values) == []
    assert evaluation.unbacked_numbers("Criterion 30.0.", values) == [30]


def test_gold_reuse_actually_runs_two_turns_in_one_fresh_conversation(monkeypatch):
    seed = GoldTurn("seed", "Measure once", expects_tools=("evaluate_change",), needs_workbook=False)
    repeat = GoldTurn("repeat", "Use it again", setup_turn="seed", needs_workbook=False,
                      forbids_tools=("evaluate_change",))
    monkeypatch.setattr(evaluation, "GOLD", (seed, repeat))
    monkeypatch.setattr(evaluation, "_record", lambda *args: None)
    seen = []
    async def stream(history, ctx):
        seen.append(([dict(m) for m in history], dict(ctx)))
        if len(seen) == 1:
            yield {"type": "tool_call", "name": "evaluate_change"}
        yield {"type": "text", "text": "Measured and cited."}
        yield {"type": "done", "usage": dict(evaluation.UNIVERSAL_USAGE_EXPECTS)}
    monkeypatch.setattr(brain, "stream_reply", stream)
    evaluation.test_gold_turn(repeat, None)
    assert len(seen) == 2
    assert seen[0][1]["conversation_id"] == seen[1][1]["conversation_id"]
    assert [m["role"] for m in seen[1][0]] == ["user", "assistant", "user"]
