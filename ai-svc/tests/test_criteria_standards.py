"""Unit tests for criteria_standards.py against a SYNTHETIC values dict — no
workbook, no LibreOffice. Numbers below are the reference file's own values as
recorded in ai-svc/tests/fixtures/enerphit-cells.json (zone 3, cool-temperate, T11 =
"30-BODYE Low Energy Building"), so a test failure here means this module disagrees
with a number openpyxl actually read off the file, not a guess.

Motivation: conversation 787d964f7cff turn 3 — see
app/criteria_standards.py's module docstring.
"""
from __future__ import annotations

import pytest

from app import criteria_standards as cs


# ── a synthetic "this file" values dict, matching enerphit-cells.json ────────

def _base_values() -> dict:
    values = {
        cs.SELECTOR_CELL: "30-BODYE Low Energy Building",
        cs.SELECTOR_LABEL_CELL: "Planned energy standard",
        cs.NEW_BUILD_CELL: "1-New building",
        cs.STANDARD_INDEX_CELL: 3,
        cs.METHOD_CODE_CELL: 30,
        cs.COMPONENT_METHOD_FLAG_CELL: False,
        cs.NEW_BUILD_INDEX_CELL: 1,
        cs.ZONE_CELL: "3: Cool-temperate",
        cs.ACTIVE_N50_LIMIT_CELL: 1.0,
        cs.ENERPHIT_N50_LIMIT_CELL: 1.0,
        cs.MECHANICAL_COOLING_FLAG_CELL: False,
        cs.STANDARD_PE_CRITERION_FLAG_CELL: True,
        "Verification!E59": "EnerPHit (retrofit): Component characteristics",
    }
    # criteria matrix, rows 36-56 (docs/phpp-graph.md)
    row_values = {
        36: {"I": 80.98774080038167, "K": 30, "AM": 15, "AN": "-", "AO": 25, "AP": None,
             "AQ": 30, "AR": None, "AS": "-", "AT": "-"},
        37: {"I": 31.491265161803383, "K": "-", "AM": "-", "AN": 10, "AO": "-", "AP": None,
             "AQ": "-", "AR": None, "AS": "-", "AT": "-"},
        39: {"I": "-", "K": "-", "AM": "-", "AN": "-", "AO": "-", "AP": "-",
             "AQ": "-", "AR": "-", "AS": "-", "AT": "-"},
        40: {"I": 0.273972602739726, "K": 10, "AM": 10, "AN": None, "AO": 10, "AP": None,
             "AQ": 10, "AR": None, "AS": "-", "AT": None},
        41: {"I": 0.273972602739726, "K": 20, "AM": 20, "AN": None, "AO": 20, "AP": None,
             "AQ": 20, "AR": None, "AS": "-", "AT": None},
        43: {"I": 0.6, "K": 1, "AM": 0.6, "AN": None, "AO": 1, "AP": None,
             "AQ": 1, "AR": None, "AS": "-", "AT": None},
        53: {"I": 218.5835193033292, "K": "-", "AM": "-", "AN": None, "AO": "-", "AP": None,
             "AQ": "-", "AR": None, "AS": "-", "AT": None},
        55: {"I": 119.42171659336289, "K": 75, "AM": 60, "AN": 75, "AO": 176, "AP": 176,
             "AQ": 75, "AR": 90, "AS": "-", "AT": "-"},
    }
    for row, cols in row_values.items():
        for col, val in cols.items():
            values[cs._vc(col, row)] = val
    # row-36 zone array (AV..BB = zones 1..7)
    for col, val in zip(cs._ZONE_ARRAY_ROW36_COLUMNS, (35, 30, 25, 20, 15, 15, 15)):
        values[cs._vc(col, 36)] = val
    # row-55 by-class arrays
    for col, val in zip(cs._PER_CLASS_COLUMNS["enerphit"], (176, 111, 96)):
        values[cs._vc(col, 55)] = val
    for col, val in zip(cs._PER_CLASS_COLUMNS["passive_house"], (60, 45, 30)):
        values[cs._vc(col, 55)] = val
    # component-method table, rows 61-78 (docs §3.1, zone-3 column)
    component_values = {
        61: (0.2207, 0.15), 62: (10.10, 10.54), 63: (None, 0.35),
        64: (None, 0.15), 65: (None, 0.15), 66: (None, 0.15),
        67: (None, 0.35), 68: (None, 0.35), 69: (None, 0.35),
        70: (92.46, "-"), 71: (92.46, "-"),
        72: (1.401, 0.8527), 73: (None, 1.0027), 74: (None, 1.1027),
        75: (0.39, 0), 76: (110.84, "-"),
        77: (79.53, 75), 78: (None, "-"),
    }
    for row, (i_val, z_val) in component_values.items():
        values[cs._vc("I", row)] = i_val
        values[cs._vc("Z", row)] = z_val
        values[cs._vc("K", row)] = "-"  # masked: AA18 is False on this file
    return values


def test_localized_v10_6_labels_pass_structural_layout_check():
    values = _base_values()
    values[cs.SELECTOR_LABEL_CELL] = "Geplanter Energiestandard"
    values["Verification!E59"] = "EnerPHit (Sanierung): Bauteileigenschaften"
    assert cs.check_layout(values, language="de")["recognised"] is True


# ── selector / zone ────────────────────────────────────────────────────────────

def test_resolve_selector_decodes_the_file_the_way_phpp_itself_does():
    sel = cs.resolve_selector(_base_values())
    assert sel["standard_name"] == "bodye_low_energy_building"
    assert sel["is_component_method"] is False
    assert sel["is_new_build"] is True
    assert sel["value"] == "30-BODYE Low Energy Building"


def test_resolve_zone_reads_the_leading_digit_and_the_name():
    zone = cs.resolve_zone(_base_values())
    assert zone == {"cell": "Climate!D13", "raw": "3: Cool-temperate",
                    "zone": 3, "name": "Cool-temperate"}


def test_resolve_zone_is_none_when_the_cell_is_not_the_expected_shape():
    values = _base_values()
    values[cs.ZONE_CELL] = "N/A"
    assert cs.resolve_zone(values) is None


# ── layout ─────────────────────────────────────────────────────────────────────

def test_layout_is_recognised_on_a_matching_sheet():
    assert cs.check_layout(_base_values()) == {"recognised": True, "reason": None}


def test_layout_is_not_recognised_when_the_label_cells_do_not_match():
    values = _base_values()
    values[cs.SELECTOR_LABEL_CELL] = "Some other label"
    out = cs.check_layout(values)
    assert out["recognised"] is False
    assert "T10" in out["reason"]

    values2 = _base_values()
    del values2["Verification!E59"]
    out2 = cs.check_layout(values2)
    assert out2["recognised"] is False
    assert "E59" in out2["reason"]
    # Repair round non-blocking finding: item 7's own wording ("empty or
    # errored — the recalc cannot tell") had no pinning test — an absent
    # coordinate (this is what `evaluate_change`'s `extra.after` looks like
    # for a cell the engine could not read back) must never be reported as
    # "the model is broken" on its own; it must read as genuinely undecidable.
    assert "empty or errored" in out2["reason"]
    assert "the recalc cannot tell" in out2["reason"]


# ── exactness predicate ─────────────────────────────────────────────────────────

def test_exactness_predicate_holds_when_n50_limits_already_agree():
    values = _base_values()  # Z43 == AO43 == 1.0 on this file
    out = cs.exactness_predicate(values)
    assert out["exact"] is True
    assert "Z43 == AO43" in out["reason"]


def test_exactness_predicate_holds_without_mechanical_cooling_and_standard_criterion():
    values = _base_values()
    values[cs.ACTIVE_N50_LIMIT_CELL] = 0.6  # break the Z43==AO43 branch
    out = cs.exactness_predicate(values)
    # AB30=False, AE16=True still hold, so the OTHER branch carries it
    assert out["exact"] is True
    assert "standard PE/PER criterion" in out["reason"]


def test_exactness_predicate_fails_with_mechanical_cooling_and_a_different_active_n50():
    """The concrete failure mode the doc names: a Passive-House-selected file
    (Z43=0.6) with mechanical cooling — neither branch holds, so the cooling/PE/PER
    limits read for a standard other than the file's own are NOT exact."""
    values = _base_values()
    values[cs.ACTIVE_N50_LIMIT_CELL] = 0.6
    values[cs.MECHANICAL_COOLING_FLAG_CELL] = True
    out = cs.exactness_predicate(values)
    assert out["exact"] is False
    assert "certification_standard" in out["reason"]


# ── criteria matrix ──────────────────────────────────────────────────────────────

def test_build_criteria_table_reads_the_files_own_passive_house_column():
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "passive_house")}
    heating = rows["specific_heating_demand"]
    assert heating["value"] == pytest.approx(80.98774080038167)
    assert heating["limit"] == 15
    assert heating["limit_cell"] == "Verification!AM36"
    assert heating["verdict"] == "fail"          # 80.99 > 15



def test_n50_verdict_uses_phpps_own_rounding_not_a_strict_equality():
    # I43 = 0.6, PH limit AM43 = 0.6: ROUND(0.6, 1) <= 0.6 is a PASS.
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "passive_house")}
    assert rows["airtightness_n50"]["verdict"] == "pass"


def test_heating_demand_under_enerphit_reads_the_zone_array_not_the_masked_ao36():
    """The concrete bug the doc calls out: AO36 on THIS file already reads 25
    (AG36 is False here), but the zone-array read must be used regardless, because
    a file that DOES have AG36=True would mask AO36 to "-" and a caller checking
    'what would EnerPHit require' must not inherit that mask."""
    values = _base_values()
    rows = {r["criterion"]: r for r in cs.build_criteria_table(values, "enerphit")}
    heating = rows["specific_heating_demand"]
    assert heating["limit"] == 25
    assert heating["limit_cell"] == "Verification!AX36"   # zone 3 of AV:BB
    assert heating["verdict"] == "fail"                    # 80.99 > 25
    assert "selector-independent" in heating["limit_exactness_reason"]

    # And when the file's OWN AO36 happens to be masked to "-" (component method
    # active), the zone-array read must still return the real number.
    values[cs.COMPONENT_METHOD_FLAG_CELL] = True
    values[cs._vc("AO", 36)] = "-"
    rows2 = {r["criterion"]: r for r in cs.build_criteria_table(values, "enerphit")}
    assert rows2["specific_heating_demand"]["limit"] == 25


def test_component_method_has_no_heating_demand_criterion():
    """Rows the component method applies NO criterion to are dropped, not printed
    with a limit and a fail — the concrete rule the module docstring names."""
    rows = cs.build_criteria_table(_base_values(), "enerphit", include_heating=False)
    keys = {r["criterion"] for r in rows}
    assert "specific_heating_demand" not in keys
    assert "peak_heating_load" not in keys
    assert "cooling_demand" in keys   # everything else stays


def test_per_demand_reads_the_by_class_array_never_the_class_selected_cell():
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "enerphit")}
    per = rows["per_demand"]
    assert per["limit"] == 176                       # AY55 (Classic), not AO55
    assert per["limit_cell"] == "Verification!AY55"
    assert per["per_class"] == {"classic": 176, "plus": 111, "premium": 96}
    assert per["verdict"] == "pass"                    # 119.42 <= 176


def test_per_demand_under_a_standard_with_no_class_reads_the_plain_cell():
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "bodye_low_energy_building")}
    per = rows["per_demand"]
    assert per.get("per_class") is None
    assert per["limit"] == 75 and per["limit_cell"] == "Verification!AQ55"


def test_path1_criteria_carry_selector_dependent_when_the_predicate_fails():
    values = _base_values()
    values[cs.ACTIVE_N50_LIMIT_CELL] = 0.6
    values[cs.MECHANICAL_COOLING_FLAG_CELL] = True
    rows = {r["criterion"]: r for r in cs.build_criteria_table(values, "enerphit")}
    assert rows["cooling_demand"]["limit_exactness"] == "selector_dependent"
    assert rows["primary_energy"]["limit_exactness"] == "selector_dependent"
    assert rows["per_demand"]["limit_exactness"] == "selector_dependent"
    # overheating/humidity/n50 are selector-independent and stay exact
    assert rows["overheating_frequency"]["limit_exactness"] == "exact"


def test_unknown_standard_raises():
    with pytest.raises(ValueError):
        cs.build_criteria_table(_base_values(), "not_a_standard")


def test_alt_column_is_read_never_assumed():
    """Passive House's heating-load ALTERNATIVE (AN37=10) is a real criterion —
    the criterion column (AM37) is "-" (no direct load limit for PH; it only
    applies via the alternative). EnerPHit's own alternative column (AP37) is
    blank on this file — the module must read each standard's own alternative
    column, not copy PH's rule onto EnerPHit (the unit brief's concrete
    instruction)."""
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "passive_house")}
    load = rows["peak_heating_load"]
    assert load["limit"] == "-" and load["verdict"] == "-"      # no CRITERION-column limit
    assert load["alt_limit"] == 10 and load["alt_limit_cell"] == "Verification!AN37"
    assert load["alt_verdict"] == "fail"                        # round(31.49, 0) = 31 > 10

    enerphit_rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "enerphit")}
    enerphit_load = enerphit_rows["peak_heating_load"]
    assert enerphit_load["alt_limit"] is None and enerphit_load["alt_verdict"] is None


def test_group_verdict_implements_the_demand_or_load_alternative():
    """PHPP's own group rule (Verification!AD36): a Passive House heating group
    passes if EITHER the demand path clears (fails here, 80.99 > 15) OR the load
    path does. With a bad demand AND a bad load, both paths fail and so does the
    group — but flip the load under 10 and the SAME rows must pass as a group,
    which is the concrete behaviour test 7's fix exists to restore."""
    from app import toolkit

    rows = cs.build_criteria_table(_base_values(), "passive_house")
    heating_rows = [r for r in rows if r["group"] == "heating"]
    assert toolkit._compliance_group_verdict(heating_rows) == "fail"  # 80.99 > 15, 31.49 > 10

    values = _base_values()
    values["Verification!I37"] = 8.0     # under the 10 W/m² alternative
    rows2 = cs.build_criteria_table(values, "passive_house")
    heating_rows2 = [r for r in rows2 if r["group"] == "heating"]
    assert toolkit._compliance_group_verdict(heating_rows2) == "pass"  # load alternative clears it


# ── component-method table ────────────────────────────────────────────────────

def test_build_component_table_reads_the_zone_resolved_limit_not_the_masked_k():
    rows = {r["criterion"]: r for r in cs.build_component_table(_base_values())}
    windows = rows["windows_uw_installed_vertical"]
    assert windows["label"] == "Windows/Entrance doors (UW/D,installed)"
    assert windows["value"] == pytest.approx(1.401)
    assert windows["limit"] == pytest.approx(0.8527)
    assert windows["limit_cell"] == "Verification!Z72"
    assert windows["verdict"] == "fail"                # 1.40 > 0.85

    envelope = rows["envelope_to_exterior_air"]
    assert envelope["limit"] == 0.15 and envelope["verdict"] == "fail"


def test_component_table_flags_zone_dependent_rows_only_in_hot_climates():
    values = _base_values()   # zone 3
    rows = {r["criterion"]: r for r in cs.build_component_table(values)}
    assert rows["envelope_to_zone_x"]["limit_exactness"] == "exact"
    assert rows["ventilation_humidity_recovery"]["limit_exactness"] == "exact"

    # Zone text alone drives resolve_zone; the Z-cells are already file-resolved,
    # so nothing needs writing for zone 6 except the one row this test moves.
    values[cs.ZONE_CELL] = "6: Hot"
    values[cs._vc("Z", 64)] = 0.15
    rows2 = {r["criterion"]: r for r in cs.build_component_table(values)}
    assert rows2["envelope_to_zone_x"]["limit_exactness"] == "zone_dependent"
    assert rows2["ventilation_humidity_recovery"]["limit_exactness"] == "zone_dependent"
    # non-gated rows are unaffected by the zone
    assert rows2["envelope_to_exterior_air"]["limit_exactness"] == "exact"


def test_required_coords_are_all_verification_or_climate_and_deduplicated():
    coords = cs.required_coords()
    assert len(coords) == len(set(coords))
    assert all(c.startswith("Verification!") or c.startswith("Climate!") for c in coords)
    assert "Verification!I36" in coords and "Verification!Z72" in coords
    assert "Verification!AY55" in coords and "Verification!AX36" in coords


# ── repair round (2026-08-23): PHPP's own rounding, row 75's broken cell,
# `digits_for` for the toolkit's display layer ───────────────────────────────

def test_digits_for_reads_the_row_definitions_never_a_second_copy():
    assert cs.digits_for("specific_heating_demand") == 0
    assert cs.digits_for("airtightness_n50") == 1
    assert cs.digits_for("windows_uw_installed_vertical") == 2   # component row
    assert cs.digits_for("not_a_criterion") is None


def test_criteria_and_component_rows_carry_their_own_digits():
    rows = {r["criterion"]: r for r in cs.build_criteria_table(_base_values(), "passive_house")}
    assert rows["airtightness_n50"]["digits"] == 1
    crows = {r["criterion"]: r for r in cs.build_component_table(_base_values())}
    assert crows["windows_uw_installed_vertical"]["digits"] == 2


def test_verdict_rounds_the_limit_too_not_only_the_value():
    """docs §3.1: `K{r} = ROUND(Z{r}, d)` — PHPP never compares a rounded value
    against a raw limit cell. 0.204 rounds to 0.20 at digits=2; a limit of
    0.204999 would wrongly fail 0.20 <= 0.204999 as false-precision if the
    limit itself were left unrounded at 0.204999 instead of PHPP's own 0.20."""
    assert cs._verdict(0.204, 0.204999, "<=", 2) == "pass"
    assert cs._verdict(0.21, 0.204999, "<=", 2) == "fail"


def test_glazing_g_value_row_75_is_not_evaluable_not_a_spurious_pass():
    """docs §6: Verification!Z75 reads 0 on every file this module has seen
    because Windows!MB29's own SUMIF matches nothing — a limit of 0 must not be
    printed as a criterion any g-value satisfies."""
    values = _base_values()
    row = {r["criterion"]: r for r in cs.build_component_table(values)}["glazing_g_value"]
    assert row["verdict"] is None
    assert row["limit_exactness"] == "not_evaluable"
    assert "Windows!MB29" in row["limit_exactness_reason"]

    # A file whose Z75 genuinely carries a real limit is unaffected.
    values2 = _base_values()
    values2[cs._vc("Z", 75)] = 0.5
    row2 = {r["criterion"]: r for r in cs.build_component_table(values2)}["glazing_g_value"]
    assert row2["limit_exactness"] == "exact" and row2["verdict"] in ("pass", "fail")


# ── Lote C rulings (2026-08-23): one rule, one vocabulary, disjoint lists ─────

def test_judge_uses_phpp_rounding_and_a_margin_whose_sign_agrees():
    """30.4 against a 30 limit is a PASS in PHPP (ROUND(30.4,0) = 30 <= 30) with
    margin 0.0 — the Lote C review found the file path calling it a fail by
    -0.4 while the standard paths called it a pass."""
    from app import criteria_standards as cs
    assert cs.judge("specific_heating_demand", 30.4, 30) == ("pass", 0.0)
    assert cs.judge("specific_heating_demand", 30.6, 30) == ("fail", -1.0)
    assert cs.judge("airtightness_n50", 0.64, 0.6) == ("pass", 0.0)   # ROUND(0.64,1) = 0.6
    verdict, margin = cs.judge("airtightness_n50", 0.66, 0.6)
    assert verdict == "fail" and margin == -0.1
    assert cs.judge("ventilation_heat_recovery", 79.5, 75, ">=") == ("pass", 5.0)
    assert cs.judge("specific_heating_demand", "n/a", 30) == (None, None)
    assert cs.judge("specific_heating_demand", 12.0, "-") == ("-", None)
    # an unknown key still judges, at one decimal
    assert cs.judge("made_up", 1.04, 1.0) == ("pass", 0.0)
