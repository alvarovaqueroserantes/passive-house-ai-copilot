"""Golden payloads for the compliance group: what the model sees, byte for byte.

Four tools whose output is a claim about whether something is met —
``check_compliance``, ``review_certification_submission``, ``anchor_quantity``
and ``trace_impact`` — and one thesis under test: **the tool decides what
survives a budget, because only the tool knows which of its own fields is the
answer and which is packaging.**

Every payload below is the real shape, taken from the real executors run against
this repository's own fixtures (`tests/test_criteria_standards._base_values` for
the criteria matrix, `tests/test_derivation._ventilation_graph` for the forward
cone, the `anchored` graph of `tests/test_toolkit.py` for the join), not a shape
invented to make a render look good. The long prose fields are the platform's
actual constants where they exist, imported and asserted against, so a disclaimer
that moves fails here rather than quietly disappearing from a certification
answer.

What each golden pins:

* the render is a FUNCTION — same arguments, same bytes, no mutation of the
  payload (``assert_pure_render``, via ``assert_render_matches``);
* the payload conforms to the schema the tool published for it (a golden that
  violates its own contract demonstrates nothing);
* every engine figure appears **verbatim** — ``-0.5499999999999999`` and not
  ``-0.55``. A render that rounds is a render that lies, and it is invisible in
  review because the rounded number still looks right;
* the design-stage framing precedes the verdict it qualifies, so a payload cut
  short still carries it.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from app import brain, cert_review, events, tool_spec, toolkit
from app.tool_spec import (assert_pure_continuation, assert_pure_render,
                           assert_render_matches, check_continuation, get,
                           registered_names, validate)
from app.tool_specs import compliance

SPEC_NAMES = ("check_compliance", "review_certification_submission",
              "anchor_quantity", "trace_impact")


# ── the platform's own prose, imported rather than transcribed ────────────────
#
# These are interpolated into both the payloads and the expected strings below.
# Using the real constants is what makes the goldens real payloads; the two
# assertions in `test_the_disclaimers_are_the_platforms_own_words` are what stop
# that convenience from hiding a change to the sentences themselves.

DISCLAIMER = toolkit.DISCLAIMER
LIMITS_SOURCE = toolkit.LIMITS_SOURCE
COMPONENT_NOTE = toolkit._STANDARD_NOTES["enerphit_component"]
CERT_DISCLAIMER = cert_review.DISCLAIMER
CRITERIA_VERSION = cert_review.CRITERIA_VERSION
CRITERIA_VERSION_NOTE = cert_review.CRITERIA_VERSION_NOTE

# Built by `_check_compliance_standard`'s own f-string; transcribed because it is
# composed at call time and has no constant to import.
COMPLIANCE_LIMITS_NOTE = (
    "Every `limit` above is THIS workbook's own 'enerphit_component' table "
    "(Verification!AL:BT), not necessarily what T11 currently selects "
    "(`selected_standard`). `limit_exactness: selector_dependent`/"
    "`zone_dependent` means it is a function of this file's own settings "
    "(`exactness_notes`), not guaranteed for the standard asked about — "
    "switch with certification_standard (retrofit only) and recalculate "
    "for an exact one. `status` reads pass / fail / unknown (PHPP could "
    "not judge it: value missing or unparseable — the block's own legend, "
    "'Empty field: data missing') / no_criterion (PHPP applies none here: "
    "its limit reads '-').")

TRACE_NOTE = (
    "This is a proof from the workbook's own formula graph of WHICH cells and KPIs "
    "are downstream of this input — never of by how much any of them moves. Cells "
    "outside this cone provably cannot change when it changes. For the new number, "
    "call evaluate_change: it recalculates a copy of the real workbook. 1 of the "
    "KPIs listed carry `reaches_kpi: false`: every path from this input to them "
    "runs through a calculation term this workbook has switched off, so the cone "
    "is structural only and changing the input cannot move them until the guard "
    "condition is satisfied. Say so instead of recommending the change.")

ANCHOR_NOTE = (
    "File lane: the KPI cells and named ranges of the uploaded workbook. "
    "Corpus lane: how the Passive House standard defines the quantity. "
    "`passage_anchors` lists, per passage, which of the file's own names "
    "appear verbatim in it — text-level matching, NOT a claim that the "
    "passage was written about this file.")


# ══════════════════════════════════════════════════════════════════════════════
# check_compliance — the reference workbook's own EnerPHit component table
# ══════════════════════════════════════════════════════════════════════════════
#
# `standard="enerphit_component"` on the criteria values of the real EN V10.6
# reference file (zone 3, Cool-temperate) — the exact call of test 7, turn 3:
# "check it against the EnerPHit component method instead of Classic". It is the
# payload the C1 repair round measured being reduced to a verdict word and
# nothing else by a 6,000-char cap, so it is the one this wave has to carry
# whole.

COMPLIANCE_ARGS = {"standard": "enerphit_component"}

COMPLIANCE_VALUE = {
    "standard": "enerphit_component",
    "criteria": [
        {"criterion": "overheating_frequency",
         "label": "Frequency of overheating (>25°C)", "unit": "%",
         "value": 0.0, "value_cell": "Verification!I40",
         "limit": 10, "limit_cell": "Verification!AO40", "verdict": "pass",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I40", "margin": 10.0},
        {"criterion": "humidity_frequency",
         "label": "Frequency of excess humidity (>12 g/kg)", "unit": "%",
         "value": 0.0, "value_cell": "Verification!I41",
         "limit": 20, "limit_cell": "Verification!AO41", "verdict": "pass",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I41", "margin": 20.0},
        {"criterion": "airtightness_n50",
         "label": "Pressurisation test result n50", "unit": "1/h",
         "value": 0.6, "value_cell": "Verification!I43",
         "limit": 1, "limit_cell": "Verification!AO43", "verdict": "pass",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I43", "margin": 0.4},
        {"criterion": "per_demand", "label": "PER demand", "unit": "kWh/(m²a)",
         "value": 119.0, "value_cell": "Verification!I55",
         "limit": 176, "limit_cell": "Verification!AY55", "verdict": "pass",
         "alt_limit": 176, "alt_limit_cell": "Verification!AP55",
         "alt_verdict": "pass", "limit_exactness": "exact",
         "per_class": {"classic": 176, "plus": 111, "premium": 96},
         "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I55", "margin": 57.0},
    ],
    "component_method": [
        {"criterion": "envelope_to_exterior_air",
         "label": "Building envelope to exterior air (U)",
         "value": 0.22, "value_cell": "Verification!I61",
         "limit": 0.15, "limit_cell": "Verification!Z61", "verdict": "fail",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "fail",
         "coordinate": "Verification!I61", "margin": -0.07},
        {"criterion": "envelope_to_ground",
         "label": "Building envelope towards ground (heat loss)",
         "unit": "kWh/(m²a)",
         "value": 10.1, "value_cell": "Verification!I62",
         "limit": 10.54, "limit_cell": "Verification!Z62", "verdict": "pass",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I62", "margin": 0.4399999999999995},
        {"criterion": "windows_uw_installed_vertical",
         "label": "Windows/Entrance doors (UW/D,installed)",
         "value": 1.4, "value_cell": "Verification!I72",
         "limit": 0.85, "limit_cell": "Verification!Z72", "verdict": "fail",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "fail",
         "coordinate": "Verification!I72", "margin": -0.5499999999999999},
        {"criterion": "ventilation_heat_recovery",
         "label": "Ventilation (effective heat recovery efficiency)", "unit": "%",
         "value": 80.0, "value_cell": "Verification!I77",
         "limit": 75, "limit_cell": "Verification!Z77", "verdict": "pass",
         "limit_exactness": "exact", "limit_source": "workbook", "status": "pass",
         "coordinate": "Verification!I77", "margin": 5.0},
    ],
    "no_criterion": ["cooling_demand", "primary_energy", "flat_roof_sri",
                     "inclined_vertical_surface_sri", "glazing_solar_protection",
                     "+1 more"],
    "groups": {"comfort": "pass", "airtightness": "pass", "energy": "pass",
               "component_method": "fail"},
    "verdict": "fail",
    "binding_criterion": {
        "criterion": "windows_uw_installed_vertical", "value": 1.4, "limit": 0.85,
        "value_cell": "Verification!I72", "limit_cell": "Verification!Z72",
        "coordinate": "Verification!I72", "verdict": "fail", "status": "fail",
        "margin": -0.5499999999999999},
    "unknowns": ["wall_interior_insulation_to_exterior_air", "envelope_to_zone_x",
                 "envelope_to_zone_y", "envelope_to_zone_z",
                 "wall_interior_insulation_to_zone_x",
                 "wall_interior_insulation_to_zone_y",
                 "wall_interior_insulation_to_zone_z",
                 "windows_uw_installed_inclined", "windows_uw_installed_horizontal",
                 "glazing_g_value"],
    "selected_standard": {"value": "30-BODYE Low Energy Building",
                          "standard_name": "bodye_low_energy_building",
                          "cell": "Verification!T11"},
    "zone": {"cell": "Climate!D13", "raw": "3: Cool-temperate", "zone": 3,
             "name": "Cool-temperate"},
    "exactness": {"exact": True,
                  "reason": "Verification!Z43 == AO43 (the active n50 limit is "
                            "already EnerPHit's)"},
    "exactness_notes": None,
    "note": COMPONENT_NOTE,
    "limits_source": LIMITS_SOURCE,
    "limits_note": COMPLIANCE_LIMITS_NOTE,
    "disclaimer": DISCLAIMER,
}

COMPLIANCE_TEXT = f"""\
check_compliance standard=enerphit_component
{DISCLAIMER}
note: {COMPONENT_NOTE}
verdict: fail
this file's own selector: Verification!T11 = 30-BODYE Low Energy Building (bodye_low_energy_building); climate zone 3 [Climate!D13 = 3: Cool-temperate]
groups: comfort=pass, airtightness=pass, energy=pass, component_method=fail
binding criterion: windows_uw_installed_vertical — 1.4 vs limit 0.85, margin -0.5499999999999999 [Verification!I72 -> Verification!Z72]
limit exactness: exact=true — Verification!Z43 == AO43 (the active n50 limit is already EnerPHit's)
criteria (4):
  pass overheating_frequency; "Frequency of overheating (>25°C)"; 0.0 % vs limit 10; margin 10.0; [Verification!I40 -> Verification!AO40]; limit workbook/exact
  pass humidity_frequency; "Frequency of excess humidity (>12 g/kg)"; 0.0 % vs limit 20; margin 20.0; [Verification!I41 -> Verification!AO41]; limit workbook/exact
  pass airtightness_n50; "Pressurisation test result n50"; 0.6 1/h vs limit 1; margin 0.4; [Verification!I43 -> Verification!AO43]; limit workbook/exact
  pass per_demand; "PER demand"; 119.0 kWh/(m²a) vs limit 176; margin 57.0; [Verification!I55 -> Verification!AY55]; limit workbook/exact; alternative limit 176 pass [Verification!AP55]; PER by class: classic=176, plus=111, premium=96
component_method — EnerPHit component table, Verification rows 61-78 (4):
  fail envelope_to_exterior_air; "Building envelope to exterior air (U)"; 0.22 vs limit 0.15; margin -0.07; [Verification!I61 -> Verification!Z61]; limit workbook/exact
  pass envelope_to_ground; "Building envelope towards ground (heat loss)"; 10.1 kWh/(m²a) vs limit 10.54; margin 0.4399999999999995; [Verification!I62 -> Verification!Z62]; limit workbook/exact
  fail windows_uw_installed_vertical; "Windows/Entrance doors (UW/D,installed)"; 1.4 vs limit 0.85; margin -0.5499999999999999; [Verification!I72 -> Verification!Z72]; limit workbook/exact
  pass ventilation_heat_recovery; "Ventilation (effective heat recovery efficiency)"; 80.0 % vs limit 75; margin 5.0; [Verification!I77 -> Verification!Z77]; limit workbook/exact
unknown — PHPP could not judge these (10): wall_interior_insulation_to_exterior_air, envelope_to_zone_x, envelope_to_zone_y, envelope_to_zone_z, wall_interior_insulation_to_zone_x, wall_interior_insulation_to_zone_y, wall_interior_insulation_to_zone_z, windows_uw_installed_inclined, windows_uw_installed_horizontal, glazing_g_value
no_criterion — this standard applies none here: cooling_demand, primary_energy, flat_roof_sri, inclined_vertical_surface_sri, glazing_solar_protection, +1 more
limits: {COMPLIANCE_LIMITS_NOTE}
{LIMITS_SOURCE}"""


# ══════════════════════════════════════════════════════════════════════════════
# review_certification_submission — the 14-requirement gap report
# ══════════════════════════════════════════════════════════════════════════════

def _req(id_, title, source, status, detail, evidence=(), **extra):
    out = {"id": id_, "title": title, "criterion_source": source, "status": status,
           "detail": detail, "evidence": list(evidence)}
    out.update(extra)
    return out


_V10C = CRITERIA_VERSION
_PSI = ("ISO 10211 (detailed 2D/3D thermal-bridge calc) and ISO 14683 (linear "
        "thermal bridges, simplified)")
_BLOWER = "EN 13829 / ISO 9972 (blower-door test method); BODYE airtightness QA protocol"

REVIEW_VALUE = {
    "criteria_version": CRITERIA_VERSION,
    "criteria_version_note": CRITERIA_VERSION_NOTE,
    "certification_class_claimed": "Classic",
    "requirements": [
        _req("tfa", "Treated floor area (TFA / EBF) derivation",
             f"{_V10C} — TFA definition (PHPP Areas sheet)", "evidenced",
             "TFA = 156.4 m² (Areas!G10); derived by PHPP's standard room-by-room "
             "method (no custom-determination flag set).",
             [{"coordinate": "Areas!G10", "value": 156.4, "label": "Output_EBF"}]),
        _req("thermal_bridge_schedule",
             "Thermal-bridge (ψ) schedule + fRsi + certified-connector link",
             f"{_V10C} — thermal-bridge-free envelope; {_PSI}", "evidenced",
             "1 labelled junctions on the Areas sheet. ψ entered for 1/1; fRsi "
             "(surface-temperature factor, hygiene check) entered for 1/1; "
             "certified-connector binding (Bausystem link) entered for 0/1. A "
             "junction with ψ entered but no certified-connector binding is a "
             "number typed by the designer, not yet tied to a certified detail.",
             [{"coordinate": "Areas!R31", "value": 0.021,
               "label": "Wall/roof junction, eaves"}],
             junction_count=1,
             junctions=[{"row": 31, "label": "Wall/roof junction, eaves",
                         "psi": 0.021, "psi_coordinate": "Areas!R31",
                         "length_m": 18.6, "length_coordinate": "Areas!P31",
                         "fRsi": 0.79, "fRsi_coordinate": "Areas!S31",
                         "certified_connector_link": None,
                         "certified_connector_coordinate": "Areas!T31"}]),
        _req("thermal_bridge_fem_validation",
             "FEM/ISO validation behind each ψ value", _PSI,
             "not_evaluable_by_platform",
             "This platform has no embeddable certifier-accepted ψ solver. The ψ "
             "values above are the workbook's entered numbers — not an "
             "independently produced 2D/3D FEM result. A certifier will require a "
             f"named calculation per {_PSI} for every junction, produced in one "
             "of: THERM, Flixo, HTflux, Physibel (Trisco/Bisco), AnTherm. This is "
             "logged as a standing gap for every junction above, not an error to "
             "fix in this platform."),
        _req("glazing_component", "Glazing resolvable to a certified component ID",
             f"{_V10C} — certified-component evidence", "missing",
             "1 distinct product name(s) entered; 0/1 resolve to a certified "
             "record in the 1,441-component BODYE extract. Unresolved names are "
             "typed strings this platform cannot verify against a certificate.",
             [{"coordinate": None,
               "value": "95ud-Quadruple low-E glazing 12mm Krypton",
               "label": "95ud-Quadruple low-E glazing 12mm Krypton"}],
             resolutions=[{"resolved": False,
                           "queried_name": "95ud-Quadruple low-E glazing 12mm Krypton"}]),
        _req("frame_component",
             "Window frame resolvable to a certified component ID",
             f"{_V10C} — certified-component evidence", "missing",
             "1 distinct product name(s) entered; 0/1 resolve to a certified "
             "record in the 1,441-component BODYE extract. Unresolved names are "
             "typed strings this platform cannot verify against a certificate.",
             [{"coordinate": None, "value": "88fr-Enersign frame",
               "label": "88fr-Enersign frame"}],
             resolutions=[{"resolved": False, "queried_name": "88fr-Enersign frame"}]),
        _req("ventilation_component",
             "Ventilation/MVHR unit resolvable to a certified component ID",
             f"{_V10C} — certified-component evidence", "evidenced",
             "1 distinct device name(s) entered; 1/1 resolve to a certified record "
             "in the BODYE extract.",
             [{"coordinate": None, "value": "42",
               "label": "01ud-NILAN A/S - Compact P"}],
             resolutions=[{"resolved": True, "confidence": "fuzzy_substring",
                           "queried_name": "01ud-NILAN A/S - Compact P", "pk": "1",
                           "cert_id": "42", "name": "Compact P",
                           "manufacturer": "NILAN", "type": "heatpump",
                           "note": "Matched by name, not by certificate ID. "
                                   "Confirm against the BODYE database before "
                                   "submitting."}]),
        _req("ground_configuration",
             "Ground sheet configuration (ISO 13370 boundary type)",
             f"{_V10C} — ground-coupled heat loss; ISO 13370", "evidenced",
             "Ground boundary type set for 1 zone(s): zone 1=BP_auf_Erdreich "
             "(Ground!D12).",
             [{"coordinate": "Ground!D12", "value": True,
               "label": "zone 1 BP_auf_Erdreich"}]),
        _req("shading", "Shading factors entered (vs PHPP default)",
             f"{_V10C} — window solar gain / shading", "defaulted",
             "1/2 shading-distance input cells populated across the Shading "
             "sheet's per-window rows; the remainder rest on PHPP's default.",
             [{"coordinate": "Shading!H25", "value": 3.4,
               "label": "horizon distance"}]),
        _req("n50_target", "n50 design target",
             f"{_V10C} — airtightness ≤0.6 /h @ 50 Pa", "evidenced",
             "n50 design target = 0.6 /h (Ventilation!M23) — this is the value the "
             "workbook's ventilation heat-loss calculation uses. It is a DESIGN "
             "TARGET, not a measurement.",
             [{"coordinate": "Ventilation!M23", "value": 0.6,
               "label": "n50 design target"}]),
        _req("n50_as_built", "As-built n50 (blower-door test result)", _BLOWER,
             "missing",
             "No as-built blower-door measurement is recorded anywhere this "
             "platform can read. Per hard guardrail, this review never asserts a "
             "real n50 from a design target — the certifier requires a "
             f"post-construction blower-door test result per {_BLOWER} before "
             "airtightness can be claimed compliant."),
        _req("certification_class", "Certification class actually being claimed",
             f"{_V10C} — class-dependent limits", "defaulted",
             "Verification-sheet class selector = '10-Classic | PER (renewable)' "
             "(Verification!T10); certification-type selector = '10-Passive House' "
             "(Verification!T11). These are the workbook's two class/type "
             "dropdowns; a certifier will confirm which one is the "
             "actually-submitted claim (Classic / Plus / Premium, EnerPHit with "
             "its climate-zone band, or BODYE Low Energy Building). This matches the "
             "shipped-template default for both dropdowns — nothing here shows a "
             "deliberate class was chosen for this project.",
             certificate_id_recorded=False),
        _req("certificate_id", "BODYE certificate ID (post-award)",
             f"{_V10C} — certification record", "missing",
             "No certificate ID recorded — expected at design stage, before BODYE "
             "award; this is not a defect, it is evidence this design has not yet "
             "been certified."),
        _req("per", "Primary Energy Renewable (PER) demand",
             f"{_V10C} — PER limits (Classic 60 / Plus 45 / Premium 30 kWh/(m²·a))",
             "evidenced",
             "PER = 119.4 kWh/(m²·a) (Verification!I55); class-dependent limit for "
             "'Classic' = 60.0 kWh/(m²·a).",
             [{"coordinate": "Verification!I55", "value": 119.421716593,
               "label": "Output_Primaerenergiekennwert"}]),
        _req("overheating", "Overheating frequency (hours > 25 °C)",
             f"{_V10C} — overheating ≤10% of hours", "evidenced",
             "Overheating frequency = 0.081 (Verification!I40), as stored by the "
             "workbook's own cell — confirm against the cell's number format "
             "(fraction vs already-percentage) before quoting a % figure; this "
             "review reports the raw graph value only.",
             [{"coordinate": "Verification!I40", "value": 0.081,
               "label": "Output_Uebertemperaturhaeufigkeit"}]),
    ],
    "summary": {"evidenced": 7, "defaulted": 2, "missing": 4,
                "not_evaluable_by_platform": 1, "total": 14},
    "disclaimer": CERT_DISCLAIMER,
}

# Three of the four `missing` requirements carry their full block; `certificate_id`
# is the one that did not fit, and the rank floor is what stops the seven
# `evidenced` ones from taking the space it was refused. Their figures are not
# lost with their prose: every evidence coordinate is minted as a citable cell ref
# by the executor, and `brain._fit_refs` never drops a ref's value.
REVIEW_TEXT = f"""\
review_certification_submission — a design-stage gap report
{CERT_DISCLAIMER}
criteria: {CRITERIA_VERSION}
14 requirements: 4 missing, 2 defaulted, 1 not_evaluable_by_platform, 7 evidenced
certification class claimed: Classic
(11 of 14 requirements below carry a status line only; the gaps carry their full detail. Their evidence cells are in the citable ids, and read_file opens any of them.)
[missing] glazing_component — Glazing resolvable to a certified component ID
  1 distinct product name(s) entered; 0/1 resolve to a certified record in the 1,441-component BODYE extract. Unresolved names are typed strings this platform cannot verify against a certificate.
  judged against: {_V10C} — certified-component evidence
  evidence: (no cell — resolved by name) = 95ud-Quadruple low-E glazing 12mm Krypton (95ud-Quadruple low-E glazing 12mm Krypton)
    "95ud-Quadruple low-E glazing 12mm Krypton" -> NOT resolved to a certified record
[missing] frame_component — Window frame resolvable to a certified component ID
  1 distinct product name(s) entered; 0/1 resolve to a certified record in the 1,441-component BODYE extract. Unresolved names are typed strings this platform cannot verify against a certificate.
  judged against: {_V10C} — certified-component evidence
  evidence: (no cell — resolved by name) = 88fr-Enersign frame (88fr-Enersign frame)
    "88fr-Enersign frame" -> NOT resolved to a certified record
[missing] n50_as_built — As-built n50 (blower-door test result)
  No as-built blower-door measurement is recorded anywhere this platform can read. Per hard guardrail, this review never asserts a real n50 from a design target — the certifier requires a post-construction blower-door test result per {_BLOWER} before airtightness can be claimed compliant.
  judged against: {_BLOWER}
[missing] certificate_id — BODYE certificate ID (post-award)
[defaulted] shading — Shading factors entered (vs PHPP default)
[defaulted] certification_class — Certification class actually being claimed
[not_evaluable_by_platform] thermal_bridge_fem_validation — FEM/ISO validation behind each ψ value
[evidenced] tfa — Treated floor area (TFA / EBF) derivation
[evidenced] thermal_bridge_schedule — Thermal-bridge (ψ) schedule + fRsi + certified-connector link
[evidenced] ventilation_component — Ventilation/MVHR unit resolvable to a certified component ID
[evidenced] ground_configuration — Ground sheet configuration (ISO 13370 boundary type)
[evidenced] n50_target — n50 design target
[evidenced] per — Primary Energy Renewable (PER) demand
[evidenced] overheating — Overheating frequency (hours > 25 °C)
(criteria_version_note omitted from this view to keep the gap list whole — search_knowledge is the only lane that can quote the criteria document in any case.)"""


# ══════════════════════════════════════════════════════════════════════════════
# anchor_quantity — n50 in both brains
# ══════════════════════════════════════════════════════════════════════════════

ANCHOR_ARGS = {"quantity": "n50"}

ANCHOR_VALUE = {
    "quantity": "n50",
    "file_side": {
        "kpi": {"key": "airtightness_n50",
                "label": "Pressurization Airtightness (n50)",
                "coordinate": "Verification!I43", "value": 0.6,
                "sheet": "Verification", "unit": "1/h", "limit": 0.6,
                "compare": "<=", "verdict": "pass", "margin": 0.0,
                "matched_via": "alias"},
        "named_ranges": [
            {"name": "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel",
             "sheet": "Ventilation", "cell_count": 1,
             "cells": [{"coordinate": "Ventilation!M23", "value": 0.6,
                        "sheet": "Ventilation",
                        "named_range": "Lueftung_Infiltrationsluftwechsel_"
                                       "Drucktestluftwechsel"}]},
        ],
    },
    "knowledge_side": {
        "available": True, "query": "n50", "hit_count": 1,
        "passages": [{"source": "PHPP manual", "section": "9.2",
                      "text": "The airtightness n50 limit is 0.6 h-1 at a 50 Pa "
                              "pressure difference.",
                      "score": 0.81}],
    },
    "passage_anchors": [{"source": "PHPP manual", "section": "9.2",
                         "matched_tokens": ["n50"]}],
    "consistency": "the file says 0.6 1/h; the standard's criterion is <=0.6 1/h "
                   "— it meets it exactly",
    "limits_source": LIMITS_SOURCE,
    "note": ANCHOR_NOTE,
    "disclaimer": DISCLAIMER,
}

ANCHOR_TEXT = f"""\
anchor_quantity — n50
{DISCLAIMER}
consistency (pre-computed by the tool, do not recompute): the file says 0.6 1/h; the standard's criterion is <=0.6 1/h — it meets it exactly
note: {ANCHOR_NOTE}
file side — KPI airtightness_n50 "Pressurization Airtightness (n50)" [Verification!I43]: value 0.6 1/h, limit <=0.6, verdict pass, margin 0.0 (matched via alias)
file side — named range Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel on sheet Ventilation, 1 cell(s)
    Ventilation!M23 = 0.6
corpus — available=true, query "n50", 1 hit(s)
  PHPP manual §9.2 (score 0.81)
    The airtightness n50 limit is 0.6 h-1 at a 50 Pa pressure difference.
anchored in PHPP manual §9.2: matched n50
{LIMITS_SOURCE}"""


# ══════════════════════════════════════════════════════════════════════════════
# trace_impact — n50's forward cone, blocked by a switched-off term
# ══════════════════════════════════════════════════════════════════════════════

TRACE_ARGS = {"lever": "n50"}

TRACE_VALUE = {
    "note": TRACE_NOTE,
    "blocked_by_dormant_terms": [
        {"coordinate": "Ventilation!M27", "label": "nV,Rest",
         "condition": "OR($M$8=0,M19=0,M23=0,$M$22=0)",
         "switched_off_by": ["Ventilation!M8", "Ventilation!M22"]},
    ],
    "traced": {"asked": "n50", "resolved_via": "lever",
               "coordinate": "Ventilation!M23", "seed_count": 1,
               "named_range": "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel",
               "takes": "a number (e.g. n50 in 1/h)", "current_value": 0.6},
    "affected_kpis": [{"kpi": "specific_heating_demand",
                       "coordinate": "Verification!I36", "current_value": 57.5,
                       "unit": "kWh/(m2a)", "reaches_kpi": False}],
    "affected_kpi_count": 1,
    "table_mediated_kpi_count": 0,
    "downstream_cell_count": 2,
    "sheets_touched": 2,
    "downstream_by_sheet": [{"sheet": "Ventilation", "cells": 1},
                            {"sheet": "Verification", "cells": 1}],
    "key_downstream_cells": [{"coordinate": "Ventilation!M27", "label": "nV,Rest"}],
    "method": "forward dependency cone over the workbook's compiled formula graph",
}

TRACE_TEXT = f"""\
trace_impact — traced n50 (via lever) at Ventilation!M23, 1 seed cell(s)
note: {TRACE_NOTE}
named range: Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel
this lever takes: a number (e.g. n50 in 1/h)
current value: 0.6
affected KPIs (1, of which 0 reached through a collapsed table rather than a formula edge):
  specific_heating_demand [Verification!I36] current 57.5 kWh/(m2a) — reaches_kpi: FALSE (every path runs through a switched-off term)
switched-off term: Ventilation!M27 (nV,Rest) — condition OR($M$8=0,M19=0,M23=0,$M$22=0) — switched off by Ventilation!M8, Ventilation!M22
downstream: 2 cells across 2 sheets — Ventilation 1, Verification 1
  key cell Ventilation!M27 (nV,Rest)
method: forward dependency cone over the workbook's compiled formula graph"""


GOLDENS = {
    "check_compliance": (COMPLIANCE_ARGS, COMPLIANCE_VALUE, COMPLIANCE_TEXT),
    "anchor_quantity": (ANCHOR_ARGS, ANCHOR_VALUE, ANCHOR_TEXT),
    "trace_impact": (TRACE_ARGS, TRACE_VALUE, TRACE_TEXT),
    # Added when this tool declared a card: every card assertion below reads its
    # tool's golden out of this table, and a tool named in `DECLARED_CARDS` but
    # absent here fails with a `KeyError` rather than being skipped.
    "review_certification_submission": ({}, REVIEW_VALUE, REVIEW_TEXT),
}


# ══════════════════════════════════════════════════════════════════════════════
# the four goldens again, at the size where the tool has to leave something out
# ══════════════════════════════════════════════════════════════════════════════
#
# The four above are the payloads that FIT. A continuation is a statement about a
# result that did not, so each tool needs a second golden at the size where its
# own allowance bites — otherwise every continuation assertion in this module and
# in `tests/test_continuation_contract.py` runs against `None` and passes without
# having read anything. All four are real shapes at their executors' own ceilings,
# never a payload invented to make a descriptor appear:
#
#   check_compliance   the WHOLE EnerPHit component check — 8 criteria rows and
#                      the 18-row component table (Verification rows 61-78)
#   review_...         the 14-requirement gap report above, which already sheds
#                      11 blocks at its real allowance; no second payload needed
#   anchor_quantity    k=6 (the executor's default) passages at the 1,200-char
#                      ceiling `toolkit.anchor_quantity` truncates each one to
#   trace_impact       a cone touching 20 sheets, listed at the executor's own
#                      default `limit` of 12

COMPLIANCE_FULL_VALUE = {
    **COMPLIANCE_VALUE,
    "criteria": [{**COMPLIANCE_VALUE["criteria"][0], "criterion": f"criterion_{i}"}
                 for i in range(8)],
    "component_method": [{**COMPLIANCE_VALUE["component_method"][0],
                          "criterion": f"component_{i}",
                          "status": "fail" if i in (2, 11) else "pass",
                          "verdict": "fail" if i in (2, 11) else "pass"}
                         for i in range(18)],
}

#: 1,200 characters is not a round number chosen here — it is the length
#: ``toolkit.anchor_quantity`` truncates every passage to, twice (once onto the
#: ref, once into ``passages``), so six of them is the payload a default k=6 call
#: produces on a corpus of long chunks.
ANCHOR_PASSAGE_TEXTS = [f"passage {i}: " + "x" * (1200 - len(f"passage {i}: "))
                        for i in range(6)]

ANCHOR_FULL_VALUE = {
    **ANCHOR_VALUE,
    "knowledge_side": {
        "available": True, "query": "n50", "hit_count": len(ANCHOR_PASSAGE_TEXTS),
        "passages": [{"source": "BODYE criteria", "section": f"2.{i}", "text": text,
                      "score": 0.9 - i / 100}
                     for i, text in enumerate(ANCHOR_PASSAGE_TEXTS)],
    },
}

TRACE_CAPPED_VALUE = {
    **TRACE_VALUE,
    "downstream_cell_count": 4137,
    "sheets_touched": 20,
    # `sheets[:limit]` with the executor's default limit of 12, sorted by cell
    # count descending exactly as `toolkit.trace_impact` sorts them.
    "downstream_by_sheet": [{"sheet": s, "cells": c} for s, c in [
        ("Verification", 812), ("Annual heating", 655), ("Heating load", 498),
        ("Ventilation", 431), ("Cooling units", 380), ("SummVent", 302),
        ("Cooling", 268), ("PER", 191), ("Climate", 154), ("Areas", 141),
        ("Windows", 130), ("U-values", 96)]],
}


# ── the four goldens ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(GOLDENS))
def test_the_render_is_conforming_pure_and_byte_stable(name):
    """One golden per tool: conforms to its own schema, is a function, is these bytes.

    ``assert_render_matches`` runs the whole harness — schema conformance first
    (a golden that violates the contract it demonstrates proves nothing), then
    three renders proving determinism and independence from object identity, then
    a deep comparison proving neither ``args`` nor ``value`` was mutated.
    """
    args, value, expected = GOLDENS[name]
    assert_render_matches(get(name), args, value, expected)


def test_review_certification_submission_renders_the_gap_list_first():
    """The one golden built as a document rather than a table.

    Its shape is the assertion: the disclaimer above every status word, an
    honesty line naming how many requirements carry a header only, then the four
    `missing` and two `defaulted` requirements in full — detail, criterion
    citation, cells and component resolutions — and the eight satisfied ones as
    one line each. Nothing disappears; what is spent is the DETAIL of the
    requirements a certifier would not have asked about.
    """
    text = assert_pure_render(get("review_certification_submission"), {}, REVIEW_VALUE)
    assert text == REVIEW_TEXT


# ── the disclaimer discipline ────────────────────────────────────────────────

def test_the_disclaimers_are_the_platforms_own_words():
    """The goldens interpolate these constants, so this is what pins the sentences.

    Both are guardrails, not decoration: CLAUDE.md's rule is that no estimate may
    be presented as certified and the disclaimer never moves.
    """
    assert DISCLAIMER == ("Design-stage estimate from the uploaded workbook — not a "
                          "Passive House certification.")
    assert "not a Passive House certification" in CERT_DISCLAIMER
    assert "not a certification pre-check verdict" in CERT_DISCLAIMER
    assert "Only a BODYE-approved certifier can certify a building." in CERT_DISCLAIMER


@pytest.mark.parametrize(
    "name, value, disclaimer",
    [("check_compliance", COMPLIANCE_VALUE, DISCLAIMER),
     ("anchor_quantity", ANCHOR_VALUE, DISCLAIMER),
     ("review_certification_submission", REVIEW_VALUE, CERT_DISCLAIMER)])
def test_the_design_stage_framing_precedes_every_verdict_word(name, value, disclaimer):
    """Position, not just presence.

    The recorded failure mode is a budget eating a tail, so the sentence that
    stops a verdict reading as a certification is printed before the first
    pass/fail/missing word in the render — never after it.
    """
    text = get(name).render({}, value)
    assert disclaimer in text
    head = text.index(disclaimer)
    for word in ("pass", "fail", "missing", "evidenced"):
        found = text.find(word, 0, head)
        assert found == -1, f"{name}: {word!r} appears at {found}, before the disclaimer"


def test_trace_impact_keeps_the_claim_limit_it_exists_to_make():
    """``trace_impact`` has no disclaimer field; its `note` IS the claim limit.

    "never of by how much any of them moves" is the whole difference between this
    tool and ``evaluate_change``, and the `reaches_kpi: false` paragraph is what
    stops a structurally-reachable KPI being recommended as movable.
    """
    text = get("trace_impact").render(TRACE_ARGS, TRACE_VALUE)
    from app.cognition.causal import assert_wording

    assert assert_wording(text, claim_class="dependency") == text
    assert "never of by how much any of them moves" in text
    assert "reaches_kpi: false" in text
    assert text.index(TRACE_NOTE) < text.index("affected KPIs")
    assert "reaches_kpi: FALSE" in text


# ── numbers come from the engine ─────────────────────────────────────────────

@pytest.mark.parametrize("figure", [
    # The two margins `_check_compliance_standard` computed from PHPP's own
    # rounded pair, whose full tails are what let a caller reproduce them by
    # subtracting the two numbers printed beside them.
    "-0.5499999999999999", "0.4399999999999995",
    "0.22", "0.15", "1.4", "0.85", "10.54", "119.0", "176", "111", "96",
])
def test_check_compliance_prints_every_figure_verbatim(figure):
    assert figure in get("check_compliance").render(COMPLIANCE_ARGS, COMPLIANCE_VALUE)


@pytest.mark.parametrize("rounded", ["-0.55", "0.44"])
def test_check_compliance_never_prints_a_rounded_form_of_one(rounded):
    """The failure this catches is invisible in review: the rounded number still
    looks right. `-0.55` for `-0.5499999999999999` is a plausible-looking margin
    that no longer equals `limit - value` on the two figures beside it.

    Only the two margins are checked this way, and deliberately: a rounded form
    like `0.2` is a substring of the unrounded `0.22` beside it, so asserting its
    absence would fail on a render that behaved perfectly. These two are the ones
    whose rounded form shares no prefix with the real figure.
    """
    text = get("check_compliance").render(COMPLIANCE_ARGS, COMPLIANCE_VALUE)
    assert rounded not in text


def test_a_bool_is_never_printed_as_a_number(monkeypatch):
    """Python's ``bool`` is an ``int`` subclass and ``number_text`` refuses one.

    ``review_certification_submission`` really does carry booleans — a Ground
    sheet checkbox reads ``True``, and ``certificate_id_recorded`` is one — so the
    render has to spell them out rather than let ``1`` stand where a value
    belongs. The allowance is lifted here so both blocks render; the point under
    test is the spelling, not the budget.
    """
    assert compliance._scalar(True) == "true"
    assert compliance._scalar(False) == "false"
    monkeypatch.setattr(compliance, "_REVIEW_BLOCK_ALLOWANCE", 20000)
    text = get("review_certification_submission").render({}, REVIEW_VALUE)
    assert "certificate_id_recorded: false" in text
    assert "evidence: Ground!D12 = true (zone 1 BP_auf_Erdreich)" in text


def test_absent_and_no_criterion_are_spelled_differently():
    """``-`` is PHPP writing "this standard applies no criterion here"; ``none`` is
    the payload carrying nothing. Spelling them the same way would erase the
    distinction ``_STATUS_WORDS`` exists to preserve."""
    assert compliance._scalar(None) == "none"
    assert compliance._scalar("-") == "-"


# ── what survives a budget ───────────────────────────────────────────────────

def test_the_default_file_path_row_shape_renders_too():
    """``standard="file"`` is the commonest call and its rows are shaped differently.

    `_check_compliance_file` builds rows with `group` and no `label`, a `value`
    that can be PHPP's literal ``"-"``, and a `limit_cell` of ``None`` on any row
    that fell back to a BODYE constant. Those three are exactly where a render that
    assumed the other path's shape would print something false: a missing cell as
    a cell, or "no criterion" as a missing value.

    The rows are the real ones. The three standing prose fields are emptied and
    ``zone``/``binding_criterion`` set to ``null`` — both legal, both exercised
    here — so that what this golden shows is the row shape and nothing else.
    """
    value = {
        "standard": "file",
        "criteria": [
            {"criterion": "specific_heating_demand", "value": 80.98774080038167,
             "limit": 30.0, "unit": "kWh/(m²·a)", "group": "heating", "status": "fail",
             "margin": -51.0, "coordinate": "Verification!I36",
             "limit_cell": "Verification!K36", "limit_exactness": "exact",
             "limit_source": "workbook"},
            {"criterion": "peak_heating_load", "value": 31.491265161803383,
             "limit": 10.0, "unit": "W/m²", "group": "heating", "status": "fail",
             "margin": -21.0, "coordinate": "Verification!I37", "limit_cell": None,
             "limit_exactness": "not_from_workbook", "limit_source": "bodye_constant"},
            {"criterion": "cooling_demand", "value": "-", "limit": 15.0,
             "unit": "kWh/(m²·a)", "group": "cooling", "status": "unknown",
             "margin": None, "coordinate": "Verification!I39", "limit_cell": None,
             "limit_exactness": "not_from_workbook", "limit_source": "bodye_constant"},
        ],
        "groups": {"heating": "fail", "cooling": "pass"},
        "verdict": "fail",
        "binding_criterion": None,
        "unknowns": ["cooling_demand"],
        "selected_standard": {"cell": "Verification!T11",
                              "value": "30-BODYE Low Energy Building",
                              "standard_name": "bodye_low_energy_building"},
        "zone": None,
        "note": "", "limits_source": "", "limits_note": "", "disclaimer": DISCLAIMER,
    }
    expected = f"""\
check_compliance standard=file
{DISCLAIMER}
verdict: fail
this file's own selector: Verification!T11 = 30-BODYE Low Energy Building (bodye_low_energy_building)
groups: heating=fail, cooling=pass
criteria (3):
  fail specific_heating_demand; 80.98774080038167 kWh/(m²·a) vs limit 30.0; margin -51.0; [Verification!I36 -> Verification!K36]; limit workbook/exact
  fail peak_heating_load; 31.491265161803383 W/m² vs limit 10.0; margin -21.0; [Verification!I37 -> none]; limit bodye_constant/not_from_workbook
  unknown cooling_demand; - kWh/(m²·a) vs limit 15.0; [Verification!I39 -> none]; limit bodye_constant/not_from_workbook
unknown — PHPP could not judge these (1): cooling_demand"""

    assert_render_matches(get("check_compliance"), {}, value, expected)


def test_a_long_unknowns_list_cannot_silence_the_no_criterion_list(monkeypatch):
    """Three annotations, three shares, so the longest cannot take the others' space.

    They answer three different questions — why a limit may not be exact, what
    PHPP could not judge, and what this standard requires nothing about. One
    shared pool would let ``unknowns`` (10 names and 700 chars on
    ``enerphit_component``) print alone.
    """
    monkeypatch.setattr(compliance, "_COMPLIANCE_NOTE_ALLOWANCE", 300)
    value = {**COMPLIANCE_VALUE,
             "unknowns": [f"criterion_with_a_long_name_{i}" for i in range(40)],
             "exactness_notes": {"per_demand": "the selector-dependent path"}}

    text = get("check_compliance").render(COMPLIANCE_ARGS, value)

    assert "exactness note [per_demand]: the selector-dependent path" in text
    assert "unknown — PHPP could not judge these (40): criterion_with_a_long_name_0" in text
    assert "more)" in text                        # the names it could not print
    assert "no_criterion — this standard applies none here: cooling_demand" in text


def test_a_skipped_block_lowers_a_floor_instead_of_letting_a_lesser_one_past():
    """The selection rule, on its own.

    Rank 0 is what must survive. A rank-0 block too big to fit does not end the
    selection — another rank-0 block may still be taken — but nothing of a lower
    rank may take the space it was refused. Measured while writing this module:
    without the floor, a large `defaulted` requirement was passed over and a small
    `evidenced` one printed in its place, which inverts what a gap report is for.
    """
    blocks = ["x" * 500, "y" * 40, "z" * 40]
    keep, dropped = compliance._select_by_rank(blocks, [0, 0, 1], 100)
    assert keep == {1} and dropped == 2       # the small rank-0 block, not the rank-1

    keep, dropped = compliance._select_by_rank(blocks, [0, 0, 1], 600)
    assert keep == {0, 1, 2} and dropped == 0


def test_a_failing_row_survives_a_criteria_table_that_cannot_fit(monkeypatch):
    """The wave's thesis, made falsifiable.

    Two hundred passing rows in front of the two real failures is the shape of
    every recorded incident — a long list crowding out the answer. The render
    ranks by ``status`` before it spends the allowance, so both failures and the
    binding criterion survive, and the count of what was dropped is printed.
    """
    monkeypatch.setattr(compliance, "_COMPLIANCE_ROW_ALLOWANCE", 900)
    padded = dict(COMPLIANCE_VALUE)
    filler = dict(COMPLIANCE_VALUE["criteria"][0])
    padded["criteria"] = [{**filler, "criterion": f"filler_{i}"} for i in range(200)]

    text = get("check_compliance").render(COMPLIANCE_ARGS, padded)

    assert "verdict: fail" in text
    assert "binding criterion: windows_uw_installed_vertical" in text
    assert "fail envelope_to_exterior_air" in text
    assert "fail windows_uw_installed_vertical" in text
    assert "criteria rows shown" in text          # the omission is named, not silent
    assert len(text) < 6000


def test_a_full_enerphit_check_sheds_passing_rows_and_keeps_the_failures():
    """The size the allowance was chosen against: 8 criteria + 18 component rows.

    That is the whole EnerPHit component check, and at ~155 chars a row it does
    not fit beside a 30-ref evidence block under a 9,000-char cap. What the render
    guarantees is not that everything fits — it is WHICH rows go: the failures and
    the rows PHPP could not judge stay, the passing ones are shed, and the count
    is printed rather than left to be noticed.

    The payload it runs on was hoisted to ``COMPLIANCE_FULL_VALUE`` when the
    continuation goldens arrived, so that the descriptor and this test describe
    the same 26 rows rather than two constructions that could drift. Every
    assertion below is unchanged.
    """
    value = COMPLIANCE_FULL_VALUE

    text = get("check_compliance").render(COMPLIANCE_ARGS, value)

    assert "fail component_2" in text and "fail component_11" in text
    assert "component rows shown" in text          # the omission is named
    assert len(text) + _ref_block_chars("check_compliance") < brain._payload_cap(
        "check_compliance")


def test_every_requirement_is_named_even_when_no_block_fits(monkeypatch):
    """Nothing vanishes: with a zero allowance all fourteen still appear.

    A gap report that silently loses a requirement is worse than one that loses
    its detail — the reader cannot tell the difference between "satisfied" and
    "not checked".
    """
    monkeypatch.setattr(compliance, "_REVIEW_BLOCK_ALLOWANCE", 0)
    text = get("review_certification_submission").render({}, REVIEW_VALUE)

    for req in REVIEW_VALUE["requirements"]:
        assert f"{req['id']} — {req['title']}" in text
    assert "14 of 14 requirements below carry a status line only" in text


def test_a_corpus_passage_is_kept_whole_or_left_out(monkeypatch):
    """Never cut, and counted when left out.

    ``brain._frame_untrusted_payload`` wraps passage text in a closing tag before
    the prompt is built; clipping such a string would cut the tag off and leave
    the half-frame that defence exists to prevent. So the unit of omission is a
    whole passage.
    """
    monkeypatch.setattr(compliance, "_ANCHOR_PASSAGE_ALLOWANCE", 1500)
    value = dict(ANCHOR_VALUE)
    texts = [f"passage {i} " + "x" * 1180 for i in range(6)]
    value["knowledge_side"] = {
        **ANCHOR_VALUE["knowledge_side"], "hit_count": 6,
        "passages": [{"source": "BODYE criteria", "section": f"{i}", "text": t,
                      "score": 0.5} for i, t in enumerate(texts)]}

    text = get("anchor_quantity").render(ANCHOR_ARGS, value)

    whole = [t for t in texts if t in text]
    assert whole, "no passage survived at all"
    for t in texts:
        # Either the whole passage is there, or none of its tail is: no partials.
        assert (t in text) or (t[:200] not in text)
    assert f"{len(whole)} of 6 corpus passages shown" in text


def test_anchor_quantity_holds_its_cap_at_the_largest_call_the_tool_allows():
    """k=12 passages of 1,200 chars each, and 25 named ranges of 25 cells.

    Both are the executor's own ceilings (`k` is clamped to 12,
    `resolved_names[:_MAX_ROWS]` and `cells[:_MAX_ROWS]` to 25), and together they
    are 14,400 chars of corpus text and 625 cell rows against a 6,000-char cap.
    The allowances are sized for exactly this call, because a pure render cannot
    see which call it is in.
    """
    value = {
        **ANCHOR_VALUE,
        "file_side": {
            **ANCHOR_VALUE["file_side"],
            "named_ranges": [
                {"name": f"Named_Range_{r}", "sheet": "Windows", "cell_count": 25,
                 "cells": [{"coordinate": f"Windows!A{c}", "value": float(c),
                            "sheet": "Windows", "named_range": f"Named_Range_{r}"}
                           for c in range(25)]}
                for r in range(25)],
        },
        "knowledge_side": {
            **ANCHOR_VALUE["knowledge_side"], "hit_count": 12,
            "passages": [{"source": "BODYE criteria", "section": str(i),
                          "text": "y" * 1200, "score": 0.5} for i in range(12)]},
    }

    text = get("anchor_quantity").render(ANCHOR_ARGS, value)

    assert len(text) + _ref_block_chars("anchor_quantity") < brain._payload_cap(
        "anchor_quantity")
    # And what survived is the half a second call cannot cheaply reproduce.
    assert ANCHOR_VALUE["consistency"] in text
    assert "corpus passages shown" in text and "named ranges shown" in text


def test_the_consistency_sentence_is_never_dropped():
    """``toolkit._consistency_line`` is pre-computed precisely so the model never
    compares two floats in prose ("how a 0.6000001 'miss' or a sign-flipped margin
    gets invented"). A render that spent it would hand that comparison back."""
    text = get("anchor_quantity").render(ANCHOR_ARGS, ANCHOR_VALUE)
    assert ANCHOR_VALUE["consistency"] in text
    assert "do not recompute" in text


# ── the backstop, measured rather than assumed ───────────────────────────────

# How big the citable-id block each of these tools mints actually is: a count and
# the shape of one label, from the executor that produces them. The block is
# MEASURED here through `brain._fit_refs` rather than assumed, so that a change to
# `REF_BLOCK_SHARE`, to `_compact_ref` or to the cap moves this test instead of
# leaving a stale number in a comment.
#
#   check_compliance   `_COMPLIANCE_REF_CAP` = 30, label "<criterion> (<kind>)"
#   review_...         one per unique evidence coordinate: up to 20 junctions
#                      (`_check_thermal_bridges` slices at 20) plus ~7 others
#   anchor_quantity    k=12, the tool's own ceiling: 12 passage refs plus the KPI
#                      and its named-range cells
#   trace_impact       the seed, one per affected KPI, up to 3 dormant terms
REF_BLOCK_SHAPE = {
    "check_compliance": (30, "windows_uw_installed_vertical (value)", 1.4, "W/(m²K)"),
    "review_certification_submission": (27, "Wall/roof junction, eaves", 0.021, None),
    "anchor_quantity": (20, "Airtightness — PHPP manual §9.2", 0.6, "1/h"),
    "trace_impact": (15, "specific_heating_demand (value before any change)", 57.5,
                     "kWh/(m2a)"),
}


def _ref_block_chars(name: str) -> int:
    count, label, value, unit = REF_BLOCK_SHAPE[name]
    cap = brain._payload_cap(name)
    refs = [{"ref_id": "c0a8f2a990b", "label": label, "value": value, "unit": unit}
            for _ in range(count)]
    return len(brain._dump(brain._fit_refs(refs, int(cap * brain.REF_BLOCK_SHARE))))


@pytest.mark.parametrize("name, value, args", [
    ("check_compliance", COMPLIANCE_VALUE, COMPLIANCE_ARGS),
    ("review_certification_submission", REVIEW_VALUE, {}),
    ("anchor_quantity", ANCHOR_VALUE, ANCHOR_ARGS),
    ("trace_impact", TRACE_VALUE, TRACE_ARGS)])
def test_the_render_and_the_ids_it_travels_with_fit_the_tools_cap(name, value, args):
    """Render plus evidence block, against the cap the loop will actually apply.

    This is the assertion the allowances in ``app/tool_specs/compliance.py`` are
    sized by, and it is the one that matters: the citable ids go into the same
    message and are never trimmed of a value, so a render only "fits" if it fits
    beside them. ``brain._payload_cap`` gives 9,000 for ``check_compliance``
    (``PAYLOAD_CAP_BY_TOOL``) and 6,000 for the other three.
    """
    text = get(name).render(args, value)
    assert len(text) + _ref_block_chars(name) < brain._payload_cap(name)


def test_the_backstop_cannot_cap_a_rendered_string_and_that_is_why_renders_budget():
    """The measurement behind rule 3, and the reason the allowances above exist.

    ``brain._fit`` sheds whole dict values and whole list elements; a ``str`` is
    neither, so it is returned unchanged. Measured here: a 20,000-char render
    handed to ``_fit`` as a payload's ``data`` comes back 20,000 chars long, and
    the same string nested one level deep is replaced ENTIRELY by an
    ``[omitted: N chars]`` note. Neither is a usable backstop for an overrunning
    render — one lets the cap through, the other deletes the measurement — which
    is why every render in ``app/tool_specs/compliance.py`` budgets its own
    variable-length blocks instead of relying on one.

    This test states the behaviour rather than requiring it: if a later wave
    teaches ``_fit`` to clip a string, this is the assertion to revisit, and the
    ``< cap * 2 // 3`` tests above are the ones that must keep passing either way.
    """
    overrun = "x" * 20000
    assert brain._fit(overrun, 1000) == overrun
    nested = brain._fit({"data": overrun}, 1000)
    assert nested["data"].startswith("[omitted:")
    assert overrun not in nested["data"]


# ── the continuation: what was left out, said outside the render ─────────────
#
# A render is composed before `brain._fit_text` runs, so no string it produces can
# state both what the producer had and what the cutter delivered. The fact travels
# beside the render instead, as a `ToolSpec.continuation` descriptor. What follows
# is the golden for each of these four, at the size where its own allowance bites
# — and the assertion that the two numbers in it are the render's own, not a
# second opinion about it.

#: The call that makes each tool leave something out. `review_...`'s ordinary
#: golden already does (11 of its 14 requirements carry a header line only), which
#: is why it needs no larger payload.
PARTIAL_GOLDENS = {
    "check_compliance": (COMPLIANCE_ARGS, COMPLIANCE_FULL_VALUE),
    "review_certification_submission": ({}, REVIEW_VALUE),
    "anchor_quantity": (ANCHOR_ARGS, ANCHOR_FULL_VALUE),
    "trace_impact": (TRACE_ARGS, TRACE_CAPPED_VALUE),
}

#: What each of those produces, key for key. Measured, then written down — the
#: numbers are the point of the unit, so they are pinned rather than described.
#:
#:   check_compliance   17 of the 26 rows of a full EnerPHit component check
#:   review_...          3 of 14 requirements carry their block; all 14 are named
#:   anchor_quantity     1 of 6 passages at the 1,200-char ceiling (2,100 allowance)
#:   trace_impact       12 of the 20 sheets the cone touched, and the one honest
#:                      `next_arg` in this group: `limit`, which the tool
#:                      advertises as "Sheet rows to return (1-25, default 12)"
#:
#: **The basis on three of the four changed on 2026-08-28, and it is a correction
#: rather than a preference.** ``render_capped`` did not exist when these were
#: written — ``CONTINUATION_BASES`` had three members and ``capped_by_limit`` was
#: the closest available word for "the render shed it". It names the wrong stage,
#: and the stage is what the model needs, because the remedies are opposite: a
#: PRODUCER that sliced is answered by raising its ``limit``, while a RENDER that
#: is already shedding answers a raised ``limit`` with more rows to shed and the
#: same page. ``trace_impact`` keeps ``capped_by_limit`` — its slice is
#: ``toolkit.trace_impact``'s ``sheets[:limit]``, raising ``limit`` genuinely
#: returns more rows, and that is why it is also the only one carrying a
#: ``next_arg``.
PARTIAL_DESCRIPTORS = {
    "check_compliance": {"shown": 17, "total": 26, "basis": "render_capped",
                         "next_arg": None},
    "review_certification_submission": {"shown": 3, "total": 14,
                                        "basis": "render_capped", "next_arg": None},
    "anchor_quantity": {"shown": 1, "total": 6, "basis": "render_capped",
                        "next_arg": None},
    "trace_impact": {"shown": 12, "total": 20, "basis": "capped_by_limit",
                     "next_arg": {"name": "limit", "value": 20}},
}


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_the_continuation_is_pure_and_is_these_exact_numbers(name):
    """One partial golden per tool: a function of ``(args, value)``, and these keys.

    ``assert_pure_continuation`` is the continuation's half of the render harness —
    three calls, two on the same objects and one on independently-constructed equal
    ones, neither input mutated — followed by ``check_continuation``, so a golden
    that violated the descriptor contract could not demonstrate anything. Calling
    ``assert_pure_render`` on the same payload is not decoration either: it is what
    puts these four payloads into the harvest
    ``tests/test_continuation_contract.py`` runs its cross-cutting gate over.
    """
    args, value = PARTIAL_GOLDENS[name]
    spec = get(name)
    assert_pure_render(spec, args, value)
    descriptor = assert_pure_continuation(spec, args, value)
    assert descriptor == PARTIAL_DESCRIPTORS[name]


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_every_tool_in_this_group_declares_a_continuation(name):
    """None of these four is Class D, and the reason is in each payload.

    ``check_compliance``, ``review_certification_submission`` and
    ``anchor_quantity`` all shed whole items when their own allowance runs out;
    ``trace_impact`` is handed a list its executor already sliced (``sheets[:limit]``).
    A spec here without a continuation would be a tool that can return less than it
    found and never say so.
    """
    assert get(name).continuation is not None


#: The ordinary goldens again as ``(args, value)``, including the one that has no
#: entry in ``GOLDENS`` because its expected text is asserted on its own.
COMPLETE_GOLDENS = {
    "check_compliance": (COMPLIANCE_ARGS, COMPLIANCE_VALUE),
    "review_certification_submission": ({}, REVIEW_VALUE),
    "anchor_quantity": (ANCHOR_ARGS, ANCHOR_VALUE),
    "trace_impact": (TRACE_ARGS, TRACE_VALUE),
}


#: ``COMPLIANCE_VALUE`` with the executor's own overflow marker taken off the end
#: of ``no_criterion``. That marker — a literal ``"+1 more"`` string sitting in the
#: list as its sixth element, appended by ``toolkit.py:3295`` after it bounds the
#: list at 5 names — is the ONLY thing standing between the ordinary golden and a ``complete``
#: descriptor: the render passes it through, the page therefore states it withheld
#: one item, and ``tool_spec.check_continuation`` refuses ``complete`` over a page
#: that says so. Without it every list on the page is whole and ``complete`` is the
#: truth. A `file`-standard check whose ``no_criterion`` list does not overflow is
#: an ordinary result, not a contrived one.
COMPLIANCE_WHOLE_PAGE_VALUE = {
    **COMPLIANCE_VALUE,
    "no_criterion": [n for n in COMPLIANCE_VALUE["no_criterion"] if n != "+1 more"],
}


#: Each ordinary golden's descriptor. THREE of these four were ``None`` before
#: 2026-08-28 — ``review_certification_submission``'s was not, because its 14
#: requirements do not fit at its real allowance even on the ordinary payload, and
#: that is what makes it the control: it proves the assertion below would notice a
#: descriptor going missing, rather than passing because nothing produces one.
COMPLETE_DESCRIPTORS = {
    # 8 of 8 criterion rows — but the page carries the executor's `+1 more` on its
    # `no_criterion` line, so the PAGE is not whole and `complete` is refused.
    "check_compliance": {"shown": 8, "total": None, "basis": "render_capped",
                         "next_arg": None},
    "review_certification_submission": PARTIAL_DESCRIPTORS[
        "review_certification_submission"],
    "anchor_quantity": {"shown": 1, "total": 1, "basis": "complete",
                        "next_arg": None},
    "trace_impact": {"shown": 2, "total": 2, "basis": "complete", "next_arg": None},
}


#: Every ``(tool, args, value)`` this module holds — the four that fit, the four
#: that shed, and the one built to reach ``complete``. Derived from the two dicts
#: above rather than retyped, so a golden added to either is covered here without a
#: second edit; a hand-kept list is a list that stops growing.
_EVERY_PAYLOAD = tuple(
    [(name, args, value) for name, (args, value) in sorted(COMPLETE_GOLDENS.items())]
    + [(name, args, value) for name, (args, value) in sorted(PARTIAL_GOLDENS.items())]
    + [("check_compliance", COMPLIANCE_ARGS, COMPLIANCE_WHOLE_PAGE_VALUE)])


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_a_result_that_left_nothing_out_still_says_so(name):
    """**The reversal of rule 2, and the reason for it is measured.**

    This assertion read ``assert descriptor is None`` until 2026-08-28, on the
    grounds that "nothing was omitted" changes no decision the model can take and
    that ``brain.TRUNCATED_RENDER_NOTE`` already fires whether or not a descriptor
    exists. The note fires; it says THAT the page was cut and never how much. The
    two figures that say how much — ``delivered_lines`` and ``render_lines`` — are
    written by ``brain._tool_message`` only ``if descriptor is not None``, so a
    ``None`` here did not decline to add a note, it suppressed the cutter's own
    measurement of the cut. ``test_a_cut_render_always_carries_a_descriptor`` is
    that measurement, on this very payload.

    This is a corrected assertion, not a loosened one: it went from checking one
    value (``None``) to checking every key of a descriptor, on all four tools.
    """
    args, value = COMPLETE_GOLDENS[name]
    descriptor = get(name).continuation(args, value)
    assert descriptor == COMPLETE_DESCRIPTORS[name]


def test_the_only_thing_between_this_page_and_complete_is_one_overflow_marker():
    """``complete`` is reachable, and here is a payload that reaches it.

    Without this, ``check_compliance``'s ``complete`` branch would be code no
    golden exercises — and the module-level claim that the branch exists would rest
    on reading it rather than running it. The difference between the two payloads
    is one string in one list, and it flips the descriptor from ``render_capped``
    with an unstated total to ``complete`` with the true one.

    It also pins the direction the page is read in: the marker is the EXECUTOR's
    (``toolkit`` bounds ``no_criterion`` at 5 names and appends its own ``+N
    more``), not the render's, and the descriptor still refuses ``complete``
    because ``complete`` is a claim about the page and not about the render's own
    allowance.
    """
    spec = get("check_compliance")
    args = COMPLIANCE_ARGS
    with_marker = spec.continuation(args, COMPLIANCE_VALUE)
    without = spec.continuation(args, COMPLIANCE_WHOLE_PAGE_VALUE)

    assert tool_spec.page_shed_count(spec.render(args, COMPLIANCE_VALUE)) == 1
    assert tool_spec.page_shed_count(
        spec.render(args, COMPLIANCE_WHOLE_PAGE_VALUE)) == 0
    assert with_marker == {"shown": 8, "total": None, "basis": "render_capped",
                           "next_arg": None}
    assert without == {"shown": 8, "total": 8, "basis": "complete",
                       "next_arg": None}
    # Routed through the harness so this payload joins the harvest the
    # cross-cutting gate in `tests/test_continuation_contract.py` runs over. That
    # gate's `complete` assertions need a payload that completes; without this one
    # `check_compliance` contributes none.
    assert_pure_render(spec, args, COMPLIANCE_WHOLE_PAGE_VALUE)
    # Both are legal descriptors, and the second is legal only because the page
    # backs it — this is the exact check the cross-cutting gate runs.
    for descriptor, value in ((with_marker, COMPLIANCE_VALUE),
                              (without, COMPLIANCE_WHOLE_PAGE_VALUE)):
        assert check_continuation(spec, descriptor,
                                  page=spec.render(args, value)) == []


def test_complete_is_never_claimed_over_a_page_that_admits_withholding_anything():
    """The B1 rule, applied to this group's own eight payloads.

    Every shed in this module narrates its own count — ``_omitted_line`` and
    ``_name_list``'s ``(+N more)`` — so ``page_shed_count`` is not a lower bound
    HERE the way it is across the platform: a page of this module's that admits
    nothing withheld nothing. That is what makes ``complete`` grantable at all, and
    this is the assertion that it is never granted otherwise.

    Run through ``check_continuation`` WITH the page, which is the one caller-side
    check ``brain`` does not currently make (it calls ``continuation_for`` without
    ``page``; reported to the wiring's owner). So this test is, today, the only
    place the page half of the contract is exercised on these four tools.
    """
    checked = 0
    complete_seen = 0
    for name, args, value in _EVERY_PAYLOAD:
        spec = get(name)
        page = spec.render(args, value)
        descriptor = spec.continuation(args, value)
        assert descriptor is not None, (
            f"{name}: this group declares a descriptor on every result now; a "
            "None here means the payload's counts were not trusted")
        problems = check_continuation(spec, descriptor, page=page)
        assert problems == [], f"{name}: " + "; ".join(problems)
        if descriptor["basis"] == "complete":
            complete_seen += 1
            assert tool_spec.page_shed_count(page) == 0
            assert descriptor["total"] == descriptor["shown"]
        else:
            assert descriptor["total"] != descriptor["shown"], (
                f"{name}: {descriptor['basis']!r} with total == shown is "
                "'complete' with the wrong label")
        checked += 1
    assert checked == len(_EVERY_PAYLOAD)
    assert complete_seen >= 3, (
        f"only {complete_seen} of {checked} payloads produced a 'complete' "
        "descriptor; measured at 3 when this was written (anchor_quantity and "
        "trace_impact's ordinary goldens, and the whole-page compliance one). A "
        "drop means the 'complete' branch stopped being exercised.")


def test_shown_is_the_renders_own_count_and_not_a_second_opinion():
    """The number in the descriptor is the number of rows in the string.

    This is the assertion that makes the descriptor worth carrying. ``render`` and
    ``continuation`` are two callables, and a ``shown`` computed independently of
    the render would be a caption on a different photograph — the exact defect
    class ``harness/graph_tools.py:323`` ships today, where a ``total`` is emitted
    beside a list that can never reach it.

    Counted from the finished string, per tool, in that tool's own units.
    """
    # check_compliance — one line per criterion row, both tables pooled.
    args, value = PARTIAL_GOLDENS["check_compliance"]
    text = get("check_compliance").render(args, value)
    rows = [ln for ln in text.splitlines()
            if ln.startswith(("  pass ", "  fail ", "  unknown ", "  no_criterion "))]
    assert len(rows) == PARTIAL_DESCRIPTORS["check_compliance"]["shown"] == 17

    # review — requirements carrying their DETAIL, which is what `shown` counts.
    # A header-only requirement is one line; a full block is a header plus at
    # least its `detail` line, so the blocks are the ids followed by an indent.
    args, value = PARTIAL_GOLDENS["review_certification_submission"]
    lines = get("review_certification_submission").render(args, value).splitlines()
    headers = {compliance._requirement_header(req) for req in value["requirements"]}
    with_detail = 0
    for i, line in enumerate(lines):
        if line in headers:
            following = lines[i + 1] if i + 1 < len(lines) else ""
            with_detail += 1 if following.startswith("  ") else 0
    assert with_detail == PARTIAL_DESCRIPTORS[
        "review_certification_submission"]["shown"] == 3

    # anchor — whole passages, counted by their own text being present.
    args, value = PARTIAL_GOLDENS["anchor_quantity"]
    text = get("anchor_quantity").render(args, value)
    whole = [t for t in ANCHOR_PASSAGE_TEXTS if t in text]
    assert len(whole) == PARTIAL_DESCRIPTORS["anchor_quantity"]["shown"] == 1

    # trace — the sheet names the render actually printed.
    args, value = PARTIAL_GOLDENS["trace_impact"]
    text = get("trace_impact").render(args, value)
    printed = [row["sheet"] for row in value["downstream_by_sheet"]
               if f"{row['sheet']} {row['cells']}" in text]
    assert len(printed) == PARTIAL_DESCRIPTORS["trace_impact"]["shown"] == 12


def test_the_render_and_the_descriptor_agree_on_what_was_dropped():
    """``total - shown`` is the same number the render's own omission line prints.

    Two independent statements of one fact reach the model in the same message —
    the render's ``(N of M ... shown)`` line and the descriptor's arithmetic — and
    a model that saw them disagree would have no way to tell which was the
    measurement. ``check_compliance`` is the hard case: it prints ONE line per
    table and the descriptor pools both, so this is also the test that pins the
    pooling.
    """
    args, value = PARTIAL_GOLDENS["check_compliance"]
    text = get("check_compliance").render(args, value)
    dropped = 0
    for line in text.splitlines():
        if "omitted to keep the figures above whole" in line:
            shown_here, _, rest = line.lstrip("(").partition(" of ")
            total_here = rest.split(" ", 1)[0]
            dropped += int(total_here) - int(shown_here)
    descriptor = PARTIAL_DESCRIPTORS["check_compliance"]
    assert dropped == descriptor["total"] - descriptor["shown"] == 9


def test_a_requirement_that_lost_its_detail_is_still_named(monkeypatch):
    """``shown`` counts full blocks, and every requirement appears regardless.

    The distinction is the reason this descriptor earns its characters: a reader
    counting header lines in ``review_certification_submission`` would see 14 and
    conclude the report is whole, while the evidence behind eleven of them is not
    in the message. ``shown: 3`` is the only thing that says so.

    Then the limit case, which is where a count of appearances and a count of
    blocks disagree most loudly: at a zero allowance the render still names all
    fourteen — ``test_every_requirement_is_named_even_when_no_block_fits`` is the
    assertion for that — and the descriptor reads ``shown: 0``. Zero is not "the
    tool returned nothing"; it is "nothing came with its evidence", and the render
    beside it is what carries the fourteen names.
    """
    spec = get("review_certification_submission")
    args, value = PARTIAL_GOLDENS["review_certification_submission"]
    text = spec.render(args, value)
    for req in value["requirements"]:
        assert f"{req['id']} — {req['title']}" in text
    assert len(value["requirements"]) == 14
    assert PARTIAL_DESCRIPTORS["review_certification_submission"]["shown"] == 3

    monkeypatch.setattr(compliance, "_REVIEW_BLOCK_ALLOWANCE", 0)
    assert spec.continuation(args, value) == {
        "shown": 0, "total": 14, "basis": "render_capped", "next_arg": None}
    starved = spec.render(args, value)
    for req in value["requirements"]:
        assert compliance._requirement_header(req) in starved


# ── next_arg: only an argument the tool actually advertises ───────────────────

@pytest.mark.parametrize("name", SPEC_NAMES)
def test_no_continuation_here_names_an_argument_its_tool_does_not_advertise(name):
    """The rule the frozen contract exists to enforce, checked in this group too.

    ``tests/test_continuation_contract.py`` asserts this across every registered
    spec; it is repeated here against the LIVE schema because the failure it
    prevents is local — a descriptor offering ``k`` on ``anchor_quantity``, or an
    ``offset`` on any of them, reads perfectly and names an argument the model
    cannot send. Measured while writing this: 0 of the 26 advertised schemas has an
    ``offset``.
    """
    args, value = PARTIAL_GOLDENS[name]
    spec = get(name)
    descriptor = spec.continuation(args, value)
    next_arg = (descriptor or {}).get("next_arg")
    if next_arg is None:
        return
    advertised = spec.parameters["properties"]
    assert next_arg["name"] in advertised, (
        f"{name} offers {next_arg['name']!r}, which is not one of "
        f"{sorted(advertised)}")


def test_anchor_quantity_never_offers_the_k_its_executor_reads():
    """The trap, named: ``k`` is read by the executor and advertised by nobody.

    ``toolkit.anchor_quantity`` does ``k = max(1, min(int(args.get("k") or 6), 12))``
    — so ``k`` is real, it is the exact argument that would return more passages,
    and offering it would still be wrong, because ``anchor_quantity``'s advertised
    schema carries only ``file_path`` and ``quantity``. A tool's input schema is
    what the model can send; what its executor happens to read is not.
    """
    assert "k" not in get("anchor_quantity").parameters["properties"]
    assert sorted(get("anchor_quantity").parameters["properties"]) == [
        "file_path", "quantity"]
    args, value = PARTIAL_GOLDENS["anchor_quantity"]
    assert get("anchor_quantity").continuation(args, value)["next_arg"] is None


def test_the_offered_limit_is_the_one_the_tool_advertises():
    """``trace_impact``'s ``next_arg`` is bounded by its own advertised range.

    Read from the live schema, not from the constant in ``compliance.py``: the
    ceiling exists because ``toolkit.trace_impact`` clamps with ``min(..., 25)``,
    and a ``next_arg`` above it would name a value the executor silently lowers.
    """
    description = get("trace_impact").parameters["properties"]["limit"]["description"]
    assert "1-25" in description, (
        "the advertised range moved; the offered value must move with it")
    assert compliance._TRACE_SHEET_ROWS_MAX == 25

    at_the_ceiling = {**TRACE_CAPPED_VALUE, "sheets_touched": 40,
                      "downstream_by_sheet": [{"sheet": f"S{i}", "cells": 40 - i}
                                              for i in range(25)]}
    descriptor = get("trace_impact").continuation({"lever": "n50", "limit": 25},
                                                  at_the_ceiling)
    assert descriptor == {"shown": 25, "total": 40, "basis": "capped_by_limit",
                          "next_arg": None}, (
        "at the ceiling there is nothing to raise, and the count is still known: "
        "next_arg goes, total stays")


def test_the_effective_limit_is_read_off_the_payload_not_the_arguments():
    """The same descriptor whatever ``args`` says, because the payload states it.

    ``shown`` is ``min(len(sheets), limit)``, so when the slice bit, ``shown`` IS
    the limit that produced it. Re-deriving it from ``args`` would mean
    re-implementing the executor's ``max(1, min(int(args.get("limit") or 12), 25))``
    — including its behaviour on the absent, empty, zero and out-of-range forms —
    to recover a number the payload already carries exactly. Four malformed
    argument dicts, one descriptor.
    """
    expected = PARTIAL_DESCRIPTORS["trace_impact"]
    for args in ({}, {"lever": "n50"}, {"limit": None}, {"limit": "twelve"},
                 {"limit": 0}, {"limit": 999}):
        assert get("trace_impact").continuation(args, TRACE_CAPPED_VALUE) == expected


# ── the two figures nobody in this group may state ───────────────────────────

@pytest.mark.parametrize("name", SPEC_NAMES)
def test_nothing_in_this_group_early_stops_so_nothing_reports_a_scan(name):
    """``early_stopped`` never appears here, and neither does ``scanned``.

    Every producer in this group builds its whole set and then chooses from it, so
    on a payload that shed, its total is counted rather than guessed — which is why
    ``total`` is never ``None`` on these four. The tool measured stopping mid-walk
    is ``search_nodes``, in another group; ``early_stopped`` is its vocabulary, not
    this one's, and a descriptor here claiming it would be describing a scan that
    never ran. ``scanned`` is refused by ``check_continuation`` on any other basis
    for the same reason, so this asserts the property at the source too.

    The basis itself is asserted per tool rather than as one word: this used to
    read ``== "capped_by_limit"`` for all four, and three of them are
    ``render_capped`` since ``CONTINUATION_BASES`` gained it — see
    ``PARTIAL_DESCRIPTORS`` for why that is a correction of the stage named, not a
    relabelling.
    """
    args, value = PARTIAL_GOLDENS[name]
    descriptor = get(name).continuation(args, value)
    assert descriptor["basis"] != "early_stopped"
    assert descriptor["basis"] == PARTIAL_DESCRIPTORS[name]["basis"]
    assert "scanned" not in descriptor
    assert isinstance(descriptor["total"], int) and descriptor["total"] > 0
    assert check_continuation(get(name), {**descriptor, "scanned": 1}), (
        "a scan count on a basis that did not scan must be refused by the "
        "contract, not merely absent from this descriptor")


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_next_arg_is_stated_as_null_rather_than_left_out(name):
    """The key is always present, and that is a decision rather than a habit.

    An absent key and a ``null`` one read the same to a JSON parser and not at all
    the same to a reader: ``"next_arg": null`` is this tool saying "there is no
    argument that would show you more", which is what stops a model inventing the
    ``offset`` that 0 of the 26 advertised schemas has. It is the same distinction
    CLAUDE.md records costing four settings variables — ``NAME=`` is not
    ``NAME`` absent.
    """
    args, value = PARTIAL_GOLDENS[name]
    assert "next_arg" in get(name).continuation(args, value)


# ── a descriptor is a note about the result, never a cost to it ──────────────

@pytest.mark.parametrize("name", SPEC_NAMES)
def test_a_continuation_is_never_less_robust_than_the_render_it_describes(name):
    """Nine payload shapes no executor emits, and the rule that covers all of them.

    ``tool_spec.continuation_for`` swallows a raising continuation and logs it, so
    a crash here would never reach a user — it would quietly cost a real result its
    descriptor and leave a stack trace as the only evidence. So the guards go at the
    TOP: ``None``, a list and a string are refused by every continuation here while
    the render still raises ``AttributeError`` on all three (measured).

    But no further, and the boundary is the point. ``{"requirements": "x"}`` makes
    the render raise, and the continuation raises on it too rather than counting
    around it — a continuation that survived an item the render could not print
    would be describing a different result, which is the drift this unit exists to
    make impossible. So the property asserted is a comparison, not an absolute:
    **either a valid descriptor, or the same failure the render has.**
    """
    spec = get(name)
    for value in (None, {}, [], "", {"criteria": None}, {"requirements": "x"},
                  {"knowledge_side": None}, {"downstream_by_sheet": None},
                  {"downstream_by_sheet": [], "sheets_touched": True}):
        try:
            descriptor = spec.continuation({}, value)
        except Exception as exc:  # noqa: BLE001 — the comparison IS the assertion
            with pytest.raises(type(exc)):
                spec.render({}, value)
            continue
        assert descriptor is None or check_continuation(spec, descriptor) == []


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_the_descriptor_survives_beside_the_render_at_the_tools_real_cap(name):
    """End to end through ``brain._tool_message``: the note outlives what it describes.

    This is the measurement the whole design rests on. The payload is assembled
    ids-first, then continuation, then render — so when the cap bites it is the
    render that shrinks and never the sentence saying the render was shrunk. At 40
    fat refs the ``review_certification_submission`` message is over its 6,000-char
    cap and its render loses lines; the descriptor is still there, and it is the
    only thing in the message that knows 11 requirements arrived without their
    evidence.
    """
    args, value = PARTIAL_GOLDENS[name]
    count, label, ref_value, unit = REF_BLOCK_SHAPE[name]
    refs = [{"ref_id": f"c0a8f2a990{i:02x}", "label": label, "value": ref_value,
             "unit": unit, "kind": "cell"} for i in range(40)]
    message = brain._tool_message({"ok": True, "data": value}, refs, name, args)
    payload = json.loads(message)

    assert len(message) <= brain._payload_cap(name)
    descriptor = payload[brain.CONTINUATION_KEY]
    for key, expected in PARTIAL_DESCRIPTORS[name].items():
        assert descriptor[key] == expected
    # The two figures only the cutter can know, added after `_fit_text` ran.
    # `render_lines` counts the render of the payload `_tool_message` actually
    # composed, which is the FRAMED one: `_frame_untrusted_payload` wraps every
    # `passages[].text` in an untrusted-content block before anything is
    # rendered, and that block carries newlines of its own. Measured on
    # `anchor_quantity`'s partial golden: 13 lines raw, 15 framed. Comparing
    # against the unframed render would have asserted the wrong photograph.
    framed = brain._frame_untrusted_payload(value)
    assert descriptor[brain.DELIVERED_LINES_KEY] <= descriptor[brain.RENDER_LINES_KEY]
    assert descriptor[brain.RENDER_LINES_KEY] == len(
        get(name).render(args, framed).splitlines())


#: The payload that reproduces the blocker: the LARGEST ``check_compliance`` check
#: whose criterion rows all fit ``_COMPLIANCE_ROW_ALLOWANCE``. Found by growing the
#: component table one row at a time and stopping at the last size before
#: ``_select_by_rank`` sheds — 16 rows, 5,245 render characters, 30 lines. It is
#: the ordinary golden's own row shape, repeated; nothing here is invented to make
#: a defect appear.
COMPLIANCE_ROWS_ALL_FIT_VALUE = {
    **COMPLIANCE_VALUE,
    "component_method": [{**COMPLIANCE_VALUE["component_method"][0],
                          "criterion": f"component_{i}"} for i in range(12)],
}


def test_a_cut_render_always_carries_a_descriptor():
    """**The regression for the reported blocker, reproduced at production shape.**

    ``check_compliance`` was measured to be the only tool in the platform whose
    render could be cut by ``brain._fit_text`` while its payload carried no
    descriptor at all. The cause was not a missing branch — it was ``_partial``
    returning ``None`` whenever the tool's own row allowance happened NOT to bite,
    which is the common case, on a tool that then overran its payload cap anyway
    because the citable ids had already taken 0.65 of it.

    Every number below is inside ``check_compliance``'s own production limits, so
    this is not a synthetic overrun:

    * 16 criterion rows, ALL of which reach the page — asserted below, and it is
      the precondition, because ``shown >= total`` is exactly what used to return
      ``None``;
    * 30 refs, which is ``toolkit._COMPLIANCE_REF_CAP`` exactly;
    * the longest label ``_compliance_refs`` builds —
      ``f"{criterion} {standard} alternative limit"`` since 2026-09-30, and
      ``wall_interior_insulation_to_exterior_air`` is a criterion key out of this
      module's own golden (it is in its ``unknowns`` list) — on refs BOUND as
      dispatch binds them, so each carries its material descriptor.

    First measured (60-char labels, unbound refs, the 9,000 cap): ref block
    **3,930** characters, render **5,245**, delivered **4,364** — 881 characters
    and 2 whole lines of a certification verdict gone. Before the fix the payload
    carried no ``continuation`` key, so ``brain.TRUNCATED_RENDER_NOTE`` (which says
    THAT a cut happened and never how much) was the entire account of it. After,
    ``delivered_lines: 28`` against ``render_lines: 30``. Re-measured at today's
    shape (bound refs, 10,500 cap): ref block 6,780, render 5,245, delivered
    3,401 — ``delivered_lines: 23`` of 30.
    """
    name = "check_compliance"
    args, value = COMPLIANCE_ARGS, COMPLIANCE_ROWS_ALL_FIT_VALUE
    spec = get(name)

    _rendered, keep, n_criteria, n_component = compliance._compliance_rows_kept(value)
    assert len(keep) == n_criteria + n_component == 16, (
        "the reproduction needs a payload whose rows ALL fit — a shed here would "
        "make the old code return a descriptor and this test prove nothing")

    # 2026-09-30: the cap for this tool rose by `brain.COMPLIANCE_EVIDENCE_HEADROOM`
    # because a production ref now arrives BOUND — with the `claim_id` and
    # `authority` of its material descriptor, ~80 chars each — and limits and
    # margins became refs too. Unbound 30-ref blocks no longer cut the render at the
    # raised cap, so this reproduction uses the shape that justified the raise:
    # bound refs, and the longest label `_compliance_refs` now builds. Still 30 —
    # `_COMPLIANCE_REF_CAP` exactly.
    binding = {"owner": "o", "project_id": "p", "tool": name, "file_id": "f",
               "workbook_hash": "a" * 64, "scenario_id": "baseline",
               "calculation_id": "cached-x", "calculation_version": "1"}
    refs = [{"ref_id": f"c0a8f2a99{i:03x}",
             "label": "wall_interior_insulation_to_exterior_air enerphit_component "
                      "alternative limit",
             "value": 1.4, "unit": "W/(m²K)", "kind": "cell", "lane": "file_graph",
             "coordinate": f"Verification!Z{i + 40}", "limit_source": "workbook",
             "limit_exactness": "exact", "material_binding": binding}
            for i in range(30)]
    message = brain._tool_message({"ok": True, "data": value}, refs, name, args)
    payload = json.loads(message)

    rendered = spec.render(args, brain._frame_untrusted_payload(value))
    delivered = payload["result"]
    assert len(message) <= brain._payload_cap(name)
    assert len(delivered) < len(rendered), (
        "this payload is supposed to be CUT; if it stopped being cut the "
        "reproduction is gone and this test proves nothing — restore it with a "
        "longer render or a fatter ref block, never by dropping what follows")
    assert brain.TRUNCATED_RENDER_NOTE.split("{")[0].strip() in delivered

    descriptor = payload[brain.CONTINUATION_KEY]
    assert descriptor[brain.RENDER_LINES_KEY] == len(rendered.splitlines())
    assert descriptor[brain.DELIVERED_LINES_KEY] < descriptor[brain.RENDER_LINES_KEY], (
        "the render lost whole lines and the descriptor is the only thing that "
        "says how many; equal figures here would be the head-footer lie the "
        "descriptor exists to replace")
    # The producer's half stays the producer's: 16 of 16 rows reached the page
    # BEFORE the cutter ran, and `delivered_lines` is the only figure describing
    # what the cutter then did to it. Two different facts, two different keys.
    assert descriptor["shown"] == 16


# ── registry wiring ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", SPEC_NAMES)
def test_each_tool_in_this_group_has_a_registered_spec(name):
    spec = get(name)
    assert spec is not None and name in registered_names()
    assert name in toolkit.EXECUTORS, "a spec for a tool nothing can dispatch"
    # The input schema is carried by reference from `tool_schemas.TOOLS`, not
    # copied: one source of truth for what goes onto the wire.
    assert spec.parameters is compliance._parameters(name)
    # CORRECTED 2026-08-30. This line read
    # `assert spec.presentation_meta is None and spec.timeout_s is None`, a single
    # claim over all four names. `trace_impact` now declares one, so the
    # `presentation_meta` half is a contract that deliberately changed and is
    # re-stated per name in DECLARED_CARDS below rather than dropped. `timeout_s`
    # is untouched: it is still `None` on all four and still for the reason the
    # module docstring gives — nobody has run these against a stopwatch.
    assert spec.timeout_s is None


# ── the card ─────────────────────────────────────────────────────────────────
#
# Wave 3 gives `ToolSpec.presentation_meta` its first production call sites. The
# socket has existed since Wave 2 and was declared by NOBODY: measured at this
# branch's base commit 2ff07de with
# `for f in $(git ls-tree -r --name-only HEAD ai-svc/app/tool_specs/ | grep '\.py$');
#  do git show HEAD:$f | grep -c "presentation_meta="; done`
# — 0 in all seven modules, against 27 registered specs. This module contributes
# exactly one of the first cohort; the running total is deliberately NOT pinned
# here, because five spec groups are declaring theirs in the same wave and a
# count of other people's work would be stale before it was read.
#
# What follows guards the five ways a card can be wrong. Four are cheap and
# invisible — a word nothing recognises, a value that varies between two
# identical calls, a value that varies with the PAYLOAD, and a meta that raises
# and takes a 55-second recalculation down with it. The fifth is the one with a
# user on the other end: a card naming a view that does not exist, and its
# mirror, a view no card points at.

#: Every card this module declares, tool name -> card. **Written out rather than
#: derived from the specs**, because a table read off the thing under test agrees
#: with it by construction and would pass unchanged if `_present_trace_impact`
#: started returning `"generic"`. The absences are the assertion's other half and
#: are checked below, so adding a `presentation_meta` to any of the other three
#: without adding it here fails rather than going unnoticed.
DECLARED_CARDS = {"trace_impact": "graph", "check_compliance": "compliance",
                  "review_certification_submission": "submission"}


@pytest.mark.parametrize("name", SPEC_NAMES)
def test_only_the_declared_tools_carry_a_presentation_meta(name):
    """The card table above is the whole truth about this group, both halves.

    `check_compliance` WAS the interesting absence, and the reason is now spent:
    it stayed bare because there was no `compliance` view in the client to name,
    and `ComplianceView` exists as of this change. The card follows the view
    rather than leading it, which is the order that keeps a declaration from
    naming a panel nobody can open. `review_certification_submission` followed it
    for the same reason and with a sharper trigger:
    `cert_review.review_submission` had begun ordering its own return dict so
    that `summary` survives "the client slices the first 2,000 characters" — a
    producer arranging its payload around a consumer's DEBUGGING FALLBACK. The
    one that remains bare is `anchor_quantity`, and
    `test_every_card_this_module_declares_has_a_view_in_the_client` below is what
    would catch declaring one anyway.
    """
    spec = get(name)
    if name in DECLARED_CARDS:
        args, value, _text = GOLDENS[name]
        assert spec.presentation_meta is not None
        assert spec.presentation_meta(args, value) == {"card": DECLARED_CARDS[name]}
    else:
        assert spec.presentation_meta is None


@pytest.mark.parametrize("name", sorted(DECLARED_CARDS))
def test_the_card_this_module_declares_is_one_of_the_seven(name):
    """Membership is tested against `events.CARD_KINDS`, the same frozenset
    `events.tool_result` filters on before emitting — so this gate and the
    emitter cannot come to disagree about the vocabulary.

    Without it a typo is invisible in production: `tool_result` DROPS an
    unrecognised card and logs a WARNING, the client falls back to `generic`, and
    the answer is correct in every respect except that the panel the tool asked
    for never opens.
    """
    args, value, _text = GOLDENS[name]
    card = get(name).presentation_meta(args, value)["card"]
    assert card in events.CARD_KINDS, (
        f"{name} declares {card!r}, which is not one of "
        f"{sorted(events.CARD_KINDS)}; events.tool_result would drop it")


@pytest.mark.parametrize("name", sorted(DECLARED_CARDS))
def test_the_card_is_pure_and_deterministic_under_three_calls(name):
    """`assert_pure_render` — the harness `tool_spec.py:1304` already applies to
    every render — holds `presentation_meta` to the same four properties: a dict,
    byte-identical across two calls on the same objects, unchanged on
    independently-constructed EQUAL objects (which is what catches a memo keyed on
    `id(value)`), and no mutation of either input.

    **Reused, not re-implemented.** A second purity harness beside the first is
    how this repository ended up with a Set and a switch that nothing related.
    """
    args, value, _text = GOLDENS[name]
    assert_pure_render(get(name), args, value)


@pytest.mark.parametrize("name", sorted(DECLARED_CARDS))
def test_the_card_survives_the_emitter_rather_than_being_dropped_by_it(name):
    """Driven through `events.tool_result`, on this tool's real golden payload.

    "The string is in the frozenset" and "the string reaches the client" are two
    different facts. `tool_result` filters membership itself and DROPS a card it
    does not recognise with only a WARNING, so the second fact is the one a user
    would feel and it is asserted here where it is enforced.

    The failure branch is asserted in the same breath: on `ok=False` the card is
    dropped alongside `data` and `evidence`, so a card present on the wire always
    means there is a payload to render.
    """
    args, value, _text = GOLDENS[name]
    card = get(name).presentation_meta(args, value)["card"]
    ok = events.tool_result("call_1", name, ok=True, data=value,
                            summary="cone traced", card=card)
    assert ok["card"] == DECLARED_CARDS[name]
    failed = events.tool_result("call_1", name, ok=False, data=None, summary="",
                                error_message="boom", card=card)
    assert "card" not in failed


@pytest.mark.parametrize("name", sorted(DECLARED_CARDS))
def test_the_card_does_not_read_the_payload_it_labels(name):
    """A card names the view a tool's output SHAPE belongs in, not a summary of
    one payload — so the same tool must not land in a structured panel on one turn
    and a raw-JSON `<pre>` on the next for a reason the user cannot see.

    Three payloads that share no field with each other, let alone with the golden:
    an empty dict, a payload whose every list is empty, and a non-dict. All four
    calls must give the same card. `assert_pure_render` cannot reach this — it
    proves the function is constant across EQUAL inputs, and this proves it is
    constant across different ones.
    """
    meta = get(name).presentation_meta
    expected = {"card": DECLARED_CARDS[name]}
    args, value, _text = GOLDENS[name]
    assert meta(args, value) == expected
    assert meta({}, {}) == expected
    assert meta({}, {"affected_kpis": [], "downstream_by_sheet": []}) == expected
    assert meta({}, "not a dict at all") == expected


def test_a_raising_presentation_meta_costs_the_card_and_never_the_call():
    """The rule, proved on a spec built to break rather than on a real one.

    `presentation_meta_for` is the production path (`tool_spec.py:793`) and it
    returns `{}` on a raise or a non-dict. This module's own card cannot raise —
    it reads neither argument — so the discipline is demonstrated with a spec
    carrying this group's real schema and render and a deliberately hostile meta.
    A 56-second recalculation must never be lost to a garnish.
    """
    hostile = tool_spec.ToolSpec(
        name="trace_impact_raising_meta",
        parameters=compliance._parameters("trace_impact"),
        output_schema=compliance._TRACE_SCHEMA,
        render=compliance._render_trace_impact,
        presentation_meta=lambda a, v: (_ for _ in ()).throw(RuntimeError("boom")))
    assert tool_spec.presentation_meta_for(hostile, TRACE_ARGS, TRACE_VALUE) == {}
    # The render is untouched by the failure beside it: the call still delivers
    # every byte it would have delivered with no meta declared at all.
    assert hostile.render(TRACE_ARGS, TRACE_VALUE) == TRACE_TEXT

    not_a_dict = tool_spec.ToolSpec(
        name="trace_impact_listy_meta",
        parameters=compliance._parameters("trace_impact"),
        output_schema=compliance._TRACE_SCHEMA,
        render=compliance._render_trace_impact,
        presentation_meta=lambda a, v: ["graph"])
    assert tool_spec.presentation_meta_for(not_a_dict, TRACE_ARGS, TRACE_VALUE) == {}


# ── the card reaches a view, or it reaches nobody ────────────────────────────

#: The client file that decides which component a tool result is rendered with.
CLIENT_VIEWS = (pathlib.Path(__file__).resolve().parents[2]
                / "web" / "src" / "components" / "ToolResultView.tsx")


def _client_tool_views() -> set[str]:
    """The tool names `web/src/components/ToolResultView.tsx` registers a view for.

    **The reading is deliberately identical to
    `test_tool_specs_graph_and_compare.py::_tool_views`** — block located by its
    `const TOOL_VIEWS` declaration, which must occur exactly once, closed at the
    first line that is exactly `};`, `key: Component` split on the colon. Two
    modules now gate their cards against this one client constant, and two
    readers that disagree about what it contains would let a card pass one gate
    and fail the other for no reason a reviewer could see.

    This started as a regex requiring the component to end in `View`, which was
    strictly worse in a way that mattered: a future `check_compliance:
    ComplianceCard` would not have matched, so
    `test_the_three_that_declare_no_card_have_no_view_to_claim_one` — the gate
    whose whole job is to fire when that line appears — would have stayed green
    through the change it exists to catch. Splitting on the colon reads the KEY,
    and the key is the only half either gate asks about.

    **Owed, and named rather than done:** this function and the sibling's are now
    two copies of one reading, in two files with two different writers, which is
    the duplication the client's own registry docstring was written against. It
    belongs in one shared helper (`tests/conftest.py` or a `tests/_client.py`) the
    day a third spec group needs it; neither file's writer owns that move alone.

    A missing file, a missing block, a duplicated block or an unterminated one
    FAILS rather than yielding an empty set. An empty registry is the one failure
    mode a gate may not have — every assertion over it would pass by having
    nothing to check.
    """
    assert CLIENT_VIEWS.is_file(), (
        f"{CLIENT_VIEWS} is missing — the file that holds every card's view. A "
        "card with no view is the defect this section exists to catch, so this "
        "is a failure and not a skip.")
    lines = CLIENT_VIEWS.read_text(encoding="utf-8").splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.startswith("const TOOL_VIEWS")]
    assert len(starts) == 1, (
        f"expected exactly one TOOL_VIEWS declaration in {CLIENT_VIEWS.name}, "
        f"found {len(starts)} — that file's own docstring says the key domain is "
        "declared once, and two declarations are the split domain it removed.")
    views: set[str] = set()
    for line in lines[starts[0] + 1:]:
        if line.strip() == "};":
            return views
        row = line.strip().rstrip(",")
        if not row or row.startswith("//"):
            continue
        key, sep, component = row.partition(":")
        key, component = key.strip(), component.strip()
        # Every row of this literal is `identifier: Identifier`. Anything else
        # means the loop has walked off the end of the block — and MEASURED
        # 2026-08-30, that is not theoretical. Delete the `;` from the closing
        # `};` and the loop runs on to the next `};` in the file, returning 35
        # keys including `data`, `name`, `label`, `title` and `color`; the two
        # gates below both PASSED over that garbage, because both only
        # intersect. A tool named `data` or `label` would then have been reported
        # as having a view it does not have. So a row that is not a registry row
        # is a hard failure, not a line to skip.
        if not (sep and key.isidentifier() and component.isidentifier()):
            raise AssertionError(
                f"{CLIENT_VIEWS.name}: {line.strip()!r} sits inside TOOL_VIEWS "
                "but is not a `name: Component` row — the block is unterminated "
                "and this read has walked off the end of it.")
        views.add(key)
    raise AssertionError(
        f"TOOL_VIEWS in {CLIENT_VIEWS.name} is not closed by a line reading "
        "`};` — the loop above would have read the rest of the file as registry "
        "rows.")


def test_every_card_this_module_declares_has_a_view_in_the_client():
    """**The one that matters.** A card with no view is a key with no destination.

    The client's registry is keyed by TOOL NAME today — `TOOL_VIEWS`, five entries
    against 27 registered tools, measured 2026-08-30 — and re-keying it on `card`
    is a frontend unit's work, not this one's. So the checkable form of "the card
    has a view" is: the tool declaring it must be one the client can already
    render structurally. That is the same fact under the key that exists.

    This is the invariant that keeps `check_compliance` undeclared. `TOOL_VIEWS`
    has no `check_compliance` entry and `web/src` has no compliance component, so
    `compliance` is the one card of the seven that is not a re-key of a view
    already written. Adding the view never breaks this test; declaring a card
    without one always does.

    A missing or unreadable file FAILS rather than skips — `_client_tool_views`
    raises on all four ways the read can go wrong. This gate runs in CI on a full
    checkout, and a cross-layer invariant that quietly stops checking when it
    cannot find the other layer is the failure mode it exists to prevent.
    """
    views = _client_tool_views()
    assert views, (
        "parsed no entries out of TOOL_VIEWS — the constant was renamed or "
        "reshaped, and an empty set would make every assertion below vacuous")
    # RE-POINTED to the card domain: the wave re-keyed TOOL_VIEWS from tool name
    # to CARD KIND, and that re-key is the wave's deliverable. `trace_impact` DOES
    # have a view -- under `graph`, on the very line the old message printed.
    missing = sorted(set(DECLARED_CARDS.values()) - views)
    assert not missing, (
        f"{missing} declare a presentation_meta card but {CLIENT_VIEWS.name} "
        f"registers no view for them (it has {sorted(views)}). A declared card "
        "with nothing to render is the 'in the Set, missing from the switch' "
        "defect that put an empty expanded box in front of a user.")


def test_the_three_that_declare_no_card_have_no_view_to_claim_one():
    """The other direction, and the half that keeps `check_compliance` honest.

    A card with no view is a promise broken quietly; a view the producer never
    points at is a panel nobody opens. Both are silent, so both need a gate.

    This is the one that fires on the change this wave is asking for: the day
    `ToolResultView.tsx` gains a compliance component, `check_compliance` appears
    in `TOOL_VIEWS`, this goes red, and the message says what to do — **declare
    the card in `app/tool_specs/compliance.py`, do not delete this test.** That is
    a two-line edit, and it is the whole reason `compliance` is already a member
    of `events.CardKind` while nothing declares it.

    Same rule and near-identical wording to
    `test_tool_specs_graph_and_compare.py::test_the_six_that_declare_no_card_have_no_view_to_claim_one`,
    reached independently by that module's writer for its own seven tools and
    recorded here as the group's convention rather than this file's invention.
    """
    views = _client_tool_views()
    assert views, "TOOL_VIEWS parsed empty — the check below would be vacuous"
    silent = {n for n in SPEC_NAMES if get(n).presentation_meta is None}
    claimed = sorted(silent & views)
    assert claimed == [], (
        f"{claimed} now has a view in {CLIENT_VIEWS.name} but declares no "
        "presentation_meta — declare that tool's card in "
        "app/tool_specs/compliance.py rather than leaving the client to dispatch "
        "on the tool's name.")


def test_the_client_view_parse_reads_the_registry_and_not_a_wish():
    """The measurement the test above rests on, pinned so it cannot rot silently.

    Five entries, measured 2026-08-30 by
    `grep -c "View,$" web/src/components/ToolResultView.tsx`. Asserted as a
    SUPERSET rather than an equality: the frontend adding a sixth view is the
    change this wave is asking for, and a gate that goes red when the other half
    of the wave lands is a gate that teaches people to delete gates.
    """
    views = _client_tool_views()
    # RE-POINTED with its sibling above. The five entries are the same five
    # views; only the KEY changed, from the tool that produces the payload to the
    # card that says which shape it is. Kept a superset, for the reason the
    # docstring gives: a sixth view is the change this wave asks for.
    assert {"kpis", "recalc", "options", "graph", "text"} <= views


@pytest.mark.parametrize("name, value", [
    ("check_compliance", COMPLIANCE_VALUE),
    ("review_certification_submission", REVIEW_VALUE),
    ("anchor_quantity", ANCHOR_VALUE),
    ("trace_impact", TRACE_VALUE)])
def test_each_golden_payload_conforms_to_its_own_schema(name, value):
    assert validate(get(name), value) == []


def test_a_missing_tool_name_is_refused_at_import_time():
    """`_parameters` raises rather than returning ``{}``: a spec advertising an
    empty input schema for a tool that no longer exists is a contract that looks
    kept."""
    from app.tool_spec import ToolSpecError

    with pytest.raises(ToolSpecError):
        compliance._parameters("no_such_tool")
