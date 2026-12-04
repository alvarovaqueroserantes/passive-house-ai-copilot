"""Reference-data publication uses the actual Store → toolkit → claim contract."""
from __future__ import annotations

import json

import pytest

from app import data, material_claims, toolkit


def reference_store():
    # Use real Store query/summary methods, without loading the licensed extract
    # or starting an embedding download. These are their source-record shapes.
    store = object.__new__(data.Store)
    store.components = [{
        "pk": "1109", "cert_id": "1122", "type": "window",
        "name": "106mm Wood-Alu Window", "manufacturer": "Example manufacturer",
        "climate_zone": "Cool, temperate", "certified_since": "Sept. 19, 2019",
        "specs": {"UW": "0.80 W/(m2K)", "Material": "Timber / aluminium"},
    }]
    store.buildings = [{
        "id": "9001", "city": "Madrid", "country": "ES", "object_type": "Residential",
        "construction_type": "Timber", "heating_demand_kwh_m2a": 12.4,
        "cooling_demand_kwh_m2a": 2.8, "primary_energy_kwh_m2a": 49.8,
        "n50_ach": 0.4, "area_m2": 120.0,
        "year_built": 2020, "certified": True,
    }]
    store.climate = [{
        "uid": "ES:0004a", "id": "0004a", "name": "Madrid", "country": "ES",
        "lat": 40.4, "lon": -3.7, "altitude_m": 667.0,
    }]
    store._epw_index = []
    return store


def context():
    return {"owner": "alice", "project_id": "project-a", "material_context": {
        "owner": "alice", "project_id": "project-a", "workbooks": {}}}


def dispatch(monkeypatch, dataset, store=None, **args):
    monkeypatch.setattr(toolkit.data, "get_store", lambda: store or reference_store())
    ctx = context()
    result = toolkit.dispatch("lookup_reference_data", {"dataset": dataset, **args}, ctx)
    assert not result.get("error")
    return result, ctx["material_context"]


def select_and_finish(result, ctx, claim):
    proposal = json.dumps({"platform_result": 1, "items": [{"kind": "fact", "claim_id": claim["claim_id"]}]})
    publication = material_claims.finalize_answer(proposal, result["evidence"], ctx, "", "en")
    assert publication["status"] == "validated"
    assert material_claims.validate_stored_publication(
        publication, publication["rendered_text"], result["evidence"]) == publication
    return publication


@pytest.mark.parametrize("dataset,field,expected,unit", [
    ("buildings", "heating_demand_kwh_m2a", "12.4", "kWh/(m²·a)"),
    ("buildings", "area_m2", "120", "m²"),
    ("buildings", "n50_ach", "0.4", "1/h"),
    ("climates", "altitude_m", "667", "m"),
    ("components", "specs.UW", "0.8", "W/(m2K)"),
])
def test_real_lookup_publishes_typed_source_attributes(monkeypatch, dataset, field, expected, unit):
    result, ctx = dispatch(monkeypatch, dataset)
    row = next(row for row in result["evidence"] if row.get("field") == field)
    catalog = material_claims.build_catalog(result["evidence"], ctx)
    claim = next(claim for claim in catalog.values() if claim["subject"]["key"] == field)
    assert claim["value"] == expected
    assert claim["unit"] == unit
    assert claim["authority"] == "structured_reference"
    assert claim["subject"]["dataset"] == dataset
    assert claim["subject"]["record_id"] == row["record_id"]
    assert field in claim["subject"]["label"]
    select_and_finish(result, ctx, claim)


@pytest.mark.parametrize("dataset", ["buildings", "components", "climates"])
def test_original_record_and_payload_remain_available_as_attributed_snapshot(monkeypatch, dataset):
    result, ctx = dispatch(monkeypatch, dataset)
    record = next(row for row in result["evidence"] if isinstance(row.get("value"), dict))
    expected = toolkit._record_evidence(dataset, result["data"]["rows"][0], 0).to_dict()
    assert record["value"] == expected["value"]
    assert record["record_id"] == expected["record_id"]
    claim = material_claims.descriptor_for_ref(record, ctx)
    assert claim is not None
    assert "quote" in claim and "value" not in claim
    publication = select_and_finish(result, ctx, claim)
    assert record["record_id"] == publication["claims"][0]["subject"]["record_id"]


def test_component_scalar_preserves_exact_observed_text_and_rejects_ambiguous_specs(monkeypatch):
    store = reference_store()
    store.components[0]["specs"].update({
        "Ug": "0.4–0.8 W/(m2K)", "UD": "≤0.8 W/(m2K)",
        "Heat recovery rate": "86%", "Unknown thermal rate": "0.7 W/(m2K)",
        "Efficiency ratio": "0.64", "Sound level of unit": "NaN dB(A)",
    })
    result, _ = dispatch(monkeypatch, "components", store)
    attributes = {row["field"]: row for row in result["evidence"] if row.get("field")}
    assert attributes["specs.UW"]["text"] == "0.80 W/(m2K)"
    assert attributes["specs.Heat recovery rate"]["value"] == "86"
    assert attributes["specs.Heat recovery rate"]["unit"] == "%"
    assert attributes["specs.Efficiency ratio"]["value"] == "0.64"
    assert "unit" not in attributes["specs.Efficiency ratio"]
    assert not {"specs.Ug", "specs.UD", "specs.Unknown thermal rate", "specs.Sound level of unit"} & attributes.keys()
    assert result["data"]["rows"][0]["specs"] == store.components[0]["specs"]


def test_excluded_raw_values_and_boolean_fields_never_become_scalar_measurements(monkeypatch):
    store = reference_store()
    store.buildings[0].update({"heating_demand_kwh_m2a": 12000, "cooling_demand_kwh_m2a": True})
    data.sanitize_building(store.buildings[0])
    result, _ = dispatch(monkeypatch, "buildings", store)
    fields = {row.get("field") for row in result["evidence"]}
    assert "heating_demand_kwh_m2a" not in fields
    assert "cooling_demand_kwh_m2a" not in fields
    assert "certified" not in fields
    assert result["data"]["rows"][0]["data_quality"]


def test_attribute_budget_is_explicit_and_does_not_drop_original_records(monkeypatch):
    store = reference_store()
    store.buildings = [{**store.buildings[0], "id": str(index)} for index in range(30)]
    result, _ = dispatch(monkeypatch, "buildings", store, limit=30)
    attributes = [row for row in result["evidence"] if row.get("field")]
    originals = [row for row in result["evidence"] if not row.get("field")]
    assert len(attributes) == 24
    assert len(originals) == result["data"]["returned"] == 30
    assert all(row.get("field") for row in result["evidence"][:24])
    assert result["data"]["material_attributes"] == {
        "published": 24, "available": 180, "complete": False,
    }


def test_direct_legacy_lookup_does_not_change_record_shape_or_count(monkeypatch):
    store = reference_store()
    monkeypatch.setattr(toolkit.data, "get_store", lambda: store)
    result = toolkit.lookup_reference_data({"dataset": "buildings"}, {})
    assert len(result["evidence"]) == len(result["data"]["rows"]) == 1
    assert isinstance(result["evidence"][0]["value"], dict)
