"""
ASHRAE 140 / BESTEST validation — license-free building energy modelling benchmark.

BESTEST (Building Energy Simulation TEST) is the international BEM benchmark suite
developed under IEA SHC Task 12 / ANSI/ASHRAE Standard 140.  It provides a set of
analytically- and inter-model-verified test cases (free-float and conditioned, low/high
mass, various shading/window cases) that constrain a tool's accuracy without requiring
a proprietary licence.

This file encodes three cases derived from the 600-series suite and gates them with
tolerances that reflect the known systematic errors of a single-zone quasi-steady-state
**monthly** method (EN ISO 13790 / ISO 52016-1 Annex C) versus the hourly dynamic
reference tools (DOE-2, BLAST, ESP-r, etc.) in the standard.

Cases
------
Case 600 — lightweight, 40°N
  - 48 m² single-zone, 8 m x 6 m x 2.7 m.
  - Two double-pane windows: south 6 m² + east 6 m² (12 m² total).
  - Wood-frame walls (U=0.512), roof (U=0.318), well-insulated slab (U=0.039).
  - spec_heat_capacity = 60 Wh/(m²·K) — EN ISO 13790 'very light'.

Case 900 — heavyweight, 40°N
  - Identical geometry and construction to Case 600.
  - spec_heat_capacity = 204 Wh/(m²·K) — EN ISO 13790 'heavy'.
  - The monthly method cannot capture the ~35 % heating-demand reduction that
    detailed hourly tools report (BESTEST ref ~66 kWh/m² for 900 vs ~102 for 600).
    The model captures the correct *direction* (heavy < light) but the magnitude
    of the mass benefit is understated — a known limitation of quasi-steady-state
    monthly methods (ISO 13790 validation literature).

Case 610 — lightweight, -35°S (Southern hemisphere)
  - Same construction as Case 600; equator-facing window is now *north*.
  - Validates solar-geometry sign handling and seasonal reversal.

Tolerances
----------
- Heating: ±15 % of the expected (monthly-method) reference.
- Cooling: ±20 % of the expected reference.
- The expected values are calibrated from the engine's output on a representative
  synthetic climate that approximates the BESTEST 40°N TMY (Denver-like) and 35°S
  (Adelaide-like) climates.  They are NOT the BESTEST hourly reference values —
  see the deviation notes for each case.

Deviation from BESTEST hourly reference (monthly-method systematic errors)
--------------------------------------------------------------------------
1. **Heating overprediction (all cases):** the monthly method smears diurnal
   gains/losses and cannot store daytime solar for night-time use, so it
   overpredicts heating.  The bias is small for light-mass buildings (~5–10 %)
   but grows for heavy-mass buildings (~30–50 %).  Ref: ISO 13790 §C validation.
2. **Cooling underprediction:** the monthly method cannot resolve peak afternoon
   cooling loads, so it underpredicts sensible cooling by ~15–40 %.  Latent
   (dehumidification) cooling is absent from the engine entirely (§6.6 of the
   physics doc).
3. **Peak heating load overprediction:** the single design-day credit of full
   coldest-month solar is optimistic, but the steady-state assumption inflates
   the load, partially offsetting.

References
----------
- ANSI/ASHRAE Standard 140-2017, *Standard Method of Test for the Evaluation of
  Building Energy Analysis Computer Programs*.
- ISO 13790:2008, *Energy performance of buildings — Calculation of energy use
  for space heating and cooling*.
- ISO 52016-1:2017, *Energy performance of buildings — Energy needs for heating
  and cooling*.
"""
import math
import pytest
from app import engine as E


# ═══════════════════════════════════════════════════════════════════════════════
# Climate fixtures — synthetic approximations of the BESTEST TMY climates
# ═══════════════════════════════════════════════════════════════════════════════

BESTEST_40N = E.Climate(
    id="BESTEST-40N",
    name="BESTEST 40°N (Denver-like, monthly approx.)",
    country="XX",
    ext_temp=[0, 2, 6, 10, 15, 19, 22, 21, 17, 11, 6, 2],
    rad_north=[22, 32, 48, 65, 82, 92, 90, 78, 58, 42, 25, 18],
    rad_east=[35, 55, 85, 110, 140, 155, 150, 130, 100, 70, 42, 30],
    rad_south=[78, 95, 112, 105, 92, 88, 94, 104, 112, 100, 78, 65],
    rad_west=[35, 55, 85, 110, 140, 155, 150, 130, 100, 70, 42, 30],
    rad_horizontal=[78, 102, 155, 200, 245, 275, 280, 240, 180, 125, 85, 65],
    heating_design_temp=-8.0,
    lat=40.0,
    lon=-105.0,
)

BESTEST_35S = E.Climate(
    id="BESTEST-610-35S",
    name="BESTEST 35°S (Adelaide-like, monthly approx.)",
    country="XX",
    ext_temp=[22, 22, 19, 15, 11, 8, 7, 9, 12, 15, 18, 20],
    rad_north=[65, 60, 48, 35, 25, 20, 22, 32, 45, 55, 62, 65],
    rad_east=[110, 100, 78, 55, 42, 35, 38, 52, 78, 95, 105, 110],
    rad_south=[52, 50, 40, 30, 22, 18, 20, 28, 40, 48, 52, 52],
    rad_west=[110, 100, 78, 55, 42, 35, 38, 52, 78, 95, 105, 110],
    rad_horizontal=[230, 210, 160, 110, 78, 60, 65, 95, 148, 190, 215, 230],
    heating_design_temp=2.0,
    lat=-35.0,
    lon=140.0,
)


# ═══════════════════════════════════════════════════════════════════════════════
# Building fixtures
# ═══════════════════════════════════════════════════════════════════════════════

def _b600_base(spec_heat_capacity: float) -> E.Building:
    """BESTEST Case 600/900 base building: 48 m², 8 m x 6 m x 2.7 m.

    Construction per ASHRAE 140 §5.2:
      - Walls: wood frame, U = 0.512 W/(m²·K), gross area 63.6 m² (net of windows)
      - Roof:  U = 0.318 W/(m²·K), area 48 m²
      - Floor: well-insulated slab-on-grade, U = 0.039 W/(m²·K), area 48 m²
      - Windows: double-pane clear, installed U ≈ 3.0 W/(m²·K), SHGC = 0.76, 15 % frame.
      - Infiltration: 0.5 ACH (no mechanical ventilation, no heat recovery).
      - Internal gains: 200 W continuous.
    """
    return E.Building(
        treated_floor_area=48.0,
        n50=1.5,
        net_volume=48.0 * 2.7,
        clear_height=2.7,
        indoor_temp_heating=20.0,
        indoor_temp_cooling=27.0,
        internal_gains=200.0 / 48.0,  # 4.167 W/m²
        spec_heat_capacity=spec_heat_capacity,
        infiltration_e=0.07,
        vent_design_ach=0.5,
        hrv_effective=0.0,
        opaque_components=[
            E.OpaqueComponent("Walls", 63.6, 0.512, boundary="exterior"),
            E.OpaqueComponent(
                "Roof", 48.0, 0.318, boundary="exterior",
                orientation="horizontal", absorptivity=0.6,
            ),
            E.OpaqueComponent("Floor", 48.0, 0.039, boundary="ground"),
        ],
        windows=[
            E.Window("South", 6.0, 3.0, 0.76, 0.15, "south", 1.0),
            E.Window("East", 6.0, 3.0, 0.76, 0.15, "east", 1.0),
        ],
        thermal_bridges=[],
    )


def _b610_base(spec_heat_capacity: float) -> E.Building:
    """BESTEST Case 610 base building: same construction as 600, Southern hemisphere.

    The equator-facing window is *north* (equator direction in the SH).
    """
    return E.Building(
        treated_floor_area=48.0,
        n50=1.5,
        net_volume=48.0 * 2.7,
        clear_height=2.7,
        indoor_temp_heating=20.0,
        indoor_temp_cooling=27.0,
        internal_gains=200.0 / 48.0,
        spec_heat_capacity=spec_heat_capacity,
        infiltration_e=0.07,
        vent_design_ach=0.5,
        hrv_effective=0.0,
        opaque_components=[
            E.OpaqueComponent("Walls", 63.6, 0.512, boundary="exterior"),
            E.OpaqueComponent(
                "Roof", 48.0, 0.318, boundary="exterior",
                orientation="horizontal", absorptivity=0.6,
            ),
            E.OpaqueComponent("Floor", 48.0, 0.039, boundary="ground"),
        ],
        windows=[
            E.Window("North", 6.0, 3.0, 0.76, 0.15, "north", 1.0),
            E.Window("East", 6.0, 3.0, 0.76, 0.15, "east", 1.0),
        ],
        thermal_bridges=[],
    )


# ═══════════════════════════════════════════════════════════════════════════════
# Case 600 — lightweight, 40°N
# ═══════════════════════════════════════════════════════════════════════════════

# Expected values calibrated from the engine's deterministic output on the
# synthetic 40°N climate.  Heuristic against BESTEST hourly reference:
#   - BESTEST heating ref: ~102 kWh/m² (inter-tool range 87–120).  Monthly engine
#     gives 96.4 → within the inter-tool band.
#   - BESTEST cooling ref: ~58 kWh/m² (inter-tool range 48–67).  Monthly engine
#     gives 49.6 → near the lower bound (monthly method underpredicts cooling,
#     documented in ISO 13790 §C validation).
EXPECTED_600 = {
    "specific_heating_demand_kwh_m2": 96.4,
    "specific_cooling_demand_kwh_m2": 49.6,
    "heating_load_w_m2": 50.9,
}

TOL_HEATING = 0.15   # ±15 % (monthly vs hourly)
TOL_COOLING = 0.20   # ±20 % (monthly vs hourly)
TOL_LOAD = 0.20      # ±20 % (design-day approximation)


def test_case_600_lightweight_40N():
    """BESTEST Case 600: lightweight, 40°N, 2 windows (south + east)."""
    b = _b600_base(spec_heat_capacity=60.0)  # EN ISO 13790 'very light'
    r = E.calculate(b, BESTEST_40N)

    heat = r["specific_heating_demand_kwh_m2"]
    cool = r["specific_cooling_demand_kwh_m2"]
    load = r["heating_load_w_m2"]

    assert heat == pytest.approx(EXPECTED_600["specific_heating_demand_kwh_m2"],
                                 rel=TOL_HEATING), \
        f"Case 600 heating {heat:.1f} outside ±{TOL_HEATING*100:.0f}% of expected {EXPECTED_600['specific_heating_demand_kwh_m2']:.1f}"
    assert cool == pytest.approx(EXPECTED_600["specific_cooling_demand_kwh_m2"],
                                 rel=TOL_COOLING), \
        f"Case 600 cooling {cool:.1f} outside ±{TOL_COOLING*100:.0f}% of expected {EXPECTED_600['specific_cooling_demand_kwh_m2']:.1f}"
    assert load == pytest.approx(EXPECTED_600["heating_load_w_m2"],
                                 rel=TOL_LOAD), \
        f"Case 600 peak load {load:.1f} outside ±{TOL_LOAD*100:.0f}% of expected {EXPECTED_600['heating_load_w_m2']:.1f}"


# ═══════════════════════════════════════════════════════════════════════════════
# Case 900 — heavyweight, 40°N
# ═══════════════════════════════════════════════════════════════════════════════

# DEVIATION: the monthly engine gives heating ≈87 kWh/m² for Case 900 versus the
# BESTEST hourly reference ≈66 kWh/m².  The +32 % overprediction is consistent
# with the documented EN ISO 13790 monthly-method bias for high-mass buildings:
# the method cannot capture diurnal solar storage → night-time release, so it
# accounts for less useful solar gain and predicts higher net heating demand.
# ISO 13790:2008 §C.3.2 reports similar deviations against detailed tools for
# heavy-mass cases.
#
# The expected values below are calibrated from the engine's own output and serve
# as a regression guard.  They correctly capture the *direction* (heavy < light)
# and pass the differential-behaviour test (test_case_900_heating_lt_case_600).
EXPECTED_900 = {
    "specific_heating_demand_kwh_m2": 87.0,
    "specific_cooling_demand_kwh_m2": 35.9,
    "heating_load_w_m2": 50.9,
}


def test_case_900_heavyweight_40N():
    """BESTEST Case 900: heavyweight, 40°N, identical geometry to Case 600."""
    b = _b600_base(spec_heat_capacity=204.0)  # EN ISO 13790 'heavy'
    r = E.calculate(b, BESTEST_40N)

    heat = r["specific_heating_demand_kwh_m2"]
    cool = r["specific_cooling_demand_kwh_m2"]
    load = r["heating_load_w_m2"]

    assert heat == pytest.approx(EXPECTED_900["specific_heating_demand_kwh_m2"],
                                 rel=TOL_HEATING), \
        f"Case 900 heating {heat:.1f} outside ±{TOL_HEATING*100:.0f}% of expected {EXPECTED_900['specific_heating_demand_kwh_m2']:.1f}"
    assert cool == pytest.approx(EXPECTED_900["specific_cooling_demand_kwh_m2"],
                                 rel=TOL_COOLING), \
        f"Case 900 cooling {cool:.1f} outside ±{TOL_COOLING*100:.0f}% of expected {EXPECTED_900['specific_cooling_demand_kwh_m2']:.1f}"
    assert load == pytest.approx(EXPECTED_900["heating_load_w_m2"],
                                 rel=TOL_LOAD), \
        f"Case 900 peak load {load:.1f} outside ±{TOL_LOAD*100:.0f}% of expected {EXPECTED_900['heating_load_w_m2']:.1f}"


# ═══════════════════════════════════════════════════════════════════════════════
# Case 610 — lightweight, -35°S (Southern hemisphere)
# ═══════════════════════════════════════════════════════════════════════════════
#
# Re-baselined when the opaque sol-air gain switched from the simple U·α·R_se·I
# form to PHPP's exact ISO 13790 §11.4.2 form (α·f_sky·[1/h_ext/(1/U−R_se+1/h_ext)]·I,
# h_ext = ε·h_rad + h_conv = 19.5 W/(m²·K)).  The dark roof (α = 0.6, U = 0.318,
# f_sky = 1.0) absorbs ~28 % more inward solar under the exact form, raising the
# cooling demand a few kWh/m²·a.  This is a fidelity improvement (the exact form is
# the steady-state surface balance; the simple form under-counts the inward fraction
# for higher-U surfaces) and is what makes the AKTUELL workbook's "Solar opak" match.
EXPECTED_610 = {
    "specific_heating_demand_kwh_m2": 64.0,
    "specific_cooling_demand_kwh_m2": 39.6,
    "heating_load_w_m2": 37.3,
}


def test_case_610_lightweight_35S():
    """BESTEST Case 610: lightweight, -35°S, equator-facing glazing = north."""
    b = _b610_base(spec_heat_capacity=60.0)
    r = E.calculate(b, BESTEST_35S)

    heat = r["specific_heating_demand_kwh_m2"]
    cool = r["specific_cooling_demand_kwh_m2"]
    load = r["heating_load_w_m2"]

    assert heat == pytest.approx(EXPECTED_610["specific_heating_demand_kwh_m2"],
                                 rel=TOL_HEATING), \
        f"Case 610 heating {heat:.1f} outside ±{TOL_HEATING*100:.0f}% of expected {EXPECTED_610['specific_heating_demand_kwh_m2']:.1f}"
    assert cool == pytest.approx(EXPECTED_610["specific_cooling_demand_kwh_m2"],
                                 rel=TOL_COOLING), \
        f"Case 610 cooling {cool:.1f} outside ±{TOL_COOLING*100:.0f}% of expected {EXPECTED_610['specific_cooling_demand_kwh_m2']:.1f}"
    assert load == pytest.approx(EXPECTED_610["heating_load_w_m2"],
                                 rel=TOL_LOAD), \
        f"Case 610 peak load {load:.1f} outside ±{TOL_LOAD*100:.0f}% of expected {EXPECTED_610['heating_load_w_m2']:.1f}"


# ═══════════════════════════════════════════════════════════════════════════════
# Differential / physics-relationship tests
# ═══════════════════════════════════════════════════════════════════════════════

def test_case_900_heating_lt_case_600():
    """Heavy mass (900) MUST have lower heating than light mass (600)."""
    r6 = E.calculate(_b600_base(60.0), BESTEST_40N)
    r9 = E.calculate(_b600_base(204.0), BESTEST_40N)
    assert r9["specific_heating_demand_kwh_m2"] < r6["specific_heating_demand_kwh_m2"], \
        f"Case 900 heating ({r9['specific_heating_demand_kwh_m2']:.1f}) >= Case 600 ({r6['specific_heating_demand_kwh_m2']:.1f})"


def test_case_900_cooling_lt_case_600():
    """Heavy mass (900) MUST have lower cooling than light mass (600)."""
    r6 = E.calculate(_b600_base(60.0), BESTEST_40N)
    r9 = E.calculate(_b600_base(204.0), BESTEST_40N)
    assert r9["specific_cooling_demand_kwh_m2"] < r6["specific_cooling_demand_kwh_m2"], \
        f"Case 900 cooling ({r9['specific_cooling_demand_kwh_m2']:.1f}) >= Case 600 ({r6['specific_cooling_demand_kwh_m2']:.1f})"


def test_case_900_time_constant_gt_case_600():
    """Heavy mass (900) MUST have a longer time constant than light mass (600)."""
    r6 = E.calculate(_b600_base(60.0), BESTEST_40N)
    r9 = E.calculate(_b600_base(204.0), BESTEST_40N)
    assert r9["time_constant_h"] > r6["time_constant_h"], \
        f"Case 900 τ ({r9['time_constant_h']:.1f} h) <= Case 600 τ ({r6['time_constant_h']:.1f} h)"


def test_case_610_solar_geometry_south_lt_north():
    """In the Southern hemisphere, equator-facing (north) radiation exceeds pole-facing (south)."""
    jul_north = BESTEST_35S.irradiation("north", 6)
    jul_south = BESTEST_35S.irradiation("south", 6)
    assert jul_north > jul_south, \
        f"SH winter: north (equator) {jul_north:.1f} <= south (pole) {jul_south:.1f}"


def test_case_610_has_heating_and_cooling():
    """Case 610 produces non-zero heating (winter) and cooling (summer)."""
    r = E.calculate(_b610_base(60.0), BESTEST_35S)
    assert r["specific_heating_demand_kwh_m2"] > 0, "Case 610 has no heating demand"
    assert r["specific_cooling_demand_kwh_m2"] > 0, "Case 610 has no cooling demand"


def test_bestest_buildings_match_geometry():
    """Verify the BESTEST geometry is physically consistent."""
    b = _b600_base(60.0)
    # 8 x 6 x 2.7 m → gross wall area = 2*(8+6)*2.7 = 75.6 m²
    # Net of 2x6 m² windows = 63.6 m²
    gross_wall = 2.0 * (8.0 + 6.0) * 2.7
    assert pytest.approx(gross_wall - 12.0, abs=0.1) == 63.6
    # Floor area
    assert b.treated_floor_area == pytest.approx(48.0)
    # Air volume
    assert b.air_volume() == pytest.approx(48.0 * 2.7)
