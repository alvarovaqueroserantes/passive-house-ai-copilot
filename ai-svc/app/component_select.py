"""Categorical component selection — the PHPP lever that is not a number.

The platform modelled every design lever as a scalar.  PHPP does not.  Measured
on ``PHPP_EN_V10.6_Variants_AKTUELL.xlsm``::

    Windows!F23 = 'a-Type 1.1'                       <- a CONSTANT, list-validated
    Windows!G23 = =IF(F23="","",INDEX(Variants!$E$603:$E$835,
                     MATCH(LEFT(F23,1),Variants!$B$603:$B$835,0)+1,1))
                                                     -> '01ud-Flora - 52mm triple glazing'
    Windows!U23 = =G23      (a mirror, never written)
    Windows!W16 = =IF(V16<>0,SUMPRODUCT(W10:W14,V10:V14)/V16,0)  -> 1.4009 W/(m²K)

You do not set a window's U-value; you **pick a certified component and the U
follows**.  The single most important decision in this building — the windows are
47.5 % of all transmission losses — is a categorical pick from a validated list,
and a scalar lever cannot express it.

This module makes that pick a first-class, writable, verifiable operation:

1. :func:`list_options` — what may legally be chosen at a coordinate, and *where
   that list comes from* (a data validation, resolved to its source range or
   named range).  The persisted ``KnowledgeModel`` already carries 230 validations
   for this file (199 lists, 155 named-range-backed); no new extraction is added.
2. :func:`check_option` — membership, case-insensitively, returning the catalogue's
   own canonical spelling.  **A value that is not in the list is refused.**  This
   is not politeness: writing a near-miss string into ``Windows!F23`` is legal
   Excel and silently *deletes the window*.  Measured — writing
   ``'z-Type 9.9 (not a real option)'`` dropped window row 23 out of the model
   (``Windows!V16`` 41.61 → 38.98 m²) and *improved* heating demand
   (``Verification!I36`` 80.99 → 78.82 kWh/(m²a)).  A refusal is strictly better
   than a fabricated improvement.
3. :func:`apply_choices` — copy, resolve the write through
   :func:`app.resolve_input.resolve_write`, honour **D13** (never write a constant
   over a formula cell), save, and then *audit* that every formula on the touched
   sheets is byte-identical.  The mirrors ``G23``/``H23``/``U23``/``V23`` are
   never written; PHPP's own formulas propagate the choice.
4. :func:`verify_choice` — recalculate and prove a witness cell actually moved.
   A recalculation that reports success while nothing moved is the failure mode
   this exists to prevent, and so is its twin: a legal option whose component
   record is *incomplete*.  Measured — ``'b-Type 1.2'`` is a legal option for
   ``Windows!F23``, but its frame ``'02ud-Flora - Wood Alu IV78 F'`` has a blank
   ``Uf`` in ``Components!IO13:KG512``, and selecting it turns ``Windows!W16``
   and ``Verification!I36`` into error values.  ``verify_choice`` reports that as
   ``status="broke"`` rather than as a number.

Nothing here is hard-coded to the reference workbook: validations, option lists,
the active-variant column and the write targets are all resolved from the file.
"""
from __future__ import annotations

import difflib
import re
import shutil
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

import openpyxl

from . import phpp_bridge
from phpp import recalc as _recalc
from .resolve_input import WorkbookNodes, resolve_write, split_coord

# ── small parsing helpers ──────────────────────────────────────────────────────

_CELL_RE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")
_SQREF_RE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?$")

#: A written cell block wider than this is a table, not a lever — refuse to spray.
_MAX_TARGETS = 60

#: Suggestion count for a refused value.
_MAX_SUGGESTIONS = 5


def _col_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx


def _col_letters(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sqref_bounds(token: str) -> Optional[tuple[int, int, int, int]]:
    """``"F23:F174"`` -> ``(min_col, min_row, max_col, max_row)`` (1-based)."""
    m = _SQREF_RE.match(token.strip())
    if not m:
        return None
    c1, r1, c2, r2 = m.group(1), int(m.group(2)), m.group(3), m.group(4)
    if c2 is None:
        return _col_index(c1), r1, _col_index(c1), r1
    return (min(_col_index(c1), _col_index(c2)), min(r1, int(r2)),
            max(_col_index(c1), _col_index(c2)), max(r1, int(r2)))


def _covers(validation: dict, sheet: str, cell: str) -> bool:
    """Does ``validation`` apply at ``sheet!cell``?"""
    if (validation.get("sheet") or "") != sheet:
        return False
    m = _CELL_RE.match(cell)
    if not m:
        return False
    col, row = _col_index(m.group(1)), int(m.group(2))
    for token in (validation.get("target_ranges") or []):
        b = _sqref_bounds(token)
        if b and b[0] <= col <= b[2] and b[1] <= row <= b[3]:
            return True
    return False


# ── option-list semantics ──────────────────────────────────────────────────────
#
# PHPP option strings follow a "<code>-<designation>" convention
# ('01ud-Flora - 52mm triple glazing', 'a-Type 1.1').  A row whose designation is
# empty ('e-', 'f-' … 'z-' in Windows!FS177:FS203) is a *reserved slot*, not a
# product: it is a legal Excel choice that resolves to nothing downstream and
# zeroes the window.  Callers need those separated from the real choices, so they
# are enumerated (the list is a property of the file) and flagged, never hidden.

_CODE_SPLIT = re.compile(r"^\s*([^-]{1,12})-(.*)$", re.S)


def _is_placeholder(value: Any) -> bool:
    """True for an empty reserved slot such as ``'e-'`` — legal, but selects nothing."""
    if not isinstance(value, str):
        return False
    m = _CODE_SPLIT.match(value)
    return bool(m) and not m.group(2).strip()


def _norm(value: Any) -> str:
    """The comparison key Excel's list validation uses: trimmed, case-folded."""
    return str(value).strip().casefold()


# ── workbook readers (cached on path signature) ────────────────────────────────


def _signature(path: Path) -> tuple:
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=4)
def _validations_cached(path: str, _sig: tuple) -> tuple[dict, ...]:
    from . import phpp_graph_store

    return tuple(phpp_graph_store._extract_validations_from_xml(path))


def validations_for(source: Any) -> list[dict]:
    """Every resolved data validation for ``source`` (a session or a workbook path).

    A session is preferred and costs nothing: ``phpp_brain`` already upgrades
    ``knowledge.validations`` to the raw-XML extraction (x14 included, option
    strings resolved).  A path re-extracts and caches on ``(mtime, size)``.
    """
    knowledge = getattr(source, "knowledge", None)
    if knowledge is not None:
        vals = (knowledge.get("validations") if isinstance(knowledge, dict)
                else getattr(knowledge, "validations", None))
        if vals:
            return list(vals)
    path = _source_path(source)
    if not path:
        return []
    return list(_validations_cached(str(path), _signature(path)))


def _source_path(source: Any) -> Optional[Path]:
    if isinstance(source, (str, Path)):
        p = Path(source)
        return p if p.exists() else None
    p = getattr(source, "path", None)
    if p:
        p = Path(p)
        return p if p.exists() else None
    return None


@lru_cache(maxsize=8)
def _sheet_values(path: str, _sig: tuple, sheet: str) -> dict[str, Any]:
    """``{cell: cached value}`` for one sheet, read once and cached."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True, keep_links=False)
    try:
        if sheet not in wb.sheetnames:
            return {}
        ws = wb[sheet]
        out: dict[str, Any] = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value not in (None, ""):
                    out[f"{_col_letters(c.column)}{c.row}"] = c.value
        return out
    finally:
        wb.close()


@lru_cache(maxsize=8)
def _sheet_formulas(path: str, _sig: tuple, sheet: str) -> dict[str, str]:
    """``{cell: formula text}`` for one sheet, read once and cached.

    Needed because "is this a formula cell?" is the D13 question, and answering it
    ``None`` when no formula source happens to be open would call every mirror
    writable — which is exactly how ``Windows!U23`` (``=G23``) got listed as a
    component write target in the first draft of this module.
    """
    wb = openpyxl.load_workbook(path, data_only=False, read_only=True, keep_links=False)
    try:
        if sheet not in wb.sheetnames:
            return {}
        out: dict[str, str] = {}
        for row in wb[sheet].iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    out[f"{_col_letters(c.column)}{c.row}"] = c.value
        return out
    finally:
        wb.close()


def _current_value(source: Any, coordinate: str) -> Any:
    """The value at ``coordinate`` — from the session graph if there is one."""
    graph = getattr(source, "graph", None)
    if graph is not None:
        node = (getattr(graph, "nodes", None) or {}).get(coordinate)
        if node is not None:
            return node.get("value")
    path = _source_path(source)
    if not path:
        return None
    sheet, cell = split_coord(coordinate)
    return _sheet_values(str(path), _signature(path), sheet).get(cell)


# ── 0b. the catalogue's own numbers ───────────────────────────────────────────
#
# A dropdown name is "<code>-<description>"; the Components sheet keeps the
# data row for that code elsewhere, under a header row that names the columns
# ("ID", "Description", "Ug-value", "g-value" for glazing; "ID", "Description",
# "Uf", "Width", "Ψg (average)" for frames — measured on the EN V10.6 reference
# workbook: glazing ID at IH, Ug at IK, g at IJ; frames ID at IO, Uf per frame
# side from IU in alternating Width/Uf pairs). So "which frame has the lowest
# Uf" is a question the workbook answers itself. Test 5 (2026-08-21) watched
# the model choose frames by manufacturer reputation, then query an external
# dataset for window Uw, because the list it was given carried names only.
#
# Nothing here is typed in by the platform: every number is read from the
# workbook's own catalogue row and labelled with the header the workbook gives
# it. A block whose headers are not recognised contributes nothing.

_ATTR_LABELS: dict[str, tuple[str, ...]] = {
    "ug": ("ug-value", "ug"),
    "g": ("g-value", "g"),
    "uf": ("uf",),
    "psi_g": ("ψg (average)", "psi_g", "ψg"),
    "width_mm": ("width",),
    # ventilation units (Components block anchored at LQ11 in EN V10.6):
    # "Heat recovery efficiency" (fraction), "Specific electric power" (Wh/m³)
    "hr_efficiency": ("heat recovery efficiency",),
    "electric_w_per_m3h": ("specific electric power",),
}


def _code_of(option_value: Any) -> str:
    """The catalogue code a dropdown value starts with ("0412gl03-Guardian…" → "0412gl03")."""
    text = str(option_value or "").strip()
    head, sep, _ = text.partition("-")
    return head.strip().lower() if sep else ""


def catalogue_blocks_from_cells(cells: dict[str, Any], header_row: int = 11,
                                id_label: str = "id") -> list[dict[str, dict[str, float]]]:
    """One ``{code: attrs}`` dict PER DATA BLOCK, parsed from a sheet's
    ``{cell: value}`` map. Pure: testable without a workbook.

    Blocks are kept apart because codes are only unique within their block:
    "01ud" is both a glazing ("Flora - 52mm triple glazing") and a frame
    ("Flora - Wood Alu IV78 T&T") in the reference workbook, and one merged
    dict once ranked the glazing list by the frames' Uf.

    Every block is anchored on a header cell reading ``ID`` in ``header_row``;
    the attribute columns are the recognised labels to its right, up to the
    next ``ID``. Multi-side frames repeat Width/Uf per side — the first pair is
    taken as the headline value and the side count is recorded.
    """
    from .component_select import _col_index as _ci, _col_letters as _cl  # self-import safe

    headers: dict[int, str] = {}
    for cell, value in cells.items():
        m = re.match(r"([A-Z]+)(\d+)$", cell)
        if m and int(m.group(2)) == header_row and isinstance(value, str):
            headers[_ci(m.group(1))] = value.strip().lower()
    id_cols = sorted(c for c, label in headers.items() if label == id_label)
    if not id_cols:
        return {}
    blocks: list[tuple[int, int]] = []
    for n, c in enumerate(id_cols):
        end = id_cols[n + 1] if n + 1 < len(id_cols) else c + 40
        blocks.append((c, end))

    out: list[dict[str, dict[str, float]]] = []
    for id_col, end in blocks:
        attr_cols: dict[str, list[int]] = {}
        for col in range(id_col + 1, end):
            label = headers.get(col, "")
            for attr, labels in _ATTR_LABELS.items():
                if label in labels:
                    attr_cols.setdefault(attr, []).append(col)
        if not attr_cols:
            continue
        block: dict[str, dict[str, float]] = {}
        id_letters = _cl(id_col)
        max_row = header_row + 1200
        for row in range(header_row + 1, max_row):
            code = cells.get(f"{id_letters}{row}")
            if code in (None, ""):
                continue
            code_key = str(code).strip().lower()
            attrs: dict[str, float] = {}
            for attr, cols in attr_cols.items():
                vals = [cells.get(f"{_cl(c)}{row}") for c in cols]
                nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
                if nums:
                    attrs[attr] = float(nums[0])
                    if len(cols) > 1 and attr in ("uf", "width_mm"):
                        attrs[f"{attr}_sides"] = len(nums)
                        attrs[f"{attr}_max"] = float(max(nums))
            if attrs:
                block[code_key] = attrs
        if block:
            out.append(block)
    return out


def catalogue_attributes_from_cells(cells: dict[str, Any], header_row: int = 11,
                                    id_label: str = "id") -> dict[str, dict[str, float]]:
    """All blocks merged — first block wins on a shared code. Kept for callers
    that do not know which family they want; :func:`catalogue_attributes` with
    ``want`` is the right call for a dropdown."""
    merged: dict[str, dict[str, float]] = {}
    for block in catalogue_blocks_from_cells(cells, header_row, id_label):
        for code, attrs in block.items():
            merged.setdefault(code, attrs)
    return merged


def catalogue_attributes(source: Any, options: list[Any], *,
                         want: str | None = None,
                         sheet: str = "Components") -> dict[str, dict[str, float]]:
    """``{option_value: attrs}`` for the options whose code has a data row.

    ``want`` names the attribute the dropdown's family must carry ("uf" for a
    frame list, "ug" for glazing): only blocks carrying it are considered, and
    among those the one matching the most option codes is used.
    """
    path = _source_path(source)
    if not path:
        return {}
    try:
        cells = _sheet_values(str(path), _signature(path), sheet)
    except Exception:  # noqa: BLE001 — a catalogue that cannot be read adds nothing
        return {}
    blocks = catalogue_blocks_from_cells(cells)
    if want:
        blocks = [b for b in blocks if any(want in a for a in b.values())]
    if not blocks:
        return {}
    codes = [_code_of(v) for v in options]
    best = max(blocks, key=lambda b: sum(1 for c in codes if c and c in b))
    out: dict[str, dict[str, float]] = {}
    for value, code in zip(options, codes):
        if code and code in best:
            out[str(value)] = best[code]
    return out


def wanted_attribute(option_list: str | None) -> str | None:
    """Which catalogue number a dropdown family is about, from its list name."""
    name = (option_list or "").lower()
    if "rahmen" in name or "frame" in name:
        return "uf"
    if "verglasung" in name or "glazing" in name:
        return "ug"
    if "waermerueckgewinnung" in name or "lueftung" in name or "ventilation" in name:
        return "hr_efficiency"
    return None


# ── 1. enumerate the legal options ─────────────────────────────────────────────


def list_options(source: Any, coordinate: str) -> dict:
    """The options a user may legally choose at ``coordinate``, and their source.

    ``source`` is a compiled brain session **or** a workbook path.  Returns::

        {"coordinate", "sheet", "current", "kind": "categorical"|None,
         "source": {"origin": "data_validation", "applies_to": [...],
                    "named_range": str|None, "sheet": str|None, "ref": str|None,
                    "cited_as": str},
         "options": [{"value", "index", "current", "placeholder"}],
         "option_count", "usable_count", "truncated", "reason"}

    ``kind`` is ``None`` with a ``reason`` when the cell carries no list
    validation — the honest answer for "this is not a categorical pick".
    """
    coordinate = (coordinate or "").strip()
    try:
        sheet, cell = split_coord(coordinate)
    except Exception:  # noqa: BLE001 — a malformed coordinate is a refusal, not a crash
        return {"coordinate": coordinate, "kind": None, "options": [],
                "reason": f"{coordinate!r} is not a Sheet!A1 coordinate"}

    validations = validations_for(source)
    hit = next((v for v in validations
                if v.get("type") == "list" and _covers(v, sheet, cell)), None)
    if hit is None:
        covering_any = any(_covers(v, sheet, cell) for v in validations)
        return {
            "coordinate": coordinate, "sheet": sheet, "kind": None, "options": [],
            "current": _current_value(source, coordinate),
            "reason": ("this cell carries a data validation, but not a list one — "
                       "it is not a component pick"
                       if covering_any else
                       "no data validation applies at this cell — it is not a "
                       "list-validated component pick"),
        }

    raw = list(hit.get("options") or [])
    current = _current_value(source, coordinate)
    cur_key = _norm(current) if current not in (None, "") else None
    options = [
        {"value": v, "index": i, "current": _norm(v) == cur_key,
         "placeholder": _is_placeholder(v)}
        for i, v in enumerate(raw)
    ]
    src_sheet, src_ref = hit.get("resolved_sheet"), hit.get("resolved_ref")
    named = hit.get("named_range")
    if named:
        cited = f"named range {named} → {src_sheet}!{src_ref}"
    elif src_sheet and src_ref:
        cited = f"{src_sheet}!{src_ref}"
    else:
        cited = f"inline list ({hit.get('formula1')})"
    return {
        "coordinate": coordinate,
        "sheet": sheet,
        "current": current,
        "kind": "categorical",
        "source": {
            "origin": "data_validation",
            "applies_to": list(hit.get("target_ranges") or []),
            "named_range": named,
            "sheet": src_sheet,
            "ref": src_ref,
            "formula1": hit.get("formula1"),
            "cited_as": f"data validation on {sheet}!"
                        f"{(hit.get('target_ranges') or ['?'])[0]} → {cited}",
        },
        "options": options,
        "option_count": len(options),
        "usable_count": sum(1 for o in options if not o["placeholder"]),
        # phpp_graph_store caps read-back at 200 rows per list.
        "truncated": len(options) >= 200,
        "reason": None,
    }


# ── 2. membership check — the refusal that protects the model ──────────────────


def check_option(options: dict, value: Any) -> dict:
    """Is ``value`` a legal choice for the enumerated ``options``?

    Matching is trimmed + case-folded because Excel's list validation is, and
    because this workbook itself is inconsistent (``'05ud-Energsign'`` in
    ``Components!ACG17`` vs ``'05ud-energsign'`` in ``Variants!I604``).  The
    **catalogue's** spelling is what gets written back.

    Returns ``{"ok", "value", "reason", "suggestions", "placeholder"}``.
    """
    if options.get("kind") != "categorical":
        return {"ok": False, "value": None,
                "reason": options.get("reason") or "no option list at this cell",
                "suggestions": [], "placeholder": False}
    key = _norm(value)
    for opt in options["options"]:
        if _norm(opt["value"]) == key:
            return {"ok": True, "value": opt["value"], "reason": None,
                    "suggestions": [], "placeholder": opt["placeholder"]}
    catalogue = [o["value"] for o in options["options"] if isinstance(o["value"], str)]
    close = difflib.get_close_matches(str(value), catalogue, n=_MAX_SUGGESTIONS, cutoff=0.5)
    if not close:
        close = [o["value"] for o in options["options"] if not o["placeholder"]][:_MAX_SUGGESTIONS]
    return {
        "ok": False, "value": None, "placeholder": False,
        "reason": (f"{value!r} is not one of the {options['option_count']} options "
                   f"validated at {options['coordinate']} "
                   f"({options['source']['cited_as']}). Refused: writing an "
                   f"unvalidated string here does not error — it silently removes "
                   f"the component from the model."),
        "suggestions": close,
    }


# ── 3. plan / apply a choice ───────────────────────────────────────────────────


def plan_choice(source_path: str | Path, coordinate: str, value: Any, *,
                nodes: Any = None, source: Any = None) -> dict:
    """Where a component choice would land, and whether it is legal — no write.

    Two membership checks, not one: the option list at the *shown* cell, and the
    option list at the *resolved leaf* if it has its own.  ``Ventilation!D23``
    resolves to ``Variants!G839``; a value legal at the mirror but not at the leaf
    would be written into a cell whose own dropdown rejects it.
    """
    source_path = Path(source_path)
    src = source if source is not None else source_path
    options = list_options(src, coordinate)
    check = check_option(options, value)
    plan: dict[str, Any] = {
        "coordinate": coordinate,
        "requested": value,
        "options": options,
        "status": "refused",
        "write_target": None,
        "value": None,
        "reason": check["reason"],
        "suggestions": check.get("suggestions") or [],
    }
    if not check["ok"]:
        return plan
    if check["placeholder"]:
        plan["reason"] = (
            f"{value!r} is a reserved empty slot in this list, not a component: "
            f"selecting it resolves to nothing downstream and removes the item "
            f"from the model. Refused.")
        return plan

    if nodes is None:
        return {**plan, "status": "ready", "value": check["value"],
                "write_target": coordinate,
                "reason": "write target not resolved (no workbook handle supplied)"}

    decision = resolve_write(nodes, coordinate)
    target = decision.get("target")
    if not decision.get("allowed") or not target:
        plan["reason"] = decision.get("reason") or f"{coordinate} is not writable"
        plan["verdict"] = decision.get("verdict")
        return plan

    if target != coordinate:
        leaf_options = list_options(src, target)
        if leaf_options.get("kind") == "categorical":
            leaf_check = check_option(leaf_options, check["value"])
            if not leaf_check["ok"]:
                plan["reason"] = (
                    f"{coordinate} resolves to {target}, whose own dropdown does "
                    f"not accept this value: {leaf_check['reason']}")
                plan["suggestions"] = leaf_check.get("suggestions") or []
                return plan
            check["value"] = leaf_check["value"]
            plan["leaf_options"] = leaf_options

    plan.update({
        "status": "ready",
        "write_target": target,
        "value": check["value"],
        "reason": None,
        "resolved_under": (decision.get("resolution") or {}).get("resolved_under") or {},
        "redirect": bool(decision.get("redirect")),
    })
    return plan


def _formula_map(wb: "openpyxl.Workbook", sheets: Iterable[str]) -> dict[str, str]:
    """``{Sheet!A1: formula text}`` for every formula cell on ``sheets``."""
    out: dict[str, str] = {}
    for sheet in sheets:
        if sheet not in wb.sheetnames:
            continue
        for row in wb[sheet].iter_rows():
            for c in row:
                v = c.value
                if isinstance(v, str) and v.startswith("="):
                    out[f"{sheet}!{c.coordinate}"] = v
    return out


def apply_choices(source_path: str | Path, choices: Any, *,
                  out_dir: Path | None = None,
                  audit_formulas: bool = True) -> dict:
    """Write validated component choices into a **copy** of the workbook.

    ``choices`` is ``{coordinate: value}`` or ``[{"coordinate", "value"}, ...]``.

    Every write goes through :func:`app.resolve_input.resolve_write` (so it lands
    on the real leaf, never one hop short) and D13 (never a constant over a
    formula).  An unvalidated value is refused and the cell is left untouched.

    ``audit_formulas`` re-opens the saved copy and compares every formula cell on
    the touched sheets with the source: the mirrors that carry the choice
    (``Windows!G23``/``H23``/``U23``/``V23``) must be byte-identical, because the
    whole point is to let PHPP's own formulas propagate the pick.

    Returns ``{"path", "applied": [...], "refused": [...], "formula_audit": {...},
    "sheets_touched": [...]}``.  Nothing raises; a refusal is data.
    """
    source_path = Path(source_path)
    if isinstance(choices, dict):
        items = [{"coordinate": k, "value": v} for k, v in choices.items()]
    else:
        items = [dict(c) for c in (choices or [])]

    # `recalc._mkdtemp`, not a bare `mkdtemp`: the PID stamp is what makes this
    # collectable. Without it the directory names nobody, so the reaper cannot tell a
    # live component swap from an abandoned one and correctly refuses to delete
    # either. Measured 2026-08-28: two such directories were sitting in the temp
    # directory, 8.8 MB each, two days apart, unreferenced and unreclaimable.
    out_dir = Path(out_dir) if out_dir else _recalc._mkdtemp(_recalc._COMPONENT_PREFIX)
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = out_dir / (source_path.stem + "_COMPONENT.xlsx")
    shutil.copyfile(source_path, saved)

    applied: list[dict] = []
    refused: list[dict] = []
    touched: list[str] = []

    wb = openpyxl.load_workbook(saved, data_only=False, keep_vba=False)
    try:
        wb_cached = openpyxl.load_workbook(source_path, data_only=True, keep_vba=False)
        try:
            nodes = WorkbookNodes(wb, wb_cached)
            for item in items:
                coord = str(item.get("coordinate") or "").strip()
                plan = plan_choice(source_path, coord, item.get("value"), nodes=nodes)
                if plan["status"] != "ready":
                    refused.append({
                        "coordinate": coord, "requested": item.get("value"),
                        "reason": plan["reason"],
                        "suggestions": plan.get("suggestions") or [],
                    })
                    continue
                t_sheet, t_cell = split_coord(plan["write_target"])
                from .phpp_graph_eval import _safe_set  # D13 lives there, once

                err = _safe_set(wb, t_sheet, t_cell, plan["value"])
                if err is not None:
                    refused.append({"coordinate": coord,
                                    "requested": item.get("value"), "reason": err})
                    continue
                if t_sheet not in touched:
                    touched.append(t_sheet)
                applied.append({
                    "coordinate": coord,
                    "write_target": plan["write_target"],
                    "was": plan["options"].get("current"),
                    "value": plan["value"],
                    "option_source": plan["options"]["source"]["cited_as"],
                    "resolved_under": plan.get("resolved_under") or {},
                })
        finally:
            wb_cached.close()
        wb.save(saved)
    finally:
        wb.close()

    audit: dict[str, Any] = {"status": "skipped"}
    if audit_formulas and applied:
        audit = formula_audit(source_path, saved, touched)

    return {"path": str(saved), "applied": applied, "refused": refused,
            "sheets_touched": touched, "formula_audit": audit,
            "source": str(source_path)}


def formula_audit(source_path: str | Path, saved_path: str | Path,
                  sheets: Sequence[str]) -> dict:
    """Prove the write changed constants only — every formula byte-identical.

    Scoped to the sheets that were written (a full 42-sheet scan costs minutes and
    proves nothing extra: the untouched-sheet guarantee is the baseline gate in
    :func:`app.phpp_graph_eval.verified_baseline`).
    """
    a = openpyxl.load_workbook(source_path, data_only=False, keep_vba=False)
    try:
        before = _formula_map(a, sheets)
    finally:
        a.close()
    b = openpyxl.load_workbook(saved_path, data_only=False)
    try:
        after = _formula_map(b, sheets)
    finally:
        b.close()
    changed = [
        {"coordinate": c, "before": before.get(c), "after": after.get(c)}
        for c in sorted(set(before) | set(after))
        if before.get(c) != after.get(c)
    ]
    return {
        "status": "identical" if not changed else "changed",
        "sheets": list(sheets),
        "formula_cells_checked": len(before),
        "formulas_changed": changed[:20],
        "formulas_changed_count": len(changed),
    }


# ── 4. verify the write actually moved something ───────────────────────────────


@lru_cache(maxsize=2)
def _control_copy(path: str, _sig: tuple) -> str:
    """An unmodified copy saved through the *same* pipeline as a modified one.

    The control must differ from the treatment in exactly one respect: the
    choice.  Recalculating the original file instead would fold two other
    differences into every delta — the ``.xlsm`` → ``.xlsx`` conversion and
    openpyxl's re-save.  (It also cannot be done directly:
    ``phpp_bridge.recalc_workbook`` looks for ``<name>.xlsm`` in LibreOffice's
    output directory, which only ever contains ``<name>.xlsx``, so an ``.xlsm``
    source raises ``RecalcUnavailable``.)
    """
    return apply_choices(path, {}, audit_formulas=False)["path"]


@lru_cache(maxsize=4)
def _baseline_witnesses(path: str, _sig: tuple, coords: tuple) -> dict:
    """Recalculated witness values for the **unmodified** workbook.

    Recalculated rather than read from Excel's cache so the before/after
    comparison is LibreOffice-to-LibreOffice: a difference is then the *design
    change*, not the two engines' last-bit accumulation order.
    """
    try:
        recalc_path = phpp_bridge.recalc_workbook(_control_copy(path, _sig))
        return {"status": "ok",
                "values": phpp_bridge.read_values(recalc_path, list(coords))}
    except phpp_bridge.RecalcUnavailable as exc:
        return {"status": "unavailable", "reason": str(exc), "values": {}}
    except BaseException as exc:  # noqa: BLE001 — verification never raises
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"status": "failed", "reason": str(exc), "values": {}}


def _numeric(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def verify_choice(source_path: str | Path, saved_path: str | Path,
                  witnesses: Sequence[str], *, tol: float = 1e-9) -> dict:
    """Recalculate both workbooks and report whether each witness actually moved.

    Three outcomes that must never be confused:

    * ``moved`` — a witness changed.  The choice reached the model.
    * ``unchanged`` — every witness is identical.  Said out loud, because
      "recalculated successfully" while nothing moved reads as a result and is
      not one.  It can also be *correct*: ``'06ud-Flora new'`` has the same
      ``Ug`` = 0.50 as ``'01ud-Flora - 52mm triple glazing'`` and only a better
      g (0.51 vs 0.39), so ``Windows!W16`` legitimately does not move while
      ``Verification!I36`` does.
    * ``broke`` — a witness that was a number is now an error/blank.  Measured:
      selecting the legal option ``'b-Type 1.2'`` picks frame
      ``'02ud-Flora - Wood Alu IV78 F'``, whose ``Uf`` cell is blank in this
      file's component table, and ``Windows!W16`` becomes ``#VALUE!``.
    """
    source_path, saved_path = Path(source_path), Path(saved_path)
    coords = tuple(dict.fromkeys(witnesses))
    if not coords:
        return {"status": "skipped", "reason": "no witness cells given"}

    base = _baseline_witnesses(str(source_path), _signature(source_path), coords)
    if base["status"] != "ok":
        return {"status": base["status"], "reason": base.get("reason"),
                "witnesses": {}}
    try:
        recalc_path = phpp_bridge.recalc_workbook(saved_path)
        after = phpp_bridge.read_values(recalc_path, list(coords))
    except phpp_bridge.RecalcUnavailable as exc:
        return {"status": "unavailable", "reason": str(exc), "witnesses": {}}
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"status": "failed", "reason": str(exc), "witnesses": {}}

    before = base["values"]
    rows: dict[str, dict] = {}
    moved, unchanged, broke = [], [], []
    for c in coords:
        b, a = before.get(c), after.get(c)
        bn, an = _numeric(b), _numeric(a)
        row: dict[str, Any] = {"before": b, "after": a}
        if bn is not None and an is None:
            row["moved"] = None
            row["note"] = ("was numeric, is not any more — the choice broke this "
                           "cell's formula chain")
            broke.append(c)
        elif bn is not None and an is not None:
            row["delta"] = an - bn
            row["moved"] = abs(an - bn) > tol
            (moved if row["moved"] else unchanged).append(c)
        else:
            row["moved"] = b != a
            (moved if row["moved"] else unchanged).append(c)
        rows[c] = row

    status = "broke" if broke else ("moved" if moved else "unchanged")
    return {"status": status, "witnesses": rows, "moved": moved,
            "unchanged": unchanged, "broke": broke,
            "verified_against": "a LibreOffice recalculation of the unmodified file"}


# ── 5. component write targets for a named option list (the lever surface) ─────
#
# A component lever is "every cell in this workbook whose dropdown is *this*
# catalogue and which currently holds a component".  That is derived from the
# validation surface, never from hard-coded coordinates, so it works on any PHPP
# file.  Two filters make it a lever rather than a spray:
#
#   * formula-free and non-empty — an empty slot in the window-type table is not a
#     window, and writing it would invent one (the ``_write_column`` rule);
#   * on the Variants sheet, the **active variant column only** — columns H..L are
#     other design variants and writing them silently edits designs the user did
#     not ask about.

from .variants import SHEET as _VARIANTS_SHEET  # noqa: E402 — the Variants sheet name, once


def _active_variant_column(values: dict[str, Any]) -> Optional[str]:
    """The Variants column the active selector resolves to (``Variants!E9`` → G…)."""
    from .variants import ACTIVE_VARIANT_INDEX_CELL, FIRST_VARIANT_COL

    idx = values.get(ACTIVE_VARIANT_INDEX_CELL)
    if not isinstance(idx, (int, float)) or isinstance(idx, bool):
        return None
    return _col_letters(_col_index(FIRST_VARIANT_COL) + int(idx) - 1)


def _validation_cells(validation: dict, *, limit: int) -> list[tuple[str, str]]:
    """``[(sheet, cell), ...]`` for a validation's target ranges (bounded)."""
    sheet = validation.get("sheet") or ""
    out: list[tuple[str, str]] = []
    for token in (validation.get("target_ranges") or []):
        b = _sqref_bounds(token)
        if not b:
            continue
        c1, r1, c2, r2 = b
        for col in range(c1, c2 + 1):
            for row in range(r1, r2 + 1):
                out.append((sheet, f"{_col_letters(col)}{row}"))
                if len(out) >= limit:
                    return out
    return out


def component_cells(source: Any, option_list: str, *,
                    formulas: Any = None, values: Any = None,
                    limit: int = _MAX_TARGETS) -> list[str]:
    """Cells this workbook offers ``option_list`` at, that are writable inputs.

    ``option_list`` is the defined name of the catalogue
    (``PHPP_Komponenten_Liste_Verglasung``).  ``formulas``/``values`` are optional
    already-open openpyxl workbooks; without them the values come from the session
    graph or a cached read.
    """
    validations = [v for v in validations_for(source)
                   if v.get("type") == "list"
                   and (v.get("named_range") == option_list
                        or v.get("formula1", "").strip().lstrip("=") == option_list)]
    if not validations:
        return []

    graph_nodes = (getattr(getattr(source, "graph", None), "nodes", None) or {})
    path = _source_path(source)

    def value_of(sheet: str, cell: str) -> Any:
        coord = f"{sheet}!{cell}"
        if values is not None:
            try:
                return values[sheet][cell].value
            except (KeyError, ValueError, TypeError):
                return None
        node = graph_nodes.get(coord)
        if node is not None:
            return node.get("value")
        if path is None:
            return None
        return _sheet_values(str(path), _signature(path), sheet).get(cell)

    def formula_of(sheet: str, cell: str) -> Any:
        coord = f"{sheet}!{cell}"
        if formulas is not None:
            try:
                v = formulas[sheet][cell].value
            except (KeyError, ValueError, TypeError):
                return None
            return v if isinstance(v, str) and v.startswith("=") else None
        node = graph_nodes.get(coord)
        if node is not None:
            return node.get("formula")
        if path is None:
            # No formula source at all: refuse to call anything writable rather
            # than guess (D13 is not a best-effort rule).
            return "=<unknown>"
        return _sheet_formulas(str(path), _signature(path), sheet).get(cell)

    active_col = None
    if any((v.get("sheet") or "") == _VARIANTS_SHEET for v in validations):
        if values is not None:
            probe = {}
            try:
                from .variants import ACTIVE_VARIANT_INDEX_CELL

                probe[ACTIVE_VARIANT_INDEX_CELL] = (
                    values[_VARIANTS_SHEET][ACTIVE_VARIANT_INDEX_CELL].value)
            except (KeyError, ValueError, TypeError):
                probe = {}
            active_col = _active_variant_column(probe)
        else:
            from .variants import ACTIVE_VARIANT_INDEX_CELL

            active_col = _active_variant_column({
                ACTIVE_VARIANT_INDEX_CELL: value_of(_VARIANTS_SHEET,
                                                    ACTIVE_VARIANT_INDEX_CELL)})

    # A write target must currently hold a member of *this* catalogue.  Without
    # that test the sweep picks up any formula-free cell the sqref happens to
    # cover — measured, ``Brief instructions!A10`` ("Overview" prose) sits inside
    # the glazing validation's sqref and would have been written.
    catalogue = {
        _norm(o) for v in validations for o in (v.get("options") or [])
        if isinstance(o, str)
    }

    out: list[str] = []
    for v in validations:
        for sheet, cell in _validation_cells(v, limit=4000):
            if sheet == _VARIANTS_SHEET and active_col:
                m = _CELL_RE.match(cell)
                if not m or m.group(1) != active_col:
                    continue
            if formula_of(sheet, cell) is not None:
                continue                       # D13: a mirror, never a write target
            current = value_of(sheet, cell)
            if current in (None, ""):
                continue                       # empty slot — not a component
            if catalogue and _norm(current) not in catalogue:
                continue                       # not a member of this catalogue
            coord = f"{sheet}!{cell}"
            if coord not in out:
                out.append(coord)

    def _sort_key(coord: str) -> tuple:
        sheet, cell = coord.split("!", 1)
        m = _CELL_RE.match(cell)
        return (sheet, int(m.group(2)) if m else 0,
                _col_index(m.group(1)) if m else 0)

    return sorted(out, key=_sort_key)[:limit]
