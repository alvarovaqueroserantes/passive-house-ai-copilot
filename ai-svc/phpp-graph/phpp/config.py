"""Central configuration: paths, BODYE certification limits, KPI coordinates,
taxonomy categories, and diagnostic rule definitions.

This module is the single source of truth for constants shared across the
physics engine, compliance verifier, optimizer, and API layer.
"""
from __future__ import annotations

from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
#: The licensed test workbooks live at the repo root, not under this package.
#: ``parents[3]`` = ai-svc/phpp-graph/phpp/config.py -> repo root. Kept out of git
#: and the image (.dockerignore excludes *.xlsx), so a checkout provides them at
#: testdata/phpp/ (see ai-svc/tests/workbooks.py).
DATA_DIR = Path(__file__).resolve().parents[3] / "testdata" / "phpp"
WEB_DIR = REPO_ROOT / "web"

WORKBOOK_EMPTY = DATA_DIR / "PHPP_EN_V10.6_Variants_Empty.xlsx"
WORKBOOK_REFERENCE = DATA_DIR / "PHPP_EN_V10.6_Variants_AKTUELL.xlsx"


# ---------------------------------------------------------------------------
# Graph / taxonomy
# ---------------------------------------------------------------------------
class Taxonomy:
    """Three-tier cell taxonomy (LAW 2)."""

    CATEGORY_A = "CATEGORY_A"  # mandatory minimum inputs (in-degree 0, no default)
    CATEGORY_B = "CATEGORY_B"  # contextual / regional defaults (in-degree 0, overridable)
    CATEGORY_C = "CATEGORY_C"  # inferred equational cells (in-degree > 0, read-only)

    # Structural classification derived from graph degree
    LEAF_INPUT = "LEAF_INPUT"
    INTERMEDIATE = "INTERMEDIATE"
    TARGET_KPI = "TARGET_KPI"


TAXONOMY_COLORS = {
    Taxonomy.LEAF_INPUT: "#2a9d8f",
    Taxonomy.INTERMEDIATE: "#457b9d",
    Taxonomy.TARGET_KPI: "#e76f51",
}

# ---------------------------------------------------------------------------
# KPI coordinate map (resolved from Output_* named ranges in the real workbook)
# ---------------------------------------------------------------------------
KPI_MAP = {
    "specific_heating_demand": {          # q_h   (kWh/(m2a))
        "label": "Specific Space Heating Demand",
        "coordinate": "Verification!I36",
        "unit": "kWh/(m2a)",
        "limit": 15.0,
        "compare": "<=",
    },
    "peak_heating_load": {                # P_h   (W/m2)
        "label": "Peak Heating Load",
        "coordinate": "Verification!I37",
        "unit": "W/m2",
        "limit": 10.0,
        "compare": "<=",
    },
    "cooling_demand": {                   # q_c   (kWh/(m2a))
        "label": "Specific Cooling Demand",
        "coordinate": "Verification!I39",
        "unit": "kWh/(m2a)",
        "limit": 15.0,
        "compare": "<=",
    },
    "overheating_frequency": {            # f_overheat  (%)
        "label": "Overheating Frequency",
        "coordinate": "Verification!I40",
        "unit": "%",
        "limit": 10.0,
        "compare": "<=",
    },
    "airtightness_n50": {                 # n50  (1/h)
        "label": "Pressurization Airtightness (n50)",
        "coordinate": "Verification!I43",
        "unit": "1/h",
        "limit": 0.60,
        "compare": "<=",
    },
    "per_demand": {                       # PER  (kWh/(m2a))
        "label": "Primary Energy Renewable (PER)",
        "coordinate": "Verification!I55",
        "unit": "kWh/(m2a)",
        "limit": 60.0,
        "compare": "<=",
    },
    "primary_energy": {                   # PE  (kWh/(m2a))
        "label": "Primary Energy Value",
        "coordinate": "Verification!I53",
        "unit": "kWh/(m2a)",
        "limit": None,
        "compare": "<=",
    },
    "energy_reference_area": {            # EBF (m2)
        "label": "Energy Reference Floor Area",
        "coordinate": "Verification!I35",
        "unit": "m2",
        "limit": None,
        "compare": "<=",
    },
    "envelope_avg_u": {                   # average envelope U (W/m2K)
        "label": "Average Envelope U-value",
        "coordinate": "Areas!P29",
        "unit": "W/(m2K)",
        "limit": None,
        "compare": "<=",
    },
}

# Ordered keys for display
KPI_ORDER = [
    "specific_heating_demand",
    "peak_heating_load",
    "cooling_demand",
    "overheating_frequency",
    "airtightness_n50",
    "per_demand",
    "primary_energy",
]

# ---------------------------------------------------------------------------
# Optimization safeguard bounds (Phase 4, OPT_SAFE_*)
# ---------------------------------------------------------------------------
SAFEGUARDS = {
    "max_insulation_thickness_m": 0.40,
    "min_glazing_g_value": 0.30,
    "max_hr_efficiency": 0.93,
    "min_airtightness_n50": 0.20,
    "max_iterations": 15,
    "window_uw_max": 0.85,
}

# ---------------------------------------------------------------------------
# Diagnostic rule definitions (VENT_*, WIN_*, SHAD_*, ERR_*, OPT_*)
# Each rule: id -> dict(severity, condition doc, message template)
# ---------------------------------------------------------------------------
DIAGNOSTIC_RULES = {
    "VENT_01": {
        "severity": "CRITICAL",
        "message": "Airtightness: the n50 value is larger than 0.6. Written "
        "confirmation of leakage detection should be submitted for EnerPhit certification.",
    },
    "VENT_02": {
        "severity": "WARNING",
        "message": "Minimum air change rate of 0.3 1/h has not been achieved.",
    },
    "VENT_03": {
        "severity": "CRITICAL",
        "message": "An exhaust air system or window ventilation was selected. At "
        "the same time, supply airflow rates were entered in 'Addl. Vent'. That contradicts itself.",
    },
    "VENT_04": {
        "severity": "WARNING",
        "message": "An excellent level of airtightness has been set. Is this correct?",
    },
    "VENT_05": {
        "severity": "WARNING",
        "message": "The standard value of 0.07 was not used for the wind protection coefficient. Is this correct?",
    },
    "VENT_06": {
        "severity": "CRITICAL",
        "message": "The calculated room height does not correspond to the mean room height from the 'Addl vent' worksheet.",
    },
    "WIN_01": {
        "severity": "WARNING",
        "message": "There are windows with 0 as quantity. Is that intentional?",
    },
    "WIN_02": {
        "severity": "CRITICAL",
        "message": "A different number of rows has been inserted in the 'Windows' and 'Shading' worksheets.",
    },
    "WIN_03": {
        "severity": "WARNING",
        "message": "An extremely small window/door installation thermal bridge value [W/mk] has been given. Please check.",
    },
    "WIN_04": {
        "severity": "CRITICAL",
        "message": "Attention: The comfort is not maintained (due to windows).",
    },
    "SHAD_01": {
        "severity": "WARNING",
        "message": "Shading from the horizon and wind protection coefficient ('Ventilation' worksheet) do not match.",
    },
    "SHAD_02": {
        "severity": "WARNING",
        "message": "There are windows for which shading at the lateral reveal has been entered, but no shading at the upper reveal has been entered.",
    },
}

# ---------------------------------------------------------------------------
# Specialist agent registry (Phase 2 boundary & authority matrix)
# ---------------------------------------------------------------------------
AGENT_REGISTRY = {
    "areas": {
        "class": "AreasSpecialistAgent",
        "worksheets": ["Areas"],
        "role": "Envelope geometry, Treated Floor Area (A_TFA).",
    },
    "u_values": {
        "class": "UValuesSpecialistAgent",
        "worksheets": ["U-values", "U-List"],
        "role": "Opaque assembly thermal transmittance (U-values).",
    },
    "windows_shading": {
        "class": "WindowsShadingSpecialistAgent",
        "worksheets": ["Windows", "Shading"],
        "role": "Fenestration U_w, g-values, geometric shading (F_s).",
    },
    "ventilation": {
        "class": "VentilationSpecialistAgent",
        "worksheets": ["Ventilation", "Addl vent", "Addl vent 2"],
        "role": "Airflow balance, heat recovery, infiltration, fan power.",
    },
    "dhw": {
        "class": "DHWSpecialistAgent",
        "worksheets": ["DHW+Distribution", "SolarDHW"],
        "role": "Domestic hot water demand and distribution losses.",
    },
    "hp_per": {
        "class": "HPPerSpecialistAgent",
        "worksheets": ["HP", "HP Ground", "PER", "PV"],
        "role": "Heat pump SPF, PV yield, Primary Energy Renewable.",
    },
    "verification": {
        "class": "VerificationSpecialistAgent",
        "worksheets": ["Verification"],
        "role": "BODYE certification threshold evaluation (read-only).",
    },
}
