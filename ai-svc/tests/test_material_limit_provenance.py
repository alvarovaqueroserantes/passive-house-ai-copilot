"""A limit's provenance survives publication: never a workbook number, never the standard.

``material_claims.descriptor_for_ref`` is what an answer's figures are finally
published through. A Passive House constant the platform applies because the
workbook states no limit (``limit_source: "bodye_constant"``) must reach the reader
as exactly that — not as a workbook value, and not as the standard itself, which
only the corpus can cite. A limit read from the workbook's own criteria cell
(``limit_source: "workbook"``) keeps its workbook authority and says it is a limit.

The descriptor branches on the typed FIELD, never on the label, and a row without
the field publishes byte-for-byte as before: ``validate_stored_publication``
re-derives every stored claim from its stored ledger and requires equality, so a
change keyed on anything older rows already carry would invalidate history.
"""
from __future__ import annotations

import json

import pytest

from app import evidence, material_claims

OWNER, PROJECT, FILE_ID, WB_HASH = "alice", "project-a", "file-1", "a" * 64
CONTEXT = {"owner": OWNER, "project_id": PROJECT, "workbooks": {FILE_ID: WB_HASH}}
WORKBOOK_BINDING = {"owner": OWNER, "project_id": PROJECT, "tool": "check_compliance",
                    "file_id": FILE_ID, "workbook_hash": WB_HASH, "scenario_id": "baseline",
                    "calculation_id": "cached-1", "calculation_version": "1"}
PLAIN_BINDING = {"owner": OWNER, "project_id": PROJECT, "tool": "check_compliance"}


def _bodye_constant(**overrides):
    row = evidence.record_ref(
        "platform BODYE Classic fallback limits", "peak_heating_load",
        label="peak_heating_load BODYE constant limit (not from workbook)",
        value=10.0, unit="W/m²", limit_source="bodye_constant",
        limit_exactness="not_from_workbook").to_dict()
    row["material_binding"] = dict(PLAIN_BINDING)
    row.update(overrides)
    return row


def _workbook_limit(**overrides):
    row = evidence.cell_ref(
        "Verification!K55", label="per_demand workbook limit", value=75.0,
        unit="kWh/(m²a)", sheet="Verification", limit_source="workbook",
        limit_exactness="exact").to_dict()
    row["material_binding"] = dict(WORKBOOK_BINDING)
    row.update(overrides)
    return row


# ── the BODYE constant ─────────────────────────────────────────────────────────

def test_a_bodye_constant_publishes_its_provenance_and_is_not_a_workbook_value():
    claim = material_claims.descriptor_for_ref(_bodye_constant(), CONTEXT)
    assert claim is not None
    assert claim["authority"] not in {"workbook_cached", "workbook_recalculated"}
    assert claim["limit"] == {"source": "bodye_constant", "exactness": "not_from_workbook"}
    assert claim["value"] == "10" and claim["unit"] == "W/m²"
    stated = " ".join(claim["assumptions"]).lower()
    assert "not from this workbook" in stated
    assert "corpus" in stated, "the claim must say only the corpus cites the standard"


def test_the_rendered_claim_says_so_in_words_in_both_languages():
    for locale in ("en", "es"):
        claim = material_claims.descriptor_for_ref(_bodye_constant(), CONTEXT)
        text = material_claims._render_claim(claim, material_claims._TEXT[locale])
        assert material_claims._TEXT[locale]["bodye_constant_limit"] in text
        assert material_claims._TEXT[locale]["structured_reference"] not in text


def test_a_bodye_constant_dressed_as_a_workbook_cell_is_refused():
    """The one shape that would publish a platform constant as the file's own."""
    row = evidence.cell_ref("Verification!K37", label="peak_heating_load limit",
                            value=10.0, unit="W/m²").to_dict()
    row.update(limit_source="bodye_constant", limit_exactness="not_from_workbook",
               material_binding=dict(WORKBOOK_BINDING))
    assert material_claims.descriptor_for_ref(row, CONTEXT) is None


@pytest.mark.parametrize("overrides", [
    {"limit_exactness": "exact"},           # a constant cannot be an exact workbook read
    {"limit_exactness": None},              # nor silent about it
    {"limit_source": "passive_house_standard"},  # an unknown source is not a source
])
def test_a_malformed_bodye_constant_is_refused(overrides):
    row = _bodye_constant(**overrides)
    row = {k: v for k, v in row.items() if v is not None}
    assert material_claims.descriptor_for_ref(row, CONTEXT) is None


# ── the workbook's own criteria cell ────────────────────────────────────────

def test_a_workbook_limit_keeps_its_workbook_authority_and_says_it_is_a_limit():
    claim = material_claims.descriptor_for_ref(_workbook_limit(), CONTEXT)
    assert claim["authority"] == "workbook_cached"
    assert claim["limit"] == {"source": "workbook", "exactness": "exact"}
    assert claim["subject"]["coordinate"] == "Verification!K55"
    text = material_claims._render_claim(claim, material_claims._TEXT["en"])
    assert material_claims._TEXT["en"]["workbook_limit"] in text


def test_a_selector_dependent_workbook_limit_says_it_is_not_exact():
    claim = material_claims.descriptor_for_ref(
        _workbook_limit(limit_exactness="selector_dependent"), CONTEXT)
    assert claim["limit"]["exactness"] == "selector_dependent"
    text = material_claims._render_claim(claim, material_claims._TEXT["en"])
    assert "selector_dependent" in text


def test_a_workbook_limit_on_a_record_is_refused():
    row = _bodye_constant(limit_source="workbook", limit_exactness="exact")
    assert material_claims.descriptor_for_ref(row, CONTEXT) is None


# ── history is untouched ────────────────────────────────────────────────────

def test_a_row_without_the_field_publishes_exactly_as_before():
    """read_file's fallback ref as every stored ledger holds it: no field, so no
    ``limit`` key and the same claim id — or stored publications stop verifying."""
    legacy = _bodye_constant()
    legacy.pop("limit_source")
    legacy.pop("limit_exactness")
    claim = material_claims.descriptor_for_ref(legacy, CONTEXT)
    assert claim["authority"] == "structured_reference"
    assert "limit" not in claim
    assert claim["assumptions"] == []
    # Byte-for-byte, not just by shape: these claim ids were computed on
    # origin/dev (5092d8f) from the same two rows, before the field existed.
    assert claim["claim_id"] == "mc_ad761d1560e25da85b7bfff260569d6f"
    legacy_cell = _workbook_limit()
    legacy_cell.pop("limit_source")
    legacy_cell.pop("limit_exactness")
    assert (material_claims.descriptor_for_ref(legacy_cell, CONTEXT)["claim_id"]
            == "mc_8ed285cff552b07f56f72e752a17887c")


def test_a_published_bodye_constant_round_trips_through_stored_validation():
    ledger = [_bodye_constant()]
    claim = next(iter(material_claims.build_catalog(ledger, CONTEXT).values()))
    proposal = json.dumps({"platform_result": 1,
                           "items": [{"kind": "fact", "claim_id": claim["claim_id"]}]})
    publication = material_claims.finalize_answer(proposal, ledger, CONTEXT, "", "en")
    assert publication["status"] == "validated"
    assert material_claims._TEXT["en"]["bodye_constant_limit"] in publication["rendered_text"]
    assert material_claims.validate_stored_publication(
        publication, publication["rendered_text"], ledger) == publication


# ── the evidence factories refuse the crossed shapes at the source ──────────

def test_the_factories_refuse_a_crossed_limit_source():
    with pytest.raises(ValueError):
        evidence.cell_ref("Verification!K37", label="x", value=10.0,
                          limit_source="bodye_constant", limit_exactness="not_from_workbook")
    with pytest.raises(ValueError):
        evidence.record_ref("platform BODYE Classic fallback limits", "x", label="x",
                            value=10.0, limit_source="workbook", limit_exactness="exact")


def test_the_new_fields_do_not_move_any_ref_id():
    with_field = evidence.cell_ref("Verification!K55", label="per_demand workbook limit",
                                   value=75.0, limit_source="workbook",
                                   limit_exactness="exact")
    without = evidence.cell_ref("Verification!K55", label="per_demand workbook limit",
                                value=75.0)
    assert with_field.ref_id == without.ref_id
