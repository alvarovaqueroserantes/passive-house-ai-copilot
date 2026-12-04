from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from app import brain, evidence, toolkit
from app.harness import graph_tools as gt


def _session(nodes: dict[str, dict]) -> SimpleNamespace:
    named_ranges = {
        "Flaechen_Waermebrueckeneingabe_Bezeichnung": {
            "cells": ["Areas!Q31", "Areas!Q32"]
        },
        "Flaechen_Waermebrueckeneingabe_Psi": {
            "cells": ["Areas!R31", "Areas!R32"]
        },
        "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge": {
            "cells": ["Areas!P31", "Areas!P32"]
        },
        "Flaechen_Waermebrueckeneingabe_fRsi": {
            "cells": ["Areas!S31", "Areas!S32"]
        },
        "Flaechen_Waermebrueckeneingabe_Bausystem": {
            "cells": ["Areas!T31", "Areas!T32"]
        },
    }
    graph = SimpleNamespace(nodes=nodes)
    return SimpleNamespace(graph=graph,
                           knowledge=SimpleNamespace(named_ranges=named_ranges))


def _nodes() -> dict[str, dict]:
    return {
        "Areas!Q31": {"sheet": "Areas", "value": "wall/roof eaves"},
        "Areas!R31": {"sheet": "Areas", "value": 0.021},
        "Areas!P31": {"sheet": "Areas", "value": 18.6},
        "Areas!S31": {"sheet": "Areas", "value": 0.79},
        "Areas!T31": {"sheet": "Areas", "value": "detail-A"},
        "Areas!Q32": {"sheet": "Areas", "value": "base junction"},
        "Areas!R32": {"sheet": "Areas", "value": 0.034},
        "Areas!P32": {"sheet": "Areas", "value": 7.5},
        "Areas!S32": {"sheet": "Areas", "value": 0.82},
        "Areas!T32": {"sheet": "Areas", "value": "detail-B"},
    }


def test_inspect_thermal_bridges_keeps_values_and_citations_inside_each_group(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "project.xlsx"
    workbook.write_bytes(b"PK")
    monkeypatch.setattr(toolkit, "_session",
                        lambda args, ctx: _session(_nodes()))

    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "project"})

    assert "error" not in result
    data = result["data"]
    assert data["state"] == "complete"
    assert [group["group_id"] for group in data["groups"]] == [
        "thermal_bridge:Areas:31", "thermal_bridge:Areas:32"
    ]

    first = data["groups"][0]
    assert first["fields"]["psi"] == {
        "coordinate": "Areas!R31",
        "value": 0.021,
        "unit": "W/(mK)",
        "ref_id": first["fields"]["psi"]["ref_id"],
    }
    assert first["fields"]["length"]["coordinate"] == "Areas!P31"
    assert first["fields"]["length"]["value"] == 18.6
    assert first["fields"]["length"]["unit"] == "m"
    assert first["fields"]["fRsi"]["value"] == 0.79
    assert first["fields"]["connector"]["value"] == "detail-A"

    contribution = first["fields"]["psi_length_contribution"]
    assert contribution["value"] == pytest.approx(0.3906)
    assert contribution["unit"] == "W/K"
    assert contribution["inputs"] == [
        first["fields"]["psi"]["ref_id"],
        first["fields"]["length"]["ref_id"],
    ]

    refs = {(ref["group_id"], ref["field"]): ref for ref in result["evidence"]}
    assert refs[(first["group_id"], "psi")]["coordinate"] == "Areas!R31"
    assert refs[(first["group_id"], "psi")]["unit"] == "W/(mK)"
    assert refs[(first["group_id"], "length")]["coordinate"] == "Areas!P31"
    assert refs[(first["group_id"], "length")]["unit"] == "m"
    assert refs[(first["group_id"], "psi_length_contribution")]["kind"] == "computed"
    compact = brain._compact_ref(refs[(first["group_id"], "psi")])
    assert compact["group_id"] == first["group_id"]
    assert compact["field"] == "psi"
    from app import tool_spec
    tool_spec.load_specs()
    assert tool_spec.validate(tool_spec.get("inspect_thermal_bridges"), data) == []


def test_inspect_thermal_bridges_reports_an_empty_schedule_without_claiming_missing_data(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "empty.xlsx"
    workbook.write_bytes(b"PK")
    empty = _session({})
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: empty)

    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "empty"})

    assert result["data"] == {
        "state": "empty",
        "groups": [],
        "group_count": 0,
        "source": "workbook",
    }
    assert result["evidence"] == []


def test_inspect_thermal_bridges_marks_missing_fRsi_or_connector_as_partial(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "partial.xlsx"
    workbook.write_bytes(b"PK")
    nodes = _nodes()
    nodes["Areas!S31"]["value"] = None
    nodes["Areas!T31"]["value"] = None
    monkeypatch.setattr(toolkit, "_session",
                        lambda args, ctx: _session(nodes))

    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "partial"})

    assert result["data"]["state"] == "partial"
    assert result["data"]["groups"][0]["state"] == "partial"
    assert "psi_length_contribution" in result["data"]["groups"][0]["fields"]


def test_duplicate_junction_labels_still_have_distinct_grouped_derived_refs(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "duplicate-labels.xlsx"
    workbook.write_bytes(b"PK")
    nodes = _nodes()
    nodes["Areas!Q32"]["value"] = nodes["Areas!Q31"]["value"]
    monkeypatch.setattr(toolkit, "_session",
                        lambda args, ctx: _session(nodes))

    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "duplicate-labels"})

    first = result["data"]["groups"][0]["fields"]["psi_length_contribution"]["ref_id"]
    second = result["data"]["groups"][1]["fields"]["psi_length_contribution"]["ref_id"]
    assert first != second
    assert result["data"]["groups"][0]["fields"]["psi_length_contribution"]["inputs"] != \
        result["data"]["groups"][1]["fields"]["psi_length_contribution"]["inputs"]


def test_certification_review_reuses_the_same_psi_group_evidence_contract(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "certification-review.xlsx"
    workbook.write_bytes(b"PK")
    monkeypatch.setattr(toolkit, "_session",
                        lambda args, ctx: _session(_nodes()))
    monkeypatch.setattr(
        toolkit.cert_review_lib,
        "review_submission",
        lambda path, file_id: {
            "requirements": [{
                "id": "thermal_bridge_schedule",
                "junctions": [{
                    "row": 31,
                    "label": "wall/roof eaves",
                    "psi": 0.021,
                    "psi_coordinate": "Areas!R31",
                    "length_m": 18.6,
                    "length_coordinate": "Areas!P31",
                    "fRsi": 0.79,
                    "fRsi_coordinate": "Areas!S31",
                    "certified_connector_link": "detail-A",
                    "certified_connector_coordinate": "Areas!T31",
                }],
            }],
        },
    )

    result = toolkit.review_certification_submission(
        {}, {"file_path": str(workbook), "file_id": "review"})

    junction = result["data"]["requirements"][0]["junctions"][0]
    assert junction["group_id"] == "thermal_bridge:Areas:31"
    assert junction["field_refs"]["psi"]
    assert junction["field_refs"]["length"]
    assert junction["psi_length_contribution"]["value"] == pytest.approx(0.3906)
    assert any(ref["field"] == "psi" for ref in result["evidence"])


def test_inspect_thermal_bridges_uses_an_explicit_graph_unavailable_state(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "not-compiled.xlsx"
    workbook.write_bytes(b"PK")
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: None)

    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "not-compiled"})

    assert result["info"]["code"] == "GRAPH_NOT_COMPILED"
    assert result["data"] is None
    assert result["evidence"] == []


def test_psi_supplier_routing_starts_with_the_structured_workbook_read():
    question = (
        "Busca fabricantes y proveedores para mejorar los valores PSI de los puentes "
        "termicos de este proyecto"
    )

    ctx = {"file_path": "project.xlsx", "web_mode": "research"}
    intent = brain.classify_turn_intent(question, ctx)
    note = brain._optimization_route_note(question, ctx, brain._tools_for(ctx))

    assert intent["psi_focus"] is True
    assert intent["supplier_research"] is True
    assert intent["certification_intent"] is False
    assert note.index("inspect_thermal_bridges") < note.index("Web Search")
    assert "check_compliance" not in note


def test_psi_supplier_routing_does_not_require_the_word_improve():
    question = "Busca proveedores de componentes para los puentes termicos PSI"

    ctx = {"file_path": "project.xlsx", "web_mode": "research"}
    intent = brain.classify_turn_intent(question, ctx)
    note = brain._optimization_route_note(question, ctx, brain._tools_for(ctx))

    assert intent["psi_focus"] is True
    assert intent["supplier_research"] is True
    assert "PSI RESEARCH ROUTE" in note
    assert note.index("inspect_thermal_bridges") < note.index("Web Search")


def test_knowledge_only_psi_routing_does_not_claim_a_workbook_is_loaded():
    question = "Busca proveedores de componentes para los puentes termicos PSI"

    note = brain._optimization_route_note(
        question, {"web_mode": "research"},
        [schema for schema in toolkit.TOOLS
         if schema["function"]["name"] in {"lookup_reference_data", "web_search"}],
    )

    assert "No workbook is loaded" in note
    assert "Inspect the workbook" not in note


def test_physical_psi_citations_do_not_accept_percentage_scaling():
    ref = evidence.cell_ref(
        "Areas!R31", label="wall/roof eaves psi", value=0.021,
        unit="W/(mK)", group_id="thermal_bridge:Areas:31", field="psi")

    assert brain._value_mismatches(
        f"psi = 0.021 W/(mK) [{ref.ref_id}]", [ref.to_dict()]) == []
    mismatch = brain._value_mismatches(
        f"psi = 2.1 W/(mK) [{ref.ref_id}]", [ref.to_dict()])

    assert mismatch[0]["value"] == 0.021
    assert mismatch[0]["unit"] == "W/(mK)"


def test_terminal_punctuation_is_not_reported_as_an_unknown_unit():
    ref = evidence.cell_ref(
        "Areas!R31", label="wall/roof eaves psi", value=0.021,
        unit="W/(mK)")

    assert brain._value_mismatches(
        f"psi = 0.021. [{ref.ref_id}]", [ref.to_dict()]) == []


def test_group_evidence_validator_catches_a_ref_from_another_group(
    monkeypatch, tmp_path
):
    workbook = tmp_path / "project.xlsx"
    workbook.write_bytes(b"PK")
    monkeypatch.setattr(toolkit, "_session",
                        lambda args, ctx: _session(_nodes()))
    result = toolkit.inspect_thermal_bridges(
        {}, {"file_path": str(workbook), "file_id": "project"})
    data = deepcopy(result["data"])
    first_psi = data["groups"][0]["fields"]["psi"]
    second_psi = data["groups"][1]["fields"]["psi"]
    first_psi["ref_id"] = second_psi["ref_id"]

    faults = toolkit.psi_contract.validate_group_evidence(data, result["evidence"])

    assert any("wrong ref identity" in fault for fault in faults)


def test_psi_supplier_routing_removes_redundant_tools_from_the_turn():
    question = "Busca proveedores para mejorar los valores PSI de los puentes termicos"

    offered = {
        tool["function"]["name"] for tool in brain._tools_for(
            {"file_path": "project.xlsx", "web_mode": "research"}, question)
    }

    assert "inspect_thermal_bridges" in offered
    assert "lookup_reference_data" in offered
    assert "web_search" in offered
    assert not offered.intersection({
        "search_nodes", "find_cells", "locate_concept",
        "list_component_options", "check_compliance",
        "review_certification_submission",
    })


def test_psi_supplier_web_search_requires_workbook_requirements_first():
    result = toolkit.web_search(
        {"query": "thermal bridge suppliers"},
        {
            "web_mode": "research",
            "file_path": "project.xlsx",
            "_turn_intent": {"psi_focus": True, "supplier_research": True},
        },
    )

    assert result["info"]["code"] == "PSI_ROUTE_PREREQUISITE"
    assert result["evidence"] == []


def test_knowledge_only_psi_web_search_is_not_blocked_by_workbook_routing(monkeypatch):
    monkeypatch.setattr(toolkit.web_knowledge, "get_search_cache", lambda key: None)
    monkeypatch.setattr(toolkit.web_search_lib, "configured_provider", lambda: None)
    result = toolkit.web_search(
        {"query": "thermal bridge standard"},
        {
            "web_mode": "research",
            "_turn_intent": {"psi_focus": True, "supplier_research": True},
        },
    )

    assert result.get("info", {}).get("code") != "PSI_ROUTE_PREREQUISITE"


def test_thermal_bridge_catalogue_unavailability_is_typed(monkeypatch):
    monkeypatch.setattr(gt, "_junction_entries", lambda: ([], False))

    result = gt.get_thermal_bridge_data({"junction_id": "module_vertical_timber"}, {})

    assert result["info"]["code"] == "PSI_CATALOGUE_UNAVAILABLE"
    assert "inspect_thermal_bridges" in result["guidance"]
