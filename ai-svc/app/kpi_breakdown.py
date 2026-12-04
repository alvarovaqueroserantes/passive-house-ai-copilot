"""W3 — the contributor table for a KPI, in one call.

The failure this fixes, measured on the real file.  Asked *"why is the heating
demand 81 kWh/(m²a) instead of 15, and what are the main contributors?"* the
platform took **ten ``explain_number`` calls** — one to reach the transmission
total, one per element row, and then six more purely to fetch the area and the
U-value behind each row, one number at a time.  Every one of those calls read
the *same table*.  A spreadsheet's contributor table is a single object; asking
for it a cell at a time is what burned the budget before the answer arrived.

Now that ``extract.extract_cell_context`` resolves labels (``Heating!O21`` ->
"Windows"), the whole table can come back at once — value, label, unit, share,
**and the driving inputs behind each row** (the area and the U-value that were
costing six extra calls).

THE STRUCTURE IS DERIVED, NOT HARD-CODED.  Nothing here knows that the heating
demand lives at ``Verification!I36`` or that the transmission rows are
``Heating!O14:O25``.  The KPI's own formula chain names its summands:

    Verification!I36 = IF(ISNUMBER(Heating!Q78),Heating!Q78,"")
    Heating!Q78      = IF(AND(...),O78/O9,"")          <- O9 is the normaliser
    Heating!O78      = IF(ISNUMBER(O45),O45-O74,"")
    Heating!O45      = (I45+K45)*M45
    Heating!I45      = O27
    Heating!O27      = IF(ISNUMBER(AG97),SUM(O14:O25),"")   <- an AGGREGATION

An aggregation is the thing being looked for: a cell whose payload is a ``SUM``
over a range, or a top-level ``+`` chain of cell references.  Its summands are
the contributors; each summand's own operands (``G21*I21*K21*M21``) are the
driving inputs; ``cell_context`` supplies the words.  That rule is a property of
spreadsheets, not of this workbook, so it runs on a file nobody has seen — on a
workbook where the table is empty it simply finds no populated summands and says
so, which is the correct answer rather than a crash.

Two rulings worth stating, because they are what keep the payload honest:

* **The walk descends *through* aggregations, then prunes the roll-ups.**  The
  heating chain contains ``Heating!O69 = O61+O65`` (solar + internal gains) whose
  first summand ``O61 = SUM(O54:O59)`` is itself a table.  Reporting both would
  double-count.  A group is dropped when any of its summands is also a group, so
  what survives is the *leaf-most* tables — the ones whose rows are real
  quantities rather than sub-totals.  The discarded roll-ups are not lost: they
  appear in each group's ``path``, with their labels, so the chain from the KPI
  down to the table stays narratable and openable.

* **Groups rank by depth first, magnitude second.**  The decomposition nearest
  the KPI is the one the user asked about; a large aggregation found seven hops
  away inside the climate machinery is not "the main contributor to heating
  demand" however big it is.

* **An empty result names the shape it could not read.**  ``groups: []`` used to
  arrive with an English note asserting the chain "carries no aggregation with two
  or more filled summands".  Measured on the reference workbook that sentence is
  FALSE for the overheating frequency: ``Verification!I40`` reaches
  ``Summer!V159 = SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)``, an aggregation over
  30 cells that this module does not read.  *"There are no contributors"* and
  *"I could not recognise this aggregation"* are opposite statements to an engineer
  deciding whether overheating has drivers worth touching, and one empty list said
  both.  So an empty result now carries :data:`undecomposed` — a machine-readable
  ``reason``, the coordinate and payload of every site that blocked the walk, and
  the shapes this module does read — and its ``message`` is the note, so a caller
  that only forwards ``notes`` still tells the model why.

  The distinction that keeps that field honest is **selection versus
  aggregation**.  ``Verification!I43`` (n50) reaches
  ``Variants!E839 = INDEX(F839:DA839,$E$9+1)``, which picks one variant column out
  of 100.  That range is not a contributor table, and reporting it as an
  aggregation this module failed to read would invent a breakdown for a number the
  user typed once — the same false-dependency class that made materialising
  cell->range membership edges the wrong fix for the graph.  A range read by a
  lookup is recorded, and never promoted to the reason.

The only arithmetic performed here is ``share = value / group total`` — two
numbers that both came out of the graph.  Every figure carries its coordinate,
so it can be opened.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Mapping, Optional

from .resolve_input import (
    _as_call,
    _formula,
    _formula_refs,
    _members,
    _nodes_of,
    _range_ref,
    _ref,
    _split_top,
    _value,
    split_coord,
)

#: Groups returned.  Four covers "losses / ventilation / solar gains" with room
#: to spare on a workbook laid out differently.
MAX_GROUPS = 4
#: Rows per group.  PHPP's transmission table is 12 rows; anything longer is a
#: catalogue, not a contributor list.
MAX_ROWS = 12
#: Driving inputs per row.  A PHPP contributor row is ``area * U * factor *
#: degree-hours`` — exactly four, which is also the four numbers Test 1 was
#: fetching one call at a time.  Five leaves one spare without turning a row into
#: a dump.
MAX_INPUTS = 5
#: Hops from the KPI.  Measured: the heating demand's transmission table sits at
#: depth 5, its solar-gain table at depth 5; 8 leaves margin for a deeper layout.
MAX_DEPTH = 8
#: Hard stop on the walk, so an unfamiliar workbook cannot turn one call into a
#: full-graph traversal.
NODE_CAP = 4000
#: Undecomposable sites named in an empty result.  The same budget ``MAX_GROUPS``
#: gets: enough to show that a chain was blocked in more than one place, short
#: enough that the explanation cannot outweigh the answer.
MAX_BLOCKED = 4
#: Characters of a blocked cell's payload carried into the reason.  The *shape* is
#: the point; a 2,000-character PHPP formula would bury it.
PAYLOAD_CHARS = 200

#: The two shapes :func:`_summands` decomposes, spelled out in the payload so a
#: reader — or a model — can see the boundary rather than infer it from a failure.
RECOGNISED_SHAPES = ("SUM(<range>)", "<cell>+<cell>+… at the top level")

#: Functions whose range argument is a *selection* — one cell picked out of many —
#: and therefore never a contributor table.
#:
#: Measured on this workbook's six KPI chains (``Verification!I36``, ``I37``,
#: ``I39``, ``I40``, ``I43``, ``I55``, walked to ``MAX_DEPTH``), the only functions
#: that ever consume a multi-cell range are ``SUMIF`` 56, ``SUM`` 43, ``INDEX`` 8,
#: ``MATCH`` 4, ``SUMPRODUCT`` 2, ``MAX`` 1.  ``INDEX`` and ``MATCH`` are the two
#: selectors that actually occur; the rest of this set is the same syntactic class
#: — a lookup returns one cell of its range — and is listed so the rule does not
#: have to be rediscovered on a workbook laid out differently.
#:
#: Getting this wrong in the permissive direction is what would make the payload
#: lie.  ``Verification!I43`` (n50) bottoms out at
#: ``Variants!E839 = INDEX(F839:DA839,$E$9+1)``; calling that "an aggregation I
#: could not read" would assert contributors for a single typed input.
SELECTOR_FUNCTIONS = frozenset({
    "INDEX", "MATCH", "XMATCH", "VLOOKUP", "HLOOKUP", "XLOOKUP", "LOOKUP",
    "OFFSET", "CHOOSE", "INDIRECT", "ROW", "ROWS", "COLUMN", "COLUMNS",
})

_EMPTY_ARGS = ('""', "''")


# ── small predicates ──────────────────────────────────────────────────────────

def _numeric(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _populated(v: Any) -> bool:
    return v is not None and v != ""


def _body(formula: Optional[str]) -> str:
    text = (formula or "").strip()
    return text[1:].strip() if text.startswith("=") else text


def _strip_guard(expr: str, rounds: int = 4) -> str:
    """Strip PHPP's display guard down to the payload, in *both* argument orders.

    ``resolve_input._unwrap_blank_guard`` handles ``IF(<cond>,"",<payload>)``.
    The Heating sheet writes the mirror — ``IF(AND(G14<>"",M14<>""),G14*I14*K14*M14,"")``
    — and both shapes are presentation, not transform.  Handled here rather than
    there because a write chain and a value decomposition want different things
    from a guard: that module must not follow the payload of a shape it cannot
    write through, this one only wants the arithmetic.
    """
    for _ in range(rounds):
        call = _as_call(expr)
        if not (call and call[0] == "IF" and len(call[1]) == 3):
            break
        _cond, on_true, on_false = (a.strip() for a in call[1])
        if on_false in _EMPTY_ARGS and on_true not in _EMPTY_ARGS:
            expr = on_true
        elif on_true in _EMPTY_ARGS and on_false not in _EMPTY_ARGS:
            expr = on_false
        else:
            break
    return expr


# ── aggregation detection ─────────────────────────────────────────────────────

def _plus_terms(text: str, sheet: str) -> list[str]:
    """``"O61+O65"`` -> ``["Heating!O61", "Heating!O65"]``; ``[]`` if not a pure chain.

    ``(I45+K45)*M45`` returns ``[]`` — its ``+`` is not top-level, so the cell is a
    product of two sub-totals rather than a table of contributors.
    """
    parts: list[str] = []
    rest = text.strip()
    while True:
        split = _split_top(rest, "+")
        if split is None:
            parts.append(rest)
            break
        rest, right = split
        parts.append(right.strip())
    parts.reverse()
    refs: list[str] = []
    for part in parts:
        ref = _ref(part.strip(), sheet)
        if ref is None:
            return []
        if ref not in refs:
            refs.append(ref)
    return refs if len(refs) >= 2 else []


def _summands(body: str, sheet: str) -> tuple[Optional[str], list[str]]:
    """``(kind, summand coordinates)`` for an aggregation, else ``(None, [])``."""
    call = _as_call(body)
    if call and call[0].upper() == "SUM":
        out: list[str] = []
        for arg in call[1]:
            text = arg.strip()
            rng = _range_ref(text, sheet)
            if rng is not None:
                members, _is_row, _is_col = _members(rng)
                out.extend(m for m in members if m not in out)
                continue
            ref = _ref(text, sheet)
            if ref is not None and ref not in out:
                out.append(ref)
        return ("sum", out) if len(out) >= 2 else (None, [])
    terms = _plus_terms(body, sheet)
    return ("terms", terms) if terms else (None, [])


def _clip(text: Optional[str], limit: int = PAYLOAD_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _range_consumers(body: str, sheet: str) -> list[dict]:
    """Every multi-cell range in ``body``, with the function that directly wraps it.

    The wrapping function is what separates an aggregation from a selection, so it
    is read off the tokenizer's own nesting rather than guessed from the text.
    ``Cooling!AI82 = MATCH(MAX(T84:AE84),T84:AE84,0)`` — a real cell of the
    reference workbook — is why: the *same* range is wrapped by ``MAX`` in one
    argument and by ``MATCH`` in the next, and only the first combines its cells.
    A substring test would have to answer "which one" and could not.

    Single cells are skipped (``_range_ref`` returns ``None`` for them) and so are
    defined names, which carry no bounds to count.  Only what can be seen is
    claimed.
    """
    from openpyxl.formula.tokenizer import Tokenizer

    try:
        items = Tokenizer("=" + body).items
    except Exception:  # noqa: BLE001 — an unparseable formula is simply not read
        return []
    stack: list[Optional[str]] = []
    out: list[dict] = []
    for token in items:
        kind, subtype = token.type, token.subtype
        if kind in ("FUNC", "PAREN", "ARRAY") and subtype == "OPEN":
            stack.append(token.value.rstrip("(").strip().upper()
                         if kind == "FUNC" else None)
        elif kind in ("FUNC", "PAREN", "ARRAY") and subtype == "CLOSE":
            if stack:
                stack.pop()
        elif kind == "OPERAND" and subtype == "RANGE":
            bounds = _range_ref(token.value, sheet)
            if bounds is None:
                continue
            rsheet, row1, row2, col1, col2 = bounds
            _sheet, cells = split_coord(token.value)
            entry = {"function": next((f for f in reversed(stack) if f), None),
                     "range": f"{rsheet}!{cells}",
                     "cells": (row2 - row1 + 1) * (col2 - col1 + 1)}
            if entry not in out:
                out.append(entry)
    return out


def _blockage(coord: str, depth: int, body: str, sheet: str, kind: Optional[str],
              summands: list[str], rows: list[str], numeric: list[str],
              refs: list[str]) -> Optional[dict]:
    """Why this cell yielded no contributor table — or ``None`` when it never could.

    Ordinary arithmetic is not a blockage.  A cell that multiplies two scalars is
    doing what a spreadsheet does, and recording every one of them would bury the
    one site that actually stopped the decomposition.  Three things are recorded:

    ``aggregation_not_populated``
        a shape this module DOES read, whose summands this workbook has not filled
        — the honest *"there is a table and it is empty"*.
    ``unrecognised_aggregation``
        a range combined by something that is not a lookup: a real aggregation,
        unread.  ``Summer!V159`` on the reference file.
    ``range_is_a_selection``
        a range read by ``INDEX``/``MATCH``/a lookup.  Never a contributor table.
        Recorded anyway, so an empty answer can say what the ranges on the chain
        actually *were* rather than implying there were none — and never promoted
        to the payload's ``reason``.
    """
    if kind is not None:
        return {"reason": "aggregation_not_populated", "coordinate": coord,
                "depth": depth, "payload": _clip(body), "kind": kind,
                "summands": len(summands), "populated": len(rows),
                "numeric": len(numeric)}
    # A range cannot be written in A1 notation without a colon, so this skips the
    # tokenizer entirely on the cells that carry no range — which is most of them.
    if not any(":" in ref for ref in refs):
        return None
    consumers = _range_consumers(body, sheet)
    if not consumers:
        return None
    aggregating = [c for c in consumers
                   if (c["function"] or "") not in SELECTOR_FUNCTIONS]
    chosen = aggregating or consumers
    extents: dict[str, int] = {}
    functions: list[str] = []
    for consumer in chosen:
        extents.setdefault(consumer["range"], consumer["cells"])
        if consumer["function"] and consumer["function"] not in functions:
            functions.append(consumer["function"])
    return {"reason": ("unrecognised_aggregation" if aggregating
                       else "range_is_a_selection"),
            "coordinate": coord, "depth": depth, "payload": _clip(body),
            "functions": functions, "ranges": list(extents),
            "cells": sum(extents.values())}


def _divisor(body: str, sheet: str, nodes: Mapping) -> Optional[str]:
    """The denominator of a top-level ``A/B``, when ``B`` is a numeric cell.

    ``Heating!Q78 = O78/O9`` is what turns kWh/a into kWh/(m²a).  Naming ``O9``
    (the treated floor area) is what lets a reader convert a contributor's kWh/a
    into the KPI's own unit without a second call — and, being a coordinate, check
    it.
    """
    split = _split_top(body.strip(), "/")
    if split is None:
        return None
    ref = _ref(split[1].strip(), sheet)
    if ref is None or not _numeric(_value(nodes, ref)):
        return None
    return ref


# ── context / naming ──────────────────────────────────────────────────────────

def _field(knowledge: Any, name: str) -> Any:
    value = getattr(knowledge, name, None)
    if value is None and isinstance(knowledge, Mapping):
        value = knowledge.get(name)
    return value


def _context_of(knowledge: Any) -> tuple[Mapping[str, Mapping[str, Any]], bool]:
    """``({coordinate: {row_label, column_header, unit, label}}, has_units)``.

    ``cell_context`` is the rich surface — the row label, the column header and the
    unit.  It is not always there: ``phpp_graph_store`` persists ``labels`` but not
    ``cell_context``, so a session restored from the cross-turn cache arrives with
    the words and without the units.  Falling back to the flat ``labels`` map keeps
    every row named (which is the thing Test 1 could not do at all) and reports the
    loss through ``has_units`` rather than silently emitting ``unit: null`` as if
    the workbook had no units.
    """
    ctx = _field(knowledge, "cell_context")
    if isinstance(ctx, Mapping) and ctx:
        return ctx, True
    labels = _field(knowledge, "labels")
    if isinstance(labels, Mapping) and labels:
        return {coord: {"label": text} for coord, text in labels.items()}, False
    return {}, False


def _label(ctx: Mapping, coord: str) -> Optional[str]:
    cc = ctx.get(coord) or {}
    return cc.get("row_label") or cc.get("label") or cc.get("column_header")


def _unit(ctx: Mapping, coord: str) -> Optional[str]:
    return (ctx.get(coord) or {}).get("unit")


def _cell_brief(nodes: Mapping, ctx: Mapping, coord: str) -> dict:
    return {"coordinate": coord, "label": _label(ctx, coord),
            "value": _value(nodes, coord), "unit": _unit(ctx, coord)}


def _kpi_binding(kpi: Optional[str]) -> dict:
    """The platform's own KPI binding (coordinate, unit, label) for ``kpi``.

    Read through ``phpp_bridge`` rather than re-declared, so a KPI's coordinate and
    unit cannot drift between this tool's payload and ``check_compliance``'s.
    """
    if not kpi:
        return {}
    try:
        from . import phpp_bridge
        return dict(phpp_bridge.kpi_criteria().get(kpi) or {})
    except Exception:  # noqa: BLE001 — no brain available is not a crash here
        return {}


# ── the walk ──────────────────────────────────────────────────────────────────

def _walk(nodes: Mapping, target: str, *, max_depth: int, node_cap: int
          ) -> tuple[dict[str, dict], Optional[str], int, dict]:
    """Backward walk from ``target``.

    Returns ``(aggregations, normaliser, visited, diagnostics)``.  ``diagnostics``
    is what an EMPTY answer is made of — the sites that stopped the decomposition
    and how many cells the depth ceiling cut off before they were even examined.
    It is collected on the walk because that is the only place the evidence exists:
    by the time ``groups`` is known to be empty, the shapes that emptied it are
    gone.
    """
    queue: deque[tuple[str, int, tuple[str, ...]]] = deque([(target, 0, ())])
    seen = {target}
    groups: dict[str, dict] = {}
    blocked: list[dict] = []
    normalizer: Optional[str] = None
    visited = 0
    depth_cut = 0

    while queue and visited < node_cap:
        coord, depth, path = queue.popleft()
        visited += 1
        formula = _formula(nodes, coord)
        if formula is None:
            continue
        if depth >= max_depth:
            depth_cut += 1
            continue
        sheet, _cell = split_coord(coord)
        body = _strip_guard(_body(formula))
        if normalizer is None:
            normalizer = _divisor(body, sheet, nodes)

        kind, summands = _summands(body, sheet)
        rows = [c for c in summands if _populated(_value(nodes, c))]
        numeric = [c for c in rows if _numeric(_value(nodes, c))]
        if kind is not None and len(rows) >= 2 and numeric:
            groups[coord] = {"kind": kind, "summands": numeric, "depth": depth,
                             "path": path}
            nxt = numeric
        else:
            nxt = _formula_refs(body, sheet)
            blockage = _blockage(coord, depth, body, sheet, kind, summands, rows,
                                 numeric, nxt)
            if blockage is not None:
                blocked.append(blockage)

        for ref in nxt:
            if ref in seen:
                continue
            seen.add(ref)
            queue.append((ref, depth + 1, path + (coord,)))

    return groups, normalizer, visited, {"blocked": blocked,
                                         "depth_cut": depth_cut}


def _group_total(nodes: Mapping, coord: str, summands: list[str]) -> Optional[float]:
    own = _value(nodes, coord)
    if _numeric(own):
        return float(own)
    parts = [float(_value(nodes, c)) for c in summands if _numeric(_value(nodes, c))]
    return sum(parts) if parts else None


def _inputs(nodes: Mapping, ctx: Mapping, coord: str, cap: int) -> list[dict]:
    """The numeric operands behind one contributor — the area, the U-value, the factors.

    These six numbers per element were exactly what cost Test 1 six extra
    ``explain_number`` calls.  ``source`` says whether an operand is itself a typed
    input or is computed further upstream, so the reader knows which ones are worth
    opening next.
    """
    formula = _formula(nodes, coord)
    if not formula:
        return []
    sheet, _cell = split_coord(coord)
    out: list[dict] = []
    for ref in _formula_refs(_strip_guard(_body(formula)), sheet):
        if ref == coord or len(out) >= cap:
            continue
        value = _value(nodes, ref)
        if not _numeric(value):
            continue
        cc = ctx.get(ref) or {}
        out.append({
            "coordinate": ref,
            "value": value,
            "unit": cc.get("unit"),
            "column_header": cc.get("column_header"),
            "label": cc.get("row_label") or cc.get("label"),
            "source": "input" if _formula(nodes, ref) is None else "derived",
        })
    return out


def _contributor(nodes: Mapping, ctx: Mapping, coord: str,
                 total: Optional[float], max_inputs: int) -> dict:
    value = _value(nodes, coord)
    share = None
    if _numeric(value) and _numeric(total) and total:
        share = float(value) / float(total)
    return {
        "coordinate": coord,
        "label": _label(ctx, coord),
        "value": value,
        "unit": _unit(ctx, coord),
        "share": share,
        "formula": _formula(nodes, coord),
        "inputs": _inputs(nodes, ctx, coord, max_inputs),
    }


def _is_series(nodes: Mapping, ctx: Mapping, summands: list[str]) -> bool:
    """True when the summands are one quantity over time, not distinct contributors.

    ``Heating!AG117 = SUM(T117:AE117)`` is the monthly-method heating demand: twelve
    populated summands, every one of them labelled "Heizwärme", differing only by
    column.  It is a real decomposition and it is kept — but it answers "when", not
    "what contributes", so it must never outrank the element table that does.
    Distinct labels are the test; with no ``cell_context`` at all nothing is
    demoted, because then no group has labels and the signal carries no
    information.
    """
    if not ctx:
        return False
    labels = {_label(ctx, c) for c in summands}
    labels.discard(None)
    return len(labels) < 2


def _blocked_brief(nodes: Mapping, ctx: Mapping, entry: dict) -> dict:
    """One blocked site, named the way every other cell in this payload is named."""
    out = {"coordinate": entry["coordinate"],
           "label": _label(ctx, entry["coordinate"]),
           "value": _value(nodes, entry["coordinate"]),
           "depth": entry["depth"],
           "reason": entry["reason"],
           "payload": entry["payload"]}
    for key in ("functions", "ranges", "cells", "kind", "summands", "populated",
                "numeric"):
        if key in entry:
            out[key] = entry[key]
    return out


def _undecomposed(nodes: Mapping, ctx: Mapping, target: str, diagnostics: Mapping,
                  *, visited: int, max_depth: int, node_cap_hit: bool,
                  forced: Optional[tuple[str, str]] = None) -> dict:
    """WHY ``groups`` is empty: a code, a sentence, and the cells responsible.

    ``groups: []`` reads as *"there are no contributors"*.  Measured on the
    reference workbook that is wrong for two of the six KPI bindings, and for
    opposite reasons: ``Verification!I40`` is blocked by an aggregation this module
    cannot read, while ``Verification!I43`` really is a pass-through to one typed
    cell and has no contributors at all.  One empty list said both.

    An unread shape outranks an unfilled table when a chain carries both.  An
    unfilled table is a fact about the workbook and the empty answer is COMPLETE;
    an unread shape means the empty answer is not, and that is the one that changes
    what the reader should believe.
    """
    blocked = list(diagnostics.get("blocked") or [])
    unread = [b for b in blocked if b["reason"] == "unrecognised_aggregation"]
    unfilled = [b for b in blocked if b["reason"] == "aggregation_not_populated"]
    selections = [b for b in blocked if b["reason"] == "range_is_a_selection"]

    prefix = (f"no populated contributor table was reached from {target} "
              f"within {max_depth} hops — ")
    if forced is not None:
        reason, message, shown = forced[0], forced[1], []
    elif unread:
        first = unread[0]
        reason, shown = "unrecognised_aggregation", unread
        message = (f"{prefix}the chain aggregates at {first['coordinate']} over "
                   f"{first['cells']} cells in a shape this decomposition does not "
                   f"read ({_clip(first['payload'], 120)}); it reads "
                   f"{' and '.join(RECOGNISED_SHAPES)}. This is a limit of the "
                   f"decomposition, not a finding that the KPI has no drivers")
    elif unfilled:
        first = unfilled[0]
        reason, shown = "aggregation_not_populated", unfilled
        message = (f"{prefix}the aggregation it reaches is unfilled in this "
                   f"workbook: {first['coordinate']} sums {first['summands']} "
                   f"cells and {first['populated']} of them carry a value")
    elif selections:
        first = selections[0]
        reason, shown = "no_aggregation_in_chain", selections
        message = (f"{prefix}none of the {visited} cells walked combines a range: "
                   f"the range on this chain is read by "
                   f"{'/'.join(first['functions']) or 'a lookup'} at "
                   f"{first['coordinate']}, which selects one cell rather than "
                   f"summing many, so this KPI has no contributor table to show")
    else:
        reason, shown = "no_aggregation_in_chain", []
        message = (f"{prefix}none of the {visited} cells walked carries an "
                   f"aggregation — every cell on this chain is a scalar expression")
    # A reason derived from a search that was cut short is not a conclusion, and
    # must not be readable as one.  Both ceilings say so in the sentence, not only
    # in the numbers beside it.
    depth_cut = int(diagnostics.get("depth_cut") or 0)
    if node_cap_hit:
        message += (f"; the walk also stopped at its node cap after {visited} "
                    f"cells, so this is not a complete search")
    if depth_cut and forced is None:
        message += (f"; {depth_cut} cell(s) were left unexamined at the "
                    f"{max_depth}-hop ceiling, so this is not a complete search")
    return {
        "reason": reason,
        "message": message,
        "recognises": list(RECOGNISED_SHAPES),
        "blocked_at": [_blocked_brief(nodes, ctx, b) for b in shown[:MAX_BLOCKED]],
        "blocked_count": len(shown),
        "searched": {"visited": visited, "max_depth": max_depth,
                     "node_cap_hit": node_cap_hit,
                     "cut_at_max_depth": int(diagnostics.get("depth_cut") or 0)},
    }


def _modal_unit(rows: list[dict]) -> Optional[str]:
    counts: dict[str, int] = {}
    for row in rows:
        unit = row.get("unit")
        if unit:
            counts[unit] = counts.get(unit, 0) + 1
    return max(counts, key=counts.get) if counts else None  # type: ignore[arg-type]


# ── the tool ──────────────────────────────────────────────────────────────────

def kpi_breakdown(graph: Any, *, coordinate: Optional[str] = None,
                  kpi: Optional[str] = None, knowledge: Any = None,
                  max_groups: int = MAX_GROUPS, max_rows: int = MAX_ROWS,
                  max_inputs: int = MAX_INPUTS, max_depth: int = MAX_DEPTH,
                  node_cap: int = NODE_CAP) -> dict:
    """The whole contributor table for one KPI, from the graph, in one call.

    Give it ``coordinate`` (``"Verification!I36"``) or ``kpi``
    (``"specific_heating_demand"``).  Returns::

        {"target":      {coordinate, label, value, unit, formula},
         "normalizer":  {coordinate, label, value, unit} | None,
         "groups": [{coordinate, label, kind, total, unit, depth,
                     path: [{coordinate, label, value, unit}],
                     row_count, shown, truncated, omitted_total,
                     contributors: [{coordinate, label, value, unit, share,
                                     formula, inputs: [...]}]}],
         "evidence": {"lane": "file_graph", "derived": ["share"]},
         "notes": [...], "visited": int,
         "undecomposed": {reason, message, recognises, blocked_at, blocked_count,
                          searched} | absent}

    ``groups: []`` is the honest answer for a workbook whose table is empty (the
    template) or whose KPI is unpopulated — never a fabricated row.  It is not on
    its own an honest answer to *why*, so it never travels alone:
    **``undecomposed`` is present exactly when ``groups`` is empty**, and absent
    whenever there is a breakdown, which is what keeps a populated result
    byte-identical to what it was before the field existed.
    """
    nodes = _nodes_of(graph)
    ctx, has_units = _context_of(knowledge)
    notes: list[str] = []

    binding = _kpi_binding(kpi)
    target = (coordinate or "").strip() or binding.get("coordinate")
    if not target:
        return {"error": ("give a coordinate or a known KPI key"
                          if not kpi else f"unknown KPI key {kpi!r}"),
                "groups": [], "notes": notes}

    target_formula = _formula(nodes, target)
    head = {"coordinate": target,
            "label": _label(ctx, target) or binding.get("label"),
            "value": _value(nodes, target),
            "unit": _unit(ctx, target) or binding.get("unit"),
            "formula": target_formula}
    if not ctx:
        notes.append("no cell_context and no labels on this session — rows carry "
                     "coordinates but no names")
    elif not has_units:
        notes.append("this session carries labels but no cell_context, so rows are "
                     "named and units are absent")
    if target_formula is None:
        message = (f"{target} holds no formula, so it has no contributors to "
                   f"decompose")
        notes.append(message)
        return {"target": head, "normalizer": None, "groups": [],
                "evidence": {"lane": "file_graph", "derived": []},
                "notes": notes, "visited": 0,
                "undecomposed": _undecomposed(
                    nodes, ctx, target, {}, visited=0, max_depth=max_depth,
                    node_cap_hit=False,
                    forced=("target_has_no_formula", message))}

    groups, normalizer, visited, diagnostics = _walk(
        nodes, target, max_depth=max_depth, node_cap=node_cap)
    if visited >= node_cap:
        notes.append(f"walk stopped at the {node_cap}-node cap; deeper "
                     f"aggregations may exist")

    # Drop roll-ups: a group whose own summands include another group would
    # double-count the table below it.
    found = set(groups)
    kept = [c for c, meta in groups.items() if not (set(meta["summands"]) & found)]
    for coord in kept:
        groups[coord]["series"] = _is_series(nodes, ctx, groups[coord]["summands"])
    kept.sort(key=lambda c: (groups[c]["series"], groups[c]["depth"],
                            -abs(_group_total(nodes, c, groups[c]["summands"]) or 0.0)))
    dropped = [c for c in groups if c not in kept]
    ranked = kept                       # every surviving table, before the cap
    kept = kept[:max_groups]

    out_groups: list[dict] = []
    for coord in kept:
        meta = groups[coord]
        total = _group_total(nodes, coord, meta["summands"])
        rows = [_contributor(nodes, ctx, c, total, max_inputs)
                for c in meta["summands"]]
        rows.sort(key=lambda r: abs(r["value"]) if _numeric(r["value"]) else -1.0,
                  reverse=True)
        shown, rest = rows[:max_rows], rows[max_rows:]
        omitted = sum(r["value"] for r in rest if _numeric(r["value"])) or None
        out_groups.append({
            "coordinate": coord,
            "label": _label(ctx, coord),
            "kind": meta["kind"],
            "series": meta.get("series", False),
            "total": total,
            "unit": _unit(ctx, coord) or _modal_unit(shown),
            "depth": meta["depth"],
            "path": [_cell_brief(nodes, ctx, c) for c in meta["path"]],
            "row_count": len(rows),
            "shown": len(shown),
            "truncated": bool(rest),
            "omitted_total": omitted,
            "contributors": shown,
        })

    # An empty list is a claim about the workbook; the reason for it is a claim
    # about this walk, and only the second one can be checked.  The sentence this
    # replaced asserted "the workbook's chain to this KPI carries no aggregation
    # with two or more filled summands" for every empty result — measured false on
    # `Verification!I40`, whose chain aggregates at `Summer!V159`.
    undecomposed = None
    if not out_groups:
        forced = None
        if ranked:                      # only reachable via max_groups=0
            forced = ("groups_capped_out",
                      f"{len(ranked)} contributor table(s) were found and "
                      f"max_groups={max_groups} left room for none of them")
        undecomposed = _undecomposed(nodes, ctx, target, diagnostics,
                                     visited=visited, max_depth=max_depth,
                                     node_cap_hit=visited >= node_cap,
                                     forced=forced)
        notes.append(undecomposed["message"])
    # THE CAP, SAID OUT LOUD WHENEVER IT FIRES — not only when it leaves nothing.
    # `groups_capped_out` above is reachable only via `max_groups=0`, so the
    # ordinary case — six contributor tables found, four shown — said nothing at
    # all, and `group_count` is counted after the cut. A reader (and the model)
    # saw four tables with no way to know there were six. These are the
    # contributor tables a "why is this number so high" answer is built from.
    if len(ranked) > len(kept):
        notes.append(
            f"{len(ranked)} contributor tables were found; the {len(kept)} "
            f"largest are shown (max_groups={max_groups})")
    if dropped:
        notes.append("roll-up aggregations were dropped in favour of the tables "
                     "beneath them: " + ", ".join(sorted(dropped)[:6]))

    result = {
        "target": head,
        "normalizer": (_cell_brief(nodes, ctx, normalizer) if normalizer else None),
        "groups": out_groups,
        "evidence": {"lane": "file_graph", "derived": ["share"],
                     "note": "share = contributor value / group total; both are "
                             "cell values from this workbook's graph"},
        "notes": notes,
        "visited": visited,
    }
    # Appended rather than declared in the literal: a populated result must stay
    # byte-for-byte what it was, key order included.
    if undecomposed is not None:
        result["undecomposed"] = undecomposed
    return result
