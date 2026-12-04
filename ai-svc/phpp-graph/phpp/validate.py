"""Per-sheet completeness validation (Step 3).

Re-parses every formula with the Tokenizer and reports, per worksheet, whether
the dependency graph is complete:

  formulas      total formula cells
  crashed       formulas the Tokenizer could not parse (regex fallback — partial)
  unresolved    named-range tokens referenced but not resolvable to cells
  range_nodes   collapsed large ranges (complete, but coarse-grained)
  complete      True when crashed == 0 and unresolved == 0

A sheet is "complete" only when every formula's references resolved to edges.
"""
from __future__ import annotations

import time
from pathlib import Path

from .config import WORKBOOK_REFERENCE
from .formula_parse import analyze_formula, build_name_map
from .graph_engine import GraphModel


def validate_completeness(model: GraphModel, workbook_path: Path = WORKBOOK_REFERENCE,
                          name_map: dict | None = None) -> dict:
    import openpyxl

    wb = openpyxl.load_workbook(workbook_path, data_only=False, read_only=False)
    sheet_names = set(wb.sheetnames)
    name_map = name_map or build_name_map(wb.defined_names, sheet_names)

    per_sheet: dict[str, dict] = {}
    all_unresolved: dict[str, list[str]] = {}
    crashed_cells: list[str] = []
    totals = {"formulas": 0, "crashed": 0, "unresolved": 0, "range_nodes": 0,
              "named_ref_formulas": 0}

    t0 = time.time()
    for ws in wb.worksheets:
        stats = {"formulas": 0, "crashed": 0, "unresolved": 0, "range_nodes": 0,
                 "unresolved_names": set()}
        for (r, c), cell in ws._cells.items():
            v = cell.value
            if not (isinstance(v, str) and v.startswith("=")):
                continue
            stats["formulas"] += 1
            res = analyze_formula(v, ws.title, sheet_names, name_map)
            if res["crashed"]:
                stats["crashed"] += 1
                crashed_cells.append(f"{ws.title}!{cell.coordinate}")
            if res["unresolved"]:
                stats["unresolved"] += len(res["unresolved"])
                stats["unresolved_names"].update(res["unresolved"])
                for name in res["unresolved"]:
                    all_unresolved.setdefault(name, []).append(f"{ws.title}!{cell.coordinate}")
            stats["range_nodes"] += sum(1 for d in res["deps"] if ":" in d)
        stats["complete"] = stats["crashed"] == 0 and stats["unresolved"] == 0
        stats["unresolved_names"] = sorted(stats["unresolved_names"])
        per_sheet[ws.title] = stats
        totals["formulas"] += stats["formulas"]
        totals["crashed"] += stats["crashed"]
        totals["unresolved"] += stats["unresolved"]
        totals["range_nodes"] += stats["range_nodes"]
    wb.close()

    return {
        "elapsed_s": round(time.time() - t0, 1),
        "sheets": per_sheet,
        "totals": totals,
        "global_complete": totals["crashed"] == 0 and totals["unresolved"] == 0,
        "crashed_cells": crashed_cells,
        "unresolved_names": {k: v for k, v in sorted(all_unresolved.items())},
    }
