"""
Certification submission pack generator + PH certification pre-check.

Two related facilities live here:

1. **Pack generation** (S16-C1 / S16-C2): produce a .zip bundle with all documents a
   PH certifier needs to review a design — verification sheet, component schedule
   (with certified-product references), climate data, building summary, junction
   schedule, PER calculation, overheating assessment, full monthly engine output,
   component-certificate JSON, and an explicit design-stage disclaimer.

2. **Pre-check** (P1-T5): a per-criterion pass/fail evaluation with quantitative fix
   suggestions, used by the copilot tool layer. Evaluates every Passive House
   certification criterion against the current design, identifies the binding
   (worst) constraint, and proposes a ranked list of fix suggestions with estimated
   savings and costs.

Every document and every output carries the "design-stage estimate — not a PH
certification" notice. The certifier is the authority; this pack is raw material
for their review.

Thresholds follow BODYE Criteria v10c (Passive House Classic / Plus / Premium).

Citations:
- BODYE Building Certification: https://passivehouse.com/en/path/to/
- BODYE Criteria v10c (20/01/2023), ingested in this repo's corpus and citable per chunk:
  course_pdf:Passivhaus_Building_Certification_Criteria  (131 pp.)
- Passipedia — PH categories: https://passipedia.org/certification/passive_house_categories
- engine.py §2.12 (certification logic): ai-svc/app/engine.py:314-327, 343-355
"""
from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Optional

from . import data as _data
from . import engine as _engine

log = logging.getLogger("arx.certification_pack")

# ═══════════════════════════════════════════════════════════════════════════════════
# PH certification thresholds — BODYE Criteria v10c
# ═══════════════════════════════════════════════════════════════════════════════════

# Pre-check thresholds (class-dependent heating demand / PER / renewable generation).
# Heating demand thresholds vary by target class (engine.py:26-27, 33-37).
_HEATING_LIMITS: dict[str, float] = {
    "Classic": 15.0,
    "Low Energy": 30.0,
    "EnerPHit": 25.0,
}
# Other pre-check limits are class-independent (Classic base).
COOLING_LIMIT: float = 15.0           # kWh/(m²·a)
LOAD_LIMIT: float = 10.0              # W/m²
N50_LIMIT: float = 0.6                # /h at 50 Pa
OVERHEATING_LIMIT: float = 10.0       # % of year > 25 °C
PER_LIMITS: dict[str, float] = {
    "Classic": 60.0,                  # kWh/(m²·a)
    "Plus": 45.0,
    "Premium": 30.0,
}
RENEWABLE_GEN_LIMITS: dict[str, float] = {
    "Plus": 60.0,                     # kWh/(m²·a) of projected building footprint
    "Premium": 120.0,
}

# ── Pack-generation thresholds (BODYE Criteria v10c, new builds) ──────────────────────
HEATING_DEMAND_MAX = 15.0      # kWh/(m²·a)
HEATING_LOAD_MAX = 10.0        # W/m² (alternative criterion)
COOLING_DEMAND_MAX = 15.0      # kWh/(m²·a) — only where active cooling
N50_MAX = 0.6                  # /h at 50 Pa
OVERHEATING_MAX_PCT = 10.0     # % of year > 25 °C
PER_CLASSIC_MAX = 60.0         # kWh/(m²·a)
PER_PLUS_MAX = 45.0
PER_PREMIUM_MAX = 30.0
RENEWABLE_PLUS_MIN = 60.0      # kWh/(m²·a)
RENEWABLE_PREMIUM_MIN = 120.0

# Source reference for all criteria
CRITERIA_SOURCE = "BODYE Criteria v10c (Passive House Classic / Plus / Premium)"

# ── disclaimer — inserted into every output ────────────────────────────────────────
_DISCLAIMER = (
    "DESIGN-STAGE ESTIMATE — NOT A PASSIVE HOUSE CERTIFICATION. "
    "All results are produced by the platform's ISO 52016-1 monthly-method engine. "
    "They have not been validated to PHPP +/-0.1% parity. "
    "Formal Passive House certification requires review by a BODYE-approved certifier, "
    "on-site blower-door (n50) measurement, and MVHR commissioning."
)

# Markdown-facing variant for pack documents (bold, with the as-built n50 caveat).
_PACK_DISCLAIMER = (
    "**DESIGN-STAGE ESTIMATE — NOT A PASSIVE HOUSE CERTIFICATION.** "
    "All results are produced by the platform's ISO 52016-1 monthly-method engine. "
    "They have not been validated to PHPP ±0.1% parity. "
    "Formal Passive House certification requires review by a BODYE-approved certifier, "
    "on-site blower-door (n50) measurement, and MVHR commissioning. "
    "The design n50 is a target, not a measured value."
)

# ── P3.2: exact PHPP workbook values ─────────────────────────────────────────────
# Provenance tag applied to every exact LibreOffice-recalculated PHPP workbook value.
_EXACT_SOURCE_NOTE = "source: PHPP workbook (LibreOffice-recalculated)"

# Engine KPI key → (human label, unit) for rendering exact PHPP ``Output_*`` values.
_EXACT_OUTPUT_FIELDS: list[tuple[str, str, str]] = [
    ("specific_heating_demand_kwh_m2", "Specific heating demand", "kWh/(m²·a)"),
    ("heating_load_w_m2", "Peak heating load", "W/m²"),
    ("specific_cooling_demand_kwh_m2", "Specific cooling demand", "kWh/(m²·a)"),
    ("overheating_frequency_pct", "Overheating frequency", "%"),
    ("n50", "Airtightness n50", "/h"),
    ("per_demand_kwh_m2a", "PER demand", "kWh/(m²·a)"),
    ("per_primary_kwh_m2a", "Primary energy (PER)", "kWh/(m²·a)"),
    ("treated_floor_area", "Treated floor area", "m²"),
]


# ═══════════════════════════════════════════════════════════════════════════════════
# Fix suggestion catalogue (quantitative, design-stage estimates)
# ═══════════════════════════════════════════════════════════════════════════════════

# Each fix has an action label, estimated saving, cost estimate, and the criterion
# categories it targets. Based on typical single-family residential behaviour from
# the ISO 52016-1 monthly engine, validated against PHPP sensitivity sweeps.
_FIX_CATALOGUE: list[dict] = [
    {
        "action": "Add MVHR with 85% heat recovery",
        "targets": ["heating_demand"],
        "estimated_saving_value": 15.0,
        "estimated_saving_unit": "kWh/m²a",
        "cost_eur_per_m2": 40.0,
        "description": (
            "Install a certified Passive House MVHR unit (effective heat recovery >= 85%). "
            "Reduces ventilation losses by recovering heat from exhaust air."
        ),
    },
    {
        "action": "Improve wall U-value by 0.05 W/(m²·K)",
        "targets": ["heating_demand"],
        "estimated_saving_value": 3.0,
        "estimated_saving_unit": "kWh/m²a",
        "cost_eur_per_m2": 15.0,
        "description": (
            "Add 40-60 mm additional insulation to external walls. "
            "Typical material + labour cost for EWI or cavity fill."
        ),
    },
    {
        "action": "Upgrade windows Uw from 1.2 to 0.85 W/(m²·K)",
        "targets": ["heating_demand"],
        "estimated_saving_value": 8.0,
        "estimated_saving_unit": "kWh/m²a",
        "cost_eur_per_m2": 80.0,
        "description": (
            "Replace double glazing with PH-certified triple glazing (Uw <= 0.85, g >= 0.50). "
            "Includes frame upgrade to thermally-broken profiles."
        ),
    },
    {
        "action": "Reduce airtightness n50 from 0.6 to 0.3 /h",
        "targets": ["heating_demand", "n50"],
        "estimated_saving_value": 5.0,
        "estimated_saving_unit": "kWh/m²a",
        "cost_eur_per_m2": 10.0,
        "description": (
            "Upgrade airtightness layer: tapes, membranes, grommets. "
            "Target n50 <= 0.3 /h at the blower door (factory QA + site verification)."
        ),
    },
    {
        "action": "Add external shading on east/west windows",
        "targets": ["overheating"],
        "estimated_saving_value": 5.0,
        "estimated_saving_unit": "% overheating",
        "cost_eur_per_m2": 40.0,
        "description": (
            "Install external venetian blinds or roller shutters on east and west facades. "
            "Reduces peak solar gains in summer without blocking winter sun."
        ),
    },
    {
        "action": "Reduce glazing g-value from 0.60 to 0.50",
        "targets": ["overheating"],
        "estimated_saving_value": 3.0,
        "estimated_saving_unit": "% overheating",
        "cost_eur_per_m2": 20.0,
        "description": (
            "Specify selective low-g glazing (g ≈ 0.50) on east/west orientations. "
            "Trades winter passive gain for summer comfort — best on non-south facades."
        ),
    },
    {
        "action": "Add roof-mounted PV system (30 Wp/m² TFA)",
        "targets": ["per_demand", "renewable_gen"],
        "estimated_saving_value": 30.0,
        "estimated_saving_unit": "kWh/m²a PER",
        "cost_eur_per_m2": 50.0,
        "description": (
            "Install PV panels at ~30 Wp per m² of TFA. "
            "Generates ~30 kWh/(m²·a) of PER-credited renewable electricity."
        ),
    },
    {
        "action": "Upgrade heat pump SPF from 2.5 to 3.5",
        "targets": ["per_demand"],
        "estimated_saving_value": 10.0,
        "estimated_saving_unit": "kWh/m²a PER",
        "cost_eur_per_m2": 25.0,
        "description": (
            "Specify a higher-efficiency heat pump (ground-source or high-COP air-source). "
            "Reduces PER demand via lower final energy consumption."
        ),
    },
]


# ═══════════════════════════════════════════════════════════════════════════════════
# P1-T5: pre-check public API
# ═══════════════════════════════════════════════════════════════════════════════════


def certification_pre_check(
    building: dict,
    kpi_result: dict,
    target_class: str = "Classic",
) -> dict:
    """Run a per-criterion PH certification pre-check and return a structured gap analysis.

    Evaluates every Passive House certification criterion against the current design,
    identifies the binding (worst) constraint, and proposes a ranked list of quantitative
    fix suggestions with estimated savings and costs.

    Parameters
    ----------
    building : dict
        The frontend building dict. Must include at least ``n50``.  Optionally includes
        ``treated_floor_area`` for per-m² cost scaling.
    kpi_result : dict
        Output of ``engine.calculate()`` (the monthly-method KPI dict).  Must contain
        ``specific_heating_demand_kwh_m2``, ``specific_cooling_demand_kwh_m2``,
        ``heating_load_w_m2``, ``overheating_frequency_pct``, ``primary_energy``,
        and ``certification`` keys.
    target_class : str
        PH class to target: ``"Classic"`` (default), ``"Low Energy"``, ``"EnerPHit"``,
        ``"Plus"``, or ``"Premium"``.  Controls the heating-demand and PER thresholds.

    Returns
    -------
    dict
        - **per_criterion** (list[dict]): one entry per criterion with
          ``criterion``, ``value``, ``limit``, ``unit``, ``status`` ("pass"/"fail"),
          and ``gap`` (positive = exceedance, negative = margin).
        - **binding_constraint** (dict): the single worst criterion with ``criterion``
          and ``gap`` fields.
        - **fix_suggestions** (list[dict]): ranked fix suggestions, each with
          ``action``, ``estimated_saving``, ``cost_eur_per_m2``, ``targets``,
          and ``description``.
        - **overall_status** (str): ``"pass"`` if all criteria for *target_class* pass,
          else ``"fail"``.
        - **estimated_cost_to_pass** (float): sum of recommended fix costs [EUR/m² TFA]
          needed to close all gaps (greedy, ranked by cost-effectiveness per criterion).

    Notes
    -----
    - Design-stage estimate — NOT a Passive House certification.
    - The heating-demand-or-load alternative criterion is applied: PH Classic passes if
      SHD <= 15 kWh/(m²·a) **OR** peak load <= 10 W/m².  The gap reported is the
      smaller (easier-to-close) of the two.
    - PER and renewable-generation thresholds depend on *target_class*.
    - Fix suggestions are ranked by (number of failing targets hit, then
      cost-effectiveness) and deduplicated by primary target category.
    - The estimated_cost_to_pass uses a greedy algorithm and may over-count
      overlapping effects (simplified superposition).  Treat as indicative.
    """
    # ── Validate target_class ────────────────────────────────────────────────────
    valid_classes = {"Classic", "Low Energy", "EnerPHit", "Plus", "Premium"}
    if target_class not in valid_classes:
        log.warning(
            "certification_pre_check: unknown target_class '%s', falling back to Classic",
            target_class,
        )
        target_class = "Classic"

    # ── Extract values ──────────────────────────────────────────────────────────
    tfa = float(building.get("treated_floor_area", 100.0) or 100.0)
    n50 = float(building.get("n50", 0.6) or 0.6)
    shd = float(kpi_result.get("specific_heating_demand_kwh_m2", 999))
    scd = float(kpi_result.get("specific_cooling_demand_kwh_m2", 999))
    load = float(kpi_result.get("heating_load_w_m2", 999))
    overheating = float(kpi_result.get("overheating_frequency_pct", 0))
    per = kpi_result.get("primary_energy", {}) or {}
    per_demand = float(per.get("per_demand_kwh_m2a", 999))
    per_gen = float(per.get("per_generation_kwh_m2a", 0))
    cert = kpi_result.get("certification", {}) or {}

    # ── Resolve thresholds for the target class ──────────────────────────────────
    heating_limit = _HEATING_LIMITS.get(target_class, 15.0)
    per_limit = PER_LIMITS.get(target_class, 60.0)
    renewable_min: Optional[float] = RENEWABLE_GEN_LIMITS.get(target_class)

    # ── Per-criterion evaluation ─────────────────────────────────────────────────
    # Heating: the demand-or-load alternative (engine.py:314).
    # PH Classic criterion: SHD <= 15 OR load <= 10.  Both are evaluated;
    # the effective gap is the smaller exceedance (easier to close).
    heating_gap_shd = shd - heating_limit
    heating_gap_load = load - LOAD_LIMIT
    heating_ok = (shd <= heating_limit) or (load <= LOAD_LIMIT)
    heating_effective_gap = min(heating_gap_shd, heating_gap_load)

    cooling_gap = scd - COOLING_LIMIT
    cooling_ok = scd <= COOLING_LIMIT

    n50_gap = n50 - N50_LIMIT
    n50_ok = n50 <= N50_LIMIT

    overheating_gap = overheating - OVERHEATING_LIMIT
    overheating_ok = overheating <= OVERHEATING_LIMIT

    per_gap = per_demand - per_limit
    per_ok = per_demand <= per_limit

    # Build per-criterion list
    criteria: list[dict] = [
        {
            "criterion": "Heating Demand",
            "value": round(shd, 2),
            "limit": heating_limit,
            "unit": "kWh/m²a",
            "status": "pass" if heating_ok else "fail",
            "gap": round(heating_effective_gap, 2),
            "detail": (
                f"SHD {shd:.1f} vs ≤{heating_limit} kWh/(m²·a), "
                f"Load {load:.1f} vs ≤{LOAD_LIMIT} W/m² "
                f"(demand-or-load alternative criterion per BODYE)"
            ),
        },
        {
            "criterion": "Heating Load",
            "value": round(load, 2),
            "limit": LOAD_LIMIT,
            "unit": "W/m²",
            "status": "pass" if (load <= LOAD_LIMIT) else "fail",
            "gap": round(heating_gap_load, 2),
            "detail": (
                f"Peak heating load {load:.1f} W/m² vs ≤{LOAD_LIMIT} W/m² "
                f"(alternative criterion — PH Classic accepts demand OR load)"
            ),
        },
        {
            "criterion": "Cooling Demand",
            "value": round(scd, 2),
            "limit": COOLING_LIMIT,
            "unit": "kWh/m²a",
            "status": "pass" if cooling_ok else "fail",
            "gap": round(cooling_gap, 2),
            "detail": f"SCD {scd:.1f} vs ≤{COOLING_LIMIT} kWh/(m²·a)",
        },
        {
            "criterion": "Airtightness n50",
            "value": round(n50, 2),
            "limit": N50_LIMIT,
            "unit": "h⁻¹",
            "status": "pass" if n50_ok else "fail",
            "gap": round(n50_gap, 2),
            "detail": (
                f"Design target n50={n50:.2f} /h vs ≤{N50_LIMIT} /h. "
                "Requires as-built blower-door verification."
            ),
        },
        {
            "criterion": "Overheating Frequency",
            "value": round(overheating, 1),
            "limit": OVERHEATING_LIMIT,
            "unit": "%",
            "status": "pass" if overheating_ok else "fail",
            "gap": round(overheating_gap, 1),
            "detail": f"{overheating:.1f}% of year > 25 °C vs ≤{OVERHEATING_LIMIT}%",
        },
        {
            "criterion": "PER Demand",
            "value": round(per_demand, 1),
            "limit": per_limit,
            "unit": "kWh/m²a",
            "status": "pass" if per_ok else "fail",
            "gap": round(per_gap, 1),
            "detail": (
                f"PER demand {per_demand:.0f} vs ≤{per_limit} kWh/(m²·a) "
                f"({target_class} class)"
            ),
        },
    ]

    # Renewable generation — only required for Plus/Premium classes
    if renewable_min is not None:
        ren_gap = per_gen - renewable_min
        ren_ok = per_gen >= renewable_min
        criteria.append({
            "criterion": "Renewable Generation",
            "value": round(per_gen, 1),
            "limit": renewable_min,
            "unit": "kWh/m²a",
            "status": "pass" if ren_ok else "fail",
            "gap": round(ren_gap, 1),
            "detail": (
                f"PER generation {per_gen:.0f} vs ≥{renewable_min} kWh/(m²·a) "
                f"({target_class} class)"
            ),
        })

    # ── Binding constraint: the WORST criterion (largest positive gap) ────────────
    worst = max(criteria, key=lambda c: c["gap"])
    binding_constraint = {
        "criterion": worst["criterion"],
        "gap": worst["gap"],
        "value": worst["value"],
        "limit": worst["limit"],
        "unit": worst["unit"],
        "detail": worst["detail"],
    }

    # ── Fix suggestions: match failing criteria to catalogue entries ──────────────
    failing_criteria = [c for c in criteria if c["status"] == "fail"]
    fix_suggestions = _rank_fixes(failing_criteria)

    # ── Overall status ───────────────────────────────────────────────────────────
    overall_status = "pass" if not failing_criteria else "fail"

    # ── Estimated cost to pass (greedy, ranked) ──────────────────────────────────
    estimated_cost_to_pass = _estimate_cost_to_pass(
        failing_criteria, fix_suggestions, float(tfa)
    )

    return {
        "per_criterion": criteria,
        "binding_constraint": binding_constraint,
        "fix_suggestions": fix_suggestions,
        "overall_status": overall_status,
        "estimated_cost_to_pass": round(estimated_cost_to_pass, 0),
        "target_class": target_class,
        "heating_limit_kwh_m2a": heating_limit,
        "per_limit_kwh_m2a": per_limit,
        "renewable_generation_min_kwh_m2a": renewable_min,
        "criteria_source": CRITERIA_SOURCE,
        "note": _DISCLAIMER,
    }


# ═══════════════════════════════════════════════════════════════════════════════════
# Pre-check internal helpers
# ═══════════════════════════════════════════════════════════════════════════════════


def _rank_fixes(failing_criteria: list[dict]) -> list[dict]:
    """Rank fix suggestions by relevance to failing criteria and cost-effectiveness.

    Returns the top fixes, deduplicated by primary target category.
    """
    # Map criterion names to catalogue target categories
    criterion_to_target: dict[str, str] = {
        "Heating Demand": "heating_demand",
        "Heating Load": "heating_demand",
        "Cooling Demand": "heating_demand",  # addressed via envelope improvements
        "Airtightness n50": "n50",
        "Overheating Frequency": "overheating",
        "PER Demand": "per_demand",
        "Renewable Generation": "renewable_gen",
    }

    failing_targets: set[str] = set()
    for fc in failing_criteria:
        t = criterion_to_target.get(fc["criterion"], "")
        if t:
            failing_targets.add(t)

    if not failing_targets:
        return []

    # Score each fix: how many failing targets it hits, then cost-effectiveness
    scored: list[tuple[int, float, dict]] = []
    for fix in _FIX_CATALOGUE:
        hits = sum(1 for t in fix["targets"] if t in failing_targets)
        if hits == 0:
            continue
        cost_eff = fix["estimated_saving_value"] / max(fix["cost_eur_per_m2"], 0.01)
        scored.append((hits, cost_eff, fix))

    # Sort: most target hits first, then best cost-effectiveness
    scored.sort(key=lambda x: (-x[0], -x[1]))

    # Deduplicate: only one fix per primary target category
    seen_targets: set[str] = set()
    result: list[dict] = []
    for _, _, fix in scored:
        primary = fix["targets"][0]
        if primary not in seen_targets:
            seen_targets.add(primary)
            result.append({
                "action": fix["action"],
                "estimated_saving": (
                    f"{fix['estimated_saving_value']} {fix['estimated_saving_unit']}"
                ),
                "estimated_saving_value": fix["estimated_saving_value"],
                "estimated_saving_unit": fix["estimated_saving_unit"],
                "cost_eur_per_m2": fix["cost_eur_per_m2"],
                "targets": fix["targets"],
                "description": fix["description"],
                "cost_effectiveness": round(
                    fix["estimated_saving_value"] / max(fix["cost_eur_per_m2"], 0.01), 2
                ),
            })

    # Limit to top 8 suggestions
    return result[:8]


def _estimate_cost_to_pass(
    failing_criteria: list[dict],
    fix_suggestions: list[dict],
    tfa: float,
) -> float:
    """Estimate total cost [EUR] to close all gaps using ranked fixes.

    Uses a greedy algorithm: for each failing criterion, applies fixes until the gap
    is closed.  Costs are additive per fix that is applied.  Returns the total cost
    in EUR (tfa-scaled).
    """
    if not failing_criteria:
        return 0.0

    # Capture failing gaps: positive values = how much the criterion exceeds its limit
    criterion_needs: dict[str, float] = {}
    for fc in failing_criteria:
        if fc["gap"] > 0:
            criterion_needs[fc["criterion"]] = fc["gap"]

    if not criterion_needs:
        return 0.0

    total_cost_per_m2 = 0.0

    for fix in fix_suggestions:
        targets = fix.get("targets", [])
        saving = float(fix.get("estimated_saving_value", 0))
        fix_applied = False

        # ── Heating demand / load (demand-or-load alternative) ────────
        if "heating_demand" in targets:
            hd_gap = criterion_needs.get("Heating Demand", 0)
            hl_gap = criterion_needs.get("Heating Load", 0)
            effective_heating_gap = max(hd_gap, hl_gap)
            if effective_heating_gap > 0:
                criterion_needs["Heating Demand"] = max(0, hd_gap - saving)
                criterion_needs["Heating Load"] = max(0, hl_gap - saving)
                fix_applied = True

        # ── Airtightness ───────────────────────────────────────────────
        if "n50" in targets:
            n50_gap = criterion_needs.get("Airtightness n50", 0)
            if n50_gap > 0:
                # n50 gap is in /h units; the fix reduces heating by 5 kWh/m²a
                # but we also mark it as closing the n50 criterion
                criterion_needs["Airtightness n50"] = 0.0  # criterion closed
                fix_applied = True

        # ── Overheating ────────────────────────────────────────────────
        if "overheating" in targets:
            oh_gap = criterion_needs.get("Overheating Frequency", 0)
            if oh_gap > 0:
                criterion_needs["Overheating Frequency"] = max(0, oh_gap - saving)
                fix_applied = True

        # ── PER / renewable generation ─────────────────────────────────
        if "per_demand" in targets or "renewable_gen" in targets:
            per_gap = criterion_needs.get("PER Demand", 0)
            ren_gap = criterion_needs.get("Renewable Generation", 0)
            if per_gap > 0:
                criterion_needs["PER Demand"] = max(0, per_gap - saving)
                fix_applied = True
            if ren_gap > 0:
                # Generation gap is negative (gen is too low); adding PV helps
                criterion_needs["Renewable Generation"] = max(0, ren_gap - saving)
                fix_applied = True

        if fix_applied:
            total_cost_per_m2 += float(fix.get("cost_eur_per_m2", 0))

    return total_cost_per_m2 * tfa


# ═══════════════════════════════════════════════════════════════════════════════════
# S16-C1: document generators — each returns a Markdown string
# ═══════════════════════════════════════════════════════════════════════════════════


def _md_header(title: str) -> str:
    """Return a Markdown document header with title + disclaimer + timestamp."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"# {title}\n\n"
        f"> Generated {now} by Passive House Copilot platform\n\n"
        f"> {_PACK_DISCLAIMER}\n\n"
        "---\n\n"
    )


def _build_exact_outputs_section(exact_outputs: dict) -> str:
    """Render exact LibreOffice-recalculated PHPP workbook values, each with provenance.

    P3.2: these ``Output_*`` values are shown alongside the engine estimates in the
    criteria table above (and in ``08_engine_result.md``). They are design-stage raw
    material for the certifier — NOT certified PHPP results — and the pack disclaimer
    (preserved verbatim elsewhere) still governs them.
    """
    lines = [
        "## Exact PHPP Workbook Values",
        "",
        "LibreOffice-recalculated PHPP Verification-sheet ``Output_*`` values for the "
        "same design, shown alongside the engine estimates above. Each value is tagged "
        "with its provenance and is provided as design-stage raw material for the "
        "certifier — it is **not** a certified PHPP result.",
        "",
        "| KPI | Exact PHPP workbook value | Provenance |",
        "|---|---|---|",
    ]
    for key, label, unit in _EXACT_OUTPUT_FIELDS:
        if key not in exact_outputs:
            continue
        raw = exact_outputs[key]
        try:
            cell = f"{float(raw):g} {unit}"
        except (TypeError, ValueError):
            cell = str(raw)
        lines.append(f"| {label} | **{cell}** | {_EXACT_SOURCE_NOTE} |")
    lines.append("")
    return "\n".join(lines)


def _build_verification_sheet(
    result: dict, building: _engine.Building, climate_rec: Optional[dict] = None,
    exact_outputs: Optional[dict] = None,
) -> str:
    """01_verification.md — PHPP-style criteria table with pass/fail + margins."""
    c = result.get("certification", {})
    per = result.get("primary_energy", {})

    shd = result.get("specific_heating_demand_kwh_m2", 0)
    scd = result.get("specific_cooling_demand_kwh_m2", 0)
    load = result.get("heating_load_w_m2", 0)
    n50 = building.n50
    overheat = result.get("overheating_frequency_pct", 0)
    per_demand = per.get("per_demand_kwh_m2a", 0)
    per_gen = per.get("per_generation_kwh_m2a", 0)
    per_class = per.get("per_class", "—")

    def _row(label: str, value: str, limit: str, ok: Optional[bool], margin: str = "") -> str:
        if ok is True:
            mark = "PASS"
        elif ok is False:
            mark = "FAIL"
        else:
            mark = "INFO"
        return f"| {label} | {value} | {limit} | **{mark}** | {margin} |"

    lines = [
        _md_header("01 — Verification Sheet"),
        f"**Criteria source:** {CRITERIA_SOURCE}",
        "",
        "| Criterion | Result | PH Limit | Verdict | Margin / Note |",
        "|---|---|---|---|---|",
        # 1. Space heating demand
        _row(
            "Space heating demand",
            f"{shd:.1f} kWh/(m²·a)",
            f"≤ {HEATING_DEMAND_MAX}",
            c.get("heating_ok"),
            f"{shd - HEATING_DEMAND_MAX:+.1f} kWh/(m²·a)",
        ),
        # 2. Space cooling demand
        _row(
            "Space cooling demand",
            f"{scd:.1f} kWh/(m²·a)",
            f"≤ {COOLING_DEMAND_MAX}",
            c.get("cooling_ok"),
            f"{scd - COOLING_DEMAND_MAX:+.1f} kWh/(m²·a)",
        ),
        # 3. Heating load (alternative)
        _row(
            "Peak heating load",
            f"{load:.1f} W/m²",
            f"≤ {HEATING_LOAD_MAX} (alt.)",
            c.get("heating_ok"),
            f"{load - HEATING_LOAD_MAX:+.1f} W/m²",
        ),
        # 4. Airtightness
        _row(
            "Airtightness n50",
            f"{n50:.2f} /h (design target)",
            f"≤ {N50_MAX}",
            c.get("airtightness_ok"),
            f"{n50 - N50_MAX:+.2f} /h | **Requires as-built blower-door verification**",
        ),
        # 5. Overheating
        _row(
            "Summer overheating",
            f"{overheat:.1f} % of year > 25 °C",
            f"≤ {OVERHEATING_MAX_PCT} %",
            c.get("overheating_ok"),
            f"{overheat - OVERHEATING_MAX_PCT:+.1f} %",
        ),
        # 6. Primary Energy Renewable
        _row(
            "Primary energy (PER demand)",
            f"{per_demand:.0f} kWh/(m²·a)",
            f"Classic ≤ {PER_CLASSIC_MAX}",
            c.get("per_ok"),
            f"{per_demand - PER_CLASSIC_MAX:+.0f} kWh/(m²·a)",
        ),
        # 7. Renewable generation
        _row(
            "Renewable generation (PER)",
            f"{per_gen:.0f} kWh/(m²·a)",
            f"Plus ≥ {RENEWABLE_PLUS_MIN} / Premium ≥ {RENEWABLE_PREMIUM_MIN}",
            None,
            f"Target class: {per_class}",
        ),
        "",
        f"**Aggregate verdict:** {'PASSIVE HOUSE ' + per_class if c.get('passive_house') else 'DOES NOT MEET Passive House criteria'} (design-stage estimate)",
        "",
        f"**Demand-side criteria met:** {'Yes' if c.get('passive_house_demand_side') else 'No'}",
        f"**PER criteria met:** {'Yes' if c.get('per_ok') else 'No'}",
        "",
        f"**Binding constraint:** {_binding_constraint(result, building)}",
        "",
        f"**Engine note:** {c.get('note', '')}",
        "",
        "### Gap list",
        "",
    ]

    # gap list
    gaps = _gap_list(result, building)
    if gaps:
        for g in gaps:
            lines.append(f"- {g}")
    else:
        lines.append("- No gaps identified — all criteria pass at design stage.")

    # P3.2: render exact LibreOffice-recalculated PHPP workbook values (if provided)
    # alongside the engine estimates above. Each value is tagged with its provenance
    # and remains design-stage raw material — NOT a certified PHPP result. The pack
    # disclaimer (preserved verbatim below) still governs these values.
    if exact_outputs:
        lines.append("")
        lines.append(_build_exact_outputs_section(exact_outputs))

    lines.append("")
    lines.append("---")
    lines.append(f"_{_PACK_DISCLAIMER}_")

    return "\n".join(lines)


def _binding_constraint(result: dict, building: _engine.Building) -> str:
    """Identify the single criterion closest to its limit (the binding constraint)."""
    shd = result.get("specific_heating_demand_kwh_m2", 0)
    scd = result.get("specific_cooling_demand_kwh_m2", 0)
    load = result.get("heating_load_w_m2", 0)
    per = result.get("primary_energy", {})
    per_demand = per.get("per_demand_kwh_m2a", 0)
    c = result.get("certification", {})

    margins = []
    if not c.get("heating_ok"):
        margins.append((shd - HEATING_DEMAND_MAX, "Space heating demand"))
        margins.append((load - HEATING_LOAD_MAX, "Peak heating load"))
    else:
        margins.append((shd - HEATING_DEMAND_MAX, "Space heating demand (passing)"))

    if not c.get("cooling_ok"):
        margins.append((scd - COOLING_DEMAND_MAX, "Space cooling demand"))
    else:
        margins.append((scd - COOLING_DEMAND_MAX, "Space cooling demand (passing)"))

    if not c.get("airtightness_ok"):
        margins.append((building.n50 - N50_MAX, "Airtightness n50"))
    else:
        margins.append((building.n50 - N50_MAX, "Airtightness n50 (passing)"))

    if not c.get("overheating_ok"):
        margins.append((result.get("overheating_frequency_pct", 0) - OVERHEATING_MAX_PCT, "Overheating"))
    else:
        margins.append((result.get("overheating_frequency_pct", 0) - OVERHEATING_MAX_PCT, "Overheating (passing)"))

    if not c.get("per_ok"):
        margins.append((per_demand - PER_CLASSIC_MAX, "PER demand"))
    else:
        margins.append((per_demand - PER_CLASSIC_MAX, "PER demand (passing)"))

    # Find the worst margin (most positive = most over limit, or least negative = closest)
    worst = max(margins, key=lambda x: x[0])
    return f"{worst[1]} at {worst[0]:+.1f} vs limit"


def _gap_list(result: dict, building: _engine.Building) -> list[str]:
    """Quantitative gap list for optimization-ml agent: what must improve and by how much."""
    gaps = []
    c = result.get("certification", {})
    per = result.get("primary_energy", {})
    shd = result.get("specific_heating_demand_kwh_m2", 0)
    scd = result.get("specific_cooling_demand_kwh_m2", 0)
    load = result.get("heating_load_w_m2", 0)
    overheat = result.get("overheating_frequency_pct", 0)
    per_demand = per.get("per_demand_kwh_m2a", 0)
    per_gen = per.get("per_generation_kwh_m2a", 0)

    if not c.get("heating_ok"):
        gap_shd = shd - HEATING_DEMAND_MAX
        gap_load = load - HEATING_LOAD_MAX
        if gap_shd > 0:
            gaps.append(
                f"**Space heating demand: {shd:.1f} kWh/(m²·a) — exceeds {HEATING_DEMAND_MAX} limit "
                f"by {gap_shd:+.1f} kWh/(m²·a).** Target: reduce SHD by at least "
                f"{gap_shd:.1f} kWh/(m²·a). Levers: lower wall/roof/floor U-values, "
                f"increase MVHR effectiveness, reduce n50, add south glazing, "
                f"eliminate thermal bridges."
            )
        if gap_load > 0:
            gaps.append(
                f"**Peak heating load: {load:.1f} W/m² — exceeds {HEATING_LOAD_MAX} W/m² limit "
                f"by {gap_load:+.1f} W/m².** Target: reduce load by at least "
                f"{gap_load:.1f} W/m². Levers: reduce envelope U-values, "
                f"increase thermal mass, reduce window area on cold facades."
            )
    if not c.get("cooling_ok"):
        gap_scd = scd - COOLING_DEMAND_MAX
        gaps.append(
            f"**Space cooling demand: {scd:.1f} kWh/(m²·a) — exceeds {COOLING_DEMAND_MAX} limit "
            f"by {gap_scd:+.1f} kWh/(m²·a).** Target: reduce SCD by at least "
            f"{gap_scd:.1f} kWh/(m²·a). Levers: add external shading, reduce glazing g-value, "
            f"reduce east/west glazing, use light/reflective roof."
        )
    if not c.get("airtightness_ok"):
        gaps.append(
            f"**Airtightness n50: {building.n50:.2f} /h — exceeds {N50_MAX} limit "
            f"by {building.n50 - N50_MAX:+.2f} /h.** Target: reduce n50 to ≤ {N50_MAX}. "
            f"Levers: specify certified airtightness system, detail junctions, "
            f"plan factory + site QA."
        )
    if not c.get("overheating_ok"):
        gap_oh = overheat - OVERHEATING_MAX_PCT
        gaps.append(
            f"**Overheating: {overheat:.1f}% of year > 25 °C — exceeds {OVERHEATING_MAX_PCT}% limit "
            f"by {gap_oh:+.1f}%.** Target: reduce overheating by at least "
            f"{gap_oh:.1f}%. Levers: add external movable shading (shading_factor), "
            f"increase thermal mass (spec_heat_capacity), boost night ventilation "
            f"(vent_design_ach), reduce west/east glazing, use light/green roof "
            f"(lower absorptivity)."
        )
    if not c.get("per_ok"):
        gap_per = per_demand - PER_CLASSIC_MAX
        gaps.append(
            f"**PER demand: {per_demand:.0f} kWh/(m²·a) — exceeds {PER_CLASSIC_MAX} limit "
            f"by {gap_per:+.0f} kWh/(m²·a).** Target: reduce PER demand by at least "
            f"{gap_per:.0f} kWh/(m²·a). Levers: higher-efficiency heat pump (SPF), "
            f"reduce heating demand (see above), add PV generation "
            f"(current: {per_gen:.0f} kWh/(m²·a))."
        )

    return gaps


def _build_component_schedule(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """02_components.md — all opaque, window, thermal bridge components with specs."""
    lines = [
        _md_header("02 — Component Schedule"),
        f"**Treated floor area:** {building.treated_floor_area:.1f} m²",
        f"**Net volume:** {building.air_volume():.1f} m³",
        f"**Clear height:** {building.clear_height:.2f} m",
        "",
    ]

    # ── Opaque components ──
    if building.opaque_components:
        lines.append("## Opaque Components")
        lines.append("")
        lines.append("| # | Name | Area [m²] | U-value [W/(m²·K)] | Boundary | Orientation | Absorptivity | H_T contribution [W/K] |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for i, o in enumerate(building.opaque_components, 1):
            fx = _engine._effective_reduction(building, o)
            ht_contrib = o.area * o.u_value * fx
            orient = o.orientation or "—"
            lines.append(
                f"| {i} | {o.name} | {o.area:.1f} | {o.u_value:.3f} | {o.boundary} "
                f"| {orient} | {o.absorptivity:.2f} | {ht_contrib:.2f} |"
            )
        lines.append("")

    # ── Windows ──
    if building.windows:
        lines.append("## Windows")
        lines.append("")
        lines.append("| # | Name | Area [m²] | U_installed [W/(m²·K)] | g-value | Frame fraction | Orientation | Shading factor | H_T contribution [W/K] |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for i, w in enumerate(building.windows, 1):
            ht_contrib = w.area * w.u_installed * (w.reduction_factor if w.reduction_factor is not None else 1.0)
            lines.append(
                f"| {i} | {w.name} | {w.area:.1f} | {w.u_installed:.3f} | {w.g_value:.2f} "
                f"| {w.frame_fraction:.2f} | {w.orientation} | {w.shading_factor:.2f} "
                f"| {ht_contrib:.2f} |"
            )
        lines.append("")

    # ── Thermal bridges (linear) ──
    if building.thermal_bridges:
        lines.append("## Linear Thermal Bridges (psi)")
        lines.append("")
        lines.append("| # | Name | psi [W/(m·K)] | Length [m] | Reduction factor | psi·L [W/K] |")
        lines.append("|---|---|---|---|---|---|")
        for i, t in enumerate(building.thermal_bridges, 1):
            fx = t.reduction_factor if t.reduction_factor is not None else 1.0
            lines.append(
                f"| {i} | {t.name} | {t.psi:.4f} | {t.length:.1f} "
                f"| {fx:.2f} | {t.psi * t.length * fx:.4f} |"
            )
        lines.append("")

    # ── Point thermal bridges (chi) ──
    if building.point_thermal_bridges:
        lines.append("## Point Thermal Bridges (chi)")
        lines.append("")
        lines.append("| # | Description | chi [W/K] | Count | chi·n [W/K] |")
        lines.append("|---|---|---|---|---|")
        for i, p in enumerate(building.point_thermal_bridges, 1):
            lines.append(
                f"| {i} | {p.description or 'Point bridge ' + str(i)} | {p.chi:.4f} "
                f"| {p.count} | {p.chi * p.count:.4f} |"
            )
        lines.append("")

    # ── Totals ──
    ht = result.get("h_t_w_per_k", 0)
    lines.append(f"**Total H_T (transmission):** {ht:.3f} W/K")
    lines.append(f"**Mean envelope U-value:** {result.get('mean_envelope_u', 0):.4f} W/(m²·K)")
    lines.append("")
    lines.append("---")
    lines.append(f"_{_PACK_DISCLAIMER}_")
    return "\n".join(lines)


def _build_climate_data(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """03_climate.md — station name, source, HDD20, CDD20, lat/lon, monthly data."""
    clim_info = result.get("climate", {}) or {}
    lines = [
        _md_header("03 — Climate Data"),
        f"**Station name:** {clim_info.get('name', 'Unknown')}",
        f"**Station ID:** {clim_info.get('id', 'Unknown')}",
        f"**Country:** {clim_info.get('country', 'Unknown')}",
        f"**Source:** {clim_info.get('source', 'BODYE certified dataset')}",
    ]

    # HDD20 / CDD20 from monthly data
    monthly = result.get("monthly", [])
    hdd20 = 0.0
    cdd20 = 0.0
    lat = climate_rec.get("lat", 50.0) if climate_rec else 50.0
    lon = climate_rec.get("lon", 0.0) if climate_rec else 0.0
    altitude = climate_rec.get("altitude_m") if climate_rec else None

    lines.append(f"**Latitude:** {lat:.4f} °N")
    lines.append(f"**Longitude:** {lon:.4f} °E")
    if altitude is not None:
        lines.append(f"**Altitude:** {altitude:.1f} m")
    lines.append("")

    # Compute HDD20/CDD20 from monthly data if we have it
    try:
        from . import engine as _eng
        for m_idx in range(12):
            if climate_rec:
                t_ext = float(climate_rec["monthly"][f"Text_{_eng.MONTHS[m_idx]}"])
                days = _eng.DAYS[m_idx]
                if t_ext < 20:
                    hdd20 += (20.0 - t_ext) * days
                if t_ext > 20:
                    cdd20 += (t_ext - 20.0) * days
    except (KeyError, TypeError, IndexError):
        pass  # fallback: use rough estimate

    lines.append(f"**Heating degree days (HDD20):** {hdd20:.0f} K·d")
    lines.append(f"**Cooling degree days (CDD20):** {cdd20:.0f} K·d")
    lines.append("")

    # Monthly temperature table
    if monthly:
        lines.append("## Monthly Climate Summary")
        lines.append("")
        lines.append("| Month | Ext Temp [°C] | Solar N [kWh/m²] | Solar S [kWh/m²] | Solar E [kWh/m²] | Solar W [kWh/m²] | Solar Hor [kWh/m²] |")
        lines.append("|---|---|---|---|---|---|---|")
        try:
            for m_idx in range(12):
                if climate_rec:
                    m = climate_rec["monthly"]
                    mon = _engine.MONTHS[m_idx]
                    t = m.get(f"Text_{mon}", "—")
                    rn = m.get(f"radN_{mon}", "—")
                    rs = m.get(f"radS_{mon}", "—")
                    re = m.get(f"radE_{mon}", "—")
                    rw = m.get(f"radW_{mon}", "—")
                    rh = m.get(f"radHoriz_{mon}", "—")
                    lines.append(
                        f"| {mon} | {t} | {rn} | {rs} | {re} | {rw} | {rh} |"
                    )
        except (KeyError, TypeError, IndexError):
            lines.append("| — | Climate data not available in monthly breakdown |")
        lines.append("")

    lines.append("---")
    lines.append(f"_{_PACK_DISCLAIMER}_")
    return "\n".join(lines)


def _build_building_summary(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None,
    construction_type: str = "", module_count: Optional[int] = None
) -> str:
    """04_building.md — TFA, volume, construction type, module count, systems."""
    tfa = building.treated_floor_area
    vol = building.air_volume()
    ht = result.get("h_t_w_per_k", 0)
    hv = result.get("h_v_w_per_k", 0)
    tau = result.get("time_constant_h", 0)

    lines = [
        _md_header("04 — Building Summary"),
        f"**Treated floor area (TFA):** {tfa:.1f} m²",
        f"**Net air volume:** {vol:.1f} m³",
        f"**Clear height:** {building.clear_height:.2f} m",
        f"**Floor width:** {building.floor_width or 'auto (sqrt)'}  "
        f"**Floor depth:** {building.floor_depth or 'auto (sqrt)'}",
    ]
    if construction_type:
        lines.append(f"**Construction type:** {construction_type}")
    if module_count is not None:
        lines.append(f"**Module count:** {module_count}")

    lines += [
        "",
        "## Systems",
        f"**Indoor temperature (heating):** {building.indoor_temp_heating:.1f} °C",
        f"**Indoor temperature (cooling):** {building.indoor_temp_cooling:.1f} °C",
        f"**Internal gains:** {building.internal_gains:.1f} W/m²",
        f"**Specific heat capacity:** {building.spec_heat_capacity:.0f} Wh/(m²·K)",
        f"**Moisture buffer mass:** {building.moisture_buffer_mass_kg_per_m2:.1f} kg_da/m²",
        "",
        "### Ventilation",
        f"**n50 (design target):** {building.n50:.2f} /h",
        f"**Infiltration efficiency e:** {building.infiltration_e:.2f}",
        f"**Design ventilation ACH:** {building.vent_design_ach:.2f} /h",
        f"**MVHR effective recovery:** {building.hrv_effective:.2f}",
        "",
        "### Heat loss coefficients",
        f"**H_T (transmission):** {ht:.3f} W/K",
        f"**H_V (ventilation):** {hv:.3f} W/K",
        f"**H (total):** {ht + hv:.3f} W/K",
        f"**Time constant tau:** {tau:.1f} h",
        "",
        "### PER Systems",
        f"**DHW demand:** {building.dhw_demand:.1f} kWh/(m²·a)",
        f"**Household electricity:** {building.household_electricity:.1f} kWh/(m²·a)",
        f"**Heating SPF:** {building.heating_spf:.1f}",
        f"**DHW SPF:** {building.dhw_spf:.1f}",
        f"**PV generation:** {building.pv_generation:.1f} kWh/(m²·a)",
        "",
        "---",
        f"_{_PACK_DISCLAIMER}_",
    ]
    return "\n".join(lines)


def _build_junction_schedule(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """05_junctions.md — psi/chi values from the catalog with source citations."""
    lines = [
        _md_header("05 — Junction Schedule"),
        "Junction thermal transmittances (psi/chi) with source citations. "
        "Where values are sourced from BODYE-certified connection products, "
        "the certificate reference is included. Where values are design-stage estimates "
        "(marked as such), they require FEM/THERM verification or substitution with a "
        "certified product before certification submission.",
        "",
    ]

    if building.thermal_bridges:
        lines.append("## Linear Thermal Bridges (psi)")
        lines.append("")
        lines.append("| Name | psi [W/(m·K)] | Length [m] | psi·L [W/K] | Source |")
        lines.append("|---|---|---|---|---|")
        for t in building.thermal_bridges:
            fx = t.reduction_factor if t.reduction_factor is not None else 1.0
            source = "Design-stage estimate — requires certified product or FEM verification"
            # Try to match against known certified products
            lines.append(
                f"| {t.name} | {t.psi:.4f} | {t.length:.1f} | {t.psi * t.length * fx:.4f} | {source} |"
            )
        lines.append("")
    else:
        lines.append("**No linear thermal bridges defined.**")
        lines.append("")

    if building.point_thermal_bridges:
        lines.append("## Point Thermal Bridges (chi)")
        lines.append("")
        lines.append("| Description | chi [W/K] | Count | chi·n [W/K] | Source |")
        lines.append("|---|---|---|---|---|")
        for p in building.point_thermal_bridges:
            source = "Design-stage estimate — requires certified product or FEM verification"
            lines.append(
                f"| {p.description or 'Unnamed'} | {p.chi:.4f} | {p.count} | {p.chi * p.count:.4f} | {source} |"
            )
        lines.append("")
    else:
        lines.append("**No point thermal bridges defined.**")
        lines.append("")

    lines.append(f"**BODYE target for thermal-bridge-free connections:** psi ≤ 0.01 W/(m·K)")
    lines.append(f"**Source:** BODYE Component Certification — {CRITERIA_SOURCE}")
    lines.append("")
    lines.append("---")
    lines.append(f"_{_PACK_DISCLAIMER}_")
    return "\n".join(lines)


def _build_per_calculation(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """06_per.md — DHW, household electricity, heating SPF, DHW SPF, PV, PER decomposition."""
    per = result.get("primary_energy", {})
    shd = result.get("specific_heating_demand_kwh_m2", 0)
    scd = result.get("specific_cooling_demand_kwh_m2", 0)

    heat_final = per.get("heating_final_kwh_m2a", 0)
    dhw_final = per.get("dhw_final_kwh_m2a", 0)
    household = per.get("household_kwh_m2a", 0)
    per_demand = per.get("per_demand_kwh_m2a", 0)
    per_gen = per.get("per_generation_kwh_m2a", 0)
    per_class = per.get("per_class", "—")

    lines = [
        _md_header("06 — PER Calculation"),
        "",
        "The Primary Energy Renewable (PER) methodology weights each energy carrier by "
        "the renewable generation required to meet its load over an annual cycle.",
        f"**Source:** {CRITERIA_SOURCE} | Platform engine uses a transparent simplified model.",
        "",
        "## Design System Parameters",
        f"**Heating SPF:** {building.heating_spf:.1f}",
        f"**DHW SPF:** {building.dhw_spf:.1f}",
        f"**DHW demand (useful):** {building.dhw_demand:.1f} kWh/(m²·a)",
        f"**Household electricity:** {building.household_electricity:.1f} kWh/(m²·a)",
        f"**PV generation:** {building.pv_generation:.1f} kWh/(m²·a)",
        "",
        "## Energy Balance",
        "",
        "| End Use | Useful / Final [kWh/(m²·a)] | PER Factor | PER Contribution [kWh/(m²·a)] |",
        "|---|---|---|---|",
        f"| Space heating | {shd:.1f} → {heat_final:.1f} (final) | {_engine.PER_FACTOR_HEATING:.1f} | {heat_final * _engine.PER_FACTOR_HEATING:.1f} |",
        f"| DHW | {building.dhw_demand:.1f} → {dhw_final:.1f} (final) | {_engine.PER_FACTOR_DHW:.1f} | {dhw_final * _engine.PER_FACTOR_DHW:.1f} |",
        f"| Household + Cooling | {household:.1f} + {scd / 2.5 if building.heating_spf > 0 else scd:.1f} | {_engine.PER_FACTOR_HOUSEHOLD:.1f} | {(household + (scd / 2.5 if building.heating_spf > 0 else scd)) * _engine.PER_FACTOR_HOUSEHOLD:.1f} |",
        "",
        f"**Total PER demand:** {per_demand:.1f} kWh/(m²·a)",
        f"**PER generation (PV):** {per_gen:.1f} kWh/(m²·a)",
        f"**PER class:** {per_class}",
        "",
        "## Class thresholds (BODYE Criteria v10c)",
        "",
        "| Class | Max PER demand [kWh/(m²·a)] | Min renewable generation [kWh/(m²·a)] |",
        "|---|---|---|",
        f"| Classic | ≤ {PER_CLASSIC_MAX} | — |",
        f"| Plus | ≤ {PER_PLUS_MAX} | ≥ {RENEWABLE_PLUS_MIN} |",
        f"| Premium | ≤ {PER_PREMIUM_MAX} | ≥ {RENEWABLE_PREMIUM_MIN} |",
        "",
        "---",
        f"_{_PACK_DISCLAIMER}_",
    ]
    return "\n".join(lines)


def _build_overheating_assessment(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """07_overheating.md — frequency, peak temperatures, shading strategy."""
    overheat = result.get("overheating_frequency_pct", 0)
    c = result.get("certification", {})

    lines = [
        _md_header("07 — Overheating Assessment"),
        "",
        f"**Overheating frequency:** {overheat:.1f} % of year above 25 °C",
        f"**PH limit:** ≤ {OVERHEATING_MAX_PCT} %",
        f"**Verdict:** {'PASS' if c.get('overheating_ok') else 'FAIL'} (design-stage estimate)",
        "",
        "## Shading Strategy",
    ]

    # Describe shading per window
    if building.windows:
        lines.append("")
        lines.append("| Window | Orientation | Overhang | Reveal | Horizon | Movable (shading_factor) |")
        lines.append("|---|---|---|---|---|---|")
        for w in building.windows:
            lines.append(
                f"| {w.name} | {w.orientation} "
                f"| {w.shading_overhang:.2f} | {w.shading_reveal:.2f} "
                f"| {w.shading_horizon:.2f} | {w.shading_factor:.2f} |"
            )
        lines.append("")

    # Roof colour / absorptivity
    roof_absorptivities = [o.absorptivity for o in building.opaque_components
                           if o.orientation == "horizontal" or o.name.lower() == "roof"]
    if roof_absorptivities:
        avg_abs = sum(roof_absorptivities) / len(roof_absorptivities)
        roof_type = "dark" if avg_abs > 0.7 else ("light" if avg_abs < 0.4 else "medium")
        lines.append(f"**Roof absorptivity:** {avg_abs:.2f} ({roof_type} roof)")
    lines.append("")

    # Thermal mass and night ventilation
    lines.append("## Passive Cooling Measures")
    lines.append(f"**Thermal mass (spec_heat_capacity):** {building.spec_heat_capacity:.0f} Wh/(m²·K) "
                 f"({'heavy' if building.spec_heat_capacity > 132 else 'medium' if building.spec_heat_capacity > 84 else 'light'})")
    lines.append(f"**Night ventilation (vent_design_ach):** {building.vent_design_ach:.2f} /h")
    lines.append(f"**MVHR recovery effectiveness:** {building.hrv_effective:.2f}")
    lines.append("")

    if overheat > OVERHEATING_MAX_PCT:
        lines.append("## Overheating Mitigation Required")
        gap = overheat - OVERHEATING_MAX_PCT
        lines.append(f"- Gap: **{gap:.1f}%** above the {OVERHEATING_MAX_PCT}% limit")
        lines.append("- Recommended levers:")
        lines.append("  1. Add external movable shading (lower shading_factor to 0.3–0.5)")
        lines.append("  2. Increase thermal mass (spec_heat_capacity ≥ 120–200)")
        lines.append("  3. Boost night ventilation (vent_design_ach ≥ 0.6–1.0)")
        lines.append("  4. Reduce west/east glazing area or g-value")
        lines.append("  5. Use a light/reflective roof (absorptivity ≤ 0.4)")
    else:
        lines.append("## Overheating Status")
        lines.append(f"The design is within the {OVERHEATING_MAX_PCT}% overheating threshold "
                     f"at design stage. Passive cooling measures appear adequate.")
        if overheat > 5.0:
            lines.append("Note: margin is moderate — monitor during detailed design.")

    lines.append("")
    lines.append("---")
    lines.append(f"_{_PACK_DISCLAIMER}_")
    return "\n".join(lines)


def _build_engine_result(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """08_engine_result.md — full monthly KPI output in JSON."""
    lines = [
        _md_header("08 — Engine Result (Full Monthly KPI Output)"),
        "",
        "```json",
        json.dumps(result.get("monthly", []), indent=2, default=str),
        "```",
        "",
        "## Annual KPIs",
        "",
        "```json",
        json.dumps({
            "treated_floor_area": result.get("treated_floor_area"),
            "specific_heating_demand_kwh_m2": result.get("specific_heating_demand_kwh_m2"),
            "specific_cooling_demand_kwh_m2": result.get("specific_cooling_demand_kwh_m2"),
            "heating_load_w_m2": result.get("heating_load_w_m2"),
            "overheating_frequency_pct": result.get("overheating_frequency_pct"),
            "h_t_w_per_k": result.get("h_t_w_per_k"),
            "h_v_w_per_k": result.get("h_v_w_per_k"),
            "time_constant_h": result.get("time_constant_h"),
            "mean_envelope_u": result.get("mean_envelope_u"),
            "primary_energy": result.get("primary_energy"),
            "certification": result.get("certification"),
        }, indent=2, default=str),
        "```",
        "",
        "---",
        f"_{_PACK_DISCLAIMER}_",
    ]
    return "\n".join(lines)


def _build_disclaimer_doc(
    building: _engine.Building, result: dict, climate_rec: Optional[dict] = None
) -> str:
    """09_disclaimer.md — standalone disclaimer document."""
    lines = [
        _md_header("09 — Disclaimer & Limitations"),
        "",
        "## Design-Stage Estimate",
        "",
        "This certification pack is a **design-stage estimate** produced by the Passive House Copilot platform "
        "using an ISO 52016-1 monthly-method building energy model. It is **NOT a Passive House "
        "certification** and must not be represented as such.",
        "",
        "## What This Pack Is",
        "",
        "- Raw material for a BODYE-approved certifier to review",
        "- A quantitative starting point for detailed design",
        "- A gap analysis identifying what must improve to meet PH criteria",
        "",
        "## What This Pack Is NOT",
        "",
        "- A Passive House certification (only BODYE can issue those)",
        "- A replacement for PHPP or a certified PHPP run",
        "- Validated to PHPP ±0.1% parity",
        "- A guarantee that the design, as built, will pass the blower-door test",
        "",
        "## Key Limitations",
        "",
        "| Limitation | Impact |",
        "|---|---|",
        "| **Single-zone model** | No inter-zone coupling, no buffer-space dynamics |",
        "| **Monthly time step** | Cannot resolve hourly dynamics (except overheating) |",
        "| **Simplified PER** | Transparent 4-factor model, not load-matched PER |",
        "| **Square-footprint ground** | ISO 13370 with P = 4·√A (unless floor dims given) |",
        "| **Shading is user-input** | Not derived from massing/geometry (unless auto-shading active) |",
        "| **No latent cooling** | Humid-climate cooling energy under-counted |",
        "| **n50 is a design target** | Not a measured blower-door result |",
        "| **Design-stage PER classification** | Not certified PHPP PER |",
        "",
        "## Required for Certification",
        "",
        "1. Review by a BODYE-approved building certifier",
        "2. On-site blower-door test (pressurisation + depressurisation) confirming n50 ≤ 0.6 /h",
        "3. MVHR commissioning report (balanced flows, SFP verification)",
        "4. As-built confirmation of all U-values, psi values, and glazing specs",
        "5. Certified PHPP run by the certifier",
        "",
        "---",
        f"_{_PACK_DISCLAIMER}_",
    ]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════════════════
# S16-C2: Component certificate collector
# ═══════════════════════════════════════════════════════════════════════════════════

def _collect_component_certificates(
    building: _engine.Building
) -> tuple[list[dict], list[dict]]:
    """Search the BODYE component database for matching certified products.

    For each component type in the design (opaque, window, ventilation, etc.), search
    the BODYE database for matching certified products. Returns two lists:
    - matched: components with certified equivalents found
    - unmatched: components with NO certified equivalents found (flagged for attention)
    """
    store = _data.get_store()
    matched: list[dict] = []
    unmatched: list[dict] = []

    # ── Window / glazing search ──
    for w in building.windows:
        # Search for window products matching orientation/type
        try:
            results = store.search_components(ctype="window", q=w.name, limit=5)
            if results:
                for r in results:
                    matched.append({
                        "component_name": w.name,
                        "component_type": "window",
                        "spec_u": w.u_installed,
                        "spec_g": w.g_value,
                        "certified_name": r.get("name", "Unknown"),
                        "certified_id": r.get("cert_id", "Unknown"),
                        "manufacturer": r.get("manufacturer", "Unknown"),
                        "type": r.get("type", "window"),
                        "certified_since": r.get("certified_since", "Unknown"),
                        "detail_url": r.get("detail_url", ""),
                        "specs_summary": str(r.get("specs", {})) if r.get("specs") else "No specs available",
                    })
            else:
                unmatched.append({
                    "component_name": w.name,
                    "component_type": "window",
                    "spec_u": w.u_installed,
                    "spec_g": w.g_value,
                    "issue": "No certified window product found in BODYE database matching this specification",
                })
        except Exception as e:
            log.warning("Component certificate search failed for window '%s': %s", w.name, e)
            unmatched.append({
                "component_name": w.name,
                "component_type": "window",
                "issue": f"Search error: {e}",
            })

    # ── Opaque component search (construction systems, insulation) ──
    for o in building.opaque_components:
        boundary = o.boundary
        # Map to appropriate BODYE component type
        ctype = "constructionsystem"
        try:
            results = store.search_components(ctype=ctype, q=f"{o.name} {boundary}", limit=3)
            if results:
                for r in results:
                    matched.append({
                        "component_name": o.name,
                        "component_type": "opaque",
                        "boundary": boundary,
                        "spec_u": o.u_value,
                        "certified_name": r.get("name", "Unknown"),
                        "certified_id": r.get("cert_id", "Unknown"),
                        "manufacturer": r.get("manufacturer", "Unknown"),
                        "type": r.get("type", ctype),
                        "certified_since": r.get("certified_since", "Unknown"),
                        "detail_url": r.get("detail_url", ""),
                        "specs_summary": str(r.get("specs", {})) if r.get("specs") else "No specs available",
                    })
            else:
                unmatched.append({
                    "component_name": o.name,
                    "component_type": "opaque",
                    "boundary": boundary,
                    "spec_u": o.u_value,
                    "issue": "No certified construction system found in BODYE database matching this specification",
                })
        except Exception as e:
            log.warning("Component certificate search failed for opaque component '%s': %s", o.name, e)

    # ── Ventilation / MVHR search ──
    if building.hrv_effective > 0:
        vent_type = "ventilationsmall" if building.treated_floor_area <= 160 else "ventilationbig"
        try:
            results = store.search_components(ctype=vent_type, limit=5)
            if results:
                for r in results[:5]:
                    matched.append({
                        "component_name": f"MVHR (eff={building.hrv_effective:.2f})",
                        "component_type": "ventilation",
                        "certified_name": r.get("name", "Unknown"),
                        "certified_id": r.get("cert_id", "Unknown"),
                        "manufacturer": r.get("manufacturer", "Unknown"),
                        "type": r.get("type", vent_type),
                        "certified_since": r.get("certified_since", "Unknown"),
                        "detail_url": r.get("detail_url", ""),
                        "specs_summary": str(r.get("specs", {})) if r.get("specs") else "No specs available",
                    })
            else:
                unmatched.append({
                    "component_name": "MVHR system",
                    "component_type": "ventilation",
                    "issue": "No certified ventilation unit found in BODYE database",
                })
        except Exception as e:
            log.warning("Component certificate search failed for ventilation: %s", e)

    return matched, unmatched


def _build_component_certificate_section(
    building: _engine.Building,
) -> str:
    """Build a Markdown section for the component schedule with certificate info."""
    matched, unmatched = _collect_component_certificates(building)

    lines = ["## BODYE Certified Product Equivalents", ""]

    if matched:
        lines.append("### Matched Certified Products")
        lines.append("")
        lines.append("| Design Component | Certified Product | Manufacturer | Cert ID | Certified Since | Detail URL |")
        lines.append("|---|---|---|---|---|---|")
        for m in matched:
            detail = m.get("detail_url", "")
            url_cell = f"[link]({detail})" if detail else "—"
            lines.append(
                f"| {m.get('component_name', '—')} | {m.get('certified_name', '—')} "
                f"| {m.get('manufacturer', '—')} | {m.get('certified_id', '—')} "
                f"| {m.get('certified_since', '—')} | {url_cell} |"
            )
        lines.append("")

    if unmatched:
        lines.append("### Components WITHOUT Certified Equivalents (FLAGGED)")
        lines.append("")
        lines.append("| Design Component | Type | Issue |")
        lines.append("|---|---|---|")
        for u in unmatched:
            lines.append(
                f"| {u.get('component_name', '—')} | {u.get('component_type', '—')} "
                f"| {u.get('issue', 'No certified equivalent found')} |"
            )
        lines.append("")
        lines.append("**Action required:** These components must be substituted with BODYE-certified "
                     "equivalents or justified with FEM/THERM analysis before certification submission.")
        lines.append("")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════════════════
# Main bundle generator
# ═══════════════════════════════════════════════════════════════════════════════════

def generate(
    building: _engine.Building,
    result: dict,
    climate_rec: Optional[dict] = None,
    *,
    construction_type: str = "",
    module_count: Optional[int] = None,
    project_name: str = "Platform modular home",
    exact_outputs: Optional[dict] = None,
) -> bytes:
    """Generate a certification submission pack as a .zip bundle.

    Parameters
    ----------
    building : _engine.Building
        The full building model (envelope, windows, bridges, systems).
    result : dict
        The engine.calculate() output dict (KPIs, monthly series, certification).
    climate_rec : dict, optional
        The raw climate record from the BODYE database (for latitude, altitude, etc.).
    construction_type : str
        e.g. "timber_frame", "clt", "lgs", "hybrid".
    module_count : int, optional
        Number of prefabricated modules.
    project_name : str
        Name for the pack.
    exact_outputs : dict, optional
        Exact LibreOffice-recalculated PHPP Verification-sheet ``Output_*`` values,
        keyed by the engine KPI keys (e.g. ``specific_heating_demand_kwh_m2``,
        ``heating_load_w_m2``, ``per_demand_kwh_m2a``, ``n50``,
        ``treated_floor_area``). When provided, the verification sheet shows these
        workbook values alongside the engine estimates, each tagged with provenance
        ("source: PHPP workbook (LibreOffice-recalculated)"). They remain design-stage
        raw material — NOT certified results. When ``None`` (default), output is
        unchanged.

    Returns
    -------
    bytes
        The complete .zip file contents.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # 01 — Verification sheet
        zf.writestr("01_verification.md",
                     _build_verification_sheet(result, building, climate_rec, exact_outputs))

        # 02 — Component schedule (with S16-C2 certificate info appended)
        comp_schedule = _build_component_schedule(building, result, climate_rec)
        cert_section = _build_component_certificate_section(building)
        zf.writestr("02_components.md", comp_schedule + "\n" + cert_section)

        # 03 — Climate data
        zf.writestr("03_climate.md",
                     _build_climate_data(building, result, climate_rec))

        # 04 — Building summary
        zf.writestr("04_building.md",
                     _build_building_summary(building, result, climate_rec,
                                             construction_type, module_count))

        # 05 — Junction schedule
        zf.writestr("05_junctions.md",
                     _build_junction_schedule(building, result, climate_rec))

        # 06 — PER calculation
        zf.writestr("06_per.md",
                     _build_per_calculation(building, result, climate_rec))

        # 07 — Overheating assessment
        zf.writestr("07_overheating.md",
                     _build_overheating_assessment(building, result, climate_rec))

        # 08 — Engine result
        zf.writestr("08_engine_result.md",
                     _build_engine_result(building, result, climate_rec))

        # 09 — Disclaimer
        zf.writestr("09_disclaimer.md",
                     _build_disclaimer_doc(building, result, climate_rec))

        # Component certificate raw data (JSON, for certifier)
        matched, unmatched = _collect_component_certificates(building)
        zf.writestr("component_certificates.json",
                     json.dumps({
                         "matched_certified_products": matched,
                         "unmatched_components_flagged": unmatched,
                     }, indent=2, default=str))

    return buf.getvalue()


def generate_and_save(
    building: _engine.Building,
    result: dict,
    climate_rec: Optional[dict] = None,
    *,
    output_dir: Optional[str] = None,
    project_name: str = "Platform modular home",
    construction_type: str = "",
    module_count: Optional[int] = None,
    exact_outputs: Optional[dict] = None,
) -> tuple[bytes, str]:
    """Generate the pack and optionally save to a file. Returns (bytes, file_path)."""
    pack_bytes = generate(
        building, result, climate_rec,
        construction_type=construction_type,
        module_count=module_count,
        project_name=project_name,
        exact_outputs=exact_outputs,
    )

    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        filename = f"certification_pack_{project_name.replace(' ', '_')}_{uuid.uuid4().hex[:8]}.zip"
        filepath = os.path.join(output_dir, filename)
        with open(filepath, "wb") as f:
            f.write(pack_bytes)
        return pack_bytes, filepath

    # Save to a temp location for download
    tmpdir = tempfile.mkdtemp(prefix="platform_certpack_")
    filename = f"certification_pack_{project_name.replace(' ', '_')}.zip"
    filepath = os.path.join(tmpdir, filename)
    with open(filepath, "wb") as f:
        f.write(pack_bytes)
    return pack_bytes, filepath


# ═══════════════════════════════════════════════════════════════════════════════════
# Utility: validate pack completeness
# ═══════════════════════════════════════════════════════════════════════════════════

_REQUIRED_DOCS = [
    "01_verification.md",
    "02_components.md",
    "03_climate.md",
    "04_building.md",
    "05_junctions.md",
    "06_per.md",
    "07_overheating.md",
    "08_engine_result.md",
    "09_disclaimer.md",
    "component_certificates.json",
]


def validate_pack(pack_bytes: bytes) -> dict:
    """Check a generated .zip for completeness and disclaimer presence.

    Returns a dict with `valid` (bool), `documents` (list of filenames found),
    `missing` (required docs not found), and `disclaimer_issues` (docs where the
    disclaimer is absent or truncated).
    """
    result = {"valid": True, "documents": [], "missing": [], "disclaimer_issues": []}
    try:
        with zipfile.ZipFile(io.BytesIO(pack_bytes), "r") as zf:
            names = zf.namelist()
            result["documents"] = names

            for required in _REQUIRED_DOCS:
                if required not in names:
                    result["missing"].append(required)
                    result["valid"] = False

            for name in names:
                if name.endswith(".md"):
                    content = zf.read(name).decode("utf-8", errors="replace")
                    if "DESIGN-STAGE ESTIMATE" not in content:
                        result["disclaimer_issues"].append(f"{name}: missing disclosure")
                        result["valid"] = False
                    elif "design-stage estimate" not in content.lower():
                        result["disclaimer_issues"].append(f"{name}: disclaimer truncated")
                        result["valid"] = False
    except zipfile.BadZipFile as e:
        result["valid"] = False
        result["error"] = f"Invalid zip file: {e}"

    return result
