"""Parity comparator: diff LibreOffice-recalculated PHPP ``Output_*`` values against
``engine.calculate()`` output.

This is the license-free "oracle" that compares the extraction brain's exact workbook
values (``exact_outputs``, keyed by the same KPI keys the Platform engine uses) with the
ISO 52016-1 monthly engine, but it is intentionally **not** a single ±0.1 % claim.

Honest tiered framing (docs/phpp-graph.md):
  (a) exact-value *self-consistency* (LibreOffice recalc vs. cached Excel) is ≤0.1 % and
      verified only on a sampled ~200 cells — that is the meaningful "±0.1 %";
  (b) engine-vs-workbook *fidelity* is a tiered band, not one number.  Tier 2 (monthly
      balance) is flagged against a ±15 % band; tier 3 (PER, overheating) is expected to
      diverge structurally and is reported without a hard band.

Never raises on a missing key — it skips gracefully and reports ``n_comparable``.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# ── Tier taxonomy (docs/phpp-graph.md) ──────────────────────────────────────
# tier 0 = identity/pass-through; tier 1 = closed-form; tier 2 = monthly balance;
# tier 3 = system/method-dependent (structural divergence expected).
TIER_LABELS: Dict[int, str] = {
    0: "identity",
    1: "closed-form",
    2: "monthly-balance",
    3: "system-dependent",
}

# Achievable bands (percent), per the tier table in docs/phpp-graph.md.
_MONTHLY_BAND_PCT = 15.0    # tier 2: ~5–15 %
_CLOSED_FORM_BAND_PCT = 5.0  # tier 1: ~1–3 % (tight; no exact_outputs KPI maps here)
_ZERO_GUARD = 1e-9          # treat workbook magnitudes below this as zero → skip

# KPI key → tier.  Mirrors the keys produced by _VALIDATION_OUTPUT_RANGES
# (phpp_importer.py:1923-1932).  Order is the stable comparison order.
_KPI_TIER: Dict[str, int] = {
    "specific_heating_demand_kwh_m2": 2,
    "heating_load_w_m2": 2,
    "specific_cooling_demand_kwh_m2": 2,
    "per_demand_kwh_m2a": 3,
    "per_primary_kwh_m2a": 3,
    "overheating_frequency_pct": 3,
    "n50": 0,
    "treated_floor_area": 0,
}

# Keys that live *nested* under engine output's ``primary_energy`` dict rather than at
# the top level (engine.py:1372-1383).  The child key name equals the KPI key.
_UNDER_PRIMARY_ENERGY = frozenset({"per_demand_kwh_m2a", "per_primary_kwh_m2a"})

# The mandatory two-provenance disclaimer.  Carries the "design-stage estimate — not a
# certification" discipline and the "verified on ~200 cells, not the whole workbook" caveat.
_NOTE = (
    "Exact-value self-consistency (LibreOffice recalc vs. cached Excel Output_* values) "
    "is ≤0.1% and verified only on a sampled ~200 cells (docs/phpp-graph.md). Engine-vs-"
    "workbook parity is a tiered design-stage estimate, not a certification — reproduce "
    "the 'design-stage estimate — not a certification' discipline. Tier-3 KPIs (PER, "
    "overheating) are system/method-dependent and expected to diverge structurally from "
    "certified PHPP outputs; tiers are never blended into a single figure."
)


def _as_float(value: Any) -> Optional[float]:
    """Coerce a workbook/engine value to float, or ``None`` if it cannot be compared."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _engine_value(kpi: str, engine_kpi: Dict[str, Any],
                  building_n50: Optional[float]) -> Any:
    """Resolve the engine-side value for a KPI key, handling nesting and input pass-through.

    - ``n50`` is an *input* (not in ``engine.calculate()`` output) → ``building_n50``.
    - PER keys are nested under ``primary_energy`` (engine.py:1372-1383).
    - Everything else (incl. ``treated_floor_area``) is a top-level engine key.
    """
    if kpi == "n50":
        return building_n50
    if kpi in _UNDER_PRIMARY_ENERGY:
        return (engine_kpi.get("primary_energy") or {}).get(kpi)
    return engine_kpi.get(kpi)


def _verdict(tier: int, error_pct: Optional[float]) -> str:
    """Per-tier verdict (docs/phpp-graph.md).

    tier 0 → "identity" (expect ~0 %); tier 1/2 → within/outside-band; tier 3 → no hard
    band, "structural-divergence-expected".  ``error_pct is None`` → "skip".
    """
    if error_pct is None:
        return "skip"
    if tier == 0:
        return "identity"
    if tier == 1:
        return "within-band" if abs(error_pct) <= _CLOSED_FORM_BAND_PCT else "outside-band"
    if tier == 2:
        return "within-band" if abs(error_pct) <= _MONTHLY_BAND_PCT else "outside-band"
    if tier == 3:
        return "structural-divergence-expected"
    return "skip"


def compare(exact_outputs: Dict[str, Any], engine_kpi: Dict[str, Any],
            building_n50: Optional[float] = None,
            method: str = "monthly") -> Dict[str, Any]:
    """Diff exact workbook ``Output_*`` values against ``engine.calculate()`` output.

    Parameters
    ----------
    exact_outputs:
        LibreOffice-recalculated ``Output_*`` values keyed by KPI key (see
        ``_VALIDATION_OUTPUT_RANGES``, phpp_importer.py:1923-1932).  Unknown or missing
        keys are ignored gracefully.
    engine_kpi:
        The dict returned by ``engine.calculate()`` (engine.py:1021-1064).
    building_n50:
        The building's airtightness (h⁻¹), an *input* the engine does not echo in its
        output.  When omitted, ``n50`` is skipped.
    method:
        Reserved for future hourly-vs-monthly band selection; currently unused.

    Returns
    -------
    dict with ``comparisons`` (per-KPI), ``overall_status``, ``n_comparable``, ``note``.
    ``error_pct = 100·(engine − workbook)/workbook``, guarded against ``workbook == 0``.
    """
    comparisons: List[Dict[str, Any]] = []
    n_comparable = 0

    for kpi, tier in _KPI_TIER.items():
        workbook_value = _as_float(exact_outputs.get(kpi))
        engine_value = _as_float(_engine_value(kpi, engine_kpi, building_n50))

        # Missing on either side → skip gracefully; never raise (docs/phpp-graph.md).
        if workbook_value is None or engine_value is None:
            comparisons.append({
                "kpi": kpi,
                "workbook_value": workbook_value,
                "engine_value": engine_value,
                "error_pct": None,
                "tier": tier,
                "tier_label": TIER_LABELS[tier],
                "verdict": "skip",
            })
            continue

        if abs(workbook_value) < _ZERO_GUARD:
            # Zero workbook reference → relative error undefined; report, do not fail.
            error_pct = None
            verdict = "skip"
        else:
            error_pct = 100.0 * (engine_value - workbook_value) / workbook_value
            verdict = _verdict(tier, error_pct)
            n_comparable += 1

        comparisons.append({
            "kpi": kpi,
            "workbook_value": workbook_value,
            "engine_value": engine_value,
            "error_pct": round(error_pct, 3) if error_pct is not None else None,
            "tier": tier,
            "tier_label": TIER_LABELS[tier],
            "verdict": verdict,
        })

    return {
        "comparisons": comparisons,
        "overall_status": "tiered-band",
        "n_comparable": n_comparable,
        "note": _NOTE,
    }
