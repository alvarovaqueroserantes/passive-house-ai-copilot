"""U6 — the PHPP ``Variants`` sheet manifest.

PHPP_EN_V10.6's Variants add-in lets a session define up to ~99 parallel design
variants side by side on one sheet, but the mechanism has a trap that cost a real
session an entire phase of debugging to discover: **every input row on the sheet
(and, via the same ``INDEX($E$9+1, ...)`` pattern, on many other sheets) is triple**:

* column **E** — ``=IF(INDEX(F<row>:DA<row>,$E$9+1)="","",INDEX(F<row>:DA<row>,$E$9+1))``,
  a read-only *mirror* of whichever variant is active. No fill (visually "white").
  **Dead for writes** — a value typed there is silently overwritten on next recalc.
* column **F** — an ``HLOOKUP`` into the separate ``Comparison`` worksheet's
  selection. Also read-only, also dead for writes.
* columns **G..DA** — one column per variant slot (1 through ~99), fill
  ``FFFFFFCC`` (PHPP's standard cream input colour), holding literal pasted values.
  **This is where an input write actually belongs** — specifically the column at
  the *currently active* slot (``Variants!E9``), since every downstream formula in
  the workbook reads the active variant through the column-E mirror, not directly.

This module reads a compiled workbook (via openpyxl, independent of the graph brain)
and returns a manifest describing the active variant, which of the ~99 slot columns
are actually populated, the coordinates of the named input sections (verified, not
assumed — see ``build_manifest``'s docstring for what was checked and how), which
row ranges are collapsed (Excel outline/group hidden state — the source of the
session's "click the ``[+]`` at row 1014" breakthrough), and the KPI comparison
block's live-vs-snapshot self-consistency.

Two verified corrections to prior analysis, both re-checked against the raw file
rather than assumed (do not re-introduce the old numbers elsewhere):

* The sheet declares **6** design variants (``Variants!B7`` = 6, and only columns
  G:L are populated in row 8) — not seven. Column M ("``7-``", nothing after the
  dash) is the first of ~93 further declared-but-unused slot placeholders, not a
  seventh named variant.
* ``Variants`` sheet protection is **declared but not enforced**: its
  ``<sheetProtection formatCells="0"/>`` XML element exists but omits ``sheet="1"``,
  so per-cell ``locked`` flags (column E locked, column G unlocked) are design intent
  only — Excel is not actually stopping a write to a "locked" cell on this sheet.
  This holds on both the real project file and the untouched template.

This module never writes to a workbook — it only reads and reports coordinates,
so a caller (the tool this will be wired behind) can decide, with full context,
where a write is actually safe to land.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from .tool_schemas import CELL_FIELDS, EDITABLE_STATES, PRECISION_STATES, PROTECTION_STATES

logger = logging.getLogger(__name__)

SHEET = "Variants"

ACTIVE_VARIANT_CELL = "E8"          # dropdown, e.g. "1-Baseline"
ACTIVE_VARIANT_INDEX_CELL = "E9"    # the integer INDEX() selectors use, e.g. 1
ACTIVE_VARIANT_LABEL_CELL = "D8"    # human label: "Select the active variant here >>>>>>>"
DECLARED_COUNT_CELL = "B7"          # "Number of the last variant" (verified: 6, not 7)

NUMBERED_HEADER_ROW = 2   # "$G$2:$DB$2" — E8's own dropdown source, "N-<name>" per column
NAME_HEADER_ROW = 8       # clean per-variant names (no "N-" prefix), row alongside E8/D8
FIRST_VARIANT_COL = "G"   # slot 1
LAST_SCAN_COL = "DB"      # upper bound of the E8 dropdown source range ($G$2:$DB$2)
COMPARISON_COL = "F"      # index-0 slot, mirrors the separate 'Comparison' worksheet

MIRROR_COL = "E"   # per-input-row read-only mirror of the active variant — dead for writes
LOOKUP_COL = "F"   # per-input-row HLOOKUP into the Comparison-sheet selection — also dead

INPUT_FILL = "FFFFFFCC"  # PHPP's standard user-input cell fill (pale cream)

_SECTION_MARKER = "▼"  # '▼' — the collapsible-section header glyph in column B

# Verified default keyword anchors for the two sections U6 asked for (row coordinates
# are *derived* from these, not hard-coded — see _find_section). On the real project
# file this resolves Heat generator to row 997 (block extends to ~1045 before the
# next '▼' section) and Windows to row 602.
HEAT_GENERATOR_KEYWORD = "Heat generator"
WINDOWS_KEYWORD = "Windows and shading"


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def _col_letters(idx: int) -> str:
    s = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        s = chr(ord("A") + r) + s
    return s


class _Workbook:
    """Two synchronized openpyxl views of one file: formulas+styles, and computed values."""

    def __init__(self, path: str | Path):
        import openpyxl

        self.path = Path(path)
        self.formula = openpyxl.load_workbook(path, data_only=False, read_only=False,
                                               keep_links=False)
        self.values = openpyxl.load_workbook(path, data_only=True, read_only=True,
                                              keep_links=False)

    def close(self) -> None:
        self.formula.close()
        self.values.close()

    def __enter__(self) -> "_Workbook":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _fill_rgb(cell) -> Optional[str]:
    try:
        fg = cell.fill.fgColor
        return fg.rgb if fg is not None and isinstance(fg.rgb, str) else None
    except Exception:  # noqa: BLE001 — fill introspection is best-effort
        return None


def _cell_row(*, coordinate: str, sheet: str = SHEET, label: Any = None,
              designation: Any = None, value: Any = None, formula: Any = None,
              protection: str = "declared_only", editable: str = "locked",
              write_target: Optional[str] = None, resolved_under: Optional[dict] = None,
              shown_at: Optional[str] = None, input_behind: Optional[str] = None,
              validation: Optional[dict] = None, precision: str = "exact",
              reached_via: Optional[str] = None) -> dict:
    """Build a row matching ``tool_schemas.CELL_FIELDS`` exactly (asserted, not assumed)."""
    assert protection in PROTECTION_STATES, protection
    assert editable in EDITABLE_STATES, editable
    assert precision in PRECISION_STATES, precision
    row = {
        "coordinate": coordinate, "sheet": sheet, "label": label, "designation": designation,
        "value": value, "formula": formula, "protection": protection, "editable": editable,
        "write_target": write_target, "resolved_under": resolved_under, "shown_at": shown_at,
        "input_behind": input_behind, "validation": validation, "precision": precision,
        "reached_via": reached_via,
    }
    missing = [k for k in CELL_FIELDS if k not in row]
    if missing:  # pragma: no cover — guards contract drift, not expected to trigger
        raise AssertionError(f"variants cell row missing CELL_FIELDS keys: {missing}")
    return row


def sheet_protection_state(wb: _Workbook) -> str:
    """"enforced" only when ``<sheetProtection sheet="1">`` is actually asserted."""
    prot = wb.formula[SHEET].protection
    return "enforced" if bool(prot.sheet) else "declared_only"


def active_variant(wb: _Workbook) -> dict:
    """The active-variant selector + the column it currently resolves to."""
    fsheet, vsheet = wb.formula[SHEET], wb.values[SHEET]
    e8_value = vsheet[ACTIVE_VARIANT_CELL].value
    e9_value = vsheet[ACTIVE_VARIANT_INDEX_CELL].value
    active_col = None
    if isinstance(e9_value, (int, float)) and e9_value == e9_value:  # not NaN
        active_col = _col_letters(_col_index(FIRST_VARIANT_COL) + int(e9_value) - 1)
    return {
        "selector_cell": f"{SHEET}!{ACTIVE_VARIANT_CELL}",
        "selector_formula": fsheet[ACTIVE_VARIANT_CELL].value,
        "selector_value": e8_value,
        "index_cell": f"{SHEET}!{ACTIVE_VARIANT_INDEX_CELL}",
        "index_formula": fsheet[ACTIVE_VARIANT_INDEX_CELL].value,
        "index_value": e9_value,
        "label_cell": f"{SHEET}!{ACTIVE_VARIANT_LABEL_CELL}",
        "label": vsheet[ACTIVE_VARIANT_LABEL_CELL].value,
        "active_column": active_col,
    }


def variant_columns(wb: _Workbook) -> tuple[list[dict], dict]:
    """Every slot column G..DB with its row-2/row-8 names and whether it's populated."""
    vsheet = wb.values[SHEET]
    declared_count = vsheet[DECLARED_COUNT_CELL].value
    start_idx, end_idx = _col_index(FIRST_VARIANT_COL), _col_index(LAST_SCAN_COL)
    columns = []
    for idx in range(start_idx, end_idx + 1):
        letter = _col_letters(idx)
        numbered = vsheet[f"{letter}{NUMBERED_HEADER_ROW}"].value
        name = vsheet[f"{letter}{NAME_HEADER_ROW}"].value
        columns.append({
            "column": letter,
            "slot_index": idx - start_idx + 1,
            "numbered_label": numbered,   # e.g. "1-Baseline" (row 2, E8's own dropdown source)
            "name": name,                 # e.g. "Baseline" (row 8, clean display name)
            "populated": bool(name),
        })
    populated = [c for c in columns if c["populated"]]
    first_unused = next((c["column"] for c in columns if not c["populated"]), None)
    summary = {
        "declared_count_cell": f"{SHEET}!{DECLARED_COUNT_CELL}",
        "declared_count": declared_count,
        "populated_count": len(populated),
        "first_unused_slot_column": first_unused,
    }
    return columns, summary


def _find_section(wb: _Workbook, keyword: str, *, start_row: int = 1,
                   end_row: int = 1200) -> Optional[dict]:
    """Locate a '▼'-marked section header whose label contains ``keyword`` (case-insensitive).

    Returns ``None`` (never a guessed row) when no header matches — the caller must
    treat that as "this file doesn't have that section", not fall back to a stale
    hard-coded row number.
    """
    fsheet = wb.formula[SHEET]
    headers: list[tuple[int, Any]] = []
    for row in range(start_row, end_row + 1):
        if fsheet[f"B{row}"].value == _SECTION_MARKER:
            headers.append((row, fsheet[f"C{row}"].value))
    for i, (row, label) in enumerate(headers):
        if label and keyword.lower() in str(label).lower():
            next_row = headers[i + 1][0] if i + 1 < len(headers) else end_row
            return {"header_row": row, "header_cell": f"{SHEET}!B{row}",
                    "header_label": label, "start_row": row, "end_row": next_row - 1}
    return None


def collapsed_ranges(wb: _Workbook, start_row: int, end_row: int) -> list[dict]:
    """Contiguous hidden-row runs (Excel outline groups) within ``[start_row, end_row]``.

    Each entry names the row immediately above the run (``expander_row``) — the
    visible group-header row whose ``[+]`` a user must click to reveal it. A write
    target inside a collapsed run the user cannot see on screen is the support
    ticket this manifest exists to prevent.
    """
    fsheet = wb.formula[SHEET]
    ranges: list[dict] = []
    run_start: Optional[int] = None
    run_level = 0
    for row in range(start_row, end_row + 1):
        rd = fsheet.row_dimensions.get(row)
        hidden = bool(rd and rd.hidden)
        level = rd.outlineLevel if rd else 0
        if hidden:
            if run_start is None:
                run_start, run_level = row, level
            else:
                run_level = max(run_level, level)
        elif run_start is not None:
            ranges.append({"start_row": run_start, "end_row": row - 1,
                            "outline_level": run_level, "expander_row": run_start - 1})
            run_start = None
    if run_start is not None:
        ranges.append({"start_row": run_start, "end_row": end_row,
                        "outline_level": run_level, "expander_row": run_start - 1})
    return ranges


def _sample_input_row(wb: _Workbook, section: dict, active_col: str) -> Optional[int]:
    """First row in ``section`` with a live mirror formula and a populated active input."""
    fsheet, vsheet = wb.formula[SHEET], wb.values[SHEET]
    for row in range(section["start_row"], section["end_row"] + 1):
        ef = fsheet[f"{MIRROR_COL}{row}"].value
        if isinstance(ef, str) and ef.startswith("=") and vsheet[f"{active_col}{row}"].value is not None:
            return row
    return None


def sample_cells(wb: _Workbook, row: int, active_col: str, *,
                  protection: str = "declared_only") -> dict[str, dict]:
    """CELL_FIELDS-shaped rows for the mirror / lookup / authoritative-input triad at ``row``."""
    fsheet, vsheet = wb.formula[SHEET], wb.values[SHEET]
    label = vsheet[f"C{row}"].value
    designation = vsheet[f"D{row}"].value
    resolved_under = {
        f"{SHEET}!{ACTIVE_VARIANT_CELL}": vsheet[ACTIVE_VARIANT_CELL].value,
        f"{SHEET}!{ACTIVE_VARIANT_INDEX_CELL}": vsheet[ACTIVE_VARIANT_INDEX_CELL].value,
    }
    mirror_coord, lookup_coord, input_coord = f"{MIRROR_COL}{row}", f"{LOOKUP_COL}{row}", f"{active_col}{row}"
    input_fill = _fill_rgb(fsheet[input_coord])
    return {
        "mirror": _cell_row(
            coordinate=f"{SHEET}!{mirror_coord}", label=label, designation=designation,
            value=vsheet[mirror_coord].value, formula=fsheet[mirror_coord].value,
            protection=protection, editable="locked", resolved_under=resolved_under,
            reached_via="INDEX($E$9+1) mirror of the active-variant column — read-only; "
                        "a write here is silently overwritten on the next recalculation",
        ),
        "lookup": _cell_row(
            coordinate=f"{SHEET}!{lookup_coord}", label=label, designation=designation,
            value=vsheet[lookup_coord].value, formula=fsheet[lookup_coord].value,
            protection=protection, editable="locked", resolved_under=resolved_under,
            reached_via="HLOOKUP into the 'Comparison' worksheet's own selection — read-only",
        ),
        "authoritative_input": _cell_row(
            coordinate=f"{SHEET}!{input_coord}", label=label, designation=designation,
            value=vsheet[input_coord].value, formula=fsheet[input_coord].value,
            protection=protection, editable="input", write_target=f"{SHEET}!{input_coord}",
            resolved_under=resolved_under,
            reached_via=f"the active-variant slot column ({active_col}, fill="
                        f"{input_fill or 'unknown'}) — the real write target for the "
                        "currently active variant",
        ),
    }


def comparison_block_agreement(wb: _Workbook, active_col: str, *, start_row: int = 10,
                                end_row: int = 600, tolerance: float = 1e-6) -> dict:
    """Self-verification: does the live mirror (E) agree with the active variant's snapshot?

    Rows 10..~600 hold PHPP's KPI comparison block: column E re-derives each KPI live
    from the sheets that actually compute it (``Verification!``, ``PER!``, ...);
    columns G..L hold an Excel "Data Table" grid, one pasted-constant snapshot per
    variant, refreshed only on a full recalculation. They are two independent routes
    to the same number for whichever variant is active, so on every numeric row they
    should agree exactly — a live mismatch is a stale, un-recalculated Data Table.
    """
    fsheet, vsheet = wb.formula[SHEET], wb.values[SHEET]
    examined = 0
    mismatches: list[dict] = []
    for row in range(start_row, end_row + 1):
        ef = fsheet[f"{MIRROR_COL}{row}"].value
        if not (isinstance(ef, str) and ef.startswith("=")):
            continue
        live = vsheet[f"{MIRROR_COL}{row}"].value
        snapshot = vsheet[f"{active_col}{row}"].value
        if isinstance(live, (int, float)) and isinstance(snapshot, (int, float)):
            examined += 1
            if abs(live - snapshot) > max(tolerance, abs(live) * tolerance):
                mismatches.append({"row": row, "live": live, "snapshot": snapshot})
    return {
        "row_range": [start_row, end_row],
        "live_column": MIRROR_COL,
        "snapshot_column": active_col,
        "rows_examined": examined,
        "agreements": examined - len(mismatches),
        "mismatches": mismatches,
        "fully_agrees": not mismatches,
    }


def _coord_in_range(coord: str, range_ref: str) -> bool:
    """Does ``"G998"`` fall inside ``"G998"`` or ``"G998:DA998"`` (``$`` stripped either side)?"""
    from openpyxl.utils.cell import coordinate_from_string

    from .phpp_graph_store import _parse_range

    col_letter, row = coordinate_from_string(coord.replace("$", ""))
    col = _col_index(col_letter)
    min_row, max_row, min_col, max_col = _parse_range(range_ref.replace("$", ""))
    return min_row <= row <= max_row and min_col <= col <= max_col


def _attach_validations(path: str | Path, sections: dict[str, Optional[dict]]) -> None:
    """Best-effort: attach the real dropdown ``validation`` block to each sample input cell."""
    from . import phpp_graph_store as store

    all_validations = [v for v in store._extract_validations_from_xml(path) if v["sheet"] == SHEET]
    for section in sections.values():
        cells = section and section.get("sample_cells")
        if not cells:
            continue
        coord = cells["authoritative_input"]["coordinate"].split("!", 1)[-1]
        hit = next(
            (v for v in all_validations
             if any(_coord_in_range(coord, rng) for rng in v["target_ranges"])),
            None,
        )
        if hit:
            cells["authoritative_input"]["validation"] = {
                "type": hit["type"],
                "source": "named_range" if hit["named_range"] else "inline",
                "named_range": hit["named_range"],
                "options": hit.get("options"),
            }


def build_manifest(path: str | Path, *, include_validations: bool = False) -> dict:
    """The full Variants-sheet manifest for the workbook at ``path``.

    ``include_validations=True`` additionally runs the raw-XML data-validation
    extraction (:mod:`app.phpp_graph_store`) so the sample authoritative-input cell
    carries its real dropdown options — off by default because it adds real latency
    (~15s on the full PHPP_EN_V10.6 file) that most callers of this manifest don't need.

    Coordinates for the two named sections (heat generator, windows) are *located*,
    not hard-coded: each is found by scanning column B for its '▼' section marker and
    matching the header text in column C, so a differently-laid-out workbook degrades
    to ``None`` for that section rather than reporting a wrong row range.
    """
    path = Path(path)
    with _Workbook(path) as wb:
        protection = sheet_protection_state(wb)
        active = active_variant(wb)
        active_col = active["active_column"] or FIRST_VARIANT_COL
        columns, column_summary = variant_columns(wb)

        sections: dict[str, Optional[dict]] = {}
        for key, keyword in (("heat_generator", HEAT_GENERATOR_KEYWORD),
                              ("windows", WINDOWS_KEYWORD)):
            found = _find_section(wb, keyword)
            if found is None:
                sections[key] = None
                continue
            collapsed = collapsed_ranges(wb, found["start_row"], found["end_row"])
            row = _sample_input_row(wb, found, active_col)
            cells = sample_cells(wb, row, active_col, protection=protection) if row else None
            sections[key] = {**found, "collapsed_ranges": collapsed, "sample_row": row,
                              "sample_cells": cells}

        if include_validations:
            try:
                _attach_validations(path, sections)
            except Exception as exc:  # noqa: BLE001 — enrichment is best-effort
                logger.warning("variants.build_manifest: validation enrichment failed for %s: %s",
                                path, exc)

        comparison = comparison_block_agreement(wb, active_col)

        return {
            "sheet": SHEET,
            "source_file": path.name,
            "protection": protection,
            "active_variant": active,
            "declared_variant_count": column_summary["declared_count"],
            "declared_variant_count_cell": column_summary["declared_count_cell"],
            "populated_variant_count": column_summary["populated_count"],
            "first_unused_slot_column": column_summary["first_unused_slot_column"],
            "variant_columns": columns,
            "populated_variant_columns": [c for c in columns if c["populated"]],
            "comparison_column": {
                "column": COMPARISON_COL, "slot_index": 0,
                "note": "mirrors the separate 'Comparison' worksheet's own selection — "
                        "not one of the declared design variants",
            },
            "sections": sections,
            "comparison_block": comparison,
        }
