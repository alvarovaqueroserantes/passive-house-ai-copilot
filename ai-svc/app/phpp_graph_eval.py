"""Graph-recalc final evaluation — the authoritative exact-PHPP oracle.

The Platform engine is a fast ~0-3% surrogate for "what-if" exploration.  The FINAL,
authoritative answer for a proposed design must come from re-running the actual
PHPP workbook's formulas.  This module does that step:

    1. Copy the source workbook (never mutate the original).
    2. Write each design change into the copy — resolving every target cell from
       the workbook's own ``defined_names`` (file-agnostic, no hard-coded coords).
    3. LibreOffice-recalculate the copy and read back the exact ``Output_*`` KPIs.

Nothing here is trusted until it is *verified*.  Before any what-if number is
reported, the **unmodified** workbook is recalculated and its KPIs are checked
against the values Excel itself last cached.  If the two disagree, this file's
formulas are not reproducible outside Excel and every downstream number would be
a guess dressed as a measurement — so the result is ``status == "unverified"``
and carries no KPIs at all.  This gate is not defensive decoration: it exists
because LibreOffice silently *echoes* Excel's cache unless forced to recalculate,
which once made this module return 0.0 for every KPI while reporting "exact".

Only two things are trusted to be stable across PHPP localisations: the *named
range names* (e.g. ``Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel``)
and the *layer-table structure* of the ``U-values`` assembly blocks.  Everything
else is resolved at runtime.

Licence / honesty guardrails
----------------------------
- Missing records degrade to ``not_writable`` with a human action string — never
  a fabricated number.
- U-value levers (``wall_u``/``roof_u``/``floor_u``) are not written as scalars;
  PHPP computes U from layer builds, so we solve for the insulation-layer
  *thickness* (U = 1 / ΣR, R = d/λ) and write that cell.
- ``window_uw`` / ``glazing_g`` are *outcomes*, not inputs: PHPP derives them from
  the chosen glazing/frame component records, so they refuse — but they refuse
  **constructively**, naming ``glazing_component`` / ``window_frame_component``
  (``kind: "component"``) and carrying that workbook's own certified option list.
  Those two levers take a component NAME, validated against the workbook's own
  dropdown, and are written through :mod:`app.component_select`.
- ``certification_standard`` / ``new_build_or_retrofit`` are the same kind of
  validated pick, but they change what the file is *checked against*, not what it
  demands — no KPI is in the selector's cone.  Any answer built on them has to say
  so, and the limits they move must be read from the recalculated copy through
  ``extra_coords`` rather than restated.  The two travel together: on a new-building
  file PHPP computes its EnerPHit options as blanks, so the option string exists
  only once the same change-set has relabelled the file a retrofit — *proven* by
  re-evaluating the guard's own condition against the value being written
  (``_eval_condition``), never by noticing that its input was touched — and it is
  then *evaluated from the workbook's own formula* (``_derived_options``), never
  typed.
"""
from __future__ import annotations

import math
import re
import shutil
import tempfile


def _i_env(name: str, default: int) -> int:
    import os
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
from functools import lru_cache
from pathlib import Path
from typing import Any

import openpyxl

from . import phpp_bridge
from .phpp_importer import _VALIDATION_OUTPUT_RANGES, _nr_cell_ref

# The lever vocabulary lives in ``app.lever_spec`` — a leaf contract module that
# imports nothing from this package and validates itself at import, so a malformed
# spec fails THIS import at process start rather than raising a KeyError inside a
# user's turn (D2). Rebinding under the private names keeps this module's own
# lookups and the read-only cross-module ones in ``toolkit`` / ``change_plan``
# resolving to the SAME objects.
from .lever_spec import INSULATION_HINTS as _INSULATION_HINTS
from .lever_spec import LEVER_SPECS as _LEVER_SPECS
from .lever_spec import ROLE_KEYWORDS as _ROLE_KEYWORDS

# ISO 6946 surface resistances used only when the workbook's own computed
# Rsi/Rse cells cannot be read (cached values missing).
_DEFAULT_RSI_RSE = {
    "wall": (0.13, 0.04),
    "roof": (0.10, 0.04),
    "floor": (0.17, 0.0),
}

# Insulation thickness clamp [mm] — sanity bounds for the thickness solve.
_MIN_THICKNESS_MM = 10.0
_MAX_THICKNESS_MM = 600.0


# ── Cell-reference helpers ─────────────────────────────────────────────────────

_REF_RE = re.compile(r"([A-Za-z]+)(\d+)")


def _parse_ref(ref: str) -> tuple[str | None, int | None]:
    """Split a ``Sheet!A1``-style cell ref into (column letters, row number)."""
    m = _REF_RE.match(ref)
    if not m:
        return None, None
    return m.group(1).upper(), int(m.group(2))


def _cell_rowcol(cell: str) -> tuple[int, int]:
    """``"R88"`` → ``(88, 18)`` — the ``(row, column-index)`` a sheet is indexed by."""
    from openpyxl.utils import column_index_from_string

    col, row = _parse_ref(cell)
    if col is None or row is None:
        raise ValueError(f"not a cell reference: {cell!r}")
    return row, column_index_from_string(col)


def _resolve(wb: "openpyxl.Workbook", name: str) -> list[tuple[str, str, str]]:
    """Resolve a named range to ``[(sheet, start_cell, end_cell), ...]``.

    Returns ``[]`` when the name does not exist in this workbook (file-agnostic
    degradation — the caller records ``not_writable``).
    """
    try:
        dn = wb.defined_names[name]
    except (KeyError, AttributeError):
        return []
    out: list[tuple[str, str, str]] = []
    for sheet, coord in dn.destinations:
        parts = coord.replace("$", "").split(":")
        start = parts[0]
        end = parts[1] if len(parts) > 1 else start
        out.append((sheet, start, end))
    return out


def _to_fraction(value: Any) -> float | None:
    """Coerce a heat-recovery efficiency to a 0-1 fraction (accepts 0-100 %)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if 1.0 < v <= 100.0:
        v /= 100.0
    return max(0.0, min(1.0, v))


# ── Write strategies ───────────────────────────────────────────────────────────


def _mirror_source(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                   sheet: str, cell: str, depth: int = 4) -> tuple[str, str]:
    """Follow a pass-through chain to the cell that actually holds the input.

    .. deprecated::
       Superseded by :func:`app.resolve_input.resolve_input`, which this function
       now delegates to.  It is kept as a thin adapter because its ``(sheet, cell)``
       signature has callers, but the *rule* lives in one place now.

       The old rule stopped one hop short and it mattered: n50 resolved to
       ``Variants!E839``, a locked mirror formula, instead of ``Variants!G839``
       (0.6, an unlocked literal).  ``resolve_input`` adds the missing
       ``INDEX(<range>, <ref ±k>)`` selector hop, and returns the *original* cell
       rather than a guess whenever the chain is ambiguous.
    """
    from .resolve_input import WorkbookNodes, resolve_input, split_coord

    result = resolve_input(WorkbookNodes(wb, wb_cached), f"{sheet}!{cell}",
                           max_hops=depth)
    target = result.get("write_target")
    if not target:
        return sheet, cell
    t_sheet, t_cell = split_coord(target)
    if t_sheet not in wb.sheetnames:
        return sheet, cell
    return t_sheet, t_cell


def _is_formula_cell(wb: "openpyxl.Workbook", sheet: str, cell: str) -> str | None:
    """The formula text at ``sheet!cell``, or ``None`` when it holds no formula."""
    try:
        v = wb[sheet][cell].value
    except (KeyError, ValueError, TypeError):
        return None
    return v if isinstance(v, str) and v.startswith("=") else None


def _safe_set(wb: "openpyxl.Workbook", sheet: str, cell: str, value: Any, *,
              unit: str | None = None) -> str | None:
    """Write ``value`` at ``sheet!cell`` unless that cell holds a formula (D13).

    D13 is the load-bearing rule of the whole write path: **never write a constant
    over a formula cell**.  Excel would allow it; doing it to ``Variants!E839``
    deletes the active-variant mirror and decouples the entire variant mechanism
    from the workbook, for every variant, not just the one being edited.  Every
    write strategy in this module goes through here, so the guarantee is
    structural rather than a rule each strategy has to remember.

    ``unit`` is the physical unit of THIS cell, passed by the strategy that knows
    what it wrote, and journalled beside the values. It is not the lever's unit:
    ``wall_u`` takes a U-value in W/(m²K) and writes a thickness in mm. A caller
    that does not know the cell's unit passes none, and the entry carries none.

    Returns ``None`` on success, or the refusal reason (with the formula quoted).
    """
    formula = _is_formula_cell(wb, sheet, cell)
    if formula is not None:
        return (f"refused: {sheet}!{cell} holds a formula ({formula}) — writing a "
                f"constant over it would delete it (D13)")
    try:
        before = wb[sheet][cell].value
        wb[sheet][cell] = value
    except (KeyError, ValueError) as exc:
        return f"refused: {sheet}!{cell} is not writable ({exc})"
    # Keep a structured, per-workbook write journal.  The human-readable
    # ``detail`` strings are useful for the model, but they are not evidence:
    # a number embedded in prose cannot be opened back to the cell that changed
    # it.  Every write strategy funnels through this function, so recording here
    # covers scalar, component, column, area and insulation writes uniformly.
    journal = getattr(wb, "_arx_write_log", None)
    if journal is None:
        journal = []
        setattr(wb, "_arx_write_log", journal)
    entry = {"coordinate": f"{sheet}!{cell}", "before": before, "after": value}
    if unit is not None:
        entry["unit"] = unit
    journal.append(entry)
    return None


def _write_scalar(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                  names: list[str], value: Any) -> tuple[bool, str | None]:
    """Write ``value`` into the true input cell behind the first resolvable name.

    Routes through :func:`app.resolve_input.resolve_write`, so the write lands on
    the resolved *leaf* of the input chain rather than one hop short of it, and is
    refused outright if that leaf turns out to hold a formula.
    """
    from .resolve_input import WorkbookNodes, resolve_write, split_coord

    nodes = WorkbookNodes(wb, wb_cached)
    refusals: list[str] = []
    for name in names:
        for sheet, start, _end in _resolve(wb, name):
            origin = f"{sheet}!{start}"
            decision = resolve_write(nodes, origin)
            target = decision.get("target")
            if not decision.get("allowed") or not target:
                refusals.append(f"{origin}: {decision.get('reason') or 'not writable'}")
                continue
            tgt_sheet, tgt_cell = split_coord(target)
            if tgt_sheet not in wb.sheetnames:
                refusals.append(f"{origin}: resolved to {target}, which is not a sheet "
                                f"in this workbook")
                continue
            err = _safe_set(wb, tgt_sheet, tgt_cell, value)
            if err is not None:
                refusals.append(f"{origin}: {err}")
                continue
            where = target
            if target != origin:
                where += f" (input behind {origin}"
                under = decision["resolution"].get("resolved_under") or {}
                if under:
                    where += ", resolved under " + ", ".join(
                        f"{k}={v!r}" for k, v in sorted(under.items()))
                where += ")"
            return True, f"{where} = {value}"
    return False, "; ".join(refusals) or None


def _write_column(wb: "openpyxl.Workbook", names: list[str], value: Any) -> tuple[bool, str | None]:
    """Write ``value`` to every *populated* row of the first resolvable column range.

    PHPP input columns span many rows (one per window); only rows that already
    carry an entry are touched so we don't create phantom rows.  If the column is
    empty, the first cell is written so the lever still has an effect.

    Formula rows are skipped, not overwritten (D13, via :func:`_safe_set`) — a
    populated row in a PHPP input column is sometimes a mirror of another sheet,
    and the old rule ("has a value, therefore write it") would have deleted it.
    """
    for name in names:
        for sheet, start, end in _resolve(wb, name):
            try:
                ws = wb[sheet]
                col, first_row = _parse_ref(start)
                _c, last_row = _parse_ref(end)
                if col is None or first_row is None or last_row is None:
                    continue
                written = 0
                skipped = 0
                for r in range(first_row, last_row + 1):
                    cell = f"{col}{r}"
                    if ws[cell].value not in (None, ""):
                        if _safe_set(wb, sheet, cell, value) is None:
                            written += 1
                        else:
                            skipped += 1
                if written == 0 and _safe_set(wb, sheet, start, value) is None:
                    written = 1
                if written == 0:
                    continue
                detail = f"{sheet}!{col}{first_row}:{col}{last_row} ({written} rows) = {value}"
                if skipped:
                    detail += f"; {skipped} formula rows left untouched (D13)"
                return True, detail
            except (KeyError, ValueError):
                continue
    return False, None


def _write_area_scale(wb: "openpyxl.Workbook", names: list[str], scale: Any) -> tuple[bool, str | None]:
    """Scale window width/height columns by ``sqrt(scale)`` (preserves aspect ratio).

    Only numeric cells are scaled; formula cells are left untouched so a dropdown-
    driven workbook is not corrupted.
    """
    try:
        factor = math.sqrt(max(float(scale), 0.0))
    except (TypeError, ValueError):
        return False, None
    if factor == 0.0:
        return False, None
    total = 0
    for name in names:
        for sheet, start, end in _resolve(wb, name):
            ws = wb[sheet]
            col, first_row = _parse_ref(start)
            _c, last_row = _parse_ref(end)
            if col is None or first_row is None or last_row is None:
                continue
            for r in range(first_row, last_row + 1):
                cell = f"{col}{r}"
                cur = ws[cell].value
                if isinstance(cur, (int, float)) and not isinstance(cur, bool):
                    if _safe_set(wb, sheet, cell, cur * factor) is None:
                        total += 1
    return total > 0, f"scaled {total} dimension cells by x{round(factor, 6)}"


# ── slots that break a workbook ───────────────────────────────────────────────
# A component lever writes every slot its dropdown validates (one per window
# type on the Variants sheet). Measured on the reference workbook (2026-08-21),
# frame 52ud-PH-RAHMEN written slot by slot: Variants!G605 (type 1, T&T) gives
# heating -18.76 kWh/(m²a); G632 (type 4) -3.58; G623 (type 3) no effect; and
# G614 (type 2, whose current frame is a FIXED "F" pane) turns heating, load
# and overheating unreadable — the -99.06 PER artifact that reached three real
# answers. Four tests, five dead recalculations, one slot. So a slot that is
# proven to break is remembered per file and skipped up front, and a variant
# that breaks is diagnosed slot by slot (in parallel) and re-measured without
# the culprit — a measurement with a named exception instead of a dead end.
#
# (str(path), signature, option_list) -> {coord: {"current", "broken_kpis", "values"}}
#
# Per VALUE, not per slot (2026-08-23). The memory used to say "G614 breaks" and
# skip it for every frame thereafter, which made a measurement depend on what
# the process had seen before: test 7's package writes "09ud-Enersign" to all
# four slots and recalculates cleanly (heating 25.51 — the number in the
# transcript), but after a rescue test had taught the cache that G614 broke
# with 52ud-PH-RAHMEN, the very same package was written to three slots and
# measured 26.03. Two exact numbers for one request is one too many. A slot is
# now skipped up front only for a value it is PROVEN to break with; a new value
# is written everywhere and, if it breaks, diagnosed and remembered on its own.
_BREAKING_SLOTS: dict[tuple, dict[str, dict]] = {}

#: Sheets scanned for cells that go unreadable after a change — the ones a
#: window/envelope write flows through on its way to the KPIs.
BREAK_SCAN_SHEETS: tuple[str, ...] = (
    "Windows", "Areas", "Heating", "Heating load", "Summer", "Ventilation",
    "PER", "Verification",
)


def _file_prefix(source_path: Any) -> tuple | None:
    """``(resolved path, (mtime_ns, size))`` — the part of a slot key that is the FILE.

    Resolved, so the same file reached through a relative path and an absolute one
    shares one verdict (a probe found the cache split that way). The signature is
    the invalidation: an edited workbook is a different workbook, and every verdict
    about it is void.
    """
    try:
        p = Path(str(source_path)).resolve()
        st = p.stat()
        return (str(p), (st.st_mtime_ns, st.st_size))
    except OSError:
        return None


def _slot_key(source_path: Any, option_list: str) -> tuple | None:
    prefix = _file_prefix(source_path)
    return (*prefix, option_list) if prefix else None


def _value_key(value: Any) -> str:
    """The identity a REMEMBERED value is matched on.

    It is deliberately ``component_select._norm`` and nothing else — the key
    Excel's own list validation compares on, and the one
    :func:`app.component_select.check_option` resolves a caller's spelling to
    before ``_write_component`` writes the catalogue's spelling back.  That makes
    the rule exact in both directions: two spellings that resolve to ONE catalogue
    entry must share one memory entry, and two that resolve to DIFFERENT entries
    must never.  Anything looser would skip a slot for a component it was never
    proven to break — the defect the per-VALUE memory exists to remove.

    Anything stricter is what shipped, and it was measured (2026-08-31): the
    memory is WRITTEN with the catalogue's spelling (``_remember_breaking`` is
    handed ``info["value"]``, i.e. ``check["value"]``) and was READ with the raw
    caller's, under plain ``str(value)`` equality.  So a lookup for
    ``'05ud-energsign'`` — which is how this very workbook spells it in
    ``Variants!I604``, against ``'05ud-Energsign'`` in ``Components!ACG17``, the
    inconsistency ``check_option``'s own docstring cites — missed a slot already
    proven to destroy the model, and the write went ahead into it.
    """
    from .component_select import _norm   # one definition, no drift by construction

    return _norm(value)


def breaking_slots(source_path: Any, option_list: str, value: Any = None) -> dict[str, dict]:
    """Slots already proven to break this workbook for ``option_list`` writes.

    With ``value``: only the slots proven to break with THAT value (what a write
    may skip up front), matched through :func:`_value_key`. Without it: every slot
    that has broken with any value, each carrying the ``values`` it broke with
    (what a catalogue listing shows).

    ``values`` holds the CATALOGUE's spellings, never the normalised keys: it is
    surfaced to the model as ``list_component_options``' ``breaks_with``, and a
    case-folded component name there would be a name no catalogue offers.
    """
    key = _slot_key(source_path, option_list)
    known = _BREAKING_SLOTS.get(key) if key else None
    if not known:
        return {}
    if value is None:
        return {c: dict(v) for c, v in known.items()}
    want = _value_key(value)
    return {c: dict(v) for c, v in known.items()
            if want in {_value_key(x) for x in (v.get("values") or ())}}


def _remember_breaking(source_path: Any, option_list: str, slots: dict[str, dict],
                       value: Any = None) -> None:
    key = _slot_key(source_path, option_list)
    if not (key and slots):
        return
    store = _BREAKING_SLOTS.setdefault(key, {})
    for coord, info in slots.items():
        entry = store.setdefault(coord, {"values": []})
        entry.update({k: v for k, v in info.items() if k != "values"})
        vals = entry.setdefault("values", [])
        # Deduped on the normalised key, stored in the spelling first seen — so a
        # second write of the same component under another case adds nothing, and
        # what a listing shows stays a name the catalogue actually offers.
        if value is not None and _value_key(value) not in {_value_key(v) for v in vals}:
            vals.append(str(value))


def breaking_snapshot(source_path: Any) -> dict[str, Any]:
    """Everything this process has proven about ``source_path``, serialisable.

    ``{"signature": [mtime_ns, size], "lists": {option_list: {coord: entry}}}``.
    The counterpart of :func:`seed_breaking`: the memory is a module global and a
    ``ProcessPoolExecutor`` worker is a different process, so a verdict has to
    TRAVEL to reach the code that writes the workbook.
    """
    prefix = _file_prefix(source_path)
    if not prefix:
        return {}
    return {
        "signature": list(prefix[1]),
        "lists": {k[2]: {c: dict(v) for c, v in slots.items()}
                  for k, slots in _BREAKING_SLOTS.items() if k[:2] == prefix},
    }


def seed_breaking(source_path: Any, snapshot: dict[str, Any]) -> None:
    """Make ``snapshot`` this process's WHOLE memory for ``source_path``.

    Replace, not merge: a worker's memory must be exactly what it was handed, or
    the up-front skip becomes a function of how the pool happened to start.  That
    is not hypothetical — ``ProcessPoolExecutor``'s default context is ``spawn`` on
    Windows (a child's globals start empty) and ``fork`` on Linux (a child inherits
    whatever the parent held when the pool started), so the same call could skip a
    slot on one platform and write into it on the other.

    The signature is checked, not assumed: a snapshot of a workbook that has since
    changed is void, exactly as the in-process key would be.
    """
    prefix = _file_prefix(source_path)
    if not prefix:
        return
    for key in [k for k in _BREAKING_SLOTS if k[:2] == prefix]:
        del _BREAKING_SLOTS[key]
    if tuple(snapshot.get("signature") or ()) != tuple(prefix[1]):
        return
    for option_list, slots in (snapshot.get("lists") or {}).items():
        _BREAKING_SLOTS[(*prefix, option_list)] = {c: dict(v) for c, v in slots.items()}


def _unreadable_cells(baseline_scan: frozenset, variant_scan: frozenset) -> dict[str, Any]:
    """Cells numeric in the baseline that the change made non-numeric, per sheet."""
    lost = sorted(baseline_scan - variant_scan)
    by_sheet: dict[str, int] = {}
    first: dict[str, list[str]] = {}
    for coord in lost:
        sheet = coord.split("!", 1)[0]
        by_sheet[sheet] = by_sheet.get(sheet, 0) + 1
        if len(first.setdefault(sheet, [])) < 6:
            first[sheet].append(coord)
    return {"count": len(lost), "by_sheet": by_sheet, "first_by_sheet": first}


def _conditional_options(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                         options: dict) -> list[dict[str, str]]:
    """Option-list cells that are BLANK on this file because their OWN formula is
    conditional — the workbook's own reason a legal-looking choice is not offered.

    ``Data!A125`` is ``=IF(Verification!AC9=1,"","22-"&C124&" (Energy demand
    method)")``: on a new-building file it evaluates to ``""``, so the EnerPHit
    options simply are not in the list, and a refusal that only said "not one of
    the 3 options" would send the caller looking for a spelling mistake that does
    not exist. Quoting the guard formula turns the refusal into the next step. The
    strings themselves are never *invented*; the one case in which they are
    EVALUATED from the workbook's own formula is :func:`_derived_options`, and it
    requires this same change-set to have already written a cell the guard reads.
    """
    src = (options or {}).get("source") or {}
    sheet, ref = src.get("sheet"), src.get("ref")
    if not sheet or not ref or sheet not in wb.sheetnames:
        return []
    try:
        block = wb[sheet][ref]
    except (KeyError, ValueError, TypeError):
        return []
    rows = block if isinstance(block, tuple) else ((block,),)
    out: list[dict[str, str]] = []
    for row in rows:
        for cell in (row if isinstance(row, tuple) else (row,)):
            formula = cell.value
            if not isinstance(formula, str) or not formula.startswith("="):
                continue
            try:
                cached = wb_cached[sheet][cell.coordinate].value
            except (KeyError, ValueError, TypeError):
                cached = None
            if cached in (None, ""):
                out.append({"cell": f"{sheet}!{cell.coordinate}",
                            # ``formula`` is the display copy that goes into a
                            # refusal; ``expression`` is the whole thing, because
                            # a truncated formula must never be evaluated.
                            "formula": formula[:160],
                            "expression": formula})
    return out


# ── an option string this file computes only once a condition holds ────────────
#
# Test 7 (2026-08-21, conversation 787d964f7cff) turn 3: "check it against the
# EnerPHit component method instead of Classic". On a NEW-BUILDING file PHPP does
# not offer EnerPHit — ``Data!A124/A125`` are
# ``=IF(Verification!AC9=1,"","21-"&C124 &" (Component method)")`` and evaluate to
# ``""``, so the validation list holds three strings and the fourth cannot be
# matched against anything. B2a refused, correctly, and named
# ``new_build_or_retrofit`` as the step before it. But that step could not be
# taken: a what-if cannot be chained onto another (openpyxl cannot re-open a
# LibreOffice-produced workbook), and the option string only exists after the
# retrofit copy has been recalculated.
#
# The way through is ONE change-set that writes both cells. The option is then not
# "reconstructed" in the sense the refusal warns about — it is EVALUATED from the
# workbook's own formula: the literal pieces of the branch the guard will take
# (``"21-"``, ``" (Component method)"``) and the cached value of every cell it
# concatenates (``Data!C124`` = ``"EnerPHit"``, itself a formula that can read
# ``"EnerPHit+i"`` on an interior-insulated file). Nothing is hard-coded, and the
# derivation only runs when this same change-set has ALREADY written a cell the
# guard's condition reads — for the reference file, ``Verification!T9`` two hops
# up from ``Verification!AC9 = VALUE(LEFT(T9,1))``.

#: String literals, so a ``"A1"`` inside a formula is never read as a reference.
_FORMULA_STRING_RE = re.compile(r'"(?:[^"]|"")*"')

#: A cell reference with an optional sheet prefix, in formula text.
_FORMULA_REF_RE = re.compile(
    r"(?:(?:'(?P<quoted>[^']+)'|(?P<sheet>[A-Za-z_][A-Za-z0-9_.]*))!)?"
    r"\$?(?P<col>[A-Za-z]{1,3})\$?(?P<row>\d{1,7})(?![\w!(])")

#: How far a guard's condition is followed towards the cells a lever writes.
#: ``Data!A124`` → ``Verification!AC9`` → ``Verification!T9`` is two hops; four
#: is slack for a file that mirrors the selector once or twice more.
_GUARD_DEPTH = 4
_GUARD_CAP = 80


def _split_top(expr: str, sep: str) -> list[str]:
    """Split ``expr`` on ``sep`` at bracket depth 0, respecting Excel's quoting."""
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = False
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            buf.append(ch)
            if ch == '"':
                if i + 1 < len(expr) and expr[i + 1] == '"':
                    buf.append('"')
                    i += 1
                else:
                    quote = False
        elif ch == '"':
            quote = True
            buf.append(ch)
        elif ch in "([":
            depth += 1
            buf.append(ch)
        elif ch in ")]":
            depth -= 1
            buf.append(ch)
        elif ch == sep and depth == 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return out


def _formula_refs(expr: str, default_sheet: str) -> list[str]:
    """The ``Sheet!A1`` coordinates a formula fragment reads, string literals removed."""
    body = _FORMULA_STRING_RE.sub(" ", expr or "")
    out: list[str] = []
    for m in _FORMULA_REF_RE.finditer(body):
        sheet = m.group("quoted") or m.group("sheet") or default_sheet
        coord = f"{sheet}!{m.group('col').upper()}{m.group('row')}"
        if coord not in out:
            out.append(coord)
    return out


def _guard_branch(formula: str) -> tuple[str, str] | None:
    """``=IF(cond,"",<x>)`` → ``(cond, <x>)`` — the branch that is not empty.

    ``None`` for anything else: a guard this module cannot read is a guard it
    must not act on.
    """
    body = (formula or "").strip()
    if body.startswith("="):
        body = body[1:].strip()
    if not body.upper().startswith("IF(") or not body.endswith(")"):
        return None
    args = _split_top(body[3:-1], ",")
    if len(args) < 3:
        return None
    cond, rest = args[0].strip(), [a.strip() for a in args[1:3]]
    live = [a for a in rest if a not in ('""', "''", "")]
    if len(live) != 1 or not cond:
        return None
    return cond, live[0]


def _eval_concat(expr: str, default_sheet: str, value_of) -> str | None:
    """Evaluate ``"21-"&C124&" (Component method)"`` — literals + cached values.

    ``None`` when any piece is something other than a string literal or a cell
    reference this workbook has a cached value for. Half an option string is not
    an option string.
    """
    out: list[str] = []
    for raw in _split_top(expr, "&"):
        piece = raw.strip()
        if not piece:
            return None
        if piece.startswith('"') and piece.endswith('"') and len(piece) >= 2:
            out.append(piece[1:-1].replace('""', '"'))
            continue
        m = _FORMULA_REF_RE.fullmatch(piece)
        if m is None:
            return None
        sheet = m.group("quoted") or m.group("sheet") or default_sheet
        value = value_of(sheet, f"{m.group('col').upper()}{m.group('row')}")
        if value is None or value == "":
            return None
        if isinstance(value, float) and value.is_integer():
            value = int(value)          # Excel's & of 21.0 is "21", not "21.0"
        out.append(str(value))
    return "".join(out)


# ── evaluating the guard, not merely noticing that its input was written ───────
#
# The C2 review (test 7, conversation 787d964f7cff) reproduced the hole this
# closes.  The first cut's gate was "the change-set wrote a cell the condition
# reads", so ``{"new_build_or_retrofit": "1-New building", "certification_standard":
# "22-EnerPHit (Energy demand method)"}`` — a write of the value the file ALREADY
# holds — passed it, and an EnerPHit string landed in ``Verification!T11`` of a
# NEW-BUILDING file.  PHPP itself flags that state (``W11 = IF(AND(AC9=1,AC11=2),
# "EnerPHit is only possible for retrofits","")``) and ``Z36 = INDEX(AL36:AT36,1,
# $AC$11*2)`` would then have served ``K36 = 25`` as an exact EnerPHit limit: a
# true number on a false cause, which is the whole class ``check_option`` exists
# to prevent.
#
# So the condition is now RE-EVALUATED against the values this change-set writes,
# and an option is derived only when the guard comes out FALSE — i.e. the workbook
# will take the branch that produces the string.  Anything this evaluator cannot
# read is ``_UNKNOWN`` and derives nothing: a guard we cannot evaluate is a guard
# we must not act on.

#: "not evaluable here" — never a value, and never quietly a blank.
_UNKNOWN: Any = object()

#: Excel's comparison operators, longest first so ``<>`` is not read as ``<``.
_CMP_OPS = ("<>", "<=", ">=", "=", "<", ">")

#: A whole-expression function call, e.g. ``VALUE(LEFT(T9,1))``.
_CALL_RE = re.compile(r"([A-Za-z][A-Za-z0-9_.]*)\((.*)\)", re.S)

#: A numeric literal in formula text.
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")


def _balanced(expr: str) -> bool:
    """``expr`` opens and closes every bracket it uses, outside string literals."""
    depth = 0
    quote = False
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            if ch == '"':
                if i + 1 < len(expr) and expr[i + 1] == '"':
                    i += 1
                else:
                    quote = False
        elif ch == '"':
            quote = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not quote


def _split_cmp(expr: str) -> tuple[str, str, str] | None:
    """``AC9=1`` → ``("AC9", "=", "1")`` — the one comparison at bracket depth 0."""
    depth = 0
    quote = False
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            if ch == '"':
                if i + 1 < len(expr) and expr[i + 1] == '"':
                    i += 1
                else:
                    quote = False
        elif ch == '"':
            quote = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and i > 0:
            for op in _CMP_OPS:
                if expr.startswith(op, i):
                    return expr[:i], op, expr[i + len(op):]
        i += 1
    return None


def _as_text(value: Any) -> str:
    """Excel's text of a value — ``21.0`` concatenates as ``"21"``, not ``"21.0"``."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return "" if value is None else str(value)


def _as_number(value: Any) -> float | None:
    """``value`` as a number, or ``None`` — a numeric *string* is not a number here,
    because Excel's ``"2"=2`` is FALSE and this module must not be laxer."""
    if isinstance(value, bool) or value is _UNKNOWN:
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _compare(left: Any, op: str, right: Any) -> Any:
    """Excel's comparison, or ``_UNKNOWN`` when this module cannot honestly answer.

    Text compares case-insensitively (Excel's rule).  A number against text is
    answered only for ``=``/``<>``.  A blank reads as ``""`` beside text and is
    REFUSED beside a number: coercing an empty cell to 0 is exactly how ``AC9=1``
    would come out False on a file whose ``AC9`` nobody could read — and a false
    "the guard is off" is the failure this evaluator was written to stop.
    """
    if left is _UNKNOWN or right is _UNKNOWN:
        return _UNKNOWN
    if left is None and isinstance(right, str):
        left = ""
    if right is None and isinstance(left, str):
        right = ""
    ln, rn = _as_number(left), _as_number(right)
    if ln is not None and rn is not None:
        a, b = ln, rn
    elif isinstance(left, str) and isinstance(right, str):
        a, b = left.casefold(), right.casefold()
    elif isinstance(left, bool) and isinstance(right, bool):
        a, b = left, right
    elif (ln is not None and isinstance(right, str)) or \
            (rn is not None and isinstance(left, str)):
        return {"=": False, "<>": True}.get(op, _UNKNOWN)
    else:
        return _UNKNOWN
    return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b,
            ">": a > b, ">=": a >= b}[op]


def _call_fn(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook", name: str,
             args: list[str], default_sheet: str, overrides: dict[str, Any],
             depth: int) -> Any:
    """The handful of functions PHPP's own option guards use — nothing more.

    ``Verification!AC9`` is ``=VALUE(LEFT(T9,1))``: decoding the leading digit of a
    selector string is how this workbook turns ``"2-Retrofit"`` into the ``2`` its
    guards compare against, so those two plus the boolean connectives are the
    entire reason this exists.  Everything else is ``_UNKNOWN``.
    """
    def ev(arg: str) -> Any:
        return _eval_value(wb, wb_cached, arg, default_sheet, overrides, depth)

    if name in ("AND", "OR"):
        vals = [ev(a) for a in args]
        bools = [v for v in vals if isinstance(v, bool)]
        unknown = sum(1 for v in vals if v is _UNKNOWN)
        if not vals or len(bools) + unknown != len(vals):
            return _UNKNOWN                     # something that is not a truth value
        decisive = name == "OR"
        if any(b is decisive for b in bools):
            return decisive                     # Excel decides on it, so may we
        return _UNKNOWN if unknown else not decisive
    if name == "NOT" and len(args) == 1:
        v = ev(args[0])
        return (not v) if isinstance(v, bool) else _UNKNOWN
    if name == "VALUE" and len(args) == 1:
        v = ev(args[0])
        if isinstance(v, bool) or v is _UNKNOWN:
            return _UNKNOWN
        if isinstance(v, (int, float)):
            return float(v)
        try:
            return float(str(v).strip())
        except (TypeError, ValueError):
            return _UNKNOWN
    if name in ("LEFT", "RIGHT") and 1 <= len(args) <= 2:
        v = ev(args[0])
        n = ev(args[1]) if len(args) == 2 else 1.0
        if v is _UNKNOWN or _as_number(n) is None:
            return _UNKNOWN
        count = int(_as_number(n) or 0)
        if count < 0:
            return _UNKNOWN
        text = _as_text(v)
        if name == "LEFT":
            return text[:count]
        return text[len(text) - count:] if count else ""
    return _UNKNOWN


def _eval_value(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook", expr: str,
                default_sheet: str, overrides: dict[str, Any],
                depth: int = 0) -> Any:
    """Evaluate a formula fragment against ``overrides`` — this change-set's writes.

    A deliberately tiny evaluator: literals, ``&``, one comparison, the functions in
    :func:`_call_fn`, and cell references resolved through :func:`_cell_value`.  It
    exists for ONE question — *will this guard be false after the write?* — and it
    answers "I cannot tell" far more often than it answers at all.  That asymmetry
    is the design: an unknown costs a refusal, a wrong TRUE costs a fabricated
    option string.
    """
    body = (expr or "").strip()
    if body.startswith("="):
        body = body[1:].strip()
    if not body or depth > _GUARD_DEPTH:
        return _UNKNOWN
    if body.startswith("(") and body.endswith(")") and _balanced(body[1:-1]):
        return _eval_value(wb, wb_cached, body[1:-1], default_sheet, overrides, depth)
    parsed = _split_cmp(body)
    if parsed is not None:
        lhs, op, rhs = parsed
        return _compare(
            _eval_value(wb, wb_cached, lhs, default_sheet, overrides, depth), op,
            _eval_value(wb, wb_cached, rhs, default_sheet, overrides, depth))
    parts = _split_top(body, "&")
    if len(parts) > 1:
        out: list[str] = []
        for part in parts:
            v = _eval_value(wb, wb_cached, part, default_sheet, overrides, depth)
            if v is _UNKNOWN or v is None:
                return _UNKNOWN
            out.append(_as_text(v))
        return "".join(out)
    if body.startswith('"') and body.endswith('"') and len(body) >= 2:
        return body[1:-1].replace('""', '"')
    if _NUM_RE.fullmatch(body):
        return float(body)
    if body.upper() in ("TRUE", "TRUE()", "FALSE", "FALSE()"):
        return body.upper().startswith("TRUE")
    call = _CALL_RE.fullmatch(body)
    if call is not None and _balanced(call.group(2)):
        return _call_fn(wb, wb_cached, call.group(1).upper(),
                        _split_top(call.group(2), ","), default_sheet, overrides, depth)
    ref = _FORMULA_REF_RE.fullmatch(body)
    if ref is not None:
        sheet = ref.group("quoted") or ref.group("sheet") or default_sheet
        return _cell_value(wb, wb_cached,
                           f"{sheet}!{ref.group('col').upper()}{ref.group('row')}",
                           overrides, depth)
    return _UNKNOWN


def _cell_value(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook", coord: str,
                overrides: dict[str, Any], depth: int = 0) -> Any:
    """The value ``coord`` will hold once ``overrides`` are in the file.

    Three rules in order: a cell this change-set writes holds what it wrote; a
    formula cell is EVALUATED; anything else keeps the value Excel cached.  A
    formula this evaluator cannot read is ``_UNKNOWN`` **when one of its inputs is
    being written** — a stale cache is not evidence about a cell the change-set
    moves — and Excel's cache otherwise.
    """
    if coord in overrides:
        return overrides[coord]
    sheet, _, cell = coord.partition("!")
    if sheet not in wb.sheetnames:
        return _UNKNOWN

    def cached() -> Any:
        try:
            return wb_cached[sheet][cell].value
        except (KeyError, ValueError, TypeError):
            return _UNKNOWN

    formula = _is_formula_cell(wb, sheet, cell)
    if formula is None:
        return cached()
    value = (_eval_value(wb, wb_cached, formula, sheet, overrides, depth + 1)
             if depth < _GUARD_DEPTH else _UNKNOWN)
    if value is not _UNKNOWN:
        return value
    reads, _leaves = _condition_cells(wb, formula, sheet)
    return _UNKNOWN if any(c in overrides for c in reads) else cached()


def _eval_condition(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                    condition: str, default_sheet: str,
                    overrides: dict[str, Any]) -> bool | None:
    """``True``/``False`` for a guard's condition after ``overrides``.

    ``None`` means this module cannot evaluate it — and must therefore not act on
    it.  There is no third state in which an option gets written.
    """
    value = _eval_value(wb, wb_cached, condition, default_sheet, overrides)
    return value if isinstance(value, bool) else None


def _would_change(wb_cached: "openpyxl.Workbook", coord: str, new: Any) -> bool:
    """Does writing ``new`` at ``coord`` MOVE it?

    A write of the value the file already holds unlocks nothing, and treating it as
    a switch is precisely how an EnerPHit string reached a new-building file in the
    C2 review.  Text compares as Excel compares it: trimmed and case-insensitive.
    """
    sheet, _, cell = coord.partition("!")
    try:
        current = wb_cached[sheet][cell].value
    except (KeyError, ValueError, TypeError):
        current = None
    if isinstance(current, str) and isinstance(new, str):
        return current.strip().casefold() != new.strip().casefold()
    return current != new


def _condition_cells(wb: "openpyxl.Workbook", condition: str,
                     default_sheet: str) -> tuple[list[str], list[str]]:
    """``(every cell the condition reads, transitively; those with no formula)``.

    A bounded walk over the workbook's own formulas — the point is to prove that a
    guard is fed by a cell this change-set is writing, without a compiled graph
    (this runs inside the write worker, which has openpyxl and nothing else).
    """
    seen: list[str] = []
    leaves: list[str] = []
    frontier = [(c, 0) for c in _formula_refs(condition, default_sheet)]
    while frontier and len(seen) < _GUARD_CAP:
        coord, depth = frontier.pop(0)
        if coord in seen:
            continue
        seen.append(coord)
        sheet, _, cell = coord.partition("!")
        if sheet not in wb.sheetnames:
            continue
        formula = _is_formula_cell(wb, sheet, cell)
        if formula is None:
            leaves.append(coord)
            continue
        if depth < _GUARD_DEPTH:
            frontier += [(c, depth + 1) for c in _formula_refs(formula, sheet)]
    return seen, leaves


def _lever_writing(wb: "openpyxl.Workbook", coord: str) -> str | None:
    """The lever whose defined name resolves to ``coord``, if any."""
    for lever, spec in _LEVER_SPECS.items():
        for name in (spec.get("named_ranges") or ()):
            for sheet, start, _end in _resolve(wb, name):
                if f"{sheet}!{start}" == coord:
                    return lever
    return None


def _derived_options(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                     options: dict, written: dict[str, Any]) -> list[dict[str, Any]]:
    """Option strings this file's own formulas WILL produce, given ``written``.

    ``written`` maps every cell this change-set has already written to the value it
    wrote.  A blank option cell qualifies only when BOTH hold:

    1. one of those writes actually MOVES a cell the guard's condition reads
       (:func:`_would_change`) — writing back the value the file already holds is
       not a switch; and
    2. re-evaluating that condition against the written values makes it **False**
       (:func:`_eval_condition`) — so the workbook will take the branch that
       produces the string.

    Condition 1 alone was the C2 review's blocking finding: it accepted
    ``{"new_build_or_retrofit": "1-New building", "certification_standard":
    "22-EnerPHit …"}`` and wrote an EnerPHit string onto a new-building file whose
    ``Verification!AC9`` never left 1.  A guard that this module cannot evaluate
    (``None``) derives nothing, exactly as a guard it cannot parse does.
    """
    if not written:
        return []
    out: list[dict[str, Any]] = []
    for blank in _conditional_options(wb, wb_cached, options):
        sheet, _, _cell = blank["cell"].partition("!")
        parsed = _guard_branch(blank.get("expression") or blank["formula"])
        if parsed is None:
            continue
        condition, branch = parsed
        reads, _leaves = _condition_cells(wb, condition, sheet)
        via = [c for c in reads
               if c in written and _would_change(wb_cached, c, written[c])]
        if not via:
            continue
        if _eval_condition(wb, wb_cached, condition, sheet, written) is not False:
            # The guard stays on (or cannot be read): the option stays blank, and
            # so does this list. The refusal below then names the step.
            continue

        def value_of(s: str, c: str) -> Any:
            v = _cell_value(wb, wb_cached, f"{s}!{c}", written)
            return None if v is _UNKNOWN else v

        value = _eval_concat(branch, sheet, value_of)
        if not isinstance(value, str) or not value.strip():
            continue
        out.append({"value": value, "cell": blank["cell"],
                    "formula": blank["formula"], "unlocked_by": via[0],
                    "condition": condition})
    return out


def _prerequisite_step(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                       blanks: list[dict[str, str]],
                       written: dict[str, Any] | None = None) -> list[str]:
    """"Set <lever> in the same change-set" — the step a blank option needs.

    Derived from the guard's own condition: it is followed to the input cells it
    reads, and each of those is matched against the defined name a lever writes.
    The lever name is never assumed — a file whose EnerPHit guard read something
    else would name something else, or nothing — and the state that blocks the
    option is quoted from the file (``Verification!T9`` is ``'1-New building'``),
    not asserted.

    ``written`` is this change-set's own writes, so the one confusing case says
    what it is: a caller who DID set the lever, to the value the file already
    holds, must not be told to "set it in the same change-set" — they did, and
    nothing moved (C2 review).
    """
    steps: dict[tuple[str, str], list[str]] = {}
    for blank in blanks:
        sheet, _, _cell = blank["cell"].partition("!")
        parsed = _guard_branch(blank.get("expression") or blank["formula"])
        if parsed is None:
            continue
        _reads, leaves = _condition_cells(wb, parsed[0], sheet)
        for leaf in leaves:
            lever = _lever_writing(wb, leaf)
            if lever is not None:
                steps.setdefault((leaf, lever), []).append(blank["cell"])
    out: list[str] = []
    for (leaf, lever), cells in steps.items():
        l_sheet, _, l_cell = leaf.partition("!")
        try:
            current = wb_cached[l_sheet][l_cell].value
        except (KeyError, ValueError, TypeError):
            current = None
        described = (_LEVER_SPECS.get(lever) or {}).get("description")
        pending = (written or {}).get(leaf, _UNKNOWN)
        if pending is not _UNKNOWN and not _would_change(wb_cached, leaf, pending):
            tail = (f", and this change-set writes {pending!r} there — the value the "
                    f"file already holds, so the guard does not move and the option "
                    f"stays blank")
        else:
            tail = (", so set it in the SAME change-set and the option is written "
                    "from the workbook's own formula")
        out.append(f"{' and '.join(cells)} read {leaf}, which is {current!r} — that "
                   f"cell is the {lever!r} lever"
                   + (f" ({described})" if described else "")
                   + tail)
    return out


def _write_component(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                     source_path: Any, option_list: str,
                     value: Any, *, skip_targets: Any = None,
                     only_targets: Any = None, restrict_to: Any = None,
                     explain_blank: bool = False, unlocked_by: Any = None,
                     info_out: dict | None = None) -> tuple[bool, str | None]:
    """Set a **categorical component pick** everywhere this workbook offers it.

    The write targets are derived from the workbook's own data validations — every
    formula-free, currently-populated cell whose dropdown is ``option_list``, and
    on the Variants sheet only the *active variant column* (writing H..L would
    silently edit other design variants).  See
    :func:`app.component_select.component_cells`.

    The value is refused unless it is in the catalogue.  That refusal is the point:
    a near-miss component string is legal Excel and silently removes the component
    from the model — measured, it made heating demand *improve* by deleting a
    window (``Windows!V16`` 41.61 → 38.98 m²).

    ``restrict_to`` pins the write to cells a defined name resolved to, for a lever
    that owns ONE cell (the certification selector) rather than every slot sharing
    a catalogue.  ``explain_blank`` adds the option-list cells that are blank on
    this file because of their own guard formula (see :func:`_conditional_options`)
    to a refusal — opt-in, because on a 500-entry component catalogue the empty
    slots are noise, and on a 5-entry selector they are the whole explanation.

    ``unlocked_by`` maps the cells THIS change-set has already written to the values
    it wrote.  A blank option is derived from its own formula and accepted only when
    one of those writes MOVES a cell its guard reads and the guard, re-evaluated
    against the written values, comes out false (:func:`_derived_options`) — that is
    how "make it a retrofit AND check it against EnerPHit" is answerable in one call,
    and it is the only route by which a string absent from the catalogue is ever
    written.  It is validated through the same
    :func:`app.component_select.check_option` as the catalogue, so a near-miss is
    refused exactly as loudly.
    """
    from . import component_select as cs

    if source_path is None:
        return False, "no source path available to read this workbook's validations"
    targets = cs.component_cells(source_path, option_list,
                                 formulas=wb, values=wb_cached)
    if not targets:
        return False, (f"this workbook has no writable cell validated against "
                       f"{option_list}")
    # A lever that owns ONE cell (a selector behind a defined name) says so: the
    # validation surface is only how its option list is found, never a licence to
    # write every cell that happens to share the list.
    if restrict_to:
        keep = [t for t in targets if t in set(restrict_to)]
        if not keep:
            return False, (f"{option_list} is validated at {', '.join(targets[:4])}, "
                           f"but this lever writes {', '.join(restrict_to)} and that "
                           f"cell carries no such list in this workbook")
        targets = keep

    # One membership check against the catalogue, from the first target's own list.
    options = cs.list_options(source_path, targets[0])
    check = cs.check_option(options, value)
    derived: dict[str, Any] | None = None
    if not check["ok"] and explain_blank and unlocked_by:
        # The catalogue does not hold it — but this change-set may be writing the
        # very cell that makes the workbook produce it. Validate against the
        # DERIVED list exactly as against the cached one: same function, same
        # case-folding, same refusal for a near-miss.
        candidates = _derived_options(wb, wb_cached, options, dict(unlocked_by))
        if candidates:
            d_check = cs.check_option({
                **options,
                "options": [{"value": c["value"], "index": -1, "current": False,
                             "placeholder": False} for c in candidates],
                "option_count": len(candidates),
            }, value)
            if d_check["ok"]:
                check = d_check
                derived = next(c for c in candidates if c["value"] == d_check["value"])
    if not check["ok"]:
        detail = check["reason"]
        if check.get("suggestions"):
            detail += " Legal choices include: " + ", ".join(
                repr(s) for s in check["suggestions"])
        blank = _conditional_options(wb, wb_cached, options) if explain_blank else []
        if blank:
            detail += (f" {len(blank)} further option(s) are BLANK on this file "
                       f"because their own formula is conditional — "
                       + "; ".join(f"{b['cell']} is {b['formula']}" for b in blank[:3])
                       + " — so the workbook offers them only once that condition "
                         "holds.")
            # Name the step, from the guard's own condition. Without this the
            # refusal is a dead end: the caller cannot chain a second what-if onto
            # a recalculated copy, so the prerequisite has to travel in the same
            # change-set (test 7, conversation 787d964f7cff, turn 3).
            steps = _prerequisite_step(wb, wb_cached, blank[:3],
                                       dict(unlocked_by or {}))
            if steps:
                detail += " " + "; ".join(steps[:3]) + "."
            else:
                detail += (" Nothing here reconstructs the option string from the "
                           "formula.")
        return False, detail
    if check["placeholder"]:
        return False, (f"{value!r} is an empty reserved slot in {option_list}, not "
                       f"a component — selecting it would remove the component "
                       f"from the model")

    # Slots proven to break this workbook are skipped up front; a caller may add
    # its own (re-measuring without a culprit) or restrict the write to one slot
    # (diagnosing which slot is the culprit).
    known = breaking_slots(source_path, option_list, value)
    skip = set(skip_targets or ()) | set(known)
    if only_targets is not None:
        skip |= {t for t in targets if t not in set(only_targets)}
    skipped: list[dict[str, Any]] = []
    written: list[str] = []
    refusals: list[str] = []
    for coord in targets:
        if coord in skip:
            cur = (known.get(coord) or {}).get("current")
            if cur is None:
                cell_ = coord.split("!", 1)[1]
                try:
                    cur = wb_cached[coord.split("!", 1)[0]][cell_].value
                except Exception:  # noqa: BLE001
                    cur = None
            skipped.append({"coord": coord, "current": cur,
                            "why": ("writing this slot breaks the model — proven on "
                                    "this workbook" if coord in known else "excluded")})
            continue
        sheet, cell = coord.split("!", 1)
        err = _safe_set(wb, sheet, cell, check["value"])
        if err is None:
            written.append(coord)
        else:
            refusals.append(f"{coord}: {err}")
    if info_out is not None:
        info_out.update({"option_list": option_list, "targets": list(targets),
                         "written": list(written), "skipped": skipped,
                         "value": check["value"]})
        if derived:
            info_out["derived_option"] = dict(derived)
    if not written:
        if skipped and not refusals:
            return False, (f"every slot validated against {option_list} is proven to "
                           f"break this workbook's model when written")
        return False, "; ".join(refusals) or f"no writable target for {option_list}"
    shown = ", ".join(written[:6]) + (" …" if len(written) > 6 else "")
    cited = options["source"]["cited_as"]
    if derived:
        # Say where a string that is not IN the list came from. A caller reading
        # "validated against Data!A123:A127" for a value that cell block does not
        # currently hold would be reading a false provenance.
        cited = (f"{derived['cell']}'s own formula {derived['formula']}, which this "
                 f"change-set's write to {derived['unlocked_by']} makes non-blank")
    detail = (f"{len(written)} cell(s) set to {check['value']!r} "
              f"(validated against {cited}): {shown}")
    if skipped:
        detail += (f"; {len(skipped)} slot(s) left unchanged: "
                   + ", ".join(f"{x['coord']} (currently {x['current']!r})" for x in skipped))
    return True, detail


# ── U-value assembly thickness solve ───────────────────────────────────────────


def _match_role(name: str, role: str) -> bool:
    low = (name or "").lower()
    if "not used" in low or "nicht verwendet" in low:
        return False
    return any(k in low for k in _ROLE_KEYWORDS[role])


def _find_assemblies(wb: "openpyxl.Workbook", role: str) -> list[dict[str, Any]]:
    """Enumerate ``U-values`` assemblies whose name matches ``role``.

    Relies on the ``U_Werte_Bauteil_<N>_Bezeichnung`` named ranges (one per
    assembly block); nothing is hard-coded about how many assemblies a file has.
    """
    found: list[dict[str, Any]] = []
    for name in wb.defined_names.keys():
        m = re.fullmatch(r"U_Werte_Bauteil_(\d+)_Bezeichnung", name)
        if not m:
            continue
        idx = int(m.group(1))
        dests = _resolve(wb, name)
        if not dests:
            continue
        sheet, start, _end = dests[0]
        try:
            asm_name = wb[sheet][start].value
        except (KeyError, ValueError):
            continue
        if not asm_name or not _match_role(str(asm_name), role):
            continue
        found.append({"index": idx, "name": str(asm_name), "sheet": sheet})
    return found


def _header_is_lambda(header: Any) -> bool:
    if not isinstance(header, str):
        return False
    h = header.lower().replace(" ", "")
    return "w/(mk)" in h or "lambda" in h or "λ" in header


def _read_layers(wb_cached: "openpyxl.Workbook", asm: dict[str, Any]) -> list[dict[str, Any]]:
    """Read the cached layer table (description, λ, thickness) for one assembly.

    The geometry comes from two named ranges:
      ``U_Werte_Bauteil_<N>_Teilflaechen``      → desc + λ columns (L..Q)
      ``U_Werte_Bauteil_<N>_Summe_Breite_Dicke`` → thickness column (R)
    λ columns are identified from the header row so the mapping survives
    localisation; thickness is the single column of ``Summe_Breite_Dicke``.
    """
    idx = asm["index"]
    sheet = asm["sheet"]
    teil = _resolve(wb_cached, f"U_Werte_Bauteil_{idx}_Teilflaechen")
    dick = _resolve(wb_cached, f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke")
    if not teil or not dick:
        return []

    t_sheet, t_start, t_end = teil[0]
    _d_sheet, d_start, _d_end = dick[0]
    ws = wb_cached[t_sheet]
    start_col, start_row = _parse_ref(t_start)
    _sc, end_row = _parse_ref(t_end)
    d_col, _d_first_row = _parse_ref(d_start)
    if None in (start_col, start_row, end_row, d_col):
        return []

    from openpyxl.utils import column_index_from_string

    start_col_i = column_index_from_string(start_col)
    end_col_str, _ = _parse_ref(t_end)
    end_col_i = column_index_from_string(end_col_str) if end_col_str else start_col_i

    # Header row sits one row above the first layer row; its labels mark which
    # columns carry λ ("l [W/(mK)]" / "lambda") vs descriptions.
    header_row = start_row - 1
    lam_cols: list[int] = []
    for c in range(start_col_i, end_col_i + 1):
        if _header_is_lambda(ws.cell(row=header_row, column=c).value):
            lam_cols.append(c)

    d_col_i = column_index_from_string(d_col)
    layers: list[dict[str, Any]] = []
    for r in range(start_row, end_row + 1):
        desc = ws.cell(row=r, column=start_col_i).value
        lam = None
        for c in lam_cols:
            v = ws.cell(row=r, column=c).value
            if isinstance(v, (int, float)) and v > 0:
                lam = v if lam is None else min(lam, v)
        lam_col = None
        for c in lam_cols:
            v = ws.cell(row=r, column=c).value
            if isinstance(v, (int, float)) and v > 0 and v == lam:
                lam_col = c
                break
        d = ws.cell(row=r, column=d_col_i).value
        if desc or lam or d:
            from openpyxl.utils import get_column_letter as _gcl
            layers.append({
                "desc": desc,
                "lam": lam,
                "d_mm": d if isinstance(d, (int, float)) else None,
                "thickness_cell": f"{d_col}{r}",
                "lambda_cell": f"{_gcl(lam_col)}{r}" if lam_col else None,
                "row": r,
            })
    return layers


def _insulation_targets(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                        role: str) -> list[dict[str, Any]]:
    """Per assembly of ``role``: the insulation layer and the cells its λ and
    thickness are actually written at.

    On a plain workbook those are the layer row's own λ and thickness cells. On
    the Variants workbook both are formulas into the variant table: λ follows
    the alias → VLOOKUP → INDEX chain (``resolve_input``) to a literal such as
    Variants!G376; the thickness chain uses a 3-argument INDEX the resolver
    does not follow, so the thickness literal is INFERRED as the row below the
    λ literal and accepted only if its cached value equals the thickness shown
    (``infer_thickness_cell``). Anything unresolved stays a formula cell and is
    refused by D13 at write time — with the reason, not silently.
    """
    from .resolve_input import infer_thickness_cell

    out: list[dict[str, Any]] = []
    for asm in _find_assemblies(wb_cached, role):
        layers = _read_layers(wb_cached, asm)
        ins = _find_insulation(layers)
        if ins is None or ins["lam"] is None or ins["d_mm"] is None:
            out.append({"assembly": asm["name"], "sheet": asm["sheet"], "layer": None,
                        "problem": "no resolvable insulation layer"})
            continue
        sheet = asm["sheet"]
        lam_sheet, lam_cell = sheet, ins.get("lambda_cell")
        lam_resolved = None
        if lam_cell:
            lam_sheet, lam_cell = _mirror_source(wb, wb_cached, sheet, lam_cell)
            lam_resolved = f"{lam_sheet}!{lam_cell}"
        th_sheet, th_cell = _mirror_source(wb, wb_cached, sheet, ins["thickness_cell"])
        if _is_formula_cell(wb, th_sheet, th_cell) and lam_resolved \
                and not _is_formula_cell(wb, lam_sheet, lam_cell):
            def _value_of(coord: str, _wb=wb_cached):
                s_, c_ = coord.split("!", 1)
                return _wb[s_][c_].value if s_ in _wb.sheetnames else None
            guess = infer_thickness_cell(lam_resolved, ins["d_mm"], _value_of)
            if guess and not _is_formula_cell(wb, *guess.split("!", 1)):
                th_sheet, th_cell = guess.split("!", 1)
        out.append({
            "assembly": asm["name"], "sheet": sheet, "layer": ins.get("desc"),
            "lam": ins["lam"], "d_mm": ins["d_mm"],
            "lambda_cell": f"{lam_sheet}!{lam_cell}" if lam_cell else None,
            "thickness_cell": f"{th_sheet}!{th_cell}",
            "ins": ins, "asm": asm,
        })
    return out


def _write_insulation_lambda(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                             role: str, value: Any) -> tuple[bool, str | None]:
    """Set the insulation layer's λ (material), thickness unchanged."""
    try:
        lam = float(value)
    except (TypeError, ValueError):
        return False, f"Non-numeric conductivity: {value!r}"
    if not (0.005 <= lam <= 3.0):
        return False, (f"λ {lam} W/(mK) is outside the range of any insulation or "
                       "building material (0.005–3.0)")
    targets = _insulation_targets(wb, wb_cached, role)
    if not targets:
        return False, f"No {role} assembly found in 'U-values'."
    wrote, details = 0, []
    for t in targets:
        if t.get("problem") or not t.get("lambda_cell"):
            details.append(f"{t['assembly']}: {t.get('problem') or 'no λ cell'}")
            continue
        sheet, cell = t["lambda_cell"].split("!", 1)
        err = _safe_set(wb, sheet, cell, lam, unit="W/(mK)")
        if err is not None:
            details.append(f"{t['assembly']}: {err}")
            continue
        wrote += 1
        details.append(f"{t['assembly']}: {t['layer']} λ {t['lam']} → {lam} W/(mK) "
                       f"at {t['lambda_cell']} (thickness {t['d_mm']:.0f} mm unchanged)")
    if wrote == 0:
        return False, "; ".join(details) or f"No {role} insulation λ cell writable"
    return True, "; ".join(details)


def _write_insulation_thickness(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                                role: str, value: Any) -> tuple[bool, str | None]:
    """Set the insulation layer's thickness in mm, material unchanged."""
    try:
        d = float(value)
    except (TypeError, ValueError):
        return False, f"Non-numeric thickness: {value!r}"
    if not (_MIN_THICKNESS_MM <= d <= _MAX_THICKNESS_MM):
        return False, (f"thickness {d:g} mm is outside the range this platform writes "
                       f"({_MIN_THICKNESS_MM:g}–{_MAX_THICKNESS_MM:g} mm)")
    targets = _insulation_targets(wb, wb_cached, role)
    if not targets:
        return False, f"No {role} assembly found in 'U-values'."
    wrote, details = 0, []
    for t in targets:
        if t.get("problem"):
            details.append(f"{t['assembly']}: {t['problem']}")
            continue
        sheet, cell = t["thickness_cell"].split("!", 1)
        err = _safe_set(wb, sheet, cell, d, unit="mm")
        if err is not None:
            details.append(f"{t['assembly']}: {err}")
            continue
        wrote += 1
        details.append(f"{t['assembly']}: {t['layer']} {t['d_mm']:.0f} → {d:.0f} mm "
                       f"at {t['thickness_cell']} (λ {t['lam']} W/(mK) unchanged)")
    if wrote == 0:
        return False, "; ".join(details) or f"No {role} insulation thickness cell writable"
    return True, "; ".join(details)


def _find_insulation(layers: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the insulation layer: a name hint wins, else min-λ among thick layers."""
    candidates = [l for l in layers
                  if isinstance(l["d_mm"], (int, float)) and l["d_mm"] > 0
                  and isinstance(l["lam"], (int, float)) and l["lam"] > 0]
    if not candidates:
        return None
    named = [l for l in candidates
             if any(h in (l["desc"] or "").lower() for h in _INSULATION_HINTS)]
    if named:
        return max(named, key=lambda l: l["d_mm"])
    thick = [l for l in candidates if l["d_mm"] >= 40.0]
    if thick:
        return min(thick, key=lambda l: l["lam"])
    return min(candidates, key=lambda l: l["lam"])


def _scan_label(wb_cached: "openpyxl.Workbook", sheet: str, row_min: int, row_max: int,
                keywords: list[str], column: int) -> Any:
    """Find the first cell in ``column`` whose label matches ``keywords`` and return
    the value in the cell immediately to its right."""
    try:
        ws = wb_cached[sheet]
    except KeyError:
        return None
    for r in range(row_min, row_max + 1):
        label = ws.cell(row=r, column=column).value
        if isinstance(label, str) and any(k in label.lower() for k in keywords):
            return ws.cell(row=r, column=column + 1).value
    return None


# ── the assembly's computed U-value (the cell nobody read) ─────────────────────
#
# Test 7 (2026-08-21, conversation 787d964f7cff): after a package that wrote roof
# 360 mm / wall 300 mm / floor 250 mm the user asked for an EnerPHit component-
# method check. ``evaluate_change`` returns the KPI set and nothing else, so the
# model had no post-change U-values and wrote "wall 0.13, roof ≈0.10, floor ≈0.08
# — solver outputs". No tool produced those numbers; its own reasoning admits it.
# The solver writes a THICKNESS; the U that results is
# a cell in the U-values sheet, and it was never read back.
#
# No named range holds it. All 720 ``U_Werte_*`` names of the EN V10.6 reference
# workbook were enumerated (2026-08-23): the nine per-assembly names cover the
# description, the layer table, the thickness column, the two surface resistances,
# the area fractions, the ΔU supplement and the variant link — never the result.
# So it is derived from the block layout, the same way :func:`_read_layers` derives
# the thickness column, and value-verified by the caller.

#: Labels that mark the assembly's U-value result row (localisation-tolerant).
_U_RESULT_LABELS = ("u-value", "u-wert", "u value", "u-valeur")

#: How far below the layer table the totals block can sit. The result row is 5
#: rows down on V10.6 (block pitch 21); the scan is additionally stopped at the
#: next block, which is what keeps a block with no result from reporting its
#: neighbour's ΔU supplement.
_U_RESULT_SCAN_ROWS = 12


def _workbook_value_at(wb: "openpyxl.Workbook"):
    """``(sheet, row, col) -> value`` for an already-open workbook."""
    def value_at(sheet: str, row: int, col: int) -> Any:
        try:
            return wb[sheet].cell(row=row, column=col).value
        except (KeyError, ValueError, TypeError, IndexError):
            return None
    return value_at


def _u_result_coord(resolve, value_at, idx: int) -> str | None:
    """``Sheet!A1`` of assembly ``idx``'s computed U-value, or None.

    The result sits in the THICKNESS column (``U_Werte_Bauteil_<N>_Summe_Breite_Dicke``)
    on the row whose label — one column to its left — reads "U-value [W/(m²K)]:",
    inside the totals block under the layer table. Measured on the reference
    workbook: R25 (Ground Floor Slab), R67 (EW-2), R88 (EW-1), R109 (Roof TBC).

    ``resolve(name)`` yields ``[(sheet, start, end)]``; ``value_at(sheet, row, col)``
    reads a cached value. Two flavours exist because a read-only workbook costs
    ~18 ms per random cell (measured: 576 accesses = 10.2 s) while one forward pass
    costs 0.09 s — so the sweep path reads through a snapshot grid and the write
    path reads the open workbook directly. One rule, two readers.
    """
    from openpyxl.utils import column_index_from_string

    teil = resolve(f"U_Werte_Bauteil_{idx}_Teilflaechen")
    dick = resolve(f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke")
    if not teil or not dick:
        return None
    sheet, d_start, _d_end = dick[0]
    d_col, _d_row = _parse_ref(d_start)
    _t_col, last_layer_row = _parse_ref(teil[0][2])
    if d_col is None or last_layer_row is None:
        return None
    res_col = column_index_from_string(d_col)
    if res_col <= 1:
        return None
    # Stop at the NEXT assembly's block. Its "U-value supplement [W/(m²K)]" label
    # sits one column left of the same result column and would match — on the
    # reference file assembly 1's window (rows 21-32) reaches assembly 2's
    # supplement at R32. First match wins, and the real result row (5 below the
    # layer table) always precedes it, but only this bound makes that structural
    # rather than lucky: a block with no result would otherwise report its
    # neighbour's ΔU as a U-value.
    stop = last_layer_row + _U_RESULT_SCAN_ROWS
    nxt = resolve(f"U_Werte_Bauteil_{idx + 1}_Bezeichnung")
    if nxt:
        _c, nxt_row = _parse_ref(nxt[0][1])
        if nxt_row is not None:
            stop = min(stop, nxt_row - 1)
    for r in range(last_layer_row + 1, stop + 1):
        label = value_at(sheet, r, res_col - 1)
        if isinstance(label, str) and any(k in label.lower() for k in _U_RESULT_LABELS):
            return f"{sheet}!{d_col}{r}"
    return None


def _write_u_value(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                   role: str, target_u: Any) -> tuple[bool, str | None]:
    """Solve for and write the insulation-layer thickness that hits ``target_u``.

    U = 1 / (Rsi + Rse + Σ d/λ).  Using the workbook's own *current* U (cached)
    we solve the thickness delta exactly; if that value is unavailable we fall
    back to summing the layers with the computed Rsi/Rse (or ISO 6946 defaults).
    """
    try:
        target_u = float(target_u)
    except (TypeError, ValueError):
        return False, f"Non-numeric U-value target: {target_u!r}"
    if not (0.01 < target_u < 5.0):
        return False, f"U-value target out of range: {target_u}"

    targets = _insulation_targets(wb, wb_cached, role)
    if not targets:
        return False, f"No {role} assembly found in 'U-values'."

    wrote = 0
    details: list[str] = []
    for t in targets:
        if t.get("problem"):
            details.append(f"{t['assembly']}: {t['problem']}")
            continue
        asm, ins = t["asm"], t["ins"]
        layers = _read_layers(wb_cached, asm)
        sheet = asm["sheet"]
        # Locate the assembly's block rows for the Rsi/Rse/U label scan.
        teil = _resolve(wb_cached, f"U_Werte_Bauteil_{asm['index']}_Teilflaechen")
        if not teil:
            details.append(f"{asm['name']}: layer table missing")
            continue
        _ts, _ts_start, _ts_end = teil[0]
        _sc, layer_row0 = _parse_ref(_ts_start)
        _sc2, layer_row1 = _parse_ref(_ts_end)
        scan_min = (layer_row1 or layer_row0 or 0) + 1
        scan_max = scan_min + 12

        # Column 12 = L holds the 'Interior Rsi:'/'Exterior Rse:' labels.
        rsi = _scan_label(wb_cached, sheet, scan_min, scan_max, ["interior rsi", "rsi"], 12)
        rse = _scan_label(wb_cached, sheet, scan_min, scan_max, ["exterior rse", "rse"], 12)
        # The U the solve starts from is read at the SAME coordinate the sweep
        # reports back after the recalc (``_u_result_coord``) — one rule, so the
        # number a caller is told the change targeted and the number it is told
        # the change produced can never come from two different cells. The old
        # hard-coded column-17 scan stays as the fallback for a layout where the
        # result row cannot be located.
        u_coord = _u_result_coord(lambda n: _resolve(wb_cached, n),
                                  _workbook_value_at(wb_cached), asm["index"])
        u_cur = None
        if u_coord:
            u_sheet, u_cell = u_coord.split("!", 1)
            u_cur = _workbook_value_at(wb_cached)(u_sheet, *_cell_rowcol(u_cell))
        if not isinstance(u_cur, (int, float)) or isinstance(u_cur, bool):
            u_cur = _scan_label(wb_cached, sheet, scan_min, scan_max,
                                list(_U_RESULT_LABELS), 17)

        lam = ins["lam"]
        d_cur = ins["d_mm"]
        if isinstance(u_cur, (int, float)) and 0.0 < u_cur < 5.0:
            # Delta method: everything except the insulation is held fixed.
            d_new = d_cur + lam * (1.0 / target_u - 1.0 / u_cur) * 1000.0
        else:
            rsi_v = rsi if isinstance(rsi, (int, float)) else _DEFAULT_RSI_RSE[role][0]
            rse_v = rse if isinstance(rse, (int, float)) else _DEFAULT_RSI_RSE[role][1]
            fixed = rsi_v + rse_v
            for l in layers:
                if l is ins or not isinstance(l["lam"], (int, float)) or not isinstance(l["d_mm"], (int, float)):
                    continue
                if l["lam"] > 0:
                    fixed += (l["d_mm"] / 1000.0) / l["lam"]
            d_new = lam * (1.0 / target_u - fixed) * 1000.0

        d_new = max(_MIN_THICKNESS_MM, min(_MAX_THICKNESS_MM, d_new))
        th_sheet, th_cell = t["thickness_cell"].split("!", 1)
        # The target is a U-value; the cell written is a thickness.
        err = _safe_set(wb, th_sheet, th_cell, d_new, unit="mm")
        if err is not None:
            details.append(f"{asm['name']}: {err}")
            continue
        wrote += 1
        details.append(f"{asm['name']}: {ins['desc']} thickness {d_cur:.0f} → {d_new:.0f} mm "
                       f"at {t['thickness_cell']} (λ {lam} W/(mK) unchanged) to reach "
                       f"U {target_u:g} W/(m²K)")

    if wrote == 0:
        return False, "; ".join(details) if details else f"No {role} insulation layer writable"
    return True, "; ".join(details)


# ── element U-values: what the change produced, read back ─────────────────────
#
# The levers write a thickness or a λ; the U that results is the workbook's own
# arithmetic and must be read from the workbook, not restated by whoever proposed
# the change (test 7). These coordinates ride the recalculation the sweep already
# runs — ``phpp_bridge.read_recalculated``, the one reader both paths call, reads
# EVERY cell of the recalculated copy and then filters by coordinate, so adding
# probes costs dictionary lookups and not one second of LibreOffice.

#: Probe keys are namespaced so they can travel in the same ``{key: coord}`` map as
#: the KPIs and be split back out before anything reaches ``exact_outputs``/``deltas``.
_PROBE_PREFIX = "element_u::"

#: Lever kinds that change an opaque assembly's U-value.
_ELEMENT_U_KINDS = ("u_value", "insulation_lambda", "insulation_thickness")

#: Levers that change the installed window U-value (both are component picks —
#: PHPP derives Uw from the glazing + frame records, so Uw is only ever an output).
_WINDOW_U_LEVERS = ("glazing_component", "window_frame_component")

#: PHPP's own mean *installed* window U per window plane, from the workbook's own
#: named ranges. Verification!I72 reads 1.4009660431446378 on the reference file —
#: the area-weighted mean over its 41.61 m² of windows, which is the 1.40 the
#: baseline reports. There is no single cell spanning several planes, so when more
#: than one is populated the row says so instead of averaging them itself.
_WINDOW_U_RANGES = (
    ("vertical", "Output_Uw_vertikal"),
    ("inclined", "Output_Uw_geneigt"),
    ("horizontal", "Output_Uw_horizontal"),
)

#: The area rows that say which assembly each area belongs to, and how big it is.
_AREA_ASSEMBLY_RANGE = "Flaechen_Flaecheneingabe_Bauteilaufbau"
_AREA_VALUE_RANGE = "PHPP_Flaechen_Flaeche"


class _Grid:
    """One forward pass over a sheet region, indexed by ``(row, col)``.

    Random access on a read-only openpyxl worksheet costs ~18 ms a cell on the
    reference workbook (measured: 576 accesses = 10.2 s); one ``iter_rows`` pass
    over the same 1,300 rows costs 0.09 s. The probe map needs a few hundred
    scattered cells, so it reads them all once.
    """

    def __init__(self, ws, min_row: int, max_row: int, min_col: int, max_col: int):
        self.min_col = min_col
        self.max_col = max_col
        self.min_row = min_row
        self.rows: dict[int, tuple] = {}
        for i, row in enumerate(
                ws.iter_rows(min_row=min_row, max_row=max_row,
                             min_col=min_col, max_col=max_col, values_only=True),
                start=min_row):
            self.rows[i] = row

    def value(self, _sheet: str, row: int, col: int) -> Any:
        if not (self.min_col <= col <= self.max_col):
            return None
        r = self.rows.get(row)
        return r[col - self.min_col] if r else None


def _file_signature(path: Path) -> tuple:
    """``(mtime_ns, size)`` — the identity every per-file cache in here is keyed on."""
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def _assembly_code(resolve, value_at, idx: int) -> str | None:
    """The assembly's own reference (``"04ud"``) — the key the Areas sheet joins on.

    It is the cell immediately right of the description range, on the description
    row: ``U_Werte_Bauteil_4_Bezeichnung`` is ``L71:P71`` and Q71 holds ``04ud``,
    which is the prefix of ``Areas!AA`` entries such as
    ``"04ud-First Floor External Walls"`` (the Areas text is truncated, so the
    code is the only reliable join).
    """
    from openpyxl.utils import column_index_from_string

    dests = resolve(f"U_Werte_Bauteil_{idx}_Bezeichnung")
    if not dests:
        return None
    sheet, _start, end = dests[0]
    col, row = _parse_ref(end)
    if col is None or row is None:
        return None
    v = value_at(sheet, row, column_index_from_string(col) + 1)
    return str(v).strip() if isinstance(v, str) and str(v).strip() else None


@lru_cache(maxsize=8)
def _element_u_map(source: str, _signature: tuple) -> dict[str, Any]:
    """Per file: the U-value result cell of every wall/roof/floor assembly, the
    area rows that weight them, and the mean-window-U cell — plus the probe
    coordinate map the recalculation reads them through.

    Cached on ``(path, mtime, size)`` like the verification gate, because it is a
    property of the file. Resolved entirely from the workbook's own named ranges
    and block layout; a workbook that carries none of them yields an empty map and
    the sweep simply reports no ``element_u``, never a guessed one.

    ``roles[role]`` holds the assemblies whose U could be located; ``unresolved[role]``
    holds the ones the WRITER would still write and this could not read (see
    :func:`_element_u_map_from`). Both are needed, because reporting the first
    without the second is how a partial becomes "the wall U-value".
    """
    empty: dict[str, Any] = {"roles": {}, "unresolved": {}, "windows": [],
                             "coords": {}, "note": None}
    try:
        wb = openpyxl.load_workbook(source, data_only=True, read_only=True)
    except Exception:  # noqa: BLE001 — a probe map is never worth failing a run for
        return empty
    try:
        return _element_u_map_from(wb)
    except Exception:  # noqa: BLE001
        return empty
    finally:
        wb.close()


def _element_u_map_from(wb: "openpyxl.Workbook") -> dict[str, Any]:
    """:func:`_element_u_map`'s body, against an already-open cached workbook.

    An assembly is filed under EVERY role whose keywords match its name, and an
    assembly that matches a role but whose U-value cell could not be resolved is
    recorded in ``unresolved`` rather than dropped. Both rules exist so this map
    enumerates exactly what ``_find_assemblies(wb, role)`` — the rule
    ``_insulation_targets``/``_write_insulation_thickness`` actually write by —
    enumerates. Review of the first cut of this unit (2026-08-23) caught the two
    ways they used to disagree, and both end in a false number:

    * ``next((r for r in _ROLE_KEYWORDS if _match_role(...)))`` filed each block
      under the FIRST matching role. A block called "Kellerdecke" is written by
      ``floor_insulation_thickness_mm`` (keyword "kellerdecke") but was filed under
      "roof" (keyword "decke" comes first), so the floor row answered "this
      workbook has no floor assembly" for a U it had just changed.
    * ``continue`` on a missing/implausible cached U silently shrank a role. Blank
      one of two wall blocks' cached U cells and the writer still writes both while
      the row reported one wall's U — byte-identical to the honest single-assembly
      case, and citable to a real cell. That is a true number on a false cause, the
      shape of the very defect this unit exists to remove.
    """
    from openpyxl.utils import column_index_from_string

    def resolve(name: str) -> list[tuple[str, str, str]]:
        return _resolve(wb, name)

    empty_roles: dict[str, Any] = {"roles": {}, "unresolved": {},
                                   "windows": _window_u_cells(wb), "coords": {},
                                   "note": None}

    # ── the U-values sheet, in one pass ───────────────────────────────────────
    blocks: list[tuple[int, str]] = []
    for name in wb.defined_names.keys():
        m = re.fullmatch(r"U_Werte_Bauteil_(\d+)_Bezeichnung", name)
        if m:
            dests = resolve(name)
            if dests:
                blocks.append((int(m.group(1)), dests[0][0]))
    if not blocks:
        return empty_roles
    # One snapshot grid, so one sheet: PHPP keeps every assembly block on
    # 'U-values'. A block that somehow sat elsewhere is NOT skipped — the writer
    # would still write it — it is carried into ``unresolved`` so the row says so.
    sheet = max({s for _i, s in blocks}, key=lambda s: sum(1 for _i, b in blocks if b == s))
    rows_needed = [1]
    cols_needed = []
    for idx, s in blocks:
        if s != sheet:
            continue
        for suffix in ("Bezeichnung", "Teilflaechen", "Summe_Breite_Dicke"):
            for _s2, start, end in resolve(f"U_Werte_Bauteil_{idx}_{suffix}"):
                for ref in (start, end):
                    c, r = _parse_ref(ref)
                    if c and r:
                        rows_needed.append(r)
                        cols_needed.append(column_index_from_string(c))
    if not cols_needed:
        return empty_roles
    grid = _Grid(wb[sheet], 1, max(rows_needed) + _U_RESULT_SCAN_ROWS + 2,
                 max(1, min(cols_needed) - 1), max(cols_needed) + 1)

    def block_name(b_sheet: str, b_start: str) -> Any:
        """The assembly's description, read the way ``_find_assemblies`` reads it."""
        col, row = _parse_ref(b_start)
        if col is None or row is None:
            return None
        if b_sheet == sheet:
            return grid.value(b_sheet, row, column_index_from_string(col))
        try:                       # off the snapshot sheet: rare, so pay the cost
            return wb[b_sheet][b_start].value
        except (KeyError, ValueError, TypeError, IndexError):
            return None

    roles: dict[str, list[dict[str, Any]]] = {}
    unresolved: dict[str, list[dict[str, Any]]] = {}
    by_code: dict[str, dict[str, Any]] = {}
    for idx, _s in sorted(blocks):
        dests = resolve(f"U_Werte_Bauteil_{idx}_Bezeichnung")
        if not dests:
            continue
        b_sheet, b_start, _b_end = dests[0]
        name = block_name(b_sheet, b_start)
        if not name or not str(name).strip():
            continue
        # EVERY matching role, because that is what the writer writes.
        matched = [r for r in _ROLE_KEYWORDS if _match_role(str(name), r)]
        if not matched:
            continue
        entry: dict[str, Any] | None = None
        why: str | None = None
        coord = _u_result_coord(resolve, grid.value, idx) if b_sheet == sheet else None
        if b_sheet != sheet:
            why = (f"its block is on sheet '{b_sheet}', not '{sheet}' where this "
                   "workbook's other assemblies are")
        elif not coord:
            why = "no U-value result row could be located in its block"
        else:
            u_row, u_col = _cell_rowcol(coord.split("!", 1)[1])
            cached_u = grid.value(sheet, u_row, u_col)
            # Value-verified: a coordinate that does not hold a plausible U-value
            # is not reported as one. 0.005-5.0 W/(m²K) spans Passive-House-grade
            # (0.06) to single glazing; anything else means the derivation missed.
            if not isinstance(cached_u, (int, float)) or isinstance(cached_u, bool) \
                    or not (0.005 < float(cached_u) < 5.0):
                why = (f"{coord} holds {cached_u!r}, which is not a plausible "
                       "U-value, so the derivation is not trusted here")
            else:
                entry = {
                    "assembly": str(name).strip(),
                    "index": idx,
                    "code": _assembly_code(resolve, grid.value, idx),
                    "u_cell": coord,
                    "cached_u": float(cached_u),
                    "area_cells": [],
                }
        for role in matched:
            if entry is not None:
                roles.setdefault(role, []).append(entry)
            else:
                unresolved.setdefault(role, []).append(
                    {"assembly": str(name).strip(), "index": idx, "why": why})
        if entry is not None and entry["code"]:
            by_code[entry["code"].lower()] = entry

    # ── the area rows that weight them ────────────────────────────────────────
    #
    # The derived wall mean is checked against PHPP's own group average — Areas!P15
    # reproduces it to 1.4e-16 relative — but that check lives in the slow test and
    # not here on purpose: no named range covers the standard group rows (the only
    # one, ``Flaechen_Zusammenstellung_Flaechengruppe``, is M19:M21, the
    # user-defined groups below them, verified 2026-08-23), so finding row 15 at
    # runtime would mean matching the English label "External wall - ambient" —
    # exactly the hard-coded coordinate this unit refuses. The runtime guard is the
    # alignment check below instead.
    note = None
    asm_dests = resolve(_AREA_ASSEMBLY_RANGE)
    area_dests = resolve(_AREA_VALUE_RANGE)
    if asm_dests and area_dests and roles:
        a_sheet, a_start, a_end = asm_dests[0]
        v_sheet, v_start, v_end = area_dests[0]
        a_col, a_row0 = _parse_ref(a_start)
        _ac, a_row1 = _parse_ref(a_end)
        v_col, v_row0 = _parse_ref(v_start)
        _vc, v_row1 = _parse_ref(v_end)
        # Same sheet AND the same rows. The value column is read at the assembly
        # column's row numbers, so a pair that started one row apart would weight
        # every assembly with its neighbour's area and still be served as
        # "area-weighted ... read from this workbook's own area rows". They line up
        # on the reference file (AA41:AA140 / Z41:Z140); a file where they do not
        # gets a note instead of a mean.
        aligned = (a_row0, a_row1) == (v_row0, v_row1)
        if a_sheet == v_sheet and aligned and None not in (a_col, a_row0, a_row1, v_col):
            a_ci = column_index_from_string(a_col)
            v_ci = column_index_from_string(v_col)
            agrid = _Grid(wb[a_sheet], a_row0, a_row1,
                          min(a_ci, v_ci), max(a_ci, v_ci))
            for r in range(a_row0, a_row1 + 1):
                label = agrid.value(a_sheet, r, a_ci)
                if not isinstance(label, str) or "-" not in label:
                    continue
                entry = by_code.get(label.split("-", 1)[0].strip().lower())
                if entry is None:
                    continue
                if isinstance(agrid.value(a_sheet, r, v_ci), (int, float)):
                    entry["area_cells"].append(f"{v_sheet}!{v_col}{r}")
        else:
            note = ("this workbook's area rows do not resolve to one sheet and the "
                    "same rows, so the assemblies cannot be area-weighted")
    elif roles:
        note = (f"this workbook has no {_AREA_ASSEMBLY_RANGE}/{_AREA_VALUE_RANGE} "
                f"area rows, so the assemblies cannot be area-weighted")

    windows = _window_u_cells(wb)
    coords: dict[str, str] = {}
    for entries in roles.values():
        for entry in entries:      # one entry can sit under two roles; keys dedupe
            coords[_PROBE_PREFIX + entry["u_cell"]] = entry["u_cell"]
            for c in entry["area_cells"]:
                coords[_PROBE_PREFIX + c] = c
    for w in windows:
        coords[_PROBE_PREFIX + w["cell"]] = w["cell"]
    return {"roles": roles, "unresolved": unresolved, "windows": windows,
            "coords": coords, "note": note}


#: How far left of a value cell its own row label may sit.
_ROW_LABEL_SCAN_COLS = 6


def _row_label(wb: "openpyxl.Workbook", sheet: str, ref: str) -> str | None:
    """The workbook's own text label for the row ``ref`` sits on, verbatim.

    The LEFTMOST string within :data:`_ROW_LABEL_SCAN_COLS` columns, because PHPP
    puts the label left and the unit right next to the value ("Windows/Entrance
    doors (UW/D,installed)" in G72, "W/(m²K)" in H72, the value in I72) — taking
    the nearest string would quote the unit as the label.
    """
    from openpyxl.utils import column_index_from_string

    col, row = _parse_ref(ref)
    if col is None or row is None:
        return None
    ci = column_index_from_string(col)
    found = None
    for c in range(ci - 1, max(0, ci - 1 - _ROW_LABEL_SCAN_COLS), -1):
        try:
            v = wb[sheet].cell(row=row, column=c).value
        except (KeyError, ValueError, TypeError, IndexError):
            return found
        if isinstance(v, str) and v.strip().strip("'").strip():
            found = v.strip().strip("'").strip()
    return found


def _window_u_cells(wb: "openpyxl.Workbook") -> list[dict[str, Any]]:
    """The mean installed window U-value cell(s) this workbook publishes.

    ``Output_Uw_vertikal`` / ``_geneigt`` / ``_horizontal`` are the workbook's own
    named outputs; only the planes it actually has carry a number (the reference
    file: vertical 1.4009660431446378, the other two the text "-").

    Each entry carries the workbook's OWN label for that row, verbatim. It matters:
    on EN V10.6 the row behind ``Output_Uw_vertikal`` is labelled "Windows/Entrance
    doors (UW/D,installed)" — entrance doors are inside that mean, which is a
    different population from the EnerPHit window criterion. The note the answer
    layer reads must say what the number is, not what the range name suggests
    (review of this unit, 2026-08-23).
    """
    out: list[dict[str, Any]] = []
    for plane, name in _WINDOW_U_RANGES:
        for sheet, start, _end in _resolve(wb, name):
            try:
                v = wb[sheet][start].value
            except (KeyError, ValueError, TypeError):
                v = None
            numeric = isinstance(v, (int, float)) and not isinstance(v, bool)
            out.append({"plane": plane, "named_range": name,
                        "cell": f"{sheet}!{start}",
                        "label": _row_label(wb, sheet, start),
                        "cached": float(v) if numeric else None,
                        "populated": bool(numeric)})
            break
    return out


def _probe_split(values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, float]]:
    """Split one read into ``(KPIs, element-U probes)``.

    The probes travel with the KPIs so they cost no second recalculation, and they
    are split off before anything downstream sees them: a U-value must never land
    in ``exact_outputs`` or ``deltas``, which are the KPI contract.
    """
    kpis: dict[str, Any] = {}
    probes: dict[str, float] = {}
    for key, value in (values or {}).items():
        if key.startswith(_PROBE_PREFIX):
            probes[key[len(_PROBE_PREFIX):]] = value
        else:
            kpis[key] = value
    return kpis, probes


def _weighted_u(assemblies: list[dict[str, Any]], side: str) -> tuple[float | None, float | None]:
    """``(area-weighted U, total area)`` for one side (``"before"``/``"after"``).

    Returns ``(None, None)`` unless EVERY assembly's area was read exactly — a
    partial weighting is a made-up number wearing a real one's clothes.
    """
    total_a = 0.0
    total_ua = 0.0
    for a in assemblies:
        u = a.get(side)
        area = a.get(f"area_m2_{side}")
        if not isinstance(u, (int, float)) or not isinstance(area, (int, float)) or area <= 0:
            return None, None
        total_a += float(area)
        total_ua += float(area) * float(u)
    if total_a <= 0:
        return None, None
    return total_ua / total_a, total_a


def _element_u_report(emap: dict[str, Any], before: dict[str, float],
                      after: dict[str, float], changes: dict[str, Any],
                      applied: list[str]) -> dict[str, Any]:
    """Per role touched by an insulation lever (and windows for a component pick):
    the assembly U-values this workbook computed before and after the change.

    ``before`` comes from the verification gate's own recalculation of the
    unmodified file and ``after`` from the variant's — the same engine on both
    sides, so the difference is the change and not Excel-vs-LibreOffice. When the
    gate carries no probes (a stubbed caller) the workbook's cached values stand
    in and that assembly's ``before_source`` says so; the source is recorded per
    ASSEMBLY, because one assembly falling back to the Excel cache while its
    sibling came from the recalculation is exactly the confound this note exists
    to expose, and a single role-level label would hide it.

    ``cell``/``before``/``after`` — the fields an answer will quote — are filled
    ONLY when the role is whole: every assembly the writer writes was located, all
    of them read their ``before`` the same way, and (for several assemblies) the
    areas weight them exactly. Otherwise they stay ``None``, ``cells`` lists what
    was read, ``unresolved`` names what was not, and ``note`` says why. A partial
    served in the shape of the whole is a true number on a false cause.
    """
    out: dict[str, Any] = {}
    touched: dict[str, list[str]] = {}
    for lever in changes:
        spec = _LEVER_SPECS.get(lever) or {}
        if spec.get("kind") in _ELEMENT_U_KINDS and spec.get("role"):
            touched.setdefault(spec["role"], []).append(lever)

    def _read(coord: str, side: dict[str, float]) -> float | None:
        v = side.get(coord)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    for role, levers in touched.items():
        entries = emap.get("roles", {}).get(role) or []
        # The assemblies the WRITER writes for this role and this could not read.
        # Without them a shrunken role is indistinguishable from a small one.
        missing = (emap.get("unresolved") or {}).get(role) or []
        row: dict[str, Any] = {
            "unit": "W/(m²K)",
            "levers": sorted(levers),
            "applied": sorted(l for l in levers if l in (applied or [])),
            "assemblies": [],
            "cell": None,
            "before": None,
            "after": None,
        }
        notes: list[str] = []
        sources: set[str] = set()
        for entry in entries:
            b = _read(entry["u_cell"], before)
            src = "the recalculated baseline"
            if b is None:
                b = entry["cached_u"]
                src = "the workbook's cached value"
            sources.add(src)
            a = _read(entry["u_cell"], after)
            asm_row: dict[str, Any] = {
                "assembly": entry["assembly"], "cell": entry["u_cell"],
                "before": b, "after": a, "before_source": src,
                "area_rows": len(entry["area_cells"]),
            }
            # The area is read on BOTH sides: an opaque assembly's area is not
            # invariant under every lever (a window rescale changes the wall area
            # it is deducted from), so a mean must weight each side with its own.
            for side, side_values in (("before", before), ("after", after)):
                cells = entry["area_cells"]
                vals = [_read(c, side_values) for c in cells]
                if cells and all(v is not None for v in vals):
                    asm_row[f"area_m2_{side}"] = sum(vals)
            if "area_m2_after" in asm_row or "area_m2_before" in asm_row:
                asm_row["area_m2"] = asm_row.get("area_m2_after",
                                                 asm_row.get("area_m2_before"))
            row["assemblies"].append(asm_row)
        if len(sources) == 1:
            row["before_source"] = next(iter(sources))
        elif sources:
            row["before_source"] = "mixed — see each assembly's before_source"
            notes.append(
                "these assemblies did not all read their 'before' the same way — one "
                "came from the recalculated baseline and another from the workbook's "
                "Excel cache, so no combined before/after is reported")
        # A cell the recalculated copy did not return is said, not skipped: an
        # absent U is the signature of a cell that broke, and it must not be
        # smuggled into a mean or read as "unchanged".
        unreadable = [a["cell"] for a in row["assemblies"] if a["after"] is None]
        if unreadable:
            notes.append("the recalculated copy returned no U-value for "
                         + ", ".join(unreadable))
        if missing:
            # Copied: the map is memoised per file, so the row must not hand a
            # caller a handle on the cache.
            row["unresolved"] = [dict(m) for m in missing]
            plural = "assembly" if len(missing) == 1 else "assemblies"
            notes.append(
                f"{len(missing)} {role} {plural} this lever also writes could not be "
                "read back — "
                + "; ".join(f"{m['assembly']} ({m['why']})" for m in missing)
                + f" — so no single {role} U-value is reported"
                + (", only the ones listed" if entries else ""))
        # ``cell``/``before``/``after`` are filled only for a WHOLE role: every
        # assembly the writer touches located, one reading rule on the before side,
        # and — for several assemblies — an exact area weighting.
        whole = bool(entries) and not missing and len(sources) <= 1
        if not entries:
            notes.insert(0, f"this workbook has no {role} assembly whose U-value result "
                            f"cell could be located in 'U-values', so no U is reported")
        elif whole and len(row["assemblies"]) == 1:
            only = row["assemblies"][0]
            row["cell"] = only["cell"]
            row["before"], row["after"] = only["before"], only["after"]
        elif whole:
            mean_b, _area_b = _weighted_u(row["assemblies"], "before")
            mean_a, area_a = _weighted_u(row["assemblies"], "after")
            if mean_b is not None and mean_a is not None:
                row["before"], row["after"] = mean_b, mean_a
                row["mean_basis"] = (
                    f"area-weighted over {len(row['assemblies'])} assemblies, "
                    f"{area_a:.2f} m² (areas read from this workbook's own area rows)")
            else:
                why = ("their U-values are not all readable in the recalculated copy"
                       if unreadable else "their areas are not all readable exactly")
                notes.append(
                    f"{role} has {len(row['assemblies'])} assemblies and {why}, so no "
                    "mean is reported — each assembly's own before/after is listed")
        # No single cell speaks for the role: list the ones that were read, so a
        # partial can never be mistaken for the honest single-assembly shape.
        if row["cell"] is None and row["assemblies"]:
            row["cells"] = [a["cell"] for a in row["assemblies"]]
        if role == "floor" and entries:
            # The EnerPHit component-method check that motivated this unit will read
            # this row. What is reported is the assembly's ELEMENT U from 'U-values';
            # PHPP's ground-coupled heat loss uses the ISO 13370 reduction factor,
            # which is a different figure on the 'Ground' sheet and is not read here.
            notes.append(
                "this is the assembly's element U-value as computed in 'U-values'; for "
                "a ground-coupled floor PHPP's own heat loss additionally applies the "
                "ISO 13370 ground reduction, which is a separate figure on 'Ground' "
                "and is not what is reported here")
        if not row["applied"]:
            notes.append("none of these levers was written (see not_writable), so "
                         "before and after are two readings of the same input")
        if emap.get("note"):
            notes.append(emap["note"])
        if notes:
            row["note"] = "; ".join(notes)
        out[role] = row

    # ── windows ───────────────────────────────────────────────────────────────
    win_levers = [l for l in changes if l in _WINDOW_U_LEVERS]
    if win_levers:
        planes = [w for w in (emap.get("windows") or []) if w["populated"]]
        row = {
            "unit": "W/(m²K)",
            "levers": sorted(win_levers),
            "applied": sorted(l for l in win_levers if l in (applied or [])),
            "cell": None, "before": None, "after": None,
            "planes": [],
        }
        for w in planes:
            b = _read(w["cell"], before)
            row["planes"].append({
                "plane": w["plane"], "named_range": w["named_range"], "cell": w["cell"],
                "label": w.get("label"),
                "before": b if b is not None else w["cached"],
                "after": _read(w["cell"], after),
            })
        win_notes: list[str] = []
        if not planes:
            win_notes.append("this workbook publishes no mean installed window U-value "
                             "(Output_Uw_vertikal / _geneigt / _horizontal are empty), "
                             "so none is reported — PHPP derives Uw per window type "
                             "from the glazing and frame records")
        elif len(planes) == 1:
            only = row["planes"][0]
            row["cell"], row["before"], row["after"] = only["cell"], only["before"], only["after"]
            note = (f"PHPP's own mean installed Uw for the {only['plane']} window "
                    f"plane ({only['named_range']}), area-weighted by the workbook")
            # Quote the workbook's OWN label for the row, verbatim: on EN V10.6 it
            # reads "Windows/Entrance doors (UW/D,installed)", so entrance doors are
            # inside this mean. An EnerPHit window criterion is a different
            # population, and this note is all the answer layer has to go on
            # (review of this unit, 2026-08-23).
            if only.get("label"):
                note += (f'; this workbook labels that row "{only["label"]}" — read the '
                         "label literally, it names the population the mean covers")
            win_notes.append(note)
        else:
            win_notes.append(f"this workbook has {len(planes)} window planes and PHPP "
                             "publishes one mean Uw per plane with no cell spanning "
                             "them, so each plane is listed and no overall mean is given")
        if not row["applied"]:
            win_notes.append("none of these levers was written (see not_writable), so "
                             "before and after are two readings of the same input")
        row["note"] = "; ".join(win_notes)
        out["windows"] = row
    return out


# ── Main entry point ───────────────────────────────────────────────────────────


class _NRRef:
    """Minimal shim exposing ``._wb`` so ``_nr_cell_ref`` can resolve named ranges
    against an already-open openpyxl workbook (avoids a second file open)."""

    def __init__(self, wb: "openpyxl.Workbook"):
        self._wb = wb


def _resolve_output_coords(wb: "openpyxl.Workbook") -> dict[str, str]:
    """Resolve each ``_VALIDATION_OUTPUT_RANGES`` KPI key to a ``Sheet!A1`` coord.

    Driven by the workbook's own ``defined_names`` (via the importer's
    ``_nr_cell_ref``), never hard-coded ``Verification!I36``-style refs.
    """
    coords: dict[str, str] = {}
    for nr_name, kpi_key in _VALIDATION_OUTPUT_RANGES.items():
        coord = _nr_cell_ref(_NRRef(wb), nr_name)
        if "!" in coord:
            coords[kpi_key] = coord
    return coords


# ── Caller-chosen extra cells ──────────────────────────────────────────────────
#
# Test 7 (2026-08-21, conversation 787d964f7cff) turn 3 asked "check it against the
# EnerPHit component method instead of Classic". The limits PHPP writes beside each
# KPI (Verification!K36, K43, …) are cells like any other, and after a what-if they
# belong to the VARIANT, not to the baseline — but nothing could ask for them: the
# recalc read filtered to the Output_* KPIs and threw the rest of the workbook away
# (``docs/phpp-graph.md``: read them from the same recalculated workbook as the
# KPI values, never mix a variant's I36 with the baseline's AY55).
# ``extra_coords`` is that hook: any coordinate rides the SAME
# LibreOffice pass as the KPIs, exact and uncoerced.

#: A1 *shape*, with or without ``$`` anchors — three letters and seven digits are
#: as long as a real coordinate gets. The comment here used to claim it enforced
#: Excel's limits; it bounds LENGTH, and ``ZZZ9999999`` (column 18,278, row
#: 9,999,999) sailed straight through it. :func:`_a1_out_of_range` is the range
#: check, and it runs on every coordinate (C2 review, test 7).
_A1_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d{1,7})$")

#: Excel's sheet: 16,384 columns (A..XFD) × 1,048,576 rows.
_MAX_COL, _MAX_ROW = 16384, 1048576


def _a1_out_of_range(cell: str) -> str | None:
    """Why ``cell`` is not a cell of any Excel sheet, or ``None`` when it is.

    A coordinate past the sheet's edge that reached the recalc would come back
    absent — and this module reserves "absent" for a cell the change actually
    broke, so it has to be refused here instead.
    """
    from openpyxl.utils import column_index_from_string

    m = _A1_RE.match(cell)
    if m is None:
        return None                      # not A1-shaped at all; the caller says so
    col, row = column_index_from_string(m.group(1).upper()), int(m.group(2))
    if col > _MAX_COL:
        return (f"column {m.group(1).upper()} is past Excel's last column "
                f"(XFD, {_MAX_COL})")
    if not 1 <= row <= _MAX_ROW:
        return f"row {row} is outside Excel's rows (1..{_MAX_ROW})"
    return None


@lru_cache(maxsize=8)
def _sheet_names(source: str, _signature: tuple) -> tuple[str, ...]:
    """This workbook's sheet names, read once per (path, mtime, size)."""
    wb = openpyxl.load_workbook(source, read_only=True, data_only=True, keep_links=False)
    try:
        return tuple(wb.sheetnames)
    finally:
        wb.close()


def _validate_extra_coords(source_path: Path, extra_coords: Any) -> tuple[str, ...]:
    """Normalise caller-chosen ``Sheet!A1`` coordinates, or raise naming the bad one.

    Validation happens BEFORE the write and recalc phases on purpose: a typo in
    the sixth coordinate must not cost a 60 s LibreOffice run to discover, and a
    coordinate silently dropped would come back as "unreadable" — indistinguishable
    from a cell the change actually broke, which is the one thing this module must
    never blur. The sheet is matched case-insensitively and normalised to the
    workbook's own spelling, and ``'Annual heating'!C19`` (Excel's quoting for a
    name with a space) is accepted.
    """
    if not extra_coords:
        return ()
    if isinstance(extra_coords, str):
        raise ValueError(
            f"extra_coords must be a list of 'Sheet!A1' coordinates, not the string "
            f"{extra_coords!r}")
    sheets = _sheet_names(str(source_path), _file_signature(source_path))
    by_lower = {s.lower(): s for s in sheets}
    out: list[str] = []
    for raw in extra_coords:
        if not isinstance(raw, str) or "!" not in raw:
            raise ValueError(
                f"{raw!r} is not a 'Sheet!A1' coordinate — extra_coords names cells "
                f"in this workbook (e.g. 'Verification!K36')")
        sheet, _, cell = raw.partition("!")
        sheet = sheet.strip().strip("'")
        cell = cell.replace("$", "").strip().upper()
        if not _A1_RE.match(cell):
            raise ValueError(f"{raw!r} is not a 'Sheet!A1' coordinate: {cell!r} is not "
                             f"an A1 cell reference")
        out_of_range = _a1_out_of_range(cell)
        if out_of_range:
            raise ValueError(f"{raw!r} is not a cell of any sheet: {out_of_range}")
        real = by_lower.get(sheet.lower())
        if real is None:
            raise ValueError(
                f"{raw!r} names sheet {sheet!r}, which this workbook does not have. "
                f"Its sheets are: {', '.join(sheets)}")
        coord = f"{real}!{cell}"
        if coord not in out:
            out.append(coord)
    return tuple(out)


# ── Verification gate ──────────────────────────────────────────────────────────
#
# Relative tolerance for "the recalculation reproduced Excel's own number".
# Excel and LibreOffice differ in the last bits of IEEE-754 accumulation order,
# so an exact == would reject healthy files; 0.5 % is far tighter than any
# physically meaningful KPI difference and far looser than float noise.
_BASELINE_TOL = 0.005


def _close(a: float, b: float, tol: float = _BASELINE_TOL) -> bool:
    scale = max(1.0, abs(a), abs(b))
    return abs(a - b) <= tol * scale


def _cached_outputs(source_path: Path, coords: dict[str, str]) -> dict[str, float]:
    """The KPI values Excel last wrote into the file — read, never recalculated."""
    out: dict[str, float] = {}
    wb = openpyxl.load_workbook(source_path, data_only=True, read_only=True)
    try:
        for key, coord in coords.items():
            sheet, _, cell = coord.replace("$", "").partition("!")
            try:
                v = wb[sheet][cell].value
            except (KeyError, ValueError, TypeError):
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[key] = float(v)
    finally:
        wb.close()
    return out


@lru_cache(maxsize=8)
def _baseline(source: str, _signature: tuple, coord_items: tuple) -> dict[str, Any]:
    """Recalculate the *unmodified* workbook and check it reproduces Excel's cache.

    Cached on ``(path, mtime, size)`` because the answer is a property of the file:
    one full recalculation pays for every what-if run against it afterwards.

    The element-U probes ride this same recalculation (``probes`` in the result).
    They are resolved here rather than passed in on purpose: a probe map that came
    from the caller would be part of the cache key, and two callers with different
    maps would pay for two full gate recalculations of the same unchanged file.
    They are also deliberately NOT part of the gate: the gate's question is whether
    the KPIs Excel cached reproduce outside Excel, and widening it would turn a
    U-value rounding into an "unverified" workbook.
    """
    coords = dict(coord_items)
    cached = _cached_outputs(Path(source), coords)
    if not cached:
        return {"status": "unverified",
                "reason": "the workbook holds no cached KPI values to verify against"}

    probes = dict((_element_u_map(source, _signature) or {}).get("coords") or {})
    try:
        recalced, numeric, _cells, recalc_path = phpp_bridge.read_recalculated(
            source, {**coords, **probes}, BREAK_SCAN_SHEETS)
    except phpp_bridge.RecalcUnavailable as exc:
        return {"status": "failed", "reason": str(exc)}
    except BaseException as exc:  # noqa: BLE001 - verification never raises
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"status": "failed", "reason": str(exc)}
    recalced, probe_values = _probe_split(recalced)

    mismatches = [
        {"kpi": k, "cached": cached[k], "recalculated": recalced.get(k)}
        for k in sorted(cached)
        if k not in recalced or not _close(cached[k], recalced[k])
    ]
    if mismatches:
        return {
            "status": "unverified",
            "reason": "recalculating this workbook does not reproduce the values Excel "
                      "cached in it, so no recalculated KPI can be trusted",
            "checked": len(cached),
            "mismatches": mismatches[:10],
        }
    # ``recalc_path`` is the recalculated baseline workbook itself. It is kept so a
    # caller's ``extra_coords`` "before" values come from the SAME recalculation the
    # KPIs came from — one file read, no second soffice run — instead of from the
    # workbook's Excel cache, which the gate only ever checked for the KPIs.
    return {"status": "verified", "checked": len(cached), "values": recalced,
            "numeric_cells": numeric, "probes": probe_values,
            "recalc_path": recalc_path}


def verified_baseline(source_path: str | Path, coords: dict[str, str]) -> dict[str, Any]:
    """Verified exact KPIs for the unmodified workbook (see :func:`_baseline`)."""
    p = Path(source_path)
    try:
        sig = _file_signature(p)
    except OSError as exc:
        return {"status": "failed", "reason": str(exc)}
    return _baseline(str(p), sig, tuple(sorted(coords.items())))


#: How the "before" side of ``extra_coords`` was read, stated on every row.
_EXTRA_FROM_RECALC = "the recalculated baseline"
_EXTRA_FROM_CACHE = ("the workbook's Excel cache — the recalculated baseline was no "
                     "longer on disk")


@lru_cache(maxsize=16)
def _extra_before(recalc_path: str, source: str, coords: tuple[str, ...]) -> tuple:
    """``({coord: value}, source_label)`` for the baseline side of ``extra_coords``.

    Read from the gate's own recalculated workbook — the same pass the baseline
    KPIs came from, so a "before" and its KPI cannot disagree about which engine
    produced them. That file is a temp dir the recalc reaper clears after 6 h; if
    it is gone the values fall back to the workbook's Excel cache and the row SAYS
    so, rather than quietly mixing two engines the way ``element_u`` refuses to.
    """
    if not coords:
        return {}, _EXTRA_FROM_RECALC
    if recalc_path and Path(recalc_path).exists():
        try:
            return dict(phpp_bridge.read_values(recalc_path, list(coords))), _EXTRA_FROM_RECALC
        except Exception:  # noqa: BLE001 — a missing reader degrades to the cache
            pass
    out: dict[str, Any] = {}
    try:
        wb = openpyxl.load_workbook(source, data_only=True, read_only=True, keep_links=False)
    except Exception:  # noqa: BLE001 — no "before" is honest; a made-up one is not
        return {}, _EXTRA_FROM_CACHE
    try:
        for coord in coords:
            sheet, _, cell = coord.partition("!")
            try:
                v = wb[sheet][cell].value
            except (KeyError, ValueError, TypeError):
                continue
            if v is not None and v != "":
                out[coord] = v
    finally:
        wb.close()
    return out, _EXTRA_FROM_CACHE


def _split_missing_extras(missing: list[str],
                          before: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(blank, unreadable)`` for the caller's cells that came back absent.

    B2a reported both as ``extra_unreadable``, which reads as "the change broke
    it" — and the reviewer's probe put ``Verification!W11`` on that list, a cell
    that is simply empty on this file (it DOES carry a formula,
    ``=IF(T11="",Data!$A$672,IF(AND(AC9=1,AC11=2),"EnerPHit is only possible for
    retrofits",""))``, and still yields nothing, which is why formula presence
    cannot make the split). The two are not the same claim, so they are no longer
    the same list:

    ``blank``
        the BEFORE side had nothing there either, so the change lost nothing.
    ``unreadable``
        it HAD a value on the before side and is absent now. LibreOffice writes no
        readable ``#DIV/0!``, so absence is the only evidence the change broke it.

    One source decides it: ``before``, which
    :func:`_extra_before` read from the recalculated baseline — the same pass the
    baseline KPIs came from — and only falls back to Excel's cache when that file
    is gone, saying so in ``row["extra"]["before_source"]``. The first cut ORed the
    two, which is how a cell the BASELINE RECALCULATION could not read either, but
    whose Excel cache is stale-non-empty, was still reported as broken BY THE
    CHANGE (C2 review). Mixing engines to raise an alarm is the same fault as
    mixing them to report a number.
    """
    blank: list[str] = []
    unreadable: list[str] = []
    for coord in missing:
        (unreadable if before.get(coord) not in (None, "") else blank).append(coord)
    return blank, unreadable


def _apply_changes(wb: "openpyxl.Workbook", wb_cached: "openpyxl.Workbook",
                   changes: dict[str, Any],
                   source_path: Any = None, *,
                   skip_targets: Any = None, only_targets: Any = None,
                   writes_out: dict | None = None) -> tuple[list[str], list[dict[str, str]]]:
    applied: list[str] = []
    not_writable: list[dict[str, str]] = []
    # Cell → value THIS change-set has already written, so a lever whose option list
    # is conditional can see that its prerequisite LANDED *and re-evaluate its own
    # guard against it* (``_derived_options``). The VALUE is the part the C2 review
    # found missing: a set of coordinates cannot tell a switch from a write of the
    # value the file already holds, and the second one unlocks nothing. Filled from
    # component writes, which is every lever a guard has so far been found to read; a
    # scalar prerequisite would need its own coordinate reported out of
    # ``_write_scalar`` first.
    written_cells: dict[str, Any] = {}
    # …which is why those levers go LAST. A change-set that makes the file a
    # retrofit and checks it against EnerPHit has to write T9 before T11's value is
    # validated, and the caller's dict order is not a promise about that. ``sorted``
    # is stable, so everything else keeps the order it arrived in.
    ordered = sorted(changes.items(),
                     key=lambda kv: bool((_LEVER_SPECS.get(kv[0]) or {})
                                         .get("conditional_options")))
    for lever, value in ordered:
        spec = _LEVER_SPECS.get(lever)
        if spec is None:
            not_writable.append({"lever": lever, "action": "Unknown lever."})
            continue

        kind = spec.get("kind")
        journal = getattr(wb, "_arx_write_log", None)
        journal_start = len(journal) if journal is not None else 0
        if kind == "not_an_input":
            # Never write, never pretend: name the categorical lever that exists.
            row = {"lever": lever, "action": spec["action"]}
            if spec.get("instead"):
                row["instead"] = spec["instead"]
                alt = _LEVER_SPECS.get(spec["instead"]) or {}
                if source_path is not None and alt.get("option_list"):
                    row["options"] = _lever_options(source_path, spec["instead"])
            not_writable.append(row)
            continue
        if kind == "component":
            info: dict[str, Any] = {}
            # A spec that also names a defined name owns exactly that cell: the
            # selector levers resolve their target from the workbook's own
            # ``defined_names`` and use the validation only for the option list.
            restrict = None
            if spec.get("named_ranges"):
                restrict = [f"{s}!{start}"
                            for n in spec["named_ranges"]
                            for s, start, _end in _resolve(wb, n)]
            if spec.get("named_ranges") and not restrict:
                ok, detail = False, (
                    f"this workbook carries no defined name "
                    f"{' / '.join(spec['named_ranges'])}, so the cell this lever "
                    f"writes cannot be resolved — nothing was written")
            else:
                ok, detail = _write_component(
                    wb, wb_cached, source_path, spec["option_list"], value,
                    skip_targets=skip_targets, only_targets=only_targets,
                    restrict_to=restrict,
                    explain_blank=bool(spec.get("conditional_options")),
                    unlocked_by=written_cells,
                    info_out=info)
            written_cells.update({c: info.get("value")
                                  for c in (info.get("written") or ())})
            if writes_out is not None:
                writes_out[lever] = info
        elif kind == "u_value":
            ok, detail = _write_u_value(wb, wb_cached, spec["role"], value)
        elif kind == "insulation_lambda":
            ok, detail = _write_insulation_lambda(wb, wb_cached, spec["role"], value)
        elif kind == "insulation_thickness":
            ok, detail = _write_insulation_thickness(wb, wb_cached, spec["role"], value)
        elif kind == "climate":
            # Same write path as a scalar — _write_scalar resolves to the leaf and
            # refuses a formula cell — but the value is a name, not a number.
            ok, detail = _write_scalar(wb, wb_cached, spec.get("named_ranges", []), value)
        elif kind == "column":
            ok, detail = _write_column(wb, spec.get("named_ranges", []), value)
        elif kind == "area_scale":
            ok, detail = _write_area_scale(wb, spec.get("named_ranges", []), value)
        else:  # scalar
            v = _to_fraction(value) if spec.get("transform") == "fraction" else value
            ok, detail = _write_scalar(wb, wb_cached, spec.get("named_ranges", []), v)

        if ok:
            applied.append(lever)
            if writes_out is not None:
                row = writes_out.setdefault(lever, {})
                row["detail"] = detail
                all_writes = getattr(wb, "_arx_write_log", None) or []
                # Each entry carries the unit of its own cell (``_safe_set``), so
                # the ledger can validate a quoted ``350 mm`` or ``0.035 W/(mK)``
                # against the exact input cell. The row deliberately carries no
                # unit: one per lever kind named the lever, and ``wall_u``'s
                # W/(m²K) was published on every thickness cell it wrote.
                row["writes"] = [dict(item) for item in all_writes[journal_start:]]
        else:
            not_writable.append({"lever": lever, "action": detail or spec["action"]})
    return applied, not_writable


def _named_range_targets(source: Any, names: tuple[str, ...]) -> list[str]:
    """The cells ``names`` resolve to in ``source`` (a session or a workbook path).

    The same pin ``_apply_changes`` and ``writable_levers`` apply, in the one shape
    ``_lever_options`` can use: it is handed a path, they are handed an open
    workbook and a compiled session respectively.
    """
    if not names:
        return []
    knowledge = _knowledge_attr(source, "named_ranges", None)
    if isinstance(knowledge, dict) and knowledge:
        return [c for n in names for c in (knowledge.get(n, {}).get("cells") or [])]
    try:
        wb = openpyxl.load_workbook(source, read_only=True, data_only=True,
                                    keep_links=False)
    except Exception:  # noqa: BLE001 — an unreadable file degrades to "no pin"
        return []
    try:
        return [f"{sheet}!{start}" for n in names
                for sheet, start, _end in _resolve(wb, n)]
    finally:
        wb.close()


def _lever_options(source: Any, lever: str, *, limit: int = 12) -> dict[str, Any]:
    """The catalogue a component lever accepts, for a refusal that teaches.

    A refusal that does not carry the vocabulary invites the next guess — the
    exact failure that made a real session burn its budget on ``window_u`` /
    ``roof_u`` / ``wall_u``.

    ``write_targets`` is the list the WRITER would write, not every cell that
    shares the catalogue: a lever that also names a defined name owns exactly that
    cell, and ``_apply_changes`` / ``writable_levers`` already pin it there. This
    used to report the unpinned list, which is harmless on the reference file (the
    certification selector is the only cell validated against
    ``PHPP_Daten_Zertifizierungstyp``) and a lie on any file with a second one.
    """
    from . import component_select as cs

    spec = _LEVER_SPECS.get(lever) or {}
    option_list = spec.get("option_list")
    if not option_list:
        return {}
    try:
        targets = cs.component_cells(source, option_list)
        if not targets:
            return {"option_list": option_list, "values": [],
                    "reason": "this workbook offers no writable cell for that list"}
        names = tuple(spec.get("named_ranges") or ())
        if names:
            pinned = set(_named_range_targets(source, names))
            kept = [t for t in targets if t in pinned]
            if not kept:
                return {"option_list": option_list, "values": [], "write_targets": [],
                        "reason": (f"{option_list} is validated at "
                                   f"{', '.join(targets[:4])}, but this lever writes "
                                   f"the cell {' / '.join(names)} names, and that "
                                   f"cell carries no such list in this workbook")}
            targets = kept
        payload = cs.list_options(source, targets[0])
        return {
            "option_list": option_list,
            "source": (payload.get("source") or {}).get("cited_as"),
            "current": payload.get("current"),
            "option_count": payload.get("option_count"),
            "values": [o["value"] for o in payload.get("options") or []
                       if not o["placeholder"]][:limit],
            "write_targets": targets[:limit],
        }
    except Exception as exc:  # noqa: BLE001 — a missing catalogue degrades, never blocks
        return {"option_list": option_list, "values": [], "reason": str(exc)}


#: Recalcs allowed to run at once. LibreOffice is the contended resource and each
#: instance is a process; six was the measured knee — a wave of six read in the
#: same wall-clock as a wave of one.
RECALC_MAX_CONCURRENCY = _i_env("PLATFORM_RECALC_MAX_CONCURRENCY", 6)

#: Cross-CALL bound. Each sweep bounds its own wave, but two concurrent sweeps
#: (parallel turns, or a turn plus the canary) could stack 12 soffice processes;
#: the semaphore makes the limit global to the process instead of per-call.
import threading as _threading
_RECALC_GATE = _threading.BoundedSemaphore(RECALC_MAX_CONCURRENCY)


#: The temp-directory names this module is allowed to delete. A path that does
#: not start with one of these is not ours, whatever it looks like, and the
#: difference between "an intermediate" and "the customer's upload directory" is
#: one bad join away.
_REMOVABLE_PREFIXES = ("recalc_", "phpp_sweep_")


def _discard_intermediate(path) -> bool:
    """Remove a temp directory this sweep created. Never raises, never guesses.

    MEASURED 2026-09-08, one `evaluate_change` on the reference workbook:
    **27.9 MB left behind** in three directories -- an 8.8 MB sweep copy and two
    recalculated workbooks at 9.4 and 9.6 MB. Nothing deleted them at the end of
    the turn; `_reap_stale` collects them only after six hours, and only on the
    next sweep. On a 6.66 EUR VPS a conversation of ten what-ifs is a quarter of
    a gigabyte of files whose values are already in memory.

    The gate's own recalculated baseline is NOT passed here: `_extra_before`
    reads it back to answer "what was this cell before?", and deleting it would
    silently downgrade every such row to the workbook's Excel cache.
    """
    from pathlib import Path as _Path

    if not path:
        return False
    target = _Path(path)
    if target.is_file():
        target = target.parent
    if not target.name.startswith(_REMOVABLE_PREFIXES):
        return False
    try:
        shutil.rmtree(target, ignore_errors=True)
        return True
    except OSError:  # pragma: no cover - ignore_errors already swallows most
        return False


def _pool_failure_reason(exc: BaseException) -> str:
    """Return a bounded, actionable reason for a worker-pool failure."""
    return (f"recalc worker pool failed: {type(exc).__name__}: "
            f"{str(exc)[:500]}")


def _sweep_out_dir() -> Path:
    """A fresh directory for this sweep's per-variant workbook copies.

    Reaps first, then creates. Two things this fixes, neither of them a crash:

    * **Where.** The root was ``tempfile.gettempdir()`` and nothing could move it.
      A sweep writes one ~10 MB openpyxl copy per variant (plus a ``_SLOT`` copy
      per slot when a broken component write is diagnosed), and on the production
      box that is a 6.66 €/month VPS with 4 vCPU / 8 GB. ``settings.SWEEP_DIR``
      names another volume; empty keeps today's behaviour exactly.
    * **Who cleans up.** Nothing ever deleted a ``phpp_sweep_*`` directory — not
      on success, not on failure. ``phpp-graph/phpp/recalc.py::_reap_stale``
      already reaped the two LibreOffice prefixes beside it, so the sweep prefix
      joined that one sweep rather than getting a second reaper of its own.

    The reap is wired HERE, at the start of a sweep, and not to a timer: there is
    exactly one worker (Qdrant is single-writer), the natural trigger is "we are
    about to write tens of MB into this root", and a timer is another lifecycle to
    own. ``_reap_stale`` swallows its own exceptions, so a failed tidy-up can cost
    a directory but never a measurement.

    ``settings.SWEEP_DIR`` is read at CALL time, not at import: ``conftest.py``'s
    autouse ``_isolate_state`` repoints the runtime's directories per test, and a
    module-level constant would not follow it.
    """
    from .settings import settings

    try:
        from phpp import recalc as _recalc  # sys.path prepared by phpp_bridge
    except Exception:  # noqa: BLE001 — no phpp means no recalc; still hand back a dir
        return Path(tempfile.mkdtemp(prefix="phpp_sweep_"))
    _recalc._reap_stale(configured=settings.SWEEP_DIR)
    return _recalc._mkdtemp(_recalc._SWEEP_PREFIX, settings.SWEEP_DIR)


def _write_variant_worker(source_path_str: str, changes: dict,
                          dst_str: str, skip_targets: list | None = None,
                          only_targets: list | None = None,
                          known_breaking: dict | None = None
                          ) -> tuple[list, list, dict, dict]:
    """One variant's copy+write+save, self-contained for a process pool.

    The write phase was the batch's remaining serialization: openpyxl load +
    apply + save is CPU-bound at ~13-15 s per variant and the GIL makes threads
    useless for it, so two variants paid ~26 s where two cores could pay ~15.
    Each worker loads its own data_only view of the source — that re-pays the
    ~4 s the shared-workbook optimisation saved, and buys the parallelism that
    is worth more. Runs in a spawned process: everything it touches arrives via
    arguments, nothing via shared state, which is what makes it safe around a
    codebase whose recalc results must never be corrupted quietly.

    ``known_breaking`` is the one piece of state that HAS to arrive that way, and
    it did not.  ``_write_component`` skips a slot proven to break the model by
    reading ``_BREAKING_SLOTS`` — a module global of the process it runs in.  In a
    pool worker that global is not the parent's: measured on this machine
    (2026-08-31, ``multiprocessing.get_start_method() == 'spawn'``), a parent
    holding one verdict handed its child a memory of size **0**.  So a rescue
    taught the parent a culprit slot and every later parallel write went straight
    back into it — the cache's own docstring promise ("afterwards the culprit is
    skipped before anything is written") held only on the serial single-variant
    path.  ``None`` means "leave this process's memory alone" (the in-process
    callers, whose memory is the real one); a dict — including ``{}`` — means
    "this process's memory for this file IS exactly this", which is what makes a
    worker's behaviour independent of ``fork`` vs ``spawn``.
    """
    import shutil as _sh
    from pathlib import Path as _P

    import openpyxl as _px

    source, dst = _P(source_path_str), _P(dst_str)
    if known_breaking is not None:
        seed_breaking(source, known_breaking)
    _sh.copyfile(source, dst)
    wb = _px.load_workbook(dst, data_only=False, keep_vba=False)
    try:
        coords = _resolve_output_coords(wb)
        cached = _px.load_workbook(source, data_only=True, keep_vba=False)
        writes: dict = {}
        try:
            applied, not_writable = _apply_changes(
                wb, cached, changes, source, skip_targets=skip_targets,
                only_targets=only_targets, writes_out=writes)
        finally:
            cached.close()
        wb.save(dst)
    finally:
        wb.close()
    return applied, not_writable, coords, writes


def evaluate_designs(source_path: str | Path, variants: list[dict[str, Any]],
                     out_dir: Path | None = None, *,
                     extra_coords: list[str] | None = None) -> list[dict[str, Any]]:
    """Evaluate several what-ifs against ONE baseline, in one call.

    ``evaluate_design`` is one changes-dict, one recalc, and it re-pays two fixed
    costs every time: resolving the Output_* coordinates and running the
    verification gate (``verified_baseline``, 19.5-26.0 s cold). N what-ifs through
    the tool loop therefore cost N gates, and the loop cannot afford them: tool
    calls dispatch serially and the affordability guard refuses the third unrun,
    so the measured ceiling was two per turn — one when the gate is cold. An agent
    that can propose nine levers and measure two of them is guessing about seven.

    Here the gate and the source workbook are paid ONCE and shared, the writes are
    serial (openpyxl is the cost and it is CPU-bound), and the recalcs go out in
    one bounded wave. Returns one result per variant, in order, each shaped exactly
    like ``evaluate_design``'s — so a caller can treat the two interchangeably.

    A variant that fails to write still returns its row, with ``applied: []`` and
    its ``not_writable`` reasons. A failure in one variant never removes another.

    ``element_u``
    -------------
    Each row also carries the ELEMENT U-VALUES the change produced, read from the
    recalculated copy in the same pass as the KPIs::

        row["element_u"]["roof"] = {
            "cell": "U-values!R109", "before": 0.2877, "after": 0.1366,
            "unit": "W/(m²K)", "levers": [...], "applied": [...],
            "assemblies": [{"assembly": "Roof TBC", "cell": "U-values!R109",
                            "before": ..., "after": ..., "area_m2": 67.07,
                            "area_rows": 6,
                            "before_source": "the recalculated baseline"}],
            "before_source": "the recalculated baseline"}

    A role with several assemblies (wall = EW-1 + EW-2) lists each of them and
    reports the area-weighted mean in ``before``/``after`` with ``cells`` and
    ``mean_basis``; if the areas are not all readable exactly the mean is omitted
    (``None``) and ``note`` says why. ``element_u["windows"]`` appears when a
    glazing/frame component lever was ASKED FOR — it is keyed on the change-set,
    not on the write — and this workbook publishes a mean installed Uw
    (``Output_Uw_vertikal`` and friends). Presence is not evidence of a write:
    ``element_u["windows"]["applied"]`` lists the levers that actually landed and
    is empty when the pick was refused, exactly as for the insulation roles. (A3's
    reviewer, 2026-08-22: this paragraph used to say "was written", which promised
    a stronger thing than the code does.)

    ``extra_coords``
    ----------------
    Any ``Sheet!A1`` coordinates the caller wants read EXACTLY out of the same
    LibreOffice pass as the KPIs — no second recalc, no coercion::

        row["extra"] = {"before": {"Verification!K36": 30},
                        "after":  {"Verification!K36": 25,
                                   "Verification!AA18": False},
                        "before_source": "the recalculated baseline"}
        row["extra_blank"] = ["Verification!W11"]      # empty in this workbook
        row["extra_unreadable"] = ["Verification!K39"]  # had a value, gone now

    ``before`` is read from the gate's own recalculated baseline (see
    :func:`_extra_before`), ``after`` from this variant's copy, so the two sides
    are the same engine — never a variant's ``I36`` beside the baseline's limit,
    the mix ``docs/phpp-graph.md`` warns about. Values arrive
    as they are: ``"-"`` stays the string ``"-"`` (PHPP's own "no criterion applies"
    marker under the EnerPHit component method) and ``FALSE`` stays a bool.

    A coordinate that is not readable after the recalculation is ABSENT from
    ``after`` and named in ONE of two lists, each present only when non-empty
    (:func:`_split_missing_extras`):

    * ``extra_blank`` — nothing was there to lose: the BEFORE side returned no
      value for it either. ``Verification!W11`` on the reference file is the case
      that made this split necessary — it is the "EnerPHit is only possible for
      retrofits" guard, ``""`` while the guard does not fire, and reporting it as
      unreadable read as "the change broke it".
    * ``extra_unreadable`` — it HAD a value on the before side and is absent now.
      LibreOffice writes no readable ``#DIV/0!``, so absence is the only evidence
      there is.

    Both are judged against ``before`` alone — the same engine ``after`` came from,
    named in ``before_source``. Excel's stale cache is not a second opinion here:
    ORing it in reported a cell the baseline recalculation could not read either as
    broken BY THE CHANGE (C2 review).

    Both are computed only when a recalculation actually RAN (``exact is not
    None``); when the gate failed, ``recalc["status"]`` is the honest answer for
    every cell at once and neither list appears. Invalid coordinates raise
    ``ValueError`` before any recalc is spent.

    ``cell``/``before``/``after`` are the only fields an answer should quote as
    "the <role> U-value", and they are filled ONLY when the role is whole: every
    assembly ``_find_assemblies(wb, role)`` — the writer's own rule — returns was
    located, and they weight exactly. Any assembly that could not be read back is
    named in ``unresolved`` and the three fields stay ``None`` with ``cells``
    listing what WAS read. Reporting one of two walls in the single-assembly shape
    would be citable to a real cell and still be the wrong number, which is the
    defect class this whole field exists to remove.

    Present only for a recalc that stands: a broken model's cells are unreadable,
    and the levers a caller did not touch are not reported at all. The whole point
    is test 7 — the solver writes a thickness, and the U it produces has to be read
    back rather than restated.

    A variant that BROKE the model
    ------------------------------
    ``recalc["status"] == "broken_by_change"`` carries two fields that say how much
    was actually established, because "the model broke" and "nothing here is an
    improvement" are not the same claim and were once the same sentence
    (:func:`_broken_recalc`)::

        row["recalc"]["diagnosed"]        # was a slot diagnosis run for this variant?
        row["recalc"]["diagnosis_state"]  # DIAGNOSED:   every_slot_breaks |
                                          #              rescue_still_broken |
                                          #              no_slot_reproduces_it |
                                          #              diagnosis_incomplete
                                          # UNDIAGNOSED: no_multi_slot_lever |
                                          #              already_diagnosed |
                                          #              budget_spent |
                                          #              not_a_component_write |
                                          #              not_diagnosed

    Only the first three are entitled to say this workbook has no readable
    measurement of the change. The undiagnosed states say so instead, and carry
    ``known_breaking_slots`` when the slot memory already holds a culprit for those
    values. At most :data:`RESCUE_MAX_PER_CALL` diagnoses are paid for per call,
    once per (lever, value) — a diagnosis is ~30 s of LibreOffice.
    """
    source_path = Path(source_path)
    # Before the write phase, before the wave: a bad coordinate must cost a
    # ValueError, not a 60 s recalc that reports it as "unreadable".
    extra = _validate_extra_coords(source_path, extra_coords)
    if not variants:
        return []
    # Whether WE own this directory. A caller who names one owns its lifetime --
    # deleting a path somebody else chose is how a cleanup becomes an incident.
    owned_out_dir = out_dir is None
    if out_dir is None:
        out_dir = _sweep_out_dir()
    else:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

    # ── write phase ───────────────────────────────────────────────────────────
    # Parallel across PROCESSES for n>=2 (openpyxl is CPU-bound and the GIL makes
    # threads useless for it); the single-variant case keeps the serial path and
    # its shared-workbook optimisation. Verified against the serial path on the
    # reference workbook: identical applied lists and identical deltas.
    written: list[dict[str, Any]] = []
    coords: dict[str, Any] = {}
    targets = [(dict(changes), out_dir / f"{source_path.stem}_SWEEP{i}.xlsx")
               for i, changes in enumerate(variants)]
    if len(targets) == 1:
        wb_cached = openpyxl.load_workbook(source_path, data_only=True, keep_vba=False)
        try:
            changes, saved = targets[0]
            shutil.copyfile(source_path, saved)
            wb = openpyxl.load_workbook(saved, data_only=False, keep_vba=False)
            writes: dict[str, Any] = {}
            try:
                coords = _resolve_output_coords(wb)
                applied, not_writable = _apply_changes(wb, wb_cached, changes, source_path,
                                                       writes_out=writes)
                wb.save(saved)
            finally:
                wb.close()
            written.append({"changes": changes, "path": saved,
                            "applied": applied, "not_writable": not_writable,
                            "writes": writes})
        finally:
            wb_cached.close()
    else:
        import concurrent.futures as _cf

        # The slot verdicts this process holds, handed to every worker: they are a
        # module global, and a worker is a different process (see
        # ``_write_variant_worker``). Read once, before the pool — the rescues
        # below add to it, and a snapshot taken per-submit would make which
        # variants skip the culprit depend on scheduling.
        known_breaking = breaking_snapshot(source_path)
        pool_error: str | None = None
        completed: set[int] = set()
        try:
            with _cf.ProcessPoolExecutor(
                    max_workers=min(len(targets), RECALC_MAX_CONCURRENCY)) as pool:
                futures = [pool.submit(_write_variant_worker, str(source_path),
                                       changes, str(dst), None, None, known_breaking)
                           for changes, dst in targets]
                for index, ((changes, saved), fut) in enumerate(zip(targets, futures)):
                    try:
                        applied, not_writable, wcoords, writes = fut.result()
                    except Exception as exc:  # noqa: BLE001 — preserve per-variant failure
                        pool_error = _pool_failure_reason(exc)
                        break
                    if not coords and wcoords:
                        coords = wcoords
                    written.append({"changes": changes, "path": saved,
                                    "applied": applied, "not_writable": not_writable,
                                    "writes": writes})
                    completed.add(index)
        except Exception as exc:  # noqa: BLE001 — pool creation/shutdown can fail too
            pool_error = pool_error or _pool_failure_reason(exc)

        if pool_error:
            for index, (changes, saved) in enumerate(targets):
                if index in completed:
                    continue
                written.append({"changes": changes, "path": saved,
                                "applied": [], "not_writable": [], "writes": {},
                                "write_error": pool_error})

    # ── the gate, once ────────────────────────────────────────────────────────
    if not coords:
        gate = {"status": "failed", "reason": "no resolvable Output_* ranges"}
    else:
        gate = verified_baseline(source_path, coords)
    baseline = gate.get("values") or {} if gate.get("status") == "verified" else {}
    baseline_scan: frozenset = gate.get("numeric_cells") or frozenset()
    baseline_probes: dict[str, float] = gate.get("probes") or {}

    # ── element U-values: the cells the insulation levers actually move ───────
    # Read in the SAME pass as the KPIs (``phpp_bridge.read_recalculated`` reads the
    # whole recalculated copy and filters by coordinate), so test 7's missing
    # post-change U-values cost no second LibreOffice run.
    emap: dict[str, Any] = {}
    try:
        emap = _element_u_map(str(source_path), _file_signature(source_path)) or {}
    except Exception:  # noqa: BLE001 — no probe map means no element_u, never a failed run
        emap = {}
    read_coords = {**coords, **(emap.get("coords") or {})}

    # ── the caller's own cells, read from the same baseline recalculation ─────
    extra_before: dict[str, Any] = {}
    extra_before_source = _EXTRA_FROM_RECALC
    if extra and baseline:
        vals, extra_before_source = _extra_before(
            gate.get("recalc_path") or "", str(source_path), extra)
        extra_before = dict(vals)

    # ── recalc phase: one bounded wave ────────────────────────────────────────
    exacts: dict[int, Any] = {}
    if baseline:
        active = [(index, w["path"]) for index, w in enumerate(written)
                  if not w.get("write_error")]
        wave = _recalc_wave([path for _index, path in active], read_coords, extra)
        exacts = {index: wave.get(local_index, (None, frozenset(), {}, None))
                  for local_index, (index, _path) in enumerate(active)}

    out: list[dict[str, Any]] = []
    # (lever, normalised value) — NOT the lever alone. Keyed on the lever, a sweep
    # of two frames diagnosed the first and gave the second no diagnosis at all
    # (measured 2026-08-31: rescue attempts ``[(0, 'window_frame_component',
    # '52ud-PH-RAHMEN')]`` for a two-variant call, and variant 1 — a DIFFERENT
    # component — got the identical "nothing here is an improvement"). A culprit
    # slot is proven per VALUE, so what has already been asked is per value too.
    diagnosed: set[tuple[str, str]] = set()
    rescues_run = 0
    for i, w in enumerate(written):
        if w.get("write_error"):
            exact, scan, extra_after, err = (None, frozenset(), {}, w["write_error"])
        else:
            exact, scan, extra_after, err = exacts.get(
                i, (None, frozenset(), {}, "recalc wave returned no result"))
        exact, probes = _probe_split(exact) if exact else (exact, {})
        deltas: dict[str, float] = {}
        broken = _breakage(baseline, exact or {}) if (exact and baseline) else []
        partial = _partial_write(w.get("writes") or {})
        if exact and baseline and broken:
            # Diagnose, then re-measure without the culprit — once per (lever,
            # value) per call and at most RESCUE_MAX_PER_CALL times; the verdict is
            # cached per file so later calls skip up front.
            rescue = None
            rescue_lever: str | None = None
            # Everything a slot diagnosis could speak about: it landed, and it
            # wrote more than one slot.
            candidates = [(lev, info) for lev, info in (w.get("writes") or {}).items()
                          if lev in w["applied"] and len(info.get("targets") or []) >= 2]
            not_diagnosed: str | None = "no_multi_slot_lever" if not candidates else None
            for lever, info in candidates:
                mark = (lever, _value_key(info.get("value", w["changes"].get(lever))))
                if mark in diagnosed:
                    not_diagnosed = not_diagnosed or "already_diagnosed"
                    continue
                if rescues_run >= RESCUE_MAX_PER_CALL:
                    not_diagnosed = "budget_spent"
                    break
                diagnosed.add(mark)
                rescues_run += 1
                not_diagnosed = None
                rescue_lever = lever
                rescue = _rescue_broken_variant(
                    source_path, w["changes"], lever, info, read_coords, baseline,
                    baseline_scan, out_dir, i, extra)
                if rescue:
                    break
                # A candidate whose write carried no option list: the diagnosis
                # does not apply to it, and saying so is the whole point.
                not_diagnosed = "not_a_component_write"
            if rescue and rescue["recalc"].get("status") == "exact":
                exact, deltas, recalc = rescue["exact"], rescue["deltas"], rescue["recalc"]
                probes = rescue.get("probes") or {}
                # The rescued copy is the measurement, so its cells are the ones
                # the caller asked for — the broken copy's are not.
                extra_after = rescue.get("extra") or {}
                w["applied"] = rescue.get("applied") or w["applied"]
                partial = rescue.get("partial_write") or partial
                broken = []
            else:
                deltas = {}
                known_now: dict[str, list[str]] = {}
                if rescue is None:
                    for lev, info in candidates:
                        ks = breaking_slots(source_path, info.get("option_list") or "",
                                            info.get("value", w["changes"].get(lev)))
                        if ks:
                            known_now[lev] = sorted(ks)
                recalc = _broken_recalc(broken, baseline_scan, scan, rescue=rescue,
                                        lever=rescue_lever, not_diagnosed=not_diagnosed,
                                        known_breaking=known_now)
        elif exact and baseline:
            deltas = {k: exact[k] - baseline[k] for k in exact
                      if k in baseline and not _close(exact[k], baseline[k])}
            recalc = {"status": "exact", "values_read": len(exact),
                      "verified_against": "the workbook's own cached values",
                      "baseline_checked": gate.get("checked"),
                      "kpis_moved": len(deltas)}
            if w["applied"] and not deltas:
                recalc["effect"] = ("no KPI changed: the written cells do not reach "
                                    "any KPI in this workbook's formulas")
        elif not baseline:
            recalc = dict(gate)
        else:
            recalc = {"status": "failed", "reason": err or "recalc produced no values"}
        if w.get("write_error"):
            recalc = {"status": "failed", "reason": w["write_error"],
                      "recalc_code": "RECALC_PROCESS_FAILED"}
        if partial:
            recalc["partial_write"] = partial
        row = {
            "changes": w["changes"],
            "writes": {k: {kk: vv for kk, vv in (v or {}).items() if kk != "targets"}
                       for k, v in (w.get("writes") or {}).items()},
            "exact_outputs": exact if (exact and not broken) else {},
            "baseline_outputs": baseline,
            "deltas": deltas,
            "recalc": recalc,
            "applied": w["applied"],
            "not_writable": w["not_writable"],
            "source": str(source_path),
        }
        if broken:
            row["partial_outputs"] = exact or {}
        # The caller's own cells, out of the same pass as the KPIs. Reported even
        # when the model broke — a limit cell that went unreadable is part of the
        # diagnosis — but never invented: absent after means named in
        # ``extra_blank`` or ``extra_unreadable``, and those two lists are the
        # whole honest answer for it.
        if extra:
            after = dict(extra_after or {})
            row["extra"] = {"before": dict(extra_before), "after": after,
                            "before_source": extra_before_source}
            # Only a recalculation that RAN can say a cell is absent. ``exact`` is
            # ``{}`` — falsy — when the recalc ran and returned no KPI at all, and
            # B2a's ``if exact`` therefore stayed SILENT about the caller's cells
            # on exactly the run where they matter most. ``exact is None`` is the
            # honest "it never ran" (gate failed, or the wave raised).
            recalc_ran = exact is not None
            missing = [c for c in extra if c not in after] if recalc_ran else []
            if missing:
                blank, unreadable = _split_missing_extras(missing, extra_before)
                if blank:
                    row["extra_blank"] = blank
                if unreadable:
                    row["extra_unreadable"] = unreadable
        # The U-values the change produced, read from the recalculated copy. Only
        # when the recalc stands: a broken model's cells are unreadable, and an
        # element U printed next to a broken KPI set would be the same "solver
        # output" fiction test 7 caught, one layer down.
        if emap and exact and not broken:
            element_u = _element_u_report(emap, baseline_probes, probes,
                                          w["changes"], w["applied"])
            if element_u:
                row["element_u"] = element_u
        out.append(row)
    if owned_out_dir:
        # The per-variant workbook copies. Measured at 8.8 MB each on the
        # reference workbook, and every value they carry is in `out` by now.
        _discard_intermediate(out_dir)
    return out


def _recalc_wave(paths: list, coords: dict,
                 cells: tuple[str, ...] = ()) -> dict[int, tuple]:
    """Recalculate ``paths`` in one bounded wave: ``{idx: (values, scan, extra, err)}``.

    ``cells`` are the caller's ``extra_coords``; they ride each variant's own
    recalculation (one soffice run per variant, unchanged) and come back RAW.
    """
    import concurrent.futures as _cf

    def _read(idx_path):
        idx, path = idx_path
        try:
            with _RECALC_GATE:
                values, scan, extra, recalc_path = phpp_bridge.read_recalculated(
                    str(path), coords, BREAK_SCAN_SHEETS, cells)
                # The recalculated variant is a pure intermediate: everything it
                # holds is in `values`, `scan` and `extra` by this line, and no
                # caller of this wave reopens it. The gate's baseline goes
                # through `read_recalculated` directly, NOT through here, so it
                # is untouched and `_extra_before` can still read it.
                _discard_intermediate(recalc_path)
                return idx, values, scan, extra, None
        except BaseException as exc:  # noqa: BLE001 - never let a wave raise
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return idx, None, frozenset(), {}, str(exc)

    out: dict[int, tuple] = {}
    if not paths:
        return out
    workers = max(1, min(len(paths), RECALC_MAX_CONCURRENCY))
    with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, values, scan, extra, err in pool.map(_read, list(enumerate(paths))):
            out[idx] = (values, scan, extra, err)
    return out


#: How many slot diagnoses ONE ``evaluate_designs`` call may pay for.
#:
#: A diagnosis is two parallel recalc waves — ~30 s on the reference workbook —
#: and it is what turns "the model broke" into a real number: CLAUDE.md's
#: −22.3 kWh/(m²a) sat behind one slot for three tests. The old bound was implicit
#: and keyed on the LEVER alone, so a sweep of nine different frames diagnosed the
#: first and told the other eight "nothing here is an improvement" having measured
#: nothing about them. The bound is now per (lever, VALUE) — the identity the slot
#: memory itself uses — with this ceiling on the call, so the cost stays bounded
#: and, when it bites, the payload says so instead of inventing a verdict.
RESCUE_MAX_PER_CALL = _i_env("PLATFORM_RESCUE_MAX_PER_CALL", 3)

#: Why a broken variant was not diagnosed, in the words the payload uses.
_NOT_DIAGNOSED: dict[str, str] = {
    "no_multi_slot_lever":
        "no lever in this change-set landed on more than one slot, so there is no "
        "slot for a diagnosis to isolate",
    "already_diagnosed":
        "every multi-slot lever/value in this change-set was already diagnosed for "
        "an earlier variant of this call",
    "budget_spent":
        "this call's diagnosis budget (PLATFORM_RESCUE_MAX_PER_CALL) was spent on earlier "
        "variants",
    "not_a_component_write":
        "the lever that broke it does not write a catalogue slot, so slot-by-slot "
        "diagnosis does not apply",
}


def _broken_recalc(broken: list[str], baseline_scan: frozenset, scan: frozenset, *,
                   rescue: dict | None = None, lever: str | None = None,
                   not_diagnosed: str | None = None,
                   known_breaking: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The payload for a variant whose recalculation came back with KPIs missing.

    The one thing this must never do is say the same sentence about two different
    states of knowledge.  It used to: ``"… the change breaks this workbook's
    model; nothing here is an improvement."`` was hard-coded, and was served
    identically whether the platform had written every slot of the lever alone and
    watched each one break, or had never looked at this variant at all.

    "Nothing here is an improvement" is a claim about the DESIGN.  What a broken
    recalculation supports is a claim about the MEASUREMENT — and only once one was
    attempted.  An undiagnosed variant is precisely the case where the engine has
    not spoken: CLAUDE.md's −22.3 kWh/(m²a) hid behind a single slot of a lever
    that, from here, looked exactly like a dead end.  So the sentence is gone, and
    what stands in its place is what the code actually knows, in prose (``reason``,
    which is the string ``toolkit`` puts in front of the model) and as a slug
    (``diagnosis_state``, so a caller can branch without parsing English).
    """
    head = (f"KPIs unreadable after the change: {', '.join(broken)} — the change "
            f"breaks this workbook's model")
    diag = (rescue or {}).get("slot_diagnosis") or {}
    breaking = list(diag.get("breaking") or ())
    targets = list(diag.get("targets") or ())
    named = lever or diag.get("lever") or "the lever that broke it"

    if rescue is None:
        state = not_diagnosed if not_diagnosed in _NOT_DIAGNOSED else "not_diagnosed"
        why = _NOT_DIAGNOSED.get(state, "no diagnosis was attempted")
        tail = (f"; this variant was NOT diagnosed ({why}), so whether any slot of it "
                f"measures readably is UNMEASURED — not that nothing here is an "
                f"improvement.")
        # …and if the slot memory ALREADY holds a culprit for these values, that is
        # something known, and a re-run is now a different run: `_write_component`
        # skips a proven slot before writing, on the worker as well as here.
        if known_breaking:
            tail += (" Already proven to break this workbook with these values: "
                     + "; ".join(f"{lev} → {', '.join(slots)}"
                                 for lev, slots in sorted(known_breaking.items()))
                     + " — re-running this exact change leaves those slot(s) "
                       "unchanged before writing.")
    elif not targets:
        # A rescue ran and came back without a slot diagnosis. Unreachable through
        # `_rescue_broken_variant` as it stands, and stated rather than assumed:
        # falling through to "no single slot reproduces it" would be a finding
        # nobody produced.
        state = "diagnosis_incomplete"
        tail = ("; a diagnosis ran but returned no per-slot result, so nothing about "
                "which slot causes it was established.")
    elif breaking and len(breaking) == len(targets):
        state = "every_slot_breaks"
        tail = (f"; every one of the {len(targets)} slot(s) {named} writes was written "
                f"alone and every one breaks it too, so this workbook has no readable "
                f"measurement of this change.")
    elif breaking:
        state = "rescue_still_broken"
        tail = (f"; {', '.join(breaking)} was proven to break it and was left unchanged, "
                f"and the model still broke — so the breakage is not that slot alone. "
                f"No readable measurement of this change was obtained.")
    else:
        state = "no_slot_reproduces_it"
        tail = (f"; no single slot of {named} reproduces the breakage on its own, so it "
                f"is the combination that does it, not one slot. No readable "
                f"measurement of this change was obtained.")

    recalc: dict[str, Any] = {
        "status": "broken_by_change", "broken_kpis": broken,
        "reason": head + tail,
        "diagnosed": rescue is not None,
        "diagnosis_state": state,
        "unreadable_cells": _unreadable_cells(baseline_scan, scan),
    }
    if diag:
        recalc["slot_diagnosis"] = diag
    if rescue is None and known_breaking:
        recalc["known_breaking_slots"] = {k: list(v) for k, v in known_breaking.items()}
    return recalc


def _partial_write(writes: dict[str, dict]) -> dict[str, Any]:
    """What a component write left unchanged, per lever — empty when nothing was."""
    out: dict[str, Any] = {}
    for lever, info in (writes or {}).items():
        if info.get("skipped"):
            out[lever] = {
                "written": info.get("written") or [],
                "skipped": info.get("skipped"),
                "note": (f"{lever} written to {len(info.get('written') or [])} of "
                         f"{len(info.get('targets') or [])} slot(s); the skipped slot(s) "
                         "keep their current component — the measurement covers the "
                         "written slots only."),
            }
    return out


def _rescue_broken_variant(source_path: Path, changes: dict, lever: str, info: dict,
                           coords: dict, baseline: dict, baseline_scan: frozenset,
                           out_dir: Path, idx: int,
                           cells: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """A component write broke the model: find the slot(s) that do it, remember
    them for this file, and measure the variant again without them.

    Two waves, both parallel: one copy per slot (only that slot written), then one
    copy with every culprit left unchanged. ~30 s on the reference workbook the
    first time; afterwards the culprit is skipped before anything is written.

    That last sentence was true only of the SERIAL single-variant path until
    2026-08-31: the memory it fills is a module global and the parallel writer runs
    in a pool worker, so the verdict never reached it (``_write_variant_worker``'s
    ``known_breaking``). Measured on the real EN V10.6 workbook, one worker, frame
    ``52ud-PH-RAHMEN``: handed nothing it wrote all four slots including
    ``Variants!G614``; handed the snapshot it wrote three and reported G614 skipped.
    """
    import concurrent.futures as _cf
    from . import component_select as cs

    targets = list(info.get("targets") or [])
    value = info.get("value", changes.get(lever))
    option_list = info.get("option_list") or ""
    if len(targets) < 2 or not option_list:
        return None
    single = {lever: value}

    # wave 1 — one slot each
    slot_paths = [(t, out_dir / f"{source_path.stem}_V{idx}_SLOT{n}.xlsx")
                  for n, t in enumerate(targets)]
    # ``{}``, not ``None``: a slot diagnosis must write EXACTLY the slot it is
    # diagnosing. A worker that inherited a verdict (fork) would skip that slot,
    # write nothing, and report the untouched baseline as that slot's measurement.
    with _cf.ProcessPoolExecutor(
            max_workers=min(len(slot_paths), RECALC_MAX_CONCURRENCY)) as pool:
        futs = [pool.submit(_write_variant_worker, str(source_path), single, str(dst),
                            None, [t], {}) for t, dst in slot_paths]
        for f in futs:
            f.result()
    # The slot diagnosis is about which slot breaks the KPIs; the caller's extra
    # cells are not read here, only from the rescued measurement below.
    wave = _recalc_wave([dst for _, dst in slot_paths], coords)
    per_slot: dict[str, dict] = {}
    breaking: dict[str, dict] = {}
    for n, (t, _dst) in enumerate(slot_paths):
        values, scan, _extra, err = wave.get(n, (None, frozenset(), {}, None))
        # The element-U probes ride these reads too; a slot diagnosis is about
        # KPIs, so they are split off before any delta is computed.
        values, _slot_probes = _probe_split(values) if values else (values, {})
        current = cs._current_value(source_path, t)
        if not values:
            per_slot[t] = {"status": "failed", "current": current, "reason": err}
            continue
        broken = _breakage(baseline, values)
        if broken:
            per_slot[t] = {"status": "broken", "current": current, "broken_kpis": broken,
                           "unreadable_cells": _unreadable_cells(baseline_scan, scan)}
            breaking[t] = {"current": current, "broken_kpis": broken}
        else:
            per_slot[t] = {"status": "exact", "current": current,
                           "deltas": {k: values[k] - baseline[k] for k in values
                                      if k in baseline and not _close(values[k], baseline[k])}}
    _remember_breaking(source_path, option_list, breaking, value)
    diagnosis = {"lever": lever, "targets": targets, "per_slot": per_slot,
                 "breaking": sorted(breaking)}
    if not breaking or len(breaking) == len(targets):
        return {"recalc": {"status": "broken_by_change"}, "slot_diagnosis": diagnosis}

    # wave 2 — the whole change-set, culprit slot(s) left unchanged
    dst = out_dir / f"{source_path.stem}_V{idx}_RESCUE.xlsx"
    applied, not_writable, _c, writes = _write_variant_worker(
        str(source_path), changes, str(dst), sorted(breaking), None)
    values, scan, extra, err = _recalc_wave([dst], coords, cells).get(
        0, (None, frozenset(), {}, None))
    values, probes = _probe_split(values) if values else (values, {})
    if not values or _breakage(baseline, values):
        return {"recalc": {"status": "broken_by_change"}, "slot_diagnosis": diagnosis}
    deltas = {k: values[k] - baseline[k] for k in values
              if k in baseline and not _close(values[k], baseline[k])}
    return {
        "exact": values, "deltas": deltas, "applied": applied, "probes": probes,
        "extra": extra,
        "partial_write": _partial_write(writes),
        "slot_diagnosis": diagnosis,
        "recalc": {"status": "exact", "values_read": len(values),
                   "verified_against": "the workbook's own cached values",
                   "kpis_moved": len(deltas),
                   "slot_diagnosis": diagnosis,
                   "rescued": (f"the first write broke the model; {', '.join(sorted(breaking))} "
                               "was proven to be the slot that does it and was left "
                               "unchanged — this is the measurement of the change on the "
                               "remaining slots")},
    }


def _breakage(baseline: dict, exact: dict) -> list[str]:
    """KPIs the change made unreadable — the signature of a broken model.

    The verification gate proves the BASELINE reproduces outside Excel; it says
    nothing about the variant. A change can be written cleanly, recalculate
    cleanly, and still break the model: writing frame 52ud-PH-RAHMEN into the
    type-02 slot of the reference workbook turns Verification!I36 into an error,
    collapses the heat-generator coverage (PER!S19 -> 0), and PER "improves" by
    -99.06 — the exact mass of the heating electricity that stopped being
    computed. Served as a measurement, that number reached three real answers as
    "the biggest PER lever you have".

    A KPI that was numeric in the baseline and is absent after the change did not
    hold still — it BROKE, and the difference between those two readings is the
    difference between a no-op and silent corruption.
    """
    return [k for k in baseline if k not in exact]


def evaluate_design(source_path: str | Path, changes: dict[str, Any],
                    out_dir: Path | None = None, *,
                    extra_coords: list[str] | None = None) -> dict[str, Any]:
    """Write ``changes`` into a copy of the PHPP workbook and return exact KPIs.

    ``changes`` is ``{lever: value}`` for levers such as ``n50``,
    ``overhang_depth_m``, ``ventilation_hr_efficiency``, ``wall_u``, ``roof_u``,
    ``floor_u``, ``window_area_scale`` — and the two *categorical* levers
    ``glazing_component`` / ``window_frame_component``, whose value is a component
    NAME from this workbook's own certified list, not a number.

    Returns
    -------
    ``{"exact_outputs": {...}, "baseline_outputs": {...}, "deltas": {...},
       "recalc": {"status": "exact"|"unverified"|"failed", ...},
       "applied": [...], "not_writable": [{"lever", "action"}], "source": path,
       "element_u": {...}}``.

    ``exact_outputs`` is populated only when ``recalc["status"] == "exact"``,
    which requires the verification gate to have passed for this workbook.
    ``element_u`` carries the U-values this workbook computed before and after the
    change, per role touched by an insulation lever — see :func:`evaluate_designs`.
    ``extra_coords`` reads any ``Sheet!A1`` cells of this workbook out of the same
    recalculation and returns them under ``extra`` (``before``/``after``, raw and
    uncoerced) — see :func:`evaluate_designs`; an invalid coordinate raises
    ``ValueError`` before a recalc is spent.
    Failures never raise — they are reported through ``recalc["status"]``.
    """
    # One change-set is the n=1 case of the sweep path: same gate, same recalc
    # wave, same breakage diagnosis and slot rescue. Two copies of this logic
    # once disagreed on what a broken model returned; there is one now.
    rows = evaluate_designs(source_path, [changes], out_dir, extra_coords=extra_coords)
    return rows[0] if rows else {
        "exact_outputs": {}, "baseline_outputs": {}, "deltas": {},
        "recalc": {"status": "failed", "reason": "no variant evaluated"},
        "applied": [], "not_writable": [], "source": str(source_path)}



# ── Graph-derived writable-lever catalogue ──────────────────────────────────────
#
# ``find_levers`` (toolkit) proves a cell *could* move a KPI from the graph; the
# helpers below prove the platform's write machinery can actually change it.  The
# two notions differ, and the difference is the whole point:
#
#   * ``_LEVER_SPECS`` levers (n50, overhang, HR efficiency, window scale) are
#     writable through their named ranges — the write strategies resolve
#     pass-through mirror formulas (``_mirror_source``), so the named cell may
#     itself be a formula cell.
#   * wall/roof/floor U-values are writable through the *construction assembly*
#     layer tables (``U_Werte_Bauteil_<N>_*``): the write strategy solves for the
#     insulation-layer thickness and writes that cell.  These cells are real
#     formula-free inputs, but they sit behind named ranges, so a naive
#     "named range = the only way in" lookup (toolkit's old ``_writable_lever``)
#     never flags them.
#   * every other formula-free input cell is a writable input *unless* it is a
#     constant behind a named range (dropdown option lists, conversion
#     constants) — data, not a lever.
#
# Everything is resolved from the compiled session (graph + knowledge), never
# from hard-coded coordinates, so the catalogue is file-agnostic.

#: Default cap for the bare-input sweep (the classified rows are never capped).
_BARE_INPUT_CAP = 25




def _knowledge_attr(session, name: str, default: Any = None) -> Any:
    """Read ``name`` off ``session.knowledge`` without assuming a class.

    The brain yields a ``KnowledgeModel`` on a fresh compile and a
    ``SimpleNamespace`` when rehydrated from the cross-turn store; both expose
    the same payload dicts.
    """
    knowledge = getattr(session, "knowledge", None)
    if knowledge is None:
        return default
    if isinstance(knowledge, dict):
        return knowledge.get(name, default)
    return getattr(knowledge, name, default)


def _session_cache(session, key: str, build):
    """Memoize a derived index on the session object (best-effort)."""
    cached = getattr(session, key, None)
    if cached is not None:
        return cached
    value = build()
    try:
        setattr(session, key, value)
    except Exception:  # noqa: BLE001 - exotic session objects simply don't cache
        pass
    return value


def _named_range_members(session) -> set[str]:
    """Every cell that sits behind a named range in this workbook.

    Prefers the knowledge layer's ``cell_names`` reverse index; falls back to
    expanding the ``named_ranges`` cell lists.  (``parse_ref`` truncates range
    expansion at 2000 cells, so the fallback under-covers giant lists — the
    sidecar reverse index has no such cap and is what the store persists.)
    """
    def build() -> set[str]:
        cell_names = _knowledge_attr(session, "cell_names")
        if isinstance(cell_names, dict):
            return set(cell_names)
        members: set[str] = set()
        for entry in (_knowledge_attr(session, "named_ranges", {}) or {}).values():
            members.update(entry.get("cells") or [])
        return members
    return _session_cache(session, "_nr_members_cache", build)


def _write_strategy_cells(session) -> set[str]:
    """Cells the known write strategies target (spec named ranges + assembly
    thickness ranges) — the named cells that are inputs, not lookup constants."""
    def build() -> set[str]:
        named_ranges = _knowledge_attr(session, "named_ranges", {}) or {}
        out: set[str] = set()
        for spec in _LEVER_SPECS.values():
            for name in (spec.get("named_ranges") or []):
                entry = named_ranges.get(name)
                if entry is not None:
                    out.update(entry.get("cells") or [])
        for name in named_ranges:
            if re.fullmatch(r"U_Werte_Bauteil_\d+_Summe_Breite_Dicke", name):
                out.update(named_ranges[name].get("cells") or [])
        return out
    return _session_cache(session, "_strategy_cells_cache", build)


def is_writable_input(session, coordinate: str) -> bool:
    """True when ``coordinate`` is a genuine input cell, per the graph.

    Exactly the discovery rule: the cell exists as a graph node, carries no
    formula (it holds a literal the user typed, not a computation), is not a
    collapsed range node, and is not a constant sitting behind a named range —
    except the named cells the write strategies target (``_LEVER_SPECS`` and
    U-value assembly thickness ranges), which are inputs by design.  A mirror
    formula cell (``Ventilation!M23`` for n50) is therefore *not* a writable
    input here: it is writable through its named strategy, which
    :func:`writable_levers` reports separately.
    """
    graph = getattr(session, "graph", None)
    if graph is None:
        return False
    if not coordinate or ":" in coordinate:
        return False  # range node, not a cell
    node = (graph.nodes or {}).get(coordinate)
    if node is None:
        return False
    if node.get("formula") is not None:
        return False
    if coordinate in _named_range_members(session):
        # Behind a named range: writable only when a known write strategy
        # covers it — everything else behind a name is a constant/lookup cell.
        return coordinate in _write_strategy_cells(session)
    return True


def writable_levers(session, *, limit: int | None = None) -> list[dict]:
    """The per-workbook catalogue of cells the platform can actually write.

    File-agnostic: resolved from the compiled graph + knowledge layer, so it
    works for any PHPP workbook, not just the reference one.  Three classes of
    rows, always in this order:

    ``lever`` set (``n50``, ``wall_u``, ...) for a known ``_LEVER_SPECS`` /
    U-value-assembly lever; ``kind`` is ``"scalar"``/``"column"``/
    ``"area_scale"``/``"u_value"``/``"component"``.  A ``"component"`` row's
    cells come from the *data-validation* surface, not from a named range — the
    named range there is the catalogue being chosen FROM (hundreds of lookup
    constants), which must never appear as a write target.  ``coordinate`` + ``cells`` are the named
    write targets this workbook actually contains; for ``u_value`` rows the
    cells are the formula-free insulation-thickness inputs of the matching
    assembly (``role`` names wall/roof/floor), which is what
    ``evaluate_design`` solves and writes.  An assembly matching more than one
    role — ``Kellerdecke`` is both a ``decke`` (roof) and a ``kellerdecke``
    (floor) — is listed under EVERY role it matches, because
    ``_find_assemblies``, the writer's own rule, writes it for every one.
    A ``"component"`` row that also names a defined name (the certification
    selector) is pinned to that one cell.

    ``lever`` None with ``kind`` ``"input"`` for bare input cells (no formula,
    not behind any named range) — capped at ``limit`` (default
    ``_BARE_INPUT_CAP``; pass 0 to disable the sweep), label-bearing cells
    first, then coordinate order, so the answer is deterministic.

    Pass-through mirror formulas reach the catalogue only through their named
    strategy (row class 1); a computed formula cell never appears.
    """
    graph = getattr(session, "graph", None)
    if graph is None:
        return []
    nodes = graph.nodes or {}
    named_ranges = _knowledge_attr(session, "named_ranges", {}) or {}
    labels = _knowledge_attr(session, "labels", {}) or {}
    members = _named_range_members(session)
    cap = _BARE_INPUT_CAP if limit is None else max(0, int(limit))
    rows: list[dict] = []

    # 1. Known spec levers, resolved against THIS workbook's defined names.
    for lever, spec in _LEVER_SPECS.items():
        if spec.get("kind") == "component":
            # A component lever's write targets come from the *validation* surface,
            # not from a named range: the named range here is the catalogue being
            # chosen FROM (500 lookup constants), which must never be written.
            from . import component_select as cs

            try:
                cells = cs.component_cells(session, spec["option_list"])
            except Exception:  # noqa: BLE001 — no validations means no lever, not a crash
                cells = []
            # A selector lever (certification_standard, new_build_or_retrofit) owns
            # exactly the cell its defined name resolves to; the catalogue must show
            # the cell the writer writes, not every cell sharing the list.
            pinned = [c for n in (spec.get("named_ranges") or [])
                      for c in (named_ranges.get(n, {}).get("cells") or [])]
            if spec.get("named_ranges"):
                cells = [c for c in cells if c in set(pinned)]
            if not cells:
                continue
            rows.append({
                "lever": lever,
                "kind": "component",
                "coordinate": cells[0],
                "cells": cells,
                "cell_count": len(cells),
                "named_range": (spec.get("named_ranges") or [None])[0],
                "option_list": spec["option_list"],
                "description": spec.get("description"),
                "value": (nodes.get(cells[0]) or {}).get("value"),
                "action": spec.get("action"),
            })
            continue
        names = [n for n in (spec.get("named_ranges") or []) if n in named_ranges]
        if not names:
            continue
        cells: list[str] = []
        for name in names:
            for c in (named_ranges[name].get("cells") or []):
                if c not in cells:
                    cells.append(c)
        if not cells:
            continue
        rows.append({
            "lever": lever,
            "kind": spec.get("kind", "scalar"),
            "coordinate": cells[0],
            "cells": cells,
            "cell_count": len(cells),
            "named_range": names[0],
            "description": spec.get("description"),
            "value": (nodes.get(cells[0]) or {}).get("value"),
            "action": spec.get("action"),
        })

    # 2. U-value construction assemblies (wall/roof/floor) — the insulation
    #    thickness cells the U-value write strategy actually writes.
    bez_names = sorted(
        (n for n in named_ranges if re.fullmatch(r"U_Werte_Bauteil_\d+_Bezeichnung", n)),
        key=lambda n: int(re.match(r"U_Werte_Bauteil_(\d+)_Bezeichnung", n).group(1)),
    )
    for bez_name in bez_names:
        idx = int(re.match(r"U_Werte_Bauteil_(\d+)_Bezeichnung", bez_name).group(1))
        asm_name = next(
            ((nodes.get(c) or {}).get("value")
             for c in (named_ranges[bez_name].get("cells") or [])
             if (nodes.get(c) or {}).get("value") not in (None, "")),
            None,
        )
        if asm_name is None:
            continue  # unused assembly block
        # An assembly is filed under EVERY role that matches its name, because
        # that is what the WRITER does (`_find_assemblies` takes all matches).
        # A "Kellerdecke" matches the floor keyword and the roof keyword; filing
        # it under the first one made `writable_levers` claim the floor had no
        # lever while `evaluate_design` was writing it. A3's reviewer, 2026-08-22.
        roles = [r for r in _ROLE_KEYWORDS if _match_role(str(asm_name), r)]
        for role in roles:
            # The insulation layer's λ and thickness cells, resolved the way the
            # write path resolves them: a plain literal on the layer row, or — on
            # the Variants workbook — the variant-table literal behind the formula
            # (λ via resolve_input, thickness via the value-verified neighbour).
            lam_cells: list[str] = []
            th_cells: list[str] = []
            try:
                from .change_plan import find_assemblies as _fa, read_layers as _rl
                from .resolve_input import infer_thickness_cell, resolve_input
                knowledge = getattr(session, "knowledge", None)
                for assembly in _fa(graph, knowledge, role):
                    if str(assembly.get("name")) != str(asm_name):
                        continue
                    ins = _find_insulation(_rl(graph, knowledge, assembly) or [])
                    if not ins:
                        continue
                    lam_target = None
                    if ins.get("lam_cell"):
                        r = resolve_input(graph, ins["lam_cell"])
                        lam_target = r.get("write_target") or (
                            ins["lam_cell"] if (nodes.get(ins["lam_cell"]) or {}).get("formula") is None else None)
                        if lam_target and lam_target not in lam_cells:
                            lam_cells.append(lam_target)
                    if ins.get("thickness_cell"):
                        r = resolve_input(graph, ins["thickness_cell"])
                        th_target = r.get("write_target")
                        if not th_target and (nodes.get(ins["thickness_cell"]) or {}).get("formula") is None:
                            th_target = ins["thickness_cell"]
                        if not th_target and lam_target:
                            th_target = infer_thickness_cell(
                                lam_target, ins.get("d_mm"),
                                lambda c: (nodes.get(c) or {}).get("value"))
                        if th_target and (nodes.get(th_target) or {}).get("formula") is None \
                                and th_target not in th_cells:
                            th_cells.append(th_target)
            except Exception:  # noqa: BLE001 — the plain named-range route below still stands
                pass
            # The lever writes the INSULATION layer's thickness and nothing else, so
            # the row points at that cell. It used to point at the first formula-free
            # cell of the whole thickness range — a 1 mm membrane, a 2 mm PVC finish —
            # and test 7 (2026-08-21) read "floor insulation thickness = 2 mm?? odd"
            # off it. The full named-range list is the fallback for a workbook
            # where the insulation layer cannot be resolved.
            thick = named_ranges.get(f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke")
            fallback = [
                c for c in (thick.get("cells") or []) if thick is not None
                if (nodes.get(c) or {}).get("formula") is None
                and (nodes.get(c) or {}).get("value") not in (None, "")
            ]
            cells = list(th_cells) if th_cells else fallback
            if cells:
                rows.append({
                    "lever": f"{role}_u",
                    "kind": "u_value",
                    "role": role,
                    "coordinate": cells[0],
                    "cells": cells,
                    "cell_count": len(cells),
                    "named_range": f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke",
                    "assembly": str(asm_name),
                    "value": (nodes.get(cells[0]) or {}).get("value"),
                    "action": _LEVER_SPECS[f"{role}_u"]["action"],
                })
                rows.append({
                    "lever": f"{role}_insulation_thickness_mm",
                    "kind": "insulation_thickness",
                    "role": role,
                    "coordinate": cells[0],
                    "cells": cells,
                    "cell_count": len(cells),
                    "named_range": f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke",
                    "assembly": str(asm_name),
                    "value": (nodes.get(cells[0]) or {}).get("value"),
                    "action": _LEVER_SPECS[f"{role}_insulation_thickness_mm"]["action"],
                })
            if lam_cells:
                rows.append({
                    "lever": f"{role}_insulation_lambda",
                    "kind": "insulation_lambda",
                    "role": role,
                    "coordinate": lam_cells[0],
                    "cells": lam_cells,
                    "cell_count": len(lam_cells),
                    "named_range": None,
                    "assembly": str(asm_name),
                    "value": (nodes.get(lam_cells[0]) or {}).get("value"),
                    "action": _LEVER_SPECS[f"{role}_insulation_lambda"]["action"],
                })

    # 3. Bare inputs — formula-free cells no named range declares (the sweep).
    if cap > 0:
        bare = [
            c for c, n in nodes.items()
            if ":" not in c
            and n.get("formula") is None
            and n.get("value") not in (None, "")
            and c not in members
        ]
        bare.sort(key=lambda c: (c not in labels, c))
        for c in bare[:cap]:
            rows.append({
                "lever": None,
                "kind": "input",
                "coordinate": c,
                "cells": [c],
                "cell_count": 1,
                "named_range": None,
                "value": nodes[c].get("value"),
                "label": labels.get(c),
            })

    return rows


# ── Collapsed-table escape ──────────────────────────────────────────────────────
#
# ``trace_impact`` walks the forward cone; when the seed sits inside a collapsed
# range node its own cell-level cone can be empty while the range-level cone is
# not (e.g. ``Windows!AW23`` has a 111-cell cone reaching zero KPIs, while its
# enclosing ``Windows!AW23:AW174`` reaches eight).  The helpers below expose the
# range-node membership and the membership-routed impact so the toolkit can
# answer "what does changing this cell reach" honestly instead of "nothing".


def enclosing_ranges(session, coordinate: str) -> list[str]:
    """The 1-D collapsed range nodes (``Sheet!C1:Cn`` style) containing ``coordinate``.

    Works for a coordinate that is not a graph node at all — an empty cell inside
    a collapsed table is still a member of it, and still a cell a user types into.
    2-D lookup tables are deliberately excluded (see ``phpp/analysis.py``).
    """
    graph = getattr(session, "graph", None)
    if graph is None or not coordinate:
        return []
    try:
        return phpp_bridge.membership_ranges(graph, coordinate)
    except Exception:  # noqa: BLE001 - no brain means no ranges, not a crash
        return []


def collapsed_table_impact(session, coordinate: str, *,
                           max_hops: int = phpp_bridge.MEMBERSHIP_MAX_HOPS) -> dict:
    """Impact of a cell inside a collapsed table, routed through its ranges.

    The escape for the "cone hits zero KPIs" case: computes the membership-aware
    forward cone from every enclosing range node of ``coordinate`` and rolls it
    up to KPIs.  Rows reached only through a membership hop are weaker claims
    than formula edges, so each KPI row carries ``precision`` (``"exact"`` vs
    ``"table"``) and ``reached_via`` — the caller is expected to surface that
    distinction, never to drop it.
    """
    graph = getattr(session, "graph", None)
    ranges = enclosing_ranges(session, coordinate)
    if graph is None or not ranges:
        return {"coordinate": coordinate, "enclosing_ranges": ranges,
                "kpi_count": 0, "kpis": []}
    try:
        result = phpp_bridge.reachable_kpis(graph, ranges, max_hops=max_hops)
    except Exception as exc:  # noqa: BLE001 - never let a brain query raise
        return {"coordinate": coordinate, "enclosing_ranges": ranges,
                "kpi_count": 0, "kpis": [], "error": str(exc)}
    return {
        "coordinate": coordinate,
        "enclosing_ranges": ranges,
        "kpi_count": result["kpi_count"],
        "kpis": result["kpis"],
        "ranges_used": result["ranges_used"],
        "variant_dependent": result["variant_dependent"],
        "resolved_under": result["resolved_under"],
        "truncated": result["truncated"],
        "max_hops": result["max_hops"],
        "note": ("Impact routed through the enclosing collapsed-table range "
                 "node(s) — the cell's own formula edges reach no KPI, but the "
                 "range it sits inside does. Rows with `precision: table` are "
                 "weaker claims than formula edges."),
    }
