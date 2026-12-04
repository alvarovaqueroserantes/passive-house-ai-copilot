"""Tests for P1-T5: certification_pre_check function and tool registration."""
import pytest

from app import certification_pack as cp
from app import engine as E


# ═══════════════════════════════════════════════════════════════════════════════
# Test fixtures
# ═══════════════════════════════════════════════════════════════════════════════


def _passing_building_dict():
    """A building dict that should pass PH Classic."""
    return {
        "treated_floor_area": 100.0,
        "n50": 0.45,
        "hrv_effective": 0.85,
    }


def _passing_kpi():
    """KPI result for a building that passes all PH Classic criteria."""
    return {
        "specific_heating_demand_kwh_m2": 12.0,
        "specific_cooling_demand_kwh_m2": 8.0,
        "heating_load_w_m2": 9.0,
        "overheating_frequency_pct": 5.0,
        "primary_energy": {
            "per_demand_kwh_m2a": 50.0,
            "per_generation_kwh_m2a": 10.0,
        },
        "certification": {
            "heating_ok": True,
            "cooling_ok": True,
            "airtightness_ok": True,
            "overheating_ok": True,
            "per_ok": True,
        },
    }


def _failing_building_dict():
    """A building dict that should fail PH Classic."""
    return {
        "treated_floor_area": 100.0,
        "n50": 1.5,
    }


def _failing_kpi():
    """KPI result for a building that fails all PH Classic criteria."""
    return {
        "specific_heating_demand_kwh_m2": 32.0,
        "specific_cooling_demand_kwh_m2": 18.0,
        "heating_load_w_m2": 22.0,
        "overheating_frequency_pct": 18.0,
        "primary_energy": {
            "per_demand_kwh_m2a": 85.0,
            "per_generation_kwh_m2a": 0.0,
        },
        "certification": {
            "heating_ok": False,
            "cooling_ok": False,
            "airtightness_ok": False,
            "overheating_ok": False,
            "per_ok": False,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Structure and return-type tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_returns_expected_keys():
    """certification_pre_check should return all required top-level keys."""
    result = cp.certification_pre_check(_passing_building_dict(), _passing_kpi())
    required = [
        "per_criterion", "binding_constraint", "fix_suggestions",
        "overall_status", "estimated_cost_to_pass",
        "target_class", "heating_limit_kwh_m2a", "per_limit_kwh_m2a",
        "renewable_generation_min_kwh_m2a", "criteria_source", "note",
    ]
    for key in required:
        assert key in result, f"Missing key: {key}"


def test_per_criterion_entries_have_required_fields():
    """Each per_criterion entry must have criterion, value, limit, unit, status, gap."""
    result = cp.certification_pre_check(_passing_building_dict(), _passing_kpi())
    required = {"criterion", "value", "limit", "unit", "status", "gap", "detail"}
    for entry in result["per_criterion"]:
        missing = required - set(entry.keys())
        assert not missing, f"Entry {entry['criterion']} missing fields: {missing}"


def test_fix_suggestions_entries_have_required_fields():
    """Each fix suggestion must have action, estimated_saving, cost_eur_per_m2."""
    result = cp.certification_pre_check(_failing_building_dict(), _failing_kpi())
    required = {"action", "estimated_saving", "cost_eur_per_m2", "targets", "description"}
    for entry in result["fix_suggestions"]:
        missing = required - set(entry.keys())
        assert not missing, f"Fix entry missing fields: {missing}"


# ═══════════════════════════════════════════════════════════════════════════════
# Passing / failing logic tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_passing_building_overall_status_pass():
    """A building meeting all criteria should return overall_status='pass'."""
    result = cp.certification_pre_check(_passing_building_dict(), _passing_kpi())
    assert result["overall_status"] == "pass"


def test_passing_building_no_fix_suggestions():
    """A passing building should have zero fix suggestions."""
    result = cp.certification_pre_check(_passing_building_dict(), _passing_kpi())
    assert len(result["fix_suggestions"]) == 0


def test_passing_building_zero_cost():
    """A passing building should have estimated_cost_to_pass == 0."""
    result = cp.certification_pre_check(_passing_building_dict(), _passing_kpi())
    assert result["estimated_cost_to_pass"] == 0


def test_failing_building_overall_status_fail():
    """A building failing criteria should return overall_status='fail'."""
    result = cp.certification_pre_check(_failing_building_dict(), _failing_kpi())
    assert result["overall_status"] == "fail"


def test_failing_building_has_fix_suggestions():
    """A failing building should have at least one fix suggestion."""
    result = cp.certification_pre_check(_failing_building_dict(), _failing_kpi())
    assert len(result["fix_suggestions"]) > 0


def test_failing_building_positive_cost():
    """A failing building should have estimated_cost_to_pass > 0."""
    result = cp.certification_pre_check(_failing_building_dict(), _failing_kpi())
    assert result["estimated_cost_to_pass"] > 0


# ═══════════════════════════════════════════════════════════════════════════════
# Per-criterion correctness tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_heating_demand_fails_when_above_limit():
    """SHD > 15 kWh/m²a should fail the Heating Demand criterion."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["specific_heating_demand_kwh_m2"] = 18.0
    kpi["heating_load_w_m2"] = 12.0  # load also above limit
    result = cp.certification_pre_check(bd, kpi, "Classic")
    hd = [c for c in result["per_criterion"] if c["criterion"] == "Heating Demand"][0]
    assert hd["status"] == "fail"
    assert hd["gap"] > 0


def test_heating_load_alternative_allows_pass_when_shd_fails():
    """PH Classic accepts peak load <= 10 W/m² as alternative to SHD <= 15."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["specific_heating_demand_kwh_m2"] = 18.0  # SHD fails
    kpi["heating_load_w_m2"] = 9.0                 # but load passes
    result = cp.certification_pre_check(bd, kpi, "Classic")
    hd = [c for c in result["per_criterion"] if c["criterion"] == "Heating Demand"][0]
    assert hd["status"] == "pass", f"Expected pass via load alternative, got gap={hd['gap']}"


def test_cooling_demand_fails_when_above_15():
    """SCD > 15 should fail the Cooling Demand criterion."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["specific_cooling_demand_kwh_m2"] = 20.0
    result = cp.certification_pre_check(bd, kpi, "Classic")
    cd = [c for c in result["per_criterion"] if c["criterion"] == "Cooling Demand"][0]
    assert cd["status"] == "fail"
    assert cd["gap"] == pytest.approx(5.0, abs=0.01)


def test_n50_fails_when_above_06():
    """n50 > 0.6 /h should fail the Airtightness criterion."""
    bd = _passing_building_dict()
    bd["n50"] = 1.2
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    n50c = [c for c in result["per_criterion"] if c["criterion"] == "Airtightness n50"][0]
    assert n50c["status"] == "fail"
    assert n50c["gap"] == pytest.approx(0.6, abs=0.01)


def test_overheating_fails_when_above_10_pct():
    """Overheating > 10% should fail."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["overheating_frequency_pct"] = 15.0
    result = cp.certification_pre_check(bd, kpi, "Classic")
    oh = [c for c in result["per_criterion"] if c["criterion"] == "Overheating Frequency"][0]
    assert oh["status"] == "fail"
    assert oh["gap"] == pytest.approx(5.0, abs=0.1)


def test_per_demand_fails_when_above_classic_limit():
    """PER demand > 60 should fail for Classic class."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["primary_energy"]["per_demand_kwh_m2a"] = 75.0
    result = cp.certification_pre_check(bd, kpi, "Classic")
    perc = [c for c in result["per_criterion"] if c["criterion"] == "PER Demand"][0]
    assert perc["status"] == "fail"
    assert perc["gap"] == pytest.approx(15.0, abs=0.1)


# ═══════════════════════════════════════════════════════════════════════════════
# Target class tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_low_energy_heating_limit_30():
    """Low Energy class should use heating limit of 30 kWh/m²a."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["specific_heating_demand_kwh_m2"] = 25.0  # fails Classic, passes Low Energy
    kpi["heating_load_w_m2"] = 12.0
    result = cp.certification_pre_check(bd, kpi, "Low Energy")
    hd = [c for c in result["per_criterion"] if c["criterion"] == "Heating Demand"][0]
    assert hd["status"] == "pass"
    assert result["heating_limit_kwh_m2a"] == 30.0


def test_enerphit_heating_limit_25():
    """EnerPHit class should use heating limit of 25 kWh/m²a."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["specific_heating_demand_kwh_m2"] = 22.0  # passes EnerPHit
    kpi["heating_load_w_m2"] = 12.0
    result = cp.certification_pre_check(bd, kpi, "EnerPHit")
    assert result["heating_limit_kwh_m2a"] == 25.0
    hd = [c for c in result["per_criterion"] if c["criterion"] == "Heating Demand"][0]
    # SHD=22 <= 25, load=12 > 10 → demand-or-load: 22 <= 25 → pass
    assert hd["status"] == "pass"


def test_plus_includes_renewable_generation():
    """Plus class should include a Renewable Generation criterion."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Plus")
    ren_criteria = [c for c in result["per_criterion"] if c["criterion"] == "Renewable Generation"]
    assert len(ren_criteria) == 1
    assert result["renewable_generation_min_kwh_m2a"] == 60.0


def test_plus_renewable_generation_fails_when_below_60():
    """PER generation < 60 should fail Renewable Gen for Plus."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["primary_energy"]["per_generation_kwh_m2a"] = 30.0
    result = cp.certification_pre_check(bd, kpi, "Plus")
    ren = [c for c in result["per_criterion"] if c["criterion"] == "Renewable Generation"][0]
    assert ren["status"] == "fail"
    assert ren["gap"] == pytest.approx(-30.0, abs=0.1)


def test_premium_renewable_generation_fails_when_below_120():
    """PER generation < 120 should fail Renewable Gen for Premium."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    kpi["primary_energy"]["per_generation_kwh_m2a"] = 65.0
    result = cp.certification_pre_check(bd, kpi, "Premium")
    assert result["renewable_generation_min_kwh_m2a"] == 120.0
    ren = [c for c in result["per_criterion"] if c["criterion"] == "Renewable Generation"][0]
    assert ren["status"] == "fail"


def test_premium_per_limit_30():
    """Premium class PER limit should be 30 kWh/m²a."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Premium")
    assert result["per_limit_kwh_m2a"] == 30.0


def test_classic_does_not_include_renewable_generation():
    """Classic class should NOT have a Renewable Generation criterion."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    ren_criteria = [c for c in result["per_criterion"] if c["criterion"] == "Renewable Generation"]
    assert len(ren_criteria) == 0


def test_unknown_target_class_falls_back_to_classic():
    """Unknown target_class should fall back to Classic with defaults."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "BogusClass")
    assert result["target_class"] == "Classic"
    assert result["heating_limit_kwh_m2a"] == 15.0
    assert result["per_limit_kwh_m2a"] == 60.0


# ═══════════════════════════════════════════════════════════════════════════════
# Binding constraint tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_binding_constraint_is_worst_criterion():
    """The binding constraint should be the criterion with the largest gap."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    bc = result["binding_constraint"]
    # PER gap should be worst: 85 - 60 = 25
    assert bc["criterion"] == "PER Demand"
    assert bc["gap"] == pytest.approx(25.0, abs=0.1)


def test_binding_constraint_has_required_fields():
    """Binding constraint dict should have criterion, gap, value, limit, unit."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    bc = result["binding_constraint"]
    for field in ("criterion", "gap", "value", "limit", "unit", "detail"):
        assert field in bc, f"Binding constraint missing field: {field}"


# ═══════════════════════════════════════════════════════════════════════════════
# Fix suggestion tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_fix_suggestions_ranked_by_cost_effectiveness():
    """Fix suggestions should be ranked with cost_effectiveness field."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    for fs in result["fix_suggestions"]:
        assert "cost_effectiveness" in fs
        assert fs["cost_effectiveness"] > 0


def test_no_duplicate_fix_targets():
    """Fix suggestions should not duplicate primary target categories."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    primary_targets = [fs["targets"][0] for fs in result["fix_suggestions"]]
    assert len(primary_targets) == len(set(primary_targets)), \
        f"Duplicate primary targets in fix suggestions: {primary_targets}"


def test_fix_suggestions_max_8():
    """Fix suggestions should not exceed 8 entries."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    assert len(result["fix_suggestions"]) <= 8


# ═══════════════════════════════════════════════════════════════════════════════
# Cost estimation tests
# ═══════════════════════════════════════════════════════════════════════════════


def test_cost_scales_with_tfa():
    """Estimated cost should scale linearly with treated floor area."""
    kpi = _failing_kpi()
    bd_small = {"treated_floor_area": 50.0, "n50": 1.5}
    bd_large = {"treated_floor_area": 200.0, "n50": 1.5}

    cost_small = cp.certification_pre_check(bd_small, kpi, "Classic")["estimated_cost_to_pass"]
    cost_large = cp.certification_pre_check(bd_large, kpi, "Classic")["estimated_cost_to_pass"]

    # Should scale roughly 4x (200/50)
    assert cost_large > cost_small
    ratio = cost_large / max(cost_small, 1)
    assert 3.0 <= ratio <= 5.0, f"Cost ratio {ratio:.2f} not in expected range [3,5]"


def test_estimated_cost_is_float():
    """estimated_cost_to_pass should be a float (or int)."""
    bd = _failing_building_dict()
    kpi = _failing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    assert isinstance(result["estimated_cost_to_pass"], (int, float))


# ═══════════════════════════════════════════════════════════════════════════════
# Disclaimer test
# ═══════════════════════════════════════════════════════════════════════════════


def test_result_contains_design_stage_disclaimer():
    """Every result should include the design-stage disclaimer in the note field."""
    bd = _passing_building_dict()
    kpi = _passing_kpi()
    result = cp.certification_pre_check(bd, kpi, "Classic")
    assert "DESIGN-STAGE ESTIMATE" in result["note"]
    assert "NOT A PASSIVE HOUSE CERTIFICATION" in result["note"]


# ═══════════════════════════════════════════════════════════════════════════════
# Full engine integration test
# ═══════════════════════════════════════════════════════════════════════════════


def test_certification_pre_check_with_real_engine_output():
    """certification_pre_check should work with actual engine.calculate() output."""
    b = E.Building(
        treated_floor_area=100, n50=0.6, net_volume=250, hrv_effective=0.8,
        opaque_components=[
            E.OpaqueComponent("Walls", 150, 0.13),
            E.OpaqueComponent("Roof", 100, 0.11),
            E.OpaqueComponent("Floor", 100, 0.14, boundary="ground"),
        ],
        windows=[E.Window("S", 20, 0.85, 0.5, 0.3, "south", 0.9)],
        thermal_bridges=[E.ThermalBridge("J", 0.01, 60)],
    )
    clim = E.Climate(
        id="SYN", name="Synthetic", country="XX",
        ext_temp=[0, 1, 4, 8, 13, 17, 19, 18, 14, 9, 4, 1],
        rad_north=[10]*12, rad_east=[15]*12, rad_south=[35]*12,
        rad_west=[15]*12, rad_horizontal=[20]*12,
        heating_design_temp=-10.0,
    )
    kpi = E.calculate(b, clim)

    bd = {"treated_floor_area": b.treated_floor_area, "n50": b.n50}
    result = cp.certification_pre_check(bd, kpi, "Classic")

    assert "per_criterion" in result
    assert "binding_constraint" in result
    assert "fix_suggestions" in result
    assert result["overall_status"] in ("pass", "fail")
    # Golden building is known to fail (SHD ≈ 25.6 > 15), so it should fail
    assert result["overall_status"] == "fail"
    # Heating Demand should be the most prominent issue
    hd = [c for c in result["per_criterion"] if c["criterion"] == "Heating Demand"][0]
    assert hd["status"] == "fail"
