"""
Monte-Carlo uncertainty propagation for the monthly-method energy engine.

ISO 52016-1 §7.2.1: input data uncertainty should be propagated to output KPIs so
design-stage estimates carry defensible confidence bands.  The engine is sub-millisecond
per call (optimize.py:4), so 1 000 samples complete in <1 s — real-time for an API.

Approach (ISO 13790 / CEN-CENELEC TR 15265 annex):
  - Each tolerance prior is a factor (fraction of nominal).
  - For each sample, perturb every input independently: value' = value × (1 + ε),
    ε ~ N(0, tol²), clamped to physical lower/upper bounds.
  - Run N times, rank KPIs, report P10 / P50 / P90.
  - Fixed seed (42) for reproducibility; thread-safe random via numpy Generator.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from . import engine

# ── tolerance priors (CEN-CENELEC TR 15265 / BODYE component-certificate bands) ────
# Each value is the coefficient of variation (CV = σ/μ) — 1σ relative uncertainty.
TOLERANCE_PRIORS: dict[str, float] = {
    "wall_u": 0.10,
    "roof_u": 0.10,
    "floor_u": 0.10,
    "window_u": 0.10,
    "window_g": 0.05,
    "n50": 0.15,
    "psi": 0.20,
    "hrv_effective": 0.05,
    "spec_heat_capacity": 0.15,
}

# Physical bounds for each parameter (lower, upper) — prevent unphysical values.
PHYSICAL_BOUNDS: dict[str, tuple[float, float]] = {
    "wall_u": (0.01, 5.0),
    "roof_u": (0.01, 5.0),
    "floor_u": (0.01, 5.0),
    "window_u": (0.2, 10.0),
    "window_g": (0.05, 0.90),
    "n50": (0.05, 20.0),
    "psi": (-0.1, 5.0),
    "hrv_effective": (0.0, 1.0),
    "spec_heat_capacity": (30.0, 500.0),
}

# Seed for reproducibility.
_SEED = 42

# KPIs for which we collect percentile bands.  Keys match the engine-return dict.
_UNCERTAINTY_KPIS = [
    "specific_heating_demand_kwh_m2",
    "specific_cooling_demand_kwh_m2",
    "heating_load_w_m2",
    "overheating_frequency_pct",
    "peil_demand_kwh_m2a",  # key used in the sweep list; mapped below
]


@dataclass
class UncertaintyBand:
    """Container for a single KPI's P10 / P50 / P90 triplet."""
    p10: float
    p50: float
    p90: float

    def to_dict(self) -> dict:
        return {"p10": round(self.p10, 4), "p50": round(self.p50, 4), "p90": round(self.p90, 4)}


@dataclass
class UncertaintyResult:
    """Aggregated uncertainty bands for all tracked KPIs, plus metadata."""
    bands: dict[str, UncertaintyBand] = field(default_factory=dict)
    n_samples: int = 0
    deterministic: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "n_samples": self.n_samples,
            "deterministic": self.deterministic,
            "bands": {k: v.to_dict() for k, v in self.bands.items()},
        }


# ── helpers for mapping perturbation keys to the engine-object graph ────────────

def _parse_opaque_key(key: str) -> Optional[str]:
    """Map a tolerance key to the opaque-component name it targets."""
    return {"wall_u": "Walls", "roof_u": "Roof", "floor_u": "Floor"}.get(key)


def _perturb_building(b: engine.Building, rng: np.random.Generator) -> engine.Building:
    """Return a deep copy of *b* with inputs independently perturbed by their tolerance priors.

    Each parameter value' = value × (1 + ε), ε ~ N(0, tol²), clamped to physical bounds.
    """
    # Deep-copy everything except the climate (which is unchanged).
    nb = copy.deepcopy(b)

    for key, tol in TOLERANCE_PRIORS.items():
        eps = rng.normal(0.0, tol)
        lo, hi = PHYSICAL_BOUNDS.get(key, (0.0, float("inf")))

        # ── opaque components (wall / roof / floor U-value) ──────────────────
        opaque_role = _parse_opaque_key(key)
        if opaque_role is not None:
            for c in nb.opaque_components:
                if c.name.lower() == opaque_role.lower():
                    c.u_value = max(lo, min(hi, c.u_value * (1.0 + eps)))
            continue

        # ── window fields ──────────────────────────────────────────────────────
        if key == "window_u":
            for w in nb.windows:
                w.u_installed = max(lo, min(hi, w.u_installed * (1.0 + eps)))
        elif key == "window_g":
            for w in nb.windows:
                w.g_value = max(lo, min(hi, w.g_value * (1.0 + eps)))
        elif key == "n50":
            nb.n50 = max(lo, min(hi, nb.n50 * (1.0 + eps)))
        elif key == "psi":
            for tb in nb.thermal_bridges:
                tb.psi = max(lo, min(hi, tb.psi * (1.0 + eps)))
        elif key == "hrv_effective":
            nb.hrv_effective = max(lo, min(hi, nb.hrv_effective * (1.0 + eps)))
        elif key == "spec_heat_capacity":
            nb.spec_heat_capacity = max(lo, min(hi, nb.spec_heat_capacity * (1.0 + eps)))

    return nb


def _extract_kpi(result: dict, kpi: str) -> float:
    """Extract a numeric KPI from the engine result dict."""
    if kpi == "peil_demand_kwh_m2a":
        return float(result.get("primary_energy", {}).get("per_demand_kwh_m2a", 0.0))
    return float(result.get(kpi, 0.0))


def calculate_with_uncertainty(
    building: engine.Building,
    climate: engine.Climate,
    n_samples: int = 1000,
    seed: int = _SEED,
) -> dict:
    """Run Monte-Carlo uncertainty propagation and return engine result with bands.

    Runs the deterministic engine once, then N perturbed samples with independently
    sampled input errors.  Aggregates every tracked KPI to P10 / P50 / P90 and
    appends the ``uncertainty`` block to the standard engine result.

    Reproducible via a fixed numpy seed.

    Returns the full engine result dict with an extra ``"uncertainty"`` key.
    """
    # ── deterministic baseline ─────────────────────────────────────────────────
    deterministic = engine.calculate(building, climate)

    if n_samples < 1:
        result = dict(deterministic)
        result["uncertainty"] = UncertaintyResult(
            bands={}, n_samples=0, deterministic={
                k: _extract_kpi(deterministic, k) for k in _UNCERTAINTY_KPIS
            },
        ).to_dict()
        return result

    # ── Monte-Carlo sweep ──────────────────────────────────────────────────────
    rng = np.random.default_rng(seed)
    # Collect raw values for each KPI across all samples.
    sweeps: dict[str, list[float]] = {k: [] for k in _UNCERTAINTY_KPIS}

    for _ in range(n_samples):
        nb = _perturb_building(building, rng)
        sample = engine.calculate(nb, climate)
        for k in _UNCERTAINTY_KPIS:
            sweeps[k].append(_extract_kpi(sample, k))

    # ── percentile aggregation ─────────────────────────────────────────────────
    bands: dict[str, UncertaintyBand] = {}
    for k, vals in sweeps.items():
        arr = np.array(vals)
        bands[k] = UncertaintyBand(
            p10=float(np.percentile(arr, 10)),
            p50=float(np.percentile(arr, 50)),
            p90=float(np.percentile(arr, 90)),
        )

    uc = UncertaintyResult(
        bands=bands,
        n_samples=n_samples,
        deterministic={k: _extract_kpi(deterministic, k) for k in _UNCERTAINTY_KPIS},
    )

    result = dict(deterministic)
    result["uncertainty"] = uc.to_dict()
    return result
