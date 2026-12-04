"""
PHPP .xlsx/.xlsm workbook importer for the Platform platform.

Reads PHPP 10 workbooks (the certified Passive House Planning Package),
extracts named-range INPUT values, and maps them to an ``engine.Building``
dictionary that the copilot can load and run through the energy model.

Architecture
------------
1. **Open** the workbook with openpyxl (``data_only=True`` to get values,
   not formulas).
2. **Extract** every INPUT named range the workbook defines (PHPP 10 has
   ~2,215 named ranges across ~42 sheets; the integration map at
   ``data/PHPP10_integration_map.xlsx`` documents which are INPUT vs
   OUTPUT vs DATA).
3. **Map** extracted values through ``PLATFORM_FIELD_MAP`` — a declarative
   mapping from PHPP named-range names to Platform ``Building`` fields, with
   optional transform functions.
4. **Validate** that extracted values fall in physically-plausible
   ranges (catches corrupt / mis-labelled workbooks).
5. **Return** a dict compatible with ``engine.Building`` constructor
   plus metadata (source workbook name, extracted-at timestamp,
   warnings, variant count).

Design-stage estimate — NOT a certification. The imported values are
unverified user inputs from the PHPP workbook; the Platform platform provides
no guarantee that the workbook was correctly filled in.

References
----------
- ISO 52016-1: data model in ``engine.py``.
- PHPP 10 manual (BODYE, licensed) — named-range documentation.
- ``data/PHPP10_integration_map.xlsx`` — canonical named-range→cell map.
"""
from __future__ import annotations

import logging
import re
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from . import engine, phpp_bridge
from .settings import settings

log = logging.getLogger("arx.phpp_importer")

# ── Constants ──────────────────────────────────────────────────────────────────

# Minimum plausible treated floor area [m²] — a PH is a building, not a shoebox.
_MIN_TFA = 5.0
_MAX_TFA = 100_000.0

# Physically plausible ranges for key fields (used in _validate_building).
_PHYSICAL_BOUNDS: Dict[str, Tuple[float, float]] = {
    "treated_floor_area": (_MIN_TFA, _MAX_TFA),
    "n50": (0.05, 50.0),
    "clear_height": (2.0, 10.0),
    "indoor_temp_heating": (10.0, 30.0),
    "indoor_temp_cooling": (15.0, 35.0),
    "internal_gains": (0.5, 50.0),
    "spec_heat_capacity": (5.0, 1000.0),
    "vent_design_ach": (0.0, 10.0),
    "hrv_effective": (0.0, 1.0),
    # opaque components
    "area": (0.1, 100_000.0),
    "u_value": (0.01, 10.0),
    "absorptivity": (0.0, 1.0),
    # windows
    "u_installed": (0.2, 10.0),
    "g_value": (0.0, 1.0),
    "frame_fraction": (0.0, 0.95),
    # thermal bridges
    "psi": (-1.0, 5.0),
    "length": (0.0, 100_000.0),
}

# PHPP uses German/English composite orientation labels.
_ORIENTATION_MAP: Dict[str, str] = {
    "n": "north", "north": "north", "nord": "north", "norden": "north",
    "s": "south", "south": "south", "sued": "south", "sueden": "south",
    "e": "east", "east": "east", "ost": "east", "osten": "east",
    "w": "west", "west": "west",
    "h": "horizontal", "horizontal": "horizontal",
    "ne": "east", "nw": "west", "se": "east", "sw": "west",
    # Roof / horizontal (skylight) elements — PHPP puts rooflights on the
    # Windows sheet with names like "Roof-6360", "Dachfenster", "Rooflight".
    "roof": "horizontal", "dach": "horizontal", "decke": "horizontal",
    "flat": "horizontal", "flach": "horizontal", "horiz": "horizontal",
    "skylight": "horizontal", "rooflight": "horizontal", "velux": "horizontal",
    "horizontal element": "horizontal",
}

# Prefixes that unambiguously denote a horizontal / roof element even when
# embedded in a compound name (e.g. German "Dachfenster" = roof window).
_HORIZONTAL_PREFIXES: Tuple[str, ...] = (
    "roof", "dach", "flach", "flat", "horizont", "horiz",
    "skylight", "rooflight", "velux",
)

# Group-name → Platform role (from Areas sheet group names in PHPP).
# Keys are matched against the *normalised* group label (see _normalize_group),
# so punctuation/case differences across localisations collapse to the same
# token stream ("10-Roof/Ceiling - Ambient" ≡ "Roof / ceiling - ambient").
_GROUP_ROLE_MAP: Dict[str, Tuple[str, str]] = {
    # Lower-case group name → (name, boundary/default)
    "exterior wall": ("Walls", "exterior"),
    "external wall": ("Walls", "exterior"),          # EN localisation
    "roof / ceiling - ambient": ("Roof", "exterior"),
    "floor slab / basement ceiling": ("Floor", "ground"),
    "exterior wall - against earth": ("WallsGround", "ground"),
    "external wall - against earth": ("WallsGround", "ground"),
    "partition to unheated": ("PartitionUnheated", "unconditioned"),
    "exterior door": ("ExteriorDoor", "exterior"),
}


# ── Helpers ────────────────────────────────────────────────────────────────────


def _safe_float(val: Any) -> Optional[float]:
    """Try to coerce *val* to float; return None on failure.

    Handles unit-suffixed strings like ``"0.80 W/(m2K)"``, ``"85 %"``,
    ``"1.23 kWh/(m²a)"`` by extracting the leading number.  Also handles
    European comma-decimal notation (``"0,80"`` → 0.80).
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        try:
            f = float(val)
            if not _is_finite(f):
                return None
            return f
        except (TypeError, ValueError):
            return None
    # String: strip units and try to parse the leading number
    import re as _re
    s = str(val).strip()
    # Try direct float first (fast path)
    try:
        f = float(s)
        if _is_finite(f):
            return f
    except (TypeError, ValueError):
        pass
    # Extract leading numeric portion: optional sign, digits, optional
    # comma/dot decimal, optional more digits.  Handles "0.80 W/(m2K)" → 0.80
    # and "1.230,50" → 1230.50 (European thousands+decimal).
    m = _re.match(r'^[+-]?\d{1,3}(?:[.,\s]?\d{3})*(?:[.,]\d+)?', s)
    if m:
        raw = m.group(0)
        # Normalise: if comma is the last separator and there's no dot,
        # treat last comma as decimal point (European convention).
        has_dot = '.' in raw
        last_comma_idx = raw.rfind(',')
        if not has_dot and last_comma_idx > 0:
            raw = raw[:last_comma_idx].replace(',', '') + '.' + raw[last_comma_idx + 1:]
        else:
            raw = raw.replace(',', '')
        try:
            f = float(raw)
            if _is_finite(f):
                return f
        except (TypeError, ValueError):
            pass
    return None


def _is_finite(f: float) -> bool:
    """Return True if *f* is a finite real number."""
    import math
    return math.isfinite(f)


def _clean_name(name: Any) -> str:
    """Normalise a component name string from the workbook."""
    if name is None:
        return ""
    s = str(name).strip()
    # Remove trailing newlines / weird whitespace
    s = re.sub(r"\s+", " ", s)
    return s


def _parse_orientation(raw: Any) -> Optional[str]:
    """Parse PHPP orientation codes into Platform orientation strings."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    # Handle degree values (e.g. "180" → south)
    deg = _safe_float(s)
    if deg is not None:
        deg = deg % 360
        if deg < 45 or deg >= 315:
            return "north"
        if 45 <= deg < 135:
            return "east"
        if 135 <= deg < 225:
            return "south"
        if 225 <= deg < 315:
            return "west"
    # Direct map lookup
    if s in _ORIENTATION_MAP:
        return _ORIENTATION_MAP[s]
    # Compound horizontal names ("Dachfenster", "RoofWindow", "Flachdach")
    if s.startswith(_HORIZONTAL_PREFIXES):
        return "horizontal"
    # ── AG2: Extract orientation suffix from window names ──
    # Names like "Win_001_E", "Window S-1", "Fenster_N_003", "S-1"
    # Try splitting by all separators first, then check each part.
    parts = re.split(r"[_\- ]", s)
    # Check parts from last to first for orientation codes
    for part in reversed(parts):
        part = part.strip()
        if part in _ORIENTATION_MAP:
            return _ORIENTATION_MAP[part]
        # Single-letter codes (n, s, e, w, h) — but only if isolated
        if len(part) == 1 and part in ("n", "s", "e", "w", "h"):
            return _ORIENTATION_MAP.get(part)
    # Check full string in map
    return _ORIENTATION_MAP.get(s)


def _looks_like_type_index(val: Any) -> bool:
    """True if *val* looks like a PHPP dropdown/type-index rather than a
    numeric efficiency (0-1).

    PHPP dropdowns store the selection as a string like
    ``"1-Inside thermal envelope"`` or ``"2-Outside"``.  A bare small integer
    (1..9) is also a selection index when the field is a 0-1 quantity such as
    heat-recovery efficiency — a real efficiency of exactly ``1`` (100%) is
    physically implausible (``_PHYSICAL_BOUNDS["hrv_effective"]`` is (0, 1)).
    """
    if val is None:
        return False
    s = str(val).strip()
    if not s:
        return False
    if re.match(r"^\d+\s*[-–—].+", s):
        return True
    f = _safe_float(s)
    return f is not None and f.is_integer() and 1.0 <= f <= 9.0


def _hrv_efficiency_transform(raw: Any) -> Optional[float]:
    """Coerce an HRV efficiency value, rejecting type-index/dropdown values.

    PHPP stores effective heat recovery as a decimal (0-1) or percentage
    (0-100).  A dropdown index (e.g. ``"1-Inside thermal envelope"``) is NOT
    an efficiency and returns None so callers fall back to the authoritative
    ``Output_Effektiver_Waermebereitstellungsgrad`` named range.
    """
    if _looks_like_type_index(raw):
        return None
    hrv = _safe_float(raw)
    if hrv is None:
        return None
    if hrv > 1.0:
        hrv = hrv / 100.0
    return max(0.0, min(1.0, hrv))


def _nr_cell_ref(wb: "PHPPWorkbook", named_range: str) -> str:
    """Return a human-readable ``Sheet!Cell`` reference for a named range's
    first cell, or the range name itself if it cannot be resolved."""
    try:
        dn = wb._wb.defined_names[named_range]
        for sheet_name, coord in dn.destinations:
            cell_ref = coord.split(":")[0].replace("$", "")
            return f"{sheet_name}!{cell_ref}"
    except (KeyError, AttributeError):
        pass
    return named_range


def _normalize_group(group: Any) -> str:
    """Normalise a PHPP group label for keyword matching.

    PHPP group labels vary in punctuation and case across localisations
    (``"10-Roof/Ceiling - Ambient"`` vs ``"Roof / ceiling - ambient"``).
    Collapse non-alphanumeric runs to single spaces and lowercase so both
    forms reduce to the same token stream.
    """
    s = str(group or "").lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def _parse_boundary(group: str) -> str:
    """Infer boundary condition from PHPP group name."""
    norm = _normalize_group(group)
    for key, (_, boundary) in _GROUP_ROLE_MAP.items():
        if _normalize_group(key) in norm:
            return boundary
    return "exterior"


def _parse_role(group: str) -> str:
    """Infer opaque-component role name from PHPP group name."""
    norm = _normalize_group(group)
    for key, (role, _) in _GROUP_ROLE_MAP.items():
        if _normalize_group(key) in norm:
            return role
    return "Unknown"


# ── Unit detection ────────────────────────────────────────────────────────────

# PHPP unit patterns: the workbook stores values with units in adjacent cells or
# embedded in cell formatting.  We detect common PHPP units from named-range names,
# adjacent cell labels, and value magnitudes.
_UNIT_PATTERNS: Dict[str, List[str]] = {
    "m²":       ["Flaeche", "flaeche", "Flaeche", "_area", "EBF", "TFA", "Grundflaeche"],
    "W/(m²K)":  ["U_Wert", "U_wert", "u_value", "U-Value", "_b"],
    "W/(mK)":   ["Psi", "psi", "Waermeleitfaehigkeit", "lambda"],
    "kWh/(m²a)":["kWh", "Heizwaerme", "Kuehlbedarf", "PER", "IWQ"],
    "m³":       ["Volumen", "volumen", "Netto", "Volumenstrom"],
    "m":        ["Laenge", "laenge", "Hoehe", "Breite", "Tiefe", "Abstand", "Umfang"],
    "h⁻¹":      ["n50", "Luftwechsel", "luftwechsel"],
    "°C":       ["Temperatur", "temperatur", "Innentemperatur"],
    "W/m²":     ["Heizlast", "Kuehllast", "heizlast"],
    "1/h":      ["Luftwechsel", "luftwechsel"],
    "W/K":      ["chi", "Chi", "Waermebrueckenverlust"],
    "%":        ["Wirkungsgrad", "Wirkungsgrad", "Feuchte", "Verschattung", "Deckungsgrad"],
    "Wh/(m²K)": ["Kapazitaet", "kapazitaet", "Spez_Kapazitaet"],
    "W/(m·K)":  ["Waermeleitfaehigkeit", "Waermeleitfaehigkeit"],
    "kg/m³":    ["Dichte", "Rohdichte"],
    "persons":  ["Personenzahl", "Zahl_WE"],
    "W":        ["MPP", "Leistung", "PV"],
    "kWh/a":    ["Strombedarf", "Ertrag", "PV"],
    "m²K/W":    ["R_wert", "R_se", "R_si"],
}


def _detect_unit(named_range_name: str, sheet_name: str = "") -> Optional[str]:
    """Detect the likely PHPP unit for a named range from its name.

    Uses keyword matching against known PHPP unit patterns.  This is a
    heuristic — the PHPP workbook does not embed machine-readable units
    in its named-range definitions.

    ISO 52016-1 / PHPP conventions; see PHPP 10 manual for per-sheet units.
    """
    for unit, keywords in _UNIT_PATTERNS.items():
        for kw in keywords:
            if kw in named_range_name:
                return unit
    return None


# ── Workbook reader ────────────────────────────────────────────────────────────


class PHPPWorkbook:
    """Wraps an openpyxl workbook for PHPP-specific extraction.

    Handles both .xlsx and .xlsm files.  Provides helpers for reading
    single-cell and multi-row named ranges with error tolerance.
    """

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.file_name = Path(file_path).name
        # Suppress openpyxl's frequent "Data Validation extension" warnings
        # which are harmless for value extraction.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self._wb = self._open_workbook(file_path)
        self._cache: Dict[str, Any] = {}
        self._sheet_names = self._wb.sheetnames

    @staticmethod
    def _open_workbook(file_path: str):
        """Open with data_only=True so we read values, not formulas.

        Tries data_only first; falls back to formula mode if the workbook
        has no cached values.
        """
        import openpyxl

        # First attempt: data_only (reads cached values from last save)
        try:
            return openpyxl.load_workbook(file_path, data_only=True, keep_vba=False)
        except Exception:
            pass
        # Fallback: read formulas
        try:
            return openpyxl.load_workbook(file_path, data_only=False, keep_vba=False)
        except Exception:
            pass
        # Last resort: read-only mode
        return openpyxl.load_workbook(file_path, read_only=True, data_only=True)

    @property
    def sheet_names(self) -> List[str]:
        return self._sheet_names

    @property
    def named_range_names(self) -> List[str]:
        """All defined-name keys in the workbook."""
        return list(self._wb.defined_names.keys())

    def has_sheet(self, name: str) -> bool:
        return name in self._sheet_names

    def close(self):
        try:
            self._wb.close()
        except Exception:
            pass

    def cell_value(self, named_range: str) -> Any:
        """Read the first cell of a named range.

        Returns the cell value (or None if the range/name doesn't exist).
        Caches the result so repeated access to the same range is cheap.
        """
        if named_range in self._cache:
            return self._cache[named_range]

        try:
            dn = self._wb.defined_names[named_range]
            for sheet_name, coord in dn.destinations:
                ws = self._wb[sheet_name]
                # coord is something like "$C$24" or "$L$41:$L$140"
                # take the first cell before ":"
                cell_ref = coord.split(":")[0].replace("$", "")
                val = ws[cell_ref].value
                self._cache[named_range] = val
                return val
        except (KeyError, AttributeError, IndexError):
            pass
        # Also try direct cell reference if the name is a cell address
        self._cache[named_range] = None
        return None

    def safe_float(self, named_range: str) -> Optional[float]:
        """Read *named_range* and coerce to float."""
        return _safe_float(self.cell_value(named_range))

    def column_values(self, named_range: str) -> List[Any]:
        """Read all values from a single-column named range.

        For PHPP's vector ranges like ``Areas!$L$41:$L$140``,
        returns a list of cell values (including None for empty cells).
        """
        if named_range in self._cache:
            cached = self._cache[named_range]
            if isinstance(cached, list):
                return cached

        values: List[Any] = []
        try:
            dn = self._wb.defined_names[named_range]
            for sheet_name, coord in dn.destinations:
                ws = self._wb[sheet_name]
                # Parse the range, e.g. "$L$41:$L$140"
                parts = coord.split(":")
                if len(parts) != 2:
                    # Single cell — return as a one-element list
                    cell_ref = parts[0].replace("$", "")
                    values.append(ws[cell_ref].value)
                    break
                start_ref = parts[0].replace("$", "")
                end_ref = parts[1].replace("$", "")

                # Extract column letters and row numbers
                import re as _re
                m_start = _re.match(r"([A-Z]+)(\d+)", start_ref)
                m_end = _re.match(r"([A-Z]+)(\d+)", end_ref)
                if not m_start or not m_end:
                    break

                col_letter = m_start.group(1)
                start_row = int(m_start.group(2))
                end_row = int(m_end.group(2))

                for r in range(start_row, end_row + 1):
                    cell_ref = f"{col_letter}{r}"
                    try:
                        values.append(ws[cell_ref].value)
                    except (KeyError, AttributeError):
                        values.append(None)
                break  # only read the first destination
        except (KeyError, AttributeError):
            pass

        self._cache[named_range] = values
        return values

    def merged_cell_value(self, sheet_name: str, cell_ref: str) -> Any:
        """Read a cell value, resolving merged cells to their top-left anchor.

        PHPP uses merged cells extensively for group headers and summary
        fields.  openpyxl stores values only in the top-left cell of each
        merged range; all other cells in the merged range are empty.
        This method transparently resolves any cell to the anchor cell
        of its containing merged range.

        Parameters
        ----------
        sheet_name : str
            Worksheet name.
        cell_ref : str
            Cell reference like "T34" or "L41".

        Returns
        -------
        The cell value from the merged range anchor, or None.
        """
        import re as _re
        ws = self._wb[sheet_name]
        # Parse cell_ref into column letter and row
        m = _re.match(r"([A-Z]+)(\d+)", cell_ref)
        if not m:
            return ws[cell_ref].value
        col_letter = m.group(1)
        row_num = int(m.group(2))
        from openpyxl.utils import column_index_from_string
        col_num = column_index_from_string(col_letter)

        # Check if this cell falls within any merged range
        for merged_range in ws.merged_cells.ranges:
            # merged_range is an openpyxl CellRange
            if (merged_range.min_col <= col_num <= merged_range.max_col and
                merged_range.min_row <= row_num <= merged_range.max_row):
                # Return the top-left anchor cell value
                from openpyxl.utils import get_column_letter
                anchor_ref = f"{get_column_letter(merged_range.min_col)}{merged_range.min_row}"
                return ws[anchor_ref].value

        # Not in a merged range — return the cell value directly
        return ws[cell_ref].value

    def row_range_values(self, named_range: str) -> List[List[Any]]:
        """Read a multi-column named range as a list of rows.

        For ranges like ``Areas!$L$41:$AI$140``, returns a list where
        each element is a list of cell values for one row.
        Merged cells are resolved to their top-left anchor value.
        """
        if named_range in self._cache:
            cached = self._cache[named_range]
            if isinstance(cached, list) and cached and isinstance(cached[0], list):
                return cached

        rows: List[List[Any]] = []
        try:
            dn = self._wb.defined_names[named_range]
            for sheet_name, coord in dn.destinations:
                ws = self._wb[sheet_name]
                parts = coord.split(":")
                if len(parts) != 2:
                    break
                start_ref = parts[0].replace("$", "")
                end_ref = parts[1].replace("$", "")

                import re as _re
                m_start = _re.match(r"([A-Z]+)(\d+)", start_ref)
                m_end = _re.match(r"([A-Z]+)(\d+)", end_ref)
                if not m_start or not m_end:
                    break

                from openpyxl.utils import column_index_from_string, get_column_letter
                col_start = column_index_from_string(m_start.group(1))
                col_end = column_index_from_string(m_end.group(1))
                row_start = int(m_start.group(2))
                row_end = int(m_end.group(2))

                for r in range(row_start, row_end + 1):
                    row_vals: List[Any] = []
                    for c in range(col_start, col_end + 1):
                        try:
                            cell_ref = f"{get_column_letter(c)}{r}"
                            val = self.merged_cell_value(sheet_name, cell_ref)
                            row_vals.append(val)
                        except (KeyError, AttributeError):
                            row_vals.append(None)
                    rows.append(row_vals)
                break
        except (KeyError, AttributeError):
            pass

        self._cache[named_range] = rows
        return rows


# ── Named range catalog ───────────────────────────────────────────────────────

# PHPP sheets are classified as INPUT (user-modifiable), OUTPUT (formula results),
# DATA (lookups/constants), or META (control/instructions).
#
# This classification follows the PHPP 10 manual workbook structure:
#   - INPUT sheets: Verification, Climate, Areas, U-values, Windows, Ground,
#     Shading, Ventilation, Summer, DHW+Distribution, IHG, PER, Components,
#     SolarDHW, PV, Heating, Cooling, Cooling units, HP, Boiler, District heating,
#     Addl vent, Addl vent 2, Aux Electricity, Electricity, Electricity non-res,
#     Use non-res, HP Ground
#   - OUTPUT sheets: Overview, Annual heating, Heating load, Cooling load,
#     SummVent, Moni, Check, PHeco
#   - DATA sheets: Data, Compact, Comparison, Brief instructions, Variants
#
_SHEET_CLASSIFICATION: Dict[str, str] = {
    # ── INPUT sheets ──
    "Verification":      "input",
    "Climate":           "input",
    "Areas":             "input",
    "U-values":          "input",
    "Windows":           "input",
    "Ground":            "input",
    "Shading":           "input",
    "Ventilation":       "input",
    "Summer":            "input",
    "DHW+Distribution":  "input",
    "IHG":               "input",
    "PER":               "input",
    "Components":        "input",
    "SolarDHW":          "input",
    "PV":                "input",
    "Heating":           "input",
    "Cooling":           "input",
    "Cooling units":     "input",
    "HP":                "input",
    "Boiler":            "input",
    "District heating":  "input",
    "Addl vent":         "input",
    "Addl vent 2":       "input",
    "Aux Electricity":   "input",
    "Electricity":       "input",
    "Electricity non-res":"input",
    "Use non-res":       "input",
    "HP Ground":         "input",
    "IHG non-res":       "input",
    # ── OUTPUT sheets ──
    "Overview":          "output",
    "Annual heating":    "output",
    "Heating load":      "output",
    "Cooling load":      "output",
    "SummVent":          "output",
    "Moni":              "output",
    "Check":             "output",
    "PHeco":             "output",
    "Comparison":        "output",
    # ── META / DATA sheets ──
    "Data":              "data",
    "Compact":           "data",
    "Brief instructions":"meta",
    "Variants":          "meta",
}

# Named-range name prefixes that indicate OUTPUT (formula-calculated) ranges.
# Ranges whose names start with these prefixes are classified as output regardless
# of sheet.  This catches cross-sheet output references (e.g. Output_* named
# ranges that appear on input sheets like Verification).
_OUTPUT_NAME_PREFIXES = (
    "Output_", "PHPP_", "CERT_", "Moni_",
)

# Named-range name substrings that indicate the range is a DATA/admin range,
# not a user input.
_NON_INPUT_SUBSTRINGS = (
    "Sortierung", "Sorting", "Variantenauswahl", "Variantenauswahl",
    "Varianten_Aktivieren", "Ueberschrift", "Liste_",
    "Auswahlliste", "Auswahlmenue", "Inhaltsverzeichnis",
    "Reihenfolge", "Nebenrechnung", "Tool",
    "_User_", "Zertifikats_ID", "ZertifikatsID",
    "Foto", "Architekt", "Bauherr", "Nachname", "Vorname",
    "Ausgestellt_Am", "Energieberatung", "Haustechnik",
    "Funktion", "Zertifzierung",
)


class NamedRangeCatalog:
    """Systematic catalog of all named ranges in a PHPP workbook.

    Reads every named range via openpyxl's ``defined_names`` API,
    categorises by worksheet and input/output role, detects units,
    and provides filtered iteration for import mapping.

    PHPP 10 has ~2,215 named ranges across ~42 sheets.  This catalog
    replaces ad-hoc per-range access with a structured, queryable index.

    Attributes
    ----------
    entries : List[Dict]
        Each entry: {name, sheet, coord, classification, unit, value}
    by_sheet : Dict[str, List[Dict]]
        Entries grouped by worksheet name.
    by_classification : Dict[str, List[Dict]]
        Entries grouped by "input", "output", "data", "meta".
    """

    def __init__(self, wb: PHPPWorkbook):
        self._wb = wb
        self.entries: List[Dict[str, Any]] = []
        self.by_sheet: Dict[str, List[Dict[str, Any]]] = {}
        self.by_classification: Dict[str, List[Dict[str, Any]]] = {
            "input": [], "output": [], "data": [], "meta": [],
        }
        self._build()

    def _build(self):
        """Scan all defined names, classify each, and build the index."""
        all_names = self._wb.named_range_names
        for name in all_names:
            try:
                dn = self._wb._wb.defined_names[name]
            except (KeyError, AttributeError):
                continue
            for sheet_name, coord in dn.destinations:
                classification = self._classify(name, sheet_name)
                unit = _detect_unit(name, sheet_name)
                # Read the first cell value (for scalars; vectors are read later)
                try:
                    ws = self._wb._wb[sheet_name]
                    cell_ref = coord.split(":")[0].replace("$", "")
                    # Use merged_cell_value for safety
                    val = self._wb.merged_cell_value(sheet_name, cell_ref)
                except Exception:
                    val = None

                entry = {
                    "name":           name,
                    "sheet":          sheet_name,
                    "coord":          coord,
                    "classification": classification,
                    "unit":           unit,
                    "value":          val,
                }
                self.entries.append(entry)
                self.by_sheet.setdefault(sheet_name, []).append(entry)
                self.by_classification[classification].append(entry)
                break  # first destination only

    @staticmethod
    def _classify(name: str, sheet: str) -> str:
        """Classify a named range as input, output, data, or meta.

        Rules (in priority order):
        1. Name starts with ``Output_``, ``PHPP_``, ``CERT_`` → output.
        2. Sheet is classified in ``_SHEET_CLASSIFICATION`` → that class.
        3. Name contains known non-input substrings → data.
        4. Fallback → input.
        """
        # Rule 1: output-prefix override
        for prefix in _OUTPUT_NAME_PREFIXES:
            if name.startswith(prefix):
                return "output"

        # Rule 2: sheet classification
        sheet_class = _SHEET_CLASSIFICATION.get(sheet)
        if sheet_class:
            if sheet_class == "input":
                # On input sheets, filter out known non-input named ranges
                if any(s in name for s in _NON_INPUT_SUBSTRINGS):
                    return "data"
            return sheet_class

        # Rule 3: non-input substring patterns
        if any(s in name for s in _NON_INPUT_SUBSTRINGS):
            return "data"

        # Rule 4: fallback
        return "input"

    @property
    def input_ranges(self) -> List[Dict[str, Any]]:
        """Named ranges classified as user inputs."""
        return self.by_classification["input"]

    @property
    def output_ranges(self) -> List[Dict[str, Any]]:
        """Named ranges classified as formula outputs."""
        return self.by_classification["output"]

    def input_ranges_for_sheet(self, sheet: str) -> List[Dict[str, Any]]:
        """Input named ranges on a specific worksheet."""
        return [e for e in self.by_sheet.get(sheet, [])
                if e["classification"] == "input"]

    def find_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Look up a single named range by its exact name."""
        for e in self.entries:
            if e["name"] == name:
                return e
        return None

    def find_by_keyword(self, keyword: str) -> List[Dict[str, Any]]:
        """Find all named ranges whose name contains *keyword* (case-sensitive)."""
        return [e for e in self.entries if keyword in e["name"]]

    def summary(self) -> Dict[str, Any]:
        """Return a summary dict suitable for JSON serialisation in meta output."""
        return {
            "total_named_ranges": len(self.entries),
            "input_count": len(self.by_classification["input"]),
            "output_count": len(self.by_classification["output"]),
            "data_count": len(self.by_classification["data"]),
            "meta_count": len(self.by_classification["meta"]),
            "sheet_counts": {
                s: len(entries) for s, entries in sorted(self.by_sheet.items())
            },
        }

    def to_dict(self) -> Dict[str, Any]:
        """Full catalog as a JSON-serialisable dict."""
        return {
            "entries": [
                {k: v for k, v in e.items() if k != "value" or v is not None}
                for e in self.entries
            ],
            "summary": self.summary(),
        }


# ── Field mapping ──────────────────────────────────────────────────────────────

# Each entry maps a PHPP named range to:
#   (ark_field_path, transform_fn, default_value)
#
# ark_field_path: dotted path into the Platform Building dict, e.g.
#   "treated_floor_area" or "windows.#.u_installed".
#   The "#" placeholder is resolved during component assembly.
#
# transform_fn: fn(raw_value) -> transformed_value, or None for passthrough.
#
# When the named range is absent from the workbook, *default_value* is used.
#
# Mappings are drawn from the PHPP 10 integration map
# (data/PHPP10_integration_map.xlsx) cross-referenced against the PHPP 10 manual
# and the Platform engine.Building dataclass (engine.py).

# ── Building-level scalar mappings ─────────────────────────────────────────
# Named-range names are verified against actual PHPP 10 workbook definedNames
# (tested: "1st PHPP 10.xlsx", "4th PHPP 10.xlsx" from course files).
#
# WARNING: PHPP named-range names are NOT guaranteed stable across workbook
# versions or localisations.  The importer falls back gracefully to defaults
# when a named range is absent.
_BUILDING_SCALARS: Dict[str, Tuple[str, Optional[callable], Any]] = {
    # ── Verification / project data sheet ──────────────────────────────────
    "Nachweis_Innentemperatur":       ("indoor_temp_heating", _safe_float, 20.0),

    # ── Summer sheet (overheating thresholds are here, not Verification) ────
    "Sommer_Uebertemperaturgrenze":   ("indoor_temp_cooling", _safe_float, 25.0),
    "Sommer_Spez_Kapazitaet":         ("spec_heat_capacity", _safe_float, 84.0),

    # ── Areas sheet — TFA ──────────────────────────────────────────────────
    # TFA is the "Energy Reference Area" (EBF = Energiebezugsfläche).
    # The workbook stores it at Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF.
    # Do NOT map Flaechen_Flaecheneingabe_Eigene_Ermittlung_Ueberbaut to TFA —
    # that is the "overbuilt/covered area" and is typically 0 for detached
    # buildings.  Mapping both to the same field caused TFA to be overwritten
    # to 0 (S13 bug fix).
    "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF": ("treated_floor_area", _safe_float, None),

    # ── Ventilation sheet ──────────────────────────────────────────────────
    # PHPP 10 does NOT define Lueftung_Anlage_Luftwechsel,
    # Lueftung_WRG_Waermebereitstellungsgrad, or Lueftung_n50 as named ranges.
    # The actual named ranges are:
    #   - n50: Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel
    #   - Effective HRV: Output_Effektiver_Waermebereitstellungsgrad (output)
    #                    or Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet (input)
    #   - Design ACH: derived from Lueftung_Berechnung_Mittlere_Luftwechsel_Faktoren
    #                 and Lueftung_Auslegungsvolumenstrom
    # We try the actual names plus fallback aliases.
    "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": ("n50", _safe_float, 0.6),
    # Airtightness also available as Output_Luftdichtheit on Verification sheet
    "Output_Luftdichtheit":          ("n50", _safe_float, None),
    # HRV effective — prefer the computed output; the "input" range
    # Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet is mislabelled in
    # PHPP and actually points at the "Location of ventilation unit" dropdown
    # (e.g. "1-Inside thermal envelope"), so a type-index gets misread as a
    # 1.0 efficiency.  _hrv_efficiency_transform rejects type-index values.
    "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet": ("hrv_effective", _hrv_efficiency_transform, None),
    "Output_Effektiver_Waermebereitstellungsgrad":          ("hrv_effective", _hrv_efficiency_transform, None),
    # Don't map Lueftung_WRG_Waermebereitstellungsgrad — it doesn't exist in PHPP 10

    # ── Internal heat gains ─────────────────────────────────────────────────
    "IWQ_Interne_Waermegewinne":     ("internal_gains", _safe_float, 2.1),

    # ── Climate location (informational — not part of Building dataclass) ───
    "Klima_Standort":                ("_climate_location", str, None),
    "Klima_Region":                  ("_climate_region", str, None),

    # ── Project metadata (informational) ────────────────────────────────────
    "Nachweis_Baujahr":              ("_baujahr", _safe_float, None),
    "Nachweis_Zahl_WE":              ("_number_of_units", _safe_float, 1),
    "Nachweis_Neubau_Modernisierung":("_building_type", str, None),
    "Nachweis_Objekt":               ("_project_name", str, None),
    "Nachweis_Ort":                  ("_project_city", str, None),
    "Nachweis_Klasse":               ("_ph_class", str, None),
    "Nachweis_Personenzahl_Projektiert": ("_design_occupancy", _safe_float, None),

    # ── Overbuilt / covered area (informational — geometry metadata) ────────
    "Flaechen_Flaecheneingabe_Eigene_Ermittlung_Ueberbaut": ("_covered_area", _safe_float, None),
}

# ── PHPP named ranges for opaque component lists ────────────────────────────
# These are parallel arrays on the Areas sheet (rows 40-140).  ``a`` and ``b`` are
# the two *dimension* columns (width × height) — the area is COMPUTED as
# ``count × (a×b + own_calc − own_deduction)``, NOT stored.  The assembly reference
# lives in *Bauteilaufbau* (a "NNud-Name" string), resolved against the Components
# sheet catalog.
_OPAQUE_LIST_RANGES = {
    "name":        "Flaechen_Flaecheneingabe_Bauteil_Bezeichnung",
    "group":       "Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe",
    "count":       "Flaechen_Flaecheneingabe_Anzahl",
    "dim_a":       "Flaechen_Flaecheneingabe_a",   # width  [m]
    "dim_b":       "Flaechen_Flaecheneingabe_b",   # height [m]
    "own_calc":    "Flaechen_Flaecheneingabe_Eigene_Ermittlung",
    "own_deduction": "Flaechen_Flaecheneingabe_eigener_Abzug",
    "orientation": "Flaechen_Strahlungsbilanz_Orientierung",
    "tilt":        "Flaechen_Strahlungsbilanz_Neigung",
    "absorptivity":"Flaechen_Absorption",
    "emission":    "Flaechen_Emission",
    "sky_view_reduction": "Flaechen_Strahlungsbilanz_Verschattungsfaktor",
    "variant_type":"Flaechen_Varianten_Oberflaechentyp",
    "assembly_col": "Flaechen_Flaecheneingabe_Bauteilaufbau",  # "NNud-Name" assembly ref
}

# ── PHPP named ranges for window lists ───────────────────────────────────────
# These are parallel arrays (rows 23-174 on the Windows sheet).
_WINDOW_LIST_RANGES = {
    "name":         "Fenster_Bezeichnung_Pos",
    "count":        "Fenster_Anzahl",
    "width_m":      "Fenster_Rohbaumasze_Breite",
    "height_m":     "Fenster_Rohbaumasze_Hoehe",
    "frame_ref":    "Fenster_Rahmen",
    "glazing_ref":  "Fenster_Verglasung",
    "installed":    "Fenster_eingebaut",
    "variant_sel":  "Fenster_Variantenauswahl",
    "orientation_col": "Fenster_Bezeichnung_Pos",  # orientation encoded in name
}

# ── PHPP named ranges for thermal bridges ────────────────────────────────────
# These are parallel arrays (rows 146-245 on the Areas sheet).
_BRIDGE_LIST_RANGES = {
    "name":   "Flaechen_Waermebrueckeneingabe_Bezeichnung",
    "psi":    "Flaechen_Waermebrueckeneingabe_Psi",
    "length": "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge",
}


# ── Extraction ────────────────────────────────────────────────────────────────


# ISO 6946 Table 1 — default surface resistances [m²K/W]
_ISO6946_RSI = {
    "horizontal": 0.13,   # walls — horizontal heat flow
    "upward":     0.10,   # roof/ceiling — upward heat flow
    "downward":   0.17,   # floor — downward heat flow
}
_ISO6946_RSE = 0.04       # exterior surface resistance [m²K/W]

# Assembly-block geometry (PHPP 10 U-values sheet layout, 21-row blocks).
_ASM_BLOCK_ROWS = 21
_ASM_BASE_HEADER_ROW = 7   # first assembly description header row
_ASM_LAYER_START_OFFSET = 6   # layer data start offset from header row
_ASM_LAYER_END_OFFSET = 13    # layer data end offset from header row
_ASM_RSI_OFFSET = 17          # Rsi cell row offset from header row
_ASM_RSE_OFFSET = 18          # Rse cell row offset from header row


def _infer_heat_flow_direction(name: str) -> str:
    """Infer ISO 6946 heat-flow direction from assembly name.
    Returns "horizontal", "upward", or "downward".
    ISO 6946:2017 Table 1 — surface resistances depend on heat flow direction.
    """
    name_lower = name.lower()
    if any(kw in name_lower for kw in ('roof', 'ceiling', 'dach', 'decke', 'hatch')):
        return "upward"
    if any(kw in name_lower for kw in ('floor', 'slab', 'boden', 'ground',
                                        'erdreich', 'bodenplatte')):
        return "downward"
    return "horizontal"
def _extract_assembly_catalog(wb: PHPPWorkbook) -> Dict[int, Dict[str, Any]]:
    """Read the U-values sheet assembly catalog and resolve each assembly's U-value.
    PHPP 10 defines assemblies 1..N on the U-values sheet.  Each assembly has
    named ranges ``U_Werte_Bauteil_N_*`` that point to the layer data, surface
    resistances, and thermal-bridge correction.
    The computed U-value [W/(m²K)] for each assembly is reconstructed from the
    layer build-up per ISO 6946 §6.2:
        R_total = Rsi + sum(d_i / lambda_i) + Rse
        U = 1 / R_total + Delta_U
    with layer thicknesses d_i [m] and thermal conductivities lambda_i [W/(mK)].
    When the workbook's formula-cached values are available (data_only read),
    the surface resistances are read from named ranges; otherwise ISO 6946
    Table 1 defaults are applied based on the inferred heat-flow direction.
    Parameters
    ----------
    wb : PHPPWorkbook
    Returns
    -------
    dict
        {assembly_number: {name, u_value, rsi, rse, delta_u, _has_layer_data}}
        Assembly numbers are 1-based.  Returns empty dict if the U-values sheet
        is absent or has no ``U_Werte_Bauteil_*`` named ranges.
    """
    catalog: Dict[int, Dict[str, Any]] = {}
    sheet_name = "U-values"
    if not wb.has_sheet(sheet_name):
        log.debug("No U-values sheet found; assembly catalog is empty.")
        return catalog
    ws = wb._wb[sheet_name]
    for asm_num in range(1, 101):  # safe upper bound
        prefix = f"U_Werte_Bauteil_{asm_num}_"
        name_nr = f"{prefix}Bezeichnung"
        if name_nr not in wb.named_range_names:
            if asm_num == 1:
                # Maybe the workbook uses a different naming convention —
                # check if any assembly named ranges exist at all.
                any_asm = any("U_Werte_Bauteil_" in n for n in wb.named_range_names)
                if not any_asm:
                    log.debug("No U_Werte_Bauteil_* named ranges found; "
                              "assembly catalog is empty.")
            break  # no more assemblies
        # ── Assembly name ──────────────────────────────────────────────────────
        name = _clean_name(wb.cell_value(name_nr))
        if not name:
            name = f"Assembly {asm_num}"
        # ── Surface resistances (Rsi, Rse) ─────────────────────────────────────
        rsi: Optional[float] = None
        rse: Optional[float] = None
        rsi_rse_nr = f"{prefix}Waermeuebergangswiderstand"
        rsi_rse_vals = wb.column_values(rsi_rse_nr)
        if len(rsi_rse_vals) >= 2:
            rsi = _safe_float(rsi_rse_vals[0])
            rse = _safe_float(rsi_rse_vals[1])
        # Fallback: read directly from the worksheet cells (cached formula values)
        if rsi is None or rse is None:
            base_row = _ASM_BASE_HEADER_ROW + (asm_num - 1) * _ASM_BLOCK_ROWS
            rsi_cell = ws[f"M{base_row + _ASM_RSI_OFFSET}"].value
            rse_cell = ws[f"M{base_row + _ASM_RSE_OFFSET}"].value
            if rsi is None:
                rsi = _safe_float(rsi_cell)
            if rse is None:
                rse = _safe_float(rse_cell)
        # Apply ISO 6946 defaults when formula-cached values are absent
        heat_flow = _infer_heat_flow_direction(name)
        if rsi is None or not (rsi > 0.001):
            rsi = _ISO6946_RSI[heat_flow]
        if rse is None or not (rse > 0.001):
            rse = _ISO6946_RSE
        # ── Delta U (thermal bridge correction) ────────────────────────────────
        # Appendix D.3 / ISO 6946 — corrections for fasteners, anchors, etc.
        delta_u = wb.safe_float(f"{prefix}Delta_U") or 0.0
        # ── Layer resistance sum (sum d/λ) ─────────────────────────────────────
        base_row = _ASM_BASE_HEADER_ROW + (asm_num - 1) * _ASM_BLOCK_ROWS
        r_layers = _sum_layer_resistance_for_asm(ws, base_row)
        has_layer_data = r_layers > 0.0
        # ── Compute U-value ────────────────────────────────────────────────────
        # ISO 6946 §6.2: U = 1 / R_total, with optional Delta_U supplement
        r_total = rsi + r_layers + rse
        if r_total > 0.001 and has_layer_data:
            u_value = round(1.0 / r_total + delta_u, 4)
        elif r_layers <= 0.0 and asm_num <= 10:
            # Assembly has no layer data — this is common for unconfigured
            # assemblies in template workbooks.  Leave u_value as None so
            # the caller knows to use a default.
            u_value = None
            log.debug("Assembly %d (%s): no layer data, U-value unresolved.",
                      asm_num, name)
        else:
            u_value = None
        catalog[asm_num] = {
            "name": name,
            "u_value": u_value,
            "rsi": rsi,
            "rse": rse,
            "delta_u": delta_u,
            "_has_layer_data": has_layer_data,
        }
    return catalog
def _sum_layer_resistance_for_asm(ws, base_row: int) -> float:
    """Sum the thermal resistance d/λ for all layers of an assembly.
    Reads the base (left-side) layer data from columns B (lambda [W/(mK)])
    and C (thickness [mm]) directly from the U-values worksheet.
    PHPP 10 layout: layers occupy rows (base_row+_ASM_LAYER_START_OFFSET)
    through (base_row+_ASM_LAYER_END_OFFSET).
    Returns Σ(d_i / λ_i) in [m²K/W].
    ISO 6946 §6.2: R = sum(d / lambda) for homogeneous layers.
    """
    layer_start = base_row + _ASM_LAYER_START_OFFSET    # row 13 for asm 1
    layer_end = base_row + _ASM_LAYER_END_OFFSET         # row 20 for asm 1
    r_layers = 0.0
    for row in range(layer_start, layer_end + 1):
        lambda_val = _safe_float(ws[f"B{row}"].value)    # [W/(mK)]
        thickness_mm = _safe_float(ws[f"C{row}"].value)  # [mm]
        if (lambda_val is not None and lambda_val > 0.001
                and thickness_mm is not None and thickness_mm > 0):
            r_layers += (thickness_mm / 1000.0) / lambda_val  # mm→m, d/λ
    return r_layers
# ── Extraction ────────────────────────────────────────────────────────────────

# Leading component-id of an Areas ``Bauteilaufbau`` reference, e.g. "03ud" from
# "03ud-Ground Floor External Walls" (or "12ph" from a certified component).
_ASM_REF_RE = re.compile(r"^(\d{1,3}[a-zA-Z]*)")


def _extract_component_catalog(wb: PHPPWorkbook) -> Dict[str, Dict[str, Any]]:
    """Read the Components sheet 'Building assemblies (U-values)' summary.

    Maps each assembly's component id (e.g. ``"03ud"``) to ``{name, u_value}``.
    This is the authoritative U-value source for the Areas sheet's *Bauteilaufbau*
    references: the U-values sheet only carries the standard numbered assemblies,
    while user-defined (``ud``) and certified (``ph``) components live here.

    Layout (fixed columns): id in G, building-system name in H, and the
    cool-temperate (climate-zone 1) U-value in K.  Data rows start at row 13
    (``01ud`` …).  Returns an empty dict when the sheet or section is absent.
    """
    catalog: Dict[str, Dict[str, Any]] = {}
    if not wb.has_sheet("Components"):
        return catalog
    for r in range(13, 256):
        idv = wb.merged_cell_value("Components", f"G{r}")
        if idv is None:
            continue
        id_str = str(idv).strip()
        if not _ASM_REF_RE.fullmatch(id_str):
            continue
        name = wb.merged_cell_value("Components", f"H{r}")
        u = _safe_float(wb.merged_cell_value("Components", f"K{r}"))
        if u is not None and 0.005 <= u <= 5.0:
            catalog[id_str] = {"name": str(name or "").strip(), "u_value": u}
    return catalog


def _extract_opaque_components(
    wb: PHPPWorkbook,
    component_catalog: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Extract opaque envelope components from the Areas sheet.

    PHPP rows 40–140 on the Areas sheet contain up to 100 envelope elements.
    Each element has a group name (e.g. "Exterior wall"), a computed area
    (``count × width × height``), optional orientation/absorptivity, and a
    U-value resolved from its assembly reference.

    **Assembly reference resolution** (PHPP 10):
    The column *Bauteilaufbau* stores a component reference string like
    ``"03ud-Ground Floor External Walls"``.  Its leading id (``"03ud"``) is
    resolved against ``component_catalog`` (the Components-sheet summary) for the
    authoritative U-value.  Unresolved references fall back to physically-plausible
    defaults based on the boundary condition (0.15 W/(m²K) exterior, 0.25 W/(m²K)
    ground).

    Parameters
    ----------
    wb : PHPPWorkbook
    component_catalog : dict, optional
        Result of ``_extract_component_catalog(wb)`` — maps component ids to their
        resolved {name, u_value} dicts.

    Returns a list of dicts suitable for ``engine.OpaqueComponent``.
    """
    components: List[Dict[str, Any]] = []

    def _col_values_by_row(named_range: str) -> Dict[int, Any]:
        """Read a single-column named range as a ``{row_number: value}`` dict.

        Keys the values by their absolute Excel row so that columns with
        different start rows (PHPP writes ``name``/``group`` from row 41 but
        ``area``/``u-value`` from row 40) align on the *same* row rather than
        by list position.  Merged cells resolve to their anchor value.
        """
        out: Dict[int, Any] = {}
        try:
            dn = wb._wb.defined_names[named_range]
            for sheet_name, coord in dn.destinations:
                ws = wb._wb[sheet_name]
                import re as _re
                parts = coord.split(":")
                start_ref = parts[0].replace("$", "")
                m_start = _re.match(r"([A-Z]+)(\d+)", start_ref)
                if not m_start:
                    break
                col_letter = m_start.group(1)
                start_row = int(m_start.group(2))
                end_row = start_row
                if len(parts) == 2:
                    end_ref = parts[1].replace("$", "")
                    m_end = _re.match(r"([A-Z]+)(\d+)", end_ref)
                    if m_end:
                        end_row = int(m_end.group(2))
                for r in range(start_row, end_row + 1):
                    cr = f"{col_letter}{r}"
                    try:
                        out[r] = wb.merged_cell_value(sheet_name, cr)
                    except Exception:
                        out[r] = None
                break
        except (KeyError, AttributeError):
            pass
        return out

    name_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["name"])
    group_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["group"])
    count_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["count"])
    dim_a_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["dim_a"])
    dim_b_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["dim_b"])
    own_calc_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["own_calc"])
    own_deduction_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["own_deduction"])
    assembly_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["assembly_col"])
    orient_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["orientation"])
    tilt_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["tilt"])
    absorpt_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["absorptivity"])
    sky_view_by_row = _col_values_by_row(_OPAQUE_LIST_RANGES["sky_view_reduction"])

    # Window-deduction column X (Areas!$X$40:$X$140): a SUMIF of the window area
    # assigned to each wall row (the Areas sheet nets window openings out of the
    # gross wall area).  No named range covers it, so read the cached value
    # directly and subtract it from the gross area below.
    window_deduction_by_row: Dict[int, Any] = {}
    if wb.has_sheet("Areas"):
        try:
            ws = wb._wb["Areas"]
            for r in range(40, 141):
                window_deduction_by_row[r] = ws[f"X{r}"].value
        except Exception:
            pass

    rows = sorted(
        set(name_by_row) | set(group_by_row) | set(count_by_row)
        | set(dim_a_by_row) | set(dim_b_by_row) | set(assembly_by_row)
        | set(orient_by_row) | set(tilt_by_row) | set(absorpt_by_row)
        | set(sky_view_by_row) | set(window_deduction_by_row)
    )
    if not rows:
        return components

    for r in rows:
        name_val = name_by_row.get(r)
        group_val = group_by_row.get(r)
        orientation_raw = orient_by_row.get(r)
        tilt_raw = tilt_by_row.get(r)
        absorptivity_val = absorpt_by_row.get(r)
        sky_view_val = sky_view_by_row.get(r)
        assembly_raw = assembly_by_row.get(r)

        name = _clean_name(name_val)
        group = _clean_name(group_val)
        absorptivity = _safe_float(absorptivity_val)

        # Area = count × (width × height + own_calc − own_deduction) − window_deduction,
        # mirroring the Areas sheet's computed-area formula Z = N*(P*R + T − V) − X.
        # The X column (SUMIF of window area per wall row) nets window openings out
        # of the gross wall area.
        count = _safe_float(count_by_row.get(r))
        dim_a = _safe_float(dim_a_by_row.get(r))
        dim_b = _safe_float(dim_b_by_row.get(r))
        own_calc = _safe_float(own_calc_by_row.get(r)) or 0.0
        own_deduction = _safe_float(own_deduction_by_row.get(r)) or 0.0
        window_deduction = _safe_float(window_deduction_by_row.get(r)) or 0.0
        n = count if count and count > 0 else 1
        # PHPP area formula: A = N · (a·b + own_calc − own_deduction) − X.  Many rows
        # (e.g. large first-floor wall/roof panels entered via "Eigene Ermittlung")
        # carry their area only in the own_calc column with empty a/b — those must
        # still be counted.  Treat a missing dimension as 0 so a×b = 0 and the
        # own_calc/own_deduction terms still contribute (S13 area under-count fix).
        area = None
        if (dim_a is not None or dim_b is not None
                or own_calc_by_row.get(r) is not None
                or own_deduction_by_row.get(r) is not None
                or window_deduction_by_row.get(r) is not None):
            a_dim = dim_a if dim_a is not None else 0.0
            b_dim = dim_b if dim_b is not None else 0.0
            area = n * (a_dim * b_dim + own_calc - own_deduction) - window_deduction

        # Skip empty rows
        if not name and area is None:
            continue
        if area is None or area <= 0:
            continue

        boundary = _parse_boundary(group)
        role = _parse_role(group) if group else "Unknown"
        orientation = _parse_orientation(orientation_raw)

        # ── Horizontal / ground elements ───────────────────────────────────
        # The orientation column for a roof carries a meaningless compass-like
        # value in some workbooks (e.g. 91.8); the authoritative signal is the
        # Areas group ("Roof/Ceiling") or a zero tilt.  Force roofs to
        # horizontal and clear orientation for ground-coupled elements.
        if role == "Roof":
            orientation = "horizontal"
        elif role in ("Floor", "WallsGround"):
            orientation = None
        elif orientation is None and tilt_raw is not None and _safe_float(tilt_raw) == 0.0:
            # A zero-tilt surface with no cardinal orientation is horizontal.
            orientation = "horizontal"

        # Only set orientation for exterior elements with explicit orientation data
        if boundary != "exterior":
            orientation = None

        # Use default absorptivity if not set
        if absorptivity is None:
            absorptivity = 0.6

        # ── Resolve U-value from the assembly reference (Bauteilaufbau) ────
        # The Areas sheet's Bauteilaufbau column holds a component reference
        # string like "03ud-Ground Floor External Walls". Its leading id ("03ud")
        # keys the Components-sheet catalog, which carries the authoritative
        # U-value (user-defined "ud" and certified "ph" components live there,
        # not on the U-values sheet).
        u_value = None
        asm_id: Optional[str] = None
        assembly_name: str = ""
        resolved = False

        if assembly_raw:
            m = _ASM_REF_RE.match(str(assembly_raw).strip())
            if m:
                asm_id = m.group(1)
                entry = (component_catalog or {}).get(asm_id)
                if entry is not None and entry.get("u_value") is not None:
                    u_value = entry["u_value"]
                    assembly_name = entry.get("name", "")
                    resolved = True

        # Final fallback: unresolved / missing reference → PH-typical default
        if u_value is None or u_value <= 0.001:
            u_value = 0.15 if boundary == "exterior" else 0.25

        comp: Dict[str, Any] = {
            "name": name or f"{role}_{r}",
            "area": area,
            "u_value": u_value,
            "boundary": boundary,
        }
        if orientation:
            comp["orientation"] = orientation
        comp["absorptivity"] = absorptivity
        # Sky-view reduction factor (PHPP "Reduction factor shading") — default 1.0
        # (unobstructed) when the workbook leaves it blank.
        if sky_view_val is not None:
            comp["sky_view_reduction"] = _safe_float(sky_view_val) or 1.0

        # ── Value-source annotation for the U-value ────────────────────────
        if resolved:
            u_source = (
                f"component {asm_id} ({assembly_name}) {u_value} W/(m²K) "
                f"via Areas!{_OPAQUE_LIST_RANGES['assembly_col']}"
            )
        elif asm_id is not None:
            u_source = (
                f"Areas!{_OPAQUE_LIST_RANGES['assembly_col']} ref {asm_id} "
                f"unresolved → default {u_value} W/(m²K)"
            )
        else:
            u_source = f"default {u_value} W/(m²K) ({boundary})"
        comp["_u_source"] = u_source

        # ── Preserve assembly-reference metadata ───────────────────────────
        if asm_id is not None:
            comp["_assembly_ref"] = asm_id
            comp["_assembly_name"] = assembly_name
            if not resolved:
                comp["_assembly_resolved"] = False

        components.append(comp)

    return components


def _synthesize_floor_component(
    opaque_components: List[Dict[str, Any]],
    ground_detail: Dict[str, Any],
    tfa: float,
) -> List[Dict[str, Any]]:
    """Emit a synthetic floor opaque component when the Areas sheet produced none.

    Some PHPP workbooks list only the walls (and roof) on the Areas sheet and
    treat the ground floor as a single element on the Ground sheet — its area
    and U-value live at ``Erdreich_Gebaeudedaten_Flaeche_Bodenplatte`` /
    ``Erdreich_Gebaeudedaten_U_Wert`` rather than as an Areas row.  Without a
    synthetic component the optimizer's ``floor_u`` override has nothing to
    land on.

    The component is **only** added when a real floor U-value *and* floor area
    can be read from the Ground sheet; no U-value is ever invented.  It is
    tagged ``_synthetic`` with provenance in ``_u_source``.

    Parameters
    ----------
    opaque_components : list of dict
        Components already extracted from the Areas sheet.
    ground_detail : dict
        Result of ``_extract_ground_detail(wb)``.
    tfa : float
        Treated floor area — fallback for the synthetic area when the Ground
        sheet does not carry an explicit floor area (still requires a real
        U-value before anything is added).

    Returns the possibly-extended component list (a new list).
    """
    # Never duplicate a floor the Areas sheet already described.
    if any(c.get("boundary") == "ground" for c in opaque_components):
        return opaque_components

    floor_u = ground_detail.get("_ground_floor_u_value")
    if floor_u is None or not (0.005 <= floor_u <= 5.0):
        return opaque_components  # no real floor U-value to source — leave it out

    floor_area = ground_detail.get("floor_area_m2")
    if floor_area is None or floor_area <= 0:
        if not tfa or tfa <= 0:
            return opaque_components
        floor_area = tfa

    comp: Dict[str, Any] = {
        "name": "GroundFloor",
        "area": round(float(floor_area), 3),
        "u_value": round(float(floor_u), 4),
        "boundary": "ground",
        "absorptivity": 0.6,
        "_synthetic": True,
        "_u_source": (
            f"Ground!Erdreich_Gebaeudedaten_U_Wert ({floor_u:.4f} W/(m²K)) — "
            f"synthetic floor from Ground sheet (no floor row with area on Areas sheet)"
        ),
    }
    return opaque_components + [comp]


# Row-section labels on the Windows sheet that are NOT actual windows.
# Used to guard against summary/header rows being miscounted as windows.
_NON_WINDOW_NAMES = {
    "north", "east", "south", "west", "horizontal", "total",
    "total or average value for a", "nord", "ost", "sued",
    "sum", "average", "mean",
}

# Summary-block orientation labels → Platform orientation vocabulary.
_WINDOW_SUMMARY_ORIENTATIONS = {
    "north": "north", "nord": "north",
    "east": "east", "ost": "east", "osten": "east",
    "south": "south", "süd": "south", "sued": "south",
    "west": "west",
    "horizontal": "horizontal",
}


def _extract_window_thermal_summary(wb: PHPPWorkbook) -> Dict[str, Dict[str, float]]:
    """Read the Windows sheet orientation-summary block.

    PHPP 10's Windows sheet has a summary block above the detail table (rows
    8-14 in the EN template) with one row per orientation
    (North/East/South/West/Horizontal) giving the area-weighted installed
    window U-value ("Window Uw installed") and g-value.  These are the real
    workbook numbers that replace the fabricated PH-default constants when
    the summary block is present.

    Columns are located by header text (not hard-coded) so the reader stays
    robust to localisation and template drift.

    Returns ``{orientation: {"u_installed": float, "g_value": float}}``, or an
    empty dict when the summary block cannot be located.
    """
    if not wb.has_sheet("Windows"):
        return {}
    ws = wb._wb["Windows"]
    max_row = min(ws.max_row or 200, 40)
    max_col = min(ws.max_column or 431, 60)

    def _header_text(col: int, rows: range) -> str:
        parts = []
        for r in rows:
            v = ws.cell(r, col).value
            if v is not None and str(v).strip():
                parts.append(str(v).strip().lower())
        return " | ".join(parts)

    # 1. Locate the summary orientation column (header contains "orientation").
    orient_col = None
    for c in range(1, max_col + 1):
        if "orientation" in _header_text(c, range(1, 25)):
            orient_col = c
            break
    if orient_col is None:
        return {}

    # 2. Locate the g-value and Uw columns by header text.
    g_col = uw_col = None
    for c in range(1, max_col + 1):
        joined = _header_text(c, range(1, 22))
        if g_col is None and re.search(r"g[\s-]?value|g[\s-]?wert", joined):
            g_col = c
        if uw_col is None and re.search(r"\buw\b", joined):
            uw_col = c
    if g_col is None or uw_col is None:
        return {}

    # 3. Find the summary header row (the row carrying the "g-value"/"Uw"
    # labels), then locate the glazing-fraction, shading, and dirt columns by
    # exact cell label on that row.  Exact-match avoids false hits such as the
    # "windows and shading" section title in rows 1-7.  PHPP's per-orientation
    # solar reduction factor is U = shading · dirt · non-perpendicular(0.85) ·
    # glazing-fraction, so reading its components lets us reproduce the
    # workbook's own solar gains instead of assuming frame_fraction=0.30 and
    # no shading.
    header_row = None
    for r in range(1, max_row + 1):
        v = ws.cell(r, g_col).value
        if v is not None and re.search(r"g[\s-]?value|g[\s-]?wert", str(v).strip().lower()):
            header_row = r
            break

    glazing_col = shading_col = dirt_col = None
    if header_row is not None:
        for c in range(1, max_col + 1):
            v = ws.cell(header_row, c).value
            if v is None:
                continue
            tok = str(v).strip().lower().replace("\n", " ")
            if glazing_col is None and re.search(r"fraction|glasanteil", tok):
                glazing_col = c
            if shading_col is None and re.search(r"^(shading|verschattung)$", tok):
                shading_col = c
            if dirt_col is None and re.search(r"^(dirt|verschmutzung|schmutz)$", tok):
                dirt_col = c

    summary: Dict[str, Dict[str, float]] = {}
    for r in range(1, max_row + 1):
        label = ws.cell(r, orient_col).value
        if label is None:
            continue
        key = _WINDOW_SUMMARY_ORIENTATIONS.get(str(label).strip().lower())
        if key is None:
            continue
        entry: Dict[str, float] = {}
        uw_val = _safe_float(ws.cell(r, uw_col).value)
        g_val = _safe_float(ws.cell(r, g_col).value)
        if uw_val is not None and 0.1 <= uw_val <= 10.0:
            entry["u_installed"] = uw_val
        if g_val is not None and 0.0 < g_val <= 1.0:
            entry["g_value"] = g_val
        if glazing_col is not None:
            gf = _safe_float(ws.cell(r, glazing_col).value)
            if gf is not None and 0.0 < gf <= 1.0:
                entry["glazing_fraction"] = gf
        if shading_col is not None:
            sh = _safe_float(ws.cell(r, shading_col).value)
            if sh is not None and 0.0 < sh <= 1.0:
                entry["shading"] = sh
        if dirt_col is not None:
            dr = _safe_float(ws.cell(r, dirt_col).value)
            if dr is not None and 0.0 < dr <= 1.0:
                entry["dirt"] = dr
        if entry:
            summary[key] = entry
    return summary


def _extract_windows(wb: PHPPWorkbook) -> List[Dict[str, Any]]:
    """Extract windows from the Windows sheet.

    PHPP rows 23–174 on the Windows sheet.  Windows reference component
    database entries for frame and glazing, which means we cannot read
    U_installed and g_value directly from named ranges.  We extract
    what we can (count, area, orientation) and flag the rest for
    component-database lookup.

    The Windows sheet is row-section aware: a summary block (rows 8-14)
    carries per-orientation installed Uw and g-value, while the detail table
    (rows 23+) carries one row per window.  We read the real summary Uw/g and
    apply them per orientation, and we never count summary/header rows as
    windows.

    Returns a list of dicts suitable for ``engine.Window``.
    """
    pos_names = wb.column_values(_WINDOW_LIST_RANGES["name"])
    counts = wb.column_values(_WINDOW_LIST_RANGES["count"])
    widths = wb.column_values(_WINDOW_LIST_RANGES["width_m"])
    heights = wb.column_values(_WINDOW_LIST_RANGES["height_m"])
    installed = wb.column_values(_WINDOW_LIST_RANGES["installed"])
    frame_refs = wb.column_values(_WINDOW_LIST_RANGES["frame_ref"])
    glazing_refs = wb.column_values(_WINDOW_LIST_RANGES["glazing_ref"])

    # Section-aware: read the real per-orientation installed Uw / g-value from
    # the Windows sheet summary block (when present), so we stop fabricating
    # U/g defaults and use the workbook's own numbers keyed by orientation.
    thermal_summary = _extract_window_thermal_summary(wb)

    windows: List[Dict[str, Any]] = []
    n = max(len(pos_names), len(widths), len(heights), len(installed))
    if n == 0:
        return windows

    # Pad all lists
    def _pad(lst, n_target):
        while len(lst) < n_target:
            lst.append(None)
    for lst in [pos_names, counts, widths, heights, installed, frame_refs, glazing_refs]:
        _pad(lst, n)

    # Frame opaque sol-air data (PHPP "Solar Rahmen": frame U-value + reduction factor).
    # No named range covers the frame U-value (Windows!JU "Rahmen-U") or the frame
    # reduction factor (Shading!AO "rS"), so read those raw columns for rows 23–174 in
    # parallel with the window list (same row order).  When absent the engine falls
    # back to a PH-typical frame U (3.0 W/(m²·K)) and the window's composite shading.
    frame_u_vals: List[Any] = []
    frame_area_vals: List[Any] = []
    frame_shading_vals: List[Any] = []
    try:
        ws_win = wb._wb["Windows"]
        ws_sh = wb._wb["Shading"]
        for _r in range(23, 175):
            frame_u_vals.append(ws_win[f"JU{_r}"].value)
            frame_area_vals.append(ws_win[f"DS{_r}"].value)
            frame_shading_vals.append(ws_sh[f"AO{_r}"].value)
    except Exception:
        frame_u_vals = []
        frame_area_vals = []
        frame_shading_vals = []
    _pad(frame_u_vals, n)
    _pad(frame_area_vals, n)
    _pad(frame_shading_vals, n)

    for i in range(n):
        pos_name = _clean_name(pos_names[i])
        width = _safe_float(widths[i])
        height = _safe_float(heights[i])
        count = _safe_float(counts[i])
        installed_flag = installed[i]
        frame_ref = frame_refs[i]
        glazing_ref = glazing_refs[i]
        u_frame = _safe_float(frame_u_vals[i])
        frame_area = _safe_float(frame_area_vals[i])
        frame_shading = _safe_float(frame_shading_vals[i])

        # ── Skip empty/dummy rows aggressively ──
        # PHPP template rows often have residual data (dashes, zeroes, empty strings)
        # that are not actual windows. Only count rows with meaningful data.
        if not pos_name or pos_name in ("-", "--", "---", ".", ".."):
            continue

        # ── Section-boundary guard (E) ──
        # Never treat summary/header/section-label rows as windows.  These
        # appear when a workbook's window named range leaks into the summary
        # block ("North", "East", "Total", …).
        if pos_name.strip().lower() in _NON_WINDOW_NAMES:
            continue

        # Area: width × height must both be positive
        window_area = 0.0
        if width and height and width > 0 and height > 0:
            window_area = round(width * height, 3)

        # Skip windows with no area AND no meaningful orientation name
        if window_area <= 0:
            # Check if the name suggests it's a real window despite missing dimensions
            has_real_name = bool(re.search(r"(?:win|window|fenster|fen|door|tür)", pos_name, re.I))
            if not has_real_name:
                continue
            window_area = 1.5  # placeholder for real windows without dimensions

        # Orientation from position name (PHPP convention: "Window S-1" etc).
        # Cardinal direction is parsed from the window NAME (e.g. "Win_007_N"
        # → north, "Roof-6360" → horizontal).  An unresolved orientation is
        # surfaced in _orientation_source rather than silently invented.
        orientation = _parse_orientation(pos_name)

        # Detect installed U/g: prefer the real per-orientation summary values
        # from the workbook, then the frame/glazing keyword heuristic, then
        # PH defaults.  Every source is annotated so downstream consumers can
        # distinguish a real U-value from an estimate.
        u_installed = 0.85   # default PH triple-glazed
        g_value = 0.50       # default PH triple-glazed
        frame_fraction = 0.30
        shading_factor = 1.0  # default: no shading reduction (PHPP applies per-orientation shading)
        u_source = "estimated (PH triple-glazed default — not read from workbook)"
        g_source = "estimated (PH triple-glazed default — not read from workbook)"

        summary_entry = thermal_summary.get(orientation) if orientation else None
        if summary_entry:
            if summary_entry.get("u_installed") is not None:
                u_installed = summary_entry["u_installed"]
                u_source = (
                    f"Windows!summary 'Window Uw installed' ({orientation}-oriented)"
                )
            if summary_entry.get("g_value") is not None:
                g_value = summary_entry["g_value"]
                g_source = (
                    f"Windows!summary 'g-value' ({orientation}-oriented)"
                )
            # Solar-gain reduction: PHPP's glazing fraction (S) and shading (P) ×
            # dirt (Q) factors.  frame_fraction = 1 − glazing fraction, and the
            # composite shading factor = P × Q (the engine already applies the
            # 0.85 non-perpendicular factor as F_W).  This reproduces the
            # workbook's own per-orientation solar reduction instead of the
            # uniform 0.30 frame / no-shading defaults.
            if summary_entry.get("glazing_fraction") is not None:
                frame_fraction = min(max(
                    1.0 - summary_entry["glazing_fraction"], 0.0), 0.95)
            if summary_entry.get("shading") is not None:
                shading_factor = summary_entry["shading"] * summary_entry.get("dirt", 0.95)

        # If the summary block is absent, fall back to keyword clues from the
        # frame/glazing reference strings (annotated as estimates).
        if summary_entry is None and isinstance(frame_ref, str):
            frame_lower = frame_ref.lower()
            if "alu" in frame_lower or "alum" in frame_lower:
                u_installed = 0.90
                frame_fraction = 0.25
                u_source = "estimated from frame reference ('alu')"
            elif "holz" in frame_lower or "timber" in frame_lower or "wood" in frame_lower:
                u_installed = 0.80
                frame_fraction = 0.30
                u_source = "estimated from frame reference ('timber')"
            elif "pvc" in frame_lower or "vinyl" in frame_lower:
                u_installed = 0.95
                frame_fraction = 0.30
                u_source = "estimated from frame reference ('pvc')"
        if summary_entry is None and isinstance(glazing_ref, str):
            glazing_lower = glazing_ref.lower()
            if "triple" in glazing_lower or "3-fach" in glazing_lower:
                g_value = 0.50
                g_source = "estimated from glazing reference ('triple')"
            elif "double" in glazing_lower or "2-fach" in glazing_lower:
                g_value = 0.60
                u_installed = max(u_installed, 1.10)
                g_source = "estimated from glazing reference ('double')"
            elif "quad" in glazing_lower or "4-fach" in glazing_lower:
                g_value = 0.40
                u_installed = min(u_installed, 0.65)
                g_source = "estimated from glazing reference ('quad')"

        # If not marked as "installed", skip
        if installed_flag is not None and str(installed_flag).strip().lower() in ("no", "nein", "0", "false"):
            continue

        windows.append({
            "name": pos_name,
            "area": round(window_area, 3),
            "u_installed": u_installed,
            "g_value": g_value,
            "frame_fraction": frame_fraction,
            "shading_factor": round(shading_factor, 4),
            # Frame opaque sol-air data (PHPP "Solar Rahmen"); None → engine default
            "u_frame": u_frame,
            "frame_area": frame_area,
            "frame_shading": frame_shading,
            "orientation": orientation or "south",
            "_orientation_source": (
                f"Windows!{_WINDOW_LIST_RANGES['name']} name '{pos_name}'"
                if orientation else "unresolved (defaulted to south)"
            ),
            "_u_source": u_source,
            "_g_source": g_source,
            "_frame_ref": str(frame_ref) if frame_ref else None,
            "_glazing_ref": str(glazing_ref) if glazing_ref else None,
            "_count": int(count) if count and count > 0 else 1,
        })

    return windows


def _extract_thermal_bridges(wb: PHPPWorkbook) -> List[Dict[str, Any]]:
    """Extract thermal bridges from the Areas sheet rows 146-245."""
    names = wb.column_values(_BRIDGE_LIST_RANGES["name"])
    psis = wb.column_values(_BRIDGE_LIST_RANGES["psi"])
    lengths = wb.column_values(_BRIDGE_LIST_RANGES["length"])

    bridges: List[Dict[str, Any]] = []
    n = max(len(names), len(psis), len(lengths))
    if n == 0:
        return bridges

    def _pad(lst, n_target):
        while len(lst) < n_target:
            lst.append(None)
    _pad(names, n)
    _pad(psis, n)
    _pad(lengths, n)

    for i in range(n):
        name = _clean_name(names[i])
        psi = _safe_float(psis[i])
        length = _safe_float(lengths[i])

        if not name:
            continue
        if psi is None or length is None or length <= 0:
            continue

        bridges.append({
            "name": name,
            "psi": psi,
            "length": length,
        })

    return bridges


def _detect_variants(wb: PHPPWorkbook) -> Optional[Dict[str, Any]]:
    """Check if the workbook has a Variants sheet with multiple design variants.

    PHPP Variants sheet stores up to 100 columns of alternative designs,
    each overriding selected named ranges.  Returns metadata about the
    variants found, or None if the sheet is empty/absent.
    """
    if not wb.has_sheet("Variants"):
        return None

    # Variant names are in Varianten_Variantennamen (row 8, columns G-DA)
    variant_names_raw = wb.row_range_values("Varianten_Variantennamen")
    if not variant_names_raw:
        return None

    # variant_names_raw[0] is the row array
    names = [str(v).strip() for v in variant_names_raw[0] if v is not None and str(v).strip()]
    if not names:
        return None

    # Check how many variants are active
    active_var = wb.cell_value("Varianten_aktive")
    last_var = wb.safe_float("Varianten_letzteVariante")

    return {
        "variant_count": len(names),
        "variant_names": names,
        "active_variant": str(active_var).strip() if active_var else None,
        "last_variant_index": int(last_var) if last_var else len(names),
        "sheet": "Variants",
        "note": "Variants sheet detected — extracted values reflect the active variant. "
                "Use the variant parameter to select a different column.",
    }


def _extract_ventilation_detail(wb: PHPPWorkbook) -> Dict[str, Any]:
    """Extract detailed ventilation parameters from the Ventilation sheet.

    PHPP ventilation named ranges cover MVHR type, efficiency, airflow rates,
    and summer bypass.  We extract what maps directly to engine.Building fields
    and return a supplementary dict.

    PHPP 10 actual named range names (verified against workbook definedNames):
    - n50:  Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel  [Ventilation M23]
    - HRV:  Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet    [Ventilation K86]
    - Vol:  Lueftung_Auslegungsvolumenstrom                         [Ventilation N68]
    - ACH:  Lueftung_Berechnung_Mittlere_Luftwechsel_Faktoren       [Ventilation N75]
    """
    detail: Dict[str, Any] = {}

    # Airtightness n50 — try actual PHPP 10 name, then fallback aliases
    for nr_name in (
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel",  # PHPP 10 actual
        "Output_Luftdichtheit",                                      # Verification sheet
        "Lueftung_n50",                                              # legacy alias
        "Lueftung_Drucktest_n50",                                    # legacy alias
    ):
        n50 = wb.safe_float(nr_name)
        if n50 is not None and n50 > 0:
            detail["n50"] = n50
            break

    # HRV effectiveness — prefer the authoritative computed output, then the
    # (mislabelled) input range.  PHPP's
    # Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet range actually
    # points at the "Location of ventilation unit" dropdown, whose first cell
    # is a type index ("1-Inside thermal envelope") rather than an efficiency.
    for nr_name in (
        "Output_Effektiver_Waermebereitstellungsgrad",             # computed output (authoritative)
        "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet",   # mislabelled input (type index)
    ):
        raw = wb.cell_value(nr_name)
        if raw is None:
            continue
        hrv = _hrv_efficiency_transform(raw)
        if hrv is None:
            # A type-index / non-numeric value — annotate rather than guess.
            detail["_hrv_source"] = (
                f"{_nr_cell_ref(wb, nr_name)} ({nr_name} → type index / "
                f"'{raw}' — efficiency unresolved)"
            )
            continue
        detail["hrv_effective"] = hrv
        detail["_hrv_source"] = (
            f"{_nr_cell_ref(wb, nr_name)} ({nr_name})"
        )
        break

    # Design air change rate — prefer the workbook's average air change rate for
    # the heating period (Output_mittlerer_Luftwechsel, Ventilation!J32), which is
    # the effective nV,system the monthly balance consumes (design flow × occupancy
    # factor ÷ VV).  Fall back to volume-flow/net-volume derivation when absent.
    vol_flow = wb.safe_float("Lueftung_Auslegungsvolumenstrom")  # m³/h
    if vol_flow is not None and vol_flow > 0:
        detail["_design_vol_flow_m3h"] = vol_flow

    mean_ach = wb.safe_float("Output_mittlerer_Luftwechsel")
    if mean_ach is not None and mean_ach > 0:
        detail["vent_design_ach"] = mean_ach
        detail["_ach_source"] = (
            f"{_nr_cell_ref(wb, 'Output_mittlerer_Luftwechsel')} "
            f"(Output_mittlerer_Luftwechsel)"
        )

    # Mean air change factor (dimensionless multiplier for occupancy schedule)
    ach_factor = wb.safe_float("Lueftung_Berechnung_Mittlere_Luftwechsel_Faktoren")
    if ach_factor is not None and ach_factor > 0:
        detail["_ach_occupancy_factor"] = ach_factor

    # Ventilation system type
    system_type = wb.cell_value("Lueftung_Art_Der_Lueftungsanlage")
    if system_type is not None:
        detail["_ventilation_type"] = str(system_type).strip()

    return detail


def _extract_ground_detail(wb: PHPPWorkbook) -> Dict[str, Any]:
    """Extract ground-coupling parameters from the Ground sheet.

    PHPP 10 Ground sheet stores soil properties, floor geometry, edge insulation,
    and basement dimensions across several named-range groups:

    - Erdreich_Eigenschaften_* — soil thermal properties
    - Erdreich_Gebaeudedaten_* — building/floor geometry
    - Erdreich_Randdaemmung_* — edge insulation (horizontal or vertical)
    - Erdreich_Kellergeschoss_* — basement parameters (if applicable)

    Returns a dict of ``engine.GroundModel``-compatible fields plus metadata,
    or an empty dict when the Ground sheet is absent/empty.

    PWE-T7: extracted fields feed into ``engine.GroundModel`` for full ISO 13370
    ground coupling with real soil properties, perimeter, and edge insulation.
    """
    detail: Dict[str, Any] = {}

    # ── Soil properties ──────────────────────────────────────────────────────
    soil_lambda = wb.safe_float("Erdreich_Eigenschaften_Waermeleitfaehigkeit")
    if soil_lambda is not None and soil_lambda > 0:
        detail["soil_conductivity_w_mk"] = soil_lambda

    soil_capacity = wb.safe_float("Erdreich_Eigenschaften_Waermekapazitaet")
    if soil_capacity is not None and soil_capacity > 0:
        # PHPP stores in kJ/(m³·K); convert to J/(m³·K) for engine
        detail["soil_heat_capacity_kj_m3k"] = soil_capacity
        if soil_capacity > 100:
            detail["_soil_rho_cp"] = soil_capacity * 1000.0  # kJ→J

    # ── Floor geometry ───────────────────────────────────────────────────────
    floor_area = wb.safe_float("Erdreich_Gebaeudedaten_Flaeche_Bodenplatte")
    if floor_area is not None and floor_area > 0:
        detail["floor_area_m2"] = floor_area

    floor_u = wb.safe_float("Erdreich_Gebaeudedaten_U_Wert")
    if floor_u is not None and floor_u > 0:
        detail["_ground_floor_u_value"] = floor_u

    # Floor perimeter (exposed) — PHPP may store it explicitly or derive from area
    perimeter = wb.safe_float("Erdreich_Gebaeudedaten_Exponierter_Umfang")
    if perimeter is not None and perimeter > 0:
        detail["exposed_perimeter_m"] = perimeter
    elif floor_area is not None and floor_area > 0:
        # PHPP also stores perimeter as derived value
        peri_derived = wb.safe_float("Erdreich_Gebaeudedaten_Umfang")
        if peri_derived is not None and peri_derived > 0:
            detail["exposed_perimeter_m"] = peri_derived

    # ── Edge insulation (ISO 13370 §5.3) ─────────────────────────────────────
    # PHPP stores edge insulation as either:
    #   - horizontal (Randdaemmung_horizontal) — width D [m] + R-value [m²·K/W]
    #   - vertical (Randdaemmung_vertikal)     — depth D [m] + R-value [m²·K/W]
    edge_r = wb.safe_float("Erdreich_Randdaemmung_R_Wert")
    if edge_r is not None and edge_r > 0:
        detail["edge_insulation_r_m2k_w"] = edge_r

    # Width/depth: try horizontal first, then vertical, then generic
    for nr_name in (
        "Erdreich_Randdaemmung_horizontal_Breite",
        "Erdreich_Randdaemmung_vertikal_Tiefe",
        "Erdreich_Randdaemmung_Breite",
    ):
        edge_width = wb.safe_float(nr_name)
        if edge_width is not None and edge_width > 0:
            detail["edge_insulation_width_m"] = edge_width
            break

    # Edge insulation type (horizontal/vertical/none)
    edge_type = wb.cell_value("Erdreich_Randdaemmung_Art")
    if edge_type is not None:
        detail["_edge_insulation_type"] = str(edge_type).strip()

    # ── Basement ─────────────────────────────────────────────────────────────
    basement_depth = wb.safe_float("Erdreich_Kellergeschoss_Tiefe")
    if basement_depth is not None and basement_depth > 0:
        detail["basement_depth_m"] = basement_depth

    # Basement wall U-value
    basement_u = wb.safe_float("Erdreich_Kellergeschoss_U_Wert_Wand")
    if basement_u is not None and basement_u > 0:
        detail["_basement_wall_u_value"] = basement_u

    # ── Legacy backward-compatible keys ──────────────────────────────────────
    if "soil_conductivity_w_mk" in detail:
        detail["_soil_conductivity"] = detail["soil_conductivity_w_mk"]
    if "floor_area_m2" in detail:
        detail["_ground_floor_area"] = detail["floor_area_m2"]
    if "_ground_floor_u_value" in detail:
        detail["_ground_floor_u_value"] = detail["_ground_floor_u_value"]

    return detail


def _infer_net_volume(building: Dict[str, Any]) -> float:
    """Infer the ventilation reference volume VV from TFA and clear height.

    PHPP's ventilation sheet uses VV = ATFA × h (the "Reference volume for the
    ventilation system"), so match that rather than applying a net/gross 0.76
    factor.  ISO 52016-1 / PHPP: the ventilation heat-loss coefficient uses the
    treated-floor-area × room-height volume.
    """
    if building.get("net_volume", 0.0) > 0:
        return building["net_volume"]
    tfa = building.get("treated_floor_area", 100.0)
    clear_h = building.get("clear_height", 2.5)
    return tfa * clear_h


def _validate_building(building: Dict[str, Any]) -> List[str]:
    """Validate extracted building values against physically plausible ranges.

    Returns a list of human-readable warning strings.  An empty list means
    all values passed basic sanity checks.
    """
    warnings_list: List[str] = []

    for field, (lo, hi) in _PHYSICAL_BOUNDS.items():
        if field in building:
            val = building[field]
            if isinstance(val, (int, float)) and _is_finite(val):
                if val < lo:
                    warnings_list.append(
                        f"{field}={val} below plausible minimum {lo} — may be a unit error"
                    )
                elif val > hi:
                    warnings_list.append(
                        f"{field}={val} above plausible maximum {hi} — may be a unit error"
                    )

    # Opaque components
    for i, comp in enumerate(building.get("opaque_components", [])):
        for fld, (lo, hi) in [("area", (_PHYSICAL_BOUNDS["area"])),
                               ("u_value", (_PHYSICAL_BOUNDS["u_value"])),
                               ("absorptivity", (_PHYSICAL_BOUNDS["absorptivity"]))]:
            val = comp.get(fld)
            if isinstance(val, (int, float)) and _is_finite(val):
                if val < lo:
                    warnings_list.append(
                        f"opaque_components[{i}].{fld}={val} below minimum {lo}"
                    )
                elif val > hi:
                    warnings_list.append(
                        f"opaque_components[{i}].{fld}={val} above maximum {hi}"
                    )

    # Windows
    for i, win in enumerate(building.get("windows", [])):
        for fld, (lo, hi) in [("area", (_PHYSICAL_BOUNDS["area"])),
                               ("u_installed", (_PHYSICAL_BOUNDS["u_installed"])),
                               ("g_value", (_PHYSICAL_BOUNDS["g_value"])),
                               ("frame_fraction", (_PHYSICAL_BOUNDS["frame_fraction"]))]:
            val = win.get(fld)
            if isinstance(val, (int, float)) and _is_finite(val):
                if val < lo:
                    warnings_list.append(
                        f"windows[{i}].{fld}={val} below minimum {lo}"
                    )
                elif val > hi:
                    warnings_list.append(
                        f"windows[{i}].{fld}={val} above maximum {hi}"
                    )

    # Thermal bridges
    for i, tb in enumerate(building.get("thermal_bridges", [])):
        for fld, (lo, hi) in [("psi", (_PHYSICAL_BOUNDS["psi"])),
                               ("length", (_PHYSICAL_BOUNDS["length"]))]:
            val = tb.get(fld)
            if isinstance(val, (int, float)) and _is_finite(val):
                if val < lo:
                    warnings_list.append(
                        f"thermal_bridges[{i}].{fld}={val} below minimum {lo}"
                    )
                elif val > hi:
                    warnings_list.append(
                        f"thermal_bridges[{i}].{fld}={val} above maximum {hi}"
                    )

    return warnings_list


# ── Systems field mappings ────────────────────────────────────────────────────
# Systems-level fields mapped from DHW+Distribution, Electricity, PV, PER, and
# Verification sheets.  Many of these are OUTPUT named ranges (formula-calculated)
# because the per-m² final values are derived by PHPP from per-person inputs.
# We read them via data_only=True to get the cached computed values.
#
# NOTE: these are source-of-truth values from the PHPP workbook for KPI validation
# (§S13-P4), not necessarily runtime inputs to the Platform engine.  The engine has its
# own simplified systems model; these values are extracted for cross-comparison.
_BUILDING_SYSTEMS: Dict[str, Tuple[str, Optional[callable], Any]] = {
    # ── DHW useful heat [kWh/(m²·a)] ────────────────────────────────────────
    # PHPP computes this from per-person DHW demand, distribution losses, and
    # solar-DHW fraction.  Read the final per-m² value.
    "Output_Nutzwaerme_WW":           ("dhw_demand", _safe_float, 15.0),
    # ── Household electricity [kWh/(m²·a)] ────────────────────────────────────
    "Output_Haushaltsstrom":          ("household_electricity", _safe_float, 15.0),
    # ── PV generation [kWh/(m²·a)] ───────────────────────────────────────────
    # PHPP names vary by version: Output_Solarlast on Verification sheet,
    # Output_PER_Erzeugung on PER/Verification.  Try both.
    "Output_PER_Erzeugung":           ("pv_generation", _safe_float, 0.0),
    "Output_Solarlast":               ("pv_generation", _safe_float, None),
    # ── Space-heating SPF ─────────────────────────────────────────────────────
    # PHPP does not store a single "SPF" named range.  We derive it from the
    # heat generator type and the Seasonal Performance Factor if available.
    # The PE_Wirkungsgrad_Heizung field holds the efficiency for boilers;
    # for heat pumps, PHPP uses the certified COP from the component database.
    "PE_Wirkungsgrad_Heizung":        ("heating_spf", _safe_float, 2.5),
    # ── DHW SPF ───────────────────────────────────────────────────────────────
    "PE_Wirkungsgrad_Warmwasser":     ("dhw_spf", _safe_float, 2.3),
}

# ── PHPP output ranges read for KPI cross-validation (§S13-P4) ────────────────
# These are the Verification-sheet output values we compare Platform engine results
# against.  Each maps a PHPP named range to a KPI key used in the comparison dict.
_VALIDATION_OUTPUT_RANGES: Dict[str, str] = {
    "Output_Heizwaerme_Monatsverfahren":  "specific_heating_demand_kwh_m2",  # kWh/m²a
    "Output_Heizlast":                    "heating_load_w_m2",               # W/m²
    "Output_PER_Bedarf":                  "per_demand_kwh_m2a",              # kWh/m²a
    "Output_Primaerenergiekennwert":      "per_primary_kwh_m2a",             # kWh/m²a
    "Output_Uebertemperaturhaeufigkeit":  "overheating_frequency_pct",       # %
    "Output_Nutzkaeltebedarf":            "specific_cooling_demand_kwh_m2",  # kWh/m²a
    "Output_Luftdichtheit":               "n50",                              # h⁻¹
    "Output_EBF":                         "treated_floor_area",               # m²
}


# ── Exact recalculated outputs (LibreOffice) ──────────────────────────────────
# Reads the Verification-sheet Output_* KPIs as exact values by recalculating the
# workbook headlessly with LibreOffice and reading cells via python-calamine.
# Falls back to (None, {"status": "cached", ...}) whenever recalc is disabled,
# soffice is missing, or the recalc raises — never lets recalc break the import.


def _exact_outputs(file_path: str, wb: PHPPWorkbook) -> Tuple[Optional[Dict[str, float]], Dict[str, Any]]:
    """Recalculate the workbook and read exact ``Output_*`` values.

    Returns ``(exact_outputs, recalc_info)`` where ``exact_outputs`` is ``None``
    when recalc is disabled/unavailable/failed. ``recalc_info`` is
    ``{"status": "exact"|"cached"|"failed", ...}``.
    """
    if not settings.PHPP_RECALC:
        return None, {"status": "cached", "reason": "recalc disabled"}

    if not phpp_bridge.soffice_available():
        return None, {"status": "cached", "reason": "soffice unavailable"}

    # Resolve each validation KPI named range to its single "Sheet!Cell" coordinate.
    # _nr_cell_ref falls back to the range name itself (no "!") when it cannot resolve.
    coords: Dict[str, str] = {}
    for nr_name, kpi_key in _VALIDATION_OUTPUT_RANGES.items():
        coord = _nr_cell_ref(wb, nr_name)
        if "!" in coord:
            coords[kpi_key] = coord

    # Nothing to read (e.g. a synthetic/minimal workbook with no Output_* ranges):
    # skip the LibreOffice recalc rather than triggering a full-sheet read that can
    # panic python-calamine on empty sheets.
    if not coords:
        return None, {"status": "cached", "reason": "no resolvable output ranges"}

    try:
        exact = phpp_bridge.read_exact_outputs(file_path, coords)
    except phpp_bridge.RecalcUnavailable as exc:
        return None, {"status": "failed", "reason": str(exc)}
    except BaseException as exc:  # noqa: BLE001 - recalc must never break the import
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        # Also catches pyo3_runtime.PanicException (a BaseException, not Exception),
        # raised when python-calamine hits an unreadable sheet in the recalc'd file.
        log.warning("Exact output recalc failed for %s: %s", file_path, exc)
        return None, {"status": "failed", "reason": str(exc)}

    return exact, {"status": "exact", "values_read": len(exact)}


# ── Systems extraction ────────────────────────────────────────────────────────


def _extract_systems(wb: PHPPWorkbook) -> Dict[str, Any]:
    """Extract systems-level building fields from PHPP workbook.

    Reads DHW demand, household electricity, PV generation, heat-generator
    SPF values from the DHW+Distribution, Electricity, PV, and PER sheets.

    Returns a dict of engine.Building-compatible fields, with defaults
    applied when the workbook values are unavailable.

    ISO 52016-1 / PHPP systems model: BODYE criteria require specific PER,
    renewable generation, and SPF values for classification.  The Platform engine
    uses simplified defaults (engine.py:48-51); this function reads the
    PHPP-certified values for cross-validation.
    """
    systems: Dict[str, Any] = {}

    # ── DHW demand per m² TFA ─────────────────────────────────────────────────
    # Output_Nutzwaerme_WW is already in kWh/(m²·a) of useful DHW heat on the
    # Verification sheet.  The DHW+Distribution sheet also carries it.
    for nr_name in ("Output_Nutzwaerme_WW",):
        dhw_val = wb.safe_float(nr_name)
        if dhw_val is not None and dhw_val > 0:
            systems["dhw_demand"] = dhw_val
            break

    # ── Household electricity per m² TFA ──────────────────────────────────────
    for nr_name in ("Output_Haushaltsstrom",):
        elec_val = wb.safe_float(nr_name)
        if elec_val is not None and elec_val > 0:
            systems["household_electricity"] = elec_val
            break

    # ── PV generation per m² TFA ──────────────────────────────────────────────
    for nr_name in ("Output_PER_Erzeugung", "Output_Solarlast"):
        pv_val = wb.safe_float(nr_name)
        if pv_val is not None and pv_val >= 0:
            systems["pv_generation"] = pv_val
            break

    # ── Heat generator efficiency / SPF ───────────────────────────────────────
    # PHPP's PE_Wirkungsgrad_Heizung gives the annual efficiency for boilers
    # (typically 0.80–0.95) or the SPF for heat pumps (2.5–5.0).
    # For boilers < 1.0 is an efficiency; for heat pumps > 1.0 is a COP/SPF.
    eff_heating = wb.safe_float("PE_Wirkungsgrad_Heizung")
    if eff_heating is not None and eff_heating > 0:
        if eff_heating < 1.5:
            # Likely a boiler efficiency — convert to equivalent SPF
            # (electricity-to-heat efficiency for a boiler is the efficiency ×
            #  the PER factor ratio, roughly 1.3/eff ≈ equivalent SPF)
            systems["heating_spf"] = round(eff_heating * 1.3, 2)
        else:
            systems["heating_spf"] = eff_heating

    # ── DHW SPF ───────────────────────────────────────────────────────────────
    eff_dhw = wb.safe_float("PE_Wirkungsgrad_Warmwasser")
    if eff_dhw is not None and eff_dhw > 0:
        if eff_dhw < 1.5:
            systems["dhw_spf"] = round(eff_dhw * 1.3, 2)
        else:
            systems["dhw_spf"] = eff_dhw

    # ── Ventilation design ACH ────────────────────────────────────────────────
    # Derived from design volume flow and net volume if available.
    vol_flow = wb.safe_float("Lueftung_Auslegungsvolumenstrom")  # m³/h
    if vol_flow is not None and vol_flow > 0:
        systems["_design_vol_flow_m3h"] = vol_flow

    # ── PER class from the workbook ───────────────────────────────────────────
    per_class_raw = wb.cell_value("Nachweis_Klasse")
    if per_class_raw is not None:
        per_str = str(per_class_raw).strip()
        for cls in ("Premium", "Plus", "Classic"):
            if cls.lower() in per_str.lower():
                systems["_phpp_per_class"] = cls
                break

    return systems


# ── PHPP output extraction for validation ─────────────────────────────────────


def _extract_phpp_outputs(wb: PHPPWorkbook) -> Dict[str, Optional[float]]:
    """Extract PHPP Verification-sheet output values for KPI cross-validation.

    Reads each output named range in ``_VALIDATION_OUTPUT_RANGES`` and
    returns a dict keyed by Platform KPI name with the PHPP-calculated value.

    Returns None for any output that could not be read (e.g. NAME? errors
    when the workbook has not been recalculated).
    """
    outputs: Dict[str, Optional[float]] = {}
    for nr_name, kpi_key in _VALIDATION_OUTPUT_RANGES.items():
        val = wb.safe_float(nr_name)
        # PHPP returns "#VALUE!" or 0 for unset outputs — treat as None
        if val is not None and val != 0 and nr_name != "Output_Nutzkaeltebedarf":
            outputs[kpi_key] = val
        elif nr_name == "Output_Nutzkaeltebedarf":
            # Cooling may legitimately be 0 (no cooling installed)
            outputs[kpi_key] = val if val is not None else 0.0
        elif val is None:
            outputs[kpi_key] = None
        else:
            outputs[kpi_key] = val
    return outputs


# ── Template detection ────────────────────────────────────────────────────────

# German keywords found in PHPP named-range names.  PHPP uses language-specific
# named ranges for formula portability; these keywords indicate a German-localised
# workbook regardless of the workbook UI language.
_GERMAN_NR_KEYWORDS: List[str] = [
    "Flaeche", "Fenster", "Lueftung", "Waerme", "Erdreich",
    "Heizung", "Heizwaerme", "Nutzwaerme", "Kuehl", "Waermebruecke",
    "Verschattung", "Infiltrationsluftwechsel", "Waermebereitstellungsgrad",
    "Temperatur", "Eigene", "Bezeichnung", "Orientierung", "Neigung",
    "Bauteil", "Volumenstrom", "Wirkungsgrad", "Deckungsgrad",
    "Kapazitaet", "Spez", "Rohdichte", "Leitfaehigkeit",
    "Gebaeude", "Nachweis", "Luftwechsel", "Drucktest",
    "Uebertemperatur", "Primaerenergie", "Berechnung",
    "Auslegungsvolumenstrom", "Solare", "Zertifikats",
    "Haushaltsstrom", "Strombedarf", "Ertrag",
    "Zertifzierung", "Klima",
]

# English keywords that appear in EN-localised PHPP named ranges
# (expected in an English-localised PHPP 10 template).
_ENGLISH_NR_KEYWORDS: List[str] = [
    "Areas_", "Windows_", "Ventilation_", "Heating_", "Cooling_",
    "Summer_", "Ground_", "Shading_", "DHW_",
    "PV_", "PER_", "IHG_", "Climate_",
    "U_values", "U_Values",
]

# Sheet names characteristic of EnerPHit / retrofit templates.
_ERP_SHEET_INDICATORS: List[str] = [
    "Retrofit", "EnerPHit", "Step_by_step",
]

# Sheet names characteristic of PHPP auxiliary Tools workbooks.
_TOOLS_SHEET_INDICATORS: List[str] = [
    "SFH-Aid", "SFH_Aid", "Room data", "Room_data",
    "Ventilation protocol", "Ventilation_protocol",
    "Auxiliary",
]

# Version patterns to match in file names, sheet names, and workbook properties.
# Ordered from most specific to least.
_VERSION_PATTERNS: List[Tuple[str, str]] = [
    ("10.6", "10.6"), ("V10.6", "10.6"), ("v10.6", "10.6"),
    ("V10_6", "10.6"), ("v10_6", "10.6"), ("10_6", "10.6"),
    ("V10", "10"), ("v10", "10"),
]


def _find_missing_fields(building: Dict[str, Any], meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Detect PHPP fields that are missing or still at their default placeholder.

    When a user uploads a PHPP workbook, some named ranges may be absent (the
    workbook was never filled in for those fields) and the importer falls back to
    hard-coded defaults.  These defaults are physically plausible but represent
    unconfirmed user data — the copilot SHOULD ask before using them silently.

    Checks five critical fields (the same set the PHPP certifier first inspects):

    * **Climate location** — ``meta`` has no ``climate_location`` (the
      ``Klima_Standort`` named range was absent from the workbook).
    * **TFA** — ``building.treated_floor_area`` is exactly 100.0 (the importer
      default when ``Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF`` is absent)
      or 0.0.
    * **n50** — ``building.n50`` is exactly 0.6 (the PH default the importer
      uses when no airtightness named range is found).
    * **MVHR** — ``building.hrv_effective`` is 0.0 (default when no HRV named
      range exists; a building with NO ventilation system at all).
    * **Number of units** — ``meta`` has no ``number_of_units`` or it is exactly
      1 (the importer default for ``Nachweis_Zahl_WE``).

    Returns a list of missing-field descriptors, each with:

    * ``field`` — internal key
    * ``label`` — human-readable name
    * ``current_value`` — the value currently in the building/meta dict
    * ``options`` — suggested values for select-type fields
    * ``question`` — a prompt for the user
    * ``priority`` — 1 (highest) to 3 (lowest), for ordering the form
    """
    missing: List[Dict[str, Any]] = []

    # Climate location — absent when Klima_Standort named range wasn't in the workbook
    climate_location = meta.get("climate_location")
    if climate_location is None or (isinstance(climate_location, str) and not climate_location.strip()):
        missing.append({
            "field": "climate_location",
            "label": "Climate location",
            "current_value": None,
            "type": "select",
            "options": [
                {"value": "De Bilt", "label": "De Bilt (NL, cool-temperate)"},
                {"value": "Berlin", "label": "Berlin (DE, cool-temperate)"},
                {"value": "London", "label": "London (UK, temperate)"},
                {"value": "Wien", "label": "Vienna (AT, cool-temperate)"},
                {"value": "Madrid", "label": "Madrid (ES, warm-temperate)"},
                {"value": "Helsinki", "label": "Helsinki (FI, cold)"},
                {"value": "Other", "label": "Other (describe in notes)"},
            ],
            "question": "Which climate location is this building in?",
            "priority": 1,
        })

    # TFA — the importer default of 100 is suspicious; so is 0
    tfa = building.get("treated_floor_area", 100.0)
    if tfa == 100.0 or tfa == 0.0:
        missing.append({
            "field": "treated_floor_area",
            "label": "Treated Floor Area (TFA)",
            "current_value": tfa,
            "type": "number",
            "options": [],
            "question": "What is the treated floor area of this building?",
            "priority": 1,
        })

    # n50 — the PH default is 0.6, which is a design target, not a measured value
    n50 = building.get("n50", 0.6)
    if n50 == 0.6:
        missing.append({
            "field": "n50",
            "label": "Airtightness (n50)",
            "current_value": n50,
            "type": "select",
            "options": [
                {"value": "0.6", "label": "0.6 /h — PH Classic target"},
                {"value": "0.4", "label": "0.4 /h — good airtightness"},
                {"value": "0.3", "label": "0.3 /h — very good airtightness"},
                {"value": "1.0", "label": "1.0 /h — standard construction"},
                {"value": "3.0", "label": "3.0 /h — leaky / unknown"},
            ],
            "question": "What is the building's airtightness (n50 at 50 Pa)?",
            "priority": 2,
        })

    # MVHR — 0.0 means no ventilation system at all (or the field was never filled)
    hrv = building.get("hrv_effective", 0.0)
    if hrv == 0.0:
        missing.append({
            "field": "hrv_effective",
            "label": "MVHR heat recovery efficiency",
            "current_value": hrv,
            "type": "select",
            "options": [
                {"value": "0.85", "label": "85% — good PH-certified MVHR"},
                {"value": "0.90", "label": "90% — high-efficiency MVHR"},
                {"value": "0.75", "label": "75% — standard MVHR"},
                {"value": "0.0", "label": "0% — no MVHR (exhaust-only or natural ventilation)"},
            ],
            "question": "What is the heat recovery efficiency of the ventilation system?",
            "priority": 2,
        })

    # Number of units — 1 is the importer default (Nachweis_Zahl_WE absent)
    num_units = meta.get("number_of_units", 1)
    if num_units is None or num_units == 1:
        missing.append({
            "field": "number_of_units",
            "label": "Number of dwelling units",
            "current_value": num_units if num_units is not None else 1,
            "type": "number",
            "options": [],
            "question": "How many dwelling units are in this building?",
            "priority": 3,
        })

    # Sort by priority
    missing.sort(key=lambda m: m["priority"])
    return missing


# ── detect_template_type ────────────────────────────────────────────────

def _build_missing_fields_form(missing: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build a ``form_composer`` generative-UI event from a missing-fields list.

    The returned dict is emitted as a ``form_composer`` NDJSON event that the
    frontend's GenerativeUI registry renders as an interactive form.  When the
    user submits the form, the response is sent back as a ``_form_response``
    key in the next ``design_context``.

    Returns a dict with:
    * ``form_composer`` — True (marker so the copilot emits it as an event)
    * ``id`` — ``"phpp_missing_fields"``
    * ``title`` — a friendly prompt
    * ``fields`` — array of {id, label, type, current_value, options, question}
    * ``submit_label`` — ``"Apply"``
    """
    fields = []
    for m in missing:
        fields.append({
            "id": m["field"],
            "label": m["label"],
            "type": m.get("type", "number"),
            "current_value": str(m.get("current_value", "")) if m.get("current_value") is not None else "",
            "options": m.get("options", []),
            "question": m.get("question", ""),
        })

    return {
        "form_composer": True,
        "id": "phpp_missing_fields",
        "title": "I found your building, but a few details are missing:",
        "fields": fields,
        "submit_label": "Apply",
    }


# ── PWE-T2: Certified component search and auto-fill ──────────────────────────


# ── Main entry point ──────────────────────────────────────────────────────────


def detect_template_type(wb: PHPPWorkbook) -> Dict[str, Any]:
    """Detect the PHPP template type, version, and language from a workbook.

    Analyses sheet names, named-range name language, workbook metadata,
    and file-name hints to classify the workbook into one of five PHPP
    template types: standard, variants, erp, easyph, or tools.

    Detection priority (strongest signal first):
    1. Sheet names — reliable and fast.
    2. Named-range content — confirms populated Variants.
    3. Named-range name language — German vs English keyword ratio.
    4. Version — from filename, workbook properties, or sheet names.

    Parameters
    ----------
    wb : PHPPWorkbook
        An already-opened PHPP workbook.

    Returns
    -------
    dict
        Keys: template_type, confidence, phpp_version, language,
        indicators, sheet_count, has_variants, has_easyph_indicators,
        has_erp_indicators.
    """
    sheet_names = wb.sheet_names
    sheet_count = len(sheet_names)
    named_ranges = wb.named_range_names
    file_name = Path(wb.file_path).name

    indicators: List[str] = []
    has_variants = False
    has_easyph = False
    has_erp = False
    has_tools = False

    # ── 1. Sheet-name checks ──────────────────────────────────────────────

    # easyPH: dedicated sheet or "easyPH" in any sheet name
    easyph_sheet_names = [s for s in sheet_names
                          if "easyph" in s.lower() or "easy_ph" in s.lower()]
    if easyph_sheet_names:
        for s in easyph_sheet_names:
            indicators.append(f"sheet:{s}")
        has_easyph = True

    # Also scan named ranges for easyPH references
    easyph_nr = [n for n in named_ranges if "easyPH" in n or "easyph" in n]
    if easyph_nr:
        indicators.append("named_range:easyPH")
        has_easyph = True

    # ERP / EnerPHit: characteristic sheet names
    erp_sheets_found = [s for s in sheet_names
                        if any(ind in s for ind in _ERP_SHEET_INDICATORS)]
    if erp_sheets_found:
        for s in erp_sheets_found:
            indicators.append(f"sheet:{s}")
        has_erp = True

    # Tools: auxiliary workbook sheet names
    tools_sheets_found = [s for s in sheet_names
                          if any(ind in s for ind in _TOOLS_SHEET_INDICATORS)]
    if tools_sheets_found:
        for s in tools_sheets_found:
            indicators.append(f"sheet:{s}")
        has_tools = True

    # Variants: sheet exists AND has populated variant named ranges.
    # A PHPP workbook always has a Variants sheet; the distinction is
    # whether variant columns are actually populated with data.
    has_variants_sheet = "Variants" in sheet_names
    if has_variants_sheet:
        variant_nr_names = [n for n in named_ranges
                            if n.startswith("Varianten_")]
        if variant_nr_names:
            # Check the variant-names row for populated variant names.
            # If names exist, this is a real Variants workbook.
            try:
                variant_names_raw = wb.row_range_values("Varianten_Variantennamen")
                if variant_names_raw and variant_names_raw[0]:
                    populated = [v for v in variant_names_raw[0]
                                 if v is not None and str(v).strip()]
                    if populated:
                        has_variants = True
            except Exception:
                pass
            # Secondary signal: last_variant > 1 (no need to check
            # Varianten_aktive — it is always "1-" in every PHPP workbook).
            if not has_variants:
                last_var = wb.safe_float("Varianten_letzteVariante")
                if last_var is not None and last_var > 1:
                    has_variants = True
        if has_variants:
            indicators.append("sheet:Variants (populated)")
        else:
            indicators.append("sheet:Variants (empty)")

    # ── 2. Language detection from named-range names ─────────────────────

    german_count = 0
    english_count = 0
    for nr_name in named_ranges:
        for kw in _GERMAN_NR_KEYWORDS:
            if kw in nr_name:
                german_count += 1
                break
        for kw in _ENGLISH_NR_KEYWORDS:
            if kw in nr_name:
                english_count += 1
                break

    total_keyword_hits = german_count + english_count
    if total_keyword_hits > 0:
        if german_count / total_keyword_hits > 0.5:
            language = "de"
        elif english_count / total_keyword_hits > 0.5:
            language = "en"
        else:
            language = "mixed"
    else:
        language = "mixed"

    # ── 3. Version detection ─────────────────────────────────────────────

    phpp_version = "unknown"

    # The workbook's own version label survives an upload rename. Read only the
    # header of its first five sheets, never scan the half-million-cell model.
    # A marked internal version outranks the filename, including unsupported
    # versions: renaming a 10.4 book to V10.6 must not enable a 10.6 coordinate map.
    version_label = re.compile(
        r"\b(?:PHPP\s+(?:Version\s+)?|Version\s+|V)(\d{1,2}(?:[._]\d+){0,2})(?![\d.])",
        re.IGNORECASE,
    )
    try:
        for sheet in sheet_names[:5]:
            for row in wb._wb[sheet].iter_rows(max_row=8, max_col=16, values_only=True):
                for value in row:
                    match = version_label.search(value) if isinstance(value, str) else None
                    if match:
                        phpp_version = match.group(1).replace("_", ".")
                        break
                if phpp_version != "unknown":
                    break
            if phpp_version != "unknown":
                break
    except (AttributeError, KeyError, TypeError):
        pass  # Older/adapted workbook readers may not expose worksheet headers.

    # Filename remains a fallback for older workbooks with no version header.
    fname_lower = file_name.lower()
    if phpp_version == "unknown":
        # Keep the complete version, not just "V10": 10.60 is not 10.6.
        # Dotted versions are the canonical filenames (V10.6.14). A separator
        # underscore is supported for all-underscore versions (V10_6_14), but
        # must not be consumed after a dotted version: generated/upload names
        # commonly append `_1234`, which is a suffix, not a PHPP patch level.
        version_token = r"(?:\d{1,2}(?:_\d+){1,2}|\d{1,2}(?:\.\d+){0,2})"
        match = re.search(rf"(?:phpp.*?v|\bv)({version_token})(?![\d.])",
                          fname_lower)
        if match:
            phpp_version = match.group(1).replace("_", ".")
        else:
            for pat, ver in _VERSION_PATTERNS:
                if pat.lower() in fname_lower:
                    phpp_version = ver
                    break

    # Fallback: workbook properties title
    if phpp_version == "unknown":
        try:
            title = (wb._wb.properties.title or "").strip()
            for pat, ver in _VERSION_PATTERNS:
                if pat.lower() in title.lower():
                    phpp_version = ver
                    break
        except Exception:
            pass

    # Further fallback: sheet names
    if phpp_version == "unknown":
        for sn in sheet_names:
            for pat, ver in _VERSION_PATTERNS:
                if pat.lower() in sn.lower():
                    phpp_version = ver
                    break
            if phpp_version != "unknown":
                break

    # ── 4. Determine template_type (priority order) ──────────────────────

    if has_tools:
        template_type = "tools"
        confidence = "high" if sheet_count < 25 else "medium"
    elif has_easyph:
        template_type = "easyph"
        # Less than 25 sheets is a strong easyPH signal
        if sheet_count < 25:
            confidence = "high"
        else:
            confidence = "medium"
    elif has_erp:
        template_type = "erp"
        confidence = "high"
    elif has_variants:
        template_type = "variants"
        confidence = "high" if sheet_count >= 35 else "medium"
    elif 38 <= sheet_count <= 48:
        # Classic PHPP 10 workbook range (~42 sheets)
        template_type = "standard"
        confidence = "high"
    elif 20 <= sheet_count < 38:
        # Atypical sheet count; could be an older version or custom
        template_type = "standard"
        confidence = "medium"
    elif sheet_count > 48:
        # Unusually large; could be a modified template
        template_type = "standard"
        confidence = "low"
    else:
        # Too few sheets to match any known template
        template_type = "unknown"
        confidence = "low"
        if sheet_count > 0:
            indicators.append(f"low_sheet_count:{sheet_count}")

    # Log warning on conflicting indicators
    conflicts = sum([has_variants, has_easyph, has_erp, has_tools])
    if conflicts > 1:
        log.warning(
            "Conflicting template indicators for %s: "
            "variants=%s easyph=%s erp=%s tools=%s -> resolved as %s",
            file_name, has_variants, has_easyph, has_erp, has_tools,
            template_type,
        )

    return {
        "template_type": template_type,
        "confidence": confidence,
        "phpp_version": phpp_version,
        "language": language,
        "indicators": indicators if indicators
        else ["sheet_count", "named_range_language"],
        "sheet_count": sheet_count,
        "has_variants": has_variants,
        "has_easyph_indicators": has_easyph,
        "has_erp_indicators": has_erp,
    }


# ── Climate auto-resolution ───────────────────────────────────────────────────


def _extract_climate_info(wb: PHPPWorkbook) -> Dict[str, Any]:
    """Extract climate station information from the Climate sheet.

    PHPP Climate sheet stores the station UID in Climate!C12 or in named ranges
    like ``Klima_Standort``, ``Klima_Station``, or ``Klima_Kennung``.

    Station UID format examples::

        "NL0003c-De Bilt"  -> country=NL, station_id=0003c
        "DE-001a-Berlin" or "DE001a-Berlin"
        "DE_Berlin"        -> fallback format
        "Intl_001"          -> International dataset
        "User_defined" or "Benutzerdefiniert" -> user-entered, not a BODYE station

    Returns a dict with ``{raw_uid, country, station_id, name, resolved_uid,
    is_bodye_station, is_user_defined, source}``.

    ``resolved_uid`` is the canonical "COUNTRY:ID" format (e.g. "NL:0003c")
    suitable for lookup in the climate database via ``data.get_store().get_climate()``.
    """
    raw_uid: Optional[str] = None
    source: str = "unknown"

    # Strategy 1: named ranges (Klima_Standort, Klima_Station, Klima_Kennung)
    for nr_name in ("Klima_Standort", "Klima_Station", "Klima_Kennung",
                     "Klima_Standort_ID", "Klima_Station_ID"):
        val = wb.cell_value(nr_name)
        if val is not None and str(val).strip():
            raw_uid = str(val).strip()
            source = f"named_range:{nr_name}"
            break

    # Strategy 2: direct cell reads on the Climate sheet
    if raw_uid is None and wb.has_sheet("Climate"):
        try:
            ws = wb._wb["Climate"]
            for cell_ref in ("C12", "C11", "C10", "B12", "D12"):
                cell_val = ws[cell_ref].value
                if cell_val is not None and str(cell_val).strip():
                    raw_uid = str(cell_val).strip()
                    source = f"Climate!{cell_ref}"
                    break
        except Exception:
            pass

    if raw_uid is None:
        return {
            "raw_uid": None,
            "resolved_uid": None,
            "is_bodye_station": False,
            "is_user_defined": False,
            "source": "not_found",
            "note": "No climate station UID found in the workbook.",
        }

    raw = raw_uid

    # Check for user-defined / non-BODYE stations
    user_defined_patterns = [
        "user_defined", "benutzerdefiniert", "user defined",
        "manual", "manuell", "custom", "eigene", "eigen",
    ]
    is_user_defined = any(p in raw.lower() for p in user_defined_patterns)
    if is_user_defined:
        return {
            "raw_uid": raw,
            "resolved_uid": None,
            "country": None,
            "station_id": None,
            "name": raw,
            "is_bodye_station": False,
            "is_user_defined": True,
            "source": source,
            "note": "User-defined climate station — not a BODYE-certified dataset.",
        }

    country: Optional[str] = None
    station_id: Optional[str] = None
    name: Optional[str] = None

    # Pattern 1: "NL0003c-De Bilt" — ISO country + station ID + optional name
    m = re.match(r"^([A-Z]{2})[-\s]?(\d+[a-z]?)(?:[-\s]+(.+))?$", raw)
    if m:
        country = m.group(1)
        station_id = m.group(2)
        name = m.group(3) if m.group(3) else None

    # Pattern 2: "DE-001a-Berlin" (with dash separators)
    if country is None:
        m = re.match(r"^([A-Z]{2})[-\s](\d+[a-z]?)[-\s]+(.+)$", raw)
        if m:
            country = m.group(1)
            station_id = m.group(2)
            name = m.group(3)

    # Pattern 3: "Intl_001" — International dataset
    if country is None:
        m = re.match(r"(?i)^intl?[_\s-]?(\d+[a-z]?)$", raw)
        if m:
            country = "INTL"
            station_id = m.group(1)
            name = raw

    # Pattern 4: Fallback "DE_Berlin" with no station ID
    if country is None:
        m = re.match(r"^([A-Z]{2})[_\s-]+(.+)$", raw)
        if m:
            country = m.group(1)
            name = m.group(2)
            id_m = re.match(r"(\d+[a-z]?)", m.group(2))
            if id_m:
                station_id = id_m.group(1)
            else:
                station_id = "0000f"

    resolved_uid: Optional[str] = None
    if country and station_id:
        resolved_uid = f"{country}:{station_id}"

    result: Dict[str, Any] = {
        "raw_uid": raw,
        "country": country,
        "station_id": station_id,
        "name": name,
        "resolved_uid": resolved_uid,
        "is_bodye_station": country is not None and station_id is not None,
        "is_user_defined": False,
        "source": source,
    }

    if resolved_uid is None:
        result["note"] = (
            f"Could not parse climate station UID '{raw}'."
        )

    return result


# ── Main entry point ──────────────────────────────────────────────────────────


def extract(file_path: str, variant_index: Optional[int] = None) -> Dict[str, Any]:
    """Extract a Building dict from a PHPP workbook at *file_path*.

    Parameters
    ----------
    file_path : str
        Path to a .xlsx or .xlsm PHPP 10 workbook.
    variant_index : int, optional
        If the workbook has a Variants sheet, select the variant column
        (1-based, where 1 = first variant column G).  When None, the
        active variant (from ``Varianten_aktive``) is used.

    Returns
    -------
    dict
        ``{building, meta}`` —
        * ``building`` — dict suitable for ``engine.Building(**building)``
          or ``engine.building_from_dict(building)``.
        * ``meta`` — ``{source_file, extracted_at, named_ranges_found,
          named_ranges_total, validation_warnings, variants, ...}``

        On error, returns ``{error, detail, meta}``.

    References
    ----------
    - PHPP 10 manual (BODYE, licensed) — named-range reference.
    - ``data/PHPP10_integration_map.xlsx`` — canonical named-range map.
    - ``engine.Building`` dataclass — target schema (``engine.py:183-247``).
    """
    file_path = str(Path(file_path).resolve())
    ext = Path(file_path).suffix.lower()
    if ext not in (".xlsx", ".xlsm"):
        return {
            "error": f"Unsupported file type '{ext}'",
            "detail": "PHPP importer accepts .xlsx and .xlsm (macro-enabled) workbooks only.",
            "meta": {"source_file": Path(file_path).name},
        }

    if not Path(file_path).exists():
        return {
            "error": f"File not found: {file_path}",
            "meta": {"source_file": Path(file_path).name},
        }

    wb = None
    try:
        wb = PHPPWorkbook(file_path)
    except Exception as exc:
        return {
            "error": f"Cannot open workbook: {exc}",
            "detail": "The file may be corrupt, password-protected, or not a valid Excel workbook.",
            "meta": {"source_file": Path(file_path).name},
        }

    try:
        # ── Build named-range catalog ──────────────────────────────────────────
        catalog = NamedRangeCatalog(wb)
        catalog_summary = catalog.summary()
        total_nr = catalog_summary["total_named_ranges"]

        # ── Detect template type, version, and language ────────────────────────
        template_info = detect_template_type(wb)

        # Count how many of our mapped ranges are present in the workbook
        mapped_present = 0
        mapped_total = len(_BUILDING_SCALARS) + len(_BUILDING_SYSTEMS)
        for nr_name in list(_BUILDING_SCALARS.keys()) + list(_BUILDING_SYSTEMS.keys()):
            if catalog.find_by_name(nr_name) is not None:
                mapped_present += 1

        # ── Extract building-level scalars ───────────────────────────────────────
        building: Dict[str, Any] = {
            "treated_floor_area": 100.0,
            "n50": 0.6,
            "clear_height": 2.5,
            "indoor_temp_heating": 20.0,
            "indoor_temp_cooling": 25.0,
            "internal_gains": 2.1,
            "spec_heat_capacity": 84.0,
            "infiltration_e": 0.07,
            "vent_design_ach": 0.4,
            "hrv_effective": 0.0,
            # ── Systems fields (simplified model defaults, per engine.py:48-51) ──
            "dhw_demand": 15.0,
            "household_electricity": 15.0,
            "heating_spf": 2.5,
            "dhw_spf": 2.3,
            "pv_generation": 0.0,
            # ── Component lists ──
            "opaque_components": [],
            "windows": [],
            "thermal_bridges": [],
        }

        # Track metadata keys separately
        building_meta: Dict[str, Any] = {}
        # Value-source annotation: where each key value came from, so downstream
        # consumers can distinguish a real value from an estimate or a
        # assembly-reference / dropdown-index.  Keys are Platform field names.
        value_sources: Dict[str, str] = {}

        for nr_name, (field_path, transform, default) in _BUILDING_SCALARS.items():
            raw = wb.cell_value(nr_name)
            source = _nr_cell_ref(wb, nr_name)
            if raw is None and default is not None:
                val = default
                source = f"{source} (default {default!r})"
            elif raw is not None and transform is not None:
                val = transform(raw)
            elif raw is not None:
                val = raw
            else:
                continue

            if val is None:
                continue

            # Keys starting with underscore are metadata, not Building fields
            if field_path.startswith("_"):
                building_meta[field_path[1:]] = val
            else:
                building[field_path] = val
                value_sources[field_path] = source

        # ── Internal heat gains (energy-balance value) ──────────────────────────
        # PHPP's IHG sheet "Used for energy balance" (IHG!U8) is the specific power
        # the monthly method actually consumes (~2.66 W/m² for the standard
        # residential profile).  The IWQ_Interne_Waermegewinne named range points at
        # the *header* label cell (IHG!U7), so read the value cell one row below.
        ihg_val = None
        if wb.has_sheet("IHG"):
            try:
                ihg_val = _safe_float(wb._wb["IHG"]["U8"].value)
            except (KeyError, AttributeError):
                ihg_val = None
        if ihg_val is not None and ihg_val > 0:
            building["internal_gains"] = ihg_val
            value_sources["internal_gains"] = "IHG!U8 (Used for energy balance)"

        # ── Extract ventilation detail ──────────────────────────────────────────
        vent_detail = _extract_ventilation_detail(wb)
        for k, v in vent_detail.items():
            if not k.startswith("_"):
                building[k] = v
            else:
                building_meta[k[1:]] = v
        # The ventilation detail function is authoritative for hrv_effective
        # (it resolves the type-index vs efficiency ambiguity), so surface its
        # provenance in the value_sources map.
        if "hrv_source" in building_meta:
            value_sources["hrv_effective"] = building_meta["hrv_source"]

        # ── Extract ground detail ───────────────────────────────────────────────
        ground_detail = _extract_ground_detail(wb)
        building_meta.update({k[1:]: v for k, v in ground_detail.items() if k.startswith("_")})
        # PWE-T7: Build a ground_model dict from the non-metadata ground keys
        # for use by build_and_calculate() and engine.building_from_dict().
        gm_keys = ("floor_area_m2", "exposed_perimeter_m", "soil_conductivity_w_mk",
                   "edge_insulation_r_m2k_w", "edge_insulation_width_m",
                   "basement_depth_m")
        if any(k in ground_detail for k in gm_keys):
            gm = {}
            for k in gm_keys:
                if k in ground_detail:
                    gm[k] = ground_detail[k]
            # Also pass soil rho*cp if available
            if "_soil_rho_cp" in ground_detail:
                gm["_soil_rho_cp"] = ground_detail["_soil_rho_cp"]
            building["ground_model"] = gm

        # ── Extract systems (DHW, electricity, PV, SPF, PER) ───────────────────
        systems = _extract_systems(wb)
        for k, v in systems.items():
            if not k.startswith("_"):
                building[k] = v
            else:
                building_meta[k[1:]] = v

        # ── Derive ventilation design ACH from volume flow (fallback) ───────────
        # Prefer the workbook's average air change rate (Output_mittlerer_Luftwechsel,
        # surfaced by _extract_ventilation_detail); only derive from volume flow
        # when that is unavailable.
        if "design_vol_flow_m3h" in building_meta and "ach_source" not in building_meta:
            net_vol = _infer_net_volume(building)
            if net_vol > 0:
                building["vent_design_ach"] = round(
                    building_meta["design_vol_flow_m3h"] / net_vol, 4)

        # ── Extract assembly catalog (U-values sheet) ────────────────────────────
        # PHPP 10: the Areas sheet's Bauteilaufbau column holds a component
        # reference ("03ud-…"), resolved against the Components-sheet catalog for
        # the authoritative U-value.  The U-values sheet still feeds the standard
        # numbered assembly catalog (layer data + ISO 6946 reconstruction).
        assembly_catalog = _extract_assembly_catalog(wb)
        component_catalog = _extract_component_catalog(wb)
        asm_catalog_summary = {
            "assembly_count": len(assembly_catalog),
            "assemblies_with_layer_data": sum(
                1 for a in assembly_catalog.values() if a.get("_has_layer_data")),
            "assemblies_with_u_value": sum(
                1 for a in assembly_catalog.values() if a.get("u_value") is not None),
            "components_resolved": len(component_catalog),
        }

        # ── Extract opaque components ───────────────────────────────────────────
        opaque_components = _extract_opaque_components(wb, component_catalog)
        # Workbooks that only list walls/roof on the Areas sheet (floor area and
        # U-value on the Ground sheet) get a synthetic ground-floor component so
        # floor_u overrides have a component to land on.  Only emitted when a real
        # floor U-value is readable from the Ground sheet.
        opaque_components = _synthesize_floor_component(
            opaque_components, ground_detail, building["treated_floor_area"])
        building["opaque_components"] = opaque_components

        # ── Extract windows ─────────────────────────────────────────────────────
        windows = _extract_windows(wb)
        building["windows"] = windows

        # ── Extract thermal bridges ────────────────────────────────────────────
        thermal_bridges = _extract_thermal_bridges(wb)
        building["thermal_bridges"] = thermal_bridges

        # ── Infer net volume if not explicitly provided ─────────────────────────
        building["net_volume"] = _infer_net_volume(building)

        # ── Detect variants ────────────────────────────────────────────────────
        variants = _detect_variants(wb)
        if variants and variant_index is not None:
            building_meta["_requested_variant_index"] = variant_index
            building_meta["_variant_note"] = (
                "Variant selection from PHPP Variants sheet is not yet implemented "
                "— the active variant values are extracted. Full variant-parsing "
                "is on the physics-engine roadmap."
            )

        # ── Extract climate info ─────────────────────────────────────────────────
        climate_info = _extract_climate_info(wb)
        if climate_info:
            building_meta["climate_info"] = climate_info
            if climate_info.get("resolved_uid"):
                building_meta["climate_uid"] = climate_info["resolved_uid"]
            if climate_info.get("raw_uid"):
                building_meta["climate_location"] = climate_info["raw_uid"]

        # ── Validate ───────────────────────────────────────────────────────────
        validation_warnings = _validate_building(building)

        # ── Check for unresolved assembly references ───────────────────────────
        for i, comp in enumerate(opaque_components):
            if (comp.get("_assembly_ref") is not None
                    and comp.get("_assembly_resolved") is False):
                validation_warnings.append(
                    f"opaque_components[{i}] ({comp.get('name')}): "
                    f"assembly reference #{comp['_assembly_ref']} "
                    f"could not be resolved — using default U-value "
                    f"{comp.get('u_value')} W/(m²K)"
                )

        # ── Detect missing fields ─────────────────────────────────────────────
        missing_fields = _find_missing_fields(building, {})
        if missing_fields:
            missing_fields_form = _build_missing_fields_form(missing_fields)
            building_meta["missing_fields"] = missing_fields
            building_meta["missing_fields_form"] = missing_fields_form
        else:
            building_meta["missing_fields"] = []
            building_meta["missing_fields_form"] = None

        # ── Exact LibreOffice-recalculated Output_* values (best-effort) ──────
        exact_outputs, recalc_info = _exact_outputs(file_path, wb)

        return {
            "building": building,
            "value_sources": value_sources,
            "meta": {
                "source_file": Path(file_path).name,
                "extracted_at": datetime.now(timezone.utc).isoformat(),
                "named_ranges_total": total_nr,
                "named_ranges_mapped": mapped_present,
                "named_ranges_mappable": mapped_total,
                "named_ranges_input": catalog_summary["input_count"],
                "named_ranges_output": catalog_summary["output_count"],
                "sheet_count": len(wb.sheet_names),
                "opaque_component_count": len(opaque_components),
                "window_count": len(windows),
                "thermal_bridge_count": len(thermal_bridges),
                "variants": variants,
                "validation_warnings": validation_warnings,
                "template_type": template_info["template_type"],
                "phpp_version": template_info["phpp_version"],
                "language": template_info["language"],
                "template_detection": template_info,
                "assembly_catalog": asm_catalog_summary,
                "missing_field_count": len(building_meta.get("missing_fields", [])),
                "note": "Design-stage estimate extracted from PHPP workbook — not a certification. "
                        "Window U/g values come from the Windows sheet orientation-summary block "
                        "('Window Uw installed' / 'g-value') when present; otherwise they are "
                        "estimated from component references — verify against the BODYE Component "
                        "Database for certified values. "
                        "Opaque U-values are resolved from the Components-sheet catalog via the "
                        "Areas Bauteilaufbau reference ('NNud-…'); unresolved references fall back "
                        "to PH-typical defaults. "
                        "Per-field provenance is available in the top-level 'value_sources' map "
                        "and per-item '_u_source' / '_g_source' / '_orientation_source' keys.",
                **building_meta,
                "exact_outputs": exact_outputs,
                "recalc": recalc_info,
            },
        }

    except Exception as exc:
        log.exception("PHPP import failed for %s", file_path)
        return {
            "error": f"Import failed: {exc}",
            "detail": "The workbook may be of an unsupported PHPP version or contain unexpected data.",
            "meta": {
                "source_file": Path(file_path).name,
                "extracted_at": datetime.now(timezone.utc).isoformat(),
            },
        }
    finally:
        try:
            wb.close()
        except Exception:
            pass


# ── Default climate for engine runs (Central Europe reference) ────────────────
# Temp/latitude climate dataset matching the PHPP reference climate region
# (cool-temperate Central Europe).  Used as the fallback when no explicit
# Climate is provided to build_and_calculate() or validate_import().
#
# Monthly mean temperatures [°C] — De Bilt (NL0003c), the reference station used
# by the AKTUELL workbook (PHPP Climate sheet).  These are the exact "Ambient
# Temp." values from the Heating sheet (row 69) so the default climate is
# self-consistent with the workbook's own radiation and building.
_DEFAULT_EXT_TEMP = [3.148, 3.448, 6.148, 9.148, 13.248, 15.648, 17.848, 17.548,
                     14.548, 10.748, 6.748, 3.848]

# Monthly mean sky (effective radiant) temperature [°C] — De Bilt
# (Climate sheet "Sky temperature" row 33).  PHPP's sky temperature is a
# partial-cloud estimate, notably warmer than a pure clear-sky Swinbank value
# (which would give ≈ −20 °C in January); using the workbook's own sky series is
# what lets the long-wave transmission correction match PHPP's "LW radiativ" row.
_DEFAULT_SKY_TEMP = [-5.7, -5.3, -3.9, -1.4, 2.5, 5.9, 8.2, 8.7,
                     6.2, 2.7, -0.3, -5.4]

# Monthly global irradiation on horizontal surface [kWh/(m²·month)] — De Bilt
# (Heating sheet "Horizontal radiation" row 95 / Climate sheet row 31).
_DEFAULT_RAD_HORIZONTAL = [21, 34, 71, 114, 147, 150, 151, 129, 85, 52, 23, 15]
# Monthly global irradiation on the VERTICAL facade [kWh/(m²·month)] — De Bilt
# (NL, 52.1°N, cool-temperate).  These are the facade-plane values PHPP's
# MONTHLY method actually multiplies the solar aperture by — the Heating sheet
# "Strahl Nord/Ost/Süd/West" rows 91–94 ("Strahlung gemäß …").  PHPP does NOT
# use the BODYE climate dataset's per-orientation facade values (Climate sheet
# "Radiation North/East/South/West", rows 27–30) for the monthly energy balance:
# those are the dataset's own simplified facade numbers, and they under-count
# the south/north/west window solar by ~0.95–1.23× month-to-month.  The "Strahl"
# row is PHPP's own horizontal→vertical transposition (beam + diffuse +
# ground-reflected on the tilted plane, ISO 52016-1 §6.4); using it makes the
# engine's window solar reproduce the Heating sheet "Solar Nord/Ost/Süd/West"
# rows (3,182.3 kWh/a) exactly.  (Read from the AKTUELL workbook; the
# data-driven path is _extract_strahl_radiation().)
_DEFAULT_RAD_NORTH = [6.729, 11.690, 24.603, 38.241, 52.499, 55.190,
                      54.473, 44.276, 29.448, 19.402, 8.826, 6.302]
_DEFAULT_RAD_EAST  = [9.157, 14.964, 31.935, 53.012, 75.273, 76.785,
                      78.082, 62.304, 38.178, 21.597, 9.487, 5.746]
_DEFAULT_RAD_SOUTH = [39.210, 46.261, 71.132, 90.820, 95.635, 87.955,
                      92.926, 92.315, 77.564, 63.055, 32.884, 26.903]
_DEFAULT_RAD_WEST  = [26.904, 35.085, 61.330, 85.928, 94.594, 90.069,
                      93.520, 89.105, 70.810, 53.946, 25.803, 20.050]


def _default_climate() -> engine.Climate:
    """Return a default cool-temperate Climate for engine validation.

    ISO 52016-1: For design-stage cross-validation, a generic reference
    climate matching the PHPP Klimazone 3 (cool-temperate) is acceptable.
    When the workbook climate data is available, prefer importing the
    actual climate instead.

    Returns a ``engine.Climate`` with Central European monthly values.
    """
    return engine.Climate(
        id="phpp-importer-default",
        name="De Bilt (NL0003c)",
        country="NL",
        ext_temp=list(_DEFAULT_EXT_TEMP),
        rad_north=list(_DEFAULT_RAD_NORTH),
        rad_east=list(_DEFAULT_RAD_EAST),
        rad_south=list(_DEFAULT_RAD_SOUTH),
        rad_west=list(_DEFAULT_RAD_WEST),
        rad_horizontal=list(_DEFAULT_RAD_HORIZONTAL),
        # PHPP Heating-load sheet "Weather 1" design temperature for De Bilt.
        heating_design_temp=-2.652,
        lat=52.1,
        lon=5.18,
        # PHPP Climate sheet "Sky temperature" row 33 (partial-cloud sky).
        sky_temp=list(_DEFAULT_SKY_TEMP),
    )


# ── Named-range write capability (PWE-T1) ──────────────────────────────────────


def write_named_range(
    file_path: str,
    named_range: str,
    value,
) -> dict:
    """Write a value to a specific named range in a PHPP workbook.

    Opens the workbook, resolves the named range to its cell coordinate,
    writes the value, and saves.  Returns the previous value so the caller
    can restore it if needed.

    ISO 52016-1 / PHPP 10: writes to INPUT named ranges only.  Writing to
    OUTPUT ranges (formula-calculated cells) is safe — the formulas will
    overwrite the value on next recalculation anyway — but the caller should
    prefer INPUT ranges for persistent writes.

    Parameters
    ----------
    file_path : str
        Path to a .xlsx or .xlsm PHPP 10 workbook.
    named_range : str
        The exact named-range name (e.g. "Lueftung_WRG_Waermebereitstellungsgrad").
    value :
        Value to write (string, float, int, None).  When None, the cell is
        cleared.

    Returns
    -------
    dict
        ``{named_range, sheet, cell_ref, previous_value, new_value, written}``
        On error: ``{error, detail, named_range}``.
    """
    import openpyxl

    file_path = str(Path(file_path).resolve())
    ext = Path(file_path).suffix.lower()
    if ext not in (".xlsx", ".xlsm"):
        return {
            "error": f"Unsupported file type '{ext}'",
            "detail": "write_named_range accepts .xlsx and .xlsm workbooks only.",
            "named_range": named_range,
        }

    if not Path(file_path).exists():
        return {
            "error": f"File not found: {file_path}",
            "named_range": named_range,
        }

    wb = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wb = openpyxl.load_workbook(file_path, data_only=False, keep_vba=False)
    except Exception as exc:
        return {
            "error": f"Cannot open workbook: {exc}",
            "detail": "The file may be corrupt, password-protected, or not a valid Excel workbook.",
            "named_range": named_range,
        }

    try:
        # ── Resolve the named range ──────────────────────────────────────────
        if named_range not in wb.defined_names:
            return {
                "error": f"Named range '{named_range}' not found in workbook",
                "detail": (
                    "The named range does not exist in this workbook. "
                    "Check the spelling or use the catalog_named_ranges tool "
                    "to list available ranges."
                ),
                "named_range": named_range,
                "available_ranges_count": len(wb.defined_names),
            }

        dn = wb.defined_names[named_range]
        sheet_name = None
        cell_ref = None
        previous_value = None

        for sn, coord in dn.destinations:
            sheet_name = sn
            cell_ref = coord.split(":")[0].replace("$", "")
            ws = wb[sheet_name]

            # Read previous value
            previous_value = ws[cell_ref].value

            # Write new value
            ws[cell_ref] = value

            # Only write the first destination of the named range
            break

        if sheet_name is None or cell_ref is None:
            return {
                "error": f"Could not resolve destination for '{named_range}'",
                "named_range": named_range,
            }

        # ── Save ────────────────────────────────────────────────────────────
        wb.save(file_path)

        return {
            "named_range": named_range,
            "sheet": sheet_name,
            "cell_ref": cell_ref,
            "previous_value": previous_value,
            "new_value": value,
            "written": True,
        }

    except Exception as exc:
        log.exception("write_named_range failed for '%s' in %s", named_range, file_path)
        return {
            "error": f"Write failed: {exc}",
            "detail": "The named range may point to a protected sheet or a merged cell.",
            "named_range": named_range,
        }
    finally:
        try:
            wb.close()
        except Exception:
            pass


# ── Convenience: build + calculate ─────────────────────────────────────────────


def build_and_calculate(
    building_dict: Dict[str, Any],
    clim: Optional[engine.Climate] = None,
    method: str = "monthly",
) -> Dict[str, Any]:
    """Build an ``engine.Building`` from an extracted dict, run the energy model.

    This is the convenience bridge from ``extract()`` output to engine results.
    It handles type conversion from the loosely-typed import dict to the
    stricter ``engine.Building`` dataclass.

    Parameters
    ----------
    building_dict : dict
        The ``building`` sub-dict from ``extract()`` output.
    clim : engine.Climate, optional
        Climate data.  When None, a default cool-temperate climate is used.
        For accurate comparison against a PHPP workbook, provide the same
        climate as in the workbook.
    method : str
        "monthly" (default) or "hourly".

    Returns
    -------
    dict
        The ``engine.calculate()`` result dict, plus an ``_engine_building``
        key holding the constructed ``engine.Building`` for inspection.
    """
    if clim is None:
        clim = _default_climate()

    # ── Opaque components ──────────────────────────────────────────────────────
    opaques = []
    for c in building_dict.get("opaque_components", []):
        opaques.append(engine.OpaqueComponent(
            name=c.get("name", "Unknown"),
            area=float(c["area"]),
            u_value=float(c["u_value"]),
            boundary=c.get("boundary", "exterior"),
            reduction_factor=c.get("reduction_factor"),
            orientation=c.get("orientation"),
            absorptivity=float(c.get("absorptivity", 0.6)),
            sky_view_reduction=float(c.get("sky_view_reduction", 1.0)),
        ))

    # ── Windows ────────────────────────────────────────────────────────────────
    windows = []
    for w in building_dict.get("windows", []):
        windows.append(engine.Window(
            name=w.get("name", "Unknown"),
            area=float(w["area"]),
            u_installed=float(w["u_installed"]),
            g_value=float(w["g_value"]),
            frame_fraction=float(w["frame_fraction"]),
            orientation=w.get("orientation", "south"),
            shading_factor=float(w.get("shading_factor", 1.0)),
            shading_horizon=float(w.get("shading_horizon", 1.0)),
            shading_overhang=float(w.get("shading_overhang", 1.0)),
            shading_reveal=float(w.get("shading_reveal", 1.0)),
            u_frame=w.get("u_frame"),
            frame_area=w.get("frame_area"),
            frame_shading=w.get("frame_shading"),
        ))

    # ── Thermal bridges ────────────────────────────────────────────────────────
    bridges = []
    for tb in building_dict.get("thermal_bridges", []):
        bridges.append(engine.ThermalBridge(
            name=tb.get("name", "Unknown"),
            psi=float(tb["psi"]),
            length=float(tb["length"]),
            reduction_factor=float(tb.get("reduction_factor", 1.0)),
        ))

    # ── PWE-T7: Build GroundModel from extracted ground detail ──────────────────
    ground_model = None
    gm_data = building_dict.get("ground_model")
    if gm_data and isinstance(gm_data, dict):
        ground_model = engine.GroundModel(
            floor_area_m2=gm_data.get("floor_area_m2"),
            exposed_perimeter_m=gm_data.get("exposed_perimeter_m"),
            soil_conductivity_w_mk=float(gm_data.get("soil_conductivity_w_mk", 2.0)),
            edge_insulation_r_m2k_w=float(gm_data.get("edge_insulation_r_m2k_w", 0.0)),
            edge_insulation_width_m=float(gm_data.get("edge_insulation_width_m", 0.0)),
            basement_depth_m=float(gm_data.get("basement_depth_m", 0.0)),
            soil_rho_cp=float(gm_data.get("_soil_rho_cp", 2.0e6)) if "_soil_rho_cp" in gm_data else 2.0e6,
        )
    elif any(k in building_dict for k in ("soil_conductivity_w_mk", "floor_area_m2")):
        ground_model = engine.GroundModel(
            floor_area_m2=building_dict.get("floor_area_m2"),
            exposed_perimeter_m=building_dict.get("exposed_perimeter_m"),
            soil_conductivity_w_mk=float(building_dict.get("soil_conductivity_w_mk", 2.0)),
            edge_insulation_r_m2k_w=float(building_dict.get("edge_insulation_r_m2k_w", 0.0)),
            edge_insulation_width_m=float(building_dict.get("edge_insulation_width_m", 0.0)),
            basement_depth_m=float(building_dict.get("basement_depth_m", 0.0)),
            soil_rho_cp=float(building_dict.get("_soil_rho_cp", 2.0e6)) if "_soil_rho_cp" in building_dict else 2.0e6,
        )

    # ── Assemble Building ──────────────────────────────────────────────────────
    b = engine.Building(
        treated_floor_area=float(building_dict.get("treated_floor_area", 100.0)),
        n50=float(building_dict.get("n50", 0.6)),
        opaque_components=opaques,
        windows=windows,
        thermal_bridges=bridges,
        net_volume=float(building_dict.get("net_volume", 0.0)),
        clear_height=float(building_dict.get("clear_height", 2.5)),
        indoor_temp_heating=float(building_dict.get("indoor_temp_heating", 20.0)),
        indoor_temp_cooling=float(building_dict.get("indoor_temp_cooling", 25.0)),
        internal_gains=float(building_dict.get("internal_gains", 2.1)),
        spec_heat_capacity=float(building_dict.get("spec_heat_capacity", 84.0)),
        infiltration_e=float(building_dict.get("infiltration_e", 0.07)),
        vent_design_ach=float(building_dict.get("vent_design_ach", 0.4)),
        hrv_effective=float(building_dict.get("hrv_effective", 0.0)),
        dhw_demand=float(building_dict.get("dhw_demand", engine.DHW_DEMAND_DEFAULT)),
        household_electricity=float(building_dict.get("household_electricity", engine.HOUSEHOLD_ELEC_DEFAULT)),
        heating_spf=float(building_dict.get("heating_spf", engine.HEATING_SPF_DEFAULT)),
        dhw_spf=float(building_dict.get("dhw_spf", engine.DHW_SPF_DEFAULT)),
        pv_generation=float(building_dict.get("pv_generation", 0.0)),
        ground_model=ground_model,
    )

    result = engine.calculate(b, clim, method=method)
    result["_engine_building"] = b
    return result


# ── KPI cross-validation (§S13-P4) ────────────────────────────────────────────


def validate_import(
    building_dict: Dict[str, Any],
    phpp_file_path: str,
    clim: Optional[engine.Climate] = None,
) -> Dict[str, Any]:
    """Run Platform engine and cross-validate KPIs against PHPP Verification sheet outputs.

    ISO 52016-1 / BODYE criteria: Compares the Platform energy model results against
    the PHPP workbook's own Verification-sheet computed values.  This provides
    a deviation-based quality gate that tells the user how closely the Platform
    engine reproduces the PHPP calculation for the imported design.

    Parameters
    ----------
    building_dict : dict
        The ``building`` sub-dict from ``extract()`` output.
    phpp_file_path : str
        Path to the original PHPP workbook (used to read output named ranges).
    clim : engine.Climate, optional
        Climate data used by the Platform engine. When None, a default
        cool-temperate climate is used.  **Important:** the Platform result will
        only match the PHPP output if the same climate data is used.
        For faithful comparison, extract the workbook's climate and pass it here.

    Returns
    -------
    dict
        ``{comparisons, overall_status, platform_result, phpp_outputs, meta}``
        * ``comparisons`` — per-KPI dict with platform_value, phpp_value,
          deviation_pct, and status (pass/warn/fail).
        * ``overall_status`` — "pass" (all <5 %), "warn" (any <10 %),
          "fail" (any >=10 %), or "insufficient_data".
        * ``platform_result`` — the full ``engine.calculate()`` result.
        * ``phpp_outputs`` — raw values read from PHPP output ranges.
        * ``meta`` — tolerance info, timestamps, notes.

    Tolerance bands (design-stage estimate):
        - **pass**: deviation < 5 % — within expected monthly-method fidelity.
        - **warn**: 5 % <= deviation < 10 % — investigate input mapping.
        - **fail**: deviation >= 10 % — significant discrepancy; possible cause
          is climate mismatch, missing envelope elements, or component DB
          lookup failure for window U/g values.
    """
    # ── 1. Run the Platform engine ──────────────────────────────────────────────────
    try:
        platform_result = build_and_calculate(building_dict, clim=clim)
    except Exception as exc:
        return {
            "error": f"Engine calculation failed: {exc}",
            "detail": "The imported building could not be run through the engine. "
                      "Check that all required fields are present and valid.",
            "meta": {
                "source_file": Path(phpp_file_path).name,
                "validated_at": datetime.now(timezone.utc).isoformat(),
            },
        }

    # ── 2. Read PHPP output values ─────────────────────────────────────────────
    wb = None
    phpp_outputs: Dict[str, Optional[float]] = {}
    phpp_read_errors: List[str] = []
    try:
        wb = PHPPWorkbook(str(Path(phpp_file_path).resolve()))
        phpp_outputs = _extract_phpp_outputs(wb)
    except Exception as exc:
        phpp_read_errors.append(f"Cannot read PHPP outputs: {exc}")
    finally:
        if wb:
            try:
                wb.close()
            except Exception:
                pass

    # ── 3. Compare KPIs ─────────────────────────────────────────────────────────
    # KPI mapping: Platform result key → (PHPP output key, unit, label)
    _KPI_COMPARISONS: List[Tuple[str, str, str, str]] = [
        # (platform_key, phpp_key, unit, label)
        ("specific_heating_demand_kwh_m2", "specific_heating_demand_kwh_m2",
         "kWh/(m²·a)", "Specific Heating Demand"),
        ("specific_cooling_demand_kwh_m2", "specific_cooling_demand_kwh_m2",
         "kWh/(m²·a)", "Specific Cooling Demand"),
        ("heating_load_w_m2", "heating_load_w_m2",
         "W/m²", "Heating Load"),
        ("overheating_frequency_pct", "overheating_frequency_pct",
         "%", "Overheating Frequency"),
        ("primary_energy.per_demand_kwh_m2a", "per_demand_kwh_m2a",
         "kWh/(m²·a)", "PER Demand"),
    ]

    comparisons: Dict[str, Dict[str, Any]] = {}
    any_fail = False
    any_warn = False
    n_compared = 0

    for platform_key, phpp_key, unit, label in _KPI_COMPARISONS:
        # Extract Platform value (handle nested keys like primary_energy.per_demand_kwh_m2a)
        if "." in platform_key:
            parts = platform_key.split(".")
            platform_val = platform_result
            for p in parts:
                platform_val = platform_val.get(p, None) if isinstance(platform_val, dict) else None
        else:
            platform_val = platform_result.get(platform_key)

        phpp_val = phpp_outputs.get(phpp_key)

        if platform_val is None or phpp_val is None:
            comparisons[label] = {
                "platform_value": platform_val,
                "phpp_value": phpp_val,
                "unit": unit,
                "deviation_pct": None,
                "status": "insufficient_data",
            }
            continue

        # Compute deviation
        if abs(phpp_val) < 1e-6:
            # Both near-zero: treat as exact match
            deviation_pct = 0.0 if abs(float(platform_val)) < 1e-6 else float("inf")
        else:
            deviation_pct = abs(float(platform_val) - float(phpp_val)) / abs(float(phpp_val)) * 100.0

        # Classify
        if deviation_pct < 5.0:
            status = "pass"
        elif deviation_pct < 10.0:
            status = "warn"
            any_warn = True
        else:
            status = "fail"
            any_fail = True

        comparisons[label] = {
            "platform_value": round(float(platform_val), 3),
            "phpp_value": round(float(phpp_val), 3),
            "unit": unit,
            "deviation_pct": round(deviation_pct, 2),
            "status": status,
        }
        n_compared += 1

    # ── 4. Overall status ──────────────────────────────────────────────────────
    if n_compared == 0:
        overall_status = "insufficient_data"
    elif any_fail:
        overall_status = "fail"
    elif any_warn:
        overall_status = "warn"
    else:
        overall_status = "pass"

    return {
        "comparisons": comparisons,
        "overall_status": overall_status,
        "platform_result": {k: v for k, v in platform_result.items()
                       if k != "_engine_building"},
        "phpp_outputs": {k: v for k, v in phpp_outputs.items() if v is not None},
        "phpp_read_errors": phpp_read_errors if phpp_read_errors else None,
        "meta": {
            "source_file": Path(phpp_file_path).name,
            "validated_at": datetime.now(timezone.utc).isoformat(),
            "tolerance_pass_pct": 5.0,
            "tolerance_warn_pct": 10.0,
            "climate_used": clim.id if clim else "default",
            "kpis_compared": n_compared,
            "note": "Design-stage estimate — not a certification. Deviations may arise from "
                    "climate mismatch, simplified systems model, square-footprint ground "
                    "approximation, or estimated window U/g values.  For ±10 % agreement, "
                    "ensure the same climate data is used and all envelope components are "
                    "correctly mapped.  See docs/physics-engine.md for known "
                    "simplifications.",
        },
    }


# ── Multi-variant comparison ───────────────────────────────────────────────────


# Mapping from Variants sheet description substrings to Platform Building field paths
# and the engine-level parameters they represent.  Used by _parse_variant_row_label
# to classify each Variants-sheet row into a standardised category for
# what-changed analysis and override application.
_VARIANT_LABEL_MAP: List[Tuple[str, str, str]] = [
    # (keyword substring, category label, platform_field override key)
    # ── U-values ──
    ("exterior wall", "Wall U-value", "wall_u"),
    ("wall", "Wall U-value", "wall_u"),
    ("auszenwand", "Wall U-value", "wall_u"),
    ("roof", "Roof U-value", "roof_u"),
    ("dach", "Roof U-value", "roof_u"),
    ("ceiling", "Roof U-value", "roof_u"),
    ("floor slab", "Floor U-value", "floor_u"),
    ("floor", "Floor U-value", "floor_u"),
    ("bodenplatte", "Floor U-value", "floor_u"),
    ("ground", "Floor U-value", "floor_u"),
    ("erdreich", "Floor U-value", "floor_u"),
    # ── Windows ──
    ("window installed", "Window U-value", "window_uw"),
    ("window u", "Window U-value", "window_uw"),
    ("fenster u", "Window U-value", "window_uw"),
    ("glazing g", "Glazing g-value", "glazing_g"),
    ("g-value", "Glazing g-value", "glazing_g"),
    ("g_wert", "Glazing g-value", "glazing_g"),
    ("window area", "Window area", "window_area"),
    ("fensterflaeche", "Window area", "window_area"),
    ("window", "Window U-value", "window_uw"),
    ("fenster", "Window U-value", "window_uw"),
    # ── Ventilation ──
    ("hrv", "MVHR efficiency", "hrv"),
    ("heat recovery", "MVHR efficiency", "hrv"),
    ("waermebereitstellungsgrad", "MVHR efficiency", "hrv"),
    ("wrg", "MVHR efficiency", "hrv"),
    ("n50", "Airtightness", "n50"),
    ("airtightness", "Airtightness", "n50"),
    ("luftdichtheit", "Airtightness", "n50"),
    ("infiltration", "Airtightness", "n50"),
    ("ventilation", "Ventilation", "hrv"),
    ("lueftung", "Ventilation", "hrv"),
    # ── Heating / systems ──
    ("heating", "Heating system", "heating_spf"),
    ("heizung", "Heating system", "heating_spf"),
    ("boiler", "Heating system", "heating_spf"),
    ("heat pump", "Heating system", "heating_spf"),
    ("waermepumpe", "Heating system", "heating_spf"),
    ("dhw", "DHW system", "dhw_spf"),
    ("warmwasser", "DHW system", "dhw_spf"),
    ("solar", "Solar/PV", "pv_generation"),
    ("pv", "Solar/PV", "pv_generation"),
    # ── Shading / summer comfort ──
    ("shading", "Shading", "shading_factor"),
    ("verschattung", "Shading", "shading_factor"),
    ("overheating", "Overheating strategy", "shading_factor"),
    ("sommer", "Summer comfort", "shading_factor"),
    ("thermal mass", "Thermal mass", "spec_heat_capacity"),
    ("kapazitaet", "Thermal mass", "spec_heat_capacity"),
    # ── TFA ──
    ("treated floor area", "TFA", "treated_floor_area"),
    ("tfa", "TFA", "treated_floor_area"),
    ("ebf", "TFA", "treated_floor_area"),
    # ── Orientation ──
    ("orientation", "Orientation", "orientation"),
    ("orientierung", "Orientation", "orientation"),
    ("ausrichtung", "Orientation", "orientation"),
]


def _parse_variant_row_label(label: str) -> Optional[Dict[str, str]]:
    """Classify a Variants sheet row label into a standardised category.

    Returns ``{category, platform_field}`` or None if unrecognised.
    """
    if not label:
        return None
    label_lower = label.lower().strip()
    for keyword, category, platform_field in _VARIANT_LABEL_MAP:
        if keyword in label_lower:
            return {"category": category, "platform_field": platform_field}
    # Unrecognised — return generic
    return {"category": label[:60], "platform_field": None}


# ── Variant creation (PWE-T6) ──────────────────────────────────────────────────


def create_variant(
    file_path: str,
    variant_name: str,
    overrides: dict,
) -> Dict[str, Any]:
    """Create a new design variant column in the PHPP Variants sheet.

    Opens a PHPP workbook, locates the Variants sheet, finds the next available
    variant column (after the last populated one), writes the variant name into
    the header row, and populates override values for each parameter row that
    matches one of the known override fields.

    The canonical field vocabulary maps to Variants-sheet row labels via the
    same ``_VARIANT_LABEL_MAP`` used by ``compare_variants``.

    Parameters
    ----------
    file_path : str
        Path to a .xlsx or .xlsm PHPP workbook.
    variant_name : str
        Name for the new variant (written into the variant-names row header).
    overrides : dict
        Canonical field → new value, e.g.
        ``{"wall_u": 0.10, "n50": 0.3, "hrv": 0.90}``.

    Returns
    -------
    dict
        ``{created, variant_index, variant_name, applied_overrides,
           unmatched_overrides, variant_names, note}``.
        On error, returns ``{error, detail}``.
    """
    file_path = str(Path(file_path).resolve())
    source_name = Path(file_path).name

    import copy
    import openpyxl
    from openpyxl.utils import get_column_letter

    # ── Open workbook ─────────────────────────────────────────────────────────
    try:
        wb = openpyxl.load_workbook(file_path)
    except Exception as exc:
        return {
            "error": f"Cannot open workbook: {exc}",
            "detail": "The file may be corrupt, password-protected, or not a valid "
                      "Excel workbook.",
        }

    if "Variants" not in wb.sheetnames:
        try:
            wb.close()
        except Exception:
            pass
        return {
            "error": "No Variants sheet found in this workbook.",
            "detail": "The workbook does not contain a Variants sheet. Variant "
                      "creation requires a PHPP template with the Variants sheet.",
        }

    ws = wb["Variants"]

    # ── Detect current variant count ──────────────────────────────────────────
    variant_names_row = None
    last_variant_idx = 0
    variant_names: list[str] = []

    # PHPP 10: variant names are typically in Variantennamen named range (row 8).
    # The named range points to the entire name row (G8:DA8).  We read row 8
    # columns G through DA to find populated variant names.
    for row_num in range(8, 12):
        for col in range(7, 107):  # G=7 (variant 1), DA=105 (variant 99)
            val = ws.cell(row=row_num, column=col).value
            if val is not None and str(val).strip():
                vn = str(val).strip()
                if vn not in variant_names:
                    variant_names.append(vn)
                    last_variant_idx = max(last_variant_idx, col - 6)  # col G=1

    if not variant_names:
        # Try to find variant names elsewhere (row 5 or named range)
        for row_num in range(1, 151):
            for col in range(7, 107):
                val = ws.cell(row=row_num, column=col).value
                if val is not None and str(val).strip():
                    vn = str(val).strip()
                    if len(vn) > 1 and vn not in variant_names:
                        variant_names.append(vn)
                        last_variant_idx = max(last_variant_idx, col - 6)

        if variant_names:
            variant_names_row = row_num

    if not variant_names:
        # No existing variants — start at column G (index 1)
        variant_names_row = 8  # default header row
        last_variant_idx = 0

    if not variant_names_row:
        variant_names_row = 8

    # ── Idempotency guard: refuse to write a duplicate variant column ────────
    # Writing the same variant name twice would append a SECOND column with the
    # same name — silent data corruption in the workbook.  Compare (trimmed,
    # case-insensitive) against the variant names already collected above and,
    # when present, return the existing column's index without touching the file.
    target_name = str(variant_name).strip()
    if target_name and target_name.lower() in {str(n).strip().lower() for n in variant_names}:
        # Locate the existing column index (G=7 → variant 1).  Scan the same
        # G..DA range the detection loop above used; fall back to the last
        # detected index if the exact cell cannot be re-located (unlikely).
        existing_idx = last_variant_idx
        for row_num in range(1, 151):
            for col in range(7, 107):
                val = ws.cell(row=row_num, column=col).value
                if val is not None and str(val).strip().lower() == target_name.lower():
                    existing_idx = col - 6
                    break
            else:
                continue
            break
        try:
            wb.close()
        except Exception:
            pass
        return {
            "created": False,
            "idempotent": True,
            "variant_name": variant_name,
            "variant_index": existing_idx,
            "variant_column_letter": get_column_letter(6 + existing_idx),
            "variant_names": variant_names,
            "note": f"Variant '{variant_name}' already exists — no duplicate column written.",
        }

    # New variant goes after the last one (or at column 1 if none exist)
    new_variant_idx = last_variant_idx + 1
    if new_variant_idx > 100:
        try:
            wb.close()
        except Exception:
            pass
        return {
            "error": f"Cannot create variant — maximum of 100 variants reached.",
            "detail": "PHPP supports up to 100 variant columns (G through DA).",
        }

    new_col = 6 + new_variant_idx  # G=7 → variant 1

    # ── Write variant name ────────────────────────────────────────────────────
    # Write in 2-3 candidate rows to maximise chance of correct placement
    rows_to_write_name = [variant_names_row]
    if variant_names_row < 11:
        rows_to_write_name.extend([r for r in (9, 10, 11) if r not in rows_to_write_name])
    for rn in rows_to_write_name[:3]:
        ws.cell(row=rn, column=new_col).value = variant_name

    variant_names.append(variant_name)

    # ── Apply overrides ───────────────────────────────────────────────────────
    # Build a reverse lookup: platform_field → [(keyword_substring, ...)]
    # from _VARIANT_LABEL_MAP so we can find which Variants rows match our overrides.
    applied: dict[str, Any] = {}
    unmatched: list[str] = []

    for platform_field, new_val in overrides.items():
        # Find matching label keywords for this platform_field
        matching_keywords: list[str] = []
        for keyword, category, field in _VARIANT_LABEL_MAP:
            if field == platform_field:
                matching_keywords.append(keyword)

        if not matching_keywords:
            unmatched.append(platform_field)
            continue

        # Scan the Variants sheet for rows whose label contains any of the keywords
        found_row = None
        for row_num in range(10, min(ws.max_row + 1, 250)):
            label = None
            for col_letter in ("E", "C", "D"):
                cell_val = ws.cell(row=row_num, column=openpyxl.utils.column_index_from_string(col_letter)).value
                if cell_val is not None and str(cell_val).strip():
                    label = str(cell_val).strip().lower()
                    break
            if label:
                for kw in matching_keywords:
                    if kw in label:
                        found_row = row_num
                        break
            if found_row:
                break

        if found_row:
            # Write the override value
            try:
                ws.cell(row=found_row, column=new_col).value = float(new_val)
                applied[platform_field] = float(new_val)
            except (ValueError, TypeError):
                ws.cell(row=found_row, column=new_col).value = str(new_val)
                applied[platform_field] = str(new_val)
        else:
            unmatched.append(platform_field)

    # ── Save ───────────────────────────────────────────────────────────────────
    try:
        wb.save(file_path)
    except Exception as exc:
        try:
            wb.close()
        except Exception:
            pass
        return {
            "error": f"Failed to save workbook: {exc}",
            "detail": "The file may be read-only or locked by another process.",
        }
    finally:
        try:
            wb.close()
        except Exception:
            pass

    return {
        "created": True,
        "variant_index": new_variant_idx,
        "variant_name": variant_name,
        "variant_column_letter": get_column_letter(new_col),
        "applied_overrides": applied,
        "unmatched_overrides": unmatched,
        "variant_names": variant_names,
        "note": (
            f"Variant '{variant_name}' created at column {get_column_letter(new_col)} "
            f"(variant index {new_variant_idx}). "
            f"Open the workbook in PHPP, activate the new variant, and recalculate "
            f"(Ctrl+Alt+F9) to populate formula outputs. Then re-import for comparison."
        ),
    }


# ── Main entry point ──────────────────────────────────────────────────────────
