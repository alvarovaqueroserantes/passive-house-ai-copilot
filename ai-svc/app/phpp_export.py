"""
PHPP workbook export for the Platform platform.

Writes Platform Building designs back into PHPP 10 workbook templates so users
can open them in the certified PHPP tool for detailed analysis, certification
submission, or comparison with the Platform engine's design-stage estimates.

Architecture
------------
1. **Select** a PHPP template workbook (full PHPP 10, easyPH, or Variants).
2. **Reverse-map** Platform ``engine.Building`` fields to PHPP named ranges using the
   integration map at ``data/phpp_integration_map.json``.
3. **Write** scalar values, opaque-component arrays, window arrays, and thermal-bridge
   arrays to the corresponding named-range cells via openpyxl.
4. **Skip** OUTPUT named ranges (formula-calculated cells) — they are derived, not
   written.
5. **Mark** the exported workbook with Platform metadata (timestamp, version, source).

ISO 52016-1 / PHPP 10: the export maps Platform fields to the INPUT named ranges of
a standard PHPP 10 workbook.  After export, the workbook must be opened in PHPP
and recalculated (Ctrl+Alt+F9) to populate OUTPUT ranges from the written inputs.

References
----------
- ISO 52016-1: data model in ``engine.py``.
- PHPP 10 manual (BODYE, licensed) — named-range reference.
- ``data/phpp_integration_map.json`` — canonical named-range map.
- ``phpp_importer.py`` — reverse direction (PHPP→Platform), shares the mapping.
"""
from __future__ import annotations

import copy
import logging
import os
import re
import uuid
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("arx.phpp_export")

# ── Constants ──────────────────────────────────────────────────────────────────

# Path to PHPP template workbooks (course files).
# ai-svc/app/  →  ai-svc/  →  repo root  →  data/knowledge/raw/files_course/
_TEMPLATE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "knowledge" / "raw" / "files_course"

# Integration map path.
# ai-svc/app/  →  ai-svc/  →  repo root  →  data/phpp_integration_map.json
_INTEGRATION_MAP_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "phpp_integration_map.json"

# Output directory for exported workbooks.
# ai-svc/app/  →  ai-svc/  →  data/exports/
_EXPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "exports"

# Platform version label stamped into exports.
_PLATFORM_VERSION = "0.4.0"

# ── Template registry ───────────────────────────────────────────────────────────

# Known PHPP template files in the course materials.  Ranked by preference.
_PHPP_TEMPLATES: Dict[str, Dict[str, Any]] = {
    "phpp10_standard": {
        "file": "1st PHPP 10.xlsx",
        "label": "PHPP 10 (Standard)",
        "description": "Full PHPP 10 workbook — new-build residential, single-family default.",
        "building_types": ["new_build", "single_family", "residential"],
    },
    "phpp10_retrofit": {
        "file": "3rd PHPP 10.xlsx",
        "label": "PHPP 10 (Retrofit)",
        "description": "PHPP 10 workbook with EnerPHit retrofit settings pre-configured.",
        "building_types": ["retrofit", "enerphit", "renovation"],
    },
    "phpp10_multifamily": {
        "file": "4th PHPP 10.xlsx",
        "label": "PHPP 10 (Multi-Family)",
        "description": "PHPP 10 workbook for multi-family / apartment buildings.",
        "building_types": ["multi_family", "apartment", "large_residential"],
    },
}

# Fallback template when nothing better matches.
_FALLBACK_TEMPLATE = "phpp10_standard"


# ── Reverse field mapping (Platform → PHPP) ─────────────────────────────────────────

# Built from the integration map JSON at module load time.  Each entry maps an
# Platform dotted field path to a PHPP named-range name + write metadata.
#
# Categories:
#   scalar  — single-cell write (e.g. Nachweis_Innentemperatur → C24).
#   vector  — multi-row column write (e.g. Flaechen_Flaecheneingabe_a → P40:P140).
#   skip    — OUTPUT range; do NOT write (formula-calculated).
#   meta    — metadata key (not a direct PHPP field); written to metadata sheet.

# ── Platform → PHPP scalar reverse mappings ──────────────────────────────────────
# (Platform field path, PHPP named range, default value, unit hint)
_SCALAR_WRITE_MAP: List[Dict[str, Any]] = [
    # ── Verification sheet ──
    {"platform_field": "indoor_temp_heating",  "phpp_range": "Nachweis_Innentemperatur",
     "default": 20.0, "unit": "°C"},
    {"platform_field": "treated_floor_area",   "phpp_range": "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF",
     "default": 100.0, "unit": "m²"},
    {"platform_field": "n50",                   "phpp_range": "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel",
     "default": 0.6, "unit": "h⁻¹"},

    # ── Summer sheet ──
    {"platform_field": "indoor_temp_cooling",  "phpp_range": "Sommer_Uebertemperaturgrenze",
     "default": 25.0, "unit": "°C"},
    {"platform_field": "spec_heat_capacity",   "phpp_range": "Sommer_Spez_Kapazitaet",
     "default": 84.0, "unit": "Wh/(m²K)"},

    # ── Ventilation sheet ──
    {"platform_field": "hrv_effective",         "phpp_range": "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet",
     "default": 0.0, "unit": "%", "transform": "fraction_to_pct"},

    # ── Internal heat gains ──
    {"platform_field": "internal_gains",       "phpp_range": "IWQ_Interne_Waermegewinne",
     "default": 2.1, "unit": "W/m²"},
]

# ── Platform → PHPP opaque component vector mappings ────────────────────────────
# Writing order: these are parallel column ranges on the Areas sheet.
# All four opaque columns MUST start at the SAME row so the importer's absolute-
# row merge pairs name[i] with area[i]/u_value[i]. The PHPP named ranges are
# offset (name/group start at row 41, area/u_value at row 40), so writing them
# at their "natural" rows mis-pairs every component (the round-trip fidelity
# bug: ground floor loses its "ground" boundary and heating demand deviates
# >20%). We anchor EVERYTHING at row 41 — within all four ranges — so they align.
_OPAQUE_WRITE_MAP: Dict[str, Dict[str, Any]] = {
    "name": {
        "phpp_range": "Flaechen_Flaecheneingabe_Bauteil_Bezeichnung",
        "platform_attr": "name",
        "start_row": 41,
    },
    # Group/role: we write a synthetic PHPP group name from the boundary+role.
    "group": {
        "phpp_range": "Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe",
        "platform_attr": None,  # derived from boundary
        "start_row": 41,
    },
    # count = 1 per row; width = area; height = 1 → computed area = 1×area×1.
    "count": {
        "phpp_range": "Flaechen_Flaecheneingabe_Anzahl",
        "platform_attr": None,  # always 1
        "start_row": 41,
    },
    "dim_a": {
        "phpp_range": "Flaechen_Flaecheneingabe_a",
        "platform_attr": "area",   # width written as the area
        "start_row": 41,
    },
    "dim_b": {
        "phpp_range": "Flaechen_Flaecheneingabe_b",
        "platform_attr": None,  # always 1.0 (height)
        "start_row": 41,
    },
    # U-value is resolved via the Components-sheet catalog, referenced here by
    # "NNud-<name>" in the Bauteilaufbau column (not a direct numeric column).
    "assembly": {
        "phpp_range": "Flaechen_Flaecheneingabe_Bauteilaufbau",
        "platform_attr": None,  # built from the component id + name
        "start_row": 41,
    },
}

# ── Platform → PHPP window vector mappings ──────────────────────────────────────
_WINDOW_WRITE_MAP: Dict[str, Dict[str, Any]] = {
    "name": {
        "phpp_range": "Fenster_Bezeichnung_Pos",
        "platform_attr": "name",
        "start_row": 23,
    },
    "width": {
        "phpp_range": "Fenster_Rohbaumasze_Breite",
        "platform_attr": None,  # derived from area
        "start_row": 23,
    },
    "height": {
        "phpp_range": "Fenster_Rohbaumasze_Hoehe",
        "platform_attr": None,  # derived
        "start_row": 23,
    },
    "installed": {
        "phpp_range": "Fenster_eingebaut",
        "platform_attr": None,  # always "Yes" for export
        "start_row": 23,
    },
}

# ── Platform → PHPP thermal bridge vector mappings ──────────────────────────────
_BRIDGE_WRITE_MAP: Dict[str, Dict[str, Any]] = {
    "name": {
        "phpp_range": "Flaechen_Waermebrueckeneingabe_Bezeichnung",
        "platform_attr": "name",
        "start_row": 146,
    },
    "psi": {
        "phpp_range": "Flaechen_Waermebrueckeneingabe_Psi",
        "platform_attr": "psi",
        "start_row": 146,
    },
    "length": {
        "phpp_range": "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge",
        "platform_attr": "length",
        "start_row": 146,
    },
}

# ── OUTPUT named ranges (never overwritten) ─────────────────────────────────────
# These are formula-calculated ranges.  Writing to them would either
# (a) overwrite formulas → workbook breaks, or (b) be overwritten by PHPP on
# recalculation anyway.  We list them explicitly so we can warn if a mapping
# accidentally targets one.
_OUTPUT_RANGES: set = {
    "Output_Heizwaerme_Monatsverfahren",
    "Output_Heizlast",
    "Output_PER_Bedarf",
    "Output_Primaerenergiekennwert",
    "Output_Uebertemperaturhaeufigkeit",
    "Output_Nutzkaeltebedarf",
    "Output_Luftdichtheit",
    "Output_EBF",
    "Output_Effektiver_Waermebereitstellungsgrad",
    "Output_Nutzwaerme_WW",
    "Output_Haushaltsstrom",
    "Output_PER_Erzeugung",
    "Output_Solarlast",
}

# ── Orientation → PHPP code ────────────────────────────────────────────────────
_ORIENTATION_TO_PHPP: Dict[str, str] = {
    "north": "N", "east": "E", "south": "S", "west": "W", "horizontal": "H",
}

# ── Boundary → PHPP group name ─────────────────────────────────────────────────
_BOUNDARY_TO_GROUP: Dict[str, str] = {
    "exterior":     "8-Exterior wall - ambient",
    "ground":       "11-Floor slab / basement ceiling",
    "unconditioned":"4-Partition to unheated",
}

# ── Component role → PHPP group name ───────────────────────────────────────────
_ROLE_TO_GROUP: Dict[str, str] = {
    "Walls":              "8-Exterior wall - ambient",
    "WallsGround":        "9-Exterior wall - against earth",
    "Roof":               "1-Roof / ceiling - ambient",
    "Floor":              "11-Floor slab / basement ceiling",
    "PartitionUnheated":  "4-Partition to unheated",
    "ExteriorDoor":       "7-Exterior door",
    "Unknown":            "8-Exterior wall - ambient",  # safe default
}


# ── Helpers ────────────────────────────────────────────────────────────────────


def _resolve_cell(sheet_name: str, coord: str, row_offset: int = 0) -> Tuple[str, str]:
    """Resolve a named-range coordinate to a (sheet_name, cell_ref) pair.

    If *coord* is a multi-cell range like ``$P$40:$P$140``, returns the first
    cell (``P40``).  If *coord* is already a single cell, returns it as-is.
    *row_offset* adds an offset to the row number (used when start_row differs
    between parallel columns).

    Parameters
    ----------
    sheet_name : str
        Worksheet name.
    coord : str
        Cell coordinate like "$C$24" or "$P$40:$P$140".
    row_offset : int
        Rows to add to the start cell's row number.

    Returns
    -------
    (sheet_name, cell_ref) — e.g. ("Verification", "C24").
    """
    cell_ref = coord.split(":")[0].replace("$", "")
    if row_offset != 0:
        m = re.match(r"([A-Z]+)(\d+)", cell_ref)
        if m:
            cell_ref = f"{m.group(1)}{int(m.group(2)) + row_offset}"
    return sheet_name, cell_ref


def _resolve_named_range_destinations(
    wb,  # openpyxl Workbook
    named_range: str,
) -> List[Tuple[str, str]]:
    """Return all (sheet_name, cell_ref) destinations for a named range.

    Returns an empty list if the named range does not exist in the workbook.
    """
    try:
        dn = wb.defined_names[named_range]
    except (KeyError, AttributeError):
        return []
    destinations: List[Tuple[str, str]] = []
    for sheet_name, coord in dn.destinations:
        destinations.append((sheet_name, coord))
    return destinations


def _get_named_range_column_coord(
    wb,  # openpyxl Workbook
    named_range: str,
) -> Optional[Tuple[str, str, int, int]]:
    """Parse a column-vector named range into (sheet, col_letter, start_row, end_row).

    Returns None if the range doesn't exist or cannot be parsed.
    """
    try:
        dn = wb.defined_names[named_range]
    except (KeyError, AttributeError):
        return None
    for sheet_name, coord in dn.destinations:
        parts = coord.split(":")
        if len(parts) != 2:
            # Single cell — not a vector
            continue
        start_ref = parts[0].replace("$", "")
        end_ref = parts[1].replace("$", "")
        m_start = re.match(r"([A-Z]+)(\d+)", start_ref)
        m_end = re.match(r"([A-Z]+)(\d+)", end_ref)
        if not m_start or not m_end:
            continue
        col_letter = m_start.group(1)
        start_row = int(m_start.group(2))
        end_row = int(m_end.group(2))
        return (sheet_name, col_letter, start_row, end_row)
    return None


def _phpp_orientation(orientation: Optional[str]) -> str:
    """Convert Platform orientation to PHPP code."""
    if not orientation:
        return "S"  # default south
    return _ORIENTATION_TO_PHPP.get(orientation.lower(), "S")


def _group_from_component(comp: Dict[str, Any]) -> str:
    """Derive a PHPP group name from an opaque component dict."""
    boundary = comp.get("boundary", "exterior")
    # Try role-based mapping first (from name if it matches a known role)
    name = comp.get("name", "")
    for role_key, group in _ROLE_TO_GROUP.items():
        if role_key in name:
            return group
    # Fall back to boundary-based mapping
    return _BOUNDARY_TO_GROUP.get(boundary, "8-Exterior wall - ambient")


def _resolve_field(obj: Dict[str, Any], dotted_path: str, default: Any = None) -> Any:
    """Resolve a dotted field path like 'primary_energy.per_demand_kwh_m2a'
    from a nested dict.  Returns *default* if any segment is missing."""
    parts = dotted_path.split(".")
    for p in parts:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(p)
        if obj is None:
            return default
    return obj


def _fraction_to_pct(val: float) -> float:
    """Convert a 0-1 fraction to a 0-100 percentage (PHPP convention for HRV)."""
    return max(0.0, min(100.0, val * 100.0))


# ── Template management ────────────────────────────────────────────────────────


def _discover_templates() -> Dict[str, Dict[str, Any]]:
    """Scan the template directory for available PHPP workbooks.

    Returns a dict keyed by template ID with file path, label, and available
    sheets.  Supplements the hard-coded _PHPP_TEMPLATES registry with any
    additional PHPP workbooks found in the course files directory.
    """
    available: Dict[str, Dict[str, Any]] = {}

    if not _TEMPLATE_DIR.exists():
        return available

    for f in sorted(_TEMPLATE_DIR.glob("*.xlsx")):
        # Skip non-PHPP files
        name_lower = f.name.lower()
        if "phpp" not in name_lower:
            continue
        if "spot_the_mistakes" in name_lower:
            continue

        template_id = f.stem.lower().replace(" ", "_").replace("-", "_")
        available[template_id] = {
            "file": f.name,
            "path": str(f),
            "label": f.stem,
            "description": f"PHPP workbook: {f.stem}",
            "building_types": [],
        }

    return available


def select_template(
    building_type: Optional[str] = None,
    tfa: Optional[float] = None,
    num_units: Optional[int] = None,
) -> Dict[str, Any]:
    """Select the best PHPP template for a given building.

    ISO 52016-1 / PHPP 10: template selection is based on building type
    (new build vs retrofit) and scale (single-family vs multi-family).

    Parameters
    ----------
    building_type : str, optional
        One of "new_build", "retrofit", "enerphit", "single_family",
        "multi_family", "apartment", "residential".
    tfa : float, optional
        Treated floor area in m².  Used to infer single/multi-family when
        building_type is not explicit.
    num_units : int, optional
        Number of dwelling units.  Overrides TFA-based inference.

    Returns
    -------
    dict
        ``{template_id, label, description, file, path}``
    """
    # Normalize the building_type hint
    bt_lower = (building_type or "").lower().strip()

    # ── Explicit type matching ──
    if bt_lower in ("retrofit", "enerphit", "renovation", "modernization"):
        for tid, tpl in _PHPP_TEMPLATES.items():
            if "retrofit" in tpl.get("building_types", []):
                return {**tpl, "template_id": tid,
                        "path": str(_TEMPLATE_DIR / tpl["file"])}

    if bt_lower in ("multi_family", "apartment", "large_residential", "multi-family"):
        for tid, tpl in _PHPP_TEMPLATES.items():
            if "multi_family" in tpl.get("building_types", []):
                return {**tpl, "template_id": tid,
                        "path": str(_TEMPLATE_DIR / tpl["file"])}

    # ── Inference from scale ──
    if num_units is not None and num_units > 1:
        for tid, tpl in _PHPP_TEMPLATES.items():
            if "multi_family" in tpl.get("building_types", []):
                return {**tpl, "template_id": tid,
                        "path": str(_TEMPLATE_DIR / tpl["file"])}

    if tfa is not None and tfa > 500.0:
        for tid, tpl in _PHPP_TEMPLATES.items():
            if "multi_family" in tpl.get("building_types", []):
                return {**tpl, "template_id": tid,
                        "path": str(_TEMPLATE_DIR / tpl["file"])}

    # ── Default: standard new-build single-family ──
    tpl = _PHPP_TEMPLATES.get(_FALLBACK_TEMPLATE)
    if tpl:
        return {**tpl, "template_id": _FALLBACK_TEMPLATE,
                "path": str(_TEMPLATE_DIR / tpl["file"])}

    # ── Last resort: discover from filesystem ──
    available = _discover_templates()
    if available:
        first_key = list(available.keys())[0]
        first = available[first_key]
        return {**first, "template_id": first_key}
    raise FileNotFoundError(
        f"No PHPP template found in {_TEMPLATE_DIR}. "
        f"Place PHPP workbook files in the course materials directory."
    )


def available_templates() -> List[Dict[str, Any]]:
    """List all available PHPP templates with metadata.

    Returns a list of dicts suitable for API response.
    """
    templates: List[Dict[str, Any]] = []
    for tid, tpl in _PHPP_TEMPLATES.items():
        full_path = _TEMPLATE_DIR / tpl["file"]
        templates.append({
            "template_id": tid,
            "label": tpl["label"],
            "description": tpl["description"],
            "file": tpl["file"],
            "available": full_path.exists(),
            "building_types": tpl.get("building_types", []),
        })
    # Add discovered templates not in the hard-coded registry
    discovered = _discover_templates()
    for tid, tpl in discovered.items():
        if tid not in _PHPP_TEMPLATES:
            templates.append({
                "template_id": tid,
                "label": tpl["label"],
                "description": tpl["description"],
                "file": tpl["file"],
                "available": True,
                "building_types": [],
            })
    return templates


# ── Workbook writer ────────────────────────────────────────────────────────────


class PHPPExporter:
    """Writes Platform Building data into a PHPP template workbook.

    Loads a PHPP template, writes scalar and vector values to INPUT named
    ranges, skips OUTPUT ranges (which contain formulas), and saves the
    result to a new file.

    The exported workbook MUST be opened in PHPP and recalculated
    (Ctrl+Alt+F9) to populate OUTPUT ranges from the written inputs.

    Attributes
    ----------
    source_template : str
        Path to the template workbook that was loaded.
    wb : openpyxl.Workbook
        The in-memory workbook being modified.
    """

    def __init__(self, template_path: str):
        """Load the PHPP template workbook for writing.

        Parameters
        ----------
        template_path : str
            Path to a PHPP .xlsx template workbook.
        """
        self.template_path = str(Path(template_path).resolve())
        if not Path(self.template_path).exists():
            raise FileNotFoundError(f"Template not found: {self.template_path}")
        self._load_template()

    def _load_template(self):
        """Open the template workbook with formulas preserved."""
        import openpyxl
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.wb = openpyxl.load_workbook(
                self.template_path, data_only=False, keep_vba=False,
            )
        self._sheet_names = self.wb.sheetnames

    @property
    def sheet_names(self) -> List[str]:
        return self._sheet_names

    def _has_named_range(self, name: str) -> bool:
        """Check if a named range exists in the workbook."""
        return name in self.wb.defined_names

    def _write_cell(self, sheet_name: str, cell_ref: str, value: Any):
        """Write a value to a specific cell in the workbook."""
        if value is None:
            return
        try:
            ws = self.wb[sheet_name]
            ws[cell_ref] = value
        except (KeyError, AttributeError):
            log.warning("Cannot write to %s:%s — sheet or cell not found",
                        sheet_name, cell_ref)

    def write_scalar(self, phpp_range: str, value: Any, transform: Optional[str] = None):
        """Write a scalar value to a PHPP named range.

        Looks up the named range's first cell destination and writes *value*.
        If *transform* is specified (e.g. "fraction_to_pct"), the value is
        transformed before writing.

        Does nothing if the named range does not exist in the workbook or
        is classified as an OUTPUT range.
        """
        if phpp_range in _OUTPUT_RANGES:
            log.debug("Skipping OUTPUT range: %s", phpp_range)
            return

        if value is None:
            return

        # Apply transform
        if transform == "fraction_to_pct":
            value = _fraction_to_pct(float(value))

        try:
            dn = self.wb.defined_names[phpp_range]
            for sheet_name, coord in dn.destinations:
                cell_ref = coord.split(":")[0].replace("$", "")
                self._write_cell(sheet_name, cell_ref, value)
                return  # write only the first destination
        except (KeyError, AttributeError):
            log.debug("Named range '%s' not found in template — skipping", phpp_range)

    def write_vector_column(
        self,
        phpp_range: str,
        values: List[Any],
        start_row: Optional[int] = None,
    ) -> int:
        """Write a list of values to a column named range.

        Fills rows starting from *start_row* (or the range's own start row)
        with successive values from *values*.  Returns the number of cells
        written.

        Parameters
        ----------
        phpp_range : str
            The PHPP column named range (e.g. "Flaechen_Flaecheneingabe_a").
        values : List[Any]
            Values to write, one per row.
        start_row : int, optional
            Override the starting row (1-based).  When None, uses the range's
            own start row.

        Returns
        -------
        int
            Number of rows written.
        """
        if not values:
            return 0

        if phpp_range in _OUTPUT_RANGES:
            log.debug("Skipping OUTPUT range: %s", phpp_range)
            return 0

        col_info = _get_named_range_column_coord(self.wb, phpp_range)
        if col_info is None:
            log.debug("Named range '%s' not found or not a column vector", phpp_range)
            return 0

        sheet_name, col_letter, range_start_row, range_end_row = col_info
        row = start_row if start_row is not None else range_start_row

        written = 0
        for val in values:
            if row > range_end_row:
                log.warning("Column '%s' overflow: %d values exceed range %d-%d",
                            phpp_range, len(values), range_start_row, range_end_row)
                break
            cell_ref = f"{col_letter}{row}"
            self._write_cell(sheet_name, cell_ref, val)
            row += 1
            written += 1
        return written

    def _write_component_catalog(self, components: List[Dict[str, Any]]) -> List[str]:
        """Write each opaque component's U-value to the Components sheet 'Building
        assemblies' summary (id in G, name in H, U-value in K) and return the
        assembly-reference strings for the Areas Bauteilaufbau column.

        Assigns sequential user-defined ids (``01ud``, ``02ud``, …) so the importer
        can resolve each reference back to its U-value on re-import.
        """
        refs: List[str] = []
        for i, c in enumerate(components, start=1):
            cid = f"{i:02d}ud"
            name = c.get("name", f"component {i}")
            u_value = c.get("u_value", 0.15)
            row = 12 + i  # first data row of the summary is 13
            self._write_cell("Components", f"G{row}", cid)
            self._write_cell("Components", f"H{row}", name)
            self._write_cell("Components", f"K{row}", u_value)
            refs.append(f"{cid}-{name}")
        return refs

    def write_opaque_components(self, components: List[Dict[str, Any]]):
        """Write opaque envelope components to the Areas sheet.

        PHPP rows 41–140 (100 rows max).  The area is written as width×height
        (width = area, height = 1, count = 1) so the Areas sheet's computed-area
        formula ``N*(P*R+T-V)`` reproduces it exactly.  The U-value is written to
        the Components-sheet catalog and referenced from the Bauteilaufbau column.
        """
        if not components:
            return

        # Column: name
        names = [c.get("name", "") for c in components]
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["name"]["phpp_range"],
            names,
            start_row=_OPAQUE_WRITE_MAP["name"]["start_row"],
        )

        # Column: group
        groups = [_group_from_component(c) for c in components]
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["group"]["phpp_range"],
            groups,
            start_row=_OPAQUE_WRITE_MAP["group"]["start_row"],
        )

        # Columns: count, width (=area), height (=1) → computed area = area
        counts = [1] * len(components)
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["count"]["phpp_range"],
            counts,
            start_row=_OPAQUE_WRITE_MAP["count"]["start_row"],
        )
        areas = [c.get("area", 0.0) for c in components]
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["dim_a"]["phpp_range"],
            areas,
            start_row=_OPAQUE_WRITE_MAP["dim_a"]["start_row"],
        )
        heights = [1.0] * len(components)
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["dim_b"]["phpp_range"],
            heights,
            start_row=_OPAQUE_WRITE_MAP["dim_b"]["start_row"],
        )

        # Column: assembly reference ("NNud-<name>") + Components-sheet U-values
        refs = self._write_component_catalog(components)
        self.write_vector_column(
            _OPAQUE_WRITE_MAP["assembly"]["phpp_range"],
            refs,
            start_row=_OPAQUE_WRITE_MAP["assembly"]["start_row"],
        )

    def write_windows(self, windows: List[Dict[str, Any]]):
        """Write windows to the Windows sheet.

        PHPP rows 23–174 (152 rows max).  Each window writes:
        name, width (derived from area), height (derived), installed flag.

        Note: U_installed and g_value are stored in the U-values and Components
        sheets by glazing/frame reference, not directly on the Windows sheet.
        The export writes position/geometry; the user must assign glazing/frame
        in PHPP for full accuracy.
        """
        if not windows:
            return

        # Column: name (position code like "Window S-1")
        names: List[str] = []
        for i, w in enumerate(windows):
            orient_code = _phpp_orientation(w.get("orientation"))
            pos_name = w.get("name", f"Window {orient_code}-{i+1}")
            # Ensure position name includes orientation prefix for PHPP
            if orient_code not in pos_name.upper():
                pos_name = f"Window {orient_code}-{i+1}"
            names.append(pos_name)

        self.write_vector_column(
            _WINDOW_WRITE_MAP["name"]["phpp_range"],
            names,
            start_row=_WINDOW_WRITE_MAP["name"]["start_row"],
        )

        # Column: width — derived from area (assume square window as fallback)
        widths: List[float] = []
        heights: List[float] = []
        for w in windows:
            area = float(w.get("area", 1.5))
            # Assume aspect ratio close to 1.0 for PHPP rough-opening dimensions
            side = round(area ** 0.5, 3)
            widths.append(side)
            heights.append(side)

        self.write_vector_column(
            _WINDOW_WRITE_MAP["width"]["phpp_range"],
            widths,
            start_row=_WINDOW_WRITE_MAP["width"]["start_row"],
        )
        self.write_vector_column(
            _WINDOW_WRITE_MAP["height"]["phpp_range"],
            heights,
            start_row=_WINDOW_WRITE_MAP["height"]["start_row"],
        )

        # Column: installed flag — write "Yes" for all windows
        installed_flags = ["Yes"] * len(windows)
        self.write_vector_column(
            _WINDOW_WRITE_MAP["installed"]["phpp_range"],
            installed_flags,
            start_row=_WINDOW_WRITE_MAP["installed"]["start_row"],
        )

    def write_thermal_bridges(self, bridges: List[Dict[str, Any]]):
        """Write thermal bridges to the Areas sheet (rows 146–245)."""
        if not bridges:
            return

        # Column: name
        names = [b.get("name", "") for b in bridges]
        self.write_vector_column(
            _BRIDGE_WRITE_MAP["name"]["phpp_range"],
            names,
            start_row=_BRIDGE_WRITE_MAP["name"]["start_row"],
        )

        # Column: psi
        psis = [b.get("psi", 0.0) for b in bridges]
        self.write_vector_column(
            _BRIDGE_WRITE_MAP["psi"]["phpp_range"],
            psis,
            start_row=_BRIDGE_WRITE_MAP["psi"]["start_row"],
        )

        # Column: length
        lengths = [b.get("length", 0.0) for b in bridges]
        self.write_vector_column(
            _BRIDGE_WRITE_MAP["length"]["phpp_range"],
            lengths,
            start_row=_BRIDGE_WRITE_MAP["length"]["start_row"],
        )

    def write_metadata(
        self,
        source: str = "Platform Platform",
        conversation_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ):
        """Write Platform export metadata.

        Writes to the Verification sheet wherever possible; otherwise adds
        metadata as document properties.

        ISO 52016-1 / PHPP 10: the PHPP workbook has metadata fields on the
        Verification sheet; we write the export timestamp, Platform version, and
        source conversation ID into the project metadata named ranges.
        """
        now_iso = datetime.now(timezone.utc).isoformat()

        # Project name: prefix with Platform marker
        self.write_scalar("Nachweis_Objekt", f"[Platform] {source}")

        # Project location note
        if extra and extra.get("_project_city"):
            self.write_scalar("Nachweis_Ort", extra["_project_city"])

        # Person/energy-consultant field: mark as Platform export
        try:
            self.write_scalar("Nachweis_Energieberatung",
                             f"Platform {_PLATFORM_VERSION} — {now_iso[:19]}")
        except Exception:
            pass

        # Set document properties
        try:
            self.wb.properties.creator = f"Platform Platform v{_PLATFORM_VERSION}"
            self.wb.properties.created = datetime.now(timezone.utc)
            if conversation_id:
                self.wb.properties.description = (
                    f"Platform export — conversation {conversation_id}\n"
                    f"Generated: {now_iso}\n"
                    f"Design-stage estimate — NOT a certification."
                )
        except Exception:
            pass

        # Write a metadata summary to the "Brief instructions" sheet if available
        if "Brief instructions" in self.sheet_names:
            try:
                ws = self.wb["Brief instructions"]
                ws["B1"] = f"Passive House Copilot Export v{_PLATFORM_VERSION}"
                ws["B2"] = f"Generated: {now_iso[:19]} UTC"
                ws["B3"] = f"Source: {source}"
                if conversation_id:
                    ws["B4"] = f"Conversation: {conversation_id}"
                ws["B5"] = "DESIGN-STAGE ESTIMATE — NOT A CERTIFICATION"
            except Exception:
                pass

    def save(self, output_path: str) -> str:
        """Save the modified workbook to *output_path*.

        Returns the absolute path to the saved file.
        """
        output_path = str(Path(output_path).resolve())
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        self.wb.save(output_path)
        log.info("Exported PHPP workbook to %s", output_path)
        return output_path

    def close(self):
        """Close the workbook (release memory)."""
        try:
            self.wb.close()
        except Exception:
            pass


# ── Main export entry point ────────────────────────────────────────────────────


def _recalc_saved_outputs(
    saved_path: str,
) -> Tuple[Optional[Dict[str, float]], Dict[str, Any]]:
    """Recalculate a saved export with LibreOffice and read exact ``Output_*`` values.

    Lazy-imports ``phpp_importer`` (and transitively ``phpp_bridge``) so a missing
    extraction brain or LibreOffice never breaks ``import app.phpp_export``.

    Returns ``(exact_outputs, recalc_info)`` where ``exact_outputs`` is ``None``
    when recalc is disabled/unavailable/failed. ``recalc_info`` is
    ``{"status": "exact"|"cached"|"failed", ...}``.
    """
    try:
        from . import phpp_importer  # noqa: F401  (lazy import)
    except Exception as exc:  # pragma: no cover - brain/deps absent
        return None, {"status": "failed", "reason": f"phpp_importer unavailable: {exc}"}

    wb = None
    try:
        wb = phpp_importer.PHPPWorkbook(saved_path)
        return phpp_importer._exact_outputs(saved_path, wb)
    except Exception as exc:  # noqa: BLE001 - recalc must never break the export
        return None, {"status": "failed", "reason": str(exc)}
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def export_building(
    building: Dict[str, Any],
    template_path: Optional[str] = None,
    output_path: Optional[str] = None,
    conversation_id: Optional[str] = None,
    source_label: str = "Platform Platform",
) -> Dict[str, Any]:
    """Export an Platform Building dict to a filled PHPP workbook.

    This is the primary entry point for the PHPP export pipeline.

    Parameters
    ----------
    building : dict
        Platform Building dict (from engine.Building or engine.building_from_dict).
        Must contain at least ``treated_floor_area``.
    template_path : str, optional
        Path to a PHPP template workbook.  When None, ``select_template()``
        is called to auto-select based on building characteristics.
    output_path : str, optional
        Target path for the exported .xlsx file.  When None, a path is
        generated under ``data/exports/`` with a timestamp + UUID.
    conversation_id : str, optional
        Copilot conversation ID to stamp in metadata.
    source_label : str
        Human-readable source label for the metadata stamp.

    Returns
    -------
    dict
        ``{file_path, file_id, template_used, sheets_written, warnings, ...}``
        On error: ``{error, detail}``.
    """
    # ── 1. Resolve template ──
    if template_path is None:
        tfa = building.get("treated_floor_area")
        bt = building.get("_building_type") or building.get("building_type")
        num_units = building.get("_number_of_units") or building.get("number_of_units")
        template_info = select_template(
            building_type=bt,
            tfa=float(tfa) if tfa is not None else None,
            num_units=int(num_units) if num_units is not None else None,
        )
        template_path = template_info["path"]

    if not Path(template_path).exists():
        return {
            "error": f"Template not found: {template_path}",
            "detail": "Ensure PHPP workbook files are present in data/knowledge/raw/files_course/.",
        }

    # ── 2. Open template ──
    exporter = None
    warnings_list: List[str] = []
    try:
        exporter = PHPPExporter(template_path)
    except Exception as exc:
        return {
            "error": f"Cannot open template: {exc}",
            "detail": "The template file may be corrupt or not a valid Excel workbook.",
        }

    try:
        # ── 3. Write scalars ──
        scalars_written = 0
        for mapping in _SCALAR_WRITE_MAP:
            platform_field = mapping["platform_field"]
            value = building.get(platform_field)
            if value is None and mapping.get("default") is not None:
                value = mapping["default"]
            if value is None:
                continue
            transform = mapping.get("transform")
            exporter.write_scalar(mapping["phpp_range"], value, transform=transform)
            scalars_written += 1

        # ── 4. Write component arrays ──
        opaque_components = building.get("opaque_components", [])
        exporter.write_opaque_components(opaque_components)

        windows = building.get("windows", [])
        exporter.write_windows(windows)

        thermal_bridges = building.get("thermal_bridges", [])
        exporter.write_thermal_bridges(thermal_bridges)

        # ── 5. Write metadata ──
        exporter.write_metadata(
            source=source_label,
            conversation_id=conversation_id,
            extra=building,
        )

        # ── 6. Save ──
        if output_path is None:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            file_id = uuid.uuid4().hex[:12]
            _EXPORT_DIR.mkdir(parents=True, exist_ok=True)
            output_path = str(_EXPORT_DIR / f"platform_export_{ts}_{file_id}.xlsx")
        else:
            file_id = Path(output_path).stem

        saved_path = exporter.save(output_path)

        # ── 7. Recalculate + read exact OUTPUT values (write → recalc → read) ──
        exact_outputs, recalc = _recalc_saved_outputs(saved_path)

        if exact_outputs:
            note = (
                "Design-stage estimate exported from Platform — NOT a certification. "
                "Output values were recalculated and read back automatically "
                "from the exported workbook. Verify all inputs before submitting "
                "for certification."
            )
        else:
            note = (
                "Design-stage estimate exported from Platform — NOT a certification. "
                "Open the workbook in PHPP and recalculate (Ctrl+Alt+F9) to "
                "populate output values. Verify all inputs before submitting for "
                "certification."
            )

        return {
            "file_path": saved_path,
            "file_id": file_id,
            "template_used": Path(template_path).name,
            "sheets_written": len(exporter.sheet_names),
            "scalars_written": scalars_written,
            "opaque_components_written": len(opaque_components),
            "windows_written": len(windows),
            "thermal_bridges_written": len(thermal_bridges),
            "warnings": warnings_list if warnings_list else None,
            "note": note,
            "exact_outputs": exact_outputs,
            "recalc": recalc,
            "exported_at": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as exc:
        log.exception("PHPP export failed for %s", template_path)
        return {
            "error": f"Export failed: {exc}",
            "detail": "The building data may be incomplete or incompatible with the template.",
        }
    finally:
        if exporter:
            try:
                exporter.close()
            except Exception:
                pass


# ── Variant workbook generator (S14-E4) ────────────────────────────────────────


def export_variants(
    pareto_front: List[Dict[str, Any]],
    building: Optional[Dict[str, Any]] = None,
    template_path: Optional[str] = None,
    output_path: Optional[str] = None,
    source_label: str = "Platform Optimizer",
) -> Dict[str, Any]:
    """Generate a PHPP Variants workbook from an NSGA-II Pareto front.

    Takes a list of Pareto-optimal designs (from ``optimize.optimize()`` with
    method="nsga2") and writes them as variant columns in the PHPP Variants
    sheet.  Each Pareto point becomes one variant row with its KPIs recorded.

    The Variants sheet in PHPP (rows 1–20 for results, sheet dimensions
    extend to ~1134 rows for the data table) stores per-variant design
    parameters and computed results.  This function writes the KPI summaries
    and variant labels, plus a per-variant "design snapshot" table accessible
    in the Comparison worksheet.

    Parameters
    ----------
    pareto_front : list of dict
        Pareto-optimal designs, each containing at minimum:
        ``{config, heating, cooling, overheating, cost, feasible}``.
        This is the format returned by ``nsga2_result["front"]``.
    building : dict, optional
        The baseline Platform Building dict.  When provided, underlying component
        data is used for the variant data table.
    template_path : str, optional
        Path to a PHPP template.  When None, auto-selects.
    output_path : str, optional
        Target path.  When None, auto-generates under ``data/exports/``.
    source_label : str
        Human-readable label for the export metadata.

    Returns
    -------
    dict
        ``{file_path, file_id, variant_count, kpi_summary, ...}``
    """
    if not pareto_front:
        return {"error": "No Pareto front data provided", "detail": "Run NSGA-II optimization first."}

    # ── 1. Resolve template ──
    if template_path is None:
        template_info = select_template()
        template_path = template_info["path"]

    if not Path(template_path).exists():
        return {"error": f"Template not found: {template_path}"}

    # ── 2. Open template ──
    exporter = None
    try:
        exporter = PHPPExporter(template_path)
    except Exception as exc:
        return {"error": f"Cannot open template: {exc}"}

    try:
        # ── 3. Write building baseline (if provided) ──
        if building:
            # Use the most-PH-compliant (lowest heating) Pareto point as the
            # design basis for component arrays.
            best_point = min(pareto_front, key=lambda p: (
                not p.get("feasible", False),
                p.get("heating", 999),
            ))
            # Write baseline scalar values
            scalars_written = 0
            for mapping in _SCALAR_WRITE_MAP:
                platform_field = mapping["platform_field"]
                value = building.get(platform_field)
                if value is None and mapping.get("default") is not None:
                    value = mapping["default"]
                if value is None:
                    continue
                transform = mapping.get("transform")
                exporter.write_scalar(mapping["phpp_range"], value, transform=transform)
                scalars_written += 1

            # Write component arrays
            opaque_components = building.get("opaque_components", [])
            exporter.write_opaque_components(opaque_components)
            windows = building.get("windows", [])
            exporter.write_windows(windows)
            thermal_bridges = building.get("thermal_bridges", [])
            exporter.write_thermal_bridges(thermal_bridges)

        # ── 4. Write Variants sheet ──
        if "Variants" in exporter.sheet_names:
            _write_variants_sheet(exporter.wb["Variants"], pareto_front)
        else:
            # Create a minimal Variants sheet if the template lacks one
            _create_variants_sheet(exporter.wb, pareto_front)

        # ── 5. Write metadata ──
        exporter.write_metadata(source=source_label)

        # ── 6. Save ──
        if output_path is None:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            file_id = uuid.uuid4().hex[:12]
            _EXPORT_DIR.mkdir(parents=True, exist_ok=True)
            output_path = str(_EXPORT_DIR / f"platform_variants_{ts}_{file_id}.xlsx")
        else:
            file_id = Path(output_path).stem

        saved_path = exporter.save(output_path)

        # ── 7. Recalculate + read exact OUTPUT values (write → recalc → read) ──
        exact_outputs, recalc = _recalc_saved_outputs(saved_path)

        # ── 8. Build KPI summary ──
        # Sort: feasible first, then by cost
        sorted_front = sorted(pareto_front, key=lambda p: (
            not p.get("feasible", False),
            p.get("cost", 999999),
        ))
        kpi_summary = []
        for i, pt in enumerate(sorted_front[:50]):  # top 50 variants
            kpi_summary.append({
                "variant_index": i + 1,
                "variant_label": f"Variant {i+1}",
                "heating_kwh_m2a": round(pt.get("heating", 0), 2),
                "cooling_kwh_m2a": round(pt.get("cooling", 0), 2),
                "overheating_pct": round(pt.get("overheating", 0), 1),
                "cost_eur": round(pt.get("cost", 0), 2),
                "feasible": pt.get("feasible", False),
                "config": pt.get("config", {}),
            })

        if exact_outputs:
            note = (
                "Design-stage Pareto variants exported from Platform optimizer — "
                "NOT a certification. Each variant is an NSGA-II design point "
                "with estimated cost and performance. Output values were "
                "recalculated and read back automatically from the exported "
                "workbook."
            )
        else:
            note = (
                "Design-stage Pareto variants exported from Platform optimizer — "
                "NOT a certification. Each variant is an NSGA-II design point "
                "with estimated cost and performance. Open in PHPP and recalculate "
                "(Ctrl+Alt+F9) for certified output values."
            )

        return {
            "file_path": saved_path,
            "file_id": file_id,
            "template_used": Path(template_path).name,
            "variant_count": len(pareto_front),
            "variants_written": len(sorted_front),
            "kpi_summary": kpi_summary,
            "note": note,
            "exact_outputs": exact_outputs,
            "recalc": recalc,
            "exported_at": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as exc:
        log.exception("Variant export failed")
        return {"error": f"Variant export failed: {exc}"}
    finally:
        if exporter:
            try:
                exporter.close()
            except Exception:
                pass


def _write_variants_sheet(ws, pareto_front: List[Dict[str, Any]]):
    """Write Pareto points to an existing PHPP Variants sheet.

    The PHPP Variants sheet layout:
    - Row 1: header "Varianten", then variant numbers in columns F+
    - Row 2: variant labels/names
    - Row 9: "Results" label, variant index, header row
    - Row 10-15: KPI rows (heating demand, heating load, cooling, overheating, PER demand, PH class)
    - Row 16: error count
    - Row 19+: per-variant design-snapshot table

    We write KPI summary rows 10-15 for each Pareto point.
    """
    # Sort: feasible first, then by cost
    sorted_front = sorted(pareto_front, key=lambda p: (
        not p.get("feasible", False),
        p.get("cost", 999999),
    ))

    max_variants = 100  # PHPP supports up to 100 variants (columns G-DA)
    variants = sorted_front[:max_variants]

    for i, pt in enumerate(variants):
        col_offset = 6 + i  # Column F = 6, G = 7, ...
        if col_offset > 104:  # Column DA = 104
            break

        variant_label = f"Platform Variant {i+1}"
        variant_name = pt.get("config", {}).get("name", variant_label)

        # Row 2: variant label
        _safe_cell_write(ws, 2, col_offset, str(variant_name)[:100])

        # Row 9: variant index
        _safe_cell_write(ws, 9, col_offset, i + 1)

        # Row 10: Heating demand [kWh/(m²a)]
        heating = pt.get("heating")
        if heating is not None:
            _safe_cell_write(ws, 10, col_offset, round(float(heating), 2))

        # Row 11: Heating load [W/m²]
        heating_load = pt.get("heating_load")
        if heating_load is not None:
            _safe_cell_write(ws, 11, col_offset, round(float(heating_load), 3))

        # Row 13: Overheating frequency [%]
        overheating = pt.get("overheating")
        if overheating is not None:
            _safe_cell_write(ws, 13, col_offset, round(float(overheating), 1))

        # Row 14: PER demand [kWh/(m²a)] — from cost as proxy if not available
        per_demand = pt.get("per_demand") or pt.get("primary_energy_demand")
        if per_demand is not None:
            _safe_cell_write(ws, 14, col_offset, round(float(per_demand), 2))

        # Row 15: PH class (yes/no)
        feasible = pt.get("feasible", False)
        _safe_cell_write(ws, 15, col_offset, "Yes" if feasible else "No")

    # Row 7: last variant number
    _safe_cell_write(ws, 7, 2, max_variants)  # column B7 (C7?)

    # Row 8: update active variant label
    if variants:
        _safe_cell_write(ws, 8, 5, f"Platform Variants — {len(variants)} designs exported")


def _create_variants_sheet(wb, pareto_front: List[Dict[str, Any]]):
    """Create a minimal Variants sheet in a workbook that lacks one.

    PHPP Variants sheet structure (simplified):
    - Column B: labels
    - Column D: units
    - Columns E onward: variant data columns
    """
    import openpyxl

    ws = wb.create_sheet("Variants", 0)

    ws["A1"] = "Platform Variants Export"
    ws["A2"] = f"Generated: {datetime.now(timezone.utc).isoformat()[:19]} UTC"
    ws["A3"] = f"Variants: {len(pareto_front)} Pareto-optimal designs"
    ws["A4"] = "DESIGN-STAGE ESTIMATE — NOT A CERTIFICATION"

    # Headers
    headers = [
        ("Variant Index", None),
        ("Heating Demand", "kWh/(m²a)"),
        ("Heating Load", "W/m²"),
        ("Cooling Demand", "kWh/(m²a)"),
        ("Overheating", "%"),
        ("Cost (EUR)", "EUR"),
        ("Feasible (PH Criteria)", "yes/no"),
        ("Wall U-value", "W/(m²K)"),
        ("Roof U-value", "W/(m²K)"),
        ("Floor U-value", "W/(m²K)"),
        ("Window Uw", "W/(m²K)"),
        ("Glazing g-value", "-"),
        ("MVHR HRV", "%"),
        ("Airtightness n50", "h⁻¹"),
        ("Window Area", "m²"),
        ("Shading Factor", "-"),
        ("Spec. Heat Capacity", "Wh/(m²K)"),
        ("Ventilation ACH", "h⁻¹"),
    ]

    start_row = 6
    for j, (label, unit) in enumerate(headers):
        ws.cell(row=start_row, column=j + 1, value=label)
        if unit:
            ws.cell(row=start_row + 1, column=j + 1, value=unit)

    # Data rows
    sorted_front = sorted(pareto_front, key=lambda p: (
        not p.get("feasible", False),
        p.get("cost", 999999),
    ))

    for i, pt in enumerate(sorted_front[:50]):
        row = start_row + 2 + i
        cfg = pt.get("config", {})
        ws.cell(row=row, column=1, value=i + 1)
        ws.cell(row=row, column=2, value=round(float(pt.get("heating", 0)), 2))
        ws.cell(row=row, column=3, value=round(float(pt.get("heating_load", 0)), 3))
        ws.cell(row=row, column=4, value=round(float(pt.get("cooling", 0)), 2))
        ws.cell(row=row, column=5, value=round(float(pt.get("overheating", 0)), 1))
        ws.cell(row=row, column=6, value=round(float(pt.get("cost", 0)), 2))
        ws.cell(row=row, column=7, value="Yes" if pt.get("feasible") else "No")
        ws.cell(row=row, column=8, value=cfg.get("wall_u", ""))
        ws.cell(row=row, column=9, value=cfg.get("roof_u", ""))
        ws.cell(row=row, column=10, value=cfg.get("floor_u", ""))
        ws.cell(row=row, column=11, value=cfg.get("window_uw", ""))
        ws.cell(row=row, column=12, value=cfg.get("glazing_g", ""))
        ws.cell(row=row, column=13, value=cfg.get("hrv", ""))
        ws.cell(row=row, column=14, value=cfg.get("n50", ""))
        ws.cell(row=row, column=15, value=cfg.get("window_area", ""))
        ws.cell(row=row, column=16, value=cfg.get("shading_factor", ""))
        ws.cell(row=row, column=17, value=cfg.get("spec_heat_capacity", ""))
        ws.cell(row=row, column=18, value=cfg.get("vent_design_ach", ""))


def _safe_cell_write(ws, row: int, col: int, value: Any):
    """Write a value to a cell, catching any openpyxl errors."""
    try:
        from openpyxl.utils import get_column_letter
        ws.cell(row=row, column=col, value=value)
    except Exception:
        pass
