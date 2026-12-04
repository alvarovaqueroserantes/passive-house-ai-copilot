"""Complete formula dependency extraction (Tokenizer-based, no regex guessing).

Parses Excel formulas into their cell + named-range dependencies using
`openpyxl.formula.Tokenizer`, resolving named ranges (including name→name
indirection) and expanding ranges with a size cap to keep the graph tractable.

This replaces the earlier regex-based extractor, which silently dropped named
ranges and mis-parsed range unions/intersections.
"""
from __future__ import annotations

import re
from typing import Any

from openpyxl.formula import Tokenizer

# Canonical coordinate: "Sheet!COLROW" (no quotes, col upper, no $)
_CELL = re.compile(r"^([A-Z]{1,3})([0-9]+)$")

# Max cells to expand for a single range reference. Larger ranges become a
# synthetic "range node" (e.g. "Climate!L274:EV1473") to avoid graph blow-up
# while still recording the dependency. 40 = monthly arrays (12) expand;
# component lists (500) and lookup tables (2000) collapse to a range node.
RANGE_CAP = 40


def col_to_idx(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def idx_to_col(idx: int) -> str:
    s = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        s = chr(ord("A") + r) + s
    return s


def _split_sheet_ref(token: str) -> tuple[str | None, str]:
    """Split 'Sheet!coord' or 'coord' into (sheet, coord)."""
    token = token.strip()
    if token.startswith("'"):
        m = re.match(r"^'([^']+)'!(.+)$", token)
        if m:
            return m.group(1), m.group(2)
        return None, token
    if "!" in token:
        sheet, coord = token.split("!", 1)
        return sheet, coord
    return None, token


def _parse_cell_range(coord: str) -> tuple[str, int, str, int] | None:
    """Parse 'A1' / '$A$1' / 'A1:B10' into (c1, r1, c2, r2). None if not a cell."""
    coord = coord.replace("$", "").upper()
    m = re.fullmatch(r"([A-Z]{1,3})([0-9]+)(?::([A-Z]{1,3})([0-9]+))?", coord)
    if not m:
        return None
    c1, r1 = m.group(1), int(m.group(2))
    c2, r2 = (m.group(3), int(m.group(4))) if m.group(3) else (c1, r1)
    return c1, r1, c2, r2


_COL_RANGE = re.compile(r"^([A-Z]{1,3}):([A-Z]{1,3})$")


def _parse_column_range(coord: str) -> tuple[str, str] | None:
    """Parse a whole-column reference 'A:A' / 'F:DA' into (c1, c2)."""
    m = _COL_RANGE.fullmatch(coord.upper().replace("$", ""))
    if not m:
        return None
    return m.group(1), m.group(2)


def parse_ref(attr_text: str) -> dict[str, Any]:
    """Parse a defined-name attr_text (e.g. 'Areas!$L$41:$L$140') into structure."""
    text = attr_text.strip().lstrip("=")
    sheet, coord = _split_sheet_ref(text)
    parsed = _parse_cell_range(coord) if sheet is not None or _parse_cell_range(coord) else None
    if parsed is None:
        return {"raw": attr_text, "cells": [], "is_range": False}
    c1, r1, c2, r2 = parsed
    n = (col_to_idx(c2) - col_to_idx(c1) + 1) * (r2 - r1 + 1)
    cells = []
    if n <= RANGE_CAP:
        for c in range(col_to_idx(c1), col_to_idx(c2) + 1):
            for r in range(r1, r2 + 1):
                cells.append(f"{sheet}!{idx_to_col(c)}{r}")
    return {
        "sheet": sheet,
        "cells": cells,
        "is_range": c1 != c2 or r1 != r2,
        "start": f"{c1}{r1}",
        "end": f"{c2}{r2}",
        "size": n,
        "range_node": f"{sheet}!{c1}{r1}:{c2}{r2}" if n > RANGE_CAP else None,
    }


def build_name_map(defined_names, sheet_names: set[str], cap: int = RANGE_CAP) -> dict[str, dict]:
    """Resolve defined names -> canonical cell/range targets (with recursion).

    Returns {name: {"cells": [...], "range_node": str|None}}.
    """
    # Raw definitions first
    raw: dict[str, str] = {}
    for name, defn in defined_names.items():
        raw[name] = defn.attr_text if hasattr(defn, "attr_text") else str(defn)

    resolved: dict[str, dict] = {}

    def resolve(name: str, seen: set[str]) -> dict:
        if name in resolved:
            return resolved[name]
        if name in seen:
            return {"cells": [], "range_node": None}  # cycle guard
        seen.add(name)
        attr = raw.get(name)
        if attr is None:
            resolved[name] = {"cells": [], "range_node": None}
            return resolved[name]
        parsed = parse_ref(attr)
        cells = parsed.get("cells", [])
        range_node = parsed.get("range_node")
        if cells or range_node:
            # Direct cell/range reference (including large ranges -> range_node).
            resolved[name] = {"cells": cells, "range_node": range_node}
        else:
            # Name points to another name (indirection) — resolve recursively.
            inner = attr.strip().lstrip("=")
            if inner in raw and inner != name:
                resolved[name] = resolve(inner, seen)
            else:
                resolved[name] = {"cells": [], "range_node": None}
        return resolved[name]

    for name in raw:
        resolve(name, set())
    return resolved


def analyze_formula(
    formula: str,
    current_sheet: str,
    sheet_names: set[str],
    name_map: dict[str, dict],
    cap: int = RANGE_CAP,
) -> dict:
    """Parse one formula into dependencies + completeness diagnostics.

    Returns:
      deps       canonical dependency cell/range-node ids
      unresolved named-range tokens that could not be resolved to cells
      crashed    True if the Tokenizer failed (regex fallback used)
    """
    if not formula or not isinstance(formula, str) or not formula.startswith("="):
        return {"deps": [], "unresolved": [], "crashed": False}

    deps: set[str] = set()
    unresolved: set[str] = set()
    try:
        tokens = Tokenizer(formula).items
    except Exception:
        return {
            "deps": sorted(_regex_fallback(formula, current_sheet, sheet_names, name_map)),
            "unresolved": [],
            "crashed": True,
        }

    for t in tokens:
        if t.type != "OPERAND" or t.subtype != "RANGE":
            continue
        val = t.value
        sheet, coord = _split_sheet_ref(val)
        parsed = _parse_cell_range(coord)
        if parsed is not None:
            sheet = sheet or current_sheet
            if sheet not in sheet_names:
                continue
            c1, r1, c2, r2 = parsed
            n = (col_to_idx(c2) - col_to_idx(c1) + 1) * (r2 - r1 + 1)
            if n <= cap:
                for c in range(col_to_idx(c1), col_to_idx(c2) + 1):
                    for r in range(r1, r2 + 1):
                        deps.add(f"{sheet}!{idx_to_col(c)}{r}")
            else:
                deps.add(f"{sheet}!{c1}{r1}:{c2}{r2}")
            continue
        colr = _parse_column_range(coord)
        if colr is not None:
            # Whole-column reference 'A:A' / 'F:DA' -> a column range node.
            sheet = sheet or current_sheet
            if sheet in sheet_names:
                deps.add(f"{sheet}!{colr[0]}:{colr[1]}")
            continue
        # Named range (val has no cell pattern).
        entry = name_map.get(val)
        if entry and (entry.get("cells") or entry.get("range_node")):
            if entry.get("range_node"):
                deps.add(entry["range_node"])
            for cell in entry.get("cells", []):
                deps.add(cell)
        else:
            unresolved.add(val)
    return {"deps": sorted(deps), "unresolved": sorted(unresolved), "crashed": False}


def extract_references(
    formula: str,
    current_sheet: str,
    sheet_names: set[str],
    name_map: dict[str, dict],
    cap: int = RANGE_CAP,
) -> list[str]:
    """Return the canonical dependency cell/range-node ids for one formula."""
    return analyze_formula(formula, current_sheet, sheet_names, name_map, cap)["deps"]


def _regex_fallback(formula, current_sheet, sheet_names, name_map) -> set[str]:
    """Best-effort cell/range extraction for formulas the Tokenizer can't parse."""
    deps: set[str] = set()
    body = re.sub(r'"(?:[^"]|"")*"', '""', formula[1:])
    for m in re.finditer(
        r"(?:(?:'([^']+)'|([A-Za-z0-9_.\s]+))!)?\$?([A-Z]{1,3})\$?([0-9]+)"
        r"(?::\$?([A-Z]{1,3})\$?([0-9]+))?",
        body,
    ):
        sheet = (m.group(1) or m.group(2) or current_sheet).strip()
        if sheet not in sheet_names:
            continue
        c1, r1 = m.group(3).upper(), int(m.group(4))
        if m.group(5):
            c2, r2 = m.group(5).upper(), int(m.group(6))
            n = (col_to_idx(c2) - col_to_idx(c1) + 1) * (r2 - r1 + 1)
            if n <= 1 or n > RANGE_CAP:
                deps.add(f"{sheet}!{c1}{r1}:{c2}{r2}")
            else:
                for c in range(col_to_idx(c1), col_to_idx(c2) + 1):
                    for r in range(r1, r2 + 1):
                        deps.add(f"{sheet}!{idx_to_col(c)}{r}")
        else:
            deps.add(f"{sheet}!{c1}{r1}")
    return deps
