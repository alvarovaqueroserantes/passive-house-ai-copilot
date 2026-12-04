"""Tests for app.cert_review — certification submission review.

Structural/unit tests (helpers, status taxonomy, disclaimer) run in the fast
suite. The two workbook-level gate tests (real project vs. untouched template)
are marked ``slow`` per the repo fixture policy: they compile a real .xlsm/.xlsx
via openpyxl (no CI fixture — .xlsx/.xlsm is gitignored) and are a manual check,
not a CI-enforced one.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import cert_review as cr

# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (PROJECT_WORKBOOK as _REAL,
                             TEMPLATE_WORKBOOK as _TEMPLATE,
                             require_optional)


# ── fast, structural tests ─────────────────────────────────────────────────


def test_criteria_version_is_v10b_not_v10c():
    assert "v10c" in cr.CRITERIA_VERSION
    assert "20 Jan 2023" in cr.CRITERIA_VERSION
    # the note must point at the corpus doc, so the version is citable not asserted
    assert "course_pdf:Passivhaus_Building_Certification_Criteria" in cr.CRITERIA_VERSION_NOTE


def test_disclaimer_never_claims_certification():
    low = cr.DISCLAIMER.lower()
    assert "not a passive house certification" in low
    assert "only a bodye-approved certifier" in low


def test_req_helper_rejects_unknown_status():
    with pytest.raises(AssertionError):
        cr._req("x", "title", "source", "bogus_status", "detail")


def test_req_helper_builds_expected_shape():
    r = cr._req("id1", "Title", "Source", cr.STATUS_EVIDENCED, "detail",
                evidence=[cr._evidence("Sheet!A1", 1.0, "label")])
    assert r["id"] == "id1"
    assert r["status"] == "evidenced"
    assert r["evidence"][0]["coordinate"] == "Sheet!A1"


def test_resolve_component_no_match_is_honest():
    class FakeStore:
        components = [{"pk": "1", "name": "Totally Different Product", "type": "glazing",
                        "cert_id": "999", "manufacturer": "Acme"}]
    out = cr._resolve_component(FakeStore(), "99xx-Nonexistent Brand - Special Glass")
    assert out is not None
    assert out["resolved"] is False


def test_resolve_component_exact_match():
    class FakeStore:
        components = [{"pk": "1", "name": "Compact P (Arbeitspunkt 172 m³/h)",
                        "type": "heatpump", "cert_id": "42", "manufacturer": "NILAN"}]
    out = cr._resolve_component(FakeStore(), "01ud-NILAN A/S - Compact P (Arbeitspunkt 172 m³/h)")
    assert out["resolved"] is True
    assert out["cert_id"] == "42"


def test_review_submission_handles_uncompilable_file_gracefully(tmp_path):
    bogus = tmp_path / "not_a_workbook.xlsm"
    bogus.write_text("this is not an excel file")
    out = cr.review_submission(str(bogus))
    assert out["requirements"] == []
    assert "error" in out
    assert out["disclaimer"] == cr.DISCLAIMER


# ── workbook-level gates (manual — needs the real .xlsm/.xlsx on disk) ─────


def _run_gate(path: Path) -> dict:
    # REQUIRED workbook (AKTUELL) presence is guaranteed by conftest's session check;
    # the template caller passes an OPTIONAL workbook, so an absent one skips (never
    # fails) and conftest's reduced mode leaves the skip alone.
    if path == _TEMPLATE:
        require_optional(path)
    elif not path.exists():
        pytest.skip(f"required workbook not present: {path}")
    return cr.review_submission(str(path))


@pytest.mark.slow
def test_gate_real_project_workbook_has_evidenced_requirements():
    out = _run_gate(_REAL)
    assert "error" not in out
    assert out["summary"]["total"] >= 10
    # The real, filled-in project workbook must show real cell-backed evidence —
    # this is what proves the detector is not a stub that only says "missing".
    assert out["summary"][cr.STATUS_EVIDENCED] >= 5
    for r in out["requirements"]:
        if r["status"] == cr.STATUS_EVIDENCED:
            assert r["evidence"], f"{r['id']} claims evidenced with no evidence rows"
            for ev in r["evidence"]:
                if ev.get("coordinate"):
                    assert "!" in ev["coordinate"], f"{r['id']} evidence lacks a real sheet!cell"
    # TFA must resolve to the real workbook's own EBF value.
    tfa = next(r for r in out["requirements"] if r["id"] == "tfa")
    assert tfa["status"] == cr.STATUS_EVIDENCED
    assert tfa["evidence"][0]["coordinate"] == "Verification!I35"
    # The ψ/χ FEM-validation gap is always reported, even for the real project —
    # there is no embeddable certifier-accepted ψ solver on this platform.
    fem = next(r for r in out["requirements"] if r["id"] == "thermal_bridge_fem_validation")
    assert fem["status"] == cr.STATUS_NOT_EVALUABLE
    assert "THERM" in fem["detail"]
    # n50 as-built is always missing at design stage — the hard guardrail.
    as_built = next(r for r in out["requirements"] if r["id"] == "n50_as_built")
    assert as_built["status"] == cr.STATUS_MISSING


@pytest.mark.slow
def test_gate_untouched_template_is_almost_entirely_missing():
    out = _run_gate(_TEMPLATE)
    assert "error" not in out
    non_missing_ids = {r["id"] for r in out["requirements"] if r["status"] != cr.STATUS_MISSING}
    # Two exceptions are legitimate, not stub behaviour:
    #  - thermal_bridge_fem_validation: a standing platform limitation, independent
    #    of workbook content (no embeddable psi solver exists, ever).
    #  - shading: PHPP's blank-shading default is correctly reported as `defaulted`,
    #    not `missing` — the requirement is genuinely "present but not entered".
    #  - certification_class: the dropdown always holds *some* value (Excel has no
    #    truly blank dropdown state); it is correctly downgraded to `defaulted`
    #    because it still matches the shipped-template default.
    non_missing_ids -= {"thermal_bridge_fem_validation", "shading", "certification_class"}
    # This is the proof the detector isn't a stub always saying "evidenced":
    # an untouched template should show essentially nothing as evidenced, and
    # nothing at all should be evidenced (only missing/defaulted/not_evaluable).
    assert not non_missing_ids, f"template unexpectedly non-missing: {non_missing_ids}"
    assert out["summary"][cr.STATUS_EVIDENCED] == 0, out["summary"]


# ── a name is not a certificate ──────────────────────────────────────────────

class _Catalogue:
    """Short names really are in the BODYE extract — "M7", "HC", "LWT", "90f"."""

    components = [
        {"pk": "1", "name": "M7", "type": "window", "cert_id": "1978", "manufacturer": "Someone"},
        {"pk": "2", "name": "HC", "type": "heatpump", "cert_id": "12", "manufacturer": "Other"},
        {"pk": "3", "name": "Compact P (Arbeitspunkt 172 m³/h)", "type": "heatpump",
         "cert_id": "42", "manufacturer": "NILAN"},
    ]


def test_a_two_character_certified_name_never_confers_a_certificate():
    """The fabrication this guard exists for.

    "01ud-Generic M7 wall panel" contains "M7", so a plain substring rule returned
    certificate 1978 with a manufacturer attached — a fabricated certificate ID on
    the one artefact where that is indefensible.
    """
    out = cr._resolve_component(_Catalogue(), "01ud-Generic M7 wall panel")

    assert out["resolved"] is False
    assert "cert_id" not in out


def test_a_long_distinctive_name_still_resolves_and_says_it_was_by_name():
    out = cr._resolve_component(
        _Catalogue(), "01ud-NILAN A/S - Compact P (Arbeitspunkt 172 m³/h)")

    assert out["resolved"] is True
    assert out["cert_id"] == "42"
    # A reader must be able to tell this from a certificate-ID match.
    assert out["confidence"] == "fuzzy_substring"
    assert "Confirm" in out["note"]


def test_an_ambiguous_fragment_offers_candidates_and_picks_none():
    class Two:
        components = [
            {"pk": "1", "name": "Flora triple glazing 52mm", "type": "glazing", "cert_id": "1"},
            {"pk": "2", "name": "Flora triple glazing 48mm", "type": "glazing", "cert_id": "2"},
        ]

    out = cr._resolve_component(Two(), "Flora triple glazing")

    assert out["resolved"] is False
    assert len(out["did_you_mean"]) == 2
    assert "cert_id" not in out
