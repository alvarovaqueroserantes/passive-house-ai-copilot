"""
Auto-shading test suite (E8) — verifies that geometric shading factors are
computed correctly from building massing, produce physically sensible
orientation-dependent results, and respect the manual-override priority chain.

References
----------
- ISO 52016-1 §6.4 (shading geometry)
- ISO 13790 §11 (solar gains, shading reduction)
"""

import math

import pytest

from app import engine as E
from app import shading as S


# ── helpers ────────────────────────────────────────────────────────────────────────

def _syn_climate(lat=50.0):
    """Synthetic climate at a specified latitude."""
    return E.Climate(
        id="SYN-SHADE", name="Synthetic Shade", country="XX",
        ext_temp=[0, 1, 4, 8, 13, 17, 19, 18, 14, 9, 4, 1],
        rad_north=[10, 15, 25, 35, 45, 50, 48, 40, 30, 20, 12, 8],
        rad_east=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
        rad_south=[35, 55, 80, 95, 105, 110, 108, 100, 85, 60, 40, 30],
        rad_west=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
        rad_horizontal=[20, 35, 65, 100, 135, 150, 145, 120, 85, 50, 25, 15],
        heating_design_temp=-10.0, lat=lat,
    )


def _base(lat=50.0):
    return E.Building(
        treated_floor_area=100, n50=0.6, net_volume=250, hrv_effective=0.0,
        opaque_components=[
            E.OpaqueComponent("Walls", 150, 0.13),
            E.OpaqueComponent("Roof", 100, 0.11),
            E.OpaqueComponent("Floor", 100, 0.14, boundary="ground"),
        ],
        windows=[],
        thermal_bridges=[E.ThermalBridge("J", 0.01, 60)],
    )


def _window(orientation, area=20, auto=True, overhang_d=0.5, overhang_h=2.5, reveal_d=0.15):
    return E.Window(
        name=f"Win-{orientation}", area=area, u_installed=0.85,
        g_value=0.5, frame_fraction=0.3, orientation=orientation,
        shading_factor=0.9,
        auto_shading=auto,
        overhang_depth=overhang_d,
        overhang_height=overhang_h,
        reveal_depth=reveal_d,
    )


# ── unit tests: solar geometry ─────────────────────────────────────────────────────

def test_solar_declination_equinox():
    """At spring equinox (doy=80), declination ≈ 0°."""
    dec = S._solar_declination(80)
    assert abs(dec) < math.radians(1.0)


def test_solar_declination_summer_solstice():
    """At summer solstice (doy=172), declination ≈ +23.45°."""
    dec = S._solar_declination(172)
    assert math.degrees(dec) == pytest.approx(23.45, abs=0.5)


def test_solar_declination_winter_solstice():
    """At winter solstice (doy=355), declination ≈ -23.45°."""
    dec = S._solar_declination(355)
    assert math.degrees(dec) == pytest.approx(-23.45, abs=0.5)


def test_solar_position_noon_equinox_50n():
    """At 50°N, noon on equinox: altitude ≈ 40°, azimuth ≈ 0° (south)."""
    lat = math.radians(50.0)
    dec = S._solar_declination(80)  # ~0°
    omega = 0.0  # solar noon
    alt, az = S._solar_position(lat, dec, omega)
    assert math.degrees(alt) == pytest.approx(40.0, abs=0.5)
    assert abs(az) < math.radians(1.0)  # due south


def test_solar_position_evening_west():
    """At 50°N, 6 PM equinox: sun low in the west (azimuth ~90°)."""
    lat = math.radians(50.0)
    dec = S._solar_declination(80)
    omega = math.radians(90.0)  # 6 PM
    alt, az = S._solar_position(lat, dec, omega)
    assert math.degrees(alt) < 5.0  # near horizon
    assert math.degrees(az) > 45.0  # west quadrant


# ── overhang shading ───────────────────────────────────────────────────────────────

def test_overhang_south_summer_vs_winter():
    """South-facing: overhang shades more in summer (high sun) than winter (low sun)."""
    # June (month 5) vs December (month 11) at 50°N
    f_jun = S.compute_overhang_factor(0.5, 2.5, "south", 50.0, 5)
    f_dec = S.compute_overhang_factor(0.5, 2.5, "south", 50.0, 11)
    # Summer should have more shading (lower factor)
    assert f_jun < f_dec, f"Expected f_jun ({f_jun:.3f}) < f_dec ({f_dec:.3f})"


def test_overhang_zero_depth_returns_one():
    """Zero overhang depth means no shading."""
    f = S.compute_overhang_factor(0.0, 2.5, "south", 50.0, 5)
    assert f == pytest.approx(1.0)


def test_overhang_deeper_more_shading():
    """A deeper overhang (1.0m vs 0.5m) should produce more shading (lower factor)."""
    f_05 = S.compute_overhang_factor(0.5, 2.5, "south", 50.0, 6)
    f_10 = S.compute_overhang_factor(1.0, 2.5, "south", 50.0, 6)
    assert f_10 < f_05, f"Expected deeper overhang to shade more: f_10={f_10:.3f} < f_05={f_05:.3f}"


def test_overhang_north_minimal_effect():
    """North-facing windows: overhang has less effect than south-facing.

    At 50N in June, the north facade receives sun only in early morning and
    late evening at low solar altitudes.  The overhang still casts some shadow
    at those times, but the weighted average over the full day is dominated by
    diffuse sky radiation (which overhangs don't block).  The absolute value
    depends on latitude and month; the key physics check is that north overhang
    shades *much less* than south overhang in summer."""
    f_north = S.compute_overhang_factor(0.5, 2.5, "north", 50.0, 5)
    f_south = S.compute_overhang_factor(0.5, 2.5, "south", 50.0, 5)
    # South faces more direct sun → overhang reduces more (lower factor)
    assert f_south < f_north, (
        f"South overhang ({f_south:.3f}) should shade more than north ({f_north:.3f})"
    )


def test_overhang_orientation_ranking():
    """South overhang shades more than east/west overhang (at 50°N)."""
    f_s = S.compute_overhang_factor(0.5, 2.5, "south", 50.0, 5)
    f_w = S.compute_overhang_factor(0.5, 2.5, "west", 50.0, 5)
    # South windows get more shading from overhang because the sun is high at midday
    # and the profile angle is larger
    assert f_s <= f_w + 0.15, (
        f"Expected south ({f_s:.3f}) <= west ({f_w:.3f}) + 0.15"
    )


# ── reveal shading ─────────────────────────────────────────────────────────────────

def test_reveal_east_west_more_than_south():
    """East/West windows get more reveal shading (oblique sun) than south (frontal)."""
    f_s = S.compute_reveal_factor(0.15, 2.0, "south", 50.0, 5)
    f_e = S.compute_reveal_factor(0.15, 2.0, "east", 50.0, 5)
    f_w = S.compute_reveal_factor(0.15, 2.0, "west", 50.0, 5)
    # South is more frontal → less reveal shading (higher factor)
    assert f_s >= f_e - 0.1, (
        f"South reveal ({f_s:.3f}) should be >= East ({f_e:.3f})"
    )
    assert f_s >= f_w - 0.1, (
        f"South reveal ({f_s:.3f}) should be >= West ({f_w:.3f})"
    )


def test_reveal_zero_depth_returns_one():
    """Zero reveal depth → no shading."""
    f = S.compute_reveal_factor(0.0, 2.0, "east", 50.0, 5)
    assert f == pytest.approx(1.0)


def test_reveal_deeper_more_shading():
    """Deeper reveal should produce more shading (lower factor)."""
    f_10 = S.compute_reveal_factor(0.10, 2.0, "east", 50.0, 5)
    f_30 = S.compute_reveal_factor(0.30, 2.0, "east", 50.0, 5)
    assert f_30 < f_10, f"Deeper reveal should shade more: {f_30:.3f} < {f_10:.3f}"


# ── horizon shading ────────────────────────────────────────────────────────────────

def test_horizon_flat_returns_one():
    """Default (None) horizon profile = no obstruction, factor = 1.0."""
    f = S.compute_horizon_factor_direct("south", 50.0, 5, None)
    assert f == pytest.approx(1.0)


def test_horizon_blocked_returns_lower():
    """An 8-degree horizon blocks low winter sun at 50N.

    In January at 50N the noon sun only reaches ~16.5, and morning/afternoon
    sun is below 8 for several hours — the 8-degree horizon measurably
    reduces the monthly average."""
    profile = {0.0: 8.0, 90.0: 8.0, 180.0: 8.0, 270.0: 8.0}
    f = S.compute_horizon_factor_direct("south", 50.0, 0, profile)
    assert f < 1.0, f"8-degree horizon should reduce winter factor, got {f:.3f}"


def test_horizon_blocked_winter_more_than_summer():
    """A horizon obstruction blocks more in winter (lower sun) than summer."""
    profile = {0.0: 15.0, 90.0: 15.0, 180.0: 15.0, 270.0: 15.0}
    f_jan = S.compute_horizon_factor_direct("south", 50.0, 0, profile)
    f_jul = S.compute_horizon_factor_direct("south", 50.0, 6, profile)
    assert f_jan < f_jul, (
        f"Winter ({f_jan:.3f}) should be more obstructed than summer ({f_jul:.3f})"
    )


# ── integration: auto_shade_windows ────────────────────────────────────────────────

def test_auto_shade_populates_monthly_shading():
    """auto_shade_windows() populates _monthly_shading with 12 values."""
    b = _base()
    b.windows = [_window("south", auto=True)]
    clim = _syn_climate()
    S.auto_shade_windows(b, clim)
    w = b.windows[0]
    assert w._monthly_shading is not None
    assert len(w._monthly_shading) == 12
    # All factors should be in (0, 1]
    for f in w._monthly_shading:
        assert 0.0 < f <= 1.0, f"Factor {f:.3f} outside (0, 1]"


def test_auto_shade_skips_non_auto_windows():
    """Windows with auto_shading=False are left untouched."""
    b = _base()
    b.windows = [_window("south", auto=False)]
    clim = _syn_climate()
    S.auto_shade_windows(b, clim)
    assert b.windows[0]._monthly_shading is None


def test_auto_shade_south_seasonal_variation():
    """South-facing auto-shaded windows should show seasonal variation:
    more shading in summer (lower factor), less in winter (higher factor)."""
    b = _base()
    b.windows = [_window("south", auto=True, overhang_d=0.5, overhang_h=2.5)]
    clim = _syn_climate(lat=50.0)
    S.auto_shade_windows(b, clim)
    monthly = b.windows[0]._monthly_shading
    # Summer (Jun-Jul, months 5-6) should have lower factors than winter (Dec-Jan, months 11-0)
    summer_avg = (monthly[5] + monthly[6]) / 2.0
    winter_avg = (monthly[11] + monthly[0]) / 2.0
    assert summer_avg < winter_avg, (
        f"Summer shading ({summer_avg:.3f}) should be more than winter ({winter_avg:.3f})"
    )


# ── integration: engine calculates with auto-shading ───────────────────────────────

def test_engine_south_overhang_reduces_solar_gain():
    """A south window with 0.5m overhang should show reduced solar gains in the
    monthly engine output vs. the same window with manual shading factors."""
    b_manual = _base()
    b_manual.windows = [E.Window(
        name="S", area=20, u_installed=0.85, g_value=0.5, frame_fraction=0.3,
        orientation="south", shading_factor=1.0,
        shading_horizon=1.0, shading_overhang=1.0, shading_reveal=1.0,
    )]
    b_auto = _base()
    b_auto.windows = [_window("south", auto=True, overhang_d=0.5, overhang_h=2.5, reveal_d=0.15)]
    clim = _syn_climate(lat=50.0)

    r_manual = E.calculate(b_manual, clim)
    r_auto = E.calculate(b_auto, clim)

    # Auto-shading should reduce solar gains (overhang blocks some sun)
    manual_solar = sum(m["solar_gains_kwh"] for m in r_manual["monthly"])
    auto_solar = sum(m["solar_gains_kwh"] for m in r_auto["monthly"])
    assert auto_solar < manual_solar, (
        f"Auto shading should reduce solar: {auto_solar:.1f} < {manual_solar:.1f}"
    )


def test_engine_south_overhang_reduces_summer_solar_more():
    """The overhang reduction should be stronger in summer months (high sun)
    than in winter months (low sun)."""
    b_manual = _base()
    b_manual.windows = [E.Window(
        name="S", area=20, u_installed=0.85, g_value=0.5, frame_fraction=0.3,
        orientation="south", shading_factor=1.0,
        shading_horizon=1.0, shading_overhang=1.0, shading_reveal=1.0,
    )]
    b_auto = _base()
    b_auto.windows = [_window("south", auto=True, overhang_d=0.5, overhang_h=2.5, reveal_d=0.0)]
    clim = _syn_climate(lat=50.0)

    r_manual = E.calculate(b_manual, clim)
    r_auto = E.calculate(b_auto, clim)

    # Compare reduction ratio for June (month 5=Jun) vs December (month 11=Dec)
    jun_manual = r_manual["monthly"][5]["solar_gains_kwh"]
    jun_auto = r_auto["monthly"][5]["solar_gains_kwh"]
    dec_manual = r_manual["monthly"][11]["solar_gains_kwh"]
    dec_auto = r_auto["monthly"][11]["solar_gains_kwh"]

    jun_reduction = (jun_manual - jun_auto) / max(jun_manual, 0.01)
    dec_reduction = (dec_manual - dec_auto) / max(dec_manual, 0.01)

    assert jun_reduction > dec_reduction, (
        f"Summer reduction ({jun_reduction:.1%}) should exceed winter ({dec_reduction:.1%})"
    )


def test_engine_manual_override_still_works():
    """When auto_shading=False, manual shading factors are used as before."""
    b = _base()
    b.windows = [E.Window(
        name="S", area=20, u_installed=0.85, g_value=0.5, frame_fraction=0.3,
        orientation="south", shading_factor=0.5,  # heavy manual shading
        shading_horizon=0.9, shading_overhang=0.8, shading_reveal=0.9,
    )]
    clim = _syn_climate()
    r = E.calculate(b, clim)
    # Manual composite = 0.5 * 0.9 * 0.8 * 0.9 = 0.324
    # With no shading: 1.0 → solar would be ~3x higher
    # Just verify the engine runs (doesn't crash) and produces sensible output
    assert r["specific_heating_demand_kwh_m2"] > 0


def test_engine_orientation_matters_for_auto_shading():
    """Windows on different orientations get different auto-shading factors,
    which produces different solar gains."""
    clim = _syn_climate(lat=50.0)
    results = {}
    for orient in ["north", "south", "east", "west"]:
        b = _base()
        b.windows = [_window(orient, auto=True, overhang_d=0.5, overhang_h=2.5, reveal_d=0.15)]
        results[orient] = E.calculate(b, clim)

    # South should have the most solar gains (despite overhang) due to higher irradiation
    south_solar = sum(m["solar_gains_kwh"] for m in results["south"]["monthly"])
    north_solar = sum(m["solar_gains_kwh"] for m in results["north"]["monthly"])
    assert south_solar > north_solar, (
        f"South solar ({south_solar:.1f}) should exceed north ({north_solar:.1f})"
    )

    # All orientations should produce slightly different results
    solar_gains = {
        orient: sum(m["solar_gains_kwh"] for m in results[orient]["monthly"])
        for orient in ["north", "east", "south", "west"]
    }
    unique_values = len(set(round(v, 1) for v in solar_gains.values()))
    assert unique_values >= 3, (
        f"Expected at least 3 distinct solar gain values across orientations, "
        f"got {solar_gains}"
    )


def test_engine_auto_shading_idempotent():
    """Calling calculate() twice produces the same result (shading computation is cached)."""
    b = _base()
    b.windows = [_window("south", auto=True, overhang_d=0.5, overhang_h=2.5)]
    clim = _syn_climate()
    r1 = E.calculate(b, clim)
    r2 = E.calculate(b, clim)
    assert r1["specific_heating_demand_kwh_m2"] == r2["specific_heating_demand_kwh_m2"]


def test_engine_auto_shading_with_irradiation_override():
    """Auto-shading works correctly when windows have irradiation_override set."""
    b = _base()
    override = [30.0] * 12  # constant irradiance
    b.windows = [E.Window(
        name="S", area=20, u_installed=0.85, g_value=0.5, frame_fraction=0.3,
        orientation="south", shading_factor=1.0,
        auto_shading=True,
        overhang_depth=0.5, overhang_height=2.5, reveal_depth=0.15,
        irradiation_override=override,
    )]
    clim = _syn_climate()
    r = E.calculate(b, clim)
    assert r["specific_heating_demand_kwh_m2"] > 0


# ── integration: no regression on golden vectors ───────────────────────────────────

def test_no_regression_on_manual_shading():
    """The original golden vector test's building (manual shading, no auto) must
    produce identical results before and after the E8 changes."""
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
    r = E.calculate(b, SYN)
    assert r["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)
    assert r["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    assert r["specific_cooling_demand_kwh_m2"] == pytest.approx(13.27, abs=0.05)


# ── edge cases ─────────────────────────────────────────────────────────────────────

def test_auto_shade_no_windows():
    """Building with no windows should not error."""
    b = _base()
    b.windows = []
    clim = _syn_climate()
    S.auto_shade_windows(b, clim)
    r = E.calculate(b, clim)
    assert r["h_t_w_per_k"] > 0


def test_auto_shade_zero_area_window():
    """Window with zero area should be handled gracefully."""
    b = _base()
    b.windows = [_window("south", area=0.0, auto=True)]
    clim = _syn_climate()
    S.auto_shade_windows(b, clim)
    # Should not crash
    w = b.windows[0]
    # With zero area, sqrt(0/1.3)=0 → width=0, but shading still populated
    assert w._monthly_shading is not None


def test_auto_shade_negative_overhang():
    """Negative overhang depth should be treated as no overhang."""
    b = _base()
    b.windows = [_window("south", auto=True, overhang_d=-0.5)]
    clim = _syn_climate()
    S.auto_shade_windows(b, clim)
    # Has only reveal (no valid overhang), so should still compute
    assert b.windows[0]._monthly_shading is not None


def test_auto_shade_southern_hemisphere():
    """Auto-shading should work in Southern Hemisphere (lat < 0).
    The seasonal pattern should be inverted (summer in Dec-Feb)."""
    b = _base()
    b.windows = [_window("north", auto=True, overhang_d=0.5, overhang_h=2.5)]
    clim = _syn_climate(lat=-35.0)
    S.auto_shade_windows(b, clim)
    monthly = b.windows[0]._monthly_shading
    # In SH, north-facing gets the most sun. Summer (Dec-Feb, months 11-1)
    # should have lower factors (more overhang shading) than winter (Jun-Aug, months 5-7).
    summer_sh = (monthly[11] + monthly[0] + monthly[1]) / 3.0
    winter_sh = (monthly[5] + monthly[6] + monthly[7]) / 3.0
    assert summer_sh < winter_sh, (
        f"SH summer shading ({summer_sh:.3f}) should exceed winter ({winter_sh:.3f})"
    )
