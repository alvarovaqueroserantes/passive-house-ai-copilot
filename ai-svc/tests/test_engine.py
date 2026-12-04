"""
Engine test suite — physics relationships, PER, ISO 13370 ground, and **golden
vectors** that pin the engine's outputs so any change (or a future Rust port) that
silently alters results fails CI. The synthetic climate is defined here so the test
is independent of the BODYE dataset.

Golden values were captured from the reference implementation and hand-verified
(H_T matches the closed-form Σ A·U·f exactly).
"""
import math

import pytest

from app import engine as E

# ── synthetic, deterministic climate ───────────────────────────────────────────
SYN = E.Climate(
    id="SYN", name="Synthetic", country="XX",
    ext_temp=[0, 1, 4, 8, 13, 17, 19, 18, 14, 9, 4, 1],
    rad_north=[10, 15, 25, 35, 45, 50, 48, 40, 30, 20, 12, 8],
    rad_east=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_south=[35, 55, 80, 95, 105, 110, 108, 100, 85, 60, 40, 30],
    rad_west=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_horizontal=[20, 35, 65, 100, 135, 150, 145, 120, 85, 50, 25, 15],
    heating_design_temp=-10.0,
)
WARM = E.Climate(
    id="WARM", name="Warm", country="XX",
    ext_temp=[24, 25, 27, 29, 31, 33, 34, 34, 32, 29, 26, 24],
    rad_north=[40] * 12, rad_east=[70] * 12, rad_south=[90] * 12,
    rad_west=[70] * 12, rad_horizontal=[130] * 12, heating_design_temp=18.0,
)


def base_building(**kw):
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
    for k, v in kw.items():
        setattr(b, k, v)
    return b


# ── golden vectors (regression guard against engine drift) ─────────────────────
# NOTE (fidelity, LW + τ₀): SHD/SCD/PER were re-baselined when the engine gained
# (a) the PHPP long-wave transmission correction (ISO 13790 §11.4.2; Heating sheet
# "LW radiativ" + "Korrektur LW konvektiv") and (b) the PHPP monthly-method time
# constant τ₀ = 16 h (was EN ISO 13790 default 15 h).  The base_building() opaque
# elements carry no orientation, so only the south window contributes the LW term
# (≈ +208 kWh/a with the Swinbank sky fallback), which lifts SHD ≈ +1.2 and SCD
# ≈ +0.1.  h_t / h_v / load / mean-U are unchanged by the LW/τ₀ change.
# NOTE (fidelity, LW + τ₀): SHD/SCD/PER were re-baselined when the engine gained
# (a) the PHPP long-wave transmission correction (ISO 13790 §11.4.2; Heating sheet
# "LW radiativ" + "Korrektur LW konvektiv") and (b) the PHPP monthly-method time
# constant τ₀ = 16 h (was EN ISO 13790 default 15 h).  The base_building() opaque
# elements carry no orientation, so only the south window contributes the LW term
# (≈ +208 kWh/a with the Swinbank sky fallback), which lifts SHD ≈ +1.2 and SCD
# ≈ +0.1.  h_t / h_v / load / mean-U are unchanged by the LW/τ₀ change.
# The opaque sol-air gain (ISO 13790 §11.4.2) and the window-frame sol-air term
# (PHPP "Solar Rahmen") only activate when an element carries its orientation /
# frame U respectively — the synthetic base_building() windows have no u_frame, so
# the frame term is inert here (the frame is lumped into u_installed/g).
def test_golden_vectors():
    r = E.calculate(base_building(), SYN)
    assert r["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)
    assert r["h_v_w_per_k"] == pytest.approx(10.37, abs=0.01)
    assert r["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    assert r["specific_cooling_demand_kwh_m2"] == pytest.approx(13.27, abs=0.05)
    assert r["heating_load_w_m2"] == pytest.approx(18.38, abs=0.05)
    assert r["mean_envelope_u"] == pytest.approx(0.1662, abs=0.001)
    # PWE-T5: PER demand now uses unified grid-electricity factor (1.7)
    # for synthetic climates without per_factor data, replacing the old
    # separate 1.3 (heating) / 1.5 (DHW) / 1.7 (household) split.
    assert r["primary_energy"]["per_demand_kwh_m2a"] == pytest.approx(63.9, abs=0.2)


# ── closed-form checks ──────────────────────────────────────────────────────────
def test_h_t_matches_closed_form():
    b = base_building()
    gf = E.ground_reduction_factor(b, b.opaque_components[2])
    expected = 150 * 0.13 + 100 * 0.11 + 100 * 0.14 * gf + 20 * 0.85 + 0.01 * 60
    assert E.h_t(b) == pytest.approx(expected, abs=1e-6)


def test_h_v_mechanical_infiltration_split():
    b = base_building(hrv_effective=0.8, vent_design_ach=0.4, n50=0.6, infiltration_e=0.07)
    mech = 0.4 * (1 - 0.8)
    infil = 0.6 * 0.07
    expected = E.CP_RHO_AIR * b.air_volume() * (mech + infil)
    assert E.h_v(b) == pytest.approx(expected, abs=1e-6)


# ── long-wave transmission correction (ISO 13790 §11.4.2 / PHPP LW rows) ────────
def test_lw_transmission_conductances_match_phpp_formula():
    """The LW conductances reproduce PHPP's exact per-surface formula.

    For one vertical wall (f_sky = 0.5 · 0.7 = 0.35, ε = 0.9, h_rad0 = 5,
    h_conv0 = 15, R_se = 0.04), the radiative (sky) and convective (air)
    conductances must match:
        G_sky = h_r / (1 + (h_r+h_c)·(1/U − R_se)) · A
        G_air = ( h_c / (1 + (h_r+h_c)·(1/U − R_se)) − U ) · A
    with h_r = ε·f_sky·5, h_c = 15 + ε·(1−f_sky)·5.
    """
    b = E.Building(
        treated_floor_area=100, n50=0.6, net_volume=250,
        opaque_components=[E.OpaqueComponent(
            "Wall", 100.0, 0.20, boundary="exterior",
            orientation="north", sky_view_reduction=0.7)],
    )
    g_sky, g_air = E._lw_transmission_conductances(b)
    h_r = 0.9 * 0.35 * 5.0
    h_c = 15.0 + 0.9 * (1 - 0.35) * 5.0
    denom = 1.0 + (h_r + h_c) * (1.0 / 0.20 - 0.04)
    expected_sky = h_r / denom * 100.0
    expected_air = (h_c / denom - 0.20) * 100.0
    assert g_sky == pytest.approx(expected_sky, abs=1e-9)
    assert g_air == pytest.approx(expected_air, abs=1e-9)
    # Sign convention: radiative loss to sky is positive, convective correction is
    # negative (re-partitions the conventional R_se exchange).
    assert g_sky > 0.0
    assert g_air < 0.0


def test_colder_sky_increases_heating():
    """A colder sky (same air temperature) adds radiative loss → more heating."""
    warm_sky = E.Climate(
        id="SKY1", ext_temp=[5] * 12,
        rad_north=[10] * 12, rad_east=[10] * 12, rad_south=[10] * 12,
        rad_west=[10] * 12, rad_horizontal=[10] * 12,
        sky_temp=[5] * 12, heating_design_temp=0.0)
    cold_sky = E.Climate(
        id="SKY2", ext_temp=[5] * 12,
        rad_north=[10] * 12, rad_east=[10] * 12, rad_south=[10] * 12,
        rad_west=[10] * 12, rad_horizontal=[10] * 12,
        sky_temp=[-15] * 12, heating_design_temp=0.0)
    b = E.Building(
        treated_floor_area=100, n50=0.6, net_volume=250,
        opaque_components=[E.OpaqueComponent(
            "Wall", 150.0, 0.13, boundary="exterior",
            orientation="north", sky_view_reduction=1.0)],
        windows=[E.Window("S", 20, 0.85, 0.5, 0.3, "south", 1.0)],
    )
    heat_warm = E.calculate(b, warm_sky)["specific_heating_demand_kwh_m2"]
    heat_cold = E.calculate(b, cold_sky)["specific_heating_demand_kwh_m2"]
    assert heat_cold > heat_warm


# ── physics relationships ───────────────────────────────────────────────────────
def test_higher_setpoint_increases_heating():
    lo = E.calculate(base_building(indoor_temp_heating=19), SYN)["specific_heating_demand_kwh_m2"]
    hi = E.calculate(base_building(indoor_temp_heating=22), SYN)["specific_heating_demand_kwh_m2"]
    assert hi > lo


def test_south_beats_north_glazing():
    south = base_building()
    north = base_building()
    north.windows = [E.Window("N", 20, 0.85, 0.5, 0.3, "north", 0.9)]
    assert (E.calculate(south, SYN)["specific_heating_demand_kwh_m2"]
            < E.calculate(north, SYN)["specific_heating_demand_kwh_m2"])


def test_warm_climate_produces_cooling():
    r = E.calculate(base_building(), WARM)
    assert r["specific_cooling_demand_kwh_m2"] > 0
    assert r["specific_heating_demand_kwh_m2"] == pytest.approx(0.0, abs=1.0)


def test_better_hrv_reduces_heating():
    lo = E.calculate(base_building(hrv_effective=0.0), SYN)["specific_heating_demand_kwh_m2"]
    hi = E.calculate(base_building(hrv_effective=0.9), SYN)["specific_heating_demand_kwh_m2"]
    assert hi < lo


# ── ISO 13370 ground ────────────────────────────────────────────────────────────
def test_ground_reduction_factor_in_range_and_used():
    b = base_building()
    gf = E.ground_reduction_factor(b, b.opaque_components[2])
    assert 0.05 < gf <= 1.0
    # explicit override wins over the auto value
    b.opaque_components[2].reduction_factor = 0.5
    ht_override = E.h_t(b)
    b.opaque_components[2].reduction_factor = None
    ht_auto = E.h_t(b)
    assert ht_override != pytest.approx(ht_auto, abs=1e-6)


# ── PER / certification ─────────────────────────────────────────────────────────
def test_per_class_promotes_with_pv():
    classic = E.calculate(base_building(pv_generation=0), SYN)["certification"]["per_class"]
    assert classic in ("Classic", "—")
    # PWE-T5: With unified grid-electricity factor (1.7, replacing old 1.3/1.5/1.7
    # split), PER demand is higher (~48 vs old ~42).  Need both lower demand and
    # substantial PV to reach Plus (per_demand ≤ 45 AND per_generation ≥ 60).
    # Base heating is ~25.6 kWh/m²a → final 10.25 kWh/m²a → PER 17.4 with 1.7 factor.
    # Reducing dhw_demand + household_electricity to 5 each pushes demand to ~39.
    plus = E.calculate(
        base_building(pv_generation=260, household_electricity=5, dhw_demand=5), SYN
    )["certification"]["per_class"]
    assert plus in ("Plus", "Premium")


def test_certification_requires_per_and_demand_side():
    r = E.calculate(base_building(), SYN)
    c = r["certification"]
    assert c["passive_house"] == (c["passive_house_demand_side"] and c["per_ok"])


# ── opaque solar / roof colour ──────────────────────────────────────────────────
def test_no_opaque_solar_when_orientation_unset():
    # default golden building has no opaque orientation → opaque solar gain is zero
    r = E.calculate(base_building(), SYN)
    assert r["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)  # unchanged


def test_dark_roof_increases_overheating_vs_light():
    def with_roof(alpha):
        b = base_building()
        for c in b.opaque_components:
            if c.name == "Roof":
                c.orientation = "horizontal"
                c.absorptivity = alpha
        return E.calculate(b, WARM)
    light = with_roof(0.4)
    dark = with_roof(0.85)
    # dark roof absorbs more sun → more cooling demand / overheating
    assert dark["specific_cooling_demand_kwh_m2"] >= light["specific_cooling_demand_kwh_m2"]
    assert dark["overheating_frequency_pct"] >= light["overheating_frequency_pct"]


def test_solair_reduction_matches_phpp_form():
    """The sol-air inward fraction is PHPP's exact ISO 13790 §11.4.2 form.

    Q_op = A·α·f_sky·[1/h_ext / (1/U − R_se + 1/h_ext)]·I, with h_ext = 19.5.
    The old simple form U·α·R_se over-counted/under-counted depending on f_sky:
    for a U = 0.2 wall the bracketed term is ~1.28× U·R_se (f_sky = 1) and
    ~0.90× U·R_se once the PHPP shading f_sky = 0.7 is applied.
    """
    u = 0.2
    h_ext = E.EMISSIVITY_EXT * E.H_RE + E.H_CONV_E  # 19.5
    expected = (1.0 / h_ext) / (1.0 / u - E.R_SE + 1.0 / h_ext)
    assert E._solair_reduction(u) == pytest.approx(expected, rel=1e-12)
    # f_sky = 0.7 (PHPP "Reduction factor shading") brings the factor below U·R_se
    assert 0.7 * E._solair_reduction(u) < u * E.R_SE


def test_opaque_solar_uses_sky_view_and_phpp_solair():
    """The opaque sol-air term applies sky_view_reduction and the exact sol-air form."""
    b = base_building()
    roof = next(c for c in b.opaque_components if c.name == "Roof")
    roof.orientation = "horizontal"
    roof.absorptivity = 0.6
    roof.sky_view_reduction = 0.7
    # zero windows so the frame term cannot contribute
    b.windows = []
    m = 6  # July
    I = SYN.rad_horizontal[m]
    expected = roof.area * 0.6 * 0.7 * E._solair_reduction(roof.u_value) * I
    assert E._opaque_solar_month(b, SYN, m) == pytest.approx(expected, rel=1e-12)


def test_frame_solar_only_when_frame_u_set():
    """Window-frame sol-air gain (PHPP "Solar Rahmen") activates only with frame data."""
    def frame_solar(u_frame):
        b = base_building()
        b.opaque_components = []  # isolate the frame term
        b.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south", 0.9, u_frame=u_frame)]
        return sum(E._opaque_solar_month(b, SYN, m) for m in range(12))
    # No frame U → frame lumped into u_installed/g, no separate sol-air term
    assert frame_solar(None) == 0.0
    # With frame U the frame contributes a positive short-wave sol-air gain
    with_u = frame_solar(3.0)
    assert with_u > 0.0
    # Closed form: A_f·α_f·solair(U_f)·rS·Σ I_south
    I_sum = sum(SYN.rad_south)
    expected = (20 * 0.3) * E.FRAME_ABSORPTIVITY * E._solair_reduction(3.0) * 0.9 * I_sum
    assert with_u == pytest.approx(expected, rel=1e-12)


# ── seasonal shading (OPH-T1) ────────────────────────────────────────────────────

def test_seasonal_shading_backward_compatible():
    """When shading_factor_summer is None, behavior is identical to before."""
    b = base_building()
    r_before = E.calculate(b, SYN)
    # Verify default: shading_factor_summer is None on the window
    assert b.windows[0].shading_factor_summer is None
    # Result should match golden vectors (already verified by test_golden_vectors)
    assert r_before["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    assert r_before["specific_cooling_demand_kwh_m2"] == pytest.approx(13.27, abs=0.05)


def test_seasonal_shading_summer_only_affects_summer_months_nh():
    """In NH (lat >= 0), shading_factor_summer only applies to May-Sep (months 4-8 in 0-indexed)."""
    b = base_building()
    b.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south",
                          shading_factor=1.0, shading_factor_summer=0.5)]
    for m in range(12):
        sf = b.windows[0].effective_shading_monthly(m, lat=52.0)
        if 4 <= m <= 8:
            # Summer (May-Sep): effective should use shading_factor_summer (0.5)
            assert sf == pytest.approx(0.5, abs=0.01), f"Month {m} should use summer shading"
        else:
            # Winter: effective should use shading_factor (1.0)
            assert sf == pytest.approx(1.0, abs=0.01), f"Month {m} should use winter shading"


def test_seasonal_shading_summer_only_affects_summer_months_sh():
    """In SH (lat < 0), shading_factor_summer applies to Nov-Mar (months 10,11,0,1,2 in 0-indexed)."""
    b = base_building()
    b.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south",
                          shading_factor=1.0, shading_factor_summer=0.5)]
    for m in range(12):
        sf = b.windows[0].effective_shading_monthly(m, lat=-34.0)  # Sydney
        if m >= 10 or m <= 2:
            assert sf == pytest.approx(0.5, abs=0.01), f"Month {m} should use summer shading in SH"
        else:
            assert sf == pytest.approx(1.0, abs=0.01), f"Month {m} should use winter shading in SH"


def test_seasonal_shading_reduces_cooling_not_heating():
    """Summer-only shading should reduce cooling demand without significantly hurting heating.

    In SYN climate, May (m=4) and Sep (m=8) have some heating demand and are summer
    months, so heating increases slightly vs default — but far less than applying the
    aggressive shading factor year-round. The key physics: seasonal shading preserves
    winter solar gains while cutting summer overheating.
    """
    b = base_building()
    # Default: shading_factor=0.9 all year
    r_default = E.calculate(b, SYN)

    # Year-round aggressive: shading_factor=0.3 all year — worst for heating
    b_agg = base_building()
    b_agg.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south", shading_factor=0.3,
                              shading_factor_summer=None)]
    r_agg = E.calculate(b_agg, SYN)

    # Seasonal: winter=0.9, summer=0.3 — summer shading without sacrificing winter gains
    b_seasonal = base_building()
    b_seasonal.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south",
                                   shading_factor=0.9, shading_factor_summer=0.3)]
    r_seasonal = E.calculate(b_seasonal, SYN)

    # Seasonal heating must be much closer to default than to year-round aggressive.
    # Year-round 0.3 shading pushes heating from ~25.6 to ~36+; seasonal should stay
    # close to default since only months 4-8 (May-Sep) use the lower factor.
    heating_default = r_default["specific_heating_demand_kwh_m2"]
    heating_seasonal = r_seasonal["specific_heating_demand_kwh_m2"]
    heating_agg = r_agg["specific_heating_demand_kwh_m2"]

    # Seasonal heating increase vs default is small (shoulder months only)
    assert heating_seasonal - heating_default < 3.0  # less than 3 kWh/m²a penalty
    # Year-round aggressive is much worse for heating
    assert heating_agg > heating_seasonal

    # Cooling demand: seasonal shading reduces cooling (summer solar cut)
    assert r_seasonal["specific_cooling_demand_kwh_m2"] < r_default["specific_cooling_demand_kwh_m2"]


def test_seasonal_shading_none_means_year_round():
    """When shading_factor_summer is None, _seasonal_movable returns shading_factor for all months."""
    w = E.Window("test", 10, 0.85, 0.5, 0.3, "south", shading_factor=0.7, shading_factor_summer=None)
    for m in range(12):
        assert w._seasonal_movable(m, lat=52.0) == pytest.approx(0.7, abs=0.01)
        assert w._seasonal_movable(m, lat=-34.0) == pytest.approx(0.7, abs=0.01)


def test_seasonal_shading_with_auto_shading():
    """Seasonal shading works correctly in combination with auto-shading monthly factors."""
    b = base_building()
    # Manually set _monthly_shading to simulate auto-shading output
    w = E.Window("S", 20, 0.85, 0.5, 0.3, "south",
                 shading_factor=1.0, shading_factor_summer=0.4,
                 _monthly_shading=[0.8] * 12)
    b.windows = [w]

    # Summer month (July = 6): effective = geo(0.8) * movable_summer(0.4) = 0.32
    assert w.effective_shading_monthly(6, lat=52.0) == pytest.approx(0.32, abs=0.01)

    # Winter month (Jan = 0): effective = geo(0.8) * movable_winter(1.0) = 0.80
    assert w.effective_shading_monthly(0, lat=52.0) == pytest.approx(0.80, abs=0.01)


def test_seasonal_shading_edge_months():
    """Edge months: May (4) IS summer, Sep (8) IS summer, Apr (3) and Oct (9) are NOT in NH."""
    b = base_building()
    b.windows = [E.Window("S", 20, 0.85, 0.5, 0.3, "south",
                          shading_factor=1.0, shading_factor_summer=0.5)]
    # April (month 3): NOT summer → winter shading
    assert b.windows[0].effective_shading_monthly(3, lat=52.0) == pytest.approx(1.0, abs=0.01)
    # May (month 4): IS summer → summer shading
    assert b.windows[0].effective_shading_monthly(4, lat=52.0) == pytest.approx(0.5, abs=0.01)
    # September (month 8): IS summer → summer shading
    assert b.windows[0].effective_shading_monthly(8, lat=52.0) == pytest.approx(0.5, abs=0.01)
    # October (month 9): NOT summer → winter shading
    assert b.windows[0].effective_shading_monthly(9, lat=52.0) == pytest.approx(1.0, abs=0.01)


# ── MSO-T2: compact HVAC unit ──────────────────────────────────────────────────

def test_compact_unit_overrides_heating_spf():
    """When compact_unit is set, its heating_cop overrides heating_spf for PER."""
    b = base_building()
    r_default = E.calculate(b, SYN)
    # With compact_unit having higher COP, heating final energy should be lower
    b2 = base_building()
    b2.compact_unit = E.CompactUnit(heating_cop=5.0, dhw_cop=2.3, cooling_seer=2.5)
    r_cu = E.calculate(b2, SYN)
    # Higher COP → lower final energy → lower PER demand
    assert r_cu["primary_energy"]["heating_final_kwh_m2a"] < r_default["primary_energy"]["heating_final_kwh_m2a"]
    assert r_cu["primary_energy"]["heating_cop_used"] == 5.0
    assert r_cu["primary_energy"]["dhw_cop_used"] == 2.3


def test_compact_unit_overrides_dhw_spf():
    """When compact_unit is set, its dhw_cop overrides dhw_spf for PER."""
    b = base_building()
    b.compact_unit = E.CompactUnit(heating_cop=2.5, dhw_cop=4.0, cooling_seer=2.5)
    r = E.calculate(b, SYN)
    # DHW final energy should be lower due to higher COP
    # Default: 15 / 2.3 = 6.52, with COP 4.0: 15 / 4.0 = 3.75
    assert r["primary_energy"]["dhw_final_kwh_m2a"] == pytest.approx(3.75, abs=0.1)
    assert r["primary_energy"]["dhw_cop_used"] == 4.0


def test_compact_unit_does_not_affect_h_t():
    """Compact unit changes only PER, not the thermal envelope H_T."""
    b = base_building()
    ht_default = E.calculate(b, SYN)["h_t_w_per_k"]
    b.compact_unit = E.CompactUnit(heating_cop=5.0, dhw_cop=3.0, cooling_seer=3.0)
    ht_cu = E.calculate(b, SYN)["h_t_w_per_k"]
    assert ht_cu == pytest.approx(ht_default, abs=0.001)


def test_compact_unit_systems_output_flag():
    """The result dict reports whether a compact unit is active."""
    b = base_building()
    assert E.calculate(b, SYN)["systems"]["compact_unit_active"] is False
    b.compact_unit = E.CompactUnit()
    assert E.calculate(b, SYN)["systems"]["compact_unit_active"] is True


# ── MSO-T3: PV and solar thermal ───────────────────────────────────────────────

def test_pv_model_generates_from_kwp():
    """When pv_kwp > 0, monthly PV generation is computed from irradiation."""
    b = base_building()
    b.pv_kwp = 5.0   # 5 kWp south-facing
    b.pv_orientation = "south"
    r = E.calculate(b, SYN)
    pv_annual = r["systems"]["pv_annual_kwh"]
    pv_kwh_m2 = r["systems"]["pv_generation_kwh_m2a"]
    # 5 kWp * ~900 kWh/m²/year south irradiation * 0.80 PR ≈ 3600 kWh/a
    # TFA = 100 m² → ~36 kWh/m²a
    assert pv_annual > 2000
    assert pv_kwh_m2 > 20
    assert len(r["systems"]["pv_monthly_kwh"]) == 12


def test_pv_zero_kwp_falls_back_to_pv_generation():
    """When pv_kwp == 0, the manual pv_generation field is used."""
    b = base_building(pv_generation=50.0)
    b.pv_kwp = 0.0
    r = E.calculate(b, SYN)
    assert r["systems"]["pv_generation_kwh_m2a"] == pytest.approx(50.0, abs=0.1)
    assert r["primary_energy"]["per_generation_kwh_m2a"] == pytest.approx(50.0, abs=0.1)


def test_solar_thermal_reduces_dhw_final():
    """Solar thermal collectors offset DHW demand, reducing dhw_final."""
    b = base_building()
    r_default = E.calculate(b, SYN)
    b.solar_thermal_m2 = 5.0  # 5 m² collector
    r_st = E.calculate(b, SYN)
    # Solar thermal reduces net DHW → lower dhw_final
    assert r_st["primary_energy"]["dhw_final_kwh_m2a"] < r_default["primary_energy"]["dhw_final_kwh_m2a"]
    assert r_st["systems"]["solar_thermal_kwh_m2a"] > 0


# ── MSO-T4: DHW system losses ──────────────────────────────────────────────────

def test_dhw_storage_loss_increases_dhw_final():
    """Non-zero dhw_storage_ua_w_k increases DHW energy."""
    b = base_building()
    r_default = E.calculate(b, SYN)
    b.dhw_storage_ua_w_k = 2.0  # 2 W/K standby loss
    r_loss = E.calculate(b, SYN)
    # Storage loss adds to DHW energy → higher dhw_final
    assert r_loss["primary_energy"]["dhw_final_kwh_m2a"] > r_default["primary_energy"]["dhw_final_kwh_m2a"]
    assert r_loss["systems"]["dhw_storage_loss_kwh_m2a"] > 0


def test_dhw_circulation_loss_increases_dhw_final():
    """Non-zero dhw_circulation_loss_w increases DHW energy."""
    b = base_building()
    r_default = E.calculate(b, SYN)
    b.dhw_circulation_loss_w = 15.0  # 15 W circulation loop
    r_loss = E.calculate(b, SYN)
    assert r_loss["primary_energy"]["dhw_final_kwh_m2a"] > r_default["primary_energy"]["dhw_final_kwh_m2a"]
    assert r_loss["systems"]["dhw_circulation_loss_kwh_m2a"] > 0


def test_dhw_storage_ua_estimated_from_volume():
    """When UA is not given but storage volume > 0, UA is estimated from sqrt(volume)."""
    b = base_building()
    b.dhw_storage_volume_l = 200.0  # 200 L tank, no explicit UA
    r = E.calculate(b, SYN)
    # Estimated UA ≈ 0.15 * sqrt(200) ≈ 2.12 W/K
    assert r["systems"]["dhw_storage_ua_w_k"] > 1.5
    assert r["systems"]["dhw_storage_loss_kwh_m2a"] > 0


def test_dhw_zero_loss_when_all_defaults():
    """When all DHW loss fields are zero, dhw_net equals dhw_demand."""
    b = base_building()
    r = E.calculate(b, SYN)
    assert r["systems"]["dhw_net_kwh_m2a"] == pytest.approx(b.dhw_demand, abs=0.01)
    assert r["systems"]["dhw_aux_losses_total_kwh_m2a"] == 0.0


# ── MSO-T5: cooling system ─────────────────────────────────────────────────────

def test_cooling_seer_affects_cooling_final():
    """Higher cooling_seer reduces cooling final energy."""
    b = base_building()
    r_default = E.calculate(b, SYN)
    b.cooling_seer = 5.0  # more efficient cooling
    r_eff = E.calculate(b, SYN)
    # Double SEER → half the cooling final energy
    assert r_eff["primary_energy"]["cooling_final_kwh_m2a"] < r_default["primary_energy"]["cooling_final_kwh_m2a"]
    # PER demand should also be lower
    assert r_eff["primary_energy"]["per_demand_kwh_m2a"] < r_default["primary_energy"]["per_demand_kwh_m2a"]


def test_night_vent_ach_triggers_hourly_overheating():
    """When night_vent_ach > 0, the hourly overheating path is used."""
    # Use WARM climate so overheating is meaningful
    b = base_building()
    b.night_vent_ach = 2.0
    assert E._use_hourly_overheating(b) is True


def test_night_vent_ach_reduces_overheating():
    """Night ventilation reduces overheating frequency."""
    b = base_building()
    b.windows = [E.Window("S", 30, 0.85, 0.5, 0.3, "south", shading_factor=0.6)]
    r_default = E.calculate(b, WARM)
    b.night_vent_ach = 4.0
    r_night = E.calculate(b, WARM)
    assert r_night["overheating_frequency_pct"] <= r_default["overheating_frequency_pct"]


def test_compact_unit_cooling_seer_overrides():
    """Compact unit cooling_seer overrides standalone cooling_seer."""
    b = base_building()
    b.cooling_seer = 2.5   # standalone
    b.compact_unit = E.CompactUnit(heating_cop=3.0, dhw_cop=2.5, cooling_seer=5.0)
    r = E.calculate(b, SYN)
    assert r["primary_energy"]["cooling_seer_used"] == 5.0


# ═════════════════════════════════════════════════════════════════════════════════
# PWE-T7: ISO 13370 ground model tests
# ═════════════════════════════════════════════════════════════════════════════════

def test_u_slab_iso_13370_known_case():
    """ISO 13370 slab-on-grade U-value for a known geometry.

    A = 100 m², P = 40 m → B' = 100/(0.5·40) = 5.0 m
    U_construction = 0.14 W/(m²·K) → R_f = 7.143 m²·K/W
    d_t = 0.3 + 2.0*(0.17 + 7.143 + 0.04) = 0.3 + 2.0*7.353 = 0.3 + 14.706 = 15.006 m
    d_t >= B' → well-insulated regime
    U_slab = 2.0 / (0.457*5.0 + 15.006) = 2.0 / (2.285 + 15.006) = 2.0 / 17.291 = 0.1157 W/(m²·K)
    """
    u_slab = E.u_slab_iso_13370(
        area=100.0, perimeter=40.0, u_construction=0.14,
    )
    # Expected: d_t ≈ 15.01, B' = 5.0 → well-insulated → U = 0.1157
    assert u_slab == pytest.approx(0.1157, abs=0.001)
    # Reduction factor: 0.1157 / 0.14 ≈ 0.826
    f_g = u_slab / 0.14
    assert f_g == pytest.approx(0.826, abs=0.005)


def test_u_slab_iso_13370_uninsulated_slab():
    """Uninsulated slab (high U) falls into the d_t < B' regime."""
    u_slab = E.u_slab_iso_13370(
        area=100.0, perimeter=40.0, u_construction=1.0,  # R_f = 1.0
    )
    # d_t = 0.3 + 2.0*(0.17 + 1.0 + 0.04) = 0.3 + 2.0*1.21 = 0.3 + 2.42 = 2.72
    # B' = 5.0 → d_t < B' → uninsulated regime
    assert u_slab > 0.1   # should compute a meaningful value
    assert u_slab < 0.5   # attenuated relative to 1.0


def test_u_slab_iso_13370_different_soil():
    """Higher soil conductivity increases U_slab."""
    u_default = E.u_slab_iso_13370(area=100.0, perimeter=40.0, u_construction=0.14)
    u_high = E.u_slab_iso_13370(
        area=100.0, perimeter=40.0, u_construction=0.14,
        soil_conductivity=3.5,  # sand/gravel
    )
    assert u_high > u_default


def test_ground_model_integration():
    """GroundModel attached to a Building produces correct ground factor."""
    b = base_building()
    # Baseline: no GroundModel, square-footprint perimeter
    fg_default = E.ground_reduction_factor(b, b.opaque_components[2])

    # With GroundModel: real perimeter = 45 m, lambda = 2.5
    b.ground_model = E.GroundModel(
        floor_area_m2=100.0,
        exposed_perimeter_m=45.0,
        soil_conductivity_w_mk=2.5,
    )
    fg_model = E.ground_reduction_factor(b, b.opaque_components[2])

    # Different perimeter and conductivity → different factor
    assert fg_model != pytest.approx(fg_default, abs=1e-6)
    # Factor should still be in valid range
    assert 0.05 < fg_model <= 1.0


def test_ground_model_edge_insulation_reduces_u_slab():
    """Edge insulation increases d_t, which reduces U_slab."""
    # Without edge insulation
    u_no_edge = E.u_slab_iso_13370(area=100.0, perimeter=40.0, u_construction=0.14)

    # With significant edge insulation
    u_with_edge = E.u_slab_iso_13370(
        area=100.0, perimeter=40.0, u_construction=0.14,
        edge_insulation_r=2.5, edge_insulation_width=1.0,
    )
    assert u_with_edge < u_no_edge


def test_ground_model_backward_compatible():
    """Golden vectors still pass when ground_model is None (backward compat)."""
    r = E.calculate(base_building(), SYN)
    assert r["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)
    assert r["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    # Verify ground_model is None on the base building
    assert base_building().ground_model is None


def test_ground_model_different_perimeter_affects_ht():
    """A long thin floor (higher perimeter) increases ground loss."""
    b_square = base_building()
    h_t_square = E.h_t(b_square)

    b_long = base_building()
    # Floor 100 m², 10×10 m → P = 40 m.  Now 100 m², 20×5 m → P = 50 m.
    b_long.ground_model = E.GroundModel(
        floor_area_m2=100.0,
        exposed_perimeter_m=50.0,
    )
    h_t_long = E.h_t(b_long)

    # Higher perimeter → smaller B' → higher U_slab → higher H_T
    assert h_t_long > h_t_square


# ═════════════════════════════════════════════════════════════════════════════════
# PWE-T1: write_named_range tests
# ═════════════════════════════════════════════════════════════════════════════════

def test_write_named_range_writes_correct_value(tmp_path):
    """write_named_range resolves the named range and writes the value."""
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from app.phpp_importer import write_named_range

    # Create a simple workbook with a named range
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Test"
    ws["B5"] = "old_value"
    # Define a named range using the DefinedName constructor
    dn = DefinedName("Test_Named_Range", attr_text="Test!$B$5")
    wb.defined_names.add(dn)

    file_path = str(tmp_path / "test_nr.xlsx")
    wb.save(file_path)
    wb.close()

    # Write via named range
    result = write_named_range(file_path, "Test_Named_Range", 0.85)
    assert result.get("written") is True
    assert result.get("sheet") == "Test"
    assert result.get("cell_ref") == "B5"
    assert result.get("previous_value") == "old_value"
    assert result.get("new_value") == 0.85
    assert "error" not in result

    # Verify the value was actually written
    wb_check = openpyxl.load_workbook(file_path, data_only=True)
    ws_check = wb_check["Test"]
    assert ws_check["B5"].value == 0.85
    wb_check.close()


def test_write_named_range_missing_range(tmp_path):
    """write_named_range returns an error for a nonexistent named range."""
    import openpyxl
    from app.phpp_importer import write_named_range

    wb = openpyxl.Workbook()
    wb.active.title = "Test"
    file_path = str(tmp_path / "test_missing.xlsx")
    wb.save(file_path)
    wb.close()

    result = write_named_range(file_path, "Does_Not_Exist", 1.0)
    assert "error" in result
    assert "Does_Not_Exist" in result["named_range"]


def test_u_slab_iso_13370_zero_area():
    """Zero area returns the construction U-value unchanged."""
    u = E.u_slab_iso_13370(area=0.0, perimeter=40.0, u_construction=0.14)
    assert u == 0.14


def test_ground_model_override_reduction_factor():
    """Explicit reduction_factor on the component overrides ground_model."""
    b = base_building()
    b.ground_model = E.GroundModel(
        floor_area_m2=100.0,
        exposed_perimeter_m=40.0,
        soil_conductivity_w_mk=2.0,
    )
    # Explicit reduction factor must win
    b.opaque_components[2].reduction_factor = 0.5
    f_g = E._effective_reduction(b, b.opaque_components[2])
    assert f_g == 0.5


def test_model_limitations_present_and_deterministic():
    """The result self-reports its modeling limits, deterministically, on every path."""
    r_monthly = E.calculate(base_building(), SYN)
    assert "model_limitations" in r_monthly
    lim = r_monthly["model_limitations"]
    assert isinstance(lim, list) and len(lim) >= 1
    assert all(isinstance(s, str) and s for s in lim)
    # Deterministic (cache-friendly): identical across repeated calls.
    r2 = E.calculate(base_building(), SYN)
    assert r2["model_limitations"] == lim
    # Hourly return path also carries the key (cross-key parity with monthly).
    r_hourly = E.calculate(base_building(), SYN, method="hourly")
    assert "model_limitations" in r_hourly
    assert isinstance(r_hourly["model_limitations"], list) and len(r_hourly["model_limitations"]) >= 1
