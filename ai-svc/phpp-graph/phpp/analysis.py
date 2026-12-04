"""Graph analysis — the "brain answers".

Given a compiled GraphModel, answer the questions the platform exists to answer:

  * what are the minimum required inputs (empty leaf cells feeding the KPIs)?
  * what feeds a given cell (upstream cone), and what does it feed (downstream)?
  * which sheets feed which (sheet-level condensation)?
  * what does changing ONE cell reach, when the cell's edges live on a collapsed
    range node rather than on the cell itself (membership routing, below)?
"""
from __future__ import annotations

import re

from .compact_graph import fields_of, value_reader
from .config import KPI_MAP, Taxonomy
from .graph_engine import GraphModel

#: "this row is not in the model at all", told apart from a row whose field is
#: legitimately ``None``. ``field()`` returns the default only when the row is
#: absent, so a sentinel default is an exact stand-in for ``coord in model.nodes``
#: and costs one identity test instead of a second index lookup.
_ABSENT = object()


def _field_reader(nodes):
    """``(coord, key, default) -> value``, off the columns when there are columns.

    ``NodeStore`` has the fast path; a plain ``dict`` of plain rows (a model mid
    compile, and every hand-built model in the tests) gets a closure with the
    same signature, so the callers below never branch per row.
    """
    fast = getattr(nodes, "field", None)
    if fast is not None:
        return fast

    def read(coord, key, default=None, _nodes=nodes):
        row = _nodes.get(coord)
        return default if row is None else row.get(key, default)

    return read


def kpi_targets() -> list[str]:
    """The KPI target coordinates — *every* ``KPI_MAP`` entry, limit or not.

    ``limit`` is a certification *judgement* flag on the ``KPI_MAP`` row, not a
    membership test: ``primary_energy`` (``Verification!I53``),
    ``energy_reference_area`` (``Verification!I35``) and ``envelope_avg_u``
    (``Areas!P29``) carry ``limit: None`` yet are still real workbook KPI cells
    the forward cone provably reaches, so they must be targets here. Whether a
    hit is judged against a limit stays the caller's decision (``_verdict`` in
    the toolkit); the ``limit`` flag is kept on the row for exactly that.
    """
    return [cfg["coordinate"] for cfg in KPI_MAP.values() if cfg.get("coordinate")]


def reverse_cone(model: GraphModel, seeds: list[str]) -> set[str]:
    """All cells (transitive predecessors) feeding the seed cells."""
    g = model.graph
    cone: set[str] = {s for s in seeds if s in g}
    frontier: list[str] = list(cone)
    while frontier:
        nxt: list[str] = []
        for n in frontier:
            for p in g.predecessors(n):
                if p not in cone:
                    cone.add(p)
                    nxt.append(p)
        frontier = nxt
    return cone


def forward_cone(model: GraphModel, seeds: list[str]) -> set[str]:
    """All cells (transitive successors) downstream of the seed cells."""
    g = model.graph
    cone: set[str] = {s for s in seeds if s in g}
    frontier: list[str] = list(cone)
    while frontier:
        nxt: list[str] = []
        for n in frontier:
            for s in g.successors(n):
                if s not in cone:
                    cone.add(s)
                    nxt.append(s)
        frontier = nxt
    return cone


def _cone_ordered(model: GraphModel, seeds: list[str], *, reverse: bool) -> list[str]:
    """The plain cone as an ORDERED list: BFS distance, then name within a band.

    Same membership as :func:`reverse_cone` / :func:`forward_cone` — asserted by
    ``test_membership_determinism`` — but the order is a property of the graph and
    the seeds, not of ``PYTHONHASHSEED``.

    **Why this exists.** ``reverse_cone`` returns a *set*, and both membership
    walks used to seed their state dict straight out of it::

        state = {n: (0, ()) for n in exact}
        level = list(state)          # <- set iteration order over strings

    A set of strings iterates in an order that Python's per-process hash seed
    decides, and that order is what the walk consumes the ``max_ranges`` budget
    in. So when the cap bit, *which* collapsed tables had been opened before it
    bit was decided by the hash seed. Measured on the reference workbook
    (589,838 nodes), ``reverse_cone_membership(["Verification!I36"],
    max_ranges=4000)`` in three fresh processes returned three different cones —
    shas ``0a6e5713…``, ``f9b7309d…``, ``6124840…`` — with 78, 73 and 73 ranges
    opened and 2, 0 and 1 catalogues reported. Pinning ``PYTHONHASHSEED=0`` made
    all three agree, which is the proof of cause, not a fix: production sets no
    hash seed. One question, three answers to "where does this number come from",
    on a platform whose rule is that numbers come from the engine.

    **Why distance-then-name and not just ``sorted()``.** Either is deterministic;
    only one is defensible as a truncation policy. When the budget buys part of
    the cone it should buy the part NEAREST the KPI, not the part whose sheet name
    sorts first. Sorting each BFS band by name settles ties without disturbing
    that, and makes the guarantee local to this function rather than inherited
    from an unstated ordering property of whichever graph backend is loaded.

    **What the ordering costs, measured** (2026-08-30, reference cache, 2 fresh
    processes each, median of 5 warm calls): the reverse walk's cold call is
    5.92-5.96 s before and 5.97-5.98 s after — inside the noise — and the WARM
    call, which is the one production repeats, goes 0.482-0.489 s -> 0.521-0.523 s
    (+7%). The forward walk's warm call goes 0.149-0.150 s -> 0.161-0.163 s (+9%).
    Roughly 35 ms of sorting per warm reverse walk, against a tool budget
    advertised in tens of seconds. Recorded so the next reader does not have to
    re-measure it to know whether it was considered.
    """
    g = model.graph
    step = g.predecessors if reverse else g.successors
    seen: set[str] = {s for s in seeds if s in g}
    frontier: list[str] = sorted(seen)
    order: list[str] = list(frontier)
    while frontier:
        band: set[str] = set()
        for n in frontier:
            for nb in step(n):
                if nb not in seen:
                    seen.add(nb)
                    band.add(nb)
        frontier = sorted(band)
        order.extend(frontier)
    return order


# ---------------------------------------------------------------------------
# Membership routing: reachability through collapsed range nodes
# ---------------------------------------------------------------------------
#
# THE PROBLEM.  `formula_parse.RANGE_CAP` (40) means any formula reference wider
# than 40 cells is recorded as a single synthetic *range node* ("Sheet!A1:Z99")
# instead of one edge per member cell.  That keeps the DAG tractable — the
# Margerita workbook has 16,579 range nodes standing in for ~7.0 M cell-slots —
# but it severs the individual cell from its own consumers.  In that workbook
# 190,282 of 589,670 nodes end up with in_degree 0 AND out_degree 0, including
# the cells a user actually edits: `Variants!G839` (n50), `Variants!G604`
# (glazing choice), `Variants!G1017` (heat-pump selection).  A forward cone from
# any of them is a single node, so `trace_impact` reports "affects nothing".
#
# THE ROUTING RULE.  If a formula reads range R and cell c lies inside R, then c
# genuinely feeds that formula: membership is a SOUND over-approximation of
# reachability.  It is weaker than a formula edge only in precision — for
# SUM(R) every member moves the result, for INDEX(R, k) only the selected one
# does — so every result that used a hop is labelled `precision: "table"` and
# carries the ordered chain of ranges it routed through (`reached_via`).  No
# edge is added to the graph: the hop is taken during traversal, so the compiled
# DAG's edge count is unchanged (measured: 1,384,118 before and after).
#
# THE SCOPE, AND WHY IT STOPS WHERE IT DOES.  Only *1-D aligned* ranges are
# hopped through as membership:
#   * row mirrors   (r1 == r2) — the Variants variant sweep "F{r}:DA{r}", read
#                   by "=INDEX(F{r}:DA{r}, $E$9+1)" on the same row;
#   * column blocks (c1 == c2) — table-column aggregates such as
#                   "Windows!AW23:AW175" or "Areas!AU35:AU141", which sit in the
#                   KPI reverse cone and are how a per-row quantity is summed.
# 2-D blocks (both spans > 1) are the string-keyed lookup tables — the
# "U-values!L8:R1265", "Components!…", "Variants!B370:DA421" family reached by
# INDEX/MATCH on a designation string.  Routing *membership* through them would
# manufacture a path the workbook does not have, so they are never membership-
# hopped.  They are instead repaired by the value-mediated join in this module
# (``resolve_index_lookup`` / ``joined_consumers`` / ``forward_cone_membership``),
# which resolves the INDEX/MATCH at current values, requires EXACTLY one
# designation hit, value-verifies the selected cell, and emits a
# ``precision: "joined"`` hop stamped with ``resolved_under`` — a changed
# designation invalidates it on the next walk rather than persisting a stale
# edge.  The one range that must stay negative is the designation labels
# themselves (``Areas!AA41:AA141``): a label *selects* the U-value, it does not
# carry it, so no value-verified route exists and expansion is refused.

_RANGE_ID = re.compile(r"^(.+)!([A-Z]{1,3})([0-9]+):([A-Z]{1,3})([0-9]+)$")
_CELL_ID = re.compile(r"^(.+)!([A-Z]{1,3})([0-9]+)$")

#: The variant selector cells.  Every Variants row mirror is read as
#: ``INDEX(F{r}:DA{r}, $E$9+1)`` and ``E9`` is parsed out of ``E8``, so a hop
#: through a Variants range is only valid while these hold what they held when
#: it was resolved (mirrors ``tool_schemas.CELL_FIELDS['resolved_under']``).
VARIANT_SELECTORS: tuple[str, ...] = ("Variants!E8", "Variants!E9")

#: Default membership-hop budget.  The deepest chain proven in PHPP v10.6 is
#: three: variant row mirror -> variant column block -> table column aggregate
#: (``Variants!G604`` -> ``Variants!F604:DA604`` -> ``Variants!E603:E835`` ->
#: ``Windows!AW23:AW175`` -> ``Verification!I36``).  Each hop weakens the claim,
#: so the budget is exposed and reported rather than hidden.
MEMBERSHIP_MAX_HOPS = 3

#: Safety valve so a pathological workbook degrades instead of exploding.
#:
#: **The name undercounts what it caps.** Both walks spend this one budget in two
#: different currencies: the forward walk's *membership* hop counts RANGE NODES
#: (``len(ranges_used) >= max_ranges``), while its 2-D expansion and the whole of
#: the reverse walk count MEMBER CELLS (``members_added >= max_ranges``). The
#: return value now names which of the two bit — ``truncation["reason"]`` is
#: ``"max_ranges"`` or ``"max_members"`` — because a bare ``truncated: True`` does
#: not tell a caller what it would have to raise.
#:
#: **This default truncates the reverse walk on the reference workbook, and
#: production does not take it.** ``app/phpp_bridge.membership_reverse_cone``
#: passes ``max_ranges=MEMBERSHIP_REVERSE_MAX_MEMBERS`` (200,000); at 4,000 the
#: heating cone stops at 14,849 nodes — 41 tables opened of 191, 150 never looked
#: at — with ``U-values!R55``, the wall U-value, absent, which is the one cell the
#: reverse walk exists to reach (measured 2026-08-30 on the 589,838-node
#: reference cache; the same call before this fix returned 14,853 / 14,853 /
#: 14,853 nodes under three DIFFERENT shas). That override is load-bearing,
#: it lives in another package, and nothing here used to say so; anything calling
#: this module directly — a test, a script, a future tool — gets the truncated
#: answer. It is left at 4,000 deliberately: raising it would hide the truncation
#: at THIS workbook's size and hand it to a bigger one.
#:
#: Truncation is a deterministic PREFIX, not an arbitrary sample — see the
#: ordering note on :func:`_cone_ordered`.
MEMBERSHIP_MAX_RANGES = 4000
#: Members above which a collapsed range is a reference CATALOGUE rather than an
#: input table, and is reported instead of opened. Measured on the reference
#: workbook: the heating KPI's reverse cone holds 191 range nodes covering
#: 177,818 member cells, of which Components!MJ13:OL512 alone is 27,500 — the
#: certified-component list. Opening everything gave a cone of 489,013 nodes,
#: 83% of the whole graph, which tells an agent that almost everything affects
#: heating demand. That is less intelligence, not more.
MEMBERSHIP_MAX_MEMBERS_PER_RANGE = 600

#: How many range names a ``truncation`` report lists. The COUNT beside it
#: (``ranges_unvisited_count``) is always exact, so the sample can be audited
#: rather than believed — the same shape ``/ops/turns`` uses for
#: ``citation_value_mismatch_details``. A truncation report that itself
#: truncates without saying so would be the very bug this record exists to end.
_TRUNCATION_SAMPLE = 20


def _col_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _col_letters(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        out = chr(ord("A") + r) + out
    return out


# ---------------------------------------------------------------------------
# Value-mediated joins: resolving INDEX/MATCH over 2-D lookup tables
# ---------------------------------------------------------------------------
#
# PHPP joins assemblies to the envelope through string-keyed ``INDEX``/``MATCH``
# on a designation string::
#
#     Areas!AC41 = INDEX(Components!$G$13:$CJ$512, IW41, (IX41-1)*4+2+3)
#                  where IW41 = MATCH(GW41, Components!$G$13:$G$512, 0)
#                  and   GW41 = '01ud'
#
# The parser folds ``Components!$G$13:$CJ$512`` into one range node and can never
# turn the string lookup into an edge, so a U-value published into the table
# (``Components!K13 = IF(ISNUMBER('U-values'!R25),...)``) reaches a dead end
# instead of the ``Areas`` row that consumes it.  This section resolves the
# INDEX/MATCH *at the current cached values* and — only when the designation
# matches EXACTLY one row AND the selected cell's cached value reproduces the
# consumer's — returns a ``precision:"joined"`` hop.  Ambiguity (0 or >1 hits)
# is a refusal, never a guess, and every joined edge is stamped with the
# designation and selector cells it was resolved under so a changed designation
# invalidates it on the next walk rather than persisting a stale edge.

_CALL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)\s*\((.*)\)$", re.S)
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)")
_STR_LIT_RE = re.compile(r'^"(?:[^"]|"")*"$')
_FULL_CELL_RE = re.compile(r"[A-Z]{1,3}\d+")
_VALUE_TOL = 1e-9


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


def _as_call(expr: str):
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
            if ch == '"' and not (i + 1 < len(inner) and inner[i + 1] == '"'):
                quoted = False
            continue
        if ch == '"':
            quoted = True
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth < 0:
                return None
    if depth != 0:
        return None
    return m.group(1).upper(), _split_args(inner)


def _unwrap_guards(expr: str, rounds: int = 8) -> str:
    """Strip PHPP display guards down to the payload.

    ``IF(<cond>,"",payload)``, ``IF(<cond>,"-",payload)`` and ``IFERROR(payload,…)``
    are presentation, not a transform — the payload is what carries the value.
    """
    for _ in range(rounds):
        call = _as_call(expr)
        if not call:
            break
        name, args = call
        if name == "IFERROR" and len(args) == 2:
            expr = args[0].strip()
            continue
        if name == "IF" and len(args) == 3:
            if _STR_LIT_RE.match(args[1].strip()):
                expr = args[2].strip()      # IF(<cond>,"",payload)
                continue
            if _STR_LIT_RE.match(args[2].strip()):
                expr = args[1].strip()      # IF(<cond>,payload,"")
                continue
        break
    return expr


def _split_ref(expr: str, sheet: str) -> tuple[str, str]:
    """``"'Components'!$G$13"`` -> ``("Components", "G13")``; ``"IW41"`` -> ``(sheet, "IW41")``."""
    text = (expr or "").strip().replace("$", "")
    if "!" in text:
        s, _, cell = text.rpartition("!")
        s = s.strip().strip("'")
    else:
        s, cell = sheet, text
    return s, cell.strip()


def _parse_cell(expr: str, sheet: str) -> str | None:
    """``"$IW$41"`` in ``Areas`` -> ``"Areas!IW41"``; ``None`` if not a cell ref."""
    s, cell = _split_ref(expr, sheet)
    if _FULL_CELL_RE.fullmatch(cell):
        return f"{s}!{cell}"
    return None


def _parse_range(expr: str, sheet: str):
    """``"Components!$G$13:$CJ$512"`` -> ``(sheet, r1, r2, c1, c2)``; ``None`` otherwise."""
    s, cell = _split_ref(expr, sheet)
    m = re.fullmatch(r"([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)", cell)
    if not m:
        return None
    c1, r1 = _col_index(m.group(1)), int(m.group(2))
    c2, r2 = _col_index(m.group(3)), int(m.group(4))
    return (s, min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2))


def _top_op(text: str, ops: str) -> int | None:
    """Index of the rightmost top-level ``+``/``-``/``*``/``/`` (left-assoc), or None."""
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
        elif ch in ops and depth == 0:
            if ch in "+-" and (i == 0 or text[i - 1] in "+-*/(<>=&,"):
                continue  # a sign, not an operator
            return i
    return None


def _closes_at(text: str, i: int) -> int:
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _eval_arith(expr: str, sheet: str, nodes: dict, selectors: dict, depth: int = 0):
    """Evaluate a static arithmetic selector from cached values: literals, cell
    refs, ``+ - * /`` and parentheses.  A function call (MATCH/INDEX/…) is a
    refusal — it is not a statically resolvable selector."""
    if depth > 24:
        return None
    text = (expr or "").strip()
    if text == "":
        return None
    if _NUM_RE.fullmatch(text):
        return float(text)
    ref = _parse_cell(text, sheet)
    if ref is not None:
        v = value_reader(nodes)(ref)
        selectors[ref] = v
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        return float(v)
    if text[0] == "(" and _closes_at(text, 0) == len(text) - 1:
        return _eval_arith(text[1:-1].strip(), sheet, nodes, selectors, depth + 1)
    for ops in ("+-", "*/"):
        idx = _top_op(text, ops)
        if idx is not None:
            left = _eval_arith(text[:idx], sheet, nodes, selectors, depth + 1)
            right = _eval_arith(text[idx + 1:], sheet, nodes, selectors, depth + 1)
            if left is None or right is None:
                return None
            op = text[idx]
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if right == 0:
                return None
            return left / right
    return None


def _eval_key(expr: str, sheet: str, nodes: dict, selectors: dict):
    """Evaluate a MATCH lookup key: a quoted literal or a cell ref (string or number)."""
    text = (expr or "").strip()
    m = _STR_LIT_RE.match(text)
    if m:
        return m.group(1).replace('""', '"')
    if _NUM_RE.fullmatch(text):
        return float(text)
    ref = _parse_cell(text, sheet)
    if ref is None:
        return None
    v = value_reader(nodes)(ref)
    selectors[ref] = v
    return v


def _key_equal(a, b) -> bool:
    """Excel exact-match semantics: case-insensitive text, numeric otherwise."""
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().casefold() == b.strip().casefold()
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return _reproduces(a, b)
    return a == b


def _reproduces(candidate, target) -> bool:
    """Does ``candidate`` reproduce ``target``'s cached value?  Both-empty counts."""
    if candidate is None or candidate == "":
        return target is None or target == ""
    if isinstance(candidate, bool) or isinstance(target, bool):
        return candidate == target
    if isinstance(candidate, (int, float)) and isinstance(target, (int, float)):
        scale = max(1.0, abs(float(candidate)), abs(float(target)))
        return abs(float(candidate) - float(target)) <= _VALUE_TOL * scale
    return candidate == target


def _resolve_designation(nodes: dict, sheet: str, row_sel: str,
                         selectors: dict):
    """The designation string behind a MATCH-based row selector, if exactly one.

    ``row_sel`` is usually a cell ref (``"IW41"``) whose formula is
    ``MATCH(key, col, 0)``.  Returns ``(designation, key, lookup_col)`` with a
    unique-hit guarantee, or ``(None, None, None)`` on ambiguity / absence / a
    non-MATCH selector.
    """
    ref = _parse_cell(row_sel, sheet)
    if ref is None:
        return None, None, None
    mf = _field_reader(nodes)(ref, "formula")
    if not isinstance(mf, str) or not mf.startswith("="):
        return None, None, None
    call = _as_call(_unwrap_guards(mf[1:].strip()))
    if not call or call[0] != "MATCH" or len(call[1]) < 2:
        return None, None, None
    args = call[1]
    if len(args) >= 3 and args[2].strip().upper() not in ("0", "FALSE", "FALSE()"):
        return None, None, None  # approximate match is not a static row
    key = _eval_key(args[0], sheet, nodes, selectors)
    if key is None or key == "":
        return None, None, None
    col = _parse_range(args[1], sheet)
    if col is None or col[3] != col[4]:
        return None, None, None  # not a single lookup column
    c_sheet, cr1, cr2, cc, _ = col
    letter = _col_letters(cc)
    # The lookup column is scanned cell by cell — up to (cr2 - cr1 + 1) reads per
    # MATCH, and ``joined_consumers`` resolves ~17,000 of them per cold call — so
    # the reader is hoisted and reads the value column, never a row.
    read_value = value_reader(nodes)
    hits = [r for r in range(cr1, cr2 + 1)
            if _key_equal(read_value(f"{c_sheet}!{letter}{r}"), key)]
    if len(hits) != 1:
        return None, key, args[1]  # ambiguous or absent — refuse
    return key, key, args[1]


def resolve_index_lookup(model: GraphModel, coord: str) -> dict | None:
    """Resolve a ``INDEX(table, row_sel[, col_sel])`` formula to the cell it reads.

    Returns ``{target, table, designation, key, selectors}`` only when the row/col
    selectors evaluate from cached values, the designation matches exactly one row,
    and the selected cell's cached value reproduces ``coord``'s — a joined edge the
    walk may take.  ``None`` is a refusal (ambiguous, absent, or unverifiable).
    """
    nodes = fields_of(model.nodes)
    node = nodes.get(coord)
    if not node:
        return None
    formula = node.get("formula")
    if not isinstance(formula, str) or not formula.startswith("="):
        return None
    body = _unwrap_guards(formula[1:].strip())
    call = _as_call(body)
    if not call or call[0] != "INDEX":
        return None
    args = call[1]
    if len(args) not in (2, 3):
        return None
    sheet, _ = _split_ref(coord, "")
    table = _parse_range(args[0], sheet)
    if table is None:
        return None
    t_sheet, r1, r2, c1, c2 = table
    selectors: dict[str, object] = {}
    if len(args) == 3:
        row_sel = _eval_arith(args[1], sheet, nodes, selectors)
        col_sel = _eval_arith(args[2], sheet, nodes, selectors)
        if row_sel is None or col_sel is None:
            return None
        if row_sel != int(row_sel) or col_sel != int(col_sel):
            return None
        row_off, col_off = int(row_sel), int(col_sel)
        if not (1 <= row_off <= r2 - r1 + 1) or not (1 <= col_off <= c2 - c1 + 1):
            return None
        target_row, target_col = r1 + row_off - 1, c1 + col_off - 1
    else:
        sel = _eval_arith(args[1], sheet, nodes, selectors)
        if sel is None or sel != int(sel):
            return None
        off = int(sel)
        if r1 == r2:
            target_row, target_col = r1, c1 + off - 1
        elif c1 == c2:
            target_row, target_col = r1 + off - 1, c1
        else:
            return None  # a 2-D block with a single selector is ambiguous
        if not (r1 <= target_row <= r2) or not (c1 <= target_col <= c2):
            return None
    target = f"{t_sheet}!{_col_letters(target_col)}{target_row}"
    if not _reproduces(value_reader(nodes)(target), node.get("value")):
        return None  # value-verification failed — never emit an unverified join
    designation, key, _lookup = _resolve_designation(nodes, sheet, args[1], selectors) \
        if len(args) == 3 else (None, None, None)
    if len(args) == 3 and _lookup is not None and designation is None:
        return None  # an ambiguous/absent designation — refuse, never guess
    return {
        "target": target,
        "table": args[0],
        "designation": designation,
        "key": key,
        "selectors": selectors,
    }


def joined_consumers(model: GraphModel) -> dict[str, list[tuple[str, dict]]]:
    """Memoized ``{table_cell -> [(consumer, resolved_under), ...]}`` join index.

    Built by scanning the successors of every 2-D range node and resolving the
    ``INDEX`` formulas among them.  The result is a traversal-time index — nothing
    is added to the compiled DAG (its edge count is untouched).
    """
    cached = getattr(model, "_joined_consumers", None)
    if cached is not None and cached.get("_nodes") == model.graph.number_of_nodes():
        return cached["map"]

    g = model.graph
    out: dict[str, list[tuple[str, dict]]] = {}
    consumers_2d: set[str] = set()
    resolved = 0
    for node in g.nodes:
        if ":" not in node:
            continue
        m = _RANGE_ID.match(node)
        if m is None:
            continue
        s, c1, r1, c2, r2 = m.group(1), m.group(2), int(m.group(3)), m.group(4), int(m.group(5))
        if r1 == r2 or _col_index(c1) == _col_index(c2):
            continue  # 1-D ranges are the membership hop's territory, not the join's
        consumers_2d.update(g.successors(node))
        for succ in g.successors(node):
            res = resolve_index_lookup(model, succ)
            if res is None or res.get("target") is None:
                continue
            # the resolved table must be this range node (a successor may read
            # several ranges; only the INDEX over *this* table is this join).
            tbl = _parse_range(res["table"], succ.rpartition("!")[0])
            if tbl is None or tbl != (s, r1, r2, _col_index(c1), _col_index(c2)):
                continue
            resolved += 1
            out.setdefault(res["target"], []).append((
                succ,
                {
                    "designation": res.get("designation"),
                    "key": res.get("key"),
                    "selectors": res.get("selectors"),
                },
            ))
    # ── evaluator pass ────────────────────────────────────────────────────────
    # The pattern-matcher above resolves 304 of 17,211 consumers (1.8%). Evaluating
    # the whole formula against cached values and verifying the RESULT reproduces
    # the cell's own value lifts that to 16,705 (97.1%) and yields 5,273 hops from
    # 2,930 sources — including VLOOKUP/HLOOKUP, which the matcher never attempted.
    # Strictly additive: every pair the matcher found is kept, and its entries win
    # on conflict because a shape match carries the designation/selector detail.
    evaluated = 0
    try:
        from . import formula_eval as _fe
    except Exception:  # noqa: BLE001 — the matcher alone is a degraded, working answer
        _fe = None
    if _fe is not None:
        named = getattr(model, "named_ranges", None) or {}
        # The evaluator reads ``(nodes.get(coord) or {}).get("value"/"formula")``
        # and nothing else off a row — 7.4 M times for this pass on the real
        # workbook. Handing it the field view instead of the store is worth ~4 s
        # of the cold call, because the row it never keeps is never built.
        #
        # WHAT IS STILL PAID, and why it is not paid here. A cold call is 6.74 s
        # on this machine (real EN V10.6 cache, seeds U-values!R55 +
        # Ventilation!M23, 3 fresh processes, median), and the profile puts the
        # remainder in ``formula_eval``, not in this file: ``colL`` (7.46 M calls,
        # 5.75 s of 26.4 s under cProfile) rebuilds a column letter from an int
        # every time, and ``Ctx.cellval`` still spells its read as
        # ``(s.nodes.get(coord) or {}).get("value")``, which forces one
        # ``FieldRow`` per read. Measured in a scratch copy, same result every
        # time (sha256/16 ``be46c704df1b5f6d``): memoising ``colL`` takes it to
        # 5.54 s, pointing ``cellval`` at ``NodeStore.value_at`` takes it to
        # 6.07 s, both together to 4.85 s — and RSS does not move. Both edits are
        # in ``formula_eval.py``, which this unit does not write; the accessor
        # half (``value_at``) is in place and waiting for them.
        fields = fields_of(model.nodes) or {}
        seen_pairs = {(c, t) for t, v in out.items() for c, _ in v}
        for succ in sorted(consumers_2d):
            try:
                res = _fe.evaluate_cell(succ, fields, named)
            except Exception:  # noqa: BLE001 — one bad formula must not stop the pass
                continue
            if not res or res.get("status") != "verified":
                continue
            evaluated += 1
            for hop in (getattr(res.get("ctx"), "hops", None) or []):
                target = hop.get("target")
                if not target or (target, succ) in seen_pairs:
                    continue
                seen_pairs.add((target, succ))
                # Two tiers, because they are not equally strong. A hop whose value
                # is distinctive was pinned by reproducing a specific number; one
                # landing on 0/blank reproduces just as well from a different row,
                # so it is a weaker claim and must not be dressed as the same thing.
                value = hop.get("value")
                weak = value is None or value == "" or value == 0
                out.setdefault(target, []).append((
                    succ,
                    {
                        "designation": None,
                        "key": hop.get("key"),
                        "selectors": None,
                        "via": hop.get("kind"),
                        "verified_by": "value_reproduction",
                        "strength": "weak" if weak else "distinctive",
                        # The row this hop landed on is pinned only if the key was
                        # unique. A repeated key means MATCH/VLOOKUP took the first
                        # of several rows that reproduce the value equally well.
                        "ambiguous_key": bool(hop.get("ambiguous_key")),
                    },
                ))

    cache = {"map": out, "resolved": resolved, "evaluated": evaluated,
             "_nodes": g.number_of_nodes()}
    try:
        model._joined_consumers = cache  # not serialized by to_payload()
    except Exception:  # pragma: no cover - exotic model objects
        pass
    return out


def membership_index(model: GraphModel) -> dict:
    """Build (and memoize on the model) the cell -> containing-range index.

    Two membership buckets, both keyed so a lookup is a dict hit plus a short scan:
      ``row``  ``(sheet, row) -> [(col_lo, col_hi, range_node), ...]``
      ``col``  ``(sheet, col) -> [(row_lo, row_hi, range_node), ...]``

    Only 1-D aligned ranges go in the membership buckets (see the module note
    above).  2-D lookup tables are recorded separately in ``2d`` (a flat list of
    ``(sheet, r1, r2, c1, c2, range_node)``) so ``membership_ranges`` can hand
    them to the value-mediated join instead of membership-hopping them.  Building
    it is a single pass over the range nodes — 0.3 s for the 16,579 in Margerita
    — and it is cached on the model, which is immutable after ``compile_workbook``.

    The cache guard is the NODE count, deliberately: ``number_of_nodes`` is
    ``len(_node)``, but ``number_of_edges`` SUMS every out-degree, which at 1.38 M
    edges costs ~0.3 s.  Paying that once per membership lookup was the difference
    between a 0.1 s traversal and one that never finished.
    """
    cached = getattr(model, "_membership_index", None)
    if cached is not None and cached.get("_nodes") == model.graph.number_of_nodes():
        return cached

    by_row: dict[tuple[str, int], list[tuple[int, int, str]]] = {}
    by_col: dict[tuple[str, int], list[tuple[int, int, str]]] = {}
    by_2d: list[tuple[str, int, int, int, int, str]] = []
    skipped_2d = 0
    for node in model.graph.nodes:
        if ":" not in node:
            continue
        m = _RANGE_ID.match(node)
        if m is None:
            continue  # whole-column node ("Sheet!A:A") — no member coordinates
        sheet, c1, r1, c2, r2 = m.group(1), m.group(2), int(m.group(3)), m.group(4), int(m.group(5))
        lo, hi = _col_index(c1), _col_index(c2)
        if lo > hi:
            lo, hi = hi, lo
        if r1 > r2:
            r1, r2 = r2, r1
        if r1 == r2 and lo != hi:
            by_row.setdefault((sheet, r1), []).append((lo, hi, node))
        elif lo == hi and r1 != r2:
            by_col.setdefault((sheet, lo), []).append((r1, r2, node))
        else:
            skipped_2d += 1  # a lookup table — recorded, but hopped only via the join
            by_2d.append((sheet, r1, r2, lo, hi, node))

    index = {
        "row": by_row,
        "col": by_col,
        "2d": by_2d,
        "indexed": sum(len(v) for v in by_row.values()) + sum(len(v) for v in by_col.values()),
        "skipped_2d": skipped_2d,
        "_nodes": model.graph.number_of_nodes(),
    }
    try:
        model._membership_index = index  # not serialized by to_payload()
    except Exception:  # pragma: no cover - exotic model objects
        pass
    return index


def membership_ranges(model: GraphModel, coord: str) -> list[str]:
    """The collapsed range nodes ``coord`` is a member of (1-D and 2-D, possibly empty).

    Works for a coordinate that is not a graph node at all: an empty cell inside
    a collapsed range (``Variants!G1017``) is still a member of it, which is the
    whole point — that is a cell a user can type into.  1-D ranges are the
    membership hop's territory; 2-D lookup tables are returned so the caller can
    route a table seed through the value-mediated join instead of staying silent.
    """
    m = _CELL_ID.match(coord)
    if m is None:
        return []
    index = membership_index(model)
    sheet, col, row = m.group(1), _col_index(m.group(2)), int(m.group(3))
    out: list[str] = []
    for lo, hi, node in index["row"].get((sheet, row), ()):
        if lo <= col <= hi:
            out.append(node)
    for lo, hi, node in index["col"].get((sheet, col), ()):
        if lo <= row <= hi:
            out.append(node)
    for s, r1, r2, c1, c2, node in index["2d"]:
        if s == sheet and r1 <= row <= r2 and c1 <= col <= c2:
            out.append(node)
    return out


def variant_selection(model: GraphModel) -> dict:
    """``{"Variants!E8": value, "Variants!E9": value}`` for the cells that exist.

    This is the state a Variants membership hop was resolved under; a target is
    only valid while it holds.
    """
    out: dict[str, object] = {}
    read_value = value_reader(model.nodes)
    for coord in VARIANT_SELECTORS:
        if coord in model.nodes:
            out[coord] = read_value(coord)
    return out


def _range_members_with_edges(g, sheet: str, r1: int, r2: int, c1: int, c2: int) -> list[str]:
    """Member cells of a 2-D range that have outgoing formula edges.

    Only these are worth expanding to: a member with no out-edge feeds nothing.
    """
    out: list[str] = []
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            coord = f"{sheet}!{_col_letters(c)}{r}"
            if g.has_node(coord) and g.out_degree(coord) > 0:
                out.append(coord)
    return out


def forward_cone_membership(
    model: GraphModel,
    seeds: list[str],
    max_hops: int = MEMBERSHIP_MAX_HOPS,
    max_ranges: int = MEMBERSHIP_MAX_RANGES,
) -> dict:
    """Forward reachability that may route through collapsed range nodes and
    value-mediated joins.

    Three mediations beyond a pure formula edge are taken during traversal (none
    materialised into the DAG):

      ``table``  a cell inside a collapsed 1-D range inherits the range's edges
                 (the U3a membership hop — a sound over-approximation).
      ``joined`` a cell inside a 2-D lookup table is the value-verified target of
                 some ``INDEX``/``MATCH``, so it feeds that consumer (this unit).
      ``expand`` a 2-D range node seed is expanded to its member cells that have
                 outgoing edges (so seeding the U-values block reaches the U-values).

    Returns::

        {
          "cone":        set[str],          # everything reached
          "exact":       set[str],          # reachable by formula edges alone
          "joined":      set[str],          # nodes reached through a value-verified join
          "reached_via": {coord: (marker, ...)},   # non-exact nodes only
          "join_under":  {coord: {designation, key, selectors}},  # joined nodes only
          "hops":        {coord: int},      # total mediations (table + joined + expand)
          "ranges_used": [range_node, ...], # in the order they were consumed
          "variant_dependent": bool,
          "resolved_under": {"Variants!E8": ..., "Variants!E9": ...},
          "max_hops": int, "truncated": bool,
          "truncation": None | {...},     # what the cap cost, when it bit
        }

    A ``reached_via`` marker is a range node for a membership/expand hop and
    ``"Components!K17→Areas!AC106"`` for a joined hop.  Exactness is never
    downgraded: the pure formula cone is computed first, so a node reachable by
    real edges stays ``exact`` even when a shorter mediated path also exists.

    Deterministic at any cap, and loud when the cap bites — both for the same
    reasons as :func:`reverse_cone_membership`, whose docstring carries the
    measurement. The level order comes from :func:`_cone_ordered` instead of from
    a set, and ``truncation`` names which budget ran out. This walk spends
    ``max_ranges`` in BOTH currencies — ``"max_ranges"`` when the membership hop
    runs out of range NODES, ``"max_members"`` when a 2-D expansion runs out of
    member CELLS — which is exactly why a bare ``truncated: True`` was not enough
    to act on.
    """
    g = model.graph
    seeds = list(dict.fromkeys(seeds))  # de-dup, preserve order

    index = membership_index(model)
    by_row, by_col = index["row"], index["col"]
    joins = joined_consumers(model)

    def _ranges_of(coord: str) -> list[str]:
        m = _CELL_ID.match(coord)
        if m is None:
            return []
        sheet, col, row = m.group(1), _col_index(m.group(2)), int(m.group(3))
        out = [n for lo, hi, n in by_row.get((sheet, row), ()) if lo <= col <= hi]
        out += [n for lo, hi, n in by_col.get((sheet, col), ()) if lo <= row <= hi]
        # Sorted so the membership hop's range order — and therefore which ranges
        # the ``max_ranges`` budget buys — is fixed by name, not by the order the
        # membership index happened to be built in.
        return sorted(out)

    # ORDERED, not the set ``forward_cone`` returns — see ``_cone_ordered``, and
    # ``reverse_cone_membership`` for the measurement. ``exact`` keeps its
    # contract as a set; only the level order changes.
    ordered = _cone_ordered(model, seeds, reverse=False)
    exact = set(ordered)
    # A seed can be a real cell that is simply absent from the graph (an empty
    # cell inside a collapsed range).  Keep it as a hop origin regardless.
    origins = [s for s in seeds if s not in exact]

    state: dict[str, tuple[int, tuple[str, ...]]] = {n: (0, ()) for n in ordered}
    for s in origins:
        state.setdefault(s, (0, ()))

    join_under: dict[str, dict] = {}
    level: list[str] = list(state)
    ranges_used: list[str] = []
    expanded: set[str] = set()
    members_expanded = 0
    truncation: dict | None = None

    for hop in range(max(0, int(max_hops))):
        opened: list[str] = []
        # ``stop_index`` is where the level loop actually STOPS, and
        # ``stopped_early`` is whether it stopped at all. A 2-D expansion that
        # hits the cap ``continue``s rather than breaking, so a level can finish
        # with the budget spent and nothing unvisited; without this flag that case
        # would report the whole level as skipped.
        stop_index = 0
        stopped_early = False
        for index_in_level, node in enumerate(level):
            chain = state[node][1]
            if ":" in node:
                # A 2-D range node: expand to its member cells that have edges.
                # 1-D ranges keep the old "range seed walks formula edges only"
                # behaviour — expanding the designation labels (Areas!AA41:AA141)
                # would manufacture the string-keyed selection path this unit must
                # not fake.
                if node in expanded:
                    continue
                m = _RANGE_ID.match(node)
                if m is None:
                    continue
                sheet, c1, r1, c2, r2 = m.group(1), m.group(2), int(m.group(3)), m.group(4), int(m.group(5))
                if r1 == r2 or _col_index(c1) == _col_index(c2):
                    continue  # 1-D — not expanded here
                expanded.add(node)
                lo, hi = _col_index(c1), _col_index(c2)
                if lo > hi:
                    lo, hi = hi, lo
                if r1 > r2:
                    r1, r2 = r2, r1
                members = _range_members_with_edges(g, sheet, r1, r2, lo, hi)
                for member_index, mem in enumerate(members):
                    if mem in state:
                        continue
                    if members_expanded >= max_ranges:
                        # First cap to bite wins the report: it is the one that
                        # cut the answer, and the later ones only re-observe it.
                        if truncation is None:
                            truncation = {
                                "reason": "max_members",
                                "limit": int(max_ranges),
                                "members_added": members_expanded,
                                "hop": hop + 1,
                                "stopped_in_range": node,
                                "members_left_in_range": sum(
                                    1 for m2 in members[member_index:] if m2 not in state),
                            }
                        break
                    state[mem] = (hop + 1, chain + (node,))
                    members_expanded += 1
                    opened.append(mem)
                continue

            # A cell: membership hops (1-D) and joined hops (value-verified).
            for rng in _ranges_of(node):
                if rng in state:
                    continue
                if len(ranges_used) >= max_ranges:
                    if truncation is None:
                        truncation = {
                            "reason": "max_ranges",
                            "limit": int(max_ranges),
                            "ranges_used": len(ranges_used),
                            "hop": hop + 1,
                            "stopped_at_cell": node,
                            "range_not_taken": rng,
                        }
                    break
                state[rng] = (hop + 1, chain + (rng,))
                ranges_used.append(rng)
                opened.append(rng)
            if truncation is not None:
                stop_index, stopped_early = index_in_level, True
                break
            # Sorted by consumer coordinate so the join order is a property of
            # this function, not of the order ``joined_consumers`` indexed in.
            for consumer, resolved in sorted(joins.get(node, ()), key=lambda t: t[0]):
                # Forward reachability uses SHAPE-resolved joins only. The evaluator
                # verifies a hop by reproducing the cell's cached value, which is a
                # strong check on the arithmetic and NO check on the row choice: with
                # a duplicated designation key, MATCH returns the first row and the
                # value reproduces just as well from the wrong one. The shape
                # resolver refuses that case on purpose (see
                # test_a_severed_designation_keeps_the_kpi_unreached) and forward
                # reachability is a claim about what a change WILL move, so it keeps
                # the stricter source. The evaluator's much larger set powers
                # attribution, where a value-verified hop is legitimate.
                # Forward reachability is a claim about what a change WILL move,
                # so it takes only hops whose ROW is pinned. Value reproduction
                # proves the arithmetic and says nothing about the row: with a
                # duplicated designation key MATCH returns the first of several
                # rows that reproduce equally well.
                #
                # The evaluator now settles that, including the case that kept it
                # out before — PHPP rarely inlines the MATCH, so the selector is
                # usually a precomputed cell and its ambiguity was invisible from
                # the consumer. It follows that hop now. Verified on the
                # severed-designation fixture: duplicated keys report
                # ambiguous_key=True, unique keys False.
                if resolved.get("ambiguous_key"):
                    continue
                if consumer in state:
                    continue
                state[consumer] = (hop + 1, chain + (f"{node}→{consumer}",))
                join_under[consumer] = resolved
                opened.append(consumer)
            if truncation is not None:
                stop_index, stopped_early = index_in_level, True
                break
        if truncation is not None:
            # What the cap cost. Going FORWARD the unopened tables are mostly not
            # IN the unvisited tail — the tail holds cells, and each cell's ranges
            # are what the membership hop would have taken — so listing only the
            # range nodes in the tail reported an empty list while 25 tables of a
            # 30-table fixture had been dropped. Ask the index what those cells
            # would have opened.
            tail = level[stop_index:] if stopped_early else []
            unvisited: set[str] = {n for n in tail if ":" in n and n not in expanded}
            for n in tail:
                if ":" in n:
                    continue
                unvisited.update(r for r in _ranges_of(n) if r not in state)
            names = sorted(unvisited)
            truncation["ranges_unvisited_count"] = len(names)
            truncation["ranges_unvisited"] = names[:_TRUNCATION_SAMPLE]
        if not opened:
            break

        # Exact closure from the newly opened ranges and cells — all at hop+1.
        # Each BFS band is sorted, so when several already-reached nodes can claim
        # the same successor, the one whose ``reached_via`` chain it inherits is
        # settled by name rather than by the graph backend's adjacency order.
        level = list(opened)
        frontier = sorted(opened)
        while frontier:
            nxt: set[str] = set()
            for node in frontier:
                if node not in g:
                    continue
                via = state[node][1]
                for succ in g.successors(node):
                    if succ in state:
                        continue
                    state[succ] = (hop + 1, via)
                    nxt.add(succ)
                    level.append(succ)
            frontier = sorted(nxt)
        if truncation is not None:
            break

    reached_via = {c: v for c, (h, v) in state.items() if h > 0}
    joined = {c for c, (h, v) in state.items() if h > 0 and any("→" in m for m in v)}
    variant_dependent = any(r.startswith("Variants!") for r in ranges_used)
    return {
        "cone": set(state),
        "exact": exact,
        "joined": joined,
        "reached_via": reached_via,
        "join_under": join_under,
        "hops": {c: state[c][0] for c in reached_via},
        "ranges_used": ranges_used,
        "variant_dependent": variant_dependent,
        "resolved_under": variant_selection(model) if variant_dependent else {},
        "max_hops": int(max_hops),
        "truncated": truncation is not None,
        "truncation": truncation,
    }


def minimum_required_inputs(model: GraphModel, targets: list[str] | None = None) -> list[dict]:
    """Empty leaf-input cells in the reverse cone of the KPI targets.

    These are the cells a user must fill to make the workbook compute: they are
    referenced by the calculation (in the KPI dependency cone), have no formula
    (in-degree 0), and currently hold no value / default.
    """
    targets = targets or kpi_targets()
    cone = reverse_cone(model, targets)
    required: list[dict] = []
    # Two-column pre-filter: the KPIs' reverse cone runs to tens of thousands of
    # coordinates and only the unfilled leaf inputs among them need a row, so
    # ``taxonomy`` and ``value`` are read from the columns and the ten-key row is
    # built for the survivors alone. ``_ABSENT`` (never a stored value) is what a
    # coordinate with no row reads, which the original ``if not node: continue``
    # dropped in the same way.
    field = _field_reader(model.nodes)
    for c in sorted(cone):
        if ":" in c:
            continue  # range node (collapsed lookup table), not a fillable input
        if field(c, "taxonomy", _ABSENT) != Taxonomy.LEAF_INPUT:
            continue
        if field(c, "value", _ABSENT) is not None:
            continue
        node = model.nodes.get(c)
        if node:
            required.append({
                "coordinate": c,
                "sheet": node["sheet"],
                "cell": node["cell"],
                "named_range": node.get("named_range"),
                "downstream": model.graph.out_degree(c),
            })
    required.sort(key=lambda x: -x["downstream"])
    return required


def trace(model: GraphModel, coord: str, direction: str = "both") -> dict:
    """Upstream/downstream dependency info for one cell."""
    node = model.nodes.get(coord)
    if not node:
        return {"coordinate": coord, "found": False}
    out = {
        "coordinate": coord,
        "found": True,
        "sheet": node["sheet"],
        "value": node["value"],
        "formula": node["formula"],
        "taxonomy": node["taxonomy"],
        "named_range": node.get("named_range"),
    }
    if direction in ("up", "both"):
        out["upstream"] = sorted(model.graph.predecessors(coord))
    if direction in ("down", "both"):
        out["downstream"] = sorted(model.graph.successors(coord))
    return out


def neighbourhood(model: GraphModel, coord: str, depth: int = 1) -> dict:
    """The cell plus its immediate upstream (predecessors) and downstream
    (successors) neighbours — a small, readable sub-graph."""
    selected = {coord}
    frontier = {coord}
    for _ in range(depth):
        nxt: set[str] = set()
        for n in frontier:
            nxt.update(model.graph.predecessors(n))
            nxt.update(model.graph.successors(n))
        nxt -= selected
        selected |= nxt
        frontier = nxt
    ids = {c for c in selected if c in model.nodes}
    nodes = [model.nodes[c] for c in ids]
    edges = [[u, v] for u, v in model.graph.edges() if u in ids and v in ids]
    return {"coord": coord, "nodes": nodes, "edges": edges}


def sheet_meta_graph(model: GraphModel) -> dict:
    """Condense the cell DAG to a sheet-level graph (sheet -> sheets it feeds).

    Reads ONE field (``sheet``) off both ends of all 1,422,635 edges, and
    ``read_file`` recomputes it on almost every turn, so it does not build a node
    row to read one key of one. Measured on the real EN V10.6 cache, 3 reps each:
    2.32 s through ``model.nodes[u]["sheet"]``, 0.57 s through
    ``NodeStore.field``, 0.11 s through the columns below — against 0.36 s for
    the dict form this graph replaced.

    The column path indexes a ``sheet`` column by each endpoint's node position,
    which is only sound if the store's rows and the graph's nodes are the same
    positions. That is not assumed: the two share one id list when they were
    built together, so the identity test below is exact, and anything else (a
    hand-built model, a plain dict of rows) takes the edge-by-edge path.
    """
    edges: dict[str, set[str]] = {}
    graph, nodes = model.graph, model.nodes

    ids = getattr(graph, "node_ids", None)
    store_ids = getattr(nodes, "node_ids", None)
    if ids is not None and store_ids is not None and ids() is store_ids():
        ids = graph.node_ids()
        indptr, indices = graph.out_csr()
        # ``_ABSENT`` marks a graph node with no row; resolve those (and only
        # those) to the sheet in the coordinate once, so the edge loop below is
        # nothing but list indexing.
        sheets = nodes.column("sheet", _ABSENT)
        for i, sheet in enumerate(sheets):
            if sheet is _ABSENT:
                sheets[i] = ids[i].split("!", 1)[0]
        for i in range(len(ids)):
            su = sheets[i]
            row = edges.get(su)
            for k in range(indptr[i], indptr[i + 1]):
                sv = sheets[indices[k]]
                if sv == su:
                    continue
                if row is None:
                    row = edges[su] = set()
                row.add(sv)
        return _sheet_meta_result(edges)

    field = _field_reader(nodes)
    for u, v in graph.edges():
        su = field(u, "sheet", _ABSENT)
        if su is _ABSENT:
            su = u.split("!", 1)[0]
        sv = field(v, "sheet", _ABSENT)
        if sv is _ABSENT:
            sv = v.split("!", 1)[0]
        if su == sv:
            continue
        edges.setdefault(su, set()).add(sv)
    return _sheet_meta_result(edges)


def _sheet_meta_result(edges: dict[str, set[str]]) -> dict:
    """The sheet-level graph's return shape, from ``{sheet -> sheets it feeds}``."""
    sheets = sorted(set(edges) | {s for t in edges.values() for s in t})
    return {
        "nodes": sheets,
        "edges": sorted([[u, v] for u, vs in edges.items() for v in vs]),
    }


def _range_members(g, sheet: str, r1: int, r2: int, c1: int, c2: int,
                   *, require_node: bool = False) -> list[str]:
    """Every member coordinate of a range, whether or not it is a graph node.

    The forward walk only wants members with out-edges — a member that feeds
    nothing cannot carry influence downstream. The REVERSE walk wants the
    opposite: a member with no edges at all is precisely the empty cell a user
    types into, and "which cells could I change to move this KPI" must not omit
    it. 190,282 of Margerita's 589,670 nodes are isolated, and they are where the
    inputs live.
    """
    out: list[str] = []
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            coord = f"{sheet}!{_col_letters(c)}{r}"
            if not require_node or g.has_node(coord):
                out.append(coord)
    return out


def _joined_sources(model: GraphModel) -> dict[str, list[tuple[str, dict]]]:
    """``{consumer -> [(table_cell, resolved_under), ...]}`` — joined_consumers inverted.

    Memoized on the model under its own key, guarded by node count like the
    others. Built by inverting the forward index rather than re-resolving the
    INDEX formulas, so the two directions can never disagree about which joins
    exist.
    """
    cached = getattr(model, "_joined_sources", None)
    if cached is not None and cached.get("_nodes") == model.graph.number_of_nodes():
        return cached["map"]

    out: dict[str, list[tuple[str, dict]]] = {}
    for source, consumers in joined_consumers(model).items():
        for consumer, resolved in consumers:
            out.setdefault(consumer, []).append((source, resolved))
    try:
        model._joined_sources = {"map": out, "_nodes": model.graph.number_of_nodes()}
    except Exception:  # pragma: no cover - exotic model objects
        pass
    return out


# ── selector-resolved catalogues ──────────────────────────────────────────────
#
# PHPP embeds whole reference catalogues in the sheet and selects ONE row from
# each. The climate block is the extreme case: Climate!242:1473 holds 1,232 BODYE
# weather stations across 3,246 collapsed single-column ranges, and exactly one
# row is live — the one whose key matches Klima_Standort (Climate!D12).
#
# To a membership walk every one of those columns looks like an input table, so
# opening them contributes ~3.19M member coordinates of which 147 can matter.
# Measured before this: 132,779 orphan LEAF_INPUTs on the Climate sheet, and a
# cone that either drowned in them or refused the sheet entirely.
#
# Resolving the selector is not a size optimisation, it is a correctness one: the
# 994 unselected stations do not feed this building's KPIs, and saying they might
# is wrong. Reporting them would be the retrieval equivalent of naming every
# glazing in the catalogue as a cause of the current U-value.

#: sheet -> (named range holding the selection, key column, first row, last row).
#: Extend here as other catalogues are resolved; the walk needs no new code.
_CATALOGUES: dict[str, tuple[str, str, int, int]] = {
    "Climate": ("Klima_Standort", "E", 242, 1473),
}


def active_catalogue_row(model: GraphModel, sheet: str) -> int | None:
    """The single live row of ``sheet``'s embedded catalogue, or None.

    Memoized on the model. ``None`` means "not a catalogue, or the selection does
    not resolve" — and that must stay distinct from a row number, because a walk
    that treats an unresolved selection as "row 1" would silently attribute the
    building to the wrong climate.
    """
    cache = getattr(model, "_catalogue_rows", None)
    if cache is None:
        cache = {}
        try:
            model._catalogue_rows = cache
        except Exception:  # pragma: no cover - exotic model objects
            pass
    if sheet in cache:
        return cache[sheet]

    row = None
    read_value = value_reader(model.nodes)
    spec = _CATALOGUES.get(sheet)
    if spec is not None:
        name, key_col, r1, r2 = spec
        ref = (getattr(model, "named_ranges", None) or {}).get(name)
        sel = None
        if ref:
            m = _CELL_ID.match(str(ref).replace("$", ""))
            if m:
                sel = read_value(f"{m.group(1)}!{m.group(2)}{m.group(3)}")
        if sel not in (None, ""):
            for r in range(r1, r2 + 1):
                if read_value(f"{sheet}!{key_col}{r}") == sel:
                    row = r
                    break
    cache[sheet] = row
    return row


def catalogue_prune(model: GraphModel, range_node: str) -> list[str] | None:
    """Members of ``range_node`` that the workbook's own selection can reach.

    Returns ``None`` when the range is not part of a resolved catalogue — the
    caller then expands it normally. Returns a ONE-element list when it is: the
    cell on the live row. Never returns an empty list for a resolved catalogue,
    because "resolved to nothing" is a bug, not a prune.
    """
    m = _RANGE_ID.match(range_node)
    if m is None:
        return None
    sheet = m.group(1)
    if sheet not in _CATALOGUES:
        return None
    r1, r2 = int(m.group(3)), int(m.group(5))
    c1, c2 = _col_index(m.group(2)), _col_index(m.group(4))
    if c1 != c2:
        return None  # not a single catalogue column
    row = active_catalogue_row(model, sheet)
    if row is None or not (min(r1, r2) <= row <= max(r1, r2)):
        return None
    return [f"{sheet}!{_col_letters(c1)}{row}"]


def reverse_cone_membership(
    model: GraphModel,
    seeds: list[str],
    max_hops: int = MEMBERSHIP_MAX_HOPS,
    max_ranges: int = MEMBERSHIP_MAX_RANGES,
    max_members_per_range: int = MEMBERSHIP_MAX_MEMBERS_PER_RANGE,
) -> dict:
    """Reverse reachability that may route through collapsed ranges and joins.

    The mirror of :func:`forward_cone_membership`, and the answer to the question
    that function could not serve: *which cells can move this KPI*. The plain
    reverse cone cannot answer it, because the compiler collapses any reference
    wider than 40 cells into one range node and those nodes have **zero
    predecessors** — they are pure sources. So the reverse walk stops dead at the
    table boundary, and every envelope input sits on the far side of it. Measured
    on the reference workbook: ``has_path("U-values!R55", "Verification!I36")`` is
    ``False``, while the forward membership walk reaches that KPI from that cell
    in three hops.

    Three reverse mediations, each the inverse of a forward one and none
    materialised into the DAG:

      ``table``   a collapsed 1-D range in the cone is opened to its member
                  cells — they feed it. This is the inverse of the forward
                  membership hop and inherits its soundness caveat: for
                  ``SUM(R)`` every member really does move the result, for
                  ``INDEX(R, k)`` only the selected one does. Over-approximation
                  in the direction that keeps a real input visible.
      ``joined``  a consumer in the cone is fed by the value-verified table cell
                  some ``INDEX``/``MATCH`` selected. This is the hop that
                  connects the U-values assemblies to the Areas sheet, and
                  without it no envelope lever reaches any KPI.
      ``expand``  a 2-D lookup table in the cone is opened to its members.

    Returns the same shape as the forward walk, so a caller can treat the two
    symmetrically::

        {"cone", "exact", "reached_via", "join_under", "hops",
         "ranges_used", "ranges_not_expanded", "max_hops",
         "truncated", "truncation"}

    ``exact`` is computed first and never downgraded: a cell reachable by real
    formula edges stays exact even when a shorter mediated path also exists.

    **The result is a function of the graph and the seeds, at any cap.** The walk
    consumes its levels in the order :func:`_cone_ordered` fixes — BFS distance
    from the seeds, name within a band — so a cap that bites returns a
    deterministic PREFIX of the untruncated cone rather than whichever slice the
    process's hash seed happened to reach first. See ``_cone_ordered`` for the
    three-answers-to-one-question measurement that forced this.

    **And a cap that bites says so, in detail.** ``truncated`` stays a bool for
    the callers that have one; ``truncation`` is ``None`` or::

        {"reason": "max_members",       # which budget: cells, not range nodes
         "limit": 4000,                 # the max_ranges argument as passed
         "members_added": 4000,
         "hop": 1,                      # the hop it bit on
         "stopped_in_range": "Shading!AO23:AO175",   # opened only in part
         "members_left_in_range": 69,
         "ranges_unvisited_count": 150,              # exact
         "ranges_unvisited": [...]}     # first _TRUNCATION_SAMPLE names, sorted

    — those being the real values for ``["Verification!I36"]`` at the library
    default on the reference workbook.

    ``stopped_in_range`` is already listed in ``ranges_used`` — it WAS used, just
    not finished — and ``ranges_unvisited`` is the tail of the level the walk
    never reached, so it appears in neither ``ranges_used`` nor
    ``ranges_not_expanded``. Those tables used to vanish without a trace: the
    caller saw a smaller cone and a bare ``True``, and could not tell a workbook
    with fewer dependencies from a budget that ran out. The names are sampled and
    the count is exact, so the sample can be audited rather than believed.
    """
    g = model.graph
    seeds = list(dict.fromkeys(seeds))

    index = membership_index(model)
    sources = _joined_sources(model)

    # ORDERED, not the set ``reverse_cone`` returns: the level order is what the
    # ``max_ranges`` budget is spent in, so a hash-seeded order made a capped walk
    # answer one question three ways. ``exact`` is still the set the contract
    # promises — same membership, fixed order.
    ordered = _cone_ordered(model, seeds, reverse=True)
    exact = set(ordered)
    state: dict[str, tuple[int, tuple[str, ...]]] = {n: (0, ()) for n in ordered}
    for s in seeds:
        state.setdefault(s, (0, ()))

    join_under: dict[str, dict] = {}
    level: list[str] = list(state)
    ranges_used: list[str] = []
    not_expanded: list[dict] = []
    opened_ranges: set[str] = set()
    members_added = 0
    truncation: dict | None = None

    for hop in range(max(0, int(max_hops))):
        opened: list[str] = []
        stop_index = 0
        for index_in_level, node in enumerate(level):
            chain = state[node][1]

            if ":" in node:
                # A range node in the cone: its members feed it. Both 1-D and 2-D
                # are opened here — unlike the forward walk, which expands only
                # 2-D. Going backwards a 1-D range's members ARE the inputs, and
                # skipping them is exactly the hole this function exists to close.
                if node in opened_ranges:
                    continue
                m = _RANGE_ID.match(node)
                if m is None:
                    continue
                opened_ranges.add(node)
                sheet = m.group(1)
                r1, r2 = int(m.group(3)), int(m.group(5))
                lo, hi = _col_index(m.group(2)), _col_index(m.group(4))
                if lo > hi:
                    lo, hi = hi, lo
                if r1 > r2:
                    r1, r2 = r2, r1
                # The catalogue prune runs BEFORE the size gate, and that ordering
                # is the whole point. A climate column is 1,232 members, so the gate
                # sent it to ranges_not_expanded and the ACTIVE station's row was
                # unreachable — reported as feeding the KPI, never opened. Resolved
                # to one row it is 1 member, so it opens safely and the building's
                # own climate data finally reaches its KPIs.
                pruned = catalogue_prune(model, node)
                if pruned is not None:
                    ranges_used.append(node)
                    for mem in pruned:
                        if mem in state:
                            continue
                        state[mem] = (hop + 1, chain + (node,))
                        members_added += 1
                        opened.append(mem)
                    continue

                span = (r2 - r1 + 1) * (hi - lo + 1)
                if span > max_members_per_range:
                    # A reference catalogue, not an input table. Opening
                    # Components!MJ13:OL512 (27,500 cells) buries the 10,658
                    # meaningful cells of this cone under the certified-component
                    # list. It is REPORTED rather than silently skipped, so the
                    # caller learns the table feeds this KPI and can drill into it
                    # with collapsed_table_impact — nothing is hidden, it is just
                    # not flattened into the answer.
                    not_expanded.append({"range": node, "members": span,
                                         "reason": "larger than max_members_per_range"})
                    continue
                ranges_used.append(node)
                members = _range_members(g, sheet, r1, r2, lo, hi)
                for member_index, mem in enumerate(members):
                    if mem in state:
                        continue
                    if members_added >= max_ranges:
                        # Name the range we stopped INSIDE and what is left of it.
                        # It stays in ``ranges_used`` — it was used — but it was
                        # not finished, and a partially opened table read as a
                        # complete one is how a truncated cone passes for a small
                        # workbook.
                        truncation = {
                            "reason": "max_members",
                            "limit": int(max_ranges),
                            "members_added": members_added,
                            "hop": hop + 1,
                            "stopped_in_range": node,
                            "members_left_in_range": sum(
                                1 for m2 in members[member_index:] if m2 not in state),
                        }
                        break
                    state[mem] = (hop + 1, chain + (node,))
                    members_added += 1
                    opened.append(mem)
                if truncation is not None:
                    # Unlike the forward walk this ALWAYS breaks the moment the
                    # cap bites, so ``stop_index`` is always the real stopping
                    # point and the tail below is always genuinely unvisited.
                    stop_index = index_in_level
                    break
                continue

            # A cell: the table cells that were joined INTO it feed it.
            # Sorted by source coordinate so the join order is a property of this
            # function, not of whatever order ``_joined_sources`` inverted its
            # index in.
            for source, resolved in sorted(sources.get(node, ()), key=lambda t: t[0]):
                if source in state:
                    continue
                state[source] = (hop + 1, chain + (f"{source}→{node}",))
                join_under[source] = resolved
                opened.append(source)

        if truncation is not None:
            # The tail of this level was never examined, so its collapsed tables
            # appear in NEITHER ``ranges_used`` nor ``ranges_not_expanded``. That
            # silence is the defect; name them. Going backwards the range nodes
            # ARE in the level (they are what the walk opens), so the tail is the
            # whole answer.
            names = sorted(
                n for n in level[stop_index:]
                if ":" in n and n not in opened_ranges
            )
            truncation["ranges_unvisited_count"] = len(names)
            truncation["ranges_unvisited"] = names[:_TRUNCATION_SAMPLE]
            break
        if not opened:
            break

        # Walk the plain reverse cone out of everything newly opened, so a
        # mediated hop is followed by as many free formula edges as it earns.
        # Each BFS band is sorted, so when several already-reached nodes can claim
        # the same predecessor, the one whose ``reached_via`` chain it inherits is
        # settled by name rather than by the graph backend's adjacency order.
        frontier = sorted(opened)
        while frontier:
            nxt: set[str] = set()
            for n in frontier:
                if n not in g:
                    continue
                for p in g.predecessors(n):
                    if p in state:
                        continue
                    state[p] = (state[n][0], state[n][1])
                    nxt.add(p)
                    opened.append(p)
            frontier = sorted(nxt)

        level = opened

    return {
        "cone": set(state),
        "exact": exact,
        "reached_via": {n: v[1] for n, v in state.items() if v[1]},
        "join_under": join_under,
        "hops": {n: v[0] for n, v in state.items() if v[0]},
        "ranges_used": ranges_used,
        "ranges_not_expanded": not_expanded,
        "max_hops": int(max_hops),
        "truncated": truncation is not None,
        "truncation": truncation,
    }
