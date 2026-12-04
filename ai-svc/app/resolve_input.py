"""U4 — editability, and the write address.

Two questions the platform used to answer wrongly, answered here in one place:

**"Which cell do we actually write?"**  A PHPP input address is a *chain*, not a
coordinate.  ``Ventilation!D23`` looks like the airtightness input; it is a display
cell whose formula is ``=Variants!E839``, and ``Variants!E839`` is itself a
read-only mirror ``=IF(INDEX(F839:DA839,$E$9+1)="","",INDEX(F839:DA839,$E$9+1))``
of whichever variant column is active.  The cell a user's 0.6 actually lives in is
``Variants!G839``.  Writing anywhere earlier on that chain deletes a formula and
decouples the variant mechanism — measured on the real file, writing
``Variants!E839`` destroys the mirror for *every* variant, not just the active one.

**"May the user change this cell?"**  Two independent signals, combined without
pretending either is the whole answer:

* *protection*, which is only a real permission when the sheet actually asserts
  ``<sheetProtection sheet="1">``.  Measured on the reference ``.xlsm``: 39 of 42
  sheets assert it; the three that do **not** are ``Check``, ``Variants`` and
  ``U-values`` — exactly the sheets every write target lives on.  An ``.xlsx``
  re-save of that same file asserts it on **0** of 42 (the conversion silently drops
  the attribute), so the same workbook can arrive with its permissions erased.  The
  emitted ``protection`` field is therefore ``"enforced"`` or ``"declared_only"``
  and a reader is always told which of the two they are looking at.
* *formula presence*, which is always decisive for a write.  **D13**: never write a
  constant over a formula cell.  Excel would happily allow it; the workbook would
  not survive it.

Verdict lattice (``tool_schemas.EDITABLE_STATES``)::

    formula?  sheet protection enforced AND cell locked?   editable
    ----------------------------------------------------------------
    no        yes                                          locked
    no        no                                           input      <- writable
    yes       yes                                          locked
    yes       no                                           override   <- typeable,
                                                                         still refused
                                                                         for writing
                                                                         under D13

``override`` is the honest name for a PHPP default that Excel will let a user type
over but that this platform still refuses to write blind: doing so silently swaps a
computed default for a constant.  It becomes writable only through
:func:`may_write` with ``override=True``, which then *requires* a restore string —
the formula text needed to put the cell back.

**Refusal is a result, not an error.**  Every refusal returns a full
``tool_schemas.CELL_FIELDS`` row plus ``reason``, ``formula``, ``driven_by`` and
``change_instead`` (≤5 alternatives), so the platform can say "you cannot change
this, here is what you can" instead of raising.

**D14 — resolution is value-dependent.**  The last hop of the chain above reads
``Variants!E9`` (itself derived from the ``Variants!E8`` dropdown).  A resolved
target is only valid while those selectors hold what they held at resolution time,
so every payload carries ``resolved_under``.

Nothing here matches a name, a sheet, a coordinate or a label: resolution is
structural (formula shape + cached values), so it works on any PHPP file.  Verified
on both the real project workbook and the untouched template — see
``tests/test_resolve_input.py``.
"""
from __future__ import annotations

import re
import threading
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

from .tool_schemas import CELL_FIELDS, EDITABLE_STATES, PRECISION_STATES, PROTECTION_STATES

# ── limits ─────────────────────────────────────────────────────────────────────

#: Longest input chain we will follow.  The deepest chain measured in PHPP v10.6 is
#: three (``U-values!M98`` -> ``F98`` -> ``Variants!E374`` -> ``Variants!G374``);
#: the budget is double that so an unusual file degrades to a refusal rather than a
#: wrong answer, and never to an unbounded walk.
MAX_HOPS = 6

#: Refuse to scan more member cells than this while resolving one selector.  A
#: pathological range must degrade, not hang.
MAX_SCAN = 20_000

#: How many alternatives a refusal offers.
MAX_ALTERNATIVES = 5

#: Numeric tolerance for "this candidate reproduces the cached value".
_VALUE_TOL = 1e-9

# ── coordinate helpers ─────────────────────────────────────────────────────────

_CELL_RE = re.compile(r"^([A-Z]{1,3})(\d+)$")
_RANGE_RE = re.compile(r"^([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)$")
_INT_RE = re.compile(r"^[+-]?\d+$")
_STR_RE = re.compile(r'^"(.*)"$', re.S)


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letters(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        out = chr(ord("A") + r) + out
    return out


def split_coord(coord: str) -> tuple[str, str]:
    """``"'U-values'!$F$98"`` / ``"U-values!F98"`` -> ``("U-values", "F98")``."""
    text = (coord or "").strip().replace("$", "")
    if "!" not in text:
        return "", text.upper()
    sheet, _, cell = text.rpartition("!")
    sheet = sheet.strip()
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, cell.upper()


def _ref(expr: str, default_sheet: str) -> Optional[str]:
    """``"$E$9"`` in sheet ``Variants`` -> ``"Variants!E9"``; ``None`` if not a cell ref."""
    sheet, cell = split_coord(expr)
    if not _CELL_RE.match(cell):
        return None
    return f"{sheet or default_sheet}!{cell}"


def _range_ref(expr: str, default_sheet: str) -> Optional[tuple[str, int, int, int, int]]:
    """``"F839:DA839"`` -> ``(sheet, min_row, max_row, min_col, max_col)``."""
    sheet, body = split_coord(expr)
    m = _RANGE_RE.match(body)
    if not m:
        return None
    c1, r1, c2, r2 = _col_index(m.group(1)), int(m.group(2)), _col_index(m.group(3)), int(m.group(4))
    return (sheet or default_sheet, min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2))


# ── node access (a compiled graph OR a live openpyxl workbook pair) ────────────


def _nodes_of(graph: Any) -> Mapping[str, Mapping[str, Any]]:
    """The ``{coordinate: {value, formula, ...}}`` mapping behind ``graph``.

    Accepts a compiled ``GraphModel`` (``.nodes``), a plain mapping, or the
    :class:`WorkbookNodes` adapter, so the *same* resolution rule runs against the
    persisted graph and against the two openpyxl handles ``phpp_graph_eval`` already
    has open while writing.  That is deliberate: one rule, one place, no drift
    between "what we told the user" and "what we wrote".
    """
    nodes = getattr(graph, "nodes", None)
    if nodes is not None and hasattr(nodes, "get"):
        return nodes
    if hasattr(graph, "get"):
        return graph  # type: ignore[return-value]
    return {}


class WorkbookNodes(Mapping):
    """Lazy ``{coordinate: node}`` view over an openpyxl (formulas, values) pair.

    ``phpp_graph_eval`` writes through openpyxl, not through the compiled graph, and
    compiling a graph to decide one write address would cost ~35 s.  This adapter
    gives :func:`resolve_input` exactly the two fields it needs — ``formula`` and the
    cached ``value`` — straight from the already-open handles.  Lookups are cached,
    so re-reading a selector cell during a chain is free.
    """

    def __init__(self, wb: Any, wb_cached: Any):
        self._wb = wb
        self._cached = wb_cached
        self._memo: dict[str, Optional[dict]] = {}

    def _read(self, coord: str) -> Optional[dict]:
        sheet, cell = split_coord(coord)
        if not sheet or not _CELL_RE.match(cell):
            return None
        try:
            raw = self._wb[sheet][cell].value
        except (KeyError, ValueError, TypeError):
            return None
        formula = raw if (isinstance(raw, str) and raw.startswith("=")) else None
        try:
            value = self._cached[sheet][cell].value
        except (KeyError, ValueError, TypeError):
            value = None if formula is not None else raw
        return {"id": coord, "sheet": sheet, "cell": cell,
                "value": value, "formula": formula}

    def __getitem__(self, coord: str) -> dict:
        node = self.get(coord)
        if node is None:
            raise KeyError(coord)
        return node

    def get(self, coord: str, default: Any = None) -> Any:  # type: ignore[override]
        if coord not in self._memo:
            self._memo[coord] = self._read(coord)
        node = self._memo[coord]
        return default if node is None else node

    def __iter__(self):  # pragma: no cover - the adapter is point-query only
        return iter(())

    def __len__(self) -> int:  # pragma: no cover
        return 0


def _node(nodes: Mapping, coord: str) -> Mapping[str, Any]:
    return nodes.get(coord) or {}


def _value(nodes: Mapping, coord: str) -> Any:
    return _node(nodes, coord).get("value")


def _formula(nodes: Mapping, coord: str) -> Optional[str]:
    f = _node(nodes, coord).get("formula")
    return f if isinstance(f, str) and f.startswith("=") else None


def _empty(v: Any) -> bool:
    return v is None or v == ""


def _reproduces(candidate: Any, target: Any) -> bool:
    """Does ``candidate`` reproduce ``target``'s cached value?

    Both-empty counts: an untouched template holds no cached values at all, and a
    resolution rule that only works on a *filled* workbook is not file-agnostic.
    """
    if _empty(candidate) and _empty(target):
        return True
    if isinstance(candidate, bool) or isinstance(target, bool):
        return candidate == target
    if isinstance(candidate, (int, float)) and isinstance(target, (int, float)):
        scale = max(1.0, abs(float(candidate)), abs(float(target)))
        return abs(float(candidate) - float(target)) <= _VALUE_TOL * scale
    return candidate == target


# ── minimal formula reader ─────────────────────────────────────────────────────
#
# Not a formula engine.  The workbook has zero INDIRECT and zero OFFSET across
# 102,449 formula cells, so the address space is statically resolvable and the four
# shapes below cover every input chain measured in PHPP v10.6.  Anything else is a
# refusal, never a guess.

_CALL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*\((.*)\)$", re.S)


def _split_args(text: str) -> list[str]:
    """Split a call's argument text on top-level commas (paren- and quote-aware)."""
    args: list[str] = []
    buf: list[str] = []
    depth = 0
    quoted = False
    i = 0
    while i < len(text):
        ch = text[i]
        if quoted:
            buf.append(ch)
            if ch == '"':
                if i + 1 < len(text) and text[i + 1] == '"':
                    buf.append('"')
                    i += 1
                else:
                    quoted = False
        elif ch == '"':
            quoted = True
            buf.append(ch)
        elif ch in "([":
            depth += 1
            buf.append(ch)
        elif ch in ")]":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    args.append("".join(buf).strip())
    return args


def _as_call(expr: str) -> Optional[tuple[str, list[str]]]:
    """``"INDEX(F1:D1,2)"`` -> ``("INDEX", ["F1:D1", "2"])``; ``None`` if not one call."""
    text = expr.strip()
    m = _CALL_RE.match(text)
    if not m:
        return None
    inner = m.group(2)
    depth = 0
    quoted = False
    for i, ch in enumerate(inner):
        if quoted:
            quoted = not (ch == '"' and not (i + 1 < len(inner) and inner[i + 1] == '"'))
            continue
        if ch == '"':
            quoted = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth < 0:
                return None  # the matched ')' was not the closer — e.g. "A(1)+B(2)"
    if depth != 0:
        return None
    return m.group(1).upper(), _split_args(inner)


_EMPTY_STRING_ARGS = ('""', "''")


def _unwrap_blank_guard(expr: str, rounds: int = 4) -> str:
    """Strip PHPP's ``IF(<x>="","",<payload>)`` display guard down to ``<payload>``.

    The guard exists to show an empty cell instead of a 0; it is presentation, not a
    transform, so the payload is what actually carries the value.
    """
    for _ in range(rounds):
        call = _as_call(expr)
        if call and call[0] == "IF" and len(call[1]) == 3 and call[1][1] in _EMPTY_STRING_ARGS:
            expr = call[1][2].strip()
            continue
        break
    return expr


def _eval_int(expr: str, sheet: str, nodes: Mapping,
              selectors: dict[str, Any]) -> Optional[int]:
    """Evaluate an integer selector from cached values: ``2``, ``$E$9``, ``$E$9+1``.

    Every cell it reads is recorded in ``selectors`` — that is what makes the
    resolution auditable (D14) instead of a number that appeared from nowhere.
    """
    text = (expr or "").strip()
    if not text:
        return None
    if _INT_RE.match(text):
        return int(text)
    for op in ("+", "-"):
        parts = _split_top(text, op)
        if parts is not None:
            left, right = parts
            a = _eval_int(left, sheet, nodes, selectors)
            b = _eval_int(right, sheet, nodes, selectors)
            if a is None or b is None:
                return None
            return a + b if op == "+" else a - b
    ref = _ref(text, sheet)
    if ref is None:
        return None
    v = _value(nodes, ref)
    selectors[ref] = v
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if float(v) != int(v):
        return None
    return int(v)


def _split_top(text: str, op: str) -> Optional[tuple[str, str]]:
    """Split ``text`` at the LAST top-level ``op`` (left-assoc), or ``None``."""
    depth = 0
    quoted = False
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if quoted:
            if ch == '"':
                quoted = False
            continue
        if ch == '"':
            quoted = True
        elif ch in ")]":
            depth += 1
        elif ch in "([":
            depth -= 1
        elif ch == op and depth == 0 and i > 0:
            prev = text[i - 1]
            if prev in "+-*/^(,&=<>":
                continue  # a sign, not an operator
            return text[:i], text[i + 1:]
    return None


_UNKNOWN = object()


def _eval_key(expr: str, sheet: str, nodes: Mapping, selectors: dict[str, Any]) -> Any:
    """Evaluate a lookup key from cached values: a literal, a cell, or LEFT/RIGHT/TRIM."""
    text = (expr or "").strip()
    m = _STR_RE.match(text)
    if m:
        return m.group(1).replace('""', '"')
    if _INT_RE.match(text):
        return int(text)
    call = _as_call(text)
    if call:
        name, args = call
        if name in ("LEFT", "RIGHT") and len(args) in (1, 2):
            base = _eval_key(args[0], sheet, nodes, selectors)
            if base is _UNKNOWN or base is None:
                return _UNKNOWN
            n = _eval_int(args[1], sheet, nodes, selectors) if len(args) == 2 else 1
            if n is None or n < 0:
                return _UNKNOWN
            s = str(base)
            return s[:n] if name == "LEFT" else s[len(s) - n:]
        if name in ("TRIM", "UPPER", "LOWER") and len(args) == 1:
            base = _eval_key(args[0], sheet, nodes, selectors)
            if base is _UNKNOWN or base is None:
                return _UNKNOWN
            s = str(base)
            return {"TRIM": s.strip, "UPPER": s.upper, "LOWER": s.lower}[name]()
        return _UNKNOWN
    ref = _ref(text, sheet)
    if ref is None:
        return _UNKNOWN
    v = _value(nodes, ref)
    selectors[ref] = v
    return v


def _key_equal(a: Any, b: Any) -> bool:
    """Excel's exact-match semantics: case-insensitive for text, numeric otherwise."""
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().casefold() == b.strip().casefold()
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return _reproduces(a, b)
    return a == b


# ── one hop ────────────────────────────────────────────────────────────────────


def _members(rng: tuple[str, int, int, int, int]) -> tuple[list[str], bool, bool]:
    """Member coordinates of a 1-D range, plus (is_row, is_col) orientation flags."""
    sheet, r1, r2, c1, c2 = rng
    is_row, is_col = (r1 == r2), (c1 == c2)
    if is_row and not is_col:
        return [f"{sheet}!{_col_letters(c)}{r1}" for c in range(c1, c2 + 1)], True, False
    if is_col and not is_row:
        return [f"{sheet}!{_col_letters(c1)}{r}" for r in range(r1, r2 + 1)], False, True
    if is_row and is_col:
        return [f"{sheet}!{_col_letters(c1)}{r1}"], True, True
    return [], False, False  # 2-D block — not a 1-D selector target


def _hop(kind: str, src: str, dst: str, formula: str, detail: str,
         precision: str) -> dict:
    assert precision in PRECISION_STATES, precision
    return {"kind": kind, "from": src, "to": dst, "formula": formula,
            "detail": detail, "precision": precision}


def _next_hop(nodes: Mapping, coord: str, formula: str,
              selectors: dict[str, Any]) -> tuple[Optional[dict], Optional[str]]:
    """One step from a formula cell toward the cell that actually holds the input.

    Returns ``(hop, None)`` or ``(None, reason)``.  Four accepted shapes, in the
    order they are tried:

    1. **alias** — the formula body is exactly one cell reference (``=F98``,
       ``=Variants!E839``).  A bare reference has no transform to hide, so it is a
       pass-through *structurally* and needs no value check.  That matters: on an
       untouched template no cell has a cached value, and a value-only rule would
       refuse the whole chain.
    2. **index** — ``INDEX(<1-D range>, <selector>)``.  The selector is *evaluated*
       from cached values (``$E$9+1`` with ``E9=1`` -> position 2 -> column ``G``),
       then the selected member must reproduce this cell's cached value.  If the
       selector cannot be evaluated, fall back to value-matching across the members
       and accept **only** a unique match — measured on row 839 that fallback finds
       six equal candidates (``G839``..``L839`` all hold 0.6), which is exactly the
       ambiguity that must refuse rather than guess.
    3. **vlookup** — ``VLOOKUP(<key>, <range>, <col>, 0)``, exact-match only.  The
       key and the column index are evaluated from cached values and the first
       column must match the key on exactly one row.  Value-verified afterwards.
       This is the ONLY string-keyed join this module resolves, it is reported as
       ``precision: "joined"``, and it is not an attempt to repair the severed
       assembly join (no edge is created and nothing is inferred from a designation).
    4. **pass_through** — the legacy value-verified rule: exactly one cell reference
       in the whole formula AND the two currently hold the same value, so a genuine
       transform (``=A1*1.2``) is never mistaken for a mirror.
    """
    sheet, _cell = split_coord(coord)
    here = _value(nodes, coord)
    body = _unwrap_blank_guard(formula[1:].strip())

    # 1. alias
    ref = _ref(body, sheet)
    if ref is not None and ref != coord:
        return _hop("alias", coord, ref, formula,
                    "the formula is a bare reference — a pass-through by construction",
                    "exact"), None

    call = _as_call(body)

    # 2. INDEX(<range>, <selector>)
    if call and call[0] == "INDEX":
        args = call[1]
        if len(args) != 2:
            return None, (f"INDEX with {len(args)} arguments is not a 1-D selector "
                          f"this module resolves")
        rng = _range_ref(args[0], sheet)
        if rng is None:
            return None, "INDEX over a non-static range"
        members, _is_row, _is_col = _members(rng)
        if not members:
            return None, "INDEX over a 2-D block — not a resolvable 1-D selector"
        if len(members) > MAX_SCAN:
            return None, f"INDEX range exceeds the {MAX_SCAN}-cell scan budget"
        pos = _eval_int(args[1], sheet, nodes, selectors)
        if pos is not None:
            if not (1 <= pos <= len(members)):
                return None, f"INDEX position {pos} falls outside its range"
            target = members[pos - 1]
            if not _reproduces(_value(nodes, target), here):
                return None, (f"INDEX selects {target}, but its cached value "
                              f"{_value(nodes, target)!r} does not reproduce "
                              f"{coord}'s {here!r}")
            return _hop("index", coord, target, formula,
                        f"INDEX position {pos} of {args[0]} (selector evaluated from "
                        f"{', '.join(sorted(selectors)) or 'a literal'})",
                        "exact"), None
        matches = [m for m in members if _reproduces(_value(nodes, m), here)]
        if len(matches) != 1:
            return None, (f"INDEX selector could not be evaluated and {len(matches)} "
                          f"member cells reproduce {coord}'s value — ambiguous, refusing "
                          f"rather than guessing")
        return _hop("index", coord, matches[0], formula,
                    "INDEX selector unevaluable; exactly one member reproduces the "
                    "cached value", "table"), None

    # 3. VLOOKUP(<key>, <range>, <col>, 0)
    if call and call[0] == "VLOOKUP":
        args = call[1]
        if len(args) != 4:
            return None, "VLOOKUP without an explicit range_lookup argument"
        flag = (args[3] or "").strip().upper()
        if flag not in ("0", "FALSE", "FALSE()"):
            return None, "VLOOKUP is approximate-match — the row it lands on is not static"
        rng = _range_ref(args[1], sheet)
        if rng is None:
            return None, "VLOOKUP over a non-static range"
        rsheet, r1, r2, c1, c2 = rng
        if (r2 - r1 + 1) > MAX_SCAN:
            return None, f"VLOOKUP range exceeds the {MAX_SCAN}-row scan budget"
        key = _eval_key(args[0], sheet, nodes, selectors)
        if key is _UNKNOWN or _empty(key):
            return None, "VLOOKUP key could not be evaluated from cached values"
        col_off = _eval_int(args[2], sheet, nodes, selectors)
        if col_off is None or col_off < 1 or c1 + col_off - 1 > c2:
            return None, "VLOOKUP column index could not be evaluated from cached values"
        key_col = _col_letters(c1)
        rows = [r for r in range(r1, r2 + 1)
                if _key_equal(_value(nodes, f"{rsheet}!{key_col}{r}"), key)]
        if len(rows) != 1:
            return None, (f"VLOOKUP key {key!r} matches {len(rows)} rows in "
                          f"{args[1]} — ambiguous, refusing rather than guessing")
        target = f"{rsheet}!{_col_letters(c1 + col_off - 1)}{rows[0]}"
        if not _reproduces(_value(nodes, target), here):
            return None, (f"VLOOKUP resolves to {target}, but its cached value "
                          f"{_value(nodes, target)!r} does not reproduce {coord}'s {here!r}")
        return _hop("vlookup", coord, target, formula,
                    f"exact-match VLOOKUP on key {key!r}, column offset {col_off}",
                    "joined"), None

    # 4. legacy value-verified pass-through
    refs = _formula_refs(body, sheet)
    if len(refs) != 1:
        return None, (f"the formula reads {len(refs)} distinct references and is not a "
                      f"shape this module resolves")
    target = refs[0]
    if ":" in target.split("!", 1)[-1]:
        return None, "the single reference is a range, not a cell"
    if _empty(here) and _empty(_value(nodes, target)):
        return None, ("the formula is a transform with no cached values to verify it "
                      "against — refusing rather than assuming a pass-through")
    if not _reproduces(_value(nodes, target), here):
        return None, (f"{coord} is a transform of {target}, not a pass-through "
                      f"({_value(nodes, target)!r} -> {here!r})")
    return _hop("pass_through", coord, target, formula,
                "single reference, and the two hold the same cached value",
                "exact"), None


def _formula_refs(body: str, sheet: str) -> list[str]:
    """Distinct cell/range references in a formula body, in a stable order."""
    from openpyxl.formula.tokenizer import Tokenizer

    try:
        raw = [t.value for t in Tokenizer("=" + body).items
               if t.type == "OPERAND" and t.subtype == "RANGE"]
    except Exception:  # noqa: BLE001 - an unparseable formula is simply not resolvable
        return []
    out: list[str] = []
    for r in raw:
        s, c = split_coord(r)
        coord = f"{s or sheet}!{c}"
        if coord not in out:
            out.append(coord)
    return out


# ── the chain ──────────────────────────────────────────────────────────────────

#: Weakest-wins ordering for the chain's overall precision claim.
_PRECISION_RANK = {"exact": 0, "joined": 1, "table": 2}

#: The variant selectors a Variants-mediated resolution is only valid under (D14).
#: Named structurally rather than looked up, because they are the sheet's own
#: mechanism, not this file's data — ``Variants!E9`` is parsed out of ``Variants!E8``.
VARIANT_SELECTORS: tuple[str, ...] = ("Variants!E8", "Variants!E9")


def infer_thickness_cell(lambda_target: str, current_d_mm: Any, value_of: Any) -> str | None:
    """The thickness literal that belongs to a variant-table λ literal.

    In PHPP's Variants workbook a layer's λ and thickness come from one block:
    the λ row is keyed by the layer letter and the thickness sits in the ROW
    BELOW, same column (Variants!G376 = 0.039 W/(mK) and Variants!G377 = 100
    mm for "d-Insulation roof PIR"). The thickness chain in U-values
    (``R99 = G99 = INDEX(IF(...), MATCH(key)+1, 1)``) is a 3-argument INDEX this
    module does not resolve, so the structure is INFERRED — and verified: the
    candidate is accepted only when its cached value equals the thickness
    currently shown for the layer. A guess that does not reproduce the number
    is not a write target.
    """
    if not lambda_target or "!" not in lambda_target:
        return None
    sheet, cell = lambda_target.split("!", 1)
    m = re.match(r"([A-Z]+)(\d+)$", cell)
    if not m:
        return None
    candidate = f"{sheet}!{m.group(1)}{int(m.group(2)) + 1}"
    try:
        v = value_of(candidate)
        d = float(current_d_mm)
    except (TypeError, ValueError):
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return candidate if abs(float(v) - d) <= max(0.5, 0.005 * abs(d)) else None


def resolve_input(graph: Any, coordinate: str, *, max_hops: int = MAX_HOPS) -> dict:
    """Follow ``coordinate``'s chain to the cell that actually holds the input.

    Returns::

        {"coordinate", "status", "write_target", "hops", "hop_count",
         "precision", "reached_via", "resolved_under", "value", "formula",
         "target_value", "stopped_at", "reason"}

    ``status`` is one of:

    ``"input"``     the coordinate has no formula — it *is* the input cell.
    ``"resolved"``  a chain was followed to a formula-free leaf; ``write_target``
                    is that leaf.
    ``"refused"``   the chain stops at a formula cell this module will not resolve
                    past.  ``write_target`` is ``None``, ``stopped_at`` names the
                    cell and ``reason`` says why.  A refusal is a *result*: the
                    caller reports it, it does not raise.

    ``resolved_under`` (D14) carries every selector cell whose cached value the
    resolution read, plus the ``Variants`` selectors whenever the chain touched that
    sheet — the target is only valid while they hold those values.
    """
    nodes = _nodes_of(graph)
    coordinate = (coordinate or "").strip()
    sheet, cell = split_coord(coordinate)
    base = {
        "coordinate": coordinate,
        "value": _value(nodes, coordinate),
        "formula": _formula(nodes, coordinate),
        "hops": [],
        "hop_count": 0,
        "precision": "exact",
        "reached_via": [],
        "resolved_under": {},
        "target_value": None,
        "stopped_at": None,
        "reason": None,
    }
    if not sheet or not _CELL_RE.match(cell):
        return {**base, "status": "refused", "write_target": None,
                "stopped_at": coordinate,
                "reason": f"{coordinate!r} is not a single-cell coordinate"}

    selectors: dict[str, Any] = {}
    hops: list[dict] = []
    seen = {coordinate}
    current = coordinate

    while True:
        formula = _formula(nodes, current)
        if formula is None:
            break
        if len(hops) >= max_hops:
            return {**base, "status": "refused", "write_target": None,
                    "hops": hops, "hop_count": len(hops),
                    "resolved_under": _resolved_under(nodes, selectors, hops, coordinate),
                    "reached_via": [h["to"] for h in hops],
                    "precision": _chain_precision(hops),
                    "stopped_at": current,
                    "reason": f"the input chain is longer than the {max_hops}-hop budget"}
        hop, reason = _next_hop(nodes, current, formula, selectors)
        if hop is None:
            return {**base, "status": "refused", "write_target": None,
                    "hops": hops, "hop_count": len(hops),
                    "resolved_under": _resolved_under(nodes, selectors, hops, coordinate),
                    "reached_via": [h["to"] for h in hops],
                    "precision": _chain_precision(hops),
                    "stopped_at": current,
                    "reason": reason}
        if hop["to"] in seen:
            return {**base, "status": "refused", "write_target": None,
                    "hops": hops, "hop_count": len(hops),
                    "resolved_under": _resolved_under(nodes, selectors, hops, coordinate),
                    "reached_via": [h["to"] for h in hops],
                    "precision": _chain_precision(hops),
                    "stopped_at": current,
                    "reason": f"the chain revisits {hop['to']} — circular, refusing"}
        hops.append(hop)
        seen.add(hop["to"])
        current = hop["to"]

    return {
        **base,
        "status": "resolved" if hops else "input",
        "write_target": current,
        "hops": hops,
        "hop_count": len(hops),
        "precision": _chain_precision(hops),
        "reached_via": [h["to"] for h in hops],
        "resolved_under": _resolved_under(nodes, selectors, hops, coordinate),
        "target_value": _value(nodes, current),
        "reason": None,
    }


def _chain_precision(hops: list[dict]) -> str:
    return max((h["precision"] for h in hops), key=lambda p: _PRECISION_RANK[p],
               default="exact")


def _resolved_under(nodes: Mapping, selectors: dict[str, Any], hops: list[dict],
                    coordinate: str) -> dict:
    """The selector state the resolution is valid under (D14).

    Every cell whose cached value was read to evaluate a selector, plus the two
    ``Variants`` selectors whenever the chain touched the ``Variants`` sheet — the
    active-variant column is what the last hop of a PHPP input chain depends on.
    """
    out: dict[str, Any] = dict(selectors)
    touched = [coordinate] + [h["to"] for h in hops]
    if any(c.split("!", 1)[0] == "Variants" for c in touched):
        for sel in VARIANT_SELECTORS:
            node = nodes.get(sel)
            if node is not None:
                out.setdefault(sel, node.get("value"))
    return out


# ── protection ─────────────────────────────────────────────────────────────────

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_SHEET_PROT_RE = re.compile(rb"<sheetProtection\b[^>]*>")
_CELL_STYLE_RE = re.compile(rb'<c r="([A-Z]{1,3}\d+)"(?:(?![/>])[^>])*?\bs="(\d+)"')


class ProtectionModel:
    """Per-sheet protection state and the cells whose style leaves them unlocked.

    Read straight from the package XML (``xl/styles.xml`` + each worksheet part)
    because openpyxl's read-only mode does not expose ``sheetProtection`` at all and
    its normal mode costs ~30 s on a PHPP workbook. Sheet protection flags are read
    eagerly, while unlocked-cell coordinates are indexed only for a sheet when a
    verdict asks about it. ``summary()`` deliberately materializes every sheet so
    its count remains a complete workbook-wide measurement.
    """

    def __init__(self, sheets: dict[str, str], unlocked: dict[str, set[str]],
                 source: str, *, sheet_parts: Optional[dict[str, str]] = None,
                 unlocked_style_ids: Optional[set[int]] = None,
                 source_signature: Optional[tuple[int, int]] = None):
        self._sheets = sheets          # sheet name -> "enforced" | "declared_only"
        self._unlocked = unlocked      # sheet name -> {"G839", ...}
        self.source = source
        self._sheet_parts = dict(sheet_parts or {})
        self._unlocked_style_ids = set(unlocked_style_ids or ())
        self._source_signature = source_signature
        self._loaded_unlocked_sheets = set(sheets) if sheet_parts is None else set(unlocked)
        self._unlocked_lock = threading.RLock()

    def _load_unlocked_sheet(self, sheet: str) -> None:
        """Index one worksheet on demand; unreadable data conservatively stays locked."""
        if sheet in self._loaded_unlocked_sheets:
            return
        with self._unlocked_lock:
            if sheet in self._loaded_unlocked_sheets:
                return
            part = self._sheet_parts.get(sheet)
            if part is None:
                return
            if not self._unlocked_style_ids:
                self._loaded_unlocked_sheets.add(sheet)
                return
            try:
                source_path = Path(self.source)
                stat = source_path.stat()
                if self._source_signature is not None and (
                    stat.st_mtime_ns, stat.st_size
                ) != self._source_signature:
                    # The workbook changed after the sheet flags were read. Do not
                    # combine protection data from one version with styles from
                    # another: absent proof of an unlocked cell means locked.
                    self._loaded_unlocked_sheets.add(sheet)
                    return
                with zipfile.ZipFile(source_path) as zf:
                    data = zf.read(part)
                found = {
                    cell.decode("ascii")
                    for cell, style in _CELL_STYLE_RE.findall(data)
                    if int(style) in self._unlocked_style_ids
                }
                if found:
                    self._unlocked[sheet] = found
            except (zipfile.BadZipFile, OSError, KeyError, RuntimeError):
                # A missing/corrupt part must never promote a cell to writable.
                pass
            finally:
                self._loaded_unlocked_sheets.add(sheet)

    def _load_all_unlocked_sheets(self) -> None:
        for sheet in self._sheet_parts:
            self._load_unlocked_sheet(sheet)

    # -- queries --
    def sheet_state(self, sheet: str) -> str:
        """``"enforced"`` only when the sheet asserts ``<sheetProtection sheet="1">``."""
        state = self._sheets.get(sheet, "declared_only")
        assert state in PROTECTION_STATES, state
        return state

    def enforced(self, sheet: str) -> bool:
        return self.sheet_state(sheet) == "enforced"

    def locked(self, coordinate: str) -> bool:
        """Is this cell locked *as declared*?  Excel's default for every cell is locked."""
        sheet, cell = split_coord(coordinate)
        self._load_unlocked_sheet(sheet)
        return cell not in self._unlocked.get(sheet, ())

    def summary(self) -> dict:
        self._load_all_unlocked_sheets()
        return {
            "source": self.source,
            "sheets": len(self._sheets),
            "enforced_sheets": sorted(s for s, v in self._sheets.items() if v == "enforced"),
            "declared_only_sheets": sorted(s for s, v in self._sheets.items()
                                           if v == "declared_only"),
            "unlocked_cells": sum(len(v) for v in self._unlocked.values()),
        }


def _unlocked_style_ids(styles_xml: bytes) -> set[int]:
    """Indices into ``cellXfs`` whose ``<protection locked="0"/>`` unlocks the cell."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(styles_xml)
    cell_xfs = root.find(f"{{{_MAIN_NS}}}cellXfs")
    out: set[int] = set()
    if cell_xfs is None:
        return out
    for i, xf in enumerate(cell_xfs):
        prot = xf.find(f"{{{_MAIN_NS}}}protection")
        if prot is not None and prot.get("locked") in ("0", "false"):
            out.add(i)
    return out


def build_protection_model(path: str | Path) -> ProtectionModel:
    """Read ``path``'s declared protection.  Never raises — an unreadable package
    yields an all-``declared_only`` model, which is the *conservative* reading for
    the ``protection`` field and, because formula presence is always decisive, never
    turns a refusal into a write."""
    from .phpp_graph_store import _sheet_file_map

    path = Path(path)
    sheets: dict[str, str] = {}
    unlocked: dict[str, set[str]] = {}
    name_to_part: dict[str, str] = {}
    unlocked_ids: set[int] = set()
    source_signature: Optional[tuple[int, int]] = None
    try:
        stat = path.stat()
        source_signature = (stat.st_mtime_ns, stat.st_size)
        with zipfile.ZipFile(path) as zf:
            name_to_part, _wb_xml = _sheet_file_map(zf)
            try:
                unlocked_ids = _unlocked_style_ids(zf.read("xl/styles.xml"))
            except Exception:  # noqa: BLE001 — no styles part, or an unparseable one
                unlocked_ids = set()
            for sheet_name, part in name_to_part.items():
                try:
                    data = zf.read(part)
                except (KeyError, RuntimeError):
                    sheets[sheet_name] = "declared_only"
                    continue
                m = _SHEET_PROT_RE.search(data)
                declared = m.group(0) if m else b""
                sheets[sheet_name] = (
                    "enforced" if b'sheet="1"' in declared or b"sheet='1'" in declared
                    else "declared_only"
                )
    except (zipfile.BadZipFile, OSError, KeyError):
        pass
    return ProtectionModel(
        sheets,
        unlocked,
        source=str(path),
        sheet_parts=name_to_part if unlocked_ids else None,
        unlocked_style_ids=unlocked_ids,
        source_signature=source_signature,
    )


@lru_cache(maxsize=8)
def _protection_cached(path: str, _signature: tuple) -> ProtectionModel:
    return build_protection_model(path)


def protection_model(path: str | Path) -> ProtectionModel:
    """:func:`build_protection_model`, memoized on ``(path, mtime, size)``."""
    p = Path(path)
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (0, 0)
    return _protection_cached(str(p), sig)


# ── the editability verdict ────────────────────────────────────────────────────


def _editable_state(has_formula: bool, enforced: bool, locked: bool) -> str:
    """The verdict lattice documented in this module's docstring."""
    if enforced and locked:
        return "locked"
    return "override" if has_formula else "input"


def _cell_row(**kw: Any) -> dict:
    """A row matching ``tool_schemas.CELL_FIELDS`` exactly (asserted, not assumed)."""
    row = {field: kw.get(field) for field in CELL_FIELDS}
    assert row["protection"] in PROTECTION_STATES, row["protection"]
    assert row["editable"] in EDITABLE_STATES, row["editable"]
    assert row["precision"] in PRECISION_STATES, row["precision"]
    extra = [k for k in kw if k not in CELL_FIELDS]
    if extra:  # pragma: no cover — guards contract drift
        raise AssertionError(f"unknown CELL_FIELDS keys: {extra}")
    return row


def _driven_by(graph: Any, coordinate: str, limit: int = 8) -> list[str]:
    """Immediate graph predecessors — what computes this cell."""
    g = getattr(graph, "graph", None)
    if g is None:
        return []
    try:
        return sorted(g.predecessors(coordinate))[:limit]
    except Exception:  # noqa: BLE001 — a missing node has no drivers, not a crash
        return []


def _upstream_inputs(graph: Any, coordinate: str, *, depth: int = 6,
                     limit: int = 400) -> list[str]:
    """Formula-free cells feeding ``coordinate`` (bounded backward walk)."""
    g = getattr(graph, "graph", None)
    nodes = _nodes_of(graph)
    if g is None:
        return []
    seen = {coordinate}
    frontier = [coordinate]
    found: list[str] = []
    for _ in range(depth):
        nxt: list[str] = []
        for node in frontier:
            try:
                preds = list(g.predecessors(node))
            except Exception:  # noqa: BLE001
                continue
            for p in preds:
                if p in seen or len(seen) > limit:
                    continue
                seen.add(p)
                if ":" in p.split("!", 1)[-1]:
                    continue  # collapsed range node, not a cell
                if _formula(nodes, p) is None:
                    found.append(p)
                else:
                    nxt.append(p)
        frontier = nxt
        if not frontier:
            break
    return found


def cell_verdict(graph: Any, coordinate: str, *, protection: Optional[ProtectionModel] = None,
                 labels: Optional[Mapping[str, Any]] = None,
                 designations: Optional[Mapping[str, Any]] = None,
                 validation: Optional[dict] = None,
                 alternatives: int = MAX_ALTERNATIVES) -> dict:
    """The full answer for one cell: may it change, and where would the write land?

    Returns a ``tool_schemas.CELL_FIELDS`` row plus four keys the contract does not
    cover but a refusal needs to be *useful* rather than merely correct::

        "writable"        bool — True only for editable == "input"
        "reason"          why a write is refused (None when writable)
        "driven_by"       the cells that compute this one (immediate predecessors)
        "change_instead"  <= `alternatives` rows the user CAN change
        "resolution"      the raw :func:`resolve_input` payload
        "target"          a CELL_FIELDS row for the resolved write target

    ``protection`` is optional; without it every sheet reads ``declared_only``,
    which is the conservative reading (it never promotes a refusal to a write,
    because formula presence decides that on its own).
    """
    nodes = _nodes_of(graph)
    sheet, _cell = split_coord(coordinate)
    node = _node(nodes, coordinate)
    formula = _formula(nodes, coordinate)
    enforced = bool(protection and protection.enforced(sheet))
    locked = bool(protection.locked(coordinate)) if protection else True
    state = _editable_state(formula is not None, enforced, locked)

    resolution = resolve_input(graph, coordinate)
    target = resolution.get("write_target")

    row = _cell_row(
        coordinate=coordinate,
        sheet=sheet,
        label=(labels or {}).get(coordinate),
        designation=(designations or {}).get(coordinate),
        value=node.get("value"),
        formula=formula,
        protection=protection.sheet_state(sheet) if protection else "declared_only",
        editable=state,
        write_target=target,
        resolved_under=resolution.get("resolved_under") or {},
        shown_at=coordinate if (target and target != coordinate) else None,
        input_behind=target if (target and target != coordinate) else None,
        validation=validation,
        precision=resolution.get("precision", "exact"),
        reached_via=resolution.get("reached_via") or [],
    )

    writable = state == "input"
    reason: Optional[str] = None
    if not writable:
        if formula is not None:
            reason = (
                f"D13 — {coordinate} holds a formula ({formula}); writing a constant "
                f"over it would delete that formula and decouple everything downstream."
            )
            if state == "locked":
                reason += (" The sheet also enforces protection and this cell is "
                           "locked, so Excel itself refuses the edit.")
            else:
                reason += (" The sheet's protection is declared but not enforced, so "
                           "Excel would allow it — this platform does not, without an "
                           "explicit override and a restore string.")
        else:
            reason = (f"{coordinate} carries no formula but sits on a sheet that "
                      f"enforces protection and is locked, so it is not an input.")

    target_row: Optional[dict] = None
    if target and target != coordinate:
        t_sheet, _t_cell = split_coord(target)
        t_formula = _formula(nodes, target)
        t_enforced = bool(protection and protection.enforced(t_sheet))
        t_locked = bool(protection.locked(target)) if protection else True
        target_row = _cell_row(
            coordinate=target,
            sheet=t_sheet,
            label=(labels or {}).get(target),
            designation=(designations or {}).get(target),
            value=_value(nodes, target),
            formula=t_formula,
            protection=protection.sheet_state(t_sheet) if protection else "declared_only",
            editable=_editable_state(t_formula is not None, t_enforced, t_locked),
            write_target=target,
            resolved_under=resolution.get("resolved_under") or {},
            shown_at=coordinate,
            input_behind=None,
            validation=None,
            precision=resolution.get("precision", "exact"),
            reached_via=resolution.get("reached_via") or [],
        )

    change_instead: list[dict] = []
    if not writable:
        if target_row is not None and target_row["editable"] == "input":
            change_instead.append({
                "coordinate": target,
                "sheet": target_row["sheet"],
                "label": target_row["label"],
                "value": target_row["value"],
                "editable": "input",
                "why": ("this is the cell the value actually lives in — "
                        + " -> ".join([coordinate] + resolution["reached_via"])),
            })
        for cand in _upstream_inputs(graph, coordinate):
            if len(change_instead) >= max(0, alternatives):
                break
            if any(c["coordinate"] == cand for c in change_instead):
                continue
            c_sheet, _cc = split_coord(cand)
            c_enforced = bool(protection and protection.enforced(c_sheet))
            c_locked = bool(protection.locked(cand)) if protection else True
            if _editable_state(False, c_enforced, c_locked) != "input":
                continue
            change_instead.append({
                "coordinate": cand,
                "sheet": c_sheet,
                "label": (labels or {}).get(cand),
                "value": _value(nodes, cand),
                "editable": "input",
                "why": "an input cell upstream of this one",
            })

    return {
        **row,
        "writable": writable,
        "reason": reason,
        "driven_by": _driven_by(graph, coordinate),
        "change_instead": change_instead[:max(0, alternatives)],
        "resolution": resolution,
        "target": target_row,
    }


def may_write(graph: Any, coordinate: str, *,
              protection: Optional[ProtectionModel] = None,
              override: bool = False) -> dict:
    """May we write **at** ``coordinate`` itself?

    Returns ``{"allowed", "coordinate", "target", "redirect", "restore", "reason",
    "verdict"}``.

    This answers the literal question, which is the one D13 is about: a write *at*
    ``Variants!E839`` is refused because that cell holds the mirror formula, and the
    refusal quotes it.  ``target`` still names where the value actually lives, and
    ``redirect`` is True when the caller should move the write there — that is what
    :func:`resolve_write` does for them.

    ``override=True`` unlocks the ``override`` state (an unlocked formula cell,
    a PHPP default a user may type over) and then ``restore`` carries the formula
    text needed to put the cell back — D13's "explicit override plus a stored
    restore string".  A ``locked`` cell is never unlocked by ``override``.
    """
    verdict = cell_verdict(graph, coordinate, protection=protection)
    target = verdict.get("write_target")
    redirect = bool(target and target != coordinate)
    formula = verdict.get("formula")
    state = verdict["editable"]

    if state == "input":
        return {"allowed": True, "coordinate": coordinate, "target": coordinate,
                "redirect": False, "restore": None, "reason": None, "verdict": verdict}

    reason = verdict["reason"]
    if redirect:
        reason = f"{reason} The value lives in {target} — write there instead."

    if state == "override" and override:
        return {"allowed": True, "coordinate": coordinate, "target": coordinate,
                "redirect": redirect, "restore": formula,
                "reason": ("override accepted: the formula above is the restore string "
                           "that puts this cell back"),
                "verdict": verdict}

    return {"allowed": False, "coordinate": coordinate, "target": target,
            "redirect": redirect, "restore": formula, "reason": reason,
            "verdict": verdict}


def resolve_write(graph: Any, coordinate: str, *,
                  protection: Optional[ProtectionModel] = None,
                  override: bool = False) -> dict:
    """Where should a write *for the quantity displayed at* ``coordinate`` land?

    The write path's entry point: resolve the chain first, then ask
    :func:`may_write` about the **leaf**, so a caller that honours this function
    cannot land one hop short and cannot overwrite a formula.  Returns the same
    shape as :func:`may_write`, with ``coordinate`` the cell that was asked about
    and ``target`` the cell that would actually be written.
    """
    resolution = resolve_input(graph, coordinate)
    target = resolution.get("write_target")
    if target is None:
        return {"allowed": False, "coordinate": coordinate, "target": None,
                "redirect": False, "restore": None,
                "reason": resolution.get("reason")
                          or f"no write target could be resolved for {coordinate}",
                "verdict": cell_verdict(graph, coordinate, protection=protection),
                "resolution": resolution}
    decision = may_write(graph, target, protection=protection, override=override)
    decision["coordinate"] = coordinate
    decision["target"] = target
    decision["redirect"] = target != coordinate
    decision["resolution"] = resolution
    return decision


# ── bulk reporting ─────────────────────────────────────────────────────────────


def editability_histogram(graph: Any, coordinates: Iterable[str], *,
                          protection: Optional[ProtectionModel] = None) -> dict:
    """``{"input": n, "override": n, "locked": n}`` plus resolution counts.

    Exists to be *run*, not trusted: a rule that calls everything editable is as
    broken as the one it replaces, and the only way to see that is the distribution.
    """
    nodes = _nodes_of(graph)
    counts = {s: 0 for s in EDITABLE_STATES}
    protection_counts = {s: 0 for s in PROTECTION_STATES}
    statuses: dict[str, int] = {}
    formula_cells = 0
    locked_flags = 0
    redirected = 0
    total = 0
    for coord in coordinates:
        sheet, cell = split_coord(coord)
        if not sheet or not _CELL_RE.match(cell):
            continue
        total += 1
        formula = _formula(nodes, coord)
        formula_cells += formula is not None
        enforced = bool(protection and protection.enforced(sheet))
        locked = bool(protection.locked(coord)) if protection else True
        locked_flags += locked
        counts[_editable_state(formula is not None, enforced, locked)] += 1
        protection_counts[protection.sheet_state(sheet) if protection
                          else "declared_only"] += 1
        res = resolve_input(graph, coord)
        statuses[res["status"]] = statuses.get(res["status"], 0) + 1
        if res.get("write_target") and res["write_target"] != coord:
            redirected += 1
    return {"examined": total, "editable": counts, "protection": protection_counts,
            "formula_cells": formula_cells, "declared_locked_cells": locked_flags,
            "resolution_status": statuses, "redirected_to_a_deeper_cell": redirected}
