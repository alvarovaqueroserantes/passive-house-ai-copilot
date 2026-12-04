"""
PHPP error detection engine for the Platform platform.

Scans a PHPP workbook or Platform Building design for 37 common error patterns
across five categories:

  A — Missing/Default Values (most common)
  B — Physically Implausible Values
  C — Certification Failures
  D — Modeling Errors
  E — Formula & Integrity Errors (workbook-level checks)

Plus an ``extract_error_patterns`` function that diffs two PHPP workbooks
to learn real correction patterns made by certifiers.

All detections are design-stage estimates.  Rule output is advisory — the
user always makes the final call.

Built from: the Building dataclass (engine.py:183–247), PHPP importer fields
(phpp_importer.py), and the engine's KPI calculation (engine.calculate).
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import engine, phpp_importer

log = logging.getLogger("arx.error_scanner")

# ── Severity and confidence enums ─────────────────────────────────────────────
SEVERITY_HIGH = "HIGH"
SEVERITY_MEDIUM = "MEDIUM"
SEVERITY_LOW = "LOW"

CONFIDENCE_HIGH = "HIGH"
CONFIDENCE_MEDIUM = "MEDIUM"
CONFIDENCE_LOW = "LOW"


@dataclass
class ErrorFinding:
    """A single detected error or warning in a PHPP workbook or Building design."""
    id: str
    category: str          # A, B, C, D
    severity: str          # HIGH, MEDIUM, LOW
    description: str
    detected_value: Any
    expected_range: Optional[str] = None
    fix_suggestion: Optional[str] = None
    confidence: str = CONFIDENCE_HIGH


# ── Rule registry ─────────────────────────────────────────────────────────────

# Each rule is a callable (building_dict, kpi_result, workbook_meta) -> Optional[ErrorFinding].
# The scanner runs every rule against the extracted data and collects non-None results.

_RULES: List[callable] = []


def rule(func):
    """Decorator: register an error-detection rule function."""
    _RULES.append(func)
    return func


# ═══════════════════════════════════════════════════════════════════════════════
# Category A: Missing / Default Values
# ═══════════════════════════════════════════════════════════════════════════════

@rule
def _r_A01_tfa_not_entered(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """TFA not entered — treated floor area is 0 or at the module-family default."""
    tfa = bd.get("treated_floor_area", 0.0)
    if isinstance(tfa, (int, float)) and tfa <= 0:
        return ErrorFinding(
            id="A01",
            category="A",
            severity=SEVERITY_HIGH,
            description="Treated floor area (TFA) is zero or not entered.",
            detected_value=tfa,
            expected_range="> 0 m² (typical residential: 50–300 m²)",
            fix_suggestion="Enter the energy reference area (EBF) from the PHPP Areas sheet. "
                           "This is the internal floor area used for all per-m² KPI calculations.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_A02_climate_not_selected(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Climate dataset is default/empty — no real climate attached."""
    climate_id = (meta.get("climate_location") or meta.get("climate_region") or
                  meta.get("_climate_location") or meta.get("_climate_region"))
    # Check if the building dict has a climate key from the frontend context
    climate_uid = bd.get("climate_uid") or bd.get("_climate_uid")
    if not climate_id and not climate_uid:
        return ErrorFinding(
            id="A02",
            category="A",
            severity=SEVERITY_HIGH,
            description="No climate dataset selected — the PHPP workbook climate is empty or default.",
            detected_value=None,
            expected_range="A valid BODYE climate station (e.g., 'DE:0001c' for Berlin)",
            fix_suggestion="Select a climate dataset on the Climate sheet. Use the 'find_climate' tool "
                           "to locate the nearest BODYE-certified station for the building's location.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_A03_n50_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """n50 still at 0.6 default — should be design-specific."""
    n50 = bd.get("n50", 0.6)
    if isinstance(n50, (int, float)) and abs(n50 - 0.6) < 1e-6:
        return ErrorFinding(
            id="A03",
            category="A",
            severity=SEVERITY_MEDIUM,
            description="Airtightness n50 is at the PHPP default of 0.6 h⁻¹ — "
                        "this should reflect the actual design target.",
            detected_value=n50,
            expected_range="Design target (typically 0.3–0.6 for PH, or as specified)",
            fix_suggestion="Replace with the project's design airtightness target. "
                           "For modular construction, the additive n50 model (per-module blower-door "
                           "results + joint penalties) provides a build-stage estimate. "
                           "For design stage, 0.3–0.4 is achievable with certified airtightness systems.",
            confidence=CONFIDENCE_MEDIUM,
        )
    return None


@rule
def _r_A04_mvhr_efficiency_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """MVHR heat recovery effectiveness at 0% (no MVHR modeled)."""
    hrv = bd.get("hrv_effective", 0.0)
    if isinstance(hrv, (int, float)) and hrv <= 0.01:
        vent_type = meta.get("ventilation_type") or meta.get("_ventilation_type") or ""
        # Only flag when no ventilation system is modeled at all
        return ErrorFinding(
            id="A04",
            category="A",
            severity=SEVERITY_HIGH,
            description="MVHR heat recovery effectiveness is 0% — no mechanical ventilation "
                        "with heat recovery is modeled.",
            detected_value=hrv,
            expected_range="0.75–0.95 for certified PH MVHR units",
            fix_suggestion="Model an MVHR unit. Certified Passive House units achieve 75–95% "
                           "effective heat recovery. Without MVHR, the heating demand will be "
                           "substantially higher and PH certification is nearly impossible.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_A05_window_area_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Windows exist (listed as components) but window area sums to 0."""
    windows = bd.get("windows", [])
    if not windows:
        return None  # not applicable — no windows modeled
    total_area = sum(float(w.get("area", 0.0)) for w in windows)
    if total_area <= 0.01:
        return ErrorFinding(
            id="A05",
            category="A",
            severity=SEVERITY_HIGH,
            description="Windows are listed but total window area is approximately zero.",
            detected_value=total_area,
            expected_range="> 0 m² (typically 15–40% of TFA for PH)",
            fix_suggestion="Enter window areas on the Windows sheet. Each window row needs "
                           "width × height or area. This is likely a data-entry gap — windows "
                           "are listed but their dimensions were not filled in.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_A06_internal_gains_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Internal gains at 2.1 W/m² — PHPP default."""
    ig = bd.get("internal_gains", 2.1)
    if isinstance(ig, (int, float)) and abs(ig - 2.1) < 1e-6:
        return ErrorFinding(
            id="A06",
            category="A",
            severity=SEVERITY_LOW,
            description="Internal heat gains are at the PHPP default of 2.1 W/m². "
                        "Verify this is appropriate for the actual occupancy.",
            detected_value=ig,
            expected_range="1.8–3.5 W/m² depending on occupancy density",
            fix_suggestion="Review the Internal Heat Gains (IHG) sheet. PHPP defaults to 2.1 W/m² "
                           "for residential; adjust for non-residential or high-occupancy buildings.",
            confidence=CONFIDENCE_LOW,
        )
    return None


@rule
def _r_A07_dhw_demand_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """DHW demand at 15 kWh/m²·a — PHPP default."""
    dhw = bd.get("dhw_demand", engine.DHW_DEMAND_DEFAULT)
    if isinstance(dhw, (int, float)) and abs(dhw - engine.DHW_DEMAND_DEFAULT) < 0.01:
        return ErrorFinding(
            id="A07",
            category="A",
            severity=SEVERITY_LOW,
            description="Domestic hot water demand is at the default 15 kWh/(m²·a). "
                        "This should match the projected occupancy.",
            detected_value=dhw,
            expected_range="Design-specific (10–25 kWh/(m²·a) for typical residential)",
            fix_suggestion="Review the DHW+Distribution sheet. Adjust per-person DHW demand "
                           "and distribution losses to match the expected occupancy.",
            confidence=CONFIDENCE_LOW,
        )
    return None


@rule
def _r_A08_shading_factors_default(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """All shading factors = 1.0 (no shading modeled) — important for summer comfort."""
    windows = bd.get("windows", [])
    if not windows:
        return None
    all_unshaded = all(
        float(w.get("shading_factor", 1.0)) >= 0.99 and
        float(w.get("shading_horizon", 1.0)) >= 0.99 and
        float(w.get("shading_overhang", 1.0)) >= 0.99 and
        float(w.get("shading_reveal", 1.0)) >= 0.99
        for w in windows
    )
    if all_unshaded:
        return ErrorFinding(
            id="A08",
            category="A",
            severity=SEVERITY_MEDIUM,
            description="All window shading factors are at 1.0 (no shading modeled). "
                        "Summer comfort and overheating risk cannot be accurately assessed "
                        "without shading inputs.",
            detected_value="all 1.0",
            expected_range="0.3–0.9 for movable shading; 0.5–0.95 for overhangs/reveals",
            fix_suggestion="Enter shading factors on the Shading sheet: movable shading (blinds/curtains), "
                           "horizon obstructions, overhangs, and window reveals. "
                           "Without shading, the overheating frequency may be substantially overestimated, "
                           "potentially causing a false certification failure.",
            confidence=CONFIDENCE_MEDIUM,
        )
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# Category B: Physically Implausible Values
# ═══════════════════════════════════════════════════════════════════════════════

@rule
def _r_B01_wall_u_too_high(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Wall U-value > 0.30 — far above PH targets."""
    opaques = bd.get("opaque_components", [])
    for c in opaques:
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("wall", "wand", "exterior wall", "außenwand")):
            u_val = float(c.get("u_value", 0))
            if u_val > 0.30:
                return ErrorFinding(
                    id="B01",
                    category="B",
                    severity=SEVERITY_HIGH,
                    description=f"Wall U-value is {u_val:.3f} W/(m²·K) — far above "
                                f"the Passive House target of ≤0.15.",
                    detected_value=u_val,
                    expected_range="≤ 0.15 W/(m²·K) for PH (typical: 0.10–0.15)",
                    fix_suggestion="Increase wall insulation thickness or switch to a lower-conductivity "
                                   "insulation material. The wall U-value should be ≤ 0.15 W/(m²·K) "
                                   "for Passive House. Check that the insulation layer is included and "
                                   "its thickness and conductivity are correct.",
                    confidence=CONFIDENCE_HIGH,
                )
    return None


@rule
def _r_B02_roof_u_too_high(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Roof U-value > 0.25 — far above PH targets."""
    opaques = bd.get("opaque_components", [])
    for c in opaques:
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("roof", "dach", "ceiling", "decke")):
            u_val = float(c.get("u_value", 0))
            if u_val > 0.25:
                return ErrorFinding(
                    id="B02",
                    category="B",
                    severity=SEVERITY_HIGH,
                    description=f"Roof U-value is {u_val:.3f} W/(m²·K) — far above "
                                f"the Passive House target of ≤0.15.",
                    detected_value=u_val,
                    expected_range="≤ 0.15 W/(m²·K) for PH (typical: 0.08–0.13)",
                    fix_suggestion="Increase roof insulation. Roofs typically have more insulation "
                                   "than walls because they can accommodate greater thickness. "
                                   "Target U ≤ 0.12 W/(m²·K).",
                    confidence=CONFIDENCE_HIGH,
                )
    return None


@rule
def _r_B03_floor_u_too_high(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Floor U-value > 0.25 — far above PH targets."""
    opaques = bd.get("opaque_components", [])
    for c in opaques:
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("floor", "boden", "slab", "sohle", "ground")):
            u_val = float(c.get("u_value", 0))
            if u_val > 0.25:
                return ErrorFinding(
                    id="B03",
                    category="B",
                    severity=SEVERITY_HIGH,
                    description=f"Floor U-value is {u_val:.3f} W/(m²·K) — far above "
                                f"the Passive House target of ≤0.15.",
                    detected_value=u_val,
                    expected_range="≤ 0.15 W/(m²·K) for PH (typical: 0.10–0.15)",
                    fix_suggestion="Increase floor/slab insulation. For ground-coupled floors, "
                                   "perimeter insulation is particularly effective (ISO 13370). "
                                   "Target U ≤ 0.15 W/(m²·K).",
                    confidence=CONFIDENCE_HIGH,
                )
    return None


@rule
def _r_B04_window_u_too_high(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Installed window U-value > 1.20 — far above PH targets."""
    windows = bd.get("windows", [])
    for w in windows:
        u_inst = float(w.get("u_installed", 0))
        if u_inst > 1.20:
            return ErrorFinding(
                id="B04",
                category="B",
                severity=SEVERITY_HIGH,
                description=f"Window installed U-value is {u_inst:.2f} W/(m²·K) — "
                            f"far above the PH target of ≤0.85.",
                detected_value=u_inst,
                expected_range="≤ 0.85 W/(m²·K) for PH (typical: 0.65–0.85 for triple glazing)",
                fix_suggestion="Upgrade to PH-certified triple-glazed windows (Uw ≤ 0.85). "
                               "Double glazing (Uw 1.1–1.4) is generally insufficient for PH. "
                               "Also check that the frame Uf value is certified and ≤ 0.80.",
                confidence=CONFIDENCE_HIGH,
            )
    return None


@rule
def _r_B05_g_value_too_low(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """g-value < 0.30 — poor solar gain."""
    windows = bd.get("windows", [])
    for w in windows:
        g_val = float(w.get("g_value", 0.5))
        if g_val < 0.30:
            return ErrorFinding(
                id="B05",
                category="B",
                severity=SEVERITY_MEDIUM,
                description=f"Glazing g-value is {g_val:.2f} — very low solar gain. "
                            f"This will increase heating demand in heating-dominated climates.",
                detected_value=g_val,
                expected_range="0.50–0.62 for PH triple glazing",
                fix_suggestion="Select a glazing with g-value ≥ 0.50. Standard PH triple glazing "
                               "achieves g = 0.50–0.62. Low g-values (< 0.30) are for solar-control "
                               "glazing in cooling-dominated climates only.",
                confidence=CONFIDENCE_MEDIUM,
            )
    return None


@rule
def _r_B06_negative_area(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Any component with negative area."""
    for i, c in enumerate(bd.get("opaque_components", [])):
        area = float(c.get("area", 0))
        if area < 0:
            return ErrorFinding(
                id="B06",
                category="B",
                severity=SEVERITY_HIGH,
                description=f"Opaque component '{c.get('name', f'#{i}')}' has negative area "
                            f"({area} m²).",
                detected_value=area,
                expected_range="> 0 m²",
                fix_suggestion="Correct the area to a positive value. A negative area suggests "
                               "a sign error or corrupted workbook cell.",
                confidence=CONFIDENCE_HIGH,
            )
    for i, w in enumerate(bd.get("windows", [])):
        area = float(w.get("area", 0))
        if area < 0:
            return ErrorFinding(
                id="B06",
                category="B",
                severity=SEVERITY_HIGH,
                description=f"Window '{w.get('name', f'#{i}')}' has negative area ({area} m²).",
                detected_value=area,
                expected_range="> 0 m²",
                fix_suggestion="Correct the window area to a positive value.",
                confidence=CONFIDENCE_HIGH,
            )
    return None


@rule
def _r_B07_zero_area_component(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Component listed with area = 0."""
    for i, c in enumerate(bd.get("opaque_components", [])):
        area = float(c.get("area", -1))
        if area == 0:
            return ErrorFinding(
                id="B07",
                category="B",
                severity=SEVERITY_MEDIUM,
                description=f"Opaque component '{c.get('name', f'#{i}')}' has area = 0 m². "
                            f"Either remove this component or enter its real area.",
                detected_value=0,
                expected_range="> 0 m²",
                fix_suggestion="Enter the correct area or delete the component row. A zero-area "
                               "component adds unnecessary clutter and may indicate an incomplete entry.",
                confidence=CONFIDENCE_HIGH,
            )
    return None


@rule
def _r_B08_tfa_implausibly_small(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """TFA < 20 m² — implausibly small."""
    tfa = bd.get("treated_floor_area", 0)
    if isinstance(tfa, (int, float)) and 0 < tfa < 20.0:
        return ErrorFinding(
            id="B08",
            category="B",
            severity=SEVERITY_MEDIUM,
            description=f"Treated floor area is {tfa} m² — implausibly small "
                        f"for a residential building.",
            detected_value=tfa,
            expected_range="> 20 m² (typical residential: 50–300 m²)",
            fix_suggestion="Verify the TFA value. PHPP's energy reference area (EBF) "
                           "should be the net internal floor area of the conditioned space. "
                           "A value under 20 m² suggests either a very small outbuilding "
                           "or an incorrect area entry.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_B09_tfa_implausibly_large(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """TFA > 10,000 m² — implausibly large for a single building."""
    tfa = bd.get("treated_floor_area", 0)
    if isinstance(tfa, (int, float)) and tfa > 10000.0:
        return ErrorFinding(
            id="B09",
            category="B",
            severity=SEVERITY_MEDIUM,
            description=f"Treated floor area is {tfa} m² — implausibly large "
                        f"for a single building. Possible unit error (mm² or cm²?).",
            detected_value=tfa,
            expected_range="< 10,000 m² (typical residential: 50–300 m²)",
            fix_suggestion="Check the TFA unit. PHPP uses m². A value over 10,000 m² "
                           "suggests either a very large non-residential building or a unit mix-up "
                           "(e.g., entering cm² or mm² values).",
            confidence=CONFIDENCE_MEDIUM,
        )
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# Category C: Certification Failures
# ═══════════════════════════════════════════════════════════════════════════════

@rule
def _r_C01_heating_exceeds_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Heating demand > 15 kWh/m²·a."""
    if not kpi:
        return None
    heating = kpi.get("specific_heating_demand_kwh_m2")
    if heating is None:
        return None
    if heating > engine.HEATING_DEMAND_MAX:
        return ErrorFinding(
            id="C01",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"Specific heating demand is {heating:.1f} kWh/(m²·a) — "
                        f"exceeds the PH Classic limit of {engine.HEATING_DEMAND_MAX}.",
            detected_value=heating,
            expected_range=f"≤ {engine.HEATING_DEMAND_MAX} kWh/(m²·a)",
            fix_suggestion="Reduce heating demand by: improving envelope U-values, "
                           "increasing south-facing glazing, adding MVHR, improving airtightness, "
                           "or reducing the form factor. The optimizer can find the cheapest path.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C02_cooling_exceeds_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Cooling demand > 15 kWh/m²·a."""
    if not kpi:
        return None
    cooling = kpi.get("specific_cooling_demand_kwh_m2")
    if cooling is None:
        return None
    if cooling > engine.COOLING_DEMAND_MAX:
        return ErrorFinding(
            id="C02",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"Specific cooling demand is {cooling:.1f} kWh/(m²·a) — "
                        f"exceeds the PH Classic limit of {engine.COOLING_DEMAND_MAX}.",
            detected_value=cooling,
            expected_range=f"≤ {engine.COOLING_DEMAND_MAX} kWh/(m²·a)",
            fix_suggestion="Reduce cooling demand by: adding external shading, reducing glazing "
                           "area on east/west facades, increasing thermal mass, enabling night "
                           "ventilation, or using solar-control glazing. In cooling-dominated "
                           "climates, external shading is the single most effective lever.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C03_heating_load_exceeds_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Heating load > 10 W/m²."""
    if not kpi:
        return None
    load = kpi.get("heating_load_w_m2")
    if load is None:
        return None
    if load > engine.HEATING_LOAD_MAX:
        return ErrorFinding(
            id="C03",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"Heating load is {load:.1f} W/m² — exceeds the PH limit "
                        f"of {engine.HEATING_LOAD_MAX}.",
            detected_value=load,
            expected_range=f"≤ {engine.HEATING_LOAD_MAX} W/m²",
            fix_suggestion="Reduce the peak heating load by improving envelope insulation, "
                           "reducing thermal bridging, and improving airtightness. The heating "
                           "load is driven by the coldest design day, so focus on the envelope.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C04_n50_exceeds_ph_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """n50 exceeds 0.6 h⁻¹."""
    n50 = bd.get("n50", 0.6)
    if isinstance(n50, (int, float)) and n50 > engine.N50_MAX:
        return ErrorFinding(
            id="C04",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"Airtightness n50 is {n50:.2f} h⁻¹ — exceeds the PH limit "
                        f"of {engine.N50_MAX}.",
            detected_value=n50,
            expected_range=f"≤ {engine.N50_MAX} h⁻¹",
            fix_suggestion="Improve the airtightness strategy. For modular construction, "
                           "factory blower-door testing of individual modules can verify "
                           "airtightness before shipping. Target n50 ≤ 0.3 for best results.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C05_overheating_exceeds_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Overheating frequency > 10%."""
    if not kpi:
        return None
    overheat = kpi.get("overheating_frequency_pct")
    if overheat is None:
        return None
    if overheat > engine.OVERHEATING_MAX_PCT:
        return ErrorFinding(
            id="C05",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"Overheating frequency is {overheat:.1f}% — exceeds the PH limit "
                        f"of {engine.OVERHEATING_MAX_PCT}%.",
            detected_value=overheat,
            expected_range=f"≤ {engine.OVERHEATING_MAX_PCT}% of hours > 25°C",
            fix_suggestion="Reduce overheating by: adding external shading (most effective), "
                           "reducing west-facing glazing, increasing thermal mass, enabling "
                           "night-flush ventilation, or adding a summer bypass to the MVHR. "
                           "The optimizer's 'vent_design_ach' and 'shading_factor' levers "
                           "can find the best combination.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C06_per_exceeds_classic_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """PER demand exceeds Classic limit of 60 kWh/m²·a."""
    if not kpi:
        return None
    pe = kpi.get("primary_energy", {})
    if not isinstance(pe, dict):
        return None
    per_demand = pe.get("per_demand_kwh_m2a")
    if per_demand is None:
        return None
    if per_demand > engine.PER_CLASSIC_MAX:
        return ErrorFinding(
            id="C06",
            category="C",
            severity=SEVERITY_HIGH,
            description=f"PER demand is {per_demand:.1f} kWh/(m²·a) — "
                        f"exceeds the PH Classic limit of {engine.PER_CLASSIC_MAX}.",
            detected_value=per_demand,
            expected_range=f"≤ {engine.PER_CLASSIC_MAX} kWh/(m²·a)",
            fix_suggestion="Reduce PER demand by: improving the heat generator SPF (heat pump "
                           "instead of direct electric), reducing DHW demand, adding PV generation, "
                           "or reducing the space heating demand. The optimizer can find the "
                           "cost-optimal combination.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_C07_per_exceeds_plus_limit(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """PER demand exceeds Plus limit of 45 kWh/m²·a — when targeting Plus."""
    if not kpi:
        return None
    pe = kpi.get("primary_energy", {})
    if not isinstance(pe, dict):
        return None
    per_class = pe.get("per_class", "")
    per_demand = pe.get("per_demand_kwh_m2a")
    if per_demand is None:
        return None
    # Only flag if user is targeting Plus or Premium
    ph_class = (meta.get("ph_class") or meta.get("_ph_class") or
                meta.get("_phpp_per_class") or "")
    if "plus" in str(ph_class).lower() or "premium" in str(ph_class).lower():
        if per_demand > engine.PER_PLUS_MAX:
            return ErrorFinding(
                id="C07",
                category="C",
                severity=SEVERITY_HIGH,
                description=f"PER demand is {per_demand:.1f} kWh/(m²·a) but "
                            f"the project targets {ph_class} (limit: {engine.PER_PLUS_MAX}).",
                detected_value=per_demand,
                expected_range=f"≤ {engine.PER_PLUS_MAX} kWh/(m²·a) for Plus",
                fix_suggestion="To achieve PH Plus: increase PV generation to at least "
                               f"{engine.RENEWABLE_PLUS_MIN} kWh/(m²·a), upgrade the heat "
                               "pump SPF, or further reduce the envelope demand.",
                confidence=CONFIDENCE_HIGH,
            )
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# Category D: Modeling Errors
# ═══════════════════════════════════════════════════════════════════════════════

@rule
def _r_D01_no_thermal_bridges(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Thermal bridges list is empty — none modeled."""
    bridges = bd.get("thermal_bridges", [])
    if not bridges:
        return ErrorFinding(
            id="D01",
            category="D",
            severity=SEVERITY_MEDIUM,
            description="No thermal bridges are modeled. Every building has linear thermal "
                        "bridges at junctions (wall/roof, wall/floor, window perimeters, etc.) "
                        "that increase heat loss beyond the 1D U-value calculation.",
            detected_value="empty list",
            expected_range="At minimum: window perimeter bridges and floor/wall junction",
            fix_suggestion="Add thermal bridges on the Areas sheet (rows 146–245). At minimum, "
                           "include: window perimeter bridges (psi ≈ 0.02–0.08 W/m·K per "
                           "linear metre of window perimeter), wall/floor junction, wall/roof "
                           "junction, and any penetration bridges. For modular construction, "
                           "also add module-to-module joint bridges.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


@rule
def _r_D02_single_orientation_all_windows(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """All windows face the same direction — unbalanced solar gain."""
    windows = bd.get("windows", [])
    if len(windows) < 2:
        return None
    orientations = {str(w.get("orientation", "")).lower() for w in windows}
    if len(orientations) == 1:
        orient = list(orientations)[0]
        return ErrorFinding(
            id="D02",
            category="D",
            severity=SEVERITY_MEDIUM,
            description=f"All windows face {orient}. Single-orientation designs risk "
                        f"overheating on that facade and underheating on others.",
            detected_value=f"100% {orient}",
            expected_range="Distributed across 2+ orientations (south for solar gain, "
                           "limited west for overheating control)",
            fix_suggestion="Distribute glazing across orientations. In the Northern Hemisphere: "
                           "maximise south-facing glazing for winter solar gain, minimise "
                           "west-facing glazing to control summer overheating, and provide "
                           "modest north/east glazing for daylight. South should be 40–60% "
                           "of total glazing area.",
            confidence=CONFIDENCE_MEDIUM,
        )
    return None


@rule
def _r_D03_ground_floor_not_ground_coupled(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Floor component exists with boundary = "exterior" — should be "ground"."""
    for c in bd.get("opaque_components", []):
        role = str(c.get("name", "")).lower()
        boundary = str(c.get("boundary", "")).lower()
        if any(kw in role for kw in ("floor", "boden", "slab", "sohle")):
            if boundary == "exterior" or boundary == "":
                return ErrorFinding(
                    id="D03",
                    category="D",
                    severity=SEVERITY_MEDIUM,
                    description=f"Floor component '{c.get('name')}' has boundary '{boundary}' "
                                f"instead of 'ground'. A ground floor on grade should use the "
                                f"ISO 13370 ground-coupling model, not an exterior-air boundary.",
                    detected_value=boundary or "unset",
                    expected_range="'ground' for slabs on grade (ISO 13370)",
                    fix_suggestion="Set the floor boundary to 'ground'. The Platform engine will "
                                   "automatically apply the ISO 13370 slab-on-ground reduction "
                                   "factor, which accounts for the insulating effect of the soil "
                                   "and typically reduces the effective U-value by 30–60%.",
                    confidence=CONFIDENCE_HIGH,
                )
    return None


@rule
def _r_D04_mvhr_bypass_missing(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """MVHR present but summer bypass is not enabled — relevant for overheating control."""
    hrv = bd.get("hrv_effective", 0.0)
    if isinstance(hrv, (int, float)) and hrv > 0.01:
        # MVHR is modeled — check if summer bypass is mentioned
        vent_type = str(meta.get("ventilation_type") or meta.get("_ventilation_type") or "").lower()
        bypass_present = any(kw in vent_type for kw in ("bypass", "summer", "sommer"))
        if not bypass_present:
            return ErrorFinding(
                id="D04",
                category="D",
                severity=SEVERITY_LOW,
                description="MVHR is modeled but no summer bypass is indicated. "
                            "A summer bypass reduces overheating by bypassing the heat "
                            "exchanger during warm periods, bringing in cool night air directly.",
                detected_value="bypass not found",
                expected_range="Summer bypass enabled (standard on PH-certified MVHR units)",
                fix_suggestion="Enable the summer bypass on the Ventilation sheet. Most PH-certified "
                               "MVHR units include an automatic summer bypass; verify it is activated "
                               "in the PHPP Ventilation inputs.",
                confidence=CONFIDENCE_LOW,
            )
    return None


@rule
def _r_D05_pv_not_modeled(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """No PV generation when roof area > 0 is available."""
    pv = bd.get("pv_generation", 0.0)
    if isinstance(pv, (int, float)) and pv <= 0.01:
        # Check if there is a roof component with area > 0
        has_roof = False
        for c in bd.get("opaque_components", []):
            role = str(c.get("name", "")).lower()
            if any(kw in role for kw in ("roof", "dach")) and float(c.get("area", 0)) > 0:
                has_roof = True
                break
        if has_roof:
            return ErrorFinding(
                id="D05",
                category="D",
                severity=SEVERITY_LOW,
                description="A roof area is modeled but no PV generation is included. "
                            "PV is important for PER classification (Plus/Premium) and "
                            "reduces net primary energy demand.",
                detected_value=0.0,
                expected_range="> 0 kWh/(m²·a) if roof area available",
                fix_suggestion="Add PV generation on the PV sheet. Even a modest array "
                               "(e.g., 30–60 kWh/(m²·a)) can make the difference "
                               "between Classic and Plus certification.",
                confidence=CONFIDENCE_LOW,
            )
    return None


@rule
def _r_D06_window_to_wall_ratio_extreme(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Window-to-wall ratio > 60% or < 10%."""
    opaques = bd.get("opaque_components", [])
    windows = bd.get("windows", [])
    if not opaques or not windows:
        return None
    # Sum wall area (exterior walls)
    wall_area = 0.0
    for c in opaques:
        role = str(c.get("name", "")).lower()
        boundary = str(c.get("boundary", "")).lower()
        if any(kw in role for kw in ("wall", "wand")) and boundary == "exterior":
            wall_area += float(c.get("area", 0))
    total_win_area = sum(float(w.get("area", 0)) for w in windows)
    if wall_area <= 0 or total_win_area <= 0:
        return None
    ratio = total_win_area / (wall_area + total_win_area)
    if ratio > 0.60:
        return ErrorFinding(
            id="D06",
            category="D",
            severity=SEVERITY_MEDIUM,
            description=f"Window-to-wall ratio is {ratio:.0%} — very high. This can cause "
                        f"excessive solar gain in summer and heat loss in winter.",
            detected_value=f"{ratio:.0%}",
            expected_range="20–40% for PH (max ~50% for highly glazed designs)",
            fix_suggestion="Reduce glazing area or increase wall insulation to compensate. "
                           "Very high glazing ratios (>50%) require exceptional frame and "
                           "glazing performance to meet PH criteria.",
            confidence=CONFIDENCE_MEDIUM,
        )
    if ratio < 0.10:
        return ErrorFinding(
            id="D06",
            category="D",
            severity=SEVERITY_LOW,
            description=f"Window-to-wall ratio is {ratio:.0%} — very low. This limits "
                        f"passive solar gain and daylight.",
            detected_value=f"{ratio:.0%}",
            expected_range="20–40% for good daylight and passive solar performance",
            fix_suggestion="Consider increasing glazing area, particularly on the south facade, "
                           "to benefit from passive solar gains during the heating season.",
            confidence=CONFIDENCE_LOW,
        )
    return None


@rule
def _r_D07_thermal_mass_very_low(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Specific heat capacity < 30 Wh/(m²K) — very low thermal mass."""
    shc = bd.get("spec_heat_capacity", 84.0)
    if isinstance(shc, (int, float)) and shc < 30.0:
        return ErrorFinding(
            id="D07",
            category="D",
            severity=SEVERITY_LOW,
            description=f"Specific heat capacity is {shc:.0f} Wh/(m²·K) — very low. "
                        f"This means the building has minimal thermal mass to buffer "
                        f"temperature swings, increasing overheating risk.",
            detected_value=shc,
            expected_range="60–204 Wh/(m²·K) (60 light frame, 84 standard, 132 heavy, 204 PHPP example)",
            fix_suggestion="Increase the effective thermal mass. Options: expose concrete slabs, "
                           "use clay plaster, add phase-change materials, or specify heavier "
                           "internal partition construction. Higher thermal mass reduces both "
                           "heating and cooling peaks.",
            confidence=CONFIDENCE_MEDIUM,
        )
    return None


@rule
def _r_D08_no_external_shading_cooling_climate(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """All shading factors = 1.0 and cooling demand is high (> 10 kWh/m²·a)."""
    if not kpi:
        return None
    cooling = kpi.get("specific_cooling_demand_kwh_m2")
    if cooling is None or cooling < 10.0:
        return None
    windows = bd.get("windows", [])
    if not windows:
        return None
    all_unshaded = all(
        float(w.get("shading_factor", 1.0)) >= 0.99 and
        float(w.get("shading_horizon", 1.0)) >= 0.99 and
        float(w.get("shading_overhang", 1.0)) >= 0.99 and
        float(w.get("shading_reveal", 1.0)) >= 0.99
        for w in windows
    )
    if all_unshaded:
        return ErrorFinding(
            id="D08",
            category="D",
            severity=SEVERITY_HIGH,
            description=f"No external shading is modeled but cooling demand is "
                        f"{cooling:.1f} kWh/(m²·a). External shading is the "
                        f"most effective way to reduce cooling load in warm climates.",
            detected_value="all shading = 1.0",
            expected_range="0.3–0.7 for external shading in cooling-dominated climates",
            fix_suggestion="Add external shading: overhangs above south-facing windows, "
                           "vertical fins for east/west, external venetian blinds or shutters. "
                           "In PHPP, shading is entered on the Shading sheet as reduction factors "
                           "(lower = more shade). Even modest shading (0.5–0.7) can reduce "
                           "cooling demand by 30–50%.",
            confidence=CONFIDENCE_HIGH,
        )
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# Category E: Formula & Integrity Errors (workbook-level checks)
# ═══════════════════════════════════════════════════════════════════════════════


@rule
def _r_E01_formula_errors(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Formula errors detected in workbook cells (#REF!, #VALUE!, #DIV/0!, #NAME?)."""
    formula_errors = meta.get("_formula_errors", [])
    if not formula_errors:
        return None
    error_types = set(e.get("error_type", "?") for e in formula_errors)
    count = len(formula_errors)
    sheets = set(e.get("sheet", "?") for e in formula_errors)
    return ErrorFinding(
        id="E01",
        category="E",
        severity=SEVERITY_HIGH,
        description=f"Formula errors found in workbook: {count} error(s) across "
                    f"{len(sheets)} sheet(s) — {', '.join(sorted(error_types))}.",
        detected_value=f"{count} cells",
        expected_range="0 formula errors — all cells should evaluate cleanly",
        fix_suggestion="Open the workbook in PHPP and locate the flagged cells. Formula errors "
                       "like #REF! indicate broken references (deleted named ranges or sheets); "
                       "#VALUE! indicates wrong input types; #DIV/0! indicates missing area "
                       "or volume values; #NAME? indicates missing named ranges. Fix each cell "
                       "in PHPP, recalculate (Ctrl+Alt+F9), and re-save before re-importing.",
        confidence=CONFIDENCE_HIGH,
    )


@rule
def _r_E02_circular_references(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Circular references detected in workbook formulas."""
    circular_refs = meta.get("_circular_refs", [])
    has_circular = meta.get("_has_circular_refs", False)
    if not has_circular and not circular_refs:
        return None
    count = len(circular_refs)
    return ErrorFinding(
        id="E02",
        category="E",
        severity=SEVERITY_HIGH,
        description=f"Circular references detected in workbook formulas "
                    f"({count} reference(s)). Circular references prevent "
                    f"PHPP from converging and produce unreliable results.",
        detected_value=f"{count} cells" if count else "circular reference flag set",
        expected_range="0 circular references — all formulas should be acyclic",
        fix_suggestion="Open the workbook in PHPP. Go to Formulas > Error Checking > "
                       "Circular References. Break each loop by removing or redirecting "
                       "the offending cell reference. Save and recalculate (Ctrl+Alt+F9) "
                       "before re-importing. Common causes: self-referencing TFA formulas, "
                       "cross-sheet iteration without convergence.",
        confidence=CONFIDENCE_HIGH,
    )


@rule
def _r_E03_user_defined_components(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """User-defined components (01ud-/02ud- prefixed) that should be certified."""
    ud_components = []
    for c in bd.get("opaque_components", []):
        name = str(c.get("name", ""))
        if name.startswith("01ud-") or name.startswith("02ud-"):
            ud_components.append(name)
    for w in bd.get("windows", []):
        name = str(w.get("name", ""))
        if name.startswith("01ud-") or name.startswith("02ud-"):
            ud_components.append(name)
        frame_ref = str(w.get("_frame_ref", ""))
        glazing_ref = str(w.get("_glazing_ref", ""))
        if frame_ref.startswith("01ud-") or frame_ref.startswith("02ud-"):
            ud_components.append(f"frame: {frame_ref}")
        if glazing_ref.startswith("01ud-") or glazing_ref.startswith("02ud-"):
            ud_components.append(f"glazing: {glazing_ref}")
    # Also check assembly references in meta
    for asm_name in meta.get("_user_defined_assemblies", []):
        ud_components.append(f"assembly: {asm_name}")
    if not ud_components:
        return None
    return ErrorFinding(
        id="E03",
        category="E",
        severity=SEVERITY_MEDIUM,
        description=f"User-defined components detected: {len(ud_components)} item(s) "
                    f"with 01ud-/02ud- prefixes. These are not BODYE-certified and "
                    f"may be rejected at certification.",
        detected_value=ud_components[:5],
        expected_range="All components should use BODYE-certified products from the "
                       "Component Database (ph_A_* or ph_B_* prefixes)",
        fix_suggestion="Replace user-defined components with certified equivalents. "
                       "Use search_components to find BODYE-certified windows, glazing, "
                       "and construction systems that match the required U-values and "
                       "g-values. For opaque assemblies, use certified construction "
                       "systems from the BODYE Component Database. User-defined entries "
                       "require additional documentation at certification.",
        confidence=CONFIDENCE_MEDIUM,
    )


@rule
def _r_E04_zero_area_envelope(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Zero-area envelope elements detected across all component types."""
    zero_elements = []
    for c in bd.get("opaque_components", []):
        area = float(c.get("area", -1))
        if area == 0:
            zero_elements.append(f"opaque: {c.get('name', '?')}")
    for w in bd.get("windows", []):
        area = float(w.get("area", -1))
        if area == 0:
            zero_elements.append(f"window: {w.get('name', '?')}")
    for tb in bd.get("thermal_bridges", []):
        length = float(tb.get("length", -1))
        if length == 0:
            zero_elements.append(f"bridge: {tb.get('name', '?')}")
    if not zero_elements:
        return None
    return ErrorFinding(
        id="E04",
        category="E",
        severity=SEVERITY_HIGH,
        description=f"Zero-area envelope elements detected: {len(zero_elements)} "
                    f"element(s) have area or length = 0. These contribute no heat "
                    f"transfer but may indicate formula errors or incomplete data entry.",
        detected_value=zero_elements[:5],
        expected_range="All envelope elements should have area > 0 (or be removed)",
        fix_suggestion="Either enter the correct dimensions for these elements, or remove "
                       "them from the workbook. Zero-area elements add noise to the model "
                       "and may mask real formula errors (e.g., a width cell that became "
                       "#REF! causing the area formula to evaluate to 0).",
        confidence=CONFIDENCE_HIGH,
    )


@rule
def _r_E05_missing_macro_warning(bd: dict, kpi: Optional[dict], meta: dict) -> Optional[ErrorFinding]:
    """Macro-enabled workbook (.xlsm) opened without macros executed — variant data may be stale."""
    has_macros = meta.get("_has_macros", False)
    if not has_macros:
        return None
    return ErrorFinding(
        id="E05",
        category="E",
        severity=SEVERITY_MEDIUM,
        description="Macro-enabled workbook (.xlsm) imported without macro execution. "
                    "Variant data, cached formula values, and dynamic named ranges "
                    "may be stale — results may not reflect the current design.",
        detected_value=".xlsm file without macro execution",
        expected_range="Workbook opened in PHPP with macros enabled, recalculated "
                       "(Ctrl+Alt+F9), and saved before import",
        fix_suggestion="Open the workbook in PHPP (not Excel Online) with macros enabled. "
                       "Ensure all variants are activated and recalculated. Save the "
                       "workbook (this caches formula values). Re-import the saved copy. "
                       "For multi-variant workbooks, save a separate copy with each "
                       "variant active for full comparison.",
        confidence=CONFIDENCE_MEDIUM,
    )


def _scan_workbook_formulas(file_path: str) -> dict:
    """Scan a PHPP workbook for formula-level errors, circular references, and macros.

    Opens the workbook with ``data_only=False`` so we can inspect actual formulas
    rather than cached values.  Returns a dict of findings suitable for merging
    into the ``workbook_meta`` dict passed to ``scan_building()``.

    Parameters
    ----------
    file_path : str
        Path to a .xlsx or .xlsm PHPP workbook.

    Returns
    -------
    dict
        Keys: ``_formula_errors`` (list), ``_circular_refs`` (list),
        ``_has_circular_refs`` (bool), ``_has_macros`` (bool),
        ``_user_defined_assemblies`` (list).
    """
    import openpyxl

    result: Dict[str, Any] = {
        "_formula_errors": [],
        "_circular_refs": [],
        "_has_circular_refs": False,
        "_has_macros": False,
        "_user_defined_assemblies": [],
    }

    ext = Path(file_path).suffix.lower()
    if ext == ".xlsm":
        result["_has_macros"] = True

    wb = None
    try:
        # Open with data_only=False to read formulas, not cached values
        wb = openpyxl.load_workbook(file_path, data_only=False, keep_vba=False)

        # E01: Scan for formula error values in every cell
        _ERROR_STRINGS = {"#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A", "#NULL!", "#NUM!"}
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            for row in ws.iter_rows(max_row=min(ws.max_row, 500)):
                for cell in row:
                    if cell.value is not None:
                        val_str = str(cell.value)
                        if any(err in val_str for err in _ERROR_STRINGS):
                            result["_formula_errors"].append({
                                "sheet": sheet_name,
                                "cell": cell.coordinate,
                                "error_type": val_str,
                            })

        # E02: circular references are detected via the extraction brain's formula
        # DAG below (see the graph-based block after this try/finally).  A literal
        # self-reference substring scan is useless here — real cycles need the graph.

        # E03: Scan U-values sheet for user-defined assembly names
        if wb.sheetnames and "U-values" in wb.sheetnames:
            try:
                ws = wb["U-values"]
                # Assembly names typically in column B starting around row 8
                for row_num in range(8, min(ws.max_row + 1, 200)):
                    cell = ws.cell(row=row_num, column=2)  # column B = assembly name
                    if cell.value is not None:
                        name = str(cell.value).strip()
                        if name.startswith("01ud-") or name.startswith("02ud-"):
                            result["_user_defined_assemblies"].append(name)
            except Exception:
                pass

    except Exception:
        log.exception("Formula scan failed for %s", file_path)
    finally:
        if wb:
            try:
                wb.close()
            except Exception:
                pass

    # E01+/E02: graph-derived circular-reference and unresolved-formula detection.
    # The extraction brain (phpp-graph) compiles the workbook's formula dependency
    # DAG, so real cycles and crashed/unresolved formula cells are far more precise
    # than the literal-string grep above.  If the brain is unavailable (or any error
    # occurs) we keep the grep-only results and return — this path never raises.
    try:
        from . import phpp_brain, phpp_bridge

        session = phpp_brain.get_session(file_path)
        graph = session.graph
        if graph is not None:
            # E02: real circular-reference cycles in the formula DAG.  Each cycle is
            # reported at its first cell so the E02 rule has a stable, countable shape.
            cycles = phpp_bridge.detect_cycles(graph) or []
            circular_refs: List[Dict[str, Any]] = []
            for cycle in cycles:
                cells = cycle.get("cells") or []
                if not cells:
                    continue
                node = (graph.nodes or {}).get(cells[0]) or {}
                circular_refs.append({
                    "sheet": node.get("sheet"),
                    "cell": node.get("cell"),
                    "formula": (node.get("formula") or "")[:80],
                })
            result["_circular_refs"] = circular_refs
            result["_has_circular_refs"] = bool(circular_refs)

            # E01: append graph-derived unresolved (crashed) formula cells and unknown
            # named-range references on top of the literal-string grep.  These are
            # additive — the E01 rule joins the error_type set, so extra types are safe.
            validation = graph.validation or {}
            for coord in validation.get("crashed_cells") or []:
                sheet, _, cell = coord.rpartition("!")
                result["_formula_errors"].append({
                    "sheet": sheet,
                    "cell": cell,
                    "error_type": "UNRESOLVED",
                })
            for _name in validation.get("unresolved_names") or []:
                result["_formula_errors"].append({
                    "sheet": "?",
                    "cell": "?",
                    "error_type": "#NAME?",
                })
    except Exception:
        log.exception("Graph-based formula scan failed for %s", file_path)

    return result


# ═══════════════════════════════════════════════════════════════════════════════
# Scanner
# ═══════════════════════════════════════════════════════════════════════════════

def scan_building(building: dict, kpi_result: Optional[dict] = None,
                  workbook_meta: Optional[dict] = None) -> List[ErrorFinding]:
    """Run all 32 error-detection rules against a building dict.

    Parameters
    ----------
    building : dict
        A Building dict (from phpp_importer.extract, the frontend design_context,
        or the input to engine.building_from_dict).  Must have at minimum
        ``treated_floor_area``, and optionally ``opaque_components``,
        ``windows``, ``thermal_bridges``, and systems fields.
    kpi_result : dict, optional
        The result of ``engine.calculate()``.
        Required for Category C (certification) rules and D08.
        When None, certification rules are skipped.
    workbook_meta : dict, optional
        Metadata from ``phpp_importer.extract()`` — climate, ventilation type,
        PER class, etc.  Provides extra context for missing-value detection.

    Returns
    -------
    list of ErrorFinding
        Every detected issue, ordered by category then severity.
    """
    bd = copy.deepcopy(building)
    meta = copy.deepcopy(workbook_meta) if workbook_meta else {}
    findings: List[ErrorFinding] = []

    for rule_fn in _RULES:
        try:
            result = rule_fn(bd, kpi_result, meta)
            if result is not None:
                findings.append(result)
        except Exception:
            log.exception("Error scanner rule %s failed", getattr(rule_fn, "__name__", "?"))
            continue

    # Sort by category then severity (HIGH first)
    _severity_order = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2}
    findings.sort(key=lambda f: (f.category, _severity_order.get(f.severity, 9)))

    return findings


def scan_file(file_path: str, climate_uid: Optional[str] = None) -> Dict[str, Any]:
    """Scan a PHPP workbook file for errors.

    Imports the workbook via ``phpp_importer.extract()``, optionally runs the
    energy model if a **climate_uid** is provided, and runs all error rules.

    Parameters
    ----------
    file_path : str
        Path to a .xlsx or .xlsm PHPP workbook.
    climate_uid : str, optional
        Climate uid "country:id" for the engine run. When None, certification
        rules (Category C) cannot be checked.

    Returns
    -------
    dict
        ``{findings, building_summary, meta, engine_kpis?}``
    """
    result = phpp_importer.extract(file_path)
    if "error" in result:
        return {"error": result["error"], "detail": result.get("detail")}

    building = result.get("building", {})
    meta = result.get("meta", {})

    # ── Run formula integrity scan on the original workbook ──────────────────
    try:
        formula_findings = _scan_workbook_formulas(file_path)
        meta.update(formula_findings)
    except Exception:
        log.exception("Formula-integrity scan failed for %s — continuing with building scan", file_path)

    # Try to run the engine if a climate is available
    kpi = None
    if climate_uid:
        try:
            from . import data
            store = data.get_store()
            clim_rec = store.get_climate(climate_uid)
            if clim_rec:
                clim = data.climate_to_engine(clim_rec)
                eng_result = phpp_importer.build_and_calculate(building, clim=clim)
                kpi = eng_result
        except Exception:
            log.exception("Engine run failed during error scan for %s", file_path)

    findings = scan_building(building, kpi_result=kpi, workbook_meta=meta)

    # Build a building summary
    summary = _building_summary(building)

    response: Dict[str, Any] = {
        "source_file": meta.get("source_file", Path(file_path).name),
        "findings": [asdict(f) for f in findings],
        "finding_count": len(findings),
        "by_category": {
            "A": sum(1 for f in findings if f.category == "A"),
            "B": sum(1 for f in findings if f.category == "B"),
            "C": sum(1 for f in findings if f.category == "C"),
            "D": sum(1 for f in findings if f.category == "D"),
            "E": sum(1 for f in findings if f.category == "E"),
        },
        "by_severity": {
            SEVERITY_HIGH: sum(1 for f in findings if f.severity == SEVERITY_HIGH),
            SEVERITY_MEDIUM: sum(1 for f in findings if f.severity == SEVERITY_MEDIUM),
            SEVERITY_LOW: sum(1 for f in findings if f.severity == SEVERITY_LOW),
        },
        "building_summary": summary,
    }
    if kpi:
        response["engine_kpis"] = {
            "heating_demand_kwh_m2a": kpi.get("specific_heating_demand_kwh_m2"),
            "cooling_demand_kwh_m2a": kpi.get("specific_cooling_demand_kwh_m2"),
            "heating_load_w_m2": kpi.get("heating_load_w_m2"),
            "overheating_frequency_pct": kpi.get("overheating_frequency_pct"),
            "primary_energy": kpi.get("primary_energy"),
            "certification": kpi.get("certification"),
        }

    return response


def _building_summary(building: dict) -> dict:
    """Extract a human-readable summary of the building for the scan report."""
    tfa = building.get("treated_floor_area", 0)
    windows = building.get("windows", [])
    opaques = building.get("opaque_components", [])
    bridges = building.get("thermal_bridges", [])
    total_win_area = sum(float(w.get("area", 0)) for w in windows)
    total_opaque_area = sum(float(c.get("area", 0)) for c in opaques)
    avg_wall_u = _avg_u_for_role(opaques, ("wall", "wand"))
    avg_roof_u = _avg_u_for_role(opaques, ("roof", "dach", "ceiling", "decke"))
    avg_floor_u = _avg_u_for_role(opaques, ("floor", "boden", "slab", "sohle"))
    avg_window_u = sum(float(w.get("u_installed", 0)) for w in windows) / max(len(windows), 1)

    return {
        "treated_floor_area_m2": tfa,
        "opaque_components": len(opaques),
        "windows": len(windows),
        "thermal_bridges": len(bridges),
        "total_window_area_m2": round(total_win_area, 2),
        "total_opaque_area_m2": round(total_opaque_area, 2),
        "window_to_envelope_ratio_pct": round(
            100 * total_win_area / max(total_win_area + total_opaque_area, 1), 1
        ),
        "avg_wall_u": round(avg_wall_u, 4) if avg_wall_u else None,
        "avg_roof_u": round(avg_roof_u, 4) if avg_roof_u else None,
        "avg_floor_u": round(avg_floor_u, 4) if avg_floor_u else None,
        "avg_window_u": round(avg_window_u, 4) if avg_window_u else None,
        "airtightness_n50": building.get("n50"),
        "hrv_effective": building.get("hrv_effective"),
    }


def _avg_u_for_role(components: list, keywords: tuple) -> Optional[float]:
    """Compute the area-weighted average U-value for components matching a role."""
    total_u_times_area = 0.0
    total_area = 0.0
    for c in components:
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in keywords):
            area = float(c.get("area", 0))
            u_val = float(c.get("u_value", 0))
            if area > 0 and u_val > 0:
                total_u_times_area += u_val * area
                total_area += area
    return total_u_times_area / total_area if total_area > 0 else None


# ═══════════════════════════════════════════════════════════════════════════════
# S15-01: Error pattern extractor — diff two PHPP workbooks
# ═══════════════════════════════════════════════════════════════════════════════

def extract_error_patterns(before_file: str, after_file: str) -> Dict[str, Any]:
    """Diff two PHPP workbooks to learn what a certifier (Louise) changed.

    Imports both workbooks via ``phpp_importer.extract()`` and compares
    every scalar building field and component property, producing a list of
    ``{field, before, after, change_type}`` patterns.  These patterns feed
    the rule engine with real-world correction data.

    Parameters
    ----------
    before_file : str
        Path to the PHPP workbook BEFORE correction (the one Louise reviewed).
    after_file : str
        Path to the PHPP workbook AFTER correction (the one Louise fixed).

    Returns
    -------
    dict
        ``{before_file, after_file, patterns, summary}`` where ``patterns``
        is a list of changes and ``summary`` aggregates change counts by
        category.
    """
    before_result = phpp_importer.extract(str(before_file))
    after_result = phpp_importer.extract(str(after_file))

    if "error" in before_result:
        return {"error": f"Cannot import before file: {before_result['error']}"}
    if "error" in after_result:
        return {"error": f"Cannot import after file: {after_result['error']}"}

    before_bd = before_result.get("building", {})
    after_bd = after_result.get("building", {})

    patterns: List[Dict[str, Any]] = []

    # ── Compare building-level scalars ──────────────────────────────────────────
    _SCALAR_FIELDS = [
        ("treated_floor_area", "TFA"),
        ("n50", "Airtightness n50"),
        ("clear_height", "Clear height"),
        ("indoor_temp_heating", "Indoor temp (heating)"),
        ("indoor_temp_cooling", "Indoor temp (cooling)"),
        ("internal_gains", "Internal heat gains"),
        ("spec_heat_capacity", "Specific heat capacity"),
        ("vent_design_ach", "Ventilation design ACH"),
        ("hrv_effective", "HRV effective"),
        ("dhw_demand", "DHW demand"),
        ("household_electricity", "Household electricity"),
        ("heating_spf", "Heating SPF"),
        ("dhw_spf", "DHW SPF"),
        ("pv_generation", "PV generation"),
    ]
    for field, label in _SCALAR_FIELDS:
        before_val = before_bd.get(field)
        after_val = after_bd.get(field)
        if _values_differ(before_val, after_val):
            patterns.append({
                "field": field,
                "label": label,
                "scope": "building",
                "before": before_val,
                "after": after_val,
                "change_type": _classify_change(field, before_val, after_val),
            })

    # ── Compare opaque components ───────────────────────────────────────────────
    patterns.extend(_diff_component_lists(
        before_bd.get("opaque_components", []),
        after_bd.get("opaque_components", []),
        "opaque",
    ))

    # ── Compare windows ─────────────────────────────────────────────────────────
    patterns.extend(_diff_component_lists(
        before_bd.get("windows", []),
        after_bd.get("windows", []),
        "window",
    ))

    # ── Compare thermal bridges ─────────────────────────────────────────────────
    patterns.extend(_diff_component_lists(
        before_bd.get("thermal_bridges", []),
        after_bd.get("thermal_bridges", []),
        "thermal_bridge",
    ))

    # ── Summarise ───────────────────────────────────────────────────────────────
    by_type: Dict[str, int] = {}
    for p in patterns:
        ct = p.get("change_type", "unknown")
        by_type[ct] = by_type.get(ct, 0) + 1

    return {
        "before_file": Path(before_file).name,
        "after_file": Path(after_file).name,
        "patterns": patterns,
        "change_count": len(patterns),
        "summary": {
            "total_changes": len(patterns),
            "by_type": by_type,
            "building_scalars": sum(1 for p in patterns if p["scope"] == "building"),
            "opaque_components": sum(1 for p in patterns if p["scope"] == "opaque"),
            "windows": sum(1 for p in patterns if p["scope"] == "window"),
            "thermal_bridges": sum(1 for p in patterns if p["scope"] == "thermal_bridge"),
        },
    }


def _values_differ(a: Any, b: Any) -> bool:
    """Return True when two values are materially different."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) > 1e-9
    return a != b


def _classify_change(field: str, before: Any, after: Any) -> str:
    """Classify what kind of change was made."""
    if before is None and after is not None:
        return "filled_empty"
    if before is not None and after is None:
        return "cleared"
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        if before == 0 and after != 0:
            return "zero_to_nonzero"
        if before != 0 and after == 0:
            return "nonzero_to_zero"
        if after > before:
            return "increased"
        elif after < before:
            return "decreased"
        return "unchanged"
    if before == 0 and after != 0:
        return "zero_to_nonzero"
    if before != 0 and after == 0:
        return "nonzero_to_zero"
    return "modified"


# ═══════════════════════════════════════════════════════════════════════════════
# S15-03: Auto-fix engine
# ═══════════════════════════════════════════════════════════════════════════════


# Map each rule id to a fix configuration: (confidence, apply_fn)
# apply_fn(building, finding) -> (new_building, fix_dict | None)
# When apply_fn returns None, the fix was not applicable (e.g., missing data).

def _fix_A01_tfa_not_entered(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """TFA not entered — cannot auto-create geometry."""
    return None  # LOW: flag for manual review


def _fix_A02_climate_not_selected(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """No climate — cannot auto-select."""
    return None  # LOW: flag for manual review


def _fix_A03_n50_default(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Set n50 to 0.3 (conservative PH target)."""
    old = bd.get("n50", 0.6)
    bd["n50"] = 0.3
    return {
        "rule_id": "A03",
        "applied": True,
        "old_value": old,
        "new_value": 0.3,
        "confidence": CONFIDENCE_HIGH,
        "rationale": "Set airtightness n50 to 0.3 h⁻¹ — a conservative Passive House target "
                      "achievable with certified airtightness systems.",
    }


def _fix_A04_mvhr_missing(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Set MVHR effectiveness to 0.85."""
    old = bd.get("hrv_effective", 0.0)
    bd["hrv_effective"] = 0.85
    return {
        "rule_id": "A04",
        "applied": True,
        "old_value": old,
        "new_value": 0.85,
        "confidence": CONFIDENCE_HIGH,
        "rationale": "Set MVHR heat recovery effectiveness to 85% — a typical certified Passive House unit.",
    }


def _fix_A05_window_area_zero(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Window area zero — cannot auto-create geometry."""
    return None  # LOW: flag for manual review


def _fix_A06_internal_gains_default(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Internal gains at default — flag for review."""
    return None  # LOW: flag for manual review


def _fix_A07_dhw_default(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """DHW at default — flag for review."""
    return None  # LOW: flag for manual review


def _fix_A08_shading_default(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Set default shading factors: 0.8 movable, 0.9 horizon, 0.9 overhang, 0.95 reveal."""
    windows = bd.get("windows", [])
    if not windows:
        return None
    applied_count = 0
    for w in windows:
        if float(w.get("shading_factor", 1.0)) >= 0.99:
            w["shading_factor"] = 0.8
            applied_count += 1
        if float(w.get("shading_horizon", 1.0)) >= 0.99:
            w["shading_horizon"] = 0.9
        if float(w.get("shading_overhang", 1.0)) >= 0.99:
            w["shading_overhang"] = 0.85
        if float(w.get("shading_reveal", 1.0)) >= 0.99:
            w["shading_reveal"] = 0.95
    if applied_count == 0:
        return None
    return {
        "rule_id": "A08",
        "applied": True,
        "old_value": "all 1.0",
        "new_value": "shading_factor=0.8, horizon=0.9, overhang=0.85, reveal=0.95",
        "confidence": CONFIDENCE_HIGH,
        "rationale": f"Applied default shading factors to {applied_count} window(s). "
                      "Summer shading factor 0.8, winter factors (horizon/reveal) near 1.0.",
    }


def _fix_B01_wall_u_too_high(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Reduce wall U-value to 0.12 (cost-optimal PH)."""
    fixed_any = False
    for c in bd.get("opaque_components", []):
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("wall", "wand", "exterior wall", "außenwand")):
            old = float(c.get("u_value", 0))
            if old > 0.30:
                c["u_value"] = 0.12
                fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "B01",
        "applied": True,
        "old_value": f.detected_value,
        "new_value": 0.12,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Reduced wall U-value to 0.12 W/(m²·K) — a cost-optimal Passive House level. "
                      "Verify with your insulation supplier; 0.10–0.15 is the typical PH range.",
    }


def _fix_B02_roof_u_too_high(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Reduce roof U-value to 0.10 (cost-optimal PH)."""
    fixed_any = False
    for c in bd.get("opaque_components", []):
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("roof", "dach", "ceiling", "decke")):
            old = float(c.get("u_value", 0))
            if old > 0.25:
                c["u_value"] = 0.10
                fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "B02",
        "applied": True,
        "old_value": f.detected_value,
        "new_value": 0.10,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Reduced roof U-value to 0.10 W/(m²·K). Roofs can accommodate thicker insulation; "
                      "0.08–0.13 is typical for PH.",
    }


def _fix_B03_floor_u_too_high(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Reduce floor U-value to 0.14 (cost-optimal PH)."""
    fixed_any = False
    for c in bd.get("opaque_components", []):
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("floor", "boden", "slab", "sohle", "ground")):
            old = float(c.get("u_value", 0))
            if old > 0.25:
                c["u_value"] = 0.14
                fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "B03",
        "applied": True,
        "old_value": f.detected_value,
        "new_value": 0.14,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Reduced floor U-value to 0.14 W/(m²·K). For ground-coupled floors, "
                      "perimeter insulation improves this further (ISO 13370).",
    }


def _fix_B04_window_u_too_high(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Reduce window U-value to 0.85 (PH target)."""
    fixed_any = False
    for w in bd.get("windows", []):
        old = float(w.get("u_installed", 0))
        if old > 1.20:
            w["u_installed"] = 0.85
            fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "B04",
        "applied": True,
        "old_value": f.detected_value,
        "new_value": 0.85,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Reduced window installed U-value to 0.85 W/(m²·K) — the PH certification limit. "
                      "Triple glazing with certified frames achieves 0.65–0.85.",
    }


def _fix_B05_g_value_too_low(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Raise g-value to 0.52 (PH-typical triple glazing)."""
    fixed_any = False
    for w in bd.get("windows", []):
        old = float(w.get("g_value", 0.5))
        if old < 0.30:
            w["g_value"] = 0.52
            fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "B05",
        "applied": True,
        "old_value": f.detected_value,
        "new_value": 0.52,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Raised glazing g-value to 0.52 — standard PH triple glazing. "
                      "Higher g-values improve passive solar gain in heating-dominated climates.",
    }


def _fix_B06_negative_area(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Negative area — cannot auto-correct geometry source."""
    return None  # HIGH severity but LOW confidence for auto-fix: needs manual correction


def _fix_B07_zero_area_component(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Zero-area component — flag for manual review."""
    return None  # Flag for manual removal


def _fix_B08_tfa_implausibly_small(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """TFA suspect — flag for manual review."""
    return None


def _fix_B09_tfa_implausibly_large(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """TFA suspect — flag for manual review."""
    return None


def _fix_C01_heating_exceeds(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Heating exceeds limit — needs optimization, not a simple fix."""
    return None  # LOW: needs optimizer


def _fix_C02_cooling_exceeds(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Cooling exceeds limit — needs optimization."""
    return None


def _fix_C03_heating_load_exceeds(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Heating load exceeds limit — needs optimization."""
    return None


def _fix_C04_n50_exceeds_ph_limit(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Set n50 to 0.3 (conservative PH target)."""
    old = bd.get("n50", 0.6)
    bd["n50"] = 0.3
    return {
        "rule_id": "C04",
        "applied": True,
        "old_value": old,
        "new_value": 0.3,
        "confidence": CONFIDENCE_HIGH,
        "rationale": "Reduced airtightness n50 from {} to 0.3 h⁻¹ — the PH target. "
                      "For modular construction, factory blower-door testing can verify this.".format(old),
    }


def _fix_C05_overheating_exceeds(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Overheating — needs design changes (shading, thermal mass, ventilation)."""
    return None  # LOW: multi-lever, needs optimizer


def _fix_C06_per_exceeds_classic(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """PER exceeds Classic — needs optimization (PV, heat pump, or envelope)."""
    return None


def _fix_C07_per_exceeds_plus(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """PER exceeds Plus — needs optimization."""
    return None


def _fix_D01_no_thermal_bridges(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Add perimeter thermal bridges from the junction catalog."""
    bridges = bd.get("thermal_bridges", None)
    if bridges is None:
        bd["thermal_bridges"] = []
        bridges = bd["thermal_bridges"]

    # Determine perimeter length from building geometry
    tfa = float(bd.get("treated_floor_area", 100))
    # Rough estimate: assume a square floor plan
    side = tfa ** 0.5
    perimeter = 4 * side

    # Count windows for perimeter bridges
    windows = bd.get("windows", [])
    total_win_perimeter = 0.0
    for w in windows:
        area = float(w.get("area", 0))
        if area > 0:
            # Rough: assume window is 1.5m wide, so perimeter ≈ 2*(width+height)
            # Estimate width from area assuming 1.5m height
            w_width = area / 1.5
            w_perimeter = 2 * (w_width + 1.5)
            total_win_perimeter += w_perimeter

    # Try to get psi values from junction catalog
    psi_wall_floor = 0.08   # default: module_vertical_timber
    psi_window = 0.04       # typical window perimeter
    try:
        from .junction_catalog import load_catalog, filter_by_type
        catalog = load_catalog()
        vertical = filter_by_type(catalog, "vertical")
        if vertical:
            psi_wall_floor = vertical[0].psi or 0.08

        floor_ceiling = filter_by_type(catalog, "floor_ceiling")
        floor_psi = floor_ceiling[0].psi if floor_ceiling else 0.06
    except Exception:
        floor_psi = 0.06

    added = []
    # Wall/floor junction
    bd["thermal_bridges"].append({
        "name": "Wall/floor junction (auto)",
        "psi": psi_wall_floor,
        "length": round(perimeter, 1),
    })
    added.append(f"wall/floor junction (psi={psi_wall_floor}, L={perimeter:.0f}m)")

    # Window perimeters
    if total_win_perimeter > 0:
        bd["thermal_bridges"].append({
            "name": "Window perimeters (auto)",
            "psi": psi_window,
            "length": round(total_win_perimeter, 1),
        })
        added.append(f"window perimeters (psi={psi_window}, L={total_win_perimeter:.0f}m)")

    # Wall/roof junction
    bd["thermal_bridges"].append({
        "name": "Wall/roof junction (auto)",
        "psi": floor_psi,
        "length": round(perimeter, 1),
    })
    added.append(f"wall/roof junction (psi={floor_psi}, L={perimeter:.0f}m)")

    return {
        "rule_id": "D01",
        "applied": True,
        "old_value": "empty list",
        "new_value": ", ".join(added),
        "confidence": CONFIDENCE_HIGH,
        "rationale": f"Added {len(added)} thermal bridge(s) from junction catalog: {', '.join(added)}. "
                      "Lengths estimated from TFA geometry; adjust after detailed junction take-off.",
    }


def _fix_D02_single_orientation(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Single orientation — cannot auto-fix geometry."""
    return None  # LOW: needs manual redistribution


def _fix_D03_floor_not_ground_coupled(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Set floor boundary to 'ground'."""
    fixed_any = False
    for c in bd.get("opaque_components", []):
        role = str(c.get("name", "")).lower()
        if any(kw in role for kw in ("floor", "boden", "slab", "sohle")):
            old = str(c.get("boundary", ""))
            if old in ("exterior", ""):
                c["boundary"] = "ground"
                fixed_any = True
    if not fixed_any:
        return None
    return {
        "rule_id": "D03",
        "applied": True,
        "old_value": "exterior or unset",
        "new_value": "ground",
        "confidence": CONFIDENCE_HIGH,
        "rationale": "Set floor boundary to 'ground'. The engine applies ISO 13370 slab-on-ground "
                      "reduction factor, typically reducing the effective U-value by 30–60%.",
    }


def _fix_D04_mvhr_bypass_missing(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """MVHR bypass missing — flag for manual, but note the suggestion."""
    return None  # LOW: metadata change, not a building-dict field


def _fix_D05_pv_not_modeled(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Add PV at 30 W/m² TFA."""
    tfa = float(bd.get("treated_floor_area", 100))
    if tfa <= 0:
        return None
    pv_kwh = 30.0 * tfa  # 30 kWh/a per m² TFA (W/m² → kWh/m²·a proxy)
    old = bd.get("pv_generation", 0.0)
    bd["pv_generation"] = round(pv_kwh, 1)
    return {
        "rule_id": "D05",
        "applied": True,
        "old_value": old,
        "new_value": round(pv_kwh, 1),
        "confidence": CONFIDENCE_HIGH,
        "rationale": f"Added PV generation of {pv_kwh:.0f} kWh/a (~30 W/m² TFA × {tfa:.0f} m²). "
                      "This is an initial estimate; size the array based on available roof area "
                      "and local irradiation.",
    }


def _fix_D06_window_wall_ratio_extreme(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Extreme window-to-wall ratio — flag for manual review."""
    return None  # LOW: needs geometry change


def _fix_D07_thermal_mass_low(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Raise specific heat capacity to 84 (PHPP standard)."""
    old = bd.get("spec_heat_capacity", 84.0)
    bd["spec_heat_capacity"] = 84.0
    return {
        "rule_id": "D07",
        "applied": True,
        "old_value": old,
        "new_value": 84.0,
        "confidence": CONFIDENCE_MEDIUM,
        "rationale": "Set specific heat capacity to 84 Wh/(m²·K) — the PHPP standard value for "
                      "medium-weight construction. This increases thermal mass buffering.",
    }


def _fix_D08_no_shading_high_cooling(bd: dict, f: ErrorFinding) -> Optional[dict]:
    """Apply strong shading defaults for cooling-dominated scenarios."""
    windows = bd.get("windows", [])
    if not windows:
        return None
    applied_count = 0
    for w in windows:
        if float(w.get("shading_factor", 1.0)) >= 0.99:
            w["shading_factor"] = 0.5   # strong movable shading for cooling climates
            applied_count += 1
        if float(w.get("shading_horizon", 1.0)) >= 0.99:
            w["shading_horizon"] = 0.8
        if float(w.get("shading_overhang", 1.0)) >= 0.99:
            w["shading_overhang"] = 0.7
        if float(w.get("shading_reveal", 1.0)) >= 0.99:
            w["shading_reveal"] = 0.9
    if applied_count == 0:
        return None
    return {
        "rule_id": "D08",
        "applied": True,
        "old_value": "all 1.0",
        "new_value": "shading_factor=0.5, horizon=0.8, overhang=0.7, reveal=0.9",
        "confidence": CONFIDENCE_HIGH,
        "rationale": f"Applied strong shading to {applied_count} window(s) for cooling-dominated climate. "
                      "External shading is the most effective cooling lever (30–50% reduction).",
    }


# ── Fix dispatch table ──────────────────────────────────────────────────────────

_FIX_MAP: Dict[str, callable] = {
    "A01": _fix_A01_tfa_not_entered,
    "A02": _fix_A02_climate_not_selected,
    "A03": _fix_A03_n50_default,
    "A04": _fix_A04_mvhr_missing,
    "A05": _fix_A05_window_area_zero,
    "A06": _fix_A06_internal_gains_default,
    "A07": _fix_A07_dhw_default,
    "A08": _fix_A08_shading_default,
    "B01": _fix_B01_wall_u_too_high,
    "B02": _fix_B02_roof_u_too_high,
    "B03": _fix_B03_floor_u_too_high,
    "B04": _fix_B04_window_u_too_high,
    "B05": _fix_B05_g_value_too_low,
    "B06": _fix_B06_negative_area,
    "B07": _fix_B07_zero_area_component,
    "B08": _fix_B08_tfa_implausibly_small,
    "B09": _fix_B09_tfa_implausibly_large,
    "C01": _fix_C01_heating_exceeds,
    "C02": _fix_C02_cooling_exceeds,
    "C03": _fix_C03_heating_load_exceeds,
    "C04": _fix_C04_n50_exceeds_ph_limit,
    "C05": _fix_C05_overheating_exceeds,
    "C06": _fix_C06_per_exceeds_classic,
    "C07": _fix_C07_per_exceeds_plus,
    "D01": _fix_D01_no_thermal_bridges,
    "D02": _fix_D02_single_orientation,
    "D03": _fix_D03_floor_not_ground_coupled,
    "D04": _fix_D04_mvhr_bypass_missing,
    "D05": _fix_D05_pv_not_modeled,
    "D06": _fix_D06_window_wall_ratio_extreme,
    "D07": _fix_D07_thermal_mass_low,
    "D08": _fix_D08_no_shading_high_cooling,
    # ── Category E: formula/integrity errors (manual review only) ─────────
    "E01": lambda bd, f: None,  # formula errors — must fix in workbook
    "E02": lambda bd, f: None,  # circular references — must fix in workbook
    "E03": lambda bd, f: None,  # user-defined components — manual certification review
    "E04": lambda bd, f: None,  # zero-area envelope — must fix geometry in workbook
    "E05": lambda bd, f: None,  # macro warning — must re-open workbook with macros
}


def auto_fix(building: dict, findings: List[ErrorFinding]) -> Dict[str, Any]:
    """Apply automatic fixes to a building for each detected error finding.

    Returns a fixed copy of the building dict plus a list of all fix outcomes.
    Errors not in the fix catalog (or with insufficient confidence for auto-apply)
    are reported as ``applied=False`` with a ``suggested`` flag.

    Parameters
    ----------
    building : dict
        The building dict to fix (not mutated — a deep copy is operated on).
    findings : list of ErrorFinding
        The detected errors returned by ``scan_building()``.

    Returns
    -------
    dict
        ``{building, fixes, summary}`` where:
        - **building** is the fixed building dict
        - **fixes** is a list of ``{rule_id, applied, old_value, new_value,
          confidence, rationale}`` for every finding
        - **summary** counts auto-applied vs suggested vs flagged fixes
    """
    bd = copy.deepcopy(building)
    fixes: List[Dict[str, Any]] = []
    auto_count = 0
    suggested_count = 0
    flagged_count = 0

    for finding in findings:
        fix_fn = _FIX_MAP.get(finding.id)
        if fix_fn is None:
            # No fix registered for this rule
            fixes.append({
                "rule_id": finding.id,
                "applied": False,
                "confidence": CONFIDENCE_LOW,
                "old_value": finding.detected_value,
                "new_value": None,
                "rationale": "No automatic fix available for this error type.",
            })
            flagged_count += 1
            continue

        try:
            result = fix_fn(bd, finding)
        except Exception:
            log.exception("Auto-fix for rule %s failed", finding.id)
            result = None

        if result is None:
            # Fix function declined — categorize based on finding confidence
            is_low = finding.confidence == CONFIDENCE_LOW
            fixes.append({
                "rule_id": finding.id,
                "applied": False,
                "confidence": finding.confidence,
                "old_value": finding.detected_value,
                "new_value": None,
                "rationale": (finding.fix_suggestion or "Manual review recommended."),
                "suggested": not is_low,
                "flagged": is_low,
            })
            if is_low:
                flagged_count += 1
            else:
                suggested_count += 1
        else:
            fixes.append(result)
            if result["confidence"] == CONFIDENCE_HIGH:
                auto_count += 1
            elif result["confidence"] == CONFIDENCE_MEDIUM:
                suggested_count += 1
            else:
                flagged_count += 1

    return {
        "building": bd,
        "fixes": fixes,
        "summary": {
            "total_findings": len(findings),
            "auto_applied": auto_count,
            "suggested": suggested_count,
            "flagged": flagged_count,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════════
# S15-04: Error report generator
# ═══════════════════════════════════════════════════════════════════════════════

_CATEGORY_LABELS = {
    "A": "Missing / Default Values",
    "B": "Physically Implausible Values",
    "C": "Certification Failures",
    "D": "Modeling Errors",
    "E": "Formula & Integrity Errors",
}

_SEVERITY_ORDER = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 1, SEVERITY_LOW: 2}
_SEVERITY_LABEL = {
    SEVERITY_HIGH: "High",
    SEVERITY_MEDIUM: "Medium",
    SEVERITY_LOW: "Low",
}


def generate_error_report(findings: List[ErrorFinding],
                          building_summary: Optional[dict] = None,
                          fix_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Generate a structured error report dict.

    Parameters
    ----------
    findings : list of ErrorFinding
        Detected errors from ``scan_building()``.
    building_summary : dict, optional
        Output of ``_building_summary()`` — includes TFA, component counts, avg U-values.
    fix_result : dict, optional
        Output of ``auto_fix()`` — if provided, the report includes an auto-fix summary.

    Returns
    -------
    dict
        Structured report with sections for summary, category breakdown, per-error
        detail, and (optionally) auto-fix summary.
    """
    by_severity = {SEVERITY_HIGH: 0, SEVERITY_MEDIUM: 0, SEVERITY_LOW: 0}
    by_category: Dict[str, int] = {}
    for f in findings:
        by_severity[f.severity] = by_severity.get(f.severity, 0) + 1
        by_category[f.category] = by_category.get(f.category, 0) + 1

    # Build per-error detail
    errors = []
    for f in findings:
        err = {
            "id": f.id,
            "category": f.category,
            "category_label": _CATEGORY_LABELS.get(f.category, f.category),
            "severity": f.severity,
            "severity_label": _SEVERITY_LABEL.get(f.severity, f.severity),
            "description": f.description,
            "detected_value": str(f.detected_value) if f.detected_value is not None else None,
            "expected_range": f.expected_range,
            "fix_suggestion": f.fix_suggestion,
            "confidence": f.confidence,
        }
        errors.append(err)

    # Category breakdown with per-category error lists
    categories = []
    for cat in sorted(by_category, key=lambda c: _SEVERITY_ORDER.get(
            next((f.severity for f in findings if f.category == c), SEVERITY_LOW), 9)):
        cat_findings = [e for e in errors if e["category"] == cat]
        cat_high = sum(1 for e in cat_findings if e["severity"] == SEVERITY_HIGH)
        cat_med = sum(1 for e in cat_findings if e["severity"] == SEVERITY_MEDIUM)
        cat_low = sum(1 for e in cat_findings if e["severity"] == SEVERITY_LOW)
        categories.append({
            "category": cat,
            "label": _CATEGORY_LABELS.get(cat, cat),
            "count": len(cat_findings),
            "high": cat_high,
            "medium": cat_med,
            "low": cat_low,
            "errors": cat_findings,
        })

    report: Dict[str, Any] = {
        "title": "PHPP Error Scan Report",
        "summary": {
            "total_errors": len(findings),
            "high": by_severity.get(SEVERITY_HIGH, 0),
            "medium": by_severity.get(SEVERITY_MEDIUM, 0),
            "low": by_severity.get(SEVERITY_LOW, 0),
            "categories_affected": len(by_category),
        },
        "categories": categories,
        "errors": errors,
    }

    if building_summary:
        report["building_summary"] = building_summary

    if fix_result:
        fs = fix_result.get("summary", {})
        applied = [f for f in fix_result.get("fixes", []) if f.get("applied")]
        not_applied = [f for f in fix_result.get("fixes", []) if not f.get("applied")]
        report["auto_fix_summary"] = {
            "auto_applied": fs.get("auto_applied", 0),
            "suggested": fs.get("suggested", 0),
            "flagged": fs.get("flagged", 0),
            "applied_fixes": applied,
            "pending_review": not_applied,
        }

    return report


def generate_error_report_html(findings: List[ErrorFinding],
                               building_summary: Optional[dict] = None,
                               fix_result: Optional[Dict[str, Any]] = None) -> str:
    """Generate a self-contained HTML error report suitable for artifact rendering.

    The HTML uses inline styles (no external CSS) so it renders correctly inside
    the copilot chat artifact panel.  Includes a summary hero, severity-colored
    category breakdown, per-error detail cards, and an auto-fix summary when
    *fix_result* is provided.

    Parameters
    ----------
    findings : list of ErrorFinding
    building_summary : dict, optional
    fix_result : dict, optional

    Returns
    -------
    str
        Complete HTML document as a string.
    """
    report = generate_error_report(findings, building_summary, fix_result)

    # ── severity badge color ──────────────────────────────────────────────────
    def _sev_color(sev: str) -> str:
        if sev == SEVERITY_HIGH:
            return "#dc2626"     # red
        if sev == SEVERITY_MEDIUM:
            return "#f59e0b"     # amber
        return "#3b82f6"         # blue (low)

    def _sev_bg(sev: str) -> str:
        if sev == SEVERITY_HIGH:
            return "#fef2f2"
        if sev == SEVERITY_MEDIUM:
            return "#fffbeb"
        return "#eff6ff"

    # ── build HTML ────────────────────────────────────────────────────────────
    parts = []
    parts.append("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PHPP Error Scan Report</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
         background: #f8fafc; color: #1e293b; line-height: 1.6; padding: 2rem; }
  .container { max-width: 900px; margin: 0 auto; }
  h1 { font-size: 1.75rem; margin-bottom: 0.25rem; }
  h2 { font-size: 1.25rem; margin: 2rem 0 1rem; border-bottom: 2px solid #e2e8f0; padding-bottom: 0.5rem; }
  h3 { font-size: 1rem; margin: 1.25rem 0 0.5rem; }
  .subtitle { color: #64748b; font-size: 0.9rem; margin-bottom: 1.5rem; }
  .hero { display: flex; gap: 1rem; margin-bottom: 2rem; flex-wrap: wrap; }
  .stat { background: #fff; border-radius: 12px; padding: 1.25rem 1.5rem; flex: 1; min-width: 120px;
           box-shadow: 0 1px 3px rgba(0,0,0,0.08); text-align: center; }
  .stat .num { font-size: 2rem; font-weight: 700; }
  .stat .label { font-size: 0.8rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.05em; }
  .cat-card { background: #fff; border-radius: 12px; padding: 1.25rem 1.5rem; margin-bottom: 1rem;
              box-shadow: 0 1px 3px rgba(0,0,0,0.08); }
  .cat-card h3 { margin-top: 0; }
  .badge { display: inline-block; padding: 0.15rem 0.6rem; border-radius: 999px; font-size: 0.75rem;
           font-weight: 600; color: #fff; margin-right: 0.4rem; }
  .error-item { padding: 0.75rem 0; border-bottom: 1px solid #f1f5f9; }
  .error-item:last-child { border-bottom: none; }
  .error-id { font-weight: 700; font-size: 0.85rem; margin-right: 0.5rem; }
  .error-desc { margin: 0.3rem 0; font-size: 0.9rem; }
  .error-meta { font-size: 0.78rem; color: #64748b; }
  .error-meta span { margin-right: 1rem; }
  .fix-box { background: #f0fdf4; border-left: 3px solid #22c55e; padding: 0.5rem 0.75rem;
             margin-top: 0.4rem; border-radius: 0 6px 6px 0; font-size: 0.82rem; }
  .fix-box.failed { background: #fff7ed; border-left-color: #f97316; }
  .fix-box.flagged { background: #f8fafc; border-left-color: #94a3b8; }
  .summary-table { width: 100%; border-collapse: collapse; margin: 1rem 0; font-size: 0.9rem; }
  .summary-table td, .summary-table th { padding: 0.5rem 0.75rem; border-bottom: 1px solid #e2e8f0; text-align: left; }
  .summary-table th { font-weight: 600; color: #475569; }
  .disclaimer { margin-top: 2.5rem; padding: 1rem; background: #fefce8; border-radius: 8px;
                font-size: 0.8rem; color: #854d0e; }
  .section-header { display: flex; justify-content: space-between; align-items: baseline; }
</style>
</head>
<body>
<div class="container">
""")

    s = report["summary"]
    parts.append(f"<h1>{report['title']}</h1>")
    parts.append(f'<p class="subtitle">Design-stage estimate — not a certification. '
                 f'Generated by the Passive House Copilot error scanner.</p>')

    # ── Hero stats ───────────────────────────────────────────────────────────
    parts.append('<div class="hero">')
    parts.append(f'<div class="stat"><div class="num" style="color:#dc2626">{s["high"]}</div>'
                 f'<div class="label">High Severity</div></div>')
    parts.append(f'<div class="stat"><div class="num" style="color:#f59e0b">{s["medium"]}</div>'
                 f'<div class="label">Medium Severity</div></div>')
    parts.append(f'<div class="stat"><div class="num" style="color:#3b82f6">{s["low"]}</div>'
                 f'<div class="label">Low Severity</div></div>')
    parts.append(f'<div class="stat"><div class="num">{s["total_errors"]}</div>'
                 f'<div class="label">Total Findings</div></div>')
    parts.append('</div>')

    # ── Building summary table ───────────────────────────────────────────────
    if building_summary:
        parts.append('<h2>Building Summary</h2>')
        parts.append('<table class="summary-table">')
        bs = building_summary
        rows = [
            ("Treated Floor Area", f"{bs.get('treated_floor_area_m2', '—')} m²"),
            ("Opaque Components", str(bs.get("opaque_components", "—"))),
            ("Windows", str(bs.get("windows", "—"))),
            ("Thermal Bridges", str(bs.get("thermal_bridges", "—"))),
            ("Total Window Area", f"{bs.get('total_window_area_m2', '—')} m²"),
            ("Window-to-Envelope Ratio", f"{bs.get('window_to_envelope_ratio_pct', '—')}%"),
            ("Avg Wall U", f"{bs.get('avg_wall_u', '—')} W/(m²·K)" if bs.get('avg_wall_u') else "—"),
            ("Avg Roof U", f"{bs.get('avg_roof_u', '—')} W/(m²·K)" if bs.get('avg_roof_u') else "—"),
            ("Avg Floor U", f"{bs.get('avg_floor_u', '—')} W/(m²·K)" if bs.get('avg_floor_u') else "—"),
            ("Avg Window U", f"{bs.get('avg_window_u', '—')} W/(m²·K)" if bs.get('avg_window_u') else "—"),
            ("Airtightness n50", f"{bs.get('airtightness_n50', '—')} /h"),
            ("MVHR Effectiveness", f"{bs.get('hrv_effective', '—')}" if bs.get('hrv_effective') else "—"),
        ]
        for label, val in rows:
            parts.append(f"<tr><th>{label}</th><td>{val}</td></tr>")
        parts.append('</table>')

    # ── Auto-fix summary ─────────────────────────────────────────────────────
    if fix_result:
        afs = report.get("auto_fix_summary", {})
        parts.append('<h2>Auto-Fix Summary</h2>')
        parts.append('<div class="hero">')
        parts.append(f'<div class="stat"><div class="num" style="color:#22c55e">{afs.get("auto_applied", 0)}</div>'
                     f'<div class="label">Auto-Applied</div></div>')
        parts.append(f'<div class="stat"><div class="num" style="color:#f59e0b">{afs.get("suggested", 0)}</div>'
                     f'<div class="label">Suggested</div></div>')
        parts.append(f'<div class="stat"><div class="num" style="color:#64748b">{afs.get("flagged", 0)}</div>'
                     f'<div class="label">Flagged for Review</div></div>')
        parts.append('</div>')

        # Applied fixes detail
        applied = afs.get("applied_fixes", [])
        if applied:
            parts.append('<h3>Applied Fixes</h3>')
            for fix in applied:
                conf_color = "#22c55e" if fix.get("confidence") == CONFIDENCE_HIGH else "#f59e0b"
                parts.append(f'<div class="fix-box">'
                             f'<strong>{fix["rule_id"]}</strong>: '
                             f'{fix.get("old_value")} → <strong>{fix.get("new_value")}</strong> '
                             f'<span class="badge" style="background:{conf_color}">{fix.get("confidence", "")}</span>'
                             f'<div style="font-size:0.8rem;color:#475569;margin-top:0.2rem;">'
                             f'{fix.get("rationale", "")}</div></div>')

        # Flagged for review
        pending = afs.get("pending_review", [])
        if pending:
            parts.append('<h3>Pending Review</h3>')
            for fix in pending:
                parts.append(f'<div class="fix-box failed">'
                             f'<strong>{fix["rule_id"]}</strong>: {fix.get("rationale", "Manual review needed.")}'
                             f'</div>')

    # ── Category breakdown ───────────────────────────────────────────────────
    parts.append('<h2>Findings by Category</h2>')
    for cat in report["categories"]:
        badge_html = ""
        if cat["high"]:
            badge_html += f'<span class="badge" style="background:#dc2626">{cat["high"]} HIGH</span> '
        if cat["medium"]:
            badge_html += f'<span class="badge" style="background:#f59e0b">{cat["medium"]} MED</span> '
        if cat["low"]:
            badge_html += f'<span class="badge" style="background:#3b82f6">{cat["low"]} LOW</span> '

        parts.append(f'<div class="cat-card">'
                     f'<div class="section-header"><h3>Category {cat["category"]}: {cat["label"]}</h3>'
                     f'<div>{badge_html}</div></div>')

        for err in cat["errors"]:
            sev_color = _sev_color(err["severity"])
            sev_bg = _sev_bg(err["severity"])
            parts.append(f'<div class="error-item" style="background:{sev_bg};padding:0.6rem 0.75rem;'
                         f'border-radius:6px;margin:0.3rem 0;">'
                         f'<span class="error-id" style="color:{sev_color}">{err["id"]}</span>'
                         f'<span class="badge" style="background:{sev_color}">{err["severity_label"]}</span>'
                         f'<span class="badge" style="background:#94a3b8">{err["confidence"]}</span>'
                         f'<div class="error-desc">{err["description"]}</div>'
                         f'<div class="error-meta">'
                         f'<span>Detected: <code>{err.get("detected_value") or "—"}</code></span>'
                         f'<span>Expected: {err.get("expected_range") or "—"}</span>'
                         f'</div>')
            if err.get("fix_suggestion"):
                parts.append(f'<div style="font-size:0.82rem;color:#475569;margin-top:0.2rem;">'
                             f'Suggestion: {err["fix_suggestion"]}</div>')
            parts.append('</div>')

        parts.append('</div>')

    # ── Disclaimer ───────────────────────────────────────────────────────────
    parts.append('<div class="disclaimer">'
                 'Design-stage estimate from the Passive House Copilot error scanner — not a certification. '
                 'All findings are advisory; the certifier makes the final call. '
                 'Review HIGH-severity items before proceeding to detailed design.</div>')

    parts.append('</div></body></html>')
    return "\n".join(parts)


# ═══════════════════════════════════════════════════════════════════════════════
# S15-01 (continued): workbook diff helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _diff_component_lists(before_list: list, after_list: list,
                          scope: str) -> List[Dict[str, Any]]:
    """Diff two lists of components (opaque, windows, or thermal bridges).

    Matches by name where possible, falling back to position-based comparison.
    """
    patterns: List[Dict[str, Any]] = []

    # Build name-indexed lookups
    before_by_name: Dict[str, dict] = {}
    for c in before_list:
        name = str(c.get("name", "")).strip()
        if name:
            before_by_name[name] = c

    after_by_name: Dict[str, dict] = {}
    for c in after_list:
        name = str(c.get("name", "")).strip()
        if name:
            after_by_name[name] = c

    # Fields to compare per component type
    if scope == "opaque":
        fields = [
            ("area", "Area"),
            ("u_value", "U-value"),
            ("boundary", "Boundary"),
            ("orientation", "Orientation"),
            ("absorptivity", "Absorptivity"),
        ]
    elif scope == "window":
        fields = [
            ("area", "Area"),
            ("u_installed", "U-installed"),
            ("g_value", "g-value"),
            ("frame_fraction", "Frame fraction"),
            ("orientation", "Orientation"),
            ("shading_factor", "Shading factor"),
        ]
    else:  # thermal_bridge
        fields = [
            ("psi", "Psi"),
            ("length", "Length"),
        ]

    # Compare matched components
    all_names = set(before_by_name) | set(after_by_name)
    for name in sorted(all_names):
        before_comp = before_by_name.get(name)
        after_comp = after_by_name.get(name)

        if before_comp is None:
            patterns.append({
                "field": name,
                "label": name,
                "scope": scope,
                "before": None,
                "after": "present",
                "change_type": "added",
            })
            continue
        if after_comp is None:
            patterns.append({
                "field": name,
                "label": name,
                "scope": scope,
                "before": "present",
                "after": None,
                "change_type": "removed",
            })
            continue

        for field, label in fields:
            bv = before_comp.get(field)
            av = after_comp.get(field)
            if _values_differ(bv, av):
                patterns.append({
                    "field": field,
                    "label": f"{name}.{label}",
                    "scope": scope,
                    "before": bv,
                    "after": av,
                    "change_type": _classify_change(field, bv, av),
                })

    # Handle case where names don't match — position-based fallback for unnamed
    if not before_by_name and not after_by_name:
        max_len = max(len(before_list), len(after_list))
        for i in range(max_len):
            bc = before_list[i] if i < len(before_list) else None
            ac = after_list[i] if i < len(after_list) else None
            if bc is None:
                patterns.append({
                    "field": f"[{i}]",
                    "label": f"Component #{i + 1}",
                    "scope": scope,
                    "before": None,
                    "after": "present",
                    "change_type": "added",
                })
                continue
            if ac is None:
                patterns.append({
                    "field": f"[{i}]",
                    "label": f"Component #{i + 1}",
                    "scope": scope,
                    "before": "present",
                    "after": None,
                    "change_type": "removed",
                })
                continue
            for field, label in fields:
                bv = bc.get(field)
                av = ac.get(field)
                if _values_differ(bv, av):
                    patterns.append({
                        "field": field,
                        "label": f"#{i + 1}.{label}",
                        "scope": scope,
                        "before": bv,
                        "after": av,
                        "change_type": _classify_change(field, bv, av),
                    })

    return patterns
