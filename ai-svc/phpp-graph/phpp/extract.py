"""Semantic extraction layer — the "perfect" workbook deconstruction.

Turns the raw cell graph into *queryable knowledge* for downstream AI agents by
resolving PHPP's native self-documentation:

  1. Named ranges (2,216)      -> the semantic map: name <-> cells, grouped by domain
  2. Data validations (227)    -> the input surface: dropdown options + numeric bounds
  3. Cell labels               -> the human-readable text adjacent to each value cell
  4. Domain grouping           -> worksheet structure from name prefixes

Output is a `KnowledgeModel` serialized alongside the compiled dependency graph.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any

from .config import KPI_MAP

# --- range / coordinate parsing -------------------------------------------
_COORD = re.compile(r"^([A-Z]{1,3})([0-9]+)$")


def _col_to_idx(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def _idx_to_col(idx: int) -> str:
    s = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        s = chr(ord("A") + r) + s
    return s


def parse_ref(attr_text: str) -> dict[str, Any]:
    """Parse a defined-name attr_text like 'Areas!$L$41:$L$140' -> structured."""
    text = attr_text.strip().lstrip("=")
    m = re.match(r"^(?:'([^']+)'|([^!]+))!\$?([A-Z]{1,3})\$?([0-9]+)(?::\$?([A-Z]{1,3})\$?([0-9]+))?$", text)
    if not m:
        return {"raw": attr_text}
    sheet = (m.group(1) or m.group(2)).strip()
    start_col, start_row = m.group(3), int(m.group(4))
    end_col, end_row = m.group(5), int(m.group(6)) if m.group(6) else None
    if end_col is None:
        return {"sheet": sheet, "cells": [f"{sheet}!{start_col}{start_row}"],
                "is_range": False}
    cells = []
    for c in range(_col_to_idx(start_col), _col_to_idx(end_col) + 1):
        for r in range(start_row, end_row + 1):
            cells.append(f"{sheet}!{_idx_to_col(c)}{r}")
            if len(cells) > 2000:
                break
        if len(cells) > 2000:
            break
    return {"sheet": sheet, "cells": cells, "is_range": True,
            "start": f"{start_col}{start_row}", "end": f"{end_col}{end_row}",
            "size": (end_row - start_row + 1) * (_col_to_idx(end_col) - _col_to_idx(start_col) + 1)}


def domain_of(name: str) -> str:
    """Infer the domain from a named-range prefix (e.g. Fenster_* -> Windows)."""
    prefix = name.split("_")[0].lower()
    mapping = {
        "fenster": "Windows", "flaechen": "Areas", "lueftung": "Ventilation",
        "zusatzlueftung": "Addl vent", "u": "U-values", "werte": "U-values",
        "heizlast": "Heating load", "heizwaerme": "Heating", "erdreich": "Ground",
        "ww": "DHW+Distribution", "warmwasser": "DHW+Distribution",
        "sommer": "Summer", "sommluft": "SummVent", "kuehl": "Cooling",
        "kuehlgeraete": "Cooling units", "output": "Verification", "iwq": "Verification",
        "phpp": "Data", "phpp_daten": "Data", "phpp_varianten": "Variants",
        "phpp_komponenten": "Components", "phpp_fenster": "Windows",
        "phpp_flaechen": "Areas", "cert": "Components", "daten": "Data",
        "uebersicht": "Overview", "moni": "Moni", "strom": "Electricity",
        "solarww": "SolarDHW", "varianten": "Variants", "komponenten": "Components",
        "phpp_per": "PER", "klimadaten": "Climate", "klima": "Climate",
        "wp": "HP", "waermepumpe": "HP", "pe": "PER", "per": "PER",
        "brennwert": "Boiler", "kessel": "Boiler", "fernwaerme": "District heating",
        "pv": "PV", "photovoltaik": "PV", "verbrauch": "Electricity",
    }
    return mapping.get(prefix, prefix.title() if prefix else "Other")


# --- data validations ------------------------------------------------------
def extract_data_validations(workbook) -> list[dict]:
    """Extract data validations (dropdowns + numeric bounds) per cell."""
    out = []
    for ws in workbook.worksheets:
        try:
            dvs = ws.data_validations.dataValidation
        except Exception:
            continue
        for dv in dvs:
            cells = []
            for sq in str(dv.sqref).split():
                cells.append(f"{ws.title}!{sq.replace('$', '')}")
            out.append({
                "sheet": ws.title,
                "cells": cells,
                "type": dv.type,
                "formula1": str(dv.formula1) if dv.formula1 else None,
                "formula2": str(dv.formula2) if dv.formula2 else None,
                "allow_blank": bool(dv.allowBlank),
            })
    return out


# --- labels ----------------------------------------------------------------
#: Strings that annotate a quantity rather than name it. A units row sits directly
#: above the numbers and would otherwise be mistaken for the column's meaning.
_UNIT_RE = re.compile(
    r"^\(?\s*(?:-|kWh|Wh|W|kW|MJ|kg|m|m²|m2|m³|m3|mm|cm|km|%|‰|h|a|d|K|°C|°F|"
    r"EUR|€|\$|1/h|ach|Pa|dB|lm|lx|W/K|W/\(?m²?K\)?|W/\(?m2K\)?|kWh/\(?m²?a\)?|"
    r"kWh/\(?m2a\)?|kWh/a|W/m²|W/m2|m²K/W|m2K/W|g/m³|kg/m³|kg/m2|kg/m²)"
    r"\s*\)?$",
    re.IGNORECASE,
)

#: How far to look for context. Row labels sit at the left edge of a table and can
#: be far from the number (twelve columns, in PHPP's Heating sheet); column headers
#: sit a few rows above it.
_LABEL_MAX_COLS = 60
_HEADER_MAX_ROWS = 12
#: Zone codes and axis letters ("A", "B", "P") are text but name nothing.
_MIN_LABEL_LEN = 3


def _is_unit(text: str) -> bool:
    return bool(_UNIT_RE.match(text.strip()))


def extract_cell_context(model, workbook, values_workbook=None) -> dict[str, dict]:
    """Per cell: what a human reading the sheet would call it.

    A spreadsheet says what a number *means* in two places — the row header at the
    left edge of the table, and the column header above it, which in PHPP is very
    often the unit.  Neither is adjacent: on the Heating sheet the values are in
    column O and the element names ("Windows", "External wall - ambient") are in
    column C, twelve columns away.  The previous rule looked two columns left, found
    nothing, and fell through to the formula string — so every element row came back
    labelled ``=`` and the platform could report that something contributed 5,004
    kWh/a without being able to say it was the windows.

    So the row label is the *leftmost* substantial text in the row rather than the
    nearest: tables put the description at the left edge and extend rightwards, and
    the nearest text is usually an axis code.  Both are precomputed per row and per
    column, because scanning sixty columns for each of half a million nodes is not
    a lookup, it is a full scan.

    Pass ``values_workbook`` (the same file opened ``data_only=True``) whenever it is
    available, because a PHPP label is very often itself a formula: ``Heating!C21``
    reads ``=IF('Annual heating'!C19<>"",'Annual heating'!C19,"")`` and only its
    cached value is the word "Windows".  Reading labels from the formula workbook
    alone sees the formula string, skips it, and loses exactly the names a person
    would use.

    Uses ``ws._cells`` (the populated-cell dict, available when the workbook is not
    opened read-only) so the huge Overview and Components sheets cost their real
    occupancy rather than their declared dimensions.
    """
    ctx: dict[str, dict] = {}
    value_sheets = {ws.title: ws for ws in (values_workbook.worksheets
                                            if values_workbook is not None else [])}

    for ws in workbook.worksheets:
        text_cells: dict[tuple[int, int], str] = {}
        vws = value_sheets.get(ws.title)
        for (row, col), c in getattr(ws, "_cells", {}).items():
            v = c.value
            if isinstance(v, str) and v.startswith("=") and vws is not None:
                # A computed label: take what it evaluated to.
                vc = getattr(vws, "_cells", {}).get((row, col))
                v = vc.value if vc is not None else None
            if isinstance(v, str) and not v.startswith("=") and 0 < len(v.strip()) <= 120:
                text_cells[(row, col)] = v.strip()

        # Substantial text columns per row, and text rows per column, both sorted so
        # the per-node lookup is a bisect rather than a scan.
        row_text_cols: dict[int, list[int]] = {}
        col_text_rows: dict[int, list[int]] = {}
        for (row, col), v in text_cells.items():
            col_text_rows.setdefault(col, []).append(row)
            if len(v) >= _MIN_LABEL_LEN and not _is_unit(v):
                row_text_cols.setdefault(row, []).append(col)
        for cols in row_text_cols.values():
            cols.sort()
        for rows in col_text_rows.values():
            rows.sort()

        for coord, node in model.nodes.items():
            if not coord.startswith(f"{ws.title}!"):
                continue
            m = _COORD.match(coord.rsplit("!", 1)[1])
            if not m:
                continue
            col_idx, row = _col_to_idx(m.group(1)), int(m.group(2))

            entry: dict[str, Any] = {}
            # Nearest substantial text to the left. Nearest rather than leftmost,
            # because sheets put several tables on one row and the leftmost then
            # belongs to a different one — Heating row 27 would be labelled with the
            # areas table beside it instead of "Total transmission heat losses QT".
            cols_left = row_text_cols.get(row, [])
            j = bisect.bisect_left(cols_left, col_idx) - 1
            if j >= 0 and 0 < col_idx - cols_left[j] <= _LABEL_MAX_COLS:
                entry["row_label"] = text_cells[(row, cols_left[j])]

            # Nearest text above in this column: the header, or PHPP's units row.
            rows_above = col_text_rows.get(col_idx, [])
            idx = bisect.bisect_left(rows_above, row) - 1
            if idx >= 0 and 0 < row - rows_above[idx] <= _HEADER_MAX_ROWS:
                header = text_cells[(rows_above[idx], col_idx)]
                if _is_unit(header):
                    entry["unit"] = header
                else:
                    entry["column_header"] = header

            if entry:
                # `label` stays a plain string because every existing reader expects
                # one; the row header is what a person would answer if asked what
                # this cell is.
                entry["label"] = (entry.get("row_label")
                                  or entry.get("column_header")
                                  or entry.get("unit", ""))
                ctx[coord] = entry
    return ctx


def extract_labels(model, workbook, values_workbook=None) -> dict[str, str]:
    """Flat ``coordinate -> label`` view of :func:`extract_cell_context`."""
    ctx = extract_cell_context(model, workbook, values_workbook)
    return {k: v["label"] for k, v in ctx.items() if v.get("label")}


# --- knowledge model -------------------------------------------------------
@dataclass
class KnowledgeModel:
    """Serializable semantic layer over the workbook."""

    named_ranges: dict[str, dict] = field(default_factory=dict)  # name -> {sheet, cells, domain}
    cell_names: dict[str, list[str]] = field(default_factory=dict)  # cell -> [names]
    validations: list[dict] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    #: coordinate -> {row_label, column_header, unit, label} — the richer view the
    #: flat ``labels`` map is derived from.
    cell_context: dict[str, dict] = field(default_factory=dict)
    domains: dict[str, list[str]] = field(default_factory=dict)  # domain -> [name]
    sheets: dict[str, dict] = field(default_factory=dict)        # sheet -> summary

    def to_payload(self) -> dict:
        return {
            "named_ranges": self.named_ranges,
            "cell_names": self.cell_names,
            "validations": self.validations,
            "labels": self.labels,
            "cell_context": self.cell_context,
            "domains": self.domains,
            "sheets": self.sheets,
        }


def build_knowledge(model, workbook, values_workbook=None) -> KnowledgeModel:
    """Assemble the full semantic layer from a compiled GraphModel + workbook."""
    km = KnowledgeModel()

    for name, defn in workbook.defined_names.items():
        attr = defn.attr_text if hasattr(defn, "attr_text") else str(defn)
        parsed = parse_ref(attr)
        if "cells" not in parsed:
            continue
        dom = domain_of(name)
        km.named_ranges[name] = {
            "sheet": parsed["sheet"],
            "cells": parsed["cells"],
            "is_range": parsed.get("is_range", False),
            "domain": dom,
            "size": parsed.get("size", 1),
        }
        km.domains.setdefault(dom, []).append(name)
        for cell in parsed["cells"]:
            km.cell_names.setdefault(cell, []).append(name)

    km.validations = extract_data_validations(workbook)
    km.cell_context = extract_cell_context(model, workbook, values_workbook)
    km.labels = {k: v["label"] for k, v in km.cell_context.items() if v.get("label")}

    # sheet summaries (from graph + named ranges)
    for sheet, meta in model.sheets.items():
        km.sheets[sheet] = {
            "nodes": meta["nodes"],
            "named_ranges": sum(
                1 for nr in km.named_ranges.values() if nr["sheet"] == sheet
            ),
        }

    return km


def sheet_knowledge(km: KnowledgeModel, model, sheet: str) -> dict:
    """Assemble a rich per-sheet knowledge payload for an AI agent."""
    fields = []
    for coord, node in model.nodes.items():
        if node["sheet"] != sheet:
            continue
        names = km.cell_names.get(coord, [])
        label = km.labels.get(coord, (names[0] if names else None))
        fields.append({
            "coordinate": coord,
            "cell": node["cell"],
            "label": label,
            "named_ranges": names,
            "value": node["value"],
            "formula": node["formula"],
            "taxonomy": node["taxonomy"],
            "category": node["category"],
        })
    return {
        "sheet": sheet,
        "summary": km.sheets.get(sheet, {}),
        "named_ranges": {
            name: nr for name, nr in km.named_ranges.items() if nr["sheet"] == sheet
        },
        "validations": [v for v in km.validations if v["sheet"] == sheet],
        "fields": fields,
    }
