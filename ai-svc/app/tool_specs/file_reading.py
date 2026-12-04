"""Output contracts for the five file-READING tools.

``read_file`` · ``find_cells`` · ``explain_number`` · ``kpi_breakdown`` ·
``audit_file`` — the tools that answer from Brain A, the uploaded workbook's own
formula DAG. None of them recalculates and none of them writes; every number in
every payload below was read out of the user's file.

**What each render is defending, tool by tool.** The wave exists because a generic
character budget shredded dicts it did not understand. What the budget could not
know, and what is written down here instead:

* ``read_file`` runs on almost all but the first round of a turn, so its render is
  the one the prompt cache sees most and byte-stability is a cost fact, not only a
  test convenience. Its irreplaceable half is the KPI table — value, unit, limit,
  margin, verdict, coordinate — and the disclaimer, which is on line 2 so that no
  downstream truncation can reach it. The compressible half is the sheet list.
* ``explain_number`` and ``kpi_breakdown`` are derivation narratives. The CHAIN is
  the value: a render that keeps ``= 80.9877408`` and drops the path to it has kept
  the least useful half, so the chain lines and the group ``path`` outrank the
  operand tables beneath them.
* ``audit_file`` puts the VERDICT first, because ``brain._fit``'s own docstring
  records what happened when it did not: "audit_file used to spend its whole
  allowance on dormant terms and lose the verdict those terms were evidence for."
  Its error lists — rule findings, crashed cells, unresolved names — are the
  compressible part, and they are the only place in this module where the render
  re-orders: findings are stably sorted most-severe-first so a HIGH finding cannot
  be crowded out by a LOW one that happened to be registered earlier
  (``error_scanner._RULES`` runs in registration order, which carries no severity).
* ``find_cells`` is already capped by its own ``limit`` argument (≤50 rows); its
  render's job is to keep ``match_count`` / ``truncated`` / ``scan_capped`` above
  the rows, because those three are what tell the model whether it saw everything.

**Numbers.** Every engine figure goes through :func:`~app.tool_spec.number_text`
and nothing else. No render here computes, rounds or reformats one. The only
arithmetic in this module is on STRUCTURAL counts — "(+7 more rows)" — which are
list lengths, not physical quantities. Two figures that look derived are not:
``read_file``'s ``margin`` and ``kpi_breakdown``'s ``share`` are computed and
rounded by the executors, deliberately, so that the model never subtracts a limit
from a value itself; the render prints what it was handed.

**Sizing.** ``brain.MAX_TOOL_PAYLOAD_CHARS`` is 6,000 for every tool here (none is
in an expensive cost class) and ``REF_BLOCK_SHARE`` of that goes to the citable
ids, so the row caps below are set to land a realistic payload near 4,000
characters. They are ceilings on what is WORTH showing, not a budget: the budget
stays ``brain._fit``, wired behind these renders as the hard backstop.

**The continuation — what "shown of total" counts here.** Every cap above declares
itself in the render text, and every one of those declarations is a TAIL line that
``brain._fit_text`` cuts away first; the render cannot say how much of itself was
delivered either, because it is authored before the cutter runs. So each of these
five tools also declares a :attr:`~app.tool_spec.ToolSpec.continuation`, and it
counts ONE thing, uniformly:

    ``shown`` is the number of ANSWER ROWS this module's renders actually emitted,
    summed over every such list a render prints. ``total`` is how many of those
    rows exist.

The counted lists, named rather than implied: ``read_file``'s KPI rows, catalogue
selections and sheet names; ``find_cells``' matched cells; ``explain_number``'s
chain lines, walk-truncation rows, leaf inputs and collapsed-range entries;
``kpi_breakdown``'s table totals, tables and contributor rows; ``audit_file``'s
cycles, crashed cells, unresolved names, dormant terms and rule findings.

**Two things are deliberately NOT counted, and saying which is the point of writing
them down.** The tool's standing prose — ``note``, ``notes``, ``method``,
``dormant_note``, the disclaimer — is commentary about the answer, and folding a
caveat into a row count makes the count mean less rather than more. And the detail
that hangs off a row is left to its row: a contributor's operands, a dormant term's
``switched_off_by`` and ``similar_terms``, a cycle's cell list, a group's ``path``
breadcrumb. Those are properties of a line the reader is already looking at, and
each declares its own loss where it is printed — except ``path``, which
``_render_kpi_breakdown`` cuts at ``_BREAKDOWN_PATH`` silently. That is a render
defect, it is reported with this unit, and it is not repaired here: the renders
keep their T1 bytes.

``total`` is taken from the producer's own stated count wherever the payload
carries one — ``find_cells.match_count``, ``audit_file``'s ``crashed`` /
``unresolved`` / ``dormant_term_count``, ``explain_number``'s ``stats.node_count``
and ``stats.input_count``, ``kpi_breakdown``'s per-table ``row_count`` — and from
the list's own length only where the executor demonstrably builds the list whole
(read at the line: ``toolkit.read_file`` slices nothing). **Where a producer sliced
a list and stated no count, ``total`` is ``None``**, and the four places that
happens are named at their tools below. ``None`` is never softened into the list's
length: that is the "shown-count wearing the name total" this wave exists to remove.

``basis`` reads:

* ``early_stopped`` — the producer stopped WALKING and the payload records how far
  it got in a structured field, so ``scanned`` is a measurement rather than a
  phrase. Exactly two here: ``find_cells.scan_capped`` (the 4,000-match scan cap,
  ``toolkit._FIND_CELLS_SCAN``) and ``explain_number``'s walk, which stops at a
  per-layer breadth cap, a depth ceiling or the 300-node cap.
* ``capped_by_limit`` — something was sliced. That covers the producer's own
  slices AND this module's row caps, because to the reader they are the same loss.
* ``complete`` — nothing was left out, and that is provable from the payload.

**Where completeness cannot be proved, this module says nothing at all** — the
callable returns ``None`` and no key is allocated. An absent continuation asserts
nothing, and that is the honest answer when the payload does not carry the
evidence. ``kpi_breakdown`` never claims ``complete`` for exactly that reason: its
walk stops at ``kpi_breakdown.NODE_CAP`` and says so only in an English ``notes``
string, and a descriptor built by string-matching prose is a descriptor that breaks
the day somebody rewords a note.

**The card, and why exactly ONE tool here declares one.** ``kpi_breakdown``
declares a :attr:`~app.tool_spec.ToolSpec.presentation_meta` returning
``{"card": "kpis"}``; the other four declare none, and a result with no card is
rendered ``generic`` — the fallback the contract requires, and the path every tool
took before this line was written. That split is not a preference, it is read off
the client. ``web/src/components/ToolResultView.tsx``'s ``TOOL_VIEWS`` has five
entries and ``kpi_breakdown`` is the only member of THIS group among them
(measured 2026-08-30: ``kpi_breakdown``, ``change_plan``,
``list_component_options``, ``trace_impact``, ``read_result``). ``read_file``,
``find_cells``, ``explain_number`` and ``audit_file`` have no view to name: they
take ``conversation/ToolActivity.tsx``'s raw-JSON ``<pre>`` branch. A card naming
a view the client does not have is the defect that file's own docstring records —
a name "in the Set, missing from the switch", which returned ``null`` into an
already-committed bordered panel and showed the user an empty expanded box. So a
card is declared here only where the view was read at the line, and the gate that
holds it is ``tests/test_tool_specs_file_reading.py``, which PARSES ``TOOL_VIEWS``
rather than trusting this paragraph.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .. import tool_schemas
from ..tool_spec import ToolSpec, ToolSpecError, number_text, register

# ── row and length ceilings ───────────────────────────────────────────────────
#
# Each is "past here the reader learns nothing and the next tool pays for it", and
# each overrun is DECLARED in the text (`_overflow`) rather than silently cut. The
# executors already slice most of these lists (`toolkit._MAX_ROWS` is 25,
# `_FIND_CELLS_MAX` 50, `_BREAKDOWN_ROWS` 12), so several of these fire only on a
# payload larger than today's executor can build — which is the point: a cap that
# only holds while the producer behaves is not a cap.

#: `phpp_bridge.kpi_names()` binds a fixed handful of KPI cells; 24 is far above
#: it so the cap is a bound on surprise, not a routine trim.
_READ_FILE_KPIS = 24
#: The reference EN V10.6 workbook has ~40 sheets; 60 shows every one of them.
_READ_FILE_SHEETS = 60
#: `phpp.analysis._CATALOGUES` holds a handful of embedded catalogues.
_READ_FILE_SELECTIONS = 12
#: `find_cells` caps itself at 50 rows (`toolkit._FIND_CELLS_MAX`); rendering all
#: of them at ~90 chars is ~4,500, which is the whole payload for a list the model
#: asked to be ranked. 30 keeps the ranked head and says how many it did not show.
_FIND_CELLS_ROWS = 30
#: `derivation.narrate` emits up to 12 lines per layer over up to 12 layers — 144
#: lines, ~14,000 chars. 40 keeps the causal skeleton across every layer that fits.
_EXPLAIN_CHAIN_LINES = 40
#: `chain["inputs"]` arrives pre-sliced to `toolkit._MAX_ROWS` (25) and is sorted
#: by depth, so the head is the shallowest — the levers nearest the number.
_EXPLAIN_INPUTS = 16
_EXPLAIN_BEYOND = 8
#: Collapsed-table boundaries named apart from the chain. Measured 2026-08-30 on
#: the reference EN V10.6 cache (`phpp-graph/build/compiled_graph.json.gz`,
#: 589,838 nodes / 1,415,930 edges): the four headline KPIs' chains reach 2
#: (`Verification!I36`), 3 (`I37`), 2 (`I40`) and 0 (`I55`) of them, so 8 is a
#: bound on surprise rather than a routine trim.
_EXPLAIN_BOUNDARIES = 8
#: One entry per layer the walk had to cut; `derivation._DEFAULT_DEPTH` is 6 and
#: the argument's ceiling is 12.
_EXPLAIN_TRUNCATIONS = 12
#: `_BREAKDOWN_GROUPS` is 4 and `_BREAKDOWN_ROWS` 12, so these are the executor's
#: own shape; `_BREAKDOWN_INPUTS` is 4 and the operands are the cheapest loss.
_BREAKDOWN_TABLES = 4
_BREAKDOWN_ROWS = 12
_BREAKDOWN_INPUTS = 4
#: `totals` is built from the same (already capped) group list, so 12 is three
#: times the executor's own ceiling — a bound on surprise, not a routine trim.
_BREAKDOWN_TOTALS = 12
_BREAKDOWN_NOTES = 8
_BREAKDOWN_PATH = 8
#: Dormant terms are the audit's actionable half — each carries the cells that
#: switched it off, which is the field a human can act on.
_AUDIT_DORMANT = 6
_AUDIT_SWITCHED_OFF = 4
_AUDIT_SIMILAR = 6
#: Rule findings in full (description + expected + fix), then in one line each.
_AUDIT_FINDINGS_FULL = 5
_AUDIT_FINDINGS_LISTED = 20
_AUDIT_CELL_LIST = 16
#: `phpp_bridge.detect_cycles` is a census now — one entry per independent
#: cycle, 19 on the reference workbook — so this is a RENDER ceiling, not a
#: statement about how many exist. The continuation carries the real total.
_AUDIT_CYCLES = 4

# ── the producers' own ceilings, borrowed ─────────────────────────────────────
#
# These four are NOT this module's to choose: each is a limit some executor applies
# before the payload reaches a render, and a continuation has to know it to tell a
# list that was sliced from a list that was merely short. They are copied here
# rather than imported so a spec module keeps importing only `tool_schemas` and
# `tool_spec` — and every one is pinned against its real definition by a test in
# `tests/test_tool_specs_file_reading.py`, the same way the disclaimer is. A copy
# nobody checks would be a fifth place for a limit to drift to.

#: ``derivation.narrate``'s own marker for a collapsed-table node: the last bit of
#: a chain line whose node carries no formula and is not a leaf input. A MACHINE
#: token emitted by the producer alongside the ``is_table`` flag, not a phrase —
#: which is why ``_boundary_tables`` may read it and why the module's own warning
#: about descriptors "built by string-matching prose" does not cover it. It is
#: pinned against the live ``derivation.narrate`` by a test in
#: ``tests/test_tool_specs_file_reading.py``, exactly like the ceilings below: an
#: unchecked copy of a producer's token is a place for a producer to drift away
#: from silently, and this one drifting would make the render go QUIET rather than
#: go wrong — the worse of the two failures for a boundary nobody else names.
_TABLE_MARK = "[table]"

#: ``derivation._NODE_CAP``. ``derive`` stops adding layers once the walk holds
#: this many nodes, so a chain at the cap did not finish and nobody counted the rest.
_EXPLAIN_NODE_CAP = 300
#: ``toolkit.explain_number`` clamps ``depth`` to ``min(int(...), 12)``, and the
#: advertised description says "Levels upstream (1-12, default 6)" — so 12 is the
#: deepest walk the model can ask for and the only honest value for a ``next_arg``.
_EXPLAIN_MAX_DEPTH = 12
#: ``toolkit._MAX_ROWS``. ``audit_file`` slices ``rule_findings`` to it and carries
#: NO count of what it dropped — ``error_scanner.scan_file`` returns a
#: ``finding_count`` and the executor does not pass it on. So a findings list AT
#: this length has an unknowable total, and this module writes ``None``.
_EXECUTOR_ROWS = 25
#: ``toolkit._BREAKDOWN_GROUPS`` / ``_BREAKDOWN_ROWS`` — the ceilings the
#: ``max_groups`` and ``max_rows`` ARGUMENTS are clamped to. They happen to equal
#: this module's own render caps today; they are separate facts and are named
#: separately so that changing one cannot silently move the other.
_BREAKDOWN_MAX_GROUPS_ARG = 4
_BREAKDOWN_MAX_ROWS_ARG = 12

#: String ceilings. None is ever applied to a number — `_cell_text` sends numbers
#: to `number_text` before any of this can reach them.
_LABEL_CHARS = 72
_UNIT_CHARS = 24
_NAME_CHARS = 120
_VALUE_CHARS = 160
_FORMULA_CHARS = 200
_CHAIN_LINE_CHARS = 200
_NOTE_CHARS = 900
_DESC_CHARS = 240
_FIX_CHARS = 200


# ── text primitives ───────────────────────────────────────────────────────────

_WS = re.compile(r"\s+")


def _flat(text: str) -> str:
    """``text`` on one line. LAYOUT ONLY, and unreachable from a number.

    A cell label or a rule description can carry a newline, and one of those in a
    line-oriented render turns one row into two that no longer parse as rows.
    Collapsing whitespace changes no digit: numbers never arrive here, because
    every caller sends them to :func:`number_text` first.
    """
    return _WS.sub(" ", text).strip()


#: How much of a KPI's qualification the render carries. The payload keeps all
#: of it; this is the line that has to fit beside eleven other tools' worth of
#: evidence in one turn.
_QUALIFICATION_CHARS = 88


def _clip(text: str, limit: int) -> str:
    """``text`` cut to ``limit``, with the loss NAMED.

    An unmarked truncation is the failure this wave exists to remove, one layer
    down: the reader cannot tell a short label from a shortened one.
    """
    return text if len(text) <= limit else f"{text[:limit]}… (+{len(text) - limit} chars)"


def _prose(text: Any, limit: int) -> str:
    """One clipped line of a payload string, or ``""`` for anything else."""
    return _clip(_flat(text), limit) if isinstance(text, str) else ""


def _field(template: str, raw: Any, limit: int = _NAME_CHARS) -> str:
    """``template`` filled with a clipped payload string, or ``""``.

    Guards on the RENDERED text rather than on the raw value. A non-string sitting
    where a coordinate belongs is a schema violation, and an empty ``[]`` or a bare
    ``name`` reads as a field the workbook left blank — which is a different fact
    from a field whose type is wrong, and the wrong one to show.
    """
    text = _prose(raw, limit)
    return template.format(text) if text else ""


def _quoted(label: Any, limit: int = _LABEL_CHARS) -> str:
    """A label in quotes, or ``""`` — an absent label costs no room and no marker."""
    text = _prose(label, limit)
    return f'"{text}"' if text else ""


def _cell_text(value: Any) -> str:
    """One workbook cell's value as text.

    Numbers go through :func:`number_text`, which round-trips exactly; a PHPP cell
    also legitimately holds text ("1-Inside thermal envelope"), a blank, or a
    boolean, and each of those has to read as itself rather than as a number.
    ``bool`` is tested before ``int`` on purpose — Python's ``bool`` IS an ``int``,
    and ``number_text`` refuses it for that reason.
    """
    if value is None:
        return "(blank)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return number_text(value)
    if isinstance(value, str):
        return _clip(_flat(value), _VALUE_CHARS)
    # A list or a dict in a value slot is real — `ErrorFinding.detected_value`
    # holds a list of element names — so it is serialised. `json.dumps` writes a
    # float through `float.__repr__`, so a number inside one still round-trips.
    #
    # Anything else is named by TYPE and NEVER by repr: `repr(object())` carries a
    # memory address, which would make two runs on equal payloads disagree — the
    # exact impurity `assert_pure_render` exists to catch, and it would surface
    # only on the one payload that happened to carry such a value.
    try:
        return _clip(_flat(json.dumps(value, ensure_ascii=False)), _VALUE_CHARS)
    except (TypeError, ValueError):
        return f"(unrenderable {type(value).__name__})"


def _num_text(value: Any) -> str | None:
    """``value`` as an engine figure, or ``None`` when it is not one.

    ``None`` rather than a placeholder so the caller can drop the whole field: a
    limit that does not exist must not print as ``limit unknown``, which reads as
    a limit whose value we failed to fetch.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return number_text(value)


def _count_text(value: Any) -> str:
    """A structural count, or ``unknown`` — ``phpp_brain`` returns ``None`` for an
    integrity field it could not read, and a missing count is not zero."""
    text = _num_text(value)
    return text if text is not None else "unknown"


def _row(*parts: str) -> str:
    """Join the non-empty parts. An absent field takes no room and leaves no gap."""
    return "  ".join(p for p in parts if p)


def _reading(node: dict, key: str = "value", *, prefix: str = "=",
             unit_key: str = "unit") -> str:
    """``= 80.9877408 kWh/(m²a)`` — one figure with its unit against it.

    One helper for every row in this module, so a value and its unit cannot end up
    a column apart on one tool and together on the next. A unit the executor did
    not resolve costs nothing rather than printing an empty slot.
    """
    text = f"{prefix} {_cell_text(node.get(key))}"
    unit = _prose(node.get(unit_key), _UNIT_CHARS)
    return f"{text} {unit}" if unit else text


def _overflow(indent: str, shown: int, total: int, what: str) -> list[str]:
    """The "and this many more" line, or nothing. Structural counts only."""
    return [f"{indent}… (+{total - shown} more {what})"] if total > shown else []


def _listing(values: Any, cap: int, what: str) -> str:
    """A comma list of ``cap`` items with the remainder counted."""
    if not isinstance(values, list) or not values:
        return ""
    shown = [_prose(v, _NAME_CHARS) or _cell_text(v) for v in values[:cap]]
    text = ", ".join(shown)
    if len(values) > len(shown):
        text += f", … (+{len(values) - len(shown)} more {what})"
    return text


def _dict(value: Any) -> dict:
    """``value`` when it is a dict, else ``{}``.

    Every render starts here. A render must not raise: ``render_output`` catches it
    and falls back to a plain dump, which is the pre-contract behaviour and loses
    the ordering this module exists to impose.
    """
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


# ── continuation machinery ────────────────────────────────────────────────────
#
# Five tools, one arithmetic. Each continuation below reduces its payload to a list
# of `(shown, present, population)` triples — one per list its render prints — and
# hands them to `_descriptor`, which is the only place in this module that decides
# what `basis` a result has. Writing the decision once is the point: "is this
# complete?" answered five times is five chances to answer it generously.

def _int_or_none(value: Any) -> int | None:
    """``value`` as a count, or ``None``.

    ``bool`` is refused before ``int`` for the reason ``_cell_text`` refuses it:
    Python's ``bool`` IS an ``int``, and ``True`` arriving where a count belongs is
    a schema violation that must read as "no count", never as 1.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _population(stated: Any, present: int) -> int | None:
    """How many rows of a list EXIST: the producer's own count, or ``None``.

    Three answers, and the third is the one this wave is about:

    * the producer stated a count and it is at least what the payload carries — use
      it, because the payload is the part that was cut and the count is the part
      that was measured;
    * the producer stated none and the payload carries none — 0, since an empty
      list cannot be a slice of anything;
    * anything else — ``None``. That covers a missing count, a count of the wrong
      type, and a count BELOW the rows already in hand, which is not a total but a
      contradiction and must not be published as one.

    Callers whose producer demonstrably slices nothing pass ``stated=present``,
    which is a statement ("this list is whole") rather than a default.
    """
    counted = _int_or_none(stated)
    if counted is None:
        return present if present == 0 else None
    return counted if counted >= present else None


def _descriptor(parts: list[tuple[int, int, int | None]], *,
                scanned: int | None = None,
                next_arg: dict | None = None,
                also_cut: bool = False,
                allow_complete: bool = True) -> dict | None:
    """The continuation for a result made of ``(shown, present, population)`` lists.

    ``shown`` is what a render emitted, ``present`` is what the payload held, and
    ``population`` is what exists — ``None`` where nobody counted it.

    A result is CUT when any list emitted fewer rows than the payload held, or when
    any list's population exceeds what the payload held, or when the caller says so
    through ``also_cut`` — the third exists because a producer can state a cut in a
    flag (``kpi_breakdown``'s per-table ``truncated``) while the count that would
    prove it arithmetically is unknowable. Evidence is read PER LIST rather than
    from the totals, so one unknowable population cannot hide another list's
    provable loss.

    ``total`` is the sum of the populations, or ``None`` if any one of them is.
    It can never come out below ``shown``: ``population >= present >= shown`` holds
    termwise by construction, so the sum does too — which is what keeps
    ``check_continuation``'s "a total cannot be smaller than what is already on the
    page" unreachable from here.

    Returns ``None`` — no descriptor, no key, no claim — when nothing was cut and
    the total is unknowable. That is not the same as ``complete``, and conflating
    them is how "we did not measure it" becomes "there was nothing to measure".
    """
    shown = sum(part[0] for part in parts)
    populations = [part[2] for part in parts]
    total = None if any(p is None for p in populations) else sum(populations)
    cut = also_cut or any(
        emitted < held or (population is not None and population > held)
        for emitted, held, population in parts)

    if scanned is not None:
        # `early_stopped` is the one basis whose `total` is fixed by the contract,
        # not by this arithmetic: the producer stopped walking, so whatever the
        # payload's own counts add up to, they are a floor and not a total.
        return {"shown": shown, "total": None, "basis": "early_stopped",
                "scanned": scanned, "next_arg": next_arg}
    if not cut:
        if total is None:
            return None
        return ({"shown": shown, "total": total, "basis": "complete",
                 "scanned": None, "next_arg": None} if allow_complete else None)
    return {"shown": shown, "total": total, "basis": "capped_by_limit",
            "scanned": None, "next_arg": next_arg}


def _clamped_arg(args: Any, name: str, default: int, low: int, high: int) -> int:
    """What the executor actually used for ``name``, mirroring its own clamp.

    ``toolkit`` reads these as ``max(low, min(int(args.get(name) or default),
    high))``, and the ``or`` is load-bearing: a ``0`` or an absent argument both
    become the default, so a continuation that treated ``0`` as zero would decide a
    slice had fired when it had not. Anything ``int()`` refuses returns the default,
    because the executor would have raised on it and there is then no call to
    describe.
    """
    raw = _dict(args).get(name)
    if not raw:
        raw = default
    try:
        chosen = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(chosen, high))


def _parameters(name: str) -> dict:
    """The tool's EXISTING input schema, by reference, out of ``tool_schemas.TOOLS``.

    Read rather than re-typed, and shared rather than copied. ``parameters`` is
    frozen this wave — touching the input schema is a prompt change and rides the
    golden-prompt tests — and a copy here would be a second place for it to drift
    to. Sharing the object makes drift impossible instead of merely detectable; the
    ``ToolSpec`` contract's "never mutate ``parameters``" is what keeps that safe.

    A name with no entry raises at import time, so a tool renamed on one side and
    not the other is red in the fast suite rather than a spec bound to nothing.
    """
    for entry in tool_schemas.TOOLS:
        function = entry.get("function") or {}
        if function.get("name") == name:
            return function["parameters"]
    raise ToolSpecError(
        f"file_reading: no tool_schemas.TOOLS entry named {name!r}, so its spec "
        "would carry an input schema nothing advertises")


# ── shared schema fragments ───────────────────────────────────────────────────
#
# A workbook cell's value is genuinely open: PHPP holds numbers, text ("1-Inside
# thermal envelope"), booleans and blanks in cells this platform reads with one
# accessor. The union is the honest description; narrowing it to "number" would
# make `check_compliance`'s own standard selector a violation.

_CELL_VALUE: dict = {
    "type": ["number", "string", "boolean", "null"],
    "description": "a workbook cell's cached value — PHPP holds text and blanks "
                   "in cells this reads alongside numbers",
}

#: `derivation._describe`'s row, field for field. Every key is always written.
_CHAIN_NODE: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "sheet", "cell", "value", "formula", "label",
                 "named_range", "taxonomy", "depth", "is_input", "is_table"],
    "properties": {
        "coordinate": {"type": "string"},
        "sheet": {"type": ["string", "null"]},
        "cell": {"type": ["string", "null"]},
        "value": _CELL_VALUE,
        "formula": {"type": ["string", "null"]},
        "label": {"type": ["string", "null"]},
        "named_range": {"type": ["string", "null"]},
        "taxonomy": {"type": ["string", "null"]},
        "depth": {"type": "integer"},
        "is_input": {"type": "boolean"},
        "is_table": {"type": "boolean"},
        # HOW the node was reached, and it is not optional decoration.
        #
        # `derive` opens a collapsed range and tags each admitted member
        # `via: "table"` with the range it came from. The schema declared neither,
        # and `additionalProperties: False` meant every real `explain_number` call
        # logged 10-21 violations -- measured -- turning the validator into noise
        # on the one tool whose subject is provenance. Log-only validation is what
        # kept it from breaking; being harmless is not the same as being right.
        "via": {"type": ["string", "null"]},
        "via_range": {"type": ["string", "null"]},
    },
}

#: `kpi_breakdown._cell_brief`.
_CELL_BRIEF: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "label", "value", "unit"],
    "properties": {
        "coordinate": {"type": "string"},
        "label": {"type": ["string", "null"]},
        "value": _CELL_VALUE,
        "unit": {"type": ["string", "null"]},
    },
}


# ── 1. read_file ──────────────────────────────────────────────────────────────

_READ_FILE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["file", "template", "kpis", "sheets", "integrity", "graph",
                 "active_selections", "limits_source", "disclaimer"],
    "properties": {
        "file": {"type": "string",
                 "description": "the upload's original name, with the storage id stripped"},
        # WHICH PHPP THIS IS. Detected at import long before W4.9 and persisted by
        # nobody, so every `phpp_imports` row carried NULL. An empty object means
        # the file was compiled before this was recorded -- unknown, which is not
        # the same as unsupported and must not be reported as it.
        "template": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "template_type": {"type": "string"},
                "phpp_version": {"type": "string"},
                "language": {"type": "string"},
            },
        },
        "kpis": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kpi", "label", "coordinate", "value", "sheet",
                             "unit", "limit", "limit_source", "limit_exactness",
                             "limit_cell", "qualification", "verdict", "margin"],
                "properties": {
                    "kpi": {"type": "string"},
                    "label": {"type": "string"},
                    "coordinate": {"type": "string"},
                    "value": _CELL_VALUE,
                    "sheet": {"type": ["string", "null"]},
                    "unit": {"type": ["string", "null"]},
                    "limit": {"type": ["number", "null"]},
                    # WHERE THE LIMIT CAME FROM, on the row that prints it.
                    # `limits_source` below explains the difference in prose; it
                    # described a distinction these rows could not make until
                    # W4.2, so a reader who followed the caveat found no field
                    # and concluded the number came from the file.
                    "limit_source": {"type": ["string", "null"],
                                     "enum": ["workbook", "bodye_constant", None]},
                    "limit_exactness": {"type": ["string", "null"],
                                        "enum": ["exact", "not_from_workbook", None]},
                    "limit_cell": {"type": ["string", "null"]},
                    # The caveat a bare number and a verdict flatten: the load
                    # criterion is an ALTERNATIVE, overheating applies only
                    # without active cooling, and the cooling figure is a floor.
                    "qualification": {"type": ["string", "null"]},
                    # None is a real third state and not a hedge: a KPI with no
                    # limit (floor area, mean U) and a cell PHPP left blank are
                    # both unjudgeable, and "pass" would invent a certification
                    # result the workbook does not support.
                    "verdict": {"type": ["string", "null"],
                                "enum": ["pass", "fail", None]},
                    # Computed BY THE EXECUTOR, on purpose — the model must never
                    # subtract limit − value itself.
                    "margin": {"type": ["number", "null"]},
                },
            },
        },
        "sheets": {"type": ["array", "null"], "items": {"type": "string"}},
        "integrity": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cycles", "crashed", "unresolved"],
            "properties": {
                # null where `phpp_brain.query` could not read the field. A count
                # nobody could take is not zero.
                "cycles": {"type": ["integer", "null"]},
                "crashed": {"type": ["integer", "null"]},
                "unresolved": {"type": ["integer", "null"]},
            },
        },
        "graph": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cells", "named_ranges"],
            "properties": {"cells": {"type": "integer"},
                           "named_ranges": {"type": "integer"}},
        },
        # Keyed by lower-cased sheet name — a map, so the value schema describes
        # every entry (`toolkit._active_selections`).
        "active_selections": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "additionalProperties": False,
                "required": ["selected", "row", "selector_named_range", "of_rows"],
                "properties": {
                    "selected": _CELL_VALUE,
                    "row": {"type": "integer"},
                    "selector_named_range": {"type": "string"},
                    "of_rows": {"type": "integer"},
                },
            },
        },
        "limits_source": {"type": ["string", "null"]},
        "disclaimer": {"type": "string"},
    },
}


def _render_read_file(args: dict, value: Any) -> str:
    """Workbook identity, the disclaimer, the KPI table, then the structure.

    The disclaimer is line 2 and is emitted VERBATIM — not flattened, not clipped.
    The house rule is that the "design-stage estimate — not a certification"
    disclaimer never moves, and the only way to hold that against a downstream cut
    is to put it where a cut cannot reach.
    """
    data = _dict(value)
    lines: list[str] = [
        f"read_file — {_prose(data.get('file'), _NAME_CHARS) or '(unnamed workbook)'}"]

    disclaimer = data.get("disclaimer")
    if isinstance(disclaimer, str) and disclaimer:
        lines.append(disclaimer)

    kpis = _list(data.get("kpis"))
    lines.append("")
    lines.append(f"KPIs ({len(kpis)}):")
    if not kpis:
        lines.append("  (this workbook exposes no KPI cell the platform can bind)")
    for row in kpis[:_READ_FILE_KPIS]:
        row = _dict(row)
        limit = _num_text(row.get("limit"))
        margin = _num_text(row.get("margin"))
        verdict = row.get("verdict")
        source = row.get("limit_source")
        cell = row.get("limit_cell")
        # The provenance rides ON the limit, in the same phrase. Put anywhere
        # else it is a footnote to a number the reader has already used.
        if limit is None:
            limit_text = ""
        elif source == "workbook":
            limit_text = f"limit {limit} (this workbook, {cell})" if cell else \
                         f"limit {limit} (this workbook)"
        else:
            limit_text = f"limit {limit} (BODYE constant, not from this workbook)"
        lines.append("  " + _row(
            _prose(row.get("kpi"), _LABEL_CHARS),
            _field("[{}]", row.get("coordinate"), _LABEL_CHARS),
            _quoted(row.get("label")),
            _reading(row),
            limit_text,
            f"margin {margin}" if margin is not None else "",
            verdict if isinstance(verdict, str) and verdict else "",
        ))
        qualification = row.get("qualification")
        if isinstance(qualification, str) and qualification:
            # CLIPPED, and the payload keeps the whole sentence.
            #
            # Rendered in full these ran 456 characters across three rows on the
            # golden payload, which pushed `read_file` over the 6,000-char cap at
            # 25 refs and made it the twelfth truncating tool — measured, not
            # guessed (`tests/test_continuation_wiring.py`). A caveat that costs
            # the reader the rows below it is not a caveat that helps. The first
            # clause is the whole warning; `search_knowledge` is where the rest
            # of it lives, which is what each one says anyway.
            lines.append(f"      — {_clip(_flat(qualification), _QUALIFICATION_CHARS)}")
    lines += _overflow("  ", min(len(kpis), _READ_FILE_KPIS), len(kpis), "KPI rows")

    # Placed against the limits it qualifies, not at the end: it is the sentence
    # that stops a workbook cell being cited as the ORIGIN of a BODYE criterion, and
    # a caveat read after the reader has moved on is a caveat nobody applied.
    limits_source = data.get("limits_source")
    if isinstance(limits_source, str) and limits_source:
        lines.append(f"Limits: {_flat(limits_source)}")

    # Next to the limits, because that is where "which workbook is this?" decides
    # whether the coordinates behind them mean anything.
    template = _dict(data.get("template"))
    if template:
        parts = [f"{k.replace('_', ' ')} {template[k]}"
                 for k in ("template_type", "phpp_version", "language")
                 if template.get(k)]
        if parts:
            lines.append("Workbook: " + ", ".join(parts))

    selections = _dict(data.get("active_selections"))
    if selections:
        lines.append("")
        lines.append("Active catalogue selections (which row of each embedded "
                     "catalogue this building is on):")
        # Sorted rather than in payload order: a map has no meaningful order to
        # preserve, and sorting makes the render stable across two equal payloads
        # built by different code paths.
        chosen = sorted(selections, key=str)
        for sheet in chosen[:_READ_FILE_SELECTIONS]:
            entry = _dict(selections[sheet])
            row_no = _num_text(entry.get("row"))
            of_rows = _num_text(entry.get("of_rows"))
            where = (f"row {row_no} of {of_rows}"
                     if row_no is not None and of_rows is not None else "")
            lines.append(f"  {_prose(sheet, _NAME_CHARS) or '?'}: " + _row(
                _cell_text(entry.get("selected")),
                f"({where})" if where else "",
                _field("selector {}", entry.get("selector_named_range")),
            ))
        lines += _overflow("  ", len(chosen[:_READ_FILE_SELECTIONS]), len(chosen),
                           "catalogue selections")

    integrity = _dict(data.get("integrity"))
    graph = _dict(data.get("graph"))
    lines.append("")
    lines.append(f"Integrity: cycles {_count_text(integrity.get('cycles'))}  "
                 f"crashed cells {_count_text(integrity.get('crashed'))}  "
                 f"unresolved names {_count_text(integrity.get('unresolved'))}")
    lines.append(f"Graph: {_count_text(graph.get('cells'))} cells, "
                 f"{_count_text(graph.get('named_ranges'))} named ranges")

    sheets = data.get("sheets")
    if isinstance(sheets, list):
        listing = _listing(sheets, _READ_FILE_SHEETS, "sheets")
        lines.append(f"Sheets ({len(sheets)}): {listing}" if listing else "Sheets: none")
    else:
        lines.append("Sheets: the sheet-level graph did not resolve for this session.")

    return "\n".join(lines)


def _continuation_read_file(args: dict, value: Any) -> dict | None:
    """The one tool here whose producer slices nothing, so every total is exact.

    Read at the line, ``toolkit.read_file`` builds all three lists whole: ``kpis``
    is one row per binding in ``phpp_bridge.kpi_names()`` that this workbook
    actually holds, ``sheets`` is ``phpp_bridge.sheet_meta``'s full node list, and
    ``active_selections`` is one entry per embedded catalogue in
    ``phpp.analysis._CATALOGUES``. Nothing there takes a slice, so the payload's own
    lengths ARE the populations and ``complete`` is provable — which is why this
    tool can say it and ``kpi_breakdown`` cannot.

    Sheet NAMES are counted as rows even though the render prints them as one comma
    list: ``_listing`` drops them past ``_READ_FILE_SHEETS`` exactly as a row cap
    would, and a loss is a loss whatever punctuation it wears.

    ``next_arg`` is always ``None`` and cannot be otherwise: ``read_file``
    advertises one argument, ``file_path``, which selects a workbook rather than a
    quantity of rows.
    """
    data = _dict(value)
    kpis = _list(data.get("kpis"))
    selections = _dict(data.get("active_selections"))
    sheets = data.get("sheets")
    # Not a list at all is `sheet_meta` failing to resolve for the session — the
    # render says so in words. There are no rows, and no rows were lost.
    names = sheets if isinstance(sheets, list) else []
    return _descriptor([
        (min(len(kpis), _READ_FILE_KPIS), len(kpis), len(kpis)),
        (min(len(selections), _READ_FILE_SELECTIONS), len(selections), len(selections)),
        (min(len(names), _READ_FILE_SHEETS), len(names), len(names)),
    ])

def _presentation_cells(args: dict, value: Any) -> dict:
    """``{"card": "cells"}`` — the workbook's own cells, as a table.

    Shared by this module's cell-returning tools. One function and not one per
    tool because they return the same constant: a card names WHICH VIEW a payload
    belongs in, and these payloads belong in the same one. Five copies of one
    sentence is five places for it to drift.

    Pure by construction — it reads neither ``args`` nor ``value`` — and a FRESH
    dict per call, because a module-level constant handed to a caller is a
    contract the caller can rewrite, and this one travels to
    ``events.tool_result`` on the answer path.

    **Unconditional, including on an empty result.** ``CellsView`` renders "no
    cells returned" plus the completeness footer for that payload; ``generic``
    would dump it as raw JSON into a 200px ``<pre>``. And the footer is the point:
    a list that is a SAMPLE has to say so, and two producers cannot say it
    themselves — ``get_node_neighbors`` emits ``reached`` and ``truncated`` as its
    fifth and sixth scalars, past both the collapsed line's four slots and the
    client's 2,000-character slice, while ``locate_concept`` has no truncation
    flag at all and reports the SHOWN count under the name of a found one.
    """
    return {"card": "cells"}


def _presentation_findings(args: dict, value: Any) -> dict:
    """``{"card": "findings"}`` — defects in the FILE, never in the building.

    Pure, and a fresh dict per call, for the reasons the other presentation
    functions in this module give.

    **Not ``compliance``, and that is the whole reason this kind exists.**
    ``compliance`` is pass/fail against a NAMED standard; ``audit_file`` names no
    standard and has no limits. Badging a spreadsheet-integrity defect with the
    building's verdict chip would tell a Passive House consultant that their
    BUILDING fails a standard when what failed is their FILE.

    Why a card rather than the raw payload: ``verdict`` is the LAST of eleven
    top-level keys, so it is the fifth scalar and ``brain._summarise``'s four
    slots never reach it, and at roughly 156 KB about 1% of the payload clears the
    client's 2,000-character slice. The tool's own conclusion is unreachable at
    BOTH levels, and the eight ``rule_findings`` — each carrying a severity and a
    ``fix_suggestion``, which is the thing a reader acts on — are unreachable with
    it.
    """
    return {"card": "findings"}



READ_FILE = register(ToolSpec(
    name="read_file",
    parameters=_parameters("read_file"),
    output_schema=_READ_FILE_SCHEMA,
    render=_render_read_file,
    continuation=_continuation_read_file,
    # `timeout_s` is left undeclared for every tool in this group, deliberately.
    # The wall-clock budget already exists and is DERIVED: `tool_schemas.
    # TOOL_COST_CLASS` prices each of these "cheap" and `brain.CLASS_COST_S` maps
    # a class to seconds through settings the tests repoint. A literal here would
    # be a second, un-tunable source of truth for a number Wave 4 has not yet
    # decided the policy for — and two budgets disagreeing is worse than one.
))


# ── 2. find_cells ─────────────────────────────────────────────────────────────

_FIND_CELLS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["match_count", "returned", "truncated", "scan_capped", "cells", "note"],
    "properties": {
        # A floor, not a total, once `scan_capped` is true — `toolkit.find_cells`
        # stops scanning at 4,000 matches because a bare sheet filter on Climate
        # matches ~160,000 cells.
        "match_count": {"type": "integer"},
        "returned": {"type": "integer"},
        "truncated": {"type": "boolean"},
        "scan_capped": {"type": "boolean"},
        "cells": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["coordinate", "label", "value", "taxonomy",
                             "named_range", "reaches_kpi"],
                "properties": {
                    "coordinate": {"type": "string"},
                    "label": {"type": ["string", "null"]},
                    "value": _CELL_VALUE,
                    "taxonomy": {"type": ["string", "null"]},
                    "named_range": {"type": ["string", "null"]},
                    # null means the KPI reverse cone was unavailable for this
                    # session — which is "we could not judge", and must not read
                    # as "this cell cannot move a KPI".
                    "reaches_kpi": {"type": ["boolean", "null"]},
                },
            },
        },
        "note": {"type": "string"},
    },
}


def _render_find_cells(args: dict, value: Any) -> str:
    """Counts first, rows second, the standing note last.

    ``match_count`` / ``truncated`` / ``scan_capped`` are what tell the model
    whether the list it is looking at is the whole answer. They cost three numbers
    and they are the difference between "there are four such cells" and "there are
    at least four thousand"; the rows are the part worth trimming.
    """
    data = _dict(value)
    cells = _list(data.get("cells"))
    shown = cells[:_FIND_CELLS_ROWS]
    lines = [f"find_cells — {_count_text(data.get('returned'))} of "
             f"{_count_text(data.get('match_count'))} matching cells"]

    flags: list[str] = []
    if data.get("truncated") is True:
        flags.append("the row list is truncated")
    if data.get("scan_capped") is True:
        flags.append("the scan cap was reached, so the match count is a FLOOR, "
                     "not a total")
    # Said once, above the rows, and only about the rows that are actually here:
    # an absent reach note has two causes and they are not the same fact.
    if any(_dict(c).get("reaches_kpi") is None for c in shown):
        flags.append("KPI reachability did not resolve for this session, so an "
                     "absent reach note means unknown, not unreachable")
    if flags:
        lines.append("(" + "; ".join(flags) + ")")

    for cell in shown:
        cell = _dict(cell)
        reaches = cell.get("reaches_kpi")
        lines.append("  " + _row(
            _prose(cell.get("coordinate"), _LABEL_CHARS),
            _quoted(cell.get("label")),
            _reading(cell),
            _prose(cell.get("taxonomy"), _UNIT_CHARS),
            _field("name {}", cell.get("named_range")),
            "reaches a KPI" if reaches is True
            else "no route to any KPI" if reaches is False else "",
        ))
    lines += _overflow("  ", len(shown), len(cells), "returned rows")

    note = _prose(data.get("note"), _NOTE_CHARS)
    if note:
        lines.append(note)
    return "\n".join(lines)


def _continuation_find_cells(args: dict, value: Any) -> dict | None:
    """The tool that already got this right, in the descriptor's own vocabulary.

    ``scan_capped`` is ``toolkit.find_cells``'s own honesty flag: the scan breaks at
    ``_FIND_CELLS_SCAN`` (4,000) matches because a bare sheet filter on Climate
    matches ~160,000 cells, and past that break ``match_count`` is a FLOOR. That is
    ``early_stopped`` exactly, with ``match_count`` as ``scanned`` — the only extent
    the payload records, and a measured one.

    Below the cap ``match_count`` is a TRUE total and is published as one. That
    distinction is worth stating because it is easy to un-fix: at 412 matches
    ``412 >= 4000`` is ``False``, ``scan_capped`` is ``False``, and 412 is the whole
    answer — not a floor.

    ``next_arg`` names ``limit``, which ``find_cells`` advertises, and only when
    raising it would actually put more rows in front of the model: the payload holds
    fewer rows than the render will show AND more matches exist. Once the payload
    already carries ``_FIND_CELLS_ROWS`` rows, a bigger ``limit`` buys refs and not
    text, so it is not offered — an argument that changes nothing the reader sees is
    a false promise, and the honest answer there is a narrower filter, which is not
    a single name-and-value.
    """
    data = _dict(value)
    cells = _list(data.get("cells"))
    present = len(cells)
    matches = _population(data.get("match_count"), present)

    scanned = None
    if data.get("scan_capped") is True:
        counted = _int_or_none(data.get("match_count"))
        scanned = counted if counted is not None and counted >= 0 else None

    more_exist = data.get("truncated") is True or (matches is not None
                                                   and matches > present)
    next_arg = ({"name": "limit", "value": _FIND_CELLS_ROWS}
                if more_exist and present < _FIND_CELLS_ROWS else None)
    return _descriptor([(min(present, _FIND_CELLS_ROWS), present, matches)],
                       scanned=scanned, next_arg=next_arg,
                       also_cut=data.get("truncated") is True)


FIND_CELLS = register(ToolSpec(
    name="find_cells",
    parameters=_parameters("find_cells"),
    output_schema=_FIND_CELLS_SCHEMA,
    render=_render_find_cells,
    continuation=_continuation_find_cells,
    presentation_meta=_presentation_cells,
))


# ── 3. explain_number ─────────────────────────────────────────────────────────

_EXPLAIN_NUMBER_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["target", "value", "label", "formula", "chain", "inputs",
                 "stats", "truncated"],
    "properties": {
        "target": {"type": "string"},
        "value": _CELL_VALUE,
        "label": {"type": ["string", "null"]},
        "formula": {"type": ["string", "null"]},
        # `derivation.narrate` — one indented line per node, causal order.
        "chain": {"type": "array", "items": {"type": "string"}},
        "inputs": {"type": "array", "items": _CHAIN_NODE},
        # Present only when the chain's leaves sit inside a collapsed table
        # (`toolkit._mediated_continuation`), which is a WEAKER claim than a
        # formula edge and is therefore reported apart from the chain, never
        # merged into it.
        "beyond_the_formula_edges": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["leaf", "collapsed_range"],
                "properties": {"leaf": {"type": "string"},
                               "collapsed_range": {"type": "string"}},
            },
        },
        "beyond_note": {"type": "string"},
        "stats": {
            "type": "object",
            "additionalProperties": False,
            "required": ["node_count", "edge_count", "depth_reached",
                         "input_count", "depth_limit"],
            "properties": {"node_count": {"type": "integer"},
                           "edge_count": {"type": "integer"},
                           "depth_reached": {"type": "integer"},
                           "input_count": {"type": "integer"},
                           "depth_limit": {"type": "integer"}},
        },
        "truncated": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["depth", "shown", "total", "omitted"],
                "properties": {"depth": {"type": "integer"},
                               "shown": {"type": "integer"},
                               "total": {"type": "integer"},
                               "omitted": {"type": "integer"}},
            },
        },
        # NOT required: `brain._tool_message` strips it (`VIEW_ONLY_KEYS`) before
        # the payload is budgeted, so the render is handed a value without it on
        # the live path and with it everywhere else. The render never prints it —
        # it is the UI inspector's full sub-graph, not context.
        "graph_view": {
            "type": "object",
            "additionalProperties": False,
            "required": ["nodes", "edges"],
            "properties": {
                "nodes": {"type": "array", "items": _CHAIN_NODE},
                "edges": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["from", "to"],
                        "properties": {"from": {"type": "string"},
                                       "to": {"type": "string"}},
                    },
                },
            },
        },
    },
}


def _chain_line(text: Any) -> str:
    """One narrated chain line, kept on one line WITH its indent.

    The leading spaces are the causal depth — that is the whole information
    content of the layout — so they are measured and restored around the flatten,
    rather than lost to a plain ``strip``.
    """
    if not isinstance(text, str):
        return ""
    indent = text[:len(text) - len(text.lstrip(" "))]
    return _clip(indent + _flat(text), _CHAIN_LINE_CHARS)


#: The scope of the input list, stated every time it is printed — including when it
#: is EMPTY, which is when the omission used to read loudest.
#:
#: Measured 2026-08-30 against the reference EN V10.6 cache: the plain reverse cone
#: of ``Verification!I36`` reaches 45 nodes and exactly 3 leaf inputs — a heat
#: capacity constant, a stray ``")  *"`` multiplier and ``Areas!N8`` — while the
#: U-values, areas, airtightness and heat recovery that set the heating demand sit
#: on the far side of two collapsed Areas tables. The figure this tool returns is
#: engine-derived and exact; the sentence about where it comes from was not, and a
#: false cause is the more expensive of the two errors because an engineer acts on
#: it. Hence the wording below, and hence no phrase in this render that a reader
#: could take for a complete list of causes.
_EXPLAIN_SCOPE_HEAD = (
    "scope: every row above says how it was reached. A FORMULA EDGE row is a "
    "dependency the compiled graph proves. The other rows are inferences, not "
    "proven edges: the graph carries no cell-to-range membership edges, so a "
    "collapsed range's members are resolved GEOMETRICALLY, and `in table X` means "
    "this cell sits inside X while `downstream of X` means the walk reached it "
    "from a cell that does. Neither is a proof that it sets this number. Ranges "
    "too large to open are named as boundaries and never entered, so a cell "
    "inside one can set this number without appearing above at all."
)
#: Said only when a boundary was actually named. The sentence refers to a list, so
#: printing it beside no list would be a second false claim — and on
#: runs out before the payload is built.
_EXPLAIN_SCOPE_NAMED = (
    " The collapsed tables listed above are the ones this chain happened to reach,"
    " never a complete boundary."
)
_EXPLAIN_SCOPE_TAIL = (
    " Read this as a reachability result and not as the list of causes —"
    " find_levers ranks what can move this number, evaluate_change settles by how"
    " much."
)


def _explain_scope(named: bool) -> str:
    """The scope sentence, with its middle clause only when there is a list.

    The clause refers to "the collapsed tables listed above". Printing it beside no
    list would be a second false claim, and on ``Verification!I40`` there is no
    list — ``narrate``'s per-layer limit drops that chain's table lines before the
    payload exists.
    """
    return (_EXPLAIN_SCOPE_HEAD
            + (_EXPLAIN_SCOPE_NAMED if named else "")
            + _EXPLAIN_SCOPE_TAIL)


def _boundary_tables(data: Mapping) -> list[str]:
    """Collapsed ranges the walk could NOT open, in the order it met them.

    The walk now ENTERS a table it can open (``derivation.py``), so what this
    publishes is the residue: ranges too large or too costly for the member gate.
    The sentence that stood here said the walk "ends AT the table and never inside
    it" — the same false claim, in the same file, that failed a review round, and
    it cited a module whose own docstring contradicts it.

    Naming them is what turns a silent stop into a boundary a reader can ask about;
    a boundary hidden is a completeness claim the walk cannot support. It is never a
    total, for the reason the scope sentence gives when a list exists.

    runs out, and until this existed the render named none of them: ``is_input`` is
    "no formula AND not a range", so a table can never reach ``inputs``, and
    ``graph_view`` — the only place ``derive``'s full node list survives into the
    payload — is stripped by ``brain._tool_message`` (``VIEW_ONLY_KEYS``) before any
    render is called. **Reading ``graph_view`` here is therefore not an option**:
    it would make this render say one thing under test and something shorter in
    production, which is exactly what
    ``test_explain_number_never_prints_the_ui_only_subgraph`` exists to forbid.

    So two sources, in order, deduplicated on the coordinate:

    * an ``inputs`` row flagged ``is_table`` — structured, and empty on today's
      executor for the reason above. It is read FIRST so that widening what
      ``derive`` returns needs no change here, and so that a widened payload's
      label and depth are the ones printed;
    * a ``chain`` line carrying ``derivation.narrate``'s ``[table]`` marker — the
      only one of the two that survives to the live path today.

    Read from the RAW ``chain`` list rather than from the lines the render shows.
    Measured on the reference workbook: ``Verification!I37``'s chain names three
    collapsed tables and two of them sit past ``_EXPLAIN_CHAIN_LINES``, so a
    boundary assembled out of the rendered slice would have silently lost two of
    three — and ``Verification!I40``'s two are dropped by ``narrate``'s own
    per-layer limit and cannot be recovered from this payload at all.

    Which is why the caller prints a COUNT and never a total, and why an empty
    result prints nothing rather than "0 collapsed tables": what a payload does not
    carry, this cannot see, and "none seen" and "none there" are different facts.
    """
    out: list[dict] = []
    seen: set[str] = set()

    def _keep(coord: Any, node: dict | None = None) -> None:
        text = _flat(coord) if isinstance(coord, str) else ""
        # A collapsed range is `Sheet!A1:Z99`. Both marks are required so that a
        # plain cell — `Heating load!Q91`, whose sheet name carries a space — and
        # any stray fragment can never be published as a table boundary.
        if "!" not in text or ":" not in text or text in seen:
            return
        seen.add(text)
        row = dict(node) if isinstance(node, dict) else {}
        row["coordinate"] = text
        out.append(row)

    for node in _list(data.get("inputs")):
        node = _dict(node)
        if node.get("is_table") is True:
            _keep(node.get("coordinate"), node)

    for text in _list(data.get("chain")):
        if not isinstance(text, str):
            continue
        stripped = text.strip()
        if not stripped.endswith(_TABLE_MARK):
            continue
        # `narrate` emits `coordinate [“label”] [= value] [table]`. Split on the
        # LABEL's opening quote rather than on whitespace: a PHPP sheet name
        # legitimately contains a space (`Annual heating`, `Heating load`), and a
        # `split(" ")[0]` would publish `Annual` as a coordinate.
        head = stripped[:-len(_TABLE_MARK)].rstrip()
        _keep(head.split("“", 1)[0].rstrip())

    return out


# `\d`, not `\\d`. Written with a doubled backslash inside a RAW string this
# asked for a LITERAL BACKSLASH before the digits, so it matched nothing:
# `_RANGE_RE.match("Climate!DR242:DR1473")` was `None`, `_via_label` returned on
# its first line, and `in table X` was DEAD CODE no input could reach.
#
# The falsification meant to catch this read "\'in table X\' rows NOT inside X: 0"
# -- vacuously true, because there were no such rows at all. A check that cannot
# REACH the code it guards is indistinguishable from one that passes; R3's escaped
# mutant taught the same lesson in the same session, and this is the second time.
_RANGE_RE = re.compile(r"^(?P<sheet>.*)!(?P<c1>[A-Z]+)(?P<r1>\d+):(?P<c2>[A-Z]+)(?P<r2>\d+)$")
_COORD_RE = re.compile(r"^(?P<sheet>.*)!(?P<col>[A-Z]+)(?P<row>\d+)$")


def _col_num(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _via_label(coordinate: Any, via_range: Any) -> str:
    """``in table X`` for a member of X, ``downstream of X`` for anything else.

    ONE ROW, ONE CLAIM, and the distinction is not pedantry. ``derive`` tags an
    admitted member ``via_range`` and then PROPAGATES that tag along real formula
    edges out of it, so a tagged row may be a member of the range or merely
    reachable from one. The first render of this section printed ``via table X``
    for both and let a scope paragraph say the members were "resolved
    geometrically" — which review measured to be **false of 11 of the 13 rows**,
    and of **12 of 12** on ``Verification!I40``: ``Areas!M100`` claimed
    ``Areas!BJ34:BJ141``, a single column BJ that does not contain column M.

    That is the same defect this whole round exists to close — a specific,
    checkable, false claim — reintroduced one heading up by the fix for it. The
    containment is cheap to compute and the two statements are different, so the
    row makes the one that is true of itself.
    """
    rng, coord = _RANGE_RE.match(str(via_range or "")), _COORD_RE.match(str(coordinate or ""))
    if not rng or not coord or rng.group("sheet") != coord.group("sheet"):
        return _field("downstream of {}", via_range)
    col, row = _col_num(coord.group("col")), int(coord.group("row"))
    inside = (_col_num(rng.group("c1")) <= col <= _col_num(rng.group("c2"))
              and int(rng.group("r1")) <= row <= int(rng.group("r2")))
    return _field("in table {}" if inside else "downstream of {}", via_range)


def _render_explain_number(args: dict, value: Any) -> str:
    """The number, its formula, then the CHAIN — which is the answer, not a garnish.

    A derivation that keeps ``= 80.9877408`` and drops the path to it has kept the
    least useful half: the model already had the number, it called this tool for
    the route. So the chain lines outrank the leaf inputs, and the leaf inputs
    outrank the collapsed-table continuation.

    What the leaf inputs are NOT is the set of things this number depends on, and
    this render used to say they were: *"inputs the chain rests on (3 listed of 3
    found)"*. "Rests on" is a causal claim about the workbook; the list is a
    reachability result about one graph traversal, and on the reference file the
    two differ so far apart that the sentence is simply false (see
    ``_explain_scope``). Three changes follow from that, and none of them moves a
    figure: the heading names the MECHANISM, the collapsed tables the walk stopped
    at are printed as the boundary they are (``_boundary_tables``), and the scope
    is stated even — especially — when the input list is empty, where the old
    render left a heading with nothing under it and let the reader supply the
    conclusion.
    """
    data = _dict(value)
    stats = _dict(data.get("stats"))
    lines = ["explain_number — " + _row(
        _prose(data.get("target"), _NAME_CHARS) or "(no target)",
        _quoted(data.get("label")),
        # `explain_number`'s payload carries no unit for the root, so `_reading`
        # prints the figure alone rather than an empty slot.
        _reading(data),
    )]

    formula = _prose(data.get("formula"), _FORMULA_CHARS)
    # "holds none" and not "is an input": the first is what the payload says, the
    # second is a conclusion about the workbook — and a collapsed table node also
    # arrives here with no formula.
    lines.append(f"formula: {formula}" if formula
                 else "formula: this cell holds none")

    chain = _list(data.get("chain"))
    lines.append("")
    lines.append(
        f"chain ({len(chain)} lines, {_count_text(stats.get('node_count'))} cells, "
        f"{_count_text(stats.get('edge_count'))} edges, "
        f"depth {_count_text(stats.get('depth_reached'))} of "
        f"{_count_text(stats.get('depth_limit'))}, "
        f"{_count_text(stats.get('input_count'))} inputs):")
    for text in chain[:_EXPLAIN_CHAIN_LINES]:
        rendered = _chain_line(text)
        if rendered:
            lines.append("  " + rendered)
    lines += _overflow("  ", min(len(chain), _EXPLAIN_CHAIN_LINES), len(chain),
                       "chain lines")

    # Every truncation the walk itself made, named. `derivation.derive` caps each
    # layer at 24 and the whole chain at 300 nodes; a chain that silently stopped
    # at a wide SUM would read as a complete derivation.
    cuts = _list(data.get("truncated"))
    for cut in cuts[:_EXPLAIN_TRUNCATIONS]:
        cut = _dict(cut)
        lines.append("  walk truncated: " + _row(
            f"depth {_count_text(cut.get('depth'))}",
            f"showed {_count_text(cut.get('shown'))} of {_count_text(cut.get('total'))}",
            f"({_count_text(cut.get('omitted'))} omitted)",
        ))
    lines += _overflow("  ", min(len(cuts), _EXPLAIN_TRUNCATIONS), len(cuts),
                       "truncated layers")

    inputs = _list(data.get("inputs"))
    lines.append("")

    # SPLIT BY PROVENANCE, and the split is the point of this whole section.
    #
    # This heading used to read "inputs reached through formula edges" over a list
    # that had stopped being one. Review measured `Verification!I37` at the tool's
    # own default depth: 7 rows listed, and FIVE of them were not reachable by any
    # formula edge -- `Climate!DR955` and `Climate!DO955` have ZERO edges of any
    # kind in the whole 1,415,930-edge graph, so one `networkx.has_path` call
    # falsified the heading per row. Making the heading precise while the list
    # widened turned a vague false claim into a specific, checkable, false one,
    # which is worse.
    #
    # `derive` tags every opened member `via: "table"` with the range it came from.
    # That tag is the entire reason materialising 6,109,910 membership edges was
    # rejected: `analysis.py` distinguishes `exact | table | joined` so an
    # inference is LABELLED as an inference, and a flat list of both kinds is
    # exactly the flattening that rejection was protecting against. The tag
    # reached no reader until here.
    proven = [n for n in (_dict(x) for x in inputs) if not isinstance(n.get("via"), str) or not n.get("via").strip()]
    opened = [n for n in (_dict(x) for x in inputs) if isinstance(n.get("via"), str) and n.get("via").strip()]

    def _input_rows(group, budget):
        # ONE budget across BOTH sections, spent in order.
        #
        # This gave each section `_EXPLAIN_INPUTS` while the heading, the overflow
        # line and the continuation each counted something else — three numbers on
        # one page from three denominators. Measured on `Verification!I40`: 24 rows
        # printed of 25, the overflow declaring "(+9 more)" when the truth was +1,
        # `shown` reporting 60 against 68 rows, and the heading reading "17 listed
        # of 32 found" over 16 printed rows. Every one of the three was wrong, and
        # they were wrong in different directions.
        out = []
        for node in group[:max(0, budget)]:
            out.append("  " + _row(
                _prose(node.get("coordinate"), _LABEL_CHARS),
                _quoted(node.get("label")),
                _reading(node),
                f"depth {_count_text(node.get('depth'))}"
                if node.get("depth") is not None else "",
                _field("name {}", node.get("named_range")),
                _via_label(node.get("coordinate"), node.get("via_range")),
                "[table]" if node.get("is_table") is True else "",
            ))
        return out

    proven_rows = _input_rows(proven, _EXPLAIN_INPUTS)
    opened_rows = _input_rows(opened, _EXPLAIN_INPUTS - len(proven_rows))
    shown_rows = len(proven_rows) + len(opened_rows)

    lines.append(f"inputs reached through formula edges ({len(proven_rows)} listed of "
                 f"{_count_text(stats.get('input_count'))} found in total):")
    lines += proven_rows
    if not proven_rows and opened_rows:
        lines.append("  (none — every input below was reached by opening a table)")
    if opened_rows:
        lines.append("")
        lines.append(f"inputs reached ONLY by opening a collapsed table "
                     f"({len(opened_rows)} listed) — an inference, not a proven edge:")
        lines += opened_rows
    # A heading with nothing under it is where a reader supplies their own
    # conclusion, and on `Verification!I55` — 82 cells, 0 leaf inputs, measured —
    # that is exactly what the old render printed. Said only when the payload
    # PROVES the emptiness: an empty list beside a non-zero `input_count` is a
    # slice, and the heading has already reported it as one.
    if not inputs and _population(stats.get("input_count"), 0) == 0:
        lines.append("  (none — this walk reached no leaf cell at all)")
    lines += _overflow("  ", shown_rows, len(inputs), "listed inputs")

    # Where the walk STOPPED. `derive` keeps a collapsed range as a leaf, so these
    # nodes are the edge of everything above them, and naming them is what turns a
    # silent stop into a boundary the reader can ask about. Never a total — see
    # `_boundary_tables` — so this is a count of what was named, and nothing at all
    # when none was.
    tables = _boundary_tables(data)
    if tables:
        lines.append("")
        lines.append("the walk STOPPED at these collapsed tables "
                     f"({len(tables)} named in this chain, not a complete boundary):")
        for node in tables[:_EXPLAIN_BOUNDARIES]:
            lines.append("  " + _row(
                _prose(node.get("coordinate"), _LABEL_CHARS),
                _quoted(node.get("label")),
                f"depth {_count_text(node.get('depth'))}"
                if node.get("depth") is not None else "",
            ))
        lines += _overflow("  ", min(len(tables), _EXPLAIN_BOUNDARIES), len(tables),
                           "collapsed tables")

    lines.append("")
    lines.append(_explain_scope(bool(tables)))

    beyond = _list(data.get("beyond_the_formula_edges"))
    if beyond:
        lines.append("")
        lines.append(f"beyond the formula edges ({len(beyond)}):")
        for entry in beyond[:_EXPLAIN_BEYOND]:
            entry = _dict(entry)
            lines.append("  " + _row(
                _prose(entry.get("leaf"), _LABEL_CHARS),
                "sits inside",
                _prose(entry.get("collapsed_range"), _NAME_CHARS),
            ))
        lines += _overflow("  ", min(len(beyond), _EXPLAIN_BEYOND), len(beyond),
                           "collapsed ranges")
    note = _prose(data.get("beyond_note"), _NOTE_CHARS)
    if note:
        lines.append(note)

    return "\n".join(lines)


def _continuation_explain_number(args: dict, value: Any) -> dict | None:
    """``truncated`` is LAYER-LOCAL, so the global total is ``None``. Always.

    ``truncated`` reads ``{"depth": 2, "shown": 24, "total": 61}`` and every one of
    those numbers is honest about ONE layer of the backward walk. None of them is a
    statement about the cone: ``derivation.derive`` cuts each layer at
    ``_LAYER_CAP`` and never enumerates what it did not walk into, so how many cells
    ultimately feed this number is a quantity nobody in this payload measured.
    Summing the layer totals would produce a plausible figure with no measurement
    behind it, which is the failure this contract is named after. So a cut walk is
    ``early_stopped`` with ``total: None``, and ``scanned`` is ``stats.node_count``
    — the nodes the walk did keep, which is exactly "how far it got".

    Three independent ways the walk can be cut, and all three are read from
    structured fields rather than guessed:

    * a layer overflowed ``_LAYER_CAP`` — ``truncated`` is non-empty;
    * the walk reached its depth ceiling — ``depth_reached >= depth_limit``. This is
      counted as a cut even though it can also mean the cone simply ended there:
      the payload cannot distinguish them, and of the two readings only "it was cut"
      is safe to be wrong about;
    * the walk filled ``_EXPLAIN_NODE_CAP`` nodes.

    When none of the three fired, the walk IS the whole cone and the totals are
    exact. ``stats.node_count`` is then the number of chain lines that exist:
    ``derivation.narrate`` emits one line per node of ``layers``, whose members are
    exactly ``kept``, and caps each layer at 12 — so ``len(chain) < node_count``
    means the NARRATOR dropped lines, which no field flags and which would otherwise
    render as a complete derivation. ``stats.input_count`` is the true input count
    behind the executor's own ``inputs[:25]`` slice.

    ``next_arg`` names ``depth``, which ``explain_number`` advertises, and only when
    the depth ceiling is what stopped the walk and there is ceiling left to ask for.
    A layer cut is not offered a deeper walk: more depth does not widen a layer.
    """
    data = _dict(value)
    stats = _dict(data.get("stats"))
    node_count = _int_or_none(stats.get("node_count"))
    depth_reached = _int_or_none(stats.get("depth_reached"))
    depth_limit = _int_or_none(stats.get("depth_limit"))

    chain = _list(data.get("chain"))
    # Counted through `_chain_line`, the same call the render makes: a line the
    # render skips is a line the model never sees, and `shown` is a statement about
    # what went into the render and not about what was offered to it.
    chain_shown = sum(1 for text in chain[:_EXPLAIN_CHAIN_LINES] if _chain_line(text))
    cuts = _list(data.get("truncated"))
    inputs = _list(data.get("inputs"))
    beyond = _list(data.get("beyond_the_formula_edges"))

    # The boundary section IS a fifth part, and why is worth stating because the
    # opposite is tempting: it is a VIEW over `chain` and `inputs`, both counted
    # above, so counting it again looks like double-counting. It is not. `shown` is
    # defined as the rows the render PUT ON THE PAGE — not as the payload entries it
    # consumed — and those rows are on the page; `tests/test_tool_specs_file_reading`
    # asserts exactly that equality against the rendered text. `present` and
    # `population` are the deduplicated row count itself, so this part can report a
    # CUT only through its own `_EXPLAIN_BOUNDARIES` overrun and can never restate a
    # loss the chain part already carries.
    tables = _boundary_tables(data)
    parts = [
        (chain_shown, len(chain), _population(node_count, len(chain))),
        (min(len(cuts), _EXPLAIN_TRUNCATIONS), len(cuts), len(cuts)),
        (min(len(inputs), _EXPLAIN_INPUTS), len(inputs),
         _population(stats.get("input_count"), len(inputs))),
        (min(len(tables), _EXPLAIN_BOUNDARIES), len(tables), len(tables)),
        (min(len(beyond), _EXPLAIN_BEYOND), len(beyond), len(beyond)),
    ]

    hit_depth = (depth_reached is not None and depth_limit is not None
                 and depth_reached >= depth_limit)
    walk_cut = bool(cuts) or hit_depth or (node_count is not None
                                           and node_count >= _EXPLAIN_NODE_CAP)
    # A cut walk with no node count is a cut nobody measured: it cannot be
    # `early_stopped`, because that basis owes a `scanned` figure, so it falls
    # through to the ordinary arithmetic with `also_cut` carrying the fact.
    scanned = node_count if walk_cut and node_count is not None and node_count >= 0 else None
    next_arg = ({"name": "depth", "value": _EXPLAIN_MAX_DEPTH}
                if hit_depth and depth_limit < _EXPLAIN_MAX_DEPTH else None)
    return _descriptor(parts, scanned=scanned, next_arg=next_arg, also_cut=walk_cut)


EXPLAIN_NUMBER = register(ToolSpec(
    name="explain_number",
    parameters=_parameters("explain_number"),
    output_schema=_EXPLAIN_NUMBER_SCHEMA,
    render=_render_explain_number,
    continuation=_continuation_explain_number,
))


# ── 4. kpi_breakdown ──────────────────────────────────────────────────────────

_BREAKDOWN_CONTRIBUTOR: dict = {
    "type": "object",
    # `toolkit._breakdown_row` drops every key whose value is None or [], and
    # `_fit_groups` pops `inputs` off rows the payload budget could not carry, so
    # `coordinate` is the only one always present.
    "additionalProperties": False,
    "required": ["coordinate"],
    "properties": {
        "coordinate": {"type": "string"},
        "label": {"type": "string"},
        "value": _CELL_VALUE,
        "unit": {"type": "string"},
        # Rounded to 4 dp BY THE EXECUTOR and declared derived in its evidence:
        # contributor value / group total, both cells of this workbook.
        "share": {"type": "number"},
        "inputs": {
            "type": "array",
            "items": {
                "type": "object",
                # Every key is dropped when None (`toolkit._breakdown_row`), so a
                # row of inputs can legitimately arrive holding only a value.
                "additionalProperties": False,
                "properties": {
                    "coordinate": {"type": "string"},
                    "header": {"type": "string"},
                    "value": _CELL_VALUE,
                    "unit": {"type": "string"},
                },
            },
        },
    },
}

_KPI_BREAKDOWN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "target", "normalizer", "group_count", "totals",
                 "method", "notes", "groups"],
    "properties": {
        "note": {"type": "string"},
        # The head minus its formula (`toolkit.kpi_breakdown`).
        "target": {
            "type": "object",
            "additionalProperties": False,
            "required": ["coordinate", "label", "value", "unit"],
            "properties": {"coordinate": {"type": "string"},
                           "label": {"type": ["string", "null"]},
                           "value": _CELL_VALUE,
                           "unit": {"type": ["string", "null"]}},
        },
        "normalizer": {**_CELL_BRIEF, "type": ["object", "null"]},
        "group_count": {"type": "integer"},
        # Present exactly when `groups` is empty. `additionalProperties: False`
        # rejected it, which is the SAME defect this round fixed for `_CHAIN_NODE`
        # -- shipped again one function over, in the same file, in the same round.
        # DECLARED FROM WHAT THE PRODUCER EMITS, not from its docstring.
        #
        # The first version of this block was written from `kpi_breakdown`'s own
        # doc-comment, which lists the keys but not their types, and got two of the
        # six wrong: `blocked_at` is an ARRAY of cell briefs (not a coordinate
        # string) and `searched` is an OBJECT of four counters (not an integer). The
        # payload still failed its own schema, one violation swapped for two, and
        # the test that caught it is the one this round wrote red on purpose.
        #
        # Measured by driving `KB.kpi_breakdown` on the overheating fixture and
        # printing the record key by key:
        #   reason        str   "unrecognised_aggregation"
        #   message       str   "no populated contributor table was reached …"
        #   recognises    list  ["SUM(<range>)", "<cell>+<cell>+… at the top level"]
        #   blocked_at    list  [{coordinate, label, value, …}]
        #   blocked_count int   1
        #   searched      dict  {visited, max_depth, node_cap_hit, cut_at_max_depth}
        "undecomposed": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "reason": {"type": "string"},
                "message": {"type": "string"},
                "recognises": {"type": "array", "items": {"type": "string"}},
                # NOT `_CELL_BRIEF` -- reused by proximity first, and it requires
                # `unit`, which these entries do not carry. Printed key by key from
                # the real record instead. Three schema attempts in one sitting,
                # each written from something ADJACENT to the producer rather than
                # from the producer: the docstring, then the neighbouring shape.
                "blocked_at": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "coordinate": {"type": "string"},
                            "label": {"type": ["string", "null"]},
                            "value": _CELL_VALUE,
                            "depth": {"type": "integer"},
                            "reason": {"type": "string"},
                            "payload": {"type": ["string", "null"]},
                            "functions": {"type": "array",
                                          "items": {"type": "string"}},
                            "ranges": {"type": "array",
                                       "items": {"type": "string"}},
                            "cells": {"type": ["integer", "null"]},
                        },
                    },
                },
                "blocked_count": {"type": "integer"},
                "searched": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "visited": {"type": "integer"},
                        "max_depth": {"type": "integer"},
                        "node_cap_hit": {"type": "boolean"},
                        "cut_at_max_depth": {"type": "integer"},
                    },
                },
            },
        },
        # Snapshotted BEFORE the tables are trimmed, so it names every table found
        # — including one the payload budget dropped.
        "totals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["coordinate"],
                "properties": {"coordinate": {"type": "string"},
                               "label": {"type": "string"},
                               "total": {"type": ["number", "string", "boolean"]},
                               "unit": {"type": "string"},
                               "row_count": {"type": "integer"},
                               "over_time_series": {"type": "boolean"}},
            },
        },
        "method": {"type": "string"},
        "notes": {"type": "array", "items": {"type": "string"}},
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                # Every key but `coordinate` and `contributors` is dropped when
                # None (`toolkit.kpi_breakdown`); `truncated` is dropped when
                # False, so its presence alone means "there were more rows".
                "additionalProperties": False,
                "required": ["coordinate", "contributors"],
                "properties": {
                    "coordinate": {"type": "string"},
                    "label": {"type": "string"},
                    "total": {"type": ["number", "string", "boolean"]},
                    "unit": {"type": "string"},
                    "row_count": {"type": "integer"},
                    "truncated": {"type": "boolean"},
                    "omitted_total": {"type": "number"},
                    "over_time_series": {"type": "boolean"},
                    # The route from the KPI down to this table — the derivation
                    # half of a breakdown.
                    "path": {"type": "array", "items": {"type": "string"}},
                    "contributors": {"type": "array",
                                     "items": _BREAKDOWN_CONTRIBUTOR},
                },
            },
        },
    },
}


def _group_heading(group: dict) -> str:
    shown = len(_list(group.get("contributors")))
    row_count = group.get("row_count")
    rows = (f"({shown} of {_count_text(row_count)} rows)"
            if isinstance(row_count, int) and not isinstance(row_count, bool)
            else f"({shown} rows)")
    omitted = _num_text(group.get("omitted_total"))
    return _row(
        f"[{_prose(group.get('coordinate'), _LABEL_CHARS)}]",
        _quoted(group.get("label")),
        _reading(group, "total", prefix="total") if "total" in group else "",
        rows,
        f"omitted rows total {omitted}" if omitted is not None else "",
        "over-time series (a decomposition of WHEN, not of what contributes)"
        if group.get("over_time_series") is True else "",
    )


def _render_kpi_breakdown(args: dict, value: Any) -> str:
    """Target, normaliser, the headline split, then the tables.

    ``totals`` goes above ``groups`` for the reason the executor snapshots it
    before trimming: it is the only field that names every table that was FOUND,
    so a result whose last table was dropped still says the table existed and how
    to ask for it. Inside a table, ``path`` precedes the rows — it is the
    derivation, and CLAUDE.md records what a decomposition without its route is
    worth.
    """
    data = _dict(value)
    target = _dict(data.get("target"))
    lines = ["kpi_breakdown — " + _row(
        _prose(target.get("coordinate"), _NAME_CHARS) or "(no target)",
        _quoted(target.get("label")),
        _reading(target),
    )]

    normalizer = _dict(data.get("normalizer"))
    if normalizer:
        lines.append("normaliser (what divides this KPI into its unit): " + _row(
            _prose(normalizer.get("coordinate"), _LABEL_CHARS),
            _quoted(normalizer.get("label")),
            _reading(normalizer),
        ))

    note = _prose(data.get("note"), _NOTE_CHARS)
    if note:
        lines.append(note)

    totals = _list(data.get("totals"))
    lines.append("")
    lines.append(f"totals — every table found "
                 f"({_count_text(data.get('group_count'))}):")
    for entry in totals[:_BREAKDOWN_TOTALS]:
        entry = _dict(entry)
        row_count = _num_text(entry.get("row_count"))
        lines.append("  " + _row(
            _prose(entry.get("coordinate"), _LABEL_CHARS),
            _quoted(entry.get("label")),
            _reading(entry, "total") if "total" in entry else "",
            f"{row_count} rows" if row_count is not None else "",
            "over-time series" if entry.get("over_time_series") is True else "",
        ))
    lines += _overflow("  ", min(len(totals), _BREAKDOWN_TOTALS), len(totals),
                       "table totals")

    groups = _list(data.get("groups"))
    for group in groups[:_BREAKDOWN_TABLES]:
        group = _dict(group)
        lines.append("")
        lines.append(_group_heading(group))
        path = [_prose(p, _LABEL_CHARS) for p in _list(group.get("path"))]
        path = [p for p in path if p][:_BREAKDOWN_PATH]
        if path:
            lines.append("  path: " + " › ".join(path))
        rows = _list(group.get("contributors"))
        for row in rows[:_BREAKDOWN_ROWS]:
            row = _dict(row)
            share = _num_text(row.get("share"))
            lines.append("  " + _row(
                _prose(row.get("coordinate"), _LABEL_CHARS),
                _quoted(row.get("label")),
                _reading(row),
                f"share {share}" if share is not None else "",
            ))
            for src in _list(row.get("inputs"))[:_BREAKDOWN_INPUTS]:
                src = _dict(src)
                lines.append("      " + _row(
                    _prose(src.get("coordinate"), _LABEL_CHARS),
                    _prose(src.get("header"), _LABEL_CHARS),
                    _reading(src),
                ))
        lines += _overflow("  ", min(len(rows), _BREAKDOWN_ROWS), len(rows),
                           "contributor rows")
    lines += _overflow("", min(len(groups), _BREAKDOWN_TABLES), len(groups),
                       "tables — see totals above for what they are")

    notes = [_prose(n, _NOTE_CHARS) for n in _list(data.get("notes"))]
    notes = [n for n in notes if n]
    if notes:
        lines.append("")
        lines.append("notes:")
        lines += [f"  - {n}" for n in notes[:_BREAKDOWN_NOTES]]
        lines += _overflow("  ", min(len(notes), _BREAKDOWN_NOTES), len(notes), "notes")

    method = _prose(data.get("method"), _NOTE_CHARS)
    if method:
        lines.append(f"method: {method}")
    return "\n".join(lines)


def _continuation_kpi_breakdown(args: dict, value: Any) -> dict | None:
    """``group_count`` counts SURVIVORS, so it is a total only when it provably is.

    ``kpi_breakdown.kpi_breakdown`` ranks the aggregation tables it found and then
    writes ``kept = kept[:max_groups]``; ``toolkit`` builds ``totals`` from what
    survived that slice and publishes ``group_count = len(totals)``. Read at the
    line, that figure counts the tables that got through a cut, not the tables that
    exist — the shape this contract is written against.

    It is nonetheless recoverable, and the recovery is why a continuation takes
    ``args``: the slice can only have fired if ``group_count`` reached the ceiling
    the CALLER asked for. ``group_count < max_groups`` proves it did not, and then
    ``group_count`` is a true count of tables and each ``totals`` row's
    ``row_count`` — snapshotted before ``_fit_groups`` drops whole tables — is a
    true count of that table's rows, including the tables the payload no longer
    carries. At the ceiling nothing is knowable and every one of those populations
    is ``None``.

    ``complete`` is never claimed here, and this is the one tool in the group that
    refuses it. Its walk stops at ``kpi_breakdown.NODE_CAP`` and reports that only
    as an English sentence in ``notes``; a descriptor that string-matched prose to
    decide whether a result was whole would go quietly wrong the day the sentence is
    reworded. So when nothing observable was cut, this returns ``None`` and asserts
    nothing at all.

    ``next_arg`` prefers ``max_groups`` over ``max_rows``: a missing TABLE loses a
    whole category of contribution, while missing rows lose the tail of a category
    the reader can already see — and ``totals`` still names the missing table, so
    the model knows what it is asking for.
    """
    data = _dict(value)
    totals = _list(data.get("totals"))
    groups = _list(data.get("groups"))
    max_groups = _clamped_arg(args, "max_groups", _BREAKDOWN_MAX_GROUPS_ARG,
                              1, _BREAKDOWN_MAX_GROUPS_ARG)
    max_rows = _clamped_arg(args, "max_rows", _BREAKDOWN_MAX_ROWS_ARG,
                            1, _BREAKDOWN_MAX_ROWS_ARG)

    found = _int_or_none(data.get("group_count"))
    tables_may_be_short = found is None or found >= max_groups

    shown_groups = [_dict(g) for g in groups[:_BREAKDOWN_TABLES]]
    rows_present = 0
    rows_shown = 0
    rows_cut = False
    for group in shown_groups:
        contributors = _list(group.get("contributors"))
        rows_present += len(contributors)
        rows_shown += min(len(contributors), _BREAKDOWN_ROWS)
        held = _int_or_none(group.get("row_count"))
        # `truncated` is dropped from the payload when False, so its presence alone
        # means the producer left rows out — a fact worth reading even when
        # `row_count` is missing and the arithmetic cannot see the loss.
        if group.get("truncated") is True or (held is not None
                                              and held > len(contributors)):
            rows_cut = True

    row_counts = [_int_or_none(_dict(entry).get("row_count")) for entry in totals]
    rows_population: int | None = None
    if not tables_may_be_short and row_counts and all(c is not None for c in row_counts):
        summed = sum(row_counts)
        rows_population = summed if summed >= rows_present else None

    parts = [
        (min(len(totals), _BREAKDOWN_TOTALS), len(totals),
         None if tables_may_be_short else len(totals)),
        (len(shown_groups), len(groups),
         None if tables_may_be_short else _population(found, len(groups))),
        (rows_shown, rows_present, rows_population),
    ]

    next_arg: dict | None = None
    if tables_may_be_short and max_groups < _BREAKDOWN_MAX_GROUPS_ARG:
        next_arg = {"name": "max_groups", "value": _BREAKDOWN_MAX_GROUPS_ARG}
    elif rows_cut and max_rows < _BREAKDOWN_MAX_ROWS_ARG:
        next_arg = {"name": "max_rows", "value": _BREAKDOWN_MAX_ROWS_ARG}

    return _descriptor(parts, next_arg=next_arg, also_cut=rows_cut,
                       allow_complete=False)


#: The client view this tool's payload belongs in — one of ``events.CARD_KINDS``,
#: whose ``kpis`` member is annotated, in ``events.py``, "a KPI table with limits
#: and verdicts — kpi_breakdown".
#:
#: A LITERAL, and deliberately not ``from ..events import CARD_KINDS``. Nothing
#: under ``app/tool_specs/`` imports ``app.events`` today, and the coupling would
#: buy nothing that is not already bought twice: ``events.tool_result`` tests
#: membership itself and DROPS an unrecognised card with a ``log.warning``, so a
#: literal that drifted out of the vocabulary would degrade at runtime to exactly
#: the ``generic`` the contract requires, while ``test_tool_specs_file_reading``
#: pins it against ``events.CARD_KINDS`` — and against the emitter — at gate time.
#: The alternative, validating at import and raising, would let a PRESENTATION
#: vocabulary break the service on start-up, which is the one thing this key must
#: never be able to do.
_KPI_BREAKDOWN_CARD = "kpis"


def _presentation_kpi_breakdown(args: dict, value: Any) -> dict:
    """``{"card": "kpis"}`` — the view named, for every payload this tool builds.

    Pure by construction: it reads neither ``args`` nor ``value``, so there is no
    clock, no I/O and no accumulated state to depend on, and no input it could
    mutate. :func:`~app.tool_spec.assert_pure_render` holds it to the rule anyway,
    because "pure by construction" is a property of today's body.

    A FRESH dict per call, not a module-level constant returned by reference: a
    shared dict handed to a caller is a contract the caller can rewrite, and this
    one travels to ``events.tool_result`` on the answer path.

    **Unconditional, including on an empty breakdown.** The tempting refinement —
    withhold the card when ``groups`` is empty, since there is nothing to tabulate
    — makes the client strictly worse. ``KpiBreakdownView`` renders the target,
    the note and a "no contributors" line for that payload (its
    ``groups.length === 0`` branch); ``generic`` would dump the same payload as
    raw JSON into a 200px ``<pre>``. A card says WHICH VIEW a payload belongs in.
    It does not assert that the payload is interesting, and a view that states its
    own emptiness is the better answer to an empty one.

    **One key, not a bag.** ``card`` is the only member ``events.tool_result``
    reads. Any other key returned here would ride to nothing — computed on every
    result and consumed by no one, which is the ``usage_json`` failure CLAUDE.md
    records twice. A second presentation fact gets a consumer first, then a key.

    A ``return`` of a literal cannot raise, so
    :func:`~app.tool_spec.presentation_meta_for`'s log-only fallback is not load
    bearing for this tool. It is nonetheless the guarantee that matters and is
    asserted against this spec in the tests: a garnish must never cost the model a
    result that a 55-second recalculation produced.
    """
    return {"card": _KPI_BREAKDOWN_CARD}


KPI_BREAKDOWN = register(ToolSpec(
    name="kpi_breakdown",
    parameters=_parameters("kpi_breakdown"),
    output_schema=_KPI_BREAKDOWN_SCHEMA,
    render=_render_kpi_breakdown,
    presentation_meta=_presentation_kpi_breakdown,
    continuation=_continuation_kpi_breakdown,
))


# ── 5. audit_file ─────────────────────────────────────────────────────────────

_DORMANT_TERM: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "sheet", "label", "formula", "reach", "condition",
                 "switched_off_by", "feeds", "distance_to_kpi",
                 "blocks_named_input", "similar_terms", "similar_term_count"],
    "properties": {
        "coordinate": {"type": "string"},
        "sheet": {"type": ["string", "null"]},
        "label": {"type": ["string", "null"]},
        "formula": {"type": ["string", "null"]},
        "reach": {"type": "integer"},
        "condition": {"type": "string"},
        "switched_off_by": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["coordinate", "value", "label", "named_range", "is_input"],
                "properties": {"coordinate": {"type": "string"},
                               "value": _CELL_VALUE,
                               "label": {"type": ["string", "null"]},
                               "named_range": {"type": ["string", "null"]},
                               "is_input": {"type": "boolean"}},
            },
        },
        "feeds": {"type": "array", "items": {"type": "string"}},
        "distance_to_kpi": {"type": "integer"},
        # A defined name marks a cell a human was meant to fill; blank AND named
        # reads as "nobody entered this", which is the finding worth ranking first.
        "blocks_named_input": {"type": "boolean"},
        # Sliced to 8 by the executor; the count below is the whole family.
        "similar_terms": {"type": "array", "items": {"type": "string"}},
        "similar_term_count": {"type": "integer"},
    },
}

#: `error_scanner.ErrorFinding` through `dataclasses.asdict`.
_RULE_FINDING: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "category", "severity", "description", "detected_value",
                 "expected_range", "fix_suggestion", "confidence"],
    "properties": {
        "id": {"type": "string"},
        "category": {"type": "string"},
        "severity": {"type": "string"},
        "description": {"type": "string"},
        # Annotated `Any` on the dataclass and used as such: most rules put a
        # scalar there, E03 and E04 put a list of element names.
        "detected_value": {"type": ["number", "string", "boolean", "null", "array"],
                           "items": {"type": "string"}},
        "expected_range": {"type": ["string", "null"]},
        "fix_suggestion": {"type": ["string", "null"]},
        "confidence": {"type": "string"},
    },
}

_AUDIT_FILE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    # `verdict` FIRST in both lists, matching the executor. It was last of eleven,
    # which made it the fifth SCALAR in the payload — and `brain._summarise` keeps
    # four. The model read this schema to learn what the tool returns and then
    # never saw the answer.
    "required": ["verdict", "file", "cycles", "crashed", "crashed_cells",
                 "unresolved", "unresolved_names", "dormant_terms",
                 "dormant_term_count", "dormant_note", "rule_findings"],
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["problems found", "sound, with switched-off terms", "sound"],
            "description": (
                "This tool's conclusion about the FILE, not about the building. "
                "No standard is involved and none of these values says a Passive "
                "House criterion failed."
            ),
        },
        "file": {"type": "string"},
        "cycles": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["cells"],
                "properties": {"cells": {"type": "array", "items": {"type": "string"}},
                               "length": {"type": "integer"},
                               # `phpp_bridge.detect_cycles` reports a cycle it
                               # could not resolve rather than dropping it.
                               "note": {"type": "string"}},
            },
        },
        "crashed": {"type": ["integer", "null"]},
        "crashed_cells": {"type": "array", "items": {"type": "string"}},
        "unresolved": {"type": ["integer", "null"]},
        "unresolved_names": {"type": "array", "items": {"type": "string"}},
        "dormant_terms": {"type": "array", "items": _DORMANT_TERM},
        "dormant_term_count": {"type": "integer"},
        "dormant_note": {"type": ["string", "null"]},
        "rule_findings": {"type": "array", "items": _RULE_FINDING},
    },
}

#: Most severe first, and only within this render. `error_scanner._RULES` runs in
#: REGISTRATION order, which carries no severity at all, so an unsorted list lets a
#: LOW finding registered early evict a HIGH one registered late. The sort is
#: stable, so findings of equal severity keep the order the scanner produced.
_SEVERITY_RANK: dict[str, int] = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def _finding_rank(finding: Any) -> int:
    severity = _dict(finding).get("severity")
    return _SEVERITY_RANK.get(severity.upper(), 3) if isinstance(severity, str) else 3


def _render_audit_file(args: dict, value: Any) -> str:
    """Verdict first — that is the whole lesson of this tool's own budget failure.

    ``brain._fit``'s docstring records it: audit_file "used to spend its whole
    allowance on dormant terms and lose the verdict those terms were evidence
    for". So the verdict and the counts are line 1 and line 2, the dormant
    terms (the actionable half: each names the cells that switched it off) come
    next, and the error LISTS — rule findings, crashed cells, unresolved names —
    are the compressible tail.
    """
    data = _dict(value)
    verdict = _prose(data.get("verdict"), _LABEL_CHARS)
    lines = ["audit_file — " + _row(
        _prose(data.get("file"), _NAME_CHARS) or "(unnamed workbook)",
        f"verdict: {verdict}" if verdict else "verdict: not stated",
    )]

    cycles = _list(data.get("cycles"))
    dormant = _list(data.get("dormant_terms"))
    findings = _list(data.get("rule_findings"))
    lines.append(_row(
        f"cycles {len(cycles)}",
        f"crashed cells {_count_text(data.get('crashed'))}",
        f"unresolved names {_count_text(data.get('unresolved'))}",
        f"dormant terms {_count_text(data.get('dormant_term_count'))} "
        f"({len(dormant)} listed)",
        f"rule findings {len(findings)}",
    ))

    for cycle in cycles[:_AUDIT_CYCLES]:
        cycle = _dict(cycle)
        cells = _listing(cycle.get("cells"), _AUDIT_CELL_LIST, "cells")
        length = _num_text(cycle.get("length"))
        lines.append("  " + _row(
            "circular reference:",
            f"length {length}" if length is not None else "",
            cells,
            _prose(cycle.get("note"), _NOTE_CHARS),
        ))
    lines += _overflow("  ", min(len(cycles), _AUDIT_CYCLES), len(cycles),
                       "circular references")

    crashed_cells = _listing(data.get("crashed_cells"), _AUDIT_CELL_LIST, "crashed cells")
    if crashed_cells:
        lines.append(f"  crashed cells: {crashed_cells}")
    unresolved_names = _listing(data.get("unresolved_names"), _AUDIT_CELL_LIST,
                                "unresolved names")
    if unresolved_names:
        lines.append(f"  unresolved names: {unresolved_names}")

    dormant_note = _prose(data.get("dormant_note"), _NOTE_CHARS)
    if dormant_note:
        lines.append("")
        lines.append(dormant_note)

    if dormant:
        lines.append("")
        lines.append("switched-off terms:")
    for term in dormant[:_AUDIT_DORMANT]:
        term = _dict(term)
        lines.append("  " + _row(
            _prose(term.get("coordinate"), _LABEL_CHARS),
            _quoted(term.get("label")),
            _field("[{}]", term.get("sheet"), _UNIT_CHARS),
            f"feeds {_listing(term.get('feeds'), 4, 'KPI cells')}"
            if _list(term.get("feeds")) else "",
            f"distance {_count_text(term.get('distance_to_kpi'))}",
            "BLOCKS A NAMED INPUT — a field a human was meant to fill"
            if term.get("blocks_named_input") is True else "",
        ))
        condition = _prose(term.get("condition"), _FORMULA_CHARS)
        if condition:
            lines.append(f"    condition: {condition}")
        for src in _list(term.get("switched_off_by"))[:_AUDIT_SWITCHED_OFF]:
            src = _dict(src)
            lines.append("    switched off by: " + _row(
                _prose(src.get("coordinate"), _LABEL_CHARS),
                _quoted(src.get("label")),
                _reading(src),
                _field("name {}", src.get("named_range")),
                # Silent on a third state rather than guessing: "formula" where
                # the payload said nothing would be a claim about the workbook
                # that nothing in it supports.
                "input" if src.get("is_input") is True
                else "formula" if src.get("is_input") is False else "",
            ))
        similar = _listing(term.get("similar_terms"), _AUDIT_SIMILAR, "listed")
        if similar:
            lines.append(f"    {_count_text(term.get('similar_term_count'))} sibling "
                         f"terms share this condition: {similar}")
    lines += _overflow("  ", min(len(dormant), _AUDIT_DORMANT), len(dormant),
                       "listed switched-off terms")

    if findings:
        ordered = sorted(findings, key=_finding_rank)
        lines.append("")
        lines.append(f"rule findings ({len(ordered)}, most severe first):")
        for finding in ordered[:_AUDIT_FINDINGS_FULL]:
            finding = _dict(finding)
            lines.append("  " + _row(
                _prose(finding.get("id"), _UNIT_CHARS),
                f"{_prose(finding.get('category'), _UNIT_CHARS)}/"
                f"{_prose(finding.get('severity'), _UNIT_CHARS)}",
                _prose(finding.get("description"), _DESC_CHARS),
            ))
            detail = _row(
                f"detected {_cell_text(finding.get('detected_value'))}",
                f"expected {_prose(finding.get('expected_range'), _DESC_CHARS)}"
                if finding.get("expected_range") else "",
                f"confidence {_prose(finding.get('confidence'), _UNIT_CHARS)}"
                if finding.get("confidence") else "",
            )
            if detail:
                lines.append(f"    {detail}")
            fix = _prose(finding.get("fix_suggestion"), _FIX_CHARS)
            if fix:
                lines.append(f"    fix: {fix}")
        # The tail keeps its id and severity so the model can ask for one by name;
        # the fix text is what it loses, and that is recoverable by asking.
        for finding in ordered[_AUDIT_FINDINGS_FULL:_AUDIT_FINDINGS_LISTED]:
            finding = _dict(finding)
            lines.append("  " + _row(
                _prose(finding.get("id"), _UNIT_CHARS),
                f"{_prose(finding.get('category'), _UNIT_CHARS)}/"
                f"{_prose(finding.get('severity'), _UNIT_CHARS)}",
                _prose(finding.get("description"), _LABEL_CHARS),
            ))
        lines += _overflow("  ", min(len(ordered), _AUDIT_FINDINGS_LISTED),
                           len(ordered), "rule findings")

    return "\n".join(lines)


def _continuation_audit_file(args: dict, value: Any) -> dict | None:
    """Five lists, five different answers to "how many are there?".

    Two of them are exact and free, and it is worth naming why: ``crashed_cells``
    and ``unresolved_names`` are sliced TWICE — ``phpp_brain.query``'s ``integrity``
    branch cuts them first and ``toolkit.audit_file`` cuts them again at
    ``_MAX_ROWS`` — but the workbook's own ``crashed`` and ``unresolved`` counts ride
    along beside them, so the total survives both cuts. ``dormant_terms`` is the same
    shape: sliced to 25, counted in full by ``dormant_term_count``.

    ``rule_findings`` is the one with no count at all. ``error_scanner.scan_file``
    returns a ``finding_count`` and ``toolkit.audit_file`` does not carry it through,
    so a list AT ``_EXECUTOR_ROWS`` may be a slice of any size and its population is
    ``None``. Below that length the slice provably did not fire and the list counts
    itself. (Reported rather than repaired: the fix is one key in ``toolkit.py``,
    which this unit does not write.)

    ``cycles`` COUNTS ITSELF NOW, and the change is upstream of here.
    ``phpp_bridge.detect_cycles`` used to return ``nx.find_cycle``'s first cycle
    and stop, so a non-empty list was one EXAMPLE whose population was unknowable
    — which is why this refused to publish ``len(cycles)`` as a total, and said
    so while noting the render had the same defect and was being left alone.

    It is a census now: one entry per strongly connected component plus one per
    self-loop, which is exactly "a set of cells that can reach each other".
    Measured on the reference workbook, the difference this refusal was
    protecting against: **19 independent cycles reported as 1**. Nothing slices
    the list between the producer and here (``toolkit.py:1812`` passes it
    whole), so its length is the real total. ``_AUDIT_CYCLES`` remains a RENDER
    ceiling — how many to print — not a cut in the data.

    ``next_arg`` is always ``None``: ``audit_file`` advertises ``file_path`` and
    nothing else, so there is no argument that returns more of anything.
    """
    data = _dict(value)
    cycles = _list(data.get("cycles"))
    crashed_cells = _list(data.get("crashed_cells"))
    unresolved_names = _list(data.get("unresolved_names"))
    dormant = _list(data.get("dormant_terms"))
    findings = _list(data.get("rule_findings"))
    return _descriptor([
        (min(len(cycles), _AUDIT_CYCLES), len(cycles), len(cycles)),
        (min(len(crashed_cells), _AUDIT_CELL_LIST), len(crashed_cells),
         _population(data.get("crashed"), len(crashed_cells))),
        (min(len(unresolved_names), _AUDIT_CELL_LIST), len(unresolved_names),
         _population(data.get("unresolved"), len(unresolved_names))),
        (min(len(dormant), _AUDIT_DORMANT), len(dormant),
         _population(data.get("dormant_term_count"), len(dormant))),
        (min(len(findings), _AUDIT_FINDINGS_LISTED), len(findings),
         len(findings) if len(findings) < _EXECUTOR_ROWS else None),
    ])


AUDIT_FILE = register(ToolSpec(
    name="audit_file",
    parameters=_parameters("audit_file"),
    output_schema=_AUDIT_FILE_SCHEMA,
    render=_render_audit_file,
    continuation=_continuation_audit_file,
    presentation_meta=_presentation_findings,
))


#: The five this module owns, in the order they are registered above. Exported so
#: a test can iterate the group without re-typing the names — the same reason
#: `tool_spec.missing_specs` derives the gap instead of reading a list.
SPECS: tuple[ToolSpec, ...] = (READ_FILE, FIND_CELLS, EXPLAIN_NUMBER,
                               KPI_BREAKDOWN, AUDIT_FILE)
