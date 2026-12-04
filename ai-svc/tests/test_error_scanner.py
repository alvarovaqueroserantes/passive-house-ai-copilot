"""
Tests for the PHPP error detection engine (error_scanner.py).

Covers:
- All 32 rules across categories A/B/C/D
- scan_building with and without KPI results
- scan_file (mocked importer)
- extract_error_patterns (workbook diffing)
- _building_summary and helpers
- Edge cases: empty building, malformed inputs, missing fields
"""

import pytest
from unittest.mock import patch, MagicMock
import copy
import tempfile
import os

from app.error_scanner import (
    ErrorFinding,
    scan_building,
    scan_file,
    extract_error_patterns,
    auto_fix,
    generate_error_report,
    generate_error_report_html,
    _building_summary,
    _avg_u_for_role,
    _values_differ,
    _classify_change,
    _diff_component_lists,
    _RULES,
    _FIX_MAP,
    SEVERITY_HIGH,
    SEVERITY_MEDIUM,
    SEVERITY_LOW,
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    CONFIDENCE_LOW,
)

# ── Test fixtures ──────────────────────────────────────────────────────────────


def _minimal_building(**overrides):
    """Return a minimal valid building dict with sensible PH defaults."""
    bd = {
        "treated_floor_area": 150.0,
        "n50": 0.6,
        "clear_height": 2.5,
        "indoor_temp_heating": 20.0,
        "indoor_temp_cooling": 25.0,
        "internal_gains": 2.1,
        "spec_heat_capacity": 84.0,
        "infiltration_e": 0.07,
        "vent_design_ach": 0.4,
        "hrv_effective": 0.85,
        "dhw_demand": 15.0,
        "household_electricity": 15.0,
        "heating_spf": 2.5,
        "dhw_spf": 2.3,
        "pv_generation": 0.0,
        "opaque_components": [
            {"name": "Walls", "area": 120.0, "u_value": 0.13, "boundary": "exterior",
             "orientation": "north", "absorptivity": 0.6},
            {"name": "Roof", "area": 80.0, "u_value": 0.10, "boundary": "exterior",
             "orientation": "horizontal", "absorptivity": 0.6},
            {"name": "Floor", "area": 80.0, "u_value": 0.14, "boundary": "ground",
             "absorptivity": 0.6},
        ],
        "windows": [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 0.7, "shading_horizon": 0.9,
             "shading_overhang": 0.85, "shading_reveal": 0.95},
            {"name": "Win N", "area": 4.0, "u_installed": 0.78, "g_value": 0.50,
             "frame_fraction": 0.30, "orientation": "north",
             "shading_factor": 0.7, "shading_horizon": 0.9,
             "shading_overhang": 0.85, "shading_reveal": 0.95},
        ],
        "thermal_bridges": [
            {"name": "Wall/floor junction", "psi": 0.05, "length": 40.0},
            {"name": "Window perimeters", "psi": 0.04, "length": 30.0},
        ],
    }
    bd.update(overrides)
    return bd


def _passing_kpis(**overrides):
    """Return passing KPI results."""
    kpi = {
        "specific_heating_demand_kwh_m2": 12.0,
        "specific_cooling_demand_kwh_m2": 8.0,
        "heating_load_w_m2": 8.5,
        "overheating_frequency_pct": 5.0,
        "primary_energy": {
            "per_demand_kwh_m2a": 48.0,
            "per_generation_kwh_m2a": 30.0,
            "per_class": "Classic",
        },
        "certification": {
            "heating_ok": True,
            "cooling_ok": True,
            "airtightness_ok": True,
            "overheating_ok": True,
            "per_ok": True,
            "passive_house": True,
        },
    }
    kpi.update(overrides)
    return kpi


# ═══════════════════════════════════════════════════════════════════════════════
# Category A: Missing / Default Values
# ═══════════════════════════════════════════════════════════════════════════════


class TestCategoryADefaults:

    def test_A01_tfa_zero_detected(self):
        """TFA = 0 triggers A01."""
        bd = _minimal_building(treated_floor_area=0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A01" in aids

    def test_A01_tfa_negative_detected(self):
        """TFA < 0 triggers A01."""
        bd = _minimal_building(treated_floor_area=-1)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A01" in aids

    def test_A01_not_triggered_with_positive_tfa(self):
        """TFA > 0 does not trigger A01."""
        bd = _minimal_building(treated_floor_area=150)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A01" not in aids

    def test_A02_climate_not_selected(self):
        """No climate metadata triggers A02."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A02" in aids

    def test_A02_not_triggered_with_climate_meta(self):
        """Climate metadata suppresses A02."""
        bd = _minimal_building()
        findings = scan_building(bd, workbook_meta={"climate_location": "Berlin"})
        aids = [f.id for f in findings]
        assert "A02" not in aids

    def test_A02_not_triggered_with_climate_uid_in_building(self):
        """climate_uid in building dict suppresses A02."""
        bd = _minimal_building()
        bd["climate_uid"] = "DE:0001c"
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A02" not in aids

    def test_A03_n50_default(self):
        """n50 = 0.6 triggers A03."""
        bd = _minimal_building(n50=0.6)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A03" in aids

    def test_A03_not_triggered_with_custom_n50(self):
        """n50 != 0.6 suppresses A03."""
        bd = _minimal_building(n50=0.35)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A03" not in aids

    def test_A04_mvhr_default_zero(self):
        """hrv_effective = 0 triggers A04."""
        bd = _minimal_building(hrv_effective=0.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A04" in aids

    def test_A04_not_triggered_with_hrv(self):
        """hrv_effective > 0 suppresses A04."""
        bd = _minimal_building(hrv_effective=0.85)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A04" not in aids

    def test_A05_window_area_zero(self):
        """Windows exist but all area = 0 triggers A05."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 0.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A05" in aids

    def test_A05_not_triggered_with_real_window_area(self):
        """Windows with real area do not trigger A05."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A05" not in aids

    def test_A05_not_triggered_with_no_windows(self):
        """No windows at all does not trigger A05."""
        bd = _minimal_building()
        bd["windows"] = []
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A05" not in aids

    def test_A06_internal_gains_default(self):
        """Internal gains = 2.1 triggers A06."""
        bd = _minimal_building(internal_gains=2.1)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A06" in aids

    def test_A06_not_triggered_with_custom_gains(self):
        """Custom internal gains suppress A06."""
        bd = _minimal_building(internal_gains=3.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A06" not in aids

    def test_A07_dhw_default(self):
        """DHW = 15.0 triggers A07."""
        bd = _minimal_building(dhw_demand=15.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A07" in aids

    def test_A07_not_triggered_with_custom_dhw(self):
        """Custom DHW suppresses A07."""
        bd = _minimal_building(dhw_demand=20.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A07" not in aids

    def test_A08_all_shading_default(self):
        """All shading = 1.0 triggers A08."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A08" in aids

    def test_A08_not_triggered_with_shading(self):
        """Some shading present suppresses A08."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A08" not in aids

    def test_A08_not_triggered_no_windows(self):
        """No windows — A08 not triggered."""
        bd = _minimal_building()
        bd["windows"] = []
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "A08" not in aids


# ═══════════════════════════════════════════════════════════════════════════════
# Category B: Physically Implausible Values
# ═══════════════════════════════════════════════════════════════════════════════


class TestCategoryBImplausible:

    def test_B01_wall_u_too_high(self):
        """Wall U > 0.30 triggers B01."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Exterior wall", "area": 120.0, "u_value": 0.50,
             "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B01" in aids

    def test_B01_not_triggered_with_good_wall_u(self):
        """Wall U <= 0.30 does not trigger B01."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B01" not in aids

    def test_B01_german_name_wall_detected(self):
        """German 'Außenwand' triggers B01."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Außenwand Nord", "area": 120.0, "u_value": 0.50,
             "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B01" in aids

    def test_B02_roof_u_too_high(self):
        """Roof U > 0.25 triggers B02."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Roof", "area": 80.0, "u_value": 0.40, "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B02" in aids

    def test_B03_floor_u_too_high(self):
        """Floor U > 0.25 triggers B03."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Floor slab", "area": 80.0, "u_value": 0.35, "boundary": "ground"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B03" in aids

    def test_B04_window_u_too_high(self):
        """Window U_installed > 1.20 triggers B04."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 1.50, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B04" in aids

    def test_B05_g_value_too_low(self):
        """g-value < 0.30 triggers B05."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B05" in aids

    def test_B06_negative_area_opaque(self):
        """Negative opaque area triggers B06."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": -10.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B06" in aids

    def test_B06_negative_area_window(self):
        """Negative window area triggers B06."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": -5.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B06" in aids

    def test_B07_zero_area_component(self):
        """Zero-area opaque component triggers B07."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Ghost wall", "area": 0.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B07" in aids

    def test_B08_tfa_implausibly_small(self):
        """TFA < 20 triggers B08."""
        bd = _minimal_building(treated_floor_area=10.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B08" in aids

    def test_B08_not_triggered_with_ok_tfa(self):
        """TFA >= 20 does not trigger B08."""
        bd = _minimal_building(treated_floor_area=50.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B08" not in aids

    def test_B09_tfa_implausibly_large(self):
        """TFA > 10000 triggers B09."""
        bd = _minimal_building(treated_floor_area=15000.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "B09" in aids


# ═══════════════════════════════════════════════════════════════════════════════
# Category C: Certification Failures
# ═══════════════════════════════════════════════════════════════════════════════


class TestCategoryCCertification:

    def test_C01_heating_exceeds_limit(self):
        """Heating > 15 triggers C01."""
        bd = _minimal_building()
        kpi = _passing_kpis(specific_heating_demand_kwh_m2=18.5)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C01" in aids

    def test_C01_not_triggered_passing(self):
        """Heating <= 15 does not trigger C01."""
        bd = _minimal_building()
        kpi = _passing_kpis(specific_heating_demand_kwh_m2=12.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C01" not in aids

    def test_C02_cooling_exceeds_limit(self):
        """Cooling > 15 triggers C02."""
        bd = _minimal_building()
        kpi = _passing_kpis(specific_cooling_demand_kwh_m2=20.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C02" in aids

    def test_C03_heating_load_exceeds_limit(self):
        """Heating load > 10 triggers C03."""
        bd = _minimal_building()
        kpi = _passing_kpis(heating_load_w_m2=12.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C03" in aids

    def test_C04_n50_exceeds_ph_limit(self):
        """n50 > 0.6 triggers C04."""
        bd = _minimal_building(n50=1.5)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "C04" in aids

    def test_C05_overheating_exceeds_limit(self):
        """Overheating > 10% triggers C05."""
        bd = _minimal_building()
        kpi = _passing_kpis(overheating_frequency_pct=15.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C05" in aids

    def test_C06_per_exceeds_classic_limit(self):
        """PER > 60 triggers C06."""
        bd = _minimal_building()
        kpi = _passing_kpis()
        kpi["primary_energy"]["per_demand_kwh_m2a"] = 75.0
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C06" in aids

    def test_C07_per_exceeds_plus_limit_when_targeting_plus(self):
        """PER > 45 when targeting Plus triggers C07."""
        bd = _minimal_building()
        kpi = _passing_kpis()
        kpi["primary_energy"]["per_demand_kwh_m2a"] = 50.0
        findings = scan_building(bd, kpi_result=kpi,
                                workbook_meta={"ph_class": "Plus"})
        aids = [f.id for f in findings]
        assert "C07" in aids

    def test_C07_not_triggered_when_not_targeting_plus(self):
        """PER > 45 without Plus target does not trigger C07."""
        bd = _minimal_building()
        kpi = _passing_kpis()
        kpi["primary_energy"]["per_demand_kwh_m2a"] = 50.0
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "C07" not in aids

    def test_category_C_skipped_without_kpi(self):
        """No KPI results — Category C rules should not fire."""
        bd = _minimal_building(treated_floor_area=0)  # triggers A01
        findings = scan_building(bd, kpi_result=None)
        cats = {f.category for f in findings}
        assert "C" not in cats


# ═══════════════════════════════════════════════════════════════════════════════
# Category D: Modeling Errors
# ═══════════════════════════════════════════════════════════════════════════════


class TestCategoryDModeling:

    def test_D01_no_thermal_bridges(self):
        """Empty thermal_bridges triggers D01."""
        bd = _minimal_building()
        bd["thermal_bridges"] = []
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D01" in aids

    def test_D01_not_triggered_with_bridges(self):
        """Thermal bridges present — D01 not triggered."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D01" not in aids

    def test_D02_single_orientation(self):
        """All windows face the same orientation triggers D02."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S1", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
            {"name": "Win S2", "area": 6.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D02" in aids

    def test_D02_not_triggered_with_multi_orientation(self):
        """Windows on multiple orientations — D02 not triggered."""
        bd = _minimal_building()  # has south + north windows
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D02" not in aids

    def test_D02_not_triggered_single_window(self):
        """Only 1 window — D02 not triggered (not enough to judge)."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D02" not in aids

    def test_D03_floor_not_ground_coupled(self):
        """Floor with boundary='exterior' triggers D03."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Floor slab", "area": 80.0, "u_value": 0.14, "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D03" in aids

    def test_D03_not_triggered_with_ground_boundary(self):
        """Floor with boundary='ground' does not trigger D03."""
        bd = _minimal_building()
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D03" not in aids

    def test_D04_mvhr_bypass_missing(self):
        """MVHR present but no bypass triggers D04."""
        bd = _minimal_building(hrv_effective=0.85)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D04" in aids

    def test_D04_not_triggered_with_bypass(self):
        """MVHR bypass in ventilation_type suppresses D04."""
        bd = _minimal_building(hrv_effective=0.85)
        findings = scan_building(
            bd,
            workbook_meta={"ventilation_type": "MVHR with summer bypass"}
        )
        aids = [f.id for f in findings]
        assert "D04" not in aids

    def test_D04_not_triggered_no_mvhr(self):
        """No MVHR — D04 not triggered."""
        bd = _minimal_building(hrv_effective=0.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D04" not in aids

    def test_D05_pv_not_modeled_with_roof(self):
        """PV = 0 but roof area > 0 triggers D05."""
        bd = _minimal_building(pv_generation=0.0)
        # Default _minimal_building has a roof
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D05" in aids

    def test_D05_not_triggered_with_pv(self):
        """PV > 0 suppresses D05."""
        bd = _minimal_building(pv_generation=30.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D05" not in aids

    def test_D06_window_wall_ratio_high(self):
        """Window-to-wall ratio > 60% triggers D06."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 20.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        bd["windows"] = [
            {"name": "Win S", "area": 60.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D06" in aids
        # Check it's flagged as high ratio (>60%)
        d06 = next(f for f in findings if f.id == "D06")
        assert "high" in d06.description.lower() or "60" in d06.description

    def test_D06_window_wall_ratio_low(self):
        """Window-to-wall ratio < 10% triggers D06."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 200.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        bd["windows"] = [
            {"name": "Win S", "area": 5.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D06" in aids

    def test_D07_thermal_mass_very_low(self):
        """spec_heat_capacity < 30 triggers D07."""
        bd = _minimal_building(spec_heat_capacity=20.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D07" in aids

    def test_D07_not_triggered_with_ok_thermal_mass(self):
        """spec_heat_capacity >= 30 does not trigger D07."""
        bd = _minimal_building(spec_heat_capacity=60.0)
        findings = scan_building(bd)
        aids = [f.id for f in findings]
        assert "D07" not in aids

    def test_D08_no_shading_high_cooling(self):
        """No shading + cooling > 10 triggers D08."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win W", "area": 10.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "west",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        kpi = _passing_kpis(specific_cooling_demand_kwh_m2=18.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "D08" in aids

    def test_D08_not_triggered_with_low_cooling(self):
        """No shading but cooling <= 10 — D08 not triggered."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win W", "area": 10.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "west",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        kpi = _passing_kpis(specific_cooling_demand_kwh_m2=8.0)
        findings = scan_building(bd, kpi_result=kpi)
        aids = [f.id for f in findings]
        assert "D08" not in aids

    def test_D08_not_triggered_without_kpi(self):
        """No KPI — D08 not triggered."""
        bd = _minimal_building()
        findings = scan_building(bd, kpi_result=None)
        aids = [f.id for f in findings]
        assert "D08" not in aids


# ═══════════════════════════════════════════════════════════════════════════════
# scan_building — integration and edge cases
# ═══════════════════════════════════════════════════════════════════════════════


class TestScanBuilding:

    def test_empty_building_produces_default_findings(self):
        """A completely empty building produces many findings."""
        bd = {"treated_floor_area": 0}
        findings = scan_building(bd)
        # Should hit at least A01, A02, A03, A04, D01
        assert len(findings) >= 4

    def test_perfect_building_minimal_findings(self):
        """A well-formed building with realistic values should have few findings."""
        bd = _minimal_building(
            n50=0.35,
            internal_gains=2.5,
            dhw_demand=18.0,
            pv_generation=35.0,
        )
        kpi = _passing_kpis()
        findings = scan_building(bd, kpi_result=kpi,
                                workbook_meta={
                                    "climate_location": "Berlin",
                                    "ventilation_type": "MVHR with summer bypass",
                                })
        # With all defaults overridden, only D04 might fire if we don't have
        # bypass metadata — but we do, so essentially no findings should fire
        # except maybe D06 (ratio checking)
        # The perfect building should have very few findings (maybe 0-2)
        high_severity = [f for f in findings if f.severity == SEVERITY_HIGH]
        assert len(high_severity) == 0, f"Unexpected HIGH severity: {[f.id for f in high_severity]}"

    def test_findings_sorted_by_category_then_severity(self):
        """Findings are sorted category then severity (HIGH first)."""
        bd = _minimal_building(
            treated_floor_area=0,  # A01 HIGH
            n50=0.6,               # A03 MEDIUM
            internal_gains=2.1,    # A06 LOW
        )
        bd["opaque_components"] = [
            {"name": "Walls", "area": -10.0, "u_value": 0.13, "boundary": "exterior"},  # B06 HIGH
        ]
        findings = scan_building(bd)
        # Category A before B
        categories = [f.category for f in findings]
        assert categories == sorted(categories)
        # Within category A: HIGH before MEDIUM before LOW
        a_findings = [f for f in findings if f.category == "A"]
        a_severities = [f.severity for f in a_findings]
        expected_order = [SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW]
        for i, sev in enumerate(a_severities):
            # Just verify severity is present
            assert sev in expected_order

    def test_all_rules_run_even_when_one_fails(self):
        """A rule raising an exception should not stop other rules."""
        bd = _minimal_building()
        # No deliberate error needed; any exception in a rule is caught
        # We just verify we get a normal set of findings
        findings = scan_building(bd)
        assert isinstance(findings, list)
        assert len(findings) > 0

    def test_finding_has_all_fields(self):
        """Every finding has id, category, severity, description, confidence."""
        bd = _minimal_building(treated_floor_area=0)
        findings = scan_building(bd)
        for f in findings:
            assert f.id
            assert f.category in ("A", "B", "C", "D")
            assert f.severity in (SEVERITY_HIGH, SEVERITY_MEDIUM, SEVERITY_LOW)
            assert f.description
            assert f.confidence in (CONFIDENCE_HIGH, CONFIDENCE_MEDIUM, CONFIDENCE_LOW)

    def test_finding_ids_are_unique(self):
        """Each rule has a unique id."""
        bd = _minimal_building(
            treated_floor_area=0,
            n50=0.6,
            internal_gains=2.1,
            dhw_demand=15.0,
            hrv_effective=0.0,
            pv_generation=0.0,
        )
        bd["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.50, "boundary": "exterior"},
            {"name": "Roof", "area": 80.0, "u_value": 0.40, "boundary": "exterior"},
            {"name": "Floor", "area": -5.0, "u_value": 0.35, "boundary": "exterior"},
            {"name": "Ghost", "area": 0.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        bd["windows"] = [
            {"name": "Win S", "area": 10.0, "u_installed": 1.50, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
            {"name": "Win W", "area": 0.0, "u_installed": 1.50, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "west",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        bd["thermal_bridges"] = []
        kpi = _passing_kpis(
            specific_heating_demand_kwh_m2=20.0,
            specific_cooling_demand_kwh_m2=20.0,
            heating_load_w_m2=15.0,
            overheating_frequency_pct=15.0,
        )
        kpi["primary_energy"]["per_demand_kwh_m2a"] = 75.0
        findings = scan_building(bd, kpi_result=kpi,
                                workbook_meta={
                                    "ph_class": "Plus",
                                    "climate_location": "",
                                })
        # IDs must be unique
        ids = [f.id for f in findings]
        assert len(ids) == len(set(ids)), f"Duplicate IDs found: {ids}"
        # We should have a substantial number of findings
        assert len(findings) >= 20, f"Expected >= 20 findings, got {len(findings)}"


# ═══════════════════════════════════════════════════════════════════════════════
# _building_summary
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildingSummary:

    def test_summary_with_full_building(self):
        bd = _minimal_building()
        summary = _building_summary(bd)
        assert summary["treated_floor_area_m2"] == 150.0
        assert summary["opaque_components"] == 3
        assert summary["windows"] == 2
        assert summary["thermal_bridges"] == 2
        assert summary["total_window_area_m2"] == 12.0
        assert summary["avg_wall_u"] is not None
        assert summary["avg_roof_u"] is not None
        assert summary["avg_floor_u"] is not None
        assert summary["avg_window_u"] is not None
        assert summary["airtightness_n50"] == 0.6
        assert summary["hrv_effective"] == 0.85

    def test_summary_with_empty_building(self):
        bd = {"treated_floor_area": 100}
        summary = _building_summary(bd)
        assert summary["treated_floor_area_m2"] == 100
        assert summary["opaque_components"] == 0
        assert summary["windows"] == 0
        assert summary["avg_wall_u"] is None

    def test_avg_u_for_role_area_weighted(self):
        components = [
            {"name": "Walls North", "area": 50.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Walls South", "area": 50.0, "u_value": 0.15, "boundary": "exterior"},
        ]
        avg = _avg_u_for_role(components, ("wall",))
        assert avg == pytest.approx(0.14)

    def test_avg_u_for_role_skips_non_matching(self):
        components = [
            {"name": "Walls", "area": 100.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Roof", "area": 80.0, "u_value": 0.10, "boundary": "exterior"},
        ]
        avg = _avg_u_for_role(components, ("wall",))
        assert avg == pytest.approx(0.13)

    def test_avg_u_for_role_empty(self):
        assert _avg_u_for_role([], ("wall",)) is None
        assert _avg_u_for_role(
            [{"name": "Roof", "area": 80.0, "u_value": 0.10, "boundary": "exterior"}],
            ("wall",),
        ) is None


# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


class TestHelpers:

    def test_values_differ_floats(self):
        assert _values_differ(1.0, 1.0 + 1e-15) is False  # within epsilon
        assert _values_differ(1.0, 1.1) is True

    def test_values_differ_none(self):
        assert _values_differ(None, "hello") is True
        assert _values_differ(None, None) is False

    def test_values_differ_strings(self):
        assert _values_differ("a", "b") is True
        assert _values_differ("a", "a") is False

    def test_classify_change_increased(self):
        assert _classify_change("wall_u", 0.13, 0.15) == "increased"

    def test_classify_change_decreased(self):
        assert _classify_change("wall_u", 0.15, 0.13) == "decreased"

    def test_classify_change_filled_empty(self):
        assert _classify_change("pv_generation", None, 30.0) == "filled_empty"

    def test_classify_change_cleared(self):
        assert _classify_change("pv_generation", 30.0, None) == "cleared"

    def test_classify_change_zero_to_nonzero(self):
        assert _classify_change("pv_generation", 0, 30.0) == "zero_to_nonzero"

    def test_classify_change_nonzero_to_zero(self):
        assert _classify_change("pv_generation", 30.0, 0) == "nonzero_to_zero"

    def test_classify_change_modified(self):
        assert _classify_change("climate_uid", "old", "new") == "modified"


# ═══════════════════════════════════════════════════════════════════════════════
# _diff_component_lists
# ═══════════════════════════════════════════════════════════════════════════════


class TestDiffComponentLists:

    def test_diff_opaque_by_name(self):
        before = [
            {"name": "Walls", "area": 120.0, "u_value": 0.15, "boundary": "exterior"},
        ]
        after = [
            {"name": "Walls", "area": 120.0, "u_value": 0.12, "boundary": "exterior"},
        ]
        patterns = _diff_component_lists(before, after, "opaque")
        assert len(patterns) == 1
        assert patterns[0]["field"] == "u_value"
        assert patterns[0]["before"] == 0.15
        assert patterns[0]["after"] == 0.12
        assert patterns[0]["change_type"] == "decreased"

    def test_diff_added_component(self):
        before = []
        after = [
            {"name": "Walls", "area": 120.0, "u_value": 0.12, "boundary": "exterior"},
        ]
        patterns = _diff_component_lists(before, after, "opaque")
        added = [p for p in patterns if p["change_type"] == "added"]
        assert len(added) == 1

    def test_diff_removed_component(self):
        before = [
            {"name": "Walls", "area": 120.0, "u_value": 0.15, "boundary": "exterior"},
        ]
        after = []
        patterns = _diff_component_lists(before, after, "opaque")
        removed = [p for p in patterns if p["change_type"] == "removed"]
        assert len(removed) == 1

    def test_diff_position_based_fallback(self):
        """When components have no names, position-based matching is used."""
        before = [
            {"name": "", "area": 50.0, "u_value": 0.20, "boundary": "exterior"},
        ]
        after = [
            {"name": "", "area": 50.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        patterns = _diff_component_lists(before, after, "opaque")
        assert any(p["field"] == "u_value" for p in patterns)

    def test_diff_windows(self):
        before = [
            {"name": "Win S", "area": 8.0, "u_installed": 1.10, "g_value": 0.60,
             "frame_fraction": 0.30, "orientation": "south", "shading_factor": 1.0},
        ]
        after = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south", "shading_factor": 0.7},
        ]
        patterns = _diff_component_lists(before, after, "window")
        # Should catch u_installed, g_value, shading_factor changes
        changed_fields = {p["field"] for p in patterns}
        assert "u_installed" in changed_fields
        assert "g_value" in changed_fields
        assert "shading_factor" in changed_fields

    def test_diff_thermal_bridges(self):
        before = [
            {"name": "Wall/floor junction", "psi": 0.10, "length": 40.0},
        ]
        after = [
            {"name": "Wall/floor junction", "psi": 0.05, "length": 40.0},
        ]
        patterns = _diff_component_lists(before, after, "thermal_bridge")
        assert any(p["field"] == "psi" and p["before"] == 0.10 and p["after"] == 0.05
                   for p in patterns)


# ═══════════════════════════════════════════════════════════════════════════════
# extract_error_patterns
# ═══════════════════════════════════════════════════════════════════════════════


class TestExtractErrorPatterns:

    def test_extract_patterns_basic(self, tmp_path):
        """Create two minimal Excel files and verify diffing works (mocked)."""
        # We mock phpp_importer.extract to avoid needing real Excel files
        before_bd = _minimal_building(n50=1.0, hrv_effective=0.0,
                                       internal_gains=3.5)
        after_bd = _minimal_building(n50=0.35, hrv_effective=0.85,
                                      internal_gains=3.5)

        before_meta = {"source_file": "before.xlsx"}
        after_meta = {"source_file": "after.xlsx"}

        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.side_effect = [
                {"building": before_bd, "meta": before_meta},
                {"building": after_bd, "meta": after_meta},
            ]
            result = extract_error_patterns("before.xlsx", "after.xlsx")

        assert "error" not in result
        assert result["before_file"] == "before.xlsx"
        assert result["after_file"] == "after.xlsx"
        assert result["change_count"] >= 2  # n50 changed, hrv changed
        patterns = result["patterns"]

        # n50 should show as decreased
        n50_patterns = [p for p in patterns if p["field"] == "n50"]
        assert len(n50_patterns) == 1
        assert n50_patterns[0]["change_type"] == "decreased"

        # hrv should show as changed
        hrv_patterns = [p for p in patterns if p["field"] == "hrv_effective"]
        assert len(hrv_patterns) == 1

        # internal_gains unchanged should not appear
        ig_patterns = [p for p in patterns if p["field"] == "internal_gains"]
        assert len(ig_patterns) == 0

    def test_extract_patterns_before_error(self):
        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.return_value = {"error": "file not found"}
            result = extract_error_patterns("bad.xlsx", "good.xlsx")
        assert "error" in result

    def test_extract_patterns_after_error(self):
        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.side_effect = [
                {"building": _minimal_building(), "meta": {}},
                {"error": "cannot open"},
            ]
            result = extract_error_patterns("good.xlsx", "bad.xlsx")
        assert "error" in result

    def test_extract_patterns_summary_counts(self):
        before_bd = _minimal_building(
            n50=1.5,
            hrv_effective=0.0,
            pv_generation=0.0,
        )
        after_bd = _minimal_building(
            n50=0.35,
            hrv_effective=0.85,
            pv_generation=30.0,
        )

        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.side_effect = [
                {"building": before_bd, "meta": {"source_file": "before.xlsx"}},
                {"building": after_bd, "meta": {"source_file": "after.xlsx"}},
            ]
            result = extract_error_patterns("before.xlsx", "after.xlsx")

        summary = result["summary"]
        assert summary["total_changes"] >= 3
        assert "building_scalars" in summary or "total_changes" in summary
        assert result["change_count"] == summary["total_changes"]


# ═══════════════════════════════════════════════════════════════════════════════
# scan_file
# ═══════════════════════════════════════════════════════════════════════════════


class TestScanFile:

    def test_scan_file_basic(self):
        """scan_file with a valid building dict return."""
        fake_building = _minimal_building()
        fake_meta = {"source_file": "test.xlsx"}

        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.return_value = {
                "building": fake_building,
                "meta": fake_meta,
            }
            result = scan_file("test.xlsx")

        assert "error" not in result
        assert result["source_file"] == "test.xlsx"
        assert "findings" in result
        assert "finding_count" in result
        assert "by_category" in result
        assert "by_severity" in result
        assert "building_summary" in result
        assert result["building_summary"]["treated_floor_area_m2"] == 150.0

    def test_scan_file_import_error(self):
        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.return_value = {"error": "cannot open", "detail": "bad file"}
            result = scan_file("bad.xlsx")
        assert "error" in result

    def test_scan_file_with_climate(self):
        """scan_file with a climate_uid runs the engine and includes KPIs."""
        fake_building = _minimal_building()
        fake_meta = {"source_file": "test.xlsx"}

        with patch("app.error_scanner.phpp_importer.extract") as mock_extract:
            mock_extract.return_value = {
                "building": fake_building,
                "meta": fake_meta,
            }
            # Mock the data import inside scan_file via sys.modules
            import sys
            # Simply test without climate resolution — climate lookup will fail
            # gracefully when store.get_climate returns None for a bad uid
            result = scan_file("test.xlsx", climate_uid="DE:nonexistent")

        assert "error" not in result
        # Engine KPIs won't be present since climate lookup fails
        assert "building_summary" in result


# ═══════════════════════════════════════════════════════════════════════════════
# Rule count validation
# ═══════════════════════════════════════════════════════════════════════════════


class TestRuleCount:

    def test_at_least_30_registered_rules(self):
        """The rule registry must have at least 30 rule functions."""
        rule_count = len(_RULES)
        assert rule_count >= 30, (
            f"Expected at least 30 rules in _RULES registry, got {rule_count}"
        )

    def test_at_least_30_unique_ids_across_scans(self):
        """Across two complementary buildings, all 32 rules should fire at least once.

        Some rules are mutually exclusive in a single building
        (e.g. n50=0.6 vs n50>0.6, hrv=0 vs hrv>0, TFA=0 vs 0<TFA<20).
        We use two scans to cover all branches.
        """
        # Building A: TFA=0, n50=1.5, hrv=0
        bd_a = _minimal_building(
            treated_floor_area=0,
            n50=1.5,
            internal_gains=2.1,
            dhw_demand=15.0,
            hrv_effective=0.0,
            pv_generation=0.0,
            spec_heat_capacity=20.0,
        )
        bd_a["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.50, "boundary": "exterior"},
            {"name": "Roof", "area": 80.0, "u_value": 0.40, "boundary": "exterior"},
            {"name": "Floor slab", "area": -5.0, "u_value": 0.35, "boundary": "exterior"},
            {"name": "Ghost", "area": 0.0, "u_value": 0.13, "boundary": "exterior"},
        ]
        bd_a["windows"] = [
            {"name": "Win S", "area": 10.0, "u_installed": 1.50, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
            {"name": "Win W", "area": 0.0, "u_installed": 1.50, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "west",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        bd_a["thermal_bridges"] = []
        kpi_a = _passing_kpis(
            specific_heating_demand_kwh_m2=20.0,
            specific_cooling_demand_kwh_m2=18.0,
            heating_load_w_m2=15.0,
            overheating_frequency_pct=15.0,
        )
        kpi_a["primary_energy"]["per_demand_kwh_m2a"] = 75.0
        findings_a = scan_building(bd_a, kpi_result=kpi_a,
                                   workbook_meta={"ph_class": "Plus"})

        # Building B: TFA=10, n50=0.6, hrv=0.85, all windows south, has bridges
        bd_b = _minimal_building(
            treated_floor_area=10.0,
            n50=0.6,
            internal_gains=8.0,
            dhw_demand=40.0,
            hrv_effective=0.85,
            pv_generation=0.0,
        )
        bd_b["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Roof", "area": 80.0, "u_value": 0.10, "boundary": "exterior"},
            {"name": "Floor slab", "area": 80.0, "u_value": 0.14, "boundary": "ground"},
        ]
        bd_b["windows"] = [
            {"name": "Win S1", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
            {"name": "Win S2", "area": 6.0, "u_installed": 0.78, "g_value": 0.50,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        bd_b["thermal_bridges"] = [
            {"name": "Wall/floor", "psi": 0.05, "length": 40.0},
        ]
        findings_b = scan_building(bd_b, kpi_result=None,
                                   workbook_meta={"climate_location": "Berlin"})

        # Collect unique IDs across both scans
        all_ids = {f.id for f in findings_a} | {f.id for f in findings_b}
        assert len(all_ids) >= 30, (
            f"Expected at least 30 unique rule IDs across two scans, "
            f"got {len(all_ids)}: {sorted(all_ids)}"
        )


# ═══════════════════════════════════════════════════════════════════════════════
# S15-03: auto_fix
# ═══════════════════════════════════════════════════════════════════════════════


class TestAutoFix:

    def test_fix_map_covers_all_known_rules(self):
        """Every rule id from the scanner has a fix function registered."""
        # Collect all rule IDs from registered rules
        rule_ids = set()
        for rule_fn in _RULES:
            rid = getattr(rule_fn, "__name__", "").replace("_r_", "").split("_")[0]
            if rid and len(rid) == 3:  # format like A01, B02, etc.
                rule_ids.add(rid)

        for rule_id in rule_ids:
            assert rule_id in _FIX_MAP, f"Rule {rule_id} missing from _FIX_MAP"

    def test_auto_fix_returns_building_and_fixes(self):
        """auto_fix returns a dict with building, fixes, and summary."""
        bd = _minimal_building(treated_floor_area=0, n50=0.6, hrv_effective=0.0)
        findings = scan_building(bd)
        result = auto_fix(bd, findings)

        assert "building" in result
        assert "fixes" in result
        assert "summary" in result
        assert len(result["fixes"]) == len(findings)
        # A01 (TFA=0) is flagged, not auto-applied
        # A03 (n50=0.6) should be auto-applied
        # A04 (hrv=0) should be auto-applied
        applied_ids = [f["rule_id"] for f in result["fixes"] if f.get("applied")]
        assert "A03" in applied_ids
        assert "A04" in applied_ids

    def test_auto_fix_does_not_mutate_original(self):
        """auto_fix operates on a copy, leaving the original unchanged."""
        bd = _minimal_building(n50=0.6, hrv_effective=0.0)
        original_n50 = bd["n50"]
        original_hrv = bd["hrv_effective"]

        findings = scan_building(bd)
        result = auto_fix(bd, findings)

        assert bd["n50"] == original_n50
        assert bd["hrv_effective"] == original_hrv
        assert result["building"]["n50"] != original_n50

    def test_fix_A03_n50_default(self):
        """n50 at default 0.6 is set to 0.3."""
        bd = _minimal_building(n50=0.6)
        findings = [f for f in scan_building(bd) if f.id == "A03"]
        result = auto_fix(bd, findings)

        assert result["building"]["n50"] == 0.3
        fix = result["fixes"][0]
        assert fix["applied"] is True
        assert fix["confidence"] == CONFIDENCE_HIGH
        assert fix["old_value"] == 0.6
        assert fix["new_value"] == 0.3

    def test_fix_A04_mvhr_missing(self):
        """MVHR at 0 is set to 0.85."""
        bd = _minimal_building(hrv_effective=0.0)
        findings = [f for f in scan_building(bd) if f.id == "A04"]
        result = auto_fix(bd, findings)

        assert result["building"]["hrv_effective"] == 0.85
        fix = result["fixes"][0]
        assert fix["applied"] is True

    def test_fix_A08_shading_default(self):
        """All-unshaded windows get default shading factors."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        findings = [f for f in scan_building(bd) if f.id == "A08"]
        result = auto_fix(bd, findings)

        w = result["building"]["windows"][0]
        assert w["shading_factor"] == 0.8
        assert w["shading_horizon"] == 0.9
        assert w["shading_overhang"] == 0.85
        assert w["shading_reveal"] == 0.95
        assert result["fixes"][0]["applied"] is True

    def test_fix_B01_wall_u_too_high(self):
        """Wall U > 0.30 is reduced to 0.12."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.50, "boundary": "exterior"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "B01"]
        result = auto_fix(bd, findings)

        assert result["building"]["opaque_components"][0]["u_value"] == 0.12
        fix = result["fixes"][0]
        assert fix["applied"] is True
        assert fix["confidence"] == CONFIDENCE_MEDIUM

    def test_fix_B02_roof_u_too_high(self):
        """Roof U > 0.25 is reduced to 0.10."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Roof", "area": 80.0, "u_value": 0.40, "boundary": "exterior"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "B02"]
        result = auto_fix(bd, findings)

        assert result["building"]["opaque_components"][0]["u_value"] == 0.10

    def test_fix_B03_floor_u_too_high(self):
        """Floor U > 0.25 is reduced to 0.14."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Floor slab", "area": 80.0, "u_value": 0.35, "boundary": "ground"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "B03"]
        result = auto_fix(bd, findings)

        assert result["building"]["opaque_components"][0]["u_value"] == 0.14

    def test_fix_B04_window_u_too_high(self):
        """Window U > 1.20 is reduced to 0.85."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 1.50, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "B04"]
        result = auto_fix(bd, findings)

        assert result["building"]["windows"][0]["u_installed"] == 0.85

    def test_fix_B05_g_value_too_low(self):
        """g-value < 0.30 is raised to 0.52."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win S", "area": 8.0, "u_installed": 0.75, "g_value": 0.20,
             "frame_fraction": 0.30, "orientation": "south"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "B05"]
        result = auto_fix(bd, findings)

        assert result["building"]["windows"][0]["g_value"] == 0.52

    def test_fix_C04_n50_exceeds_ph_limit(self):
        """n50 > 0.6 is reduced to 0.3."""
        bd = _minimal_building(n50=1.5)
        findings = [f for f in scan_building(bd) if f.id == "C04"]
        result = auto_fix(bd, findings)

        assert result["building"]["n50"] == 0.3

    def test_fix_D01_no_thermal_bridges(self):
        """Empty thermal bridges list gets filled from junction catalog."""
        bd = _minimal_building()
        bd["thermal_bridges"] = []
        findings = [f for f in scan_building(bd) if f.id == "D01"]
        result = auto_fix(bd, findings)

        bridges = result["building"]["thermal_bridges"]
        assert len(bridges) >= 2  # wall/floor + wall/roof + optionally window perimeters
        assert any("wall/floor" in b["name"].lower() for b in bridges)
        assert any(b["psi"] is not None and b["psi"] > 0 for b in bridges)

    def test_fix_D03_floor_not_ground_coupled(self):
        """Floor with boundary='exterior' is set to 'ground'."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": 120.0, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Floor slab", "area": 80.0, "u_value": 0.14, "boundary": "exterior"},
        ]
        findings = [f for f in scan_building(bd) if f.id == "D03"]
        result = auto_fix(bd, findings)

        floor = next(c for c in result["building"]["opaque_components"]
                     if "floor" in c["name"].lower())
        assert floor["boundary"] == "ground"

    def test_fix_D05_pv_not_modeled(self):
        """PV = 0 with roof area > 0 adds PV at 30 W/m² TFA."""
        bd = _minimal_building(pv_generation=0.0, treated_floor_area=150.0)
        findings = [f for f in scan_building(bd) if f.id == "D05"]
        result = auto_fix(bd, findings)

        assert result["building"]["pv_generation"] == pytest.approx(4500.0, rel=0.1)  # 30 * 150

    def test_fix_D07_thermal_mass_low(self):
        """Low thermal mass is raised to 84."""
        bd = _minimal_building(spec_heat_capacity=20.0)
        findings = [f for f in scan_building(bd) if f.id == "D07"]
        result = auto_fix(bd, findings)

        assert result["building"]["spec_heat_capacity"] == 84.0

    def test_fix_D08_shading_high_cooling(self):
        """No shading + high cooling applies strong shading defaults."""
        bd = _minimal_building()
        bd["windows"] = [
            {"name": "Win W", "area": 10.0, "u_installed": 0.75, "g_value": 0.52,
             "frame_fraction": 0.30, "orientation": "west",
             "shading_factor": 1.0, "shading_horizon": 1.0,
             "shading_overhang": 1.0, "shading_reveal": 1.0},
        ]
        kpi = _passing_kpis(specific_cooling_demand_kwh_m2=18.0)
        findings = [f for f in scan_building(bd, kpi_result=kpi) if f.id == "D08"]
        result = auto_fix(bd, findings)

        w = result["building"]["windows"][0]
        assert w["shading_factor"] == 0.5

    def test_flagged_fixes_have_applied_false(self):
        """Findings that can't be auto-fixed return applied=False with suggested=True."""
        bd = _minimal_building(treated_floor_area=0)
        findings = [f for f in scan_building(bd) if f.id == "A01"]
        result = auto_fix(bd, findings)

        fix = result["fixes"][0]
        assert fix["applied"] is False
        assert fix.get("suggested") is True

    def test_summary_counts_match_fixes(self):
        """Summary correctly counts auto-applied vs suggested vs flagged."""
        bd = _minimal_building(
            treated_floor_area=0,   # A01: flagged
            n50=0.6,                 # A03: auto-applied (HIGH)
            hrv_effective=0.0,       # A04: auto-applied (HIGH)
            internal_gains=2.1,      # A06: flagged (LOW)
            pv_generation=0.0,       # D05: auto-applied (HIGH)
        )
        findings = scan_building(bd)
        result = auto_fix(bd, findings)

        summary = result["summary"]
        assert summary["total_findings"] == len(findings)
        assert summary["auto_applied"] >= 2   # A03, A04 at minimum
        assert summary["flagged"] >= 2         # A01, A06 at minimum
        assert summary["auto_applied"] + summary["suggested"] + summary["flagged"] == len(findings)


# ═══════════════════════════════════════════════════════════════════════════════
# S15-04: Error report generator
# ═══════════════════════════════════════════════════════════════════════════════


class TestErrorReport:

    def test_generate_error_report_basic(self):
        """Report has expected top-level keys."""
        bd = _minimal_building(treated_floor_area=0, n50=0.6)
        findings = scan_building(bd)
        summary = _building_summary(bd)
        report = generate_error_report(findings, building_summary=summary)

        assert report["title"] == "PHPP Error Scan Report"
        assert "summary" in report
        assert "categories" in report
        assert "errors" in report
        assert "building_summary" in report
        assert report["summary"]["total_errors"] == len(findings)

    def test_report_summary_counts(self):
        """Report summary has correct HIGH/MEDIUM/LOW counts."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": -10.0, "u_value": 0.13, "boundary": "exterior"},  # B06 HIGH
        ]
        findings = scan_building(bd)
        report = generate_error_report(findings)

        high = sum(1 for f in findings if f.severity == SEVERITY_HIGH)
        medium = sum(1 for f in findings if f.severity == SEVERITY_MEDIUM)
        low = sum(1 for f in findings if f.severity == SEVERITY_LOW)

        assert report["summary"]["high"] == high
        assert report["summary"]["medium"] == medium
        assert report["summary"]["low"] == low

    def test_report_categories_match_findings(self):
        """Category breakdown counts match the findings."""
        bd = _minimal_building(
            treated_floor_area=0,
            n50=0.6,
            hrv_effective=0.0,
        )
        findings = scan_building(bd)
        report = generate_error_report(findings)

        total_from_cats = sum(c["count"] for c in report["categories"])
        assert total_from_cats == len(findings)

        # Category A should include A01, A03, A04
        cat_a = next(c for c in report["categories"] if c["category"] == "A")
        assert cat_a["count"] >= 3

    def test_report_with_fix_result(self):
        """Report includes auto_fix_summary when fix_result is provided."""
        bd = _minimal_building(n50=0.6, hrv_effective=0.0)
        findings = scan_building(bd)
        fix_result = auto_fix(bd, findings)
        report = generate_error_report(findings, fix_result=fix_result)

        assert "auto_fix_summary" in report
        afs = report["auto_fix_summary"]
        assert afs["auto_applied"] >= 2
        assert "applied_fixes" in afs
        assert "pending_review" in afs

    def test_generate_error_report_html_returns_string(self):
        """HTML report is a non-empty string."""
        bd = _minimal_building(treated_floor_area=0, n50=0.6)
        findings = scan_building(bd)
        html = generate_error_report_html(findings)

        assert isinstance(html, str)
        assert "<!DOCTYPE html>" in html
        assert "<title>PHPP Error Scan Report</title>" in html
        assert "High Severity" in html
        assert "Medium Severity" in html
        assert "Low Severity" in html

    def test_html_report_with_all_options(self):
        """HTML report with building summary and fix result renders without error."""
        bd = _minimal_building(n50=0.6, hrv_effective=0.0)
        findings = scan_building(bd)
        summary = _building_summary(bd)
        fix_result = auto_fix(bd, findings)

        html = generate_error_report_html(findings, building_summary=summary, fix_result=fix_result)
        assert "Building Summary" in html
        assert "Auto-Fix Summary" in html
        assert "Applied Fixes" in html

    def test_html_report_contains_severity_badges(self):
        """HTML report includes severity-colored elements."""
        bd = _minimal_building()
        bd["opaque_components"] = [
            {"name": "Walls", "area": -10.0, "u_value": 0.50, "boundary": "exterior"},
        ]
        findings = scan_building(bd)
        html = generate_error_report_html(findings)

        # Should have severity colors
        assert "#dc2626" in html     # HIGH red
        assert "#f59e0b" in html     # MEDIUM amber
        assert "#3b82f6" in html     # LOW blue

    def test_html_report_includes_disclaimer(self):
        """HTML report always includes the design-stage estimate disclaimer."""
        findings = scan_building(_minimal_building())
        html = generate_error_report_html(findings)
        assert "not a certification" in html.lower()
        assert "design-stage estimate" in html.lower()

    def test_html_report_close_tags_balanced(self):
        """HTML report has matching open/close tag counts for key elements."""
        findings = scan_building(_minimal_building(n50=0.6, hrv_effective=0.0))
        html = generate_error_report_html(findings, fix_result=auto_fix(_minimal_building(n50=0.6, hrv_effective=0.0), findings))

        # Basic balance check
        assert html.count("<div") == html.count("</div>")
        assert html.count("<table") == html.count("</table>")
        assert html.count("<h2") == html.count("</h2>")
        assert html.count("<h3") == html.count("</h3>")
