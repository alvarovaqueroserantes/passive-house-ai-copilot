"""X7.1 — does IronCalc agree with the customer's own workbook?

THE ONLY QUESTION WORTH ASKING. Platform never reports a number it did not get from
the user's file recalculated by LibreOffice. IronCalc could only ever be a
THIRD OPINION: a permissive, active, pure-Rust engine that says "I get the same
thing" or "I do not". It never becomes a source, and agreement never collapses
into `verified`.

So this spike reports agreement and refuses to report a KPI.

    python ai-svc/scripts/spike_ironcalc.py --strip-data-tables

Needs `pip install ironcalc` (0.8.3 publishes a cp311 wheel — no Rust toolchain
and no maturin, contrary to what this spike assumed before measuring). It is NOT
a dependency of this project and must not become one on the strength of a spike;
install it in a throwaway virtualenv so the gate keeps measuring the same tree.

THE ANSWER, measured 2026-09-09 on the 9.73 MB reference workbook: **no**, and
not even as a cross-check. It agrees on **92.03 %** of 302,108 formula cells and
gets **both** headline KPIs wrong — heating demand `Verification!I36` reads 0.0
against Excel's 80.99, primary energy `Verification!I55` reads 20.36 against
119.42, and the n50 0.6 -> 0.4 movement `recalc.py` records does not appear.
NOT because the write fails to propagate: it moves 417 cells across Summer,
Cooling, Heating and Verification. The KPI stays 0.0 because it was 0.0.
Two root causes, both inside the monthly energy balance: `Ground!E200` yields
`#VALUE!` and takes the ISO 13370 ground term with it, and `Windows!AW23` yields
`""` where Excel has 2.63, collapsing the area-weighted gains through
`Windows!V10` and `Areas!Z35`. Wrong LOW, in both cases — a building that fails
would be reported as passing.

**And that is the transferable finding, not the 92 %.** An aggregate agreement
rate is not a safety property: 278,023 cells agreeing says nothing about the two
that the product sells, the same way this repository already knows an aggregate
recall@6 cannot see a swap. Any future engine cross-check must assert on the
KPIs by name before it reports a percentage.

THREE PROPERTIES OF IRONCALC THIS FILE EXISTS TO RECORD, all found the hard way:

1. **One `dataTable` formula refuses the whole workbook.** `load_from_xlsx`
   raises `Not Implemented Error: data table formulas`, and the reference file
   contains exactly ONE — `Variants!F10:L366`, a what-if table whose cells are
   already literal cached numbers. `--strip-data-tables` writes a derived copy
   without that single `<f>` element so the other 302,775 cells can be compared
   at all. The copy is a MEASURING INSTRUMENT, never an input to the platform,
   and it is written to a temporary directory rather than beside the original.

2. **`evaluate()` overflows the default stack.** On Windows it does not raise —
   the process dies with `0xC00000FD` (`STATUS_STACK_OVERFLOW`) and no
   traceback. The evaluator recurses over the dependency graph and PHPP's chains
   are deep. It is bounded, not cyclic: on a thread with a 64 MB stack the same
   call returns in ~7 s. Every evaluation here therefore runs on such a thread,
   which is also the finding — an embedder would have to do this too, and a
   library that aborts the process instead of raising is a different class of
   risk from a slow one.

3. **An agreement number is worthless without knowing the cells line up.**
   `get_all_cells()` returns a SHEET INDEX, and nothing guarantees it indexes
   `get_worksheets_properties()` in openpyxl's order. So the run first checks
   IronCalc's formula text against openpyxl's for every formula cell and reports
   the match rate; a comparison that starts from a scrambled mapping would
   otherwise produce a confident, meaningless percentage.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import tempfile
import threading
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: The stack `evaluate()` needs on the reference workbook. 8 MB (the default)
#: aborts the process; this is the first power of two that returns.
EVAL_STACK_BYTES = 64 * 1024 * 1024

#: Two cells do not agree this closely by accident, and 0.5 % is the engineering
#: tolerance the plan asks for beside it.
TIGHT = 1e-9
LOOSE = 0.005

_FUNCS = re.compile(r"\b([A-Z][A-Z0-9_.]{1,30})\s*\(")


def _rss_mb() -> float:
    try:
        import psutil  # type: ignore
        return round(psutil.Process().memory_info().rss / 1e6, 1)
    except Exception:  # noqa: BLE001
        return -1.0


def _is_error(value) -> bool:
    return isinstance(value, str) and value.startswith("#")


def strip_data_tables(src: Path, dst: Path) -> int:
    """Copy `src` to `dst` with every `<f t="dataTable" …/>` element removed.

    SAFE BECAUSE OF WHAT A DATA TABLE IS IN THE FILE. Excel stores the results of
    a what-if table as literal `<v>` numbers in the neighbouring cells; the
    `<f t="dataTable">` element sits in the corner cell and carries no value of
    its own (`<v/>`). Removing it leaves every number in the sheet exactly where
    it was and removes only the instruction to recompute them — which no other
    formula in the workbook depends on.

    Returns how many were removed, so a caller can refuse to trust a copy that
    silently changed nothing.
    """
    pattern = re.compile(rb'<f\s+t="dataTable"[^>]*/>')
    removed = 0
    with zipfile.ZipFile(src) as zin, \
            zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet"):
                data, n = pattern.subn(b"", data)
                removed += n
            zout.writestr(item, data)
    return removed


def _evaluate_on_a_big_stack(model) -> float:
    """`model.evaluate()`, on a thread with a stack deep enough to survive it.

    See the module docstring: the default stack does not raise, it kills the
    interpreter. Anything that goes wrong INSIDE the evaluation is captured and
    re-raised on the caller's thread so a real error still looks like one.
    """
    box: dict = {}

    def run() -> None:
        started = time.perf_counter()
        try:
            model.evaluate()
            box["seconds"] = time.perf_counter() - started
        except BaseException as exc:  # noqa: BLE001 — re-raised below
            box["error"] = exc

    previous = threading.stack_size(EVAL_STACK_BYTES)
    try:
        thread = threading.Thread(target=run)
        thread.start()
        thread.join()
    finally:
        threading.stack_size(previous)

    if "error" in box:
        raise box["error"]
    return box["seconds"]


def ironcalc_pass(book: Path) -> dict:
    """Load, evaluate, and return every formula cell IronCalc computed."""
    import ironcalc  # type: ignore

    before = _rss_mb()
    started = time.perf_counter()
    model = ironcalc.load_from_xlsx(str(book), "en", "UTC")
    load_s = time.perf_counter() - started
    after_load = _rss_mb()

    sheets = [s["name"] for s in model.get_worksheets_properties()]
    names = model.get_defined_name_list()
    cells = model.get_all_cells()

    evaluate_s = _evaluate_on_a_big_stack(model)

    computed: dict[tuple[str, int, int], object] = {}
    formulas: dict[tuple[str, int, int], str] = {}
    for sheet, row, col in cells:
        formula = model.get_cell_formula(sheet, row, col)
        if not formula:
            continue
        key = (sheets[sheet] if isinstance(sheet, int) else sheet, row, col)
        formulas[key] = formula
        computed[key] = model.get_cell_value(sheet, row, col)

    return {
        "load_s": round(load_s, 2),
        "evaluate_s": round(evaluate_s, 2),
        "rss_before_mb": before,
        "rss_after_load_mb": after_load,
        "rss_after_evaluate_mb": _rss_mb(),
        "sheets": len(sheets),
        "defined_names": len(names),
        "non_empty_cells": len(cells),
        "formula_cells": len(formulas),
        "_computed": computed,
        "_formulas": formulas,
    }


def excel_pass(book: Path) -> tuple[dict, dict]:
    """Excel's own cached values, and its formula text, by (sheet, row, column).

    The formulas are not decoration: they are what makes the sheet-index mapping
    checkable. Two loads, because openpyxl gives values OR formulas, never both.
    """
    import openpyxl
    cached: dict[tuple[str, int, int], object] = {}
    wb = openpyxl.load_workbook(book, data_only=True, read_only=True)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None:
                    cached[(ws.title, cell.row, cell.column)] = cell.value
    wb.close()

    formulas: dict[tuple[str, int, int], str] = {}
    wb = openpyxl.load_workbook(book, data_only=False, read_only=True)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, str) and v.startswith("="):
                    formulas[(ws.title, cell.row, cell.column)] = v
    wb.close()
    return cached, formulas


#: IronCalc re-renders a formula rather than echoing the file's bytes: it writes
#: Excel's implicit-intersection marker as a literal `@`, and it drops
#: parentheses Excel kept. Both are cosmetic, and comparing raw text scores them
#: as disagreement — 73.8 % raw against 99.9 % normalised on the reference file.
_COSMETIC = str.maketrans("", "", "@() 	")


def _normalised(formula: str) -> str:
    return formula.lstrip("=").strip().upper().translate(_COSMETIC)


def check_mapping(ours: dict, theirs: dict, sample: int) -> dict:
    """Do IronCalc and openpyxl agree on WHICH cell holds WHICH formula?

    THE ANTI-VACUITY CHECK, and every percentage below it is conditional on this
    one. `get_all_cells()` returns a SHEET INDEX and nothing promises it indexes
    `get_worksheets_properties()` in openpyxl's order; a scrambled mapping would
    still produce a tidy-looking agreement table, just about the wrong pairs of
    cells. So the run reports both rates — the raw one to show the difference is
    cosmetic, the normalised one as the actual check.
    """
    shared = [k for k in ours if k in theirs]
    raw = sum(1 for k in shared
              if ours[k].lstrip("=").strip() == theirs[k].lstrip("=").strip())
    disagreeing = [k for k in shared
                   if _normalised(ours[k]) != _normalised(theirs[k])]
    matched = len(shared) - len(disagreeing)
    return {
        "formula_cells_in_both": len(shared),
        "identical_raw_text": raw,
        "raw_rate": round(raw / len(shared), 4) if shared else None,
        "identical_normalised_text": matched,
        "rate": round(matched / len(shared), 4) if shared else None,
        "only_ironcalc_has_a_formula": len(ours) - len(shared),
        "only_openpyxl_has_a_formula": len(theirs) - len(shared),
        "examples_of_disagreement": [
            {"cell": f"{k[0]}!r{k[1]}c{k[2]}", "ironcalc": ours[k][:70],
             "openpyxl": theirs[k][:70]}
            for k in disagreeing[:sample]],
    }


def _agreement(ours, theirs) -> str:
    """tight | loose | mismatch | both_error | error_for_a_value | value_for_an
    _error | type | absent."""
    if theirs is None:
        # openpyxl reports a cached EMPTY STRING as None, and PHPP is full of
        # `IF(…,"")` guards — 94,561 formula cells on the reference workbook. An
        # engine that also produces blank there agrees; calling that "no data"
        # would throw away nearly a third of the sample.
        return "both_blank" if ours in (None, "") else "absent"
    ours_err, theirs_err = _is_error(ours), _is_error(theirs)
    if ours_err and theirs_err:
        return "both_error" if ours == theirs else "different_error"
    if ours_err:
        return "error_for_a_value"
    if theirs_err:
        return "value_for_an_error"
    if isinstance(ours, bool) != isinstance(theirs, bool):
        return "type"
    if isinstance(ours, (int, float)) and isinstance(theirs, (int, float)):
        a, b = float(ours), float(theirs)
        scale = max(abs(a), abs(b), 1.0)
        if abs(a - b) <= TIGHT * scale:
            return "tight"
        if abs(a - b) <= LOOSE * scale:
            return "loose"
        return "mismatch"
    if isinstance(ours, str) and isinstance(theirs, str):
        return "tight" if ours == theirs else "mismatch"
    return "type"


#: A verdict that says the two engines produced the same answer.
_AGREES = ("tight", "loose", "both_error", "both_blank")


def compare(computed: dict, formulas: dict, cached: dict, worst: int) -> dict:
    buckets: collections.Counter = collections.Counter()
    errors: collections.Counter = collections.Counter()
    by_function: dict[str, collections.Counter] = collections.defaultdict(
        collections.Counter)
    offenders: list[tuple[float, str, str, object, object]] = []

    for key, ours in computed.items():
        theirs = cached.get(key)
        verdict = _agreement(ours, theirs)
        buckets[verdict] += 1
        if _is_error(ours):
            errors[f"ironcalc {ours}"] += 1
        if _is_error(theirs):
            errors[f"excel {theirs}"] += 1
        for fn in set(_FUNCS.findall(formulas.get(key, ""))) or {"(no function)"}:
            by_function[fn][verdict] += 1
        if verdict == "mismatch" and isinstance(ours, (int, float)) \
                and isinstance(theirs, (int, float)):
            scale = max(abs(float(ours)), abs(float(theirs)), 1.0)
            offenders.append((abs(float(ours) - float(theirs)) / scale,
                              f"{key[0]}!r{key[1]}c{key[2]}",
                              formulas.get(key, "")[:90], ours, theirs))

    comparable = sum(v for k, v in buckets.items() if k != "absent")
    agreed = sum(buckets[k] for k in _AGREES)

    offenders.sort(reverse=True, key=lambda r: r[0])

    def disagreed(counter: collections.Counter) -> int:
        return sum(v for k, v in counter.items()
                   if k not in _AGREES and k != "absent")

    ranked = sorted(((fn, disagreed(c), sum(c.values()))
                     for fn, c in by_function.items() if disagreed(c)),
                    key=lambda r: -r[1])

    return {
        "cells_compared": comparable,
        "agreed": agreed,
        "agreement_rate": round(agreed / comparable, 4) if comparable else None,
        "buckets": dict(buckets),
        "error_values": dict(errors.most_common(15)),
        "functions_by_disagreement": [
            {"function": fn, "disagreed": bad, "cells_using_it": total,
             "rate": round(bad / total, 4)}
            for fn, bad, total in ranked[:25]],
        "worst_numeric_cells": [
            {"cell": c, "relative_error": round(e, 6), "ironcalc": o,
             "excel_cache": t, "formula": f}
            for e, c, f, o, t in offenders[:worst]],
    }


#: The one movement `phpp-graph/phpp/recalc.py` records from a real LibreOffice
#: run: n50 0.6 -> 0.4 moves heating demand 80.99 -> 80.08 kWh/(m²a).
#: `Ventilation!M23` is n50's input cell, and
#: `Verification!I36` is the heating demand the Variants sheet mirrors.
N50_CELL = ("Ventilation", 23, 13)      # M23
HEATING_CELL = ("Verification", 36, 9)  # I36
N50_AFTER = 0.4
EXPECTED_BEFORE, EXPECTED_AFTER = 80.99, 80.08


def lever_movement(book: Path) -> dict:
    """Write n50 = 0.4 and see whether the KPI moves the way LibreOffice moved it.

    THE PART THAT DECIDES WHETHER A THIRD OPINION IS WORTH ANYTHING. Agreement
    on a static recalculation says the engine can reproduce a cached sheet;
    reproducing a LEVER MOVEMENT says it models the dependency the platform
    actually sells. `evaluate_change` writes exactly this cell.

    Reports both values and the delta, and NEVER a verdict of "verified": a
    second engine agreeing is evidence about the engine, not about the building.

    AND IT COUNTS WHAT ELSE MOVED, because "the KPI did not move" has two very
    different causes and the first draft of this function could not tell them
    apart: an engine that cannot propagate a write at all, and an engine that
    propagates fine into a KPI which is already broken. Measured, it is the
    second — 417 cells change across Summer, Cooling, Heating and Verification,
    and the heating demand stays 0.0 because it was 0.0 before the write.
    """
    import ironcalc  # type: ignore
    model = ironcalc.load_from_xlsx(str(book), "en", "UTC")
    names = [s["name"] for s in model.get_worksheets_properties()]
    index = {name: i for i, name in enumerate(names)}
    cells = model.get_all_cells()

    _evaluate_on_a_big_stack(model)
    before = model.get_cell_value(index[HEATING_CELL[0]], HEATING_CELL[1],
                                  HEATING_CELL[2])
    n50_before = model.get_cell_value(index[N50_CELL[0]], N50_CELL[1],
                                      N50_CELL[2])
    everything = {k: model.get_cell_value(*k) for k in cells}

    model.update_cell_with_number(index[N50_CELL[0]], N50_CELL[1], N50_CELL[2],
                                  N50_AFTER)
    started = time.perf_counter()
    _evaluate_on_a_big_stack(model)
    after = model.get_cell_value(index[HEATING_CELL[0]], HEATING_CELL[1],
                                 HEATING_CELL[2])

    moved = [k for k in cells if model.get_cell_value(*k) != everything[k]]
    sheets_that_moved = collections.Counter(names[k[0]] for k in moved)

    out = {
        "n50_before": n50_before,
        # READ BACK, not the constant that was written: a write that silently
        # did nothing would otherwise be reported as a write that worked.
        "n50_after": model.get_cell_value(index[N50_CELL[0]], N50_CELL[1],
                                          N50_CELL[2]),
        "heating_demand_before": before,
        "heating_demand_after": after,
        "cells_that_moved": len(moved),
        "sheets_that_moved": dict(sheets_that_moved.most_common(8)),
        "re_evaluate_s": round(time.perf_counter() - started, 2),
        "libreoffice_recorded": f"{EXPECTED_BEFORE} -> {EXPECTED_AFTER}",
    }
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        out["delta"] = round(float(after) - float(before), 4)
        out["matches_libreoffice_within_0.01"] = (
            abs(float(before) - EXPECTED_BEFORE) < 0.01
            and abs(float(after) - EXPECTED_AFTER) < 0.01)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workbook",
                    default=str(REPO / "testdata" / "phpp" /
                                "PHPP_EN_V10.6_Variants_AKTUELL.xlsx"))
    ap.add_argument("--strip-data-tables", action="store_true",
                    help="measure a derived copy without the `dataTable` formula "
                         "IronCalc refuses to load")
    ap.add_argument("--worst", type=int, default=10,
                    help="how many disagreeing numeric cells to print")
    args = ap.parse_args()

    book = Path(args.workbook)
    report: dict = {"workbook": book.name,
                    "workbook_mb": round(book.stat().st_size / 1e6, 2)}

    scratch = Path(tempfile.mkdtemp(prefix="x71_"))
    measured = book
    if args.strip_data_tables:
        derived = scratch / (book.stem + ".no_data_tables.xlsx")
        removed = strip_data_tables(book, derived)
        report["data_tables_removed"] = removed
        if not removed:
            report["note"] = ("no dataTable formula was found; the derived copy "
                              "is byte-identical and buys nothing")
        measured = derived

    try:
        run = ironcalc_pass(measured)
    except ImportError:
        report["ironcalc"] = "not installed — `pip install ironcalc`"
        print(json.dumps(report, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        report["ironcalc_refused"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(report, indent=2))
        return 0

    computed = run.pop("_computed")
    formulas = run.pop("_formulas")
    report["ironcalc"] = run

    # Values and formulas come from the ORIGINAL, never the derived copy: the
    # question is agreement with the customer's own file.
    started = time.perf_counter()
    cached, their_formulas = excel_pass(book)
    report["excel"] = {"cells_with_a_cached_value": len(cached),
                       "cells_with_a_formula": len(their_formulas),
                       "read_s": round(time.perf_counter() - started, 2)}
    report["mapping_check"] = check_mapping(formulas, their_formulas, 5)
    report["agreement"] = compare(computed, formulas, cached, args.worst)

    # A second model, deliberately: the one above has been walked cell by cell
    # and a lever test that shared it would be measuring whatever that walk left
    # behind rather than a fresh load.
    del computed, formulas, cached, their_formulas
    try:
        report["lever_movement"] = lever_movement(measured)
    except Exception as exc:  # noqa: BLE001
        report["lever_movement"] = f"{type(exc).__name__}: {exc}"

    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
