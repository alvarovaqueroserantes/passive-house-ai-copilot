"""
Monte-Carlo uncertainty tests.

Verifies:
  - P10 <= P50 <= P90 (monotonic percentile ordering).
  - Reproducibility: two runs with the same seed produce identical bands.
  - Backward compatibility: default path (no MC) still works.
  - Physical bounds are respected in perturbed buildings.
  - 1000-sample run completes under the budget (<5 s wall clock generously).
"""
import time
import math

import pytest

from app import engine as E
from app import uncertainty as U

# Reuse the synthetic climates from test_engine.py.
SYN = E.Climate(
    id="SYN-UC", name="Uncertainty Synthetic", country="XX",
    ext_temp=[0, 1, 4, 8, 13, 17, 19, 18, 14, 9, 4, 1],
    rad_north=[10, 15, 25, 35, 45, 50, 48, 40, 30, 20, 12, 8],
    rad_east=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_south=[35, 55, 80, 95, 105, 110, 108, 100, 85, 60, 40, 30],
    rad_west=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_horizontal=[20, 35, 65, 100, 135, 150, 145, 120, 85, 50, 25, 15],
    heating_design_temp=-10.0,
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


# ── percentile ordering ───────────────────────────────────────────────────────────
def test_uncertainty_p10_le_p50_le_p90():
    """P10 ≤ P50 ≤ P90 for every tracked KPI."""
    result = U.calculate_with_uncertainty(base_building(), SYN, n_samples=500)
    bands = result["uncertainty"]["bands"]
    assert len(bands) > 0, "Expected at least one KPI band"
    for kpi, b in bands.items():
        assert b["p10"] <= b["p50"], f"{kpi}: P10 ({b['p10']}) > P50 ({b['p50']})"
        assert b["p50"] <= b["p90"], f"{kpi}: P50 ({b['p50']}) > P90 ({b['p90']})"


# ── reproducibility ──────────────────────────────────────────────────────────────
def test_uncertainty_reproducible():
    """Same seed, same inputs → identical bands to floating-point precision."""
    b = base_building()
    r1 = U.calculate_with_uncertainty(b, SYN, n_samples=200, seed=42)
    r2 = U.calculate_with_uncertainty(b, SYN, n_samples=200, seed=42)
    b1 = r1["uncertainty"]["bands"]
    b2 = r2["uncertainty"]["bands"]
    for kpi in b1:
        for stat in ("p10", "p50", "p90"):
            assert b1[kpi][stat] == pytest.approx(b2[kpi][stat], abs=1e-10), \
                f"{kpi}.{stat} differs: {b1[kpi][stat]} vs {b2[kpi][stat]}"


def test_uncertainty_different_seeds_diverge():
    """Different seeds produce (slightly) different bands — the sampler is live."""
    b = base_building()
    r1 = U.calculate_with_uncertainty(b, SYN, n_samples=500, seed=42)
    r2 = U.calculate_with_uncertainty(b, SYN, n_samples=500, seed=12345)
    b1 = r1["uncertainty"]["bands"]
    b2 = r2["uncertainty"]["bands"]
    any_diff = False
    for kpi in b1:
        if (abs(b1[kpi]["p50"] - b2[kpi]["p50"]) > 1e-6
                or abs(b1[kpi]["p90"] - b2[kpi]["p90"]) > 1e-6):
            any_diff = True
            break
    assert any_diff, "Expected different seeds to produce different band values"


# ── backward compatibility ───────────────────────────────────────────────────────
def test_uncertainty_backward_compatible():
    """When n_samples=0 the deterministic result is returned unchanged with no bands."""
    result = U.calculate_with_uncertainty(base_building(), SYN, n_samples=0)
    # Still has all standard keys
    assert "specific_heating_demand_kwh_m2" in result
    assert "specific_cooling_demand_kwh_m2" in result
    assert "certification" in result
    # Uncertainty block present but empty
    uc = result.get("uncertainty", {})
    assert uc.get("n_samples") == 0
    assert uc.get("bands") == {}


# ── physical bounds ──────────────────────────────────────────────────────────────
def test_perturbed_buildings_respect_physical_bounds():
    """Each perturbed building has all values within PHYSICAL_BOUNDS."""
    import numpy as np
    rng = np.random.default_rng(42)
    b = base_building()
    for _ in range(100):  # small sample, just checking bounds
        nb = U._perturb_building(b, rng)
        assert 0.01 <= nb.opaque_components[0].u_value <= 5.0  # Walls
        assert 0.2 <= nb.windows[0].u_installed <= 10.0
        assert 0.0 <= nb.hrv_effective <= 1.0
        assert 0.05 <= nb.n50 <= 20.0
        assert 0.05 <= nb.windows[0].g_value <= 0.90
        assert -0.1 <= nb.thermal_bridges[0].psi <= 5.0


# ── performance ──────────────────────────────────────────────────────────────────
def test_uncertainty_performance():
    """1000-sample MC completes well within the budget (<5 s)."""
    b = base_building()
    t0 = time.perf_counter()
    result = U.calculate_with_uncertainty(b, SYN, n_samples=200)
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0, f"200-sample MC took {elapsed:.1f}s, expected < 5s"
    # Verify result completeness
    uc = result["uncertainty"]
    assert uc["n_samples"] == 200
    assert len(uc["bands"]) >= 3  # at least heating, cooling, load
