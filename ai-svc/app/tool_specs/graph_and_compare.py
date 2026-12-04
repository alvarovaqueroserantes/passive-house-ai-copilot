"""Output contracts for the five graph tools and the two comparison tools.

Seven tools in two families. The five graph tools (``get_node_neighbors``,
``query_passivhaus_metric``, ``get_thermal_bridge_data``, ``search_nodes``,
``trace_cell``) live in ``app/harness/graph_tools.py`` and are merged into
``toolkit.EXECUTORS`` under ``PLATFORM_HARNESS_GRAPH_TOOLS``; ``list_component_options``
and ``compare_files`` are ``app/toolkit.py``'s own.

**What these schemas describe.** ``value`` is the tool's ``data`` payload — the
``data`` member of the ``{data, evidence, error, guidance}`` envelope
``toolkit.dispatch`` returns. A REFUSAL carries no ``data`` at all
(``evidence.error`` returns ``{"error", "guidance"}``), so a refusal is the
wiring's path and never a render's: these schemas describe the success payload,
and nothing here is written to make a ``None`` look like an answer.

**Three rulings this module is built on, each anchored to something in the tree.**

*One: a render reads the PAYLOAD, never the arguments.* Every ``render`` below
takes ``_args`` and uses it nowhere. The graph executors normalise their inputs
before using them — ``search_nodes`` lower-cases and strips ``query``,
``trace_cell`` clamps ``depth`` into 1..6 — so echoing a raw argument would be a
second copy of a normalisation rule, and this module's own neighbourhood records
what a copied rule costs: ``graph_tools._file_path`` was a verbatim copy of
``toolkit._file_path``'s body, and when Wave 0 fenced the original the copy went
on opening another owner's workbook. ``query_passivhaus_metric`` used to be the
one place it stung — its payload omitted ``delta_t``, and nothing was lost only
because the executor's ``computed_ref`` carried ``delta_t=…`` in its ``inputs``.
That ref is gone (W6.2: a derived number over two literals the model typed is
not citable evidence), so the payload carries ``delta_t`` itself and the render
reads it from there. The rule is intact; what changed is where the fact lives.

*Two: what these renders emit needs no untrusted framing, checked rather than
assumed.* ``brain._frame_untrusted_payload`` frames exactly two declared shapes —
an element of a ``passages`` list, and a dict declaring ``kind == "document"`` /
``lane == "supplied_doc"``. None of these seven tools produces either. Workbook
strings still reach the model through these renders, so if a later wave teaches
the framer a third shape, this paragraph is the thing to re-check.

*Three: a number is never computed here.* Every figure goes out through
``tool_spec.number_text``, which is ``repr`` for a float and therefore
round-trips exactly. Counts are quoted from the payload's own fields
(``total``, ``changed_count``, ``scanned``, ``option_count``); the only numbers
these renders originate are "how many rows I did not print", which is a fact
about the rendering and is labelled as one.

**Formulas are omitted whole, never truncated.** Measured on the real EN V10.6
compiled graph (``ai-svc/phpp-graph/build/compiled_graph.json.gz``, 2026-08-28:
589,838 nodes, 303,319 non-empty formulas) the lengths are p50 70, p90 174, p99
296, max 1,282. Cutting a formula at a fixed character count can cut a CONSTANT
in half — ``0.85`` becomes ``0.8`` — which is the one thing this platform may
never do to a number, and ``brain._fit_list`` already rules that half an element
"is not a smaller answer, it is a parse error wearing one". So a formula longer
than :data:`_FORMULA_CHARS` is replaced by its length and nothing else.

**What the renders actually measure.** Driven at each tool's own ceiling
(re-measured 2026-08-28 after the payload split below): 200 node rows each
carrying a 297-character formula and a long German named range gives
``get_node_neighbors`` **4,075** characters, ``search_nodes`` **3,909** and
``trace_cell`` **3,856**; the 84-name certified-glazing catalogue with an
attribute row per name gives ``list_component_options`` **4,147**; and a 300-cell
structural diff with 250 coordinates unique to each side gives ``compare_files``
**4,145**, carrying three separate "not shown" notes and still stating the
engine's own 300 / 250 / 250. All five sit under the 6,000-character payload cap
with the citable-evidence block's room intact, which is what
:data:`_BODY_BUDGET_CHARS` was chosen for. These five numbers are ASSERTED
exactly by the group's test, not merely bounded: a paragraph of measurements that
only has to stay under 6,000 goes stale the first time a row grows, and this one
already had — the three graph figures moved by 12 to 20 characters when
``graph_tools`` split ``total`` into ``returned`` and ``reached``, and two more
moved on 2026-08-29 (``list_component_options`` 4,087 → 4,147, for a names
trailer that no longer gives advice the model cannot act on;
``compare_files`` 4,151 → 4,145, for emitting a changed cell whole or not at all).

**Five of these seven can return less than exists, and they say so BESIDE the
render — counting what the render EMITTED.** The continuation section at the
bottom of this module carries the class of each tool and the measurement that put
it there. The short form: the five graph tools cannot prove completeness from
their own payloads — each of their two executors has a REACHABLE case, driven
below, where the walk stopped and ``truncated`` is still ``False`` — so they never
state a total and stay silent unless the payload proves the result is partial;
``compare_files`` and ``list_component_options`` build the whole set before slicing
it and carry the engine's count of the whole beside the slice, so those two state
a real total.

**Every one of those descriptors was wrong until 2026-08-29, in the one way that
cannot be walked back.** ``shown`` counted what the PRODUCER handed the render,
and the render then shed rows against :data:`_BODY_BUDGET_CHARS` before
``brain._fit_text`` was ever reached — so five tools published ``basis:
"complete"``, ``shown == total``, ``next_arg: null`` over pages that had dropped
rows. Reproduced at each tool's advertised default: ``trace_cell`` with 60
production-shaped rows at ``max_nodes=60`` returned ``{"shown": 60, "total": 60,
"basis": "complete"}`` beside a page carrying **10** node rows and its own trailer
``"… 50 more node rows not shown"``; the same probe measured 30 rows withheld
under a ``complete`` from ``get_node_neighbors``, 40 from ``search_nodes`` and 39
from ``list_component_options``. The worst of them was
``list_component_options``, whose own ``window_warning`` tells the model that only
the names in THIS list are safe to pass and that a remembered or inferred one may
break the workbook's model — a machine-readable seal of approval on a list that
was missing names, with the breakage caught only at recalculation.
:class:`_Lines` now records what it dropped, every continuation reads that record,
and ``basis: "complete"`` is a statement about the page.

**One of the seven declares a ``presentation_meta``, and six do not.** The
paragraph that stood here said none of them did, and gave the reason: "it is for
top-level calls that produce a client-side artefact; none of these do, and
inventing one would add a surface nothing consumes." The second half of that was
true when it was written and is not true now — Wave 3 minted the consumer
(``events.tool_result``'s optional ``card``, one of ``events.CARD_KINDS``), so
the surface is no longer nothing. The first half was always wrong about this
group: ``list_component_options`` has had a client-side artefact since before the
card existed, ``ComponentOptionsView`` in ``web/src/components/ToolResultView.tsx``,
reached today by the tool's NAME.

So ``list_component_options`` declares ``{"card": "options"}`` and the other six
stay silent, which is a statement about each of them rather than an omission:

* ``compare_files`` returns a structural workbook diff and has no view — its
  payload takes the raw-JSON fallback in
  ``web/src/components/conversation/ToolActivity.tsx``
  (``JSON.stringify(result.data, null, 2).slice(0, 2000)``, read 2026-08-30;
  ``ToolResultView.tsx``'s own docstring still places that fallback in
  ``Conversation.tsx``, where it no longer lives), which is what ``generic``
  means on the wire. Declaring ``graph`` for it would name a panel built for a
  formula path or cone and hand it a list of changed cells.
* the five graph tools are registered only under ``PLATFORM_HARNESS_GRAPH_TOOLS``
  (see the registration block), and none of them has a view either. ``graph``
  fits their payloads and is the card they should take **when a panel exists to
  receive it** — a card is a promise that a view is there, and the client falls
  back to ``generic`` when it is not, so declaring one early buys nothing and
  costs the one property the key has: that a client which recognises a card can
  trust it.

That is the rule this module reads the enum by: **the card is claimed by the tool
whose payload a view already renders, and by no other.**
"""
from __future__ import annotations

import json
from typing import Any, Iterable

from .. import tool_schemas
from ..harness import graph_tools
from ..settings import settings
from ..tool_spec import ToolSpec, ToolSpecError, number_text, register

# ── budgets ───────────────────────────────────────────────────────────────────

#: Characters of BODY a render will spend before it starts dropping whole rows.
#:
#: All seven of these tools are held to ``settings.BRAIN_TOOL_PAYLOAD_CHARS`` —
#: 6,000. Six are cost class "cheap" (``tool_schemas.TOOL_COST_CLASS``; the
#: harness tools are ``setdefault``-ed to "cheap" there) and ``compare_files`` is
#: "compile", but only "recalc" and "sweep" earn the bigger cap
#: (``brain.EXPENSIVE_PAYLOAD_CLASSES``), so 6,000 is the number for all seven.
#: The citable-evidence block is fitted first, into at most
#: ``brain.REF_BLOCK_SHARE`` (0.65) of that cap; of these seven only
#: ``compare_files`` mints many refs (one per changed row, capped at
#: ``toolkit._MAX_ROWS`` = 25). 4,000 therefore leaves the ref block its room
#: without the render being the thing that overruns.
#:
#: A CONSTANT rather than a read of ``settings``: a render must be byte-stable,
#: and a budget read from a tunable environment variable would make the same
#: payload render differently on two machines — which is exactly the class of
#: difference ``tool_spec.assert_pure_render`` says it cannot catch.
_BODY_BUDGET_CHARS = 4000

#: Above this, a formula is reported by LENGTH instead of shown. p99 on the real
#: compiled graph is 296 characters (see the module docstring), so ~99% of
#: formulas arrive whole and the longest one on record (1,282) cannot spend a
#: third of the body budget on one row.
_FORMULA_CHARS = 300


class _Lines:
    """Lines emitted in priority order against one running character budget.

    ``head`` is unbudgeted and is only ever given a line built from short, bounded
    fields — a coordinate, a count, an enum member. Everything whose length the
    payload decides (prose, cell values, formulas, option names) goes through
    ``rows`` / ``blocks``, so a long payload cannot push the identity of the
    result off the top.

    Both drop WHOLE items and then say how many they dropped, and they emit that
    note **even when the budget is already spent**. A silent omission is the
    failure this whole wave exists to close: CLAUDE.md records the model reading
    an absent ``ranked_by_u`` as "the tool returned nothing" and restating an
    ordering from memory. So the note is the one line that is never the thing
    that gets cut.

    **It also RECORDS what it dropped, per group, and that is the fix for the
    defect this class caused.** Every item that reaches this budget belongs to a
    named group, and :meth:`count` reports ``(emitted, handed)`` for it. Until
    2026-08-29 the shed was written onto the page and nowhere else, so a
    continuation could only count what the PRODUCER handed the render — and five
    tools reported ``basis: "complete"`` over pages that had dropped rows.
    Reproduced on ``trace_cell`` at the advertised ``max_nodes=60`` default with
    60 production-shaped rows (297-character formula, long German named range):
    ``{"shown": 60, "total": 60, "basis": "complete", "next_arg": null}`` beside a
    page carrying **10** node rows and its own trailer ``"… 50 more node rows not
    shown"``. ``tool_spec.CONTINUATION_SCHEMA`` says ``shown`` is "how many items
    the RENDER EMITTED onto the page"; this is where that number now comes from.

    ``key`` is REQUIRED and keyword-only. An unnamed group is a group the
    continuation cannot see, which is precisely the shape of the defect — so the
    signature makes forgetting it a ``TypeError`` at the call site rather than a
    silent hole. Two calls sharing a key MERGE rather than raise: a render must
    not throw (``tool_spec.render_output`` recovers a raising render by dumping
    the whole payload unbudgeted, which for ``list_component_options`` is the
    84-name catalogue going out with no budget at all), and a merged pair still
    counts every item exactly once.
    """

    __slots__ = ("_out", "_left", "_groups")

    def __init__(self, budget: int) -> None:
        self._out: list[str] = []
        self._left = budget
        #: group key -> (items emitted, items handed in). Insertion-ordered, and
        #: only ever read through `count`/`shed`, so the descriptor built from it
        #: is a function of the payload alone — which is what
        #: `tool_spec.assert_pure_continuation` compares across three calls.
        self._groups: dict[str, tuple[int, int]] = {}

    def head(self, line: str) -> None:
        self._out.append(line)
        self._left -= len(line) + 1

    def _record(self, key: str, emitted: int, handed: int) -> None:
        was = self._groups.get(key, (0, 0))
        self._groups[key] = (was[0] + emitted, was[1] + handed)

    def rows(self, lines: Iterable[str], more: str, *, key: str) -> None:
        """One line per item: whole lines while they fit, then what was left out.

        ``more`` carries ``{n}`` and is substituted by ``str.replace`` rather than
        ``str.format``: these hints are literals today, but a hint ever built from
        a payload string would make ``format`` raise on a workbook's own brace.
        """
        pending = list(lines)
        for i, line in enumerate(pending):
            if len(line) + 1 > self._left:
                self._out.append(more.replace("{n}", str(len(pending) - i)))
                self._record(key, i, len(pending))
                return
            self._out.append(line)
            self._left -= len(line) + 1
        self._record(key, len(pending), len(pending))

    def blocks(self, groups: Iterable[Iterable[str]], more: str, *,
               key: str) -> None:
        """Several lines per item, emitted WHOLE or not at all.

        ``rows`` counts lines, and one item of ``compare_files``' changed list is
        up to three of them — the coordinate with its two values, then each side's
        formula. Fed through ``rows`` the budget could emit a changed cell's head
        line and drop the formula that explains it, and the trailer would then
        count LINES while the descriptor counted rows. One item is one thing that
        is either on the page or not, so the two counts agree by construction and
        ``tool_spec.page_shed_count`` reads the same unit ``shown`` does.
        """
        pending = [list(block) for block in groups]
        emitted = 0
        for i, block in enumerate(pending):
            cost = sum(len(line) + 1 for line in block)
            if cost > self._left:
                self._out.append(more.replace("{n}", str(len(pending) - i)))
                break
            self._out.extend(block)
            self._left -= cost
            emitted += 1
        self._record(key, emitted, len(pending))

    def count(self, key: str) -> tuple[int, int]:
        """``(emitted, handed)`` for one group; ``(0, 0)`` for one that never ran.

        ``(0, 0)`` rather than an error: a render skips a group whose payload
        field is empty (``if edges:``), and "no items, none dropped" is the true
        reading of a group that was never reached.
        """
        return self._groups.get(key, (0, 0))

    def shed(self, ignore: Iterable[str] = ()) -> int:
        """Items this page dropped, across every group but the named ones.

        A continuation names the groups whose population it publishes; this counts
        the rest — a note, an edge, an attribute row. Their populations are not in
        ``total``, so their loss cannot be expressed as a smaller ``shown``. What
        it can do is refuse ``complete``, which is the one claim that must never
        stand over a page that dropped anything.
        """
        skip = set(ignore)
        return sum(handed - emitted
                   for key, (emitted, handed) in self._groups.items()
                   if key not in skip)

    def text(self) -> str:
        return "\n".join(self._out)


# ── the group names the continuations read ────────────────────────────────────
#
# Constants rather than literals at both ends, because a render and a
# continuation that disagree about a group's spelling do not fail — `count`
# answers `(0, 0)` for a key nobody wrote, and the descriptor then reports a page
# with no items on it. That is the silent shape this wave exists to remove, so
# the two sides share one name.
#
# Only the keys a continuation PUBLISHES A POPULATION for are named here. Prose
# groups (a note, a source line, the apply instruction) get a literal `key=` at
# their single call site: they are counted by `shed` as a class and never
# individually, which is the whole distinction those two methods draw.

_G_NODES = "nodes"
_G_CENTRE = "centre"
_G_EDGES = "edges"
_G_CHANGED = "changed"
_G_ONLY_A = "only_in_a"
_G_ONLY_B = "only_in_b"
_G_OPTIONS = "options"


# ── putting a payload scalar on the page ──────────────────────────────────────

def _scalar_text(value: Any) -> str:
    """One payload scalar as text. Engine figures go through ``number_text``.

    A workbook cell holds one of five things — the type census of the real
    compiled graph (589,838 nodes, 2026-08-28) is ``None`` 161,597, ``int``
    161,448, ``str`` 128,363, ``float`` 114,283, ``bool`` 24,147, and nothing
    else — so those five are what this handles and anything else falls through to
    ``str``.

    A string containing a control character is JSON-escaped, because these
    renders are line-oriented and a cell may legitimately hold a newline: raw, it
    would make one row read as two; replaced, this platform's quote of the
    workbook would no longer be what the workbook says. JSON escaping is exact
    and reversible, which is the only option that is both.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return number_text(value)
    text = str(value)
    if any(ch in text for ch in "\r\n\t"):
        return json.dumps(text, ensure_ascii=False)
    return text


def _mapping(value: Any) -> dict:
    """``value`` if it is a dict, else ``{}``.

    Used wherever a render walks a container the payload declares as an object.
    Not defensiveness for its own sake: ``tool_spec.render_output`` catches a
    raising render by falling back to a plain dump of the value — which for
    ``list_component_options`` means the whole 84-name catalogue and every note
    going out unbudgeted, the exact failure this module exists to prevent. One
    odd line is a better outcome than that, and the schema violation is logged
    either way.
    """
    return value if isinstance(value, dict) else {}


def _node_line(row: Any) -> str:
    """One ``graph_tools._node_row`` as a line.

    ``sheet`` is deliberately not printed: it is the coordinate's own prefix and
    is never new information. ``value`` is absent exactly when the cell holds
    ``None`` or ``""`` (``_node_row`` drops empty fields), so "(empty)" is a
    faithful reading of the key's absence, not an invented value.
    """
    row = _mapping(row)
    parts = [_scalar_text(row.get("coordinate", "?"))]
    parts.append("= " + (_scalar_text(row["value"]) if "value" in row else "(empty)"))
    taxonomy = row.get("taxonomy")
    if taxonomy:
        parts.append(f"({_scalar_text(taxonomy)})")
    named = row.get("named_range")
    if named:
        parts.append(f"[{_scalar_text(named)}]")
    label = row.get("label")
    if label:
        parts.append(_scalar_text(label))
    formula = row.get("formula")
    if isinstance(formula, str) and formula:
        parts.append(_scalar_text(formula) if len(formula) <= _FORMULA_CHARS
                     else f"(formula omitted, {len(formula)} chars)")
    return " ".join(parts)


# ── shared schema fragments ───────────────────────────────────────────────────
#
# Shared by reference across specs, which is safe because a schema is never
# mutated — `ToolSpec` carries `output_schema` by reference and says so.

#: What a workbook cell can hold once ``_node_row`` has dropped the empty ones.
#: ``null`` is absent from the union on purpose: the filter is ``val is not None
#: and val != ""``, so a key that survives it is never null, and declaring null
#: here would describe a payload the executor cannot produce.
_CELL_VALUE: dict = {
    "type": ["string", "number", "boolean"],
    "description": "the cell's value; the key is absent when the cell is empty",
}

_NODE_ROW: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate"],
    "description": "one node, built by graph_tools._node_row; every field but "
                   "`coordinate` is omitted when the graph has nothing for it",
    "properties": {
        "coordinate": {"type": "string", "description": "Sheet!A1"},
        "sheet": {"type": "string"},
        "value": _CELL_VALUE,
        "formula": {"type": "string"},
        # Measured 2026-08-28: no node in the real compiled graph carries a
        # `label` — the ten stored fields are id/sheet/cell/value/formula/
        # taxonomy/category/in_degree/out_degree/named_range. `_node_row` asks
        # for it anyway (`NodeStore.field` serves it out of `_extras`), so it is
        # in the contract as an optional field rather than pretended away.
        "label": {"type": "string"},
        "taxonomy": {"type": "string",
                     "description": "phpp.config.Taxonomy member, e.g. LEAF_INPUT"},
        "named_range": {"type": "string"},
    },
}


def _parameters(schemas: list, name: str) -> dict:
    """The tool's EXISTING input schema, taken from the live surface by name.

    Carried by reference and never retyped: ``parameters`` goes verbatim onto the
    wire to an OpenAI-compatible endpoint, and a second hand-written copy is a
    copy that drifts from the one the model actually reads.
    """
    for entry in schemas:
        function = entry.get("function") or {}
        if function.get("name") == name:
            return function.get("parameters") or {}
    raise ToolSpecError(
        f"graph_and_compare: no advertised schema for {name!r} — the spec would "
        "describe a tool the model is never shown")


# ── 1. get_node_neighbors ─────────────────────────────────────────────────────

GET_NODE_NEIGHBORS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["center", "direction", "depth", "nodes", "edges", "returned",
                 "reached", "truncated"],
    "properties": {
        "center": {"type": "string"},
        "direction": {"type": "string", "enum": ["up", "down", "both"]},
        # The depth the CALLER asked for. `graph_tools._neighbors` clamps the walk
        # to `max(1, min(depth, 6))` and the payload reports the unclamped number,
        # so a value above 6 here was not the depth walked. Recorded rather than
        # corrected: this wave makes shapes explicit, it does not redesign them.
        "depth": {"type": "integer",
                  "description": "as requested; the walk itself is clamped to 1..6"},
        "nodes": {"type": "array", "items": _NODE_ROW},
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to"],
                "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
            },
        },
        # These two were ONE field called `total` until 2026-08-28. It held
        # `len(rows)` — the rows returned — while reading as a census of the
        # node's neighbours. `graph_tools` split it, and neither half is a total:
        # this walk stops on purpose, so how many neighbours the node HAS is
        # exactly what it declined to find out. The continuation says that as
        # `total: None`, which is why no field here can hold one.
        "returned": {"type": "integer", "description": "rows in `nodes`"},
        "reached": {"type": "integer",
                    "description": "nodes the walk touched before it stopped — the "
                                   "continuation's `scanned`. Always >= `returned`: "
                                   "the walk selects, then the slice cuts"},
        "truncated": {"type": "boolean",
                      "description": "the slice dropped selected rows, or the walk "
                                     "abandoned a non-empty frontier at the node cap "
                                     "or the depth clamp. False means the frontier "
                                     "was exhausted and nothing was hidden"},
        "note": {"type": "string"},
    },
}


def _page_get_node_neighbors(value: Any) -> _Lines:
    """Centre first, then the rest of the window, then the edges.

    The centre is the coordinate the call was about and is the one row that must
    never be the row a budget drops, so it is re-ordered to the front — the
    executor returns the window sorted, which puts the centre wherever the
    alphabet happens to put it. Edges go last: they are the bulkiest part and the
    node rows carry the values.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    center = value.get("center")
    lines.head(f"get_node_neighbors {_scalar_text(center)} — "
               f"direction {_scalar_text(value.get('direction'))}, "
               f"depth {_scalar_text(value.get('depth'))}")
    lines.head(f"{_scalar_text(value.get('returned'))} node rows returned "
               f"from {_scalar_text(value.get('reached'))} nodes the walk reached"
               + (" — TRUNCATED, more neighbours exist" if value.get("truncated")
                  else " — the walk ran out of neighbours, so this is all of them"))
    note = value.get("note")
    if note:
        lines.rows([_scalar_text(note)], "(note omitted)", key="prose:note")

    rows = [_mapping(r) for r in (value.get("nodes") or [])]
    ordered = ([r for r in rows if r.get("coordinate") == center]
               + [r for r in rows if r.get("coordinate") != center])
    lines.rows([_node_line(r) for r in ordered],
               "… {n} more node rows not shown — narrow with depth=1 and one direction",
               key=_G_NODES)

    edges = [_mapping(e) for e in (value.get("edges") or [])]
    if edges:
        lines.head("edges:")
        lines.rows([f"  {_scalar_text(e.get('from'))} -> "
                    f"{_scalar_text(e.get('to'))}" for e in edges],
                   "… {n} more edges not shown", key=_G_EDGES)
    return lines


def _render_get_node_neighbors(_args: dict, value: Any) -> str:
    return _page_get_node_neighbors(value).text()


# ── 2. query_passivhaus_metric ────────────────────────────────────────────────

QUERY_PASSIVHAUS_METRIC_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["metric", "surface_area", "u_value", "value", "unit", "formula",
                 # REQUIRED, not optional. This tool returns no citable evidence
                 # (W6.2), so the payload is the only place its provenance can
                 # be stated — a version of it that could omit the caveat would
                 # be a number wearing no label at all.
                 "inputs_source", "caveat"],
    "properties": {
        "metric": {"type": "string",
                   "enum": ["transmission_coefficient", "heat_loss_rate"]},
        "surface_area": {"type": "number", "description": "m2, as coerced by float()"},
        "u_value": {"type": "number", "description": "W/(m2K)"},
        # Nullable: transmission_coefficient takes no ΔT, and `None` is the
        # honest reading of "this metric has none" — never 0, which would be a
        # temperature difference somebody chose.
        "delta_t": {"type": ["number", "null"], "description": "K, heat_loss_rate only"},
        "value": {"type": "number"},
        "unit": {"type": "string", "enum": ["W/K", "W"]},
        # An enum, not a bare string: these are the only two formulas the executor
        # can emit, and pinning them means a third one added without a spec is a
        # logged violation rather than a sentence nobody reviewed.
        "formula": {"type": "string",
                    "enum": ["H_tr = U * A", "Q = U * A * delta_t"]},
        # An enum of one, deliberately. There is exactly one provenance this tool
        # can honestly claim, so a second value added here is a claim somebody
        # has to justify rather than a string that slides in.
        "inputs_source": {"type": "string", "enum": ["caller_supplied"]},
        "caveat": {"type": "string"},
    },
}


def _page_query_passivhaus_metric(value: Any) -> _Lines:
    """The whole payload fits; nothing here is ever dropped.

    ``head`` lines and no ``rows`` call at all, which is the strongest form of
    "this render cannot shed": there is no group for the budget to cut, so
    ``_Lines.shed()`` is 0 by construction rather than by measurement.

    ``delta_t`` is read from the PAYLOAD and never from ``args`` — the module
    docstring's first ruling. It reached the model through the computed ref's
    ``inputs`` until W6.2 removed that ref; the executor publishes it now.

    The caveat is a ``head`` line and therefore unsheddable, because this is the
    one render whose subject is not evidence: the number has no ``ref_id`` to
    open, and a figure that arrives with neither a citation nor a caveat is
    indistinguishable from a measured one.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    lines.head(f"{value.get('metric')} = {_scalar_text(value.get('value'))} "
               f"{value.get('unit')}")
    lines.head(f"formula: {value.get('formula')}")
    inputs = (f"surface_area = {_scalar_text(value.get('surface_area'))} m2, "
              f"u_value = {_scalar_text(value.get('u_value'))} W/(m2K)")
    if value.get("delta_t") is not None:
        inputs += f", delta_t = {_scalar_text(value.get('delta_t'))} K"
    lines.head(inputs)
    lines.head(f"NOT MEASURED — {value.get('caveat')}")
    return lines


def _render_query_passivhaus_metric(_args: dict, value: Any) -> str:
    return _page_query_passivhaus_metric(value).text()


# ── 3. get_thermal_bridge_data ────────────────────────────────────────────────

GET_THERMAL_BRIDGE_DATA_SCHEMA: dict = {
    "type": "object",
    # `false`, even though the payload is `{**entry}` out of a data file. Measured
    # 2026-08-28: all 28 entries of data/junction_catalog.json carry exactly these
    # ten keys. A key added to the catalogue is a field this render would not
    # show — a silent hole is precisely what this wave exists to close, so it is
    # worth one logged violation to discover it.
    "additionalProperties": False,
    "required": ["junction_id"],
    "properties": {
        "junction_id": {"type": "string"},
        "type": {"type": "string"},
        # psi XOR chi in every catalogue entry today; both are declared nullable
        # because the file carries both keys on every row and nulls one of them.
        "psi": {"type": ["number", "null"], "description": "W/(mK)"},
        "chi": {"type": ["number", "null"], "description": "W/K"},
        "description": {"type": "string"},
        "source": {"type": "string"},
        "notes": {"type": "string"},
        "certified_product_ref": {"type": "array", "items": {"type": "string"}},
        "applies_to_construction": {"type": "array", "items": {"type": "string"}},
        "length_per_joint_m": {"type": ["number", "null"]},
    },
}


def _page_get_thermal_bridge_data(value: Any) -> _Lines:
    """The number, then where it came from, then the prose.

    ``source`` is second on the page and is never abbreviated because it is this
    tool's honesty line: the catalogue's own entries say things like "conservative
    engineering default — indicative, verify with FEM", and a ψ quoted without it
    reads as a certified value. CLAUDE.md's rule is that no estimate may be
    presented as certified; here that rule is a line position.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    head = f"junction {_scalar_text(value.get('junction_id'))}"
    kind = value.get("type")
    if kind:
        head += f" (type {_scalar_text(kind)})"
    lines.head(head)
    if value.get("psi") is not None:
        lines.head(f"psi = {_scalar_text(value['psi'])} W/(mK)")
    if value.get("chi") is not None:
        lines.head(f"chi = {_scalar_text(value['chi'])} W/K")
    if value.get("psi") is None and value.get("chi") is None:
        lines.head("no psi and no chi in this catalogue entry")
    if value.get("length_per_joint_m") is not None:
        lines.head(f"length_per_joint_m = {_scalar_text(value['length_per_joint_m'])}")

    for key in ("source", "description", "notes"):
        text = value.get(key)
        if text:
            lines.rows([f"{key}: {_scalar_text(text)}"], f"({key} omitted)",
                       key=f"prose:{key}")
    applies = list(value.get("applies_to_construction") or [])
    if applies:
        lines.rows([f"applies to: "
                    + ", ".join(_scalar_text(x) for x in applies)],
                   "(applies_to_construction omitted)", key="prose:applies_to")
    products = list(value.get("certified_product_ref") or [])
    if products:
        lines.head("certified products:")
        lines.rows([f"  {_scalar_text(p)}" for p in products],
                   "… {n} more certified products not shown",
                   key="prose:certified_products")
    return lines


def _render_get_thermal_bridge_data(_args: dict, value: Any) -> str:
    return _page_get_thermal_bridge_data(value).text()


# ── 4. search_nodes ───────────────────────────────────────────────────────────

SEARCH_NODES_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query", "nodes", "returned", "match_count", "truncated",
                 "scanned"],
    "properties": {
        # The NORMALISED query — the executor lower-cases and strips it before
        # matching, and this is the string the scan actually used.
        "query": {"type": "string", "description": "lower-cased, stripped"},
        "nodes": {"type": "array", "items": _NODE_ROW},
        # THE HONESTY FIELDS, and the reason this schema is shaped as it is.
        # Until 2026-08-28 this tool stopped after 20,000 of the workbook's
        # 589,838 nodes (3.39%) and published `total: len(hits)` — the rows
        # returned, wearing the name of a census. It was not a sample of the
        # answer but a different answer: `graph_tools` records that query
        # "window" matches 56,578 nodes and the bounded scan returned 0, because
        # iteration order puts no `Windows!` cell in the first 20,000.
        #
        # The scan now visits the whole graph and counts every match, so
        # `match_count` IS a measured total and the render may say "N of M".
        # `returned` is the rows; `scanned` is the nodes visited, which is the
        # graph's size rather than a limit; `truncated` is the plain comparison
        # `match_count > returned`, with nothing to be off by one about.
        "returned": {"type": "integer", "description": "rows in `nodes`"},
        "match_count": {"type": "integer",
                        "description": "every node matching the query, counted over "
                                       "the whole graph — a measured total, not a "
                                       "shown-count"},
        "scanned": {"type": "integer",
                    "description": "nodes visited; the scan is not bounded, so this "
                                   "is the size of the graph it walked"},
        "truncated": {"type": "boolean",
                      "description": "match_count > returned — matches exist that "
                                     "`limit` kept out of `nodes`"},
        "note": {"type": "string"},
    },
}


def _page_search_nodes(value: Any) -> _Lines:
    """"N of M matching nodes" — and M is now a number somebody counted.

    This render said the opposite until 2026-08-28, and was right to: the scan
    stopped at 20,000 nodes, so "``total`` of ``scanned``" would have read as a
    hit rate over the graph and no such measurement existed. ``graph_tools`` then
    made the scan visit the whole graph and count every match, which turned
    ``match_count`` into a real total and the old refusal into a false modesty —
    the tool now knows how many nodes match and would have been hiding it.

    ``scanned`` stays on the line as the size of what was walked, never as the
    denominator of a rate. The two numbers answer different questions: ``M`` of
    ``match_count`` is how many match, ``scanned`` is how many were looked at.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    lines.head(f"search_nodes {json.dumps(str(value.get('query')), ensure_ascii=False)}: "
               f"{_scalar_text(value.get('returned'))} of "
               f"{_scalar_text(value.get('match_count'))} matching nodes shown "
               f"({_scalar_text(value.get('scanned'))} nodes scanned)")
    if value.get("truncated"):
        lines.head("TRUNCATED: matches exist beyond the ones below — raise `limit`, "
                   "or narrow with a longer query or a sheet filter")
    else:
        lines.head("every matching node is shown")
    note = value.get("note")
    if note:
        lines.rows([_scalar_text(note)], "(note omitted)", key="prose:note")
    lines.rows([_node_line(r) for r in (value.get("nodes") or [])],
               "… {n} more node rows not shown — narrow the query or pass a sheet filter",
               key=_G_NODES)
    return lines


def _render_search_nodes(_args: dict, value: Any) -> str:
    return _page_search_nodes(value).text()


# ── 5. trace_cell ─────────────────────────────────────────────────────────────

TRACE_CELL_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coord", "center", "nodes", "returned", "reached", "truncated"],
    "properties": {
        "coord": {"type": "string"},
        "center": _NODE_ROW,
        "nodes": {"type": "array", "items": _NODE_ROW,
                  "description": "the window WITHOUT the centre"},
        # `returned` is `len(coords)`, the window INCLUDING the centre, while
        # `nodes` excludes it — so the two differ by one on a normal result. Both
        # facts are in the contract so a continuation built on them cannot quietly
        # be off by one. It is NOT a total: this tool walks the same capped cone
        # `get_node_neighbors` does, and `reached` is the only size it measured.
        "returned": {"type": "integer",
                     "description": "coordinates in the window, centre included; "
                                    "`nodes` below has one fewer"},
        "reached": {"type": "integer",
                    "description": "nodes the walk touched before it stopped — the "
                                   "continuation's `scanned`"},
        "truncated": {"type": "boolean",
                      "description": "rows were dropped, or the walk stopped with a "
                                     "non-empty frontier"},
        "note": {"type": "string"},
    },
}


def _page_trace_cell(value: Any) -> _Lines:
    """The centre cell, then the window around it.

    The centre carries the value and formula the call was made for; the
    neighbourhood is context. So the centre is rendered before the counts, and
    the counts say plainly that ``returned`` includes it while the rows below do
    not.

    The centre is its own counted group. ``returned`` is the window INCLUDING the
    centre while ``nodes`` excludes it, so the payload's own count is the sum of
    the two groups — which is why the continuation reads ``_G_CENTRE`` and
    ``_G_NODES`` together and never has an off-by-one to reason about.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    lines.head(f"trace_cell {_scalar_text(value.get('coord'))}")
    center = value.get("center")
    if isinstance(center, dict):
        lines.rows([_node_line(center)], "(centre row omitted)", key=_G_CENTRE)
    lines.head(f"{_scalar_text(value.get('returned'))} coordinates in the window "
               f"(the centre included; the rows below exclude it), "
               f"{_scalar_text(value.get('reached'))} nodes reached"
               + (" — TRUNCATED" if value.get("truncated") else ""))
    note = value.get("note")
    if note:
        lines.rows([_scalar_text(note)], "(note omitted)", key="prose:note")
    lines.rows([_node_line(r) for r in (value.get("nodes") or [])],
               "… {n} more node rows not shown — use depth=1 and one direction to continue",
               key=_G_NODES)
    return lines


def _render_trace_cell(_args: dict, value: Any) -> str:
    return _page_trace_cell(value).text()


# ── 6. compare_files ──────────────────────────────────────────────────────────

_DIFF_ROW: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "value_a", "value_b"],
    "properties": {
        "coordinate": {"type": "string"},
        # `derivation.diff_graphs` reads it with `.get`, and a graph whose nodes
        # carry no `sheet` yields null rather than omitting the key.
        "sheet": {"type": ["string", "null"]},
        "value_a": {"type": ["string", "number", "boolean", "null"]},
        "value_b": {"type": ["string", "number", "boolean", "null"]},
        "formula_a": {"type": ["string", "null"]},
        "formula_b": {"type": ["string", "null"]},
        "structural": {"type": "boolean",
                       "description": "present only when the formulas differ"},
        "delta": {"type": "number",
                  "description": "value_b - value_a, present only when both are numbers"},
    },
}

COMPARE_FILES_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["file_a", "file_b", "changed_count", "changed", "only_in_a",
                 "only_in_b", "only_in_a_count", "only_in_b_count", "truncated"],
    "properties": {
        "file_a": {"type": "string", "description": "basename only"},
        "file_b": {"type": "string", "description": "basename only"},
        # The true count. `changed` is cut TWICE before it gets here —
        # `diff_graphs` to 200, then `toolkit.compare_files` to `_MAX_ROWS` (25) —
        # so `changed_count` is the only field that says how much changed.
        "changed_count": {"type": "integer"},
        "changed": {"type": "array", "items": _DIFF_ROW,
                    "description": "the largest changes first, capped at 25 rows"},
        "only_in_a": {"type": "array", "items": {"type": "string"}},
        "only_in_b": {"type": "array", "items": {"type": "string"}},
        "only_in_a_count": {"type": "integer"},
        "only_in_b_count": {"type": "integer"},
        "truncated": {"type": "boolean",
                      "description": "more than 200 cells changed "
                                     "(diff_graphs' own limit)"},
    },
}


def _diff_lines(row: Any) -> list[str]:
    """One changed cell: the values first, the formulas underneath.

    ``delta`` is ``value_b - value_a`` computed by ``derivation.diff_graphs`` — an
    engine figure — so it is quoted through ``number_text`` and never recomputed
    from the two values printed beside it. Recomputing it here would be a second
    arithmetic on the same pair, and the two would disagree the first time a float
    was involved.
    """
    row = _mapping(row)
    head = (f"{_scalar_text(row.get('coordinate'))}: "
            f"{_scalar_text(row.get('value_a'))} → "
            f"{_scalar_text(row.get('value_b'))}")
    if "delta" in row:
        head += f" (delta {_scalar_text(row['delta'])})"
    if row.get("structural"):
        head += " [structural]"
    out = [head]
    if row.get("formula_a") is not None or row.get("formula_b") is not None:
        for side in ("a", "b"):
            formula = row.get(f"formula_{side}")
            if formula is None:
                out.append(f"  {side}: (no formula)")
            elif len(str(formula)) <= _FORMULA_CHARS:
                out.append(f"  {side}: {_scalar_text(formula)}")
            else:
                out.append(f"  {side}: (formula omitted, {len(str(formula))} chars)")
    return out


def _page_compare_files(value: Any) -> _Lines:
    """Counts, then the changed cells, then the coordinates unique to one side.

    The changed rows carry the numbers and go first; ``only_in_a`` / ``only_in_b``
    are up to 200 coordinates each and go last, after the counts that summarise
    them — so when the budget cuts them the model still has the two totals the
    engine measured.

    The changed cells go through ``blocks`` rather than ``rows``: one changed cell
    is up to three lines and the two formulas explain the delta above them, so an
    item is emitted whole or not at all. Line-at-a-time, this render could put a
    coordinate and its two values on the page and drop the formulas that account
    for them — and its trailer would then count lines while the descriptor counted
    rows, which is the same two-definitions defect one level down.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    file_a, file_b = value.get("file_a"), value.get("file_b")
    lines.head(f"compare_files {_scalar_text(file_a)} → {_scalar_text(file_b)}")
    lines.head(f"{_scalar_text(value.get('changed_count'))} cells changed; "
               f"{_scalar_text(value.get('only_in_a_count'))} only in "
               f"{_scalar_text(file_a)}, "
               f"{_scalar_text(value.get('only_in_b_count'))} only in "
               f"{_scalar_text(file_b)}"
               + (" — TRUNCATED, the changed list is capped" if value.get("truncated")
                  else ""))

    changed = list(value.get("changed") or [])
    lines.blocks([_diff_lines(row) for row in changed],
                 "… {n} more changed cells not shown; `changed_count` above "
                 "is the real total", key=_G_CHANGED)

    for group, key, count_key in ((_G_ONLY_A, "only_in_a", "only_in_a_count"),
                                  (_G_ONLY_B, "only_in_b", "only_in_b_count")):
        coords = list(value.get(key) or [])
        if not coords:
            continue
        name = file_a if group == _G_ONLY_A else file_b
        lines.head(f"only in {_scalar_text(name)} "
                   f"({_scalar_text(value.get(count_key))}):")
        lines.rows([f"  {_scalar_text(c)}" for c in coords],
                   "  … {n} more not shown", key=group)
    return lines


def _render_compare_files(_args: dict, value: Any) -> str:
    return _page_compare_files(value).text()


# ── 7. list_component_options ─────────────────────────────────────────────────

_RANKED_ROW: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["value"],
    "description": "one ranked option; the ranking number is uf, ug or "
                   "hr_efficiency depending on the catalogue family",
    "properties": {
        "value": {"type": "string", "description": "the catalogue string, verbatim"},
        "uf": {"type": "number", "description": "frame U-value, W/(m2K), lower is better"},
        "ug": {"type": "number",
               "description": "glazing U-value, W/(m2K), lower is better"},
        "g": {"type": "number", "description": "g-value, alongside ug"},
        "hr_efficiency": {"type": "number",
                          "description": "heat-recovery efficiency, higher is better"},
        "electric_w_per_m3h": {"type": "number"},
    },
}

_BREAKING_SLOT: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coord", "breaks_with", "note"],
    "properties": {
        "coord": {"type": "string"},
        "current": {"type": ["string", "number", "boolean", "null"]},
        # `phpp_graph_eval._remember_breaking` appends `str(value)`, so these are
        # always strings even when the value written was not.
        "breaks_with": {"type": "array", "items": {"type": "string"}},
        "note": {"type": "string"},
    },
}

LIST_COMPONENT_OPTIONS_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "coordinate", "attributes", "ranked_by_u", "ranked_note",
                 "breaking_slots", "apply_with", "usable_count",
                 "reserved_empty_slots", "write_targets", "write_target_count",
                 "returned", "truncated", "window_warning", "options"],
    "properties": {
        "note": {"type": "string"},
        "coordinate": {"type": "string"},
        "current": {"type": ["string", "number", "boolean", "null"],
                    "description": "the pick this cell holds today"},
        "lever": {"type": ["string", "null"]},
        "option_list": {"type": ["string", "null"],
                        "description": "the named range the validation points at"},
        "attributes": {
            "type": "object",
            # A map keyed by option NAME — the keys are catalogue strings, so the
            # schema describes the values and says the keys are open on purpose.
            "additionalProperties": {"type": "object",
                                     "additionalProperties": {"type": "number"}},
            "description": "option name -> {attribute: number} from this workbook's "
                           "own catalogue rows",
        },
        "ranked_by_u": {"type": "array", "items": _RANKED_ROW},
        "ranked_note": {"type": "string"},
        "breaking_slots": {"type": "array", "items": _BREAKING_SLOT},
        "source": {"type": ["string", "null"], "description": "cited_as"},
        "apply_with": {
            "type": "object",
            "additionalProperties": False,
            "required": ["tool"],
            "properties": {
                "tool": {"type": ["string", "null"]},
                "changes": {"type": "object",
                            "additionalProperties": {"type": "string"}},
                "writes_cells": {"type": ["integer", "null"]},
                "how": {"type": "string",
                        "description": "why no lever writes this cell — a refusal to "
                                       "claim a KPI effect, not a fallback"},
            },
        },
        "option_count": {"type": ["integer", "null"],
                         "description": "entries in the validation list, "
                                        "placeholders included"},
        "usable_count": {"type": "integer"},
        "reserved_empty_slots": {"type": "integer"},
        "write_targets": {"type": "array", "items": {"type": "string"},
                          "description": "at most 8 of the cells the lever writes"},
        "write_target_count": {"type": "integer"},
        "returned": {"type": "integer", "description": "names in `options` below"},
        "truncated": {"type": "boolean", "description": "usable options beyond `limit`"},
        "window_warning": {"type": "string"},
        "options": {"type": "array",
                    "items": {"type": ["string", "number", "boolean"]},
                    "description": "the usable names, verbatim, for copying back"},
    },
}


def _ranked_line(index: int, row: dict) -> str:
    """One ranked option, NUMBERED — because the payload's own note says so.

    ``ranked_note`` tells the model to "pick from it by number, not by
    manufacturer reputation". A render that dropped the numbering would make the
    tool's own instruction false, so the numbering is part of the contract rather
    than decoration. The attribute keys are taken in the row's own order, so the
    family's ranking number (uf / ug / hr_efficiency) is never hard-coded here.
    """
    name = _scalar_text(row.get("value"))
    attrs = ", ".join(f"{_scalar_text(k)} {_scalar_text(v)}"
                      for k, v in row.items() if k != "value")
    return f"  {index}. {name}" + (f" — {attrs}" if attrs else "")


def _page_list_component_options(value: Any) -> _Lines:
    """The order here IS the fix this wave exists for.

    CLAUDE.md, 2026-08-23: ``ranked_by_u`` "was dropped by compaction because 60
    option names fill the 3,000-char keep budget", and test 7's iteration 4 then
    wrote "I did not exhaustively rank all 199 units by heat-recovery efficiency"
    two rounds after the tool had ranked them. ``brain.ENUMERATION_KEYS`` fixed the
    ordering for the COMPACTED copy; this render fixes it for the fresh one.

    So: identity and provenance, then how to apply a pick, then the slots proven
    to break this workbook (a safety fact — writing one of those values broke the
    model on a measured run), then the ranking, then the counts, then the tool's
    prose, and only then the long name list and the per-option attribute map. The
    names are the compressible part; the ranking carries the best twelve of them
    anyway, with their numbers.

    **Two sentences on this page were advice the model could not follow, and both
    are now conditional on the ceiling.** ``limit`` is advertised as "Options to
    return (1-60, default 30)" and the executor clamps at
    :data:`_OPTION_LIMIT_CEILING`, so at 60 rows in hand "raise ``limit`` for the
    rest" instructs the model to spend a session-backed call that returns the
    identical page. And when it is the RENDER's budget that dropped the names — the
    payload held them — a higher ``limit`` hands this render more rows to shed and
    changes nothing the model reads. Both notes now say which of the two happened.
    """
    lines = _Lines(_BODY_BUDGET_CHARS)
    head = f"list_component_options at {_scalar_text(value.get('coordinate'))}"
    lever = value.get("lever")
    if lever:
        head += f" — lever {_scalar_text(lever)}"
    option_list = value.get("option_list")
    if option_list:
        head += f", list {_scalar_text(option_list)}"
    lines.head(head)

    source = value.get("source")
    if source:
        lines.rows([f"source: {_scalar_text(source)}"], "(source omitted)",
                   key="prose:source")
    if "current" in value:
        lines.rows([f"current: {_scalar_text(value.get('current'))}"],
                   "(current pick omitted)", key="prose:current")

    apply_with = _mapping(value.get("apply_with"))
    if apply_with.get("tool"):
        changes = _mapping(apply_with.get("changes"))
        pairs = ", ".join(f"{_scalar_text(k)} = {_scalar_text(v)}"
                          for k, v in changes.items())
        writes = apply_with.get("writes_cells")
        lines.rows([f"apply: {_scalar_text(apply_with['tool'])} with {pairs}"
                    + (f" (writes {_scalar_text(writes)} cells)"
                       if writes is not None else "")],
                   "(apply_with omitted)", key="prose:apply_with")
    elif apply_with.get("how"):
        lines.rows([f"apply: {_scalar_text(apply_with['how'])}"],
                   "(apply_with omitted)", key="prose:apply_with")

    breaking = [_mapping(b) for b in (value.get("breaking_slots") or [])]
    if breaking:
        lines.head("BROKEN WRITE SLOTS on this workbook:")
        lines.rows([f"  {_scalar_text(b.get('coord'))} "
                    f"(current {_scalar_text(b.get('current'))}) "
                    f"breaks with: "
                    + ", ".join(_scalar_text(v) for v in (b.get('breaks_with') or []))
                    + f" — {_scalar_text(b.get('note'))}" for b in breaking],
                   "  … {n} more broken slots not shown", key="prose:breaking_slots")

    ranked = [_mapping(r) for r in (value.get("ranked_by_u") or [])]
    if ranked:
        lines.head("ranked_by_u (best first):")
        lines.rows([_ranked_line(i + 1, r) for i, r in enumerate(ranked)],
                   "  … {n} more ranked options not shown", key="prose:ranked_by_u")
    ranked_note = value.get("ranked_note")
    if ranked_note:
        lines.rows([f"ranked_note: {_scalar_text(ranked_note)}"],
                   "(ranked_note omitted)", key="prose:ranked_note")

    returned = value.get("returned")
    at_ceiling = isinstance(returned, int) and not isinstance(returned, bool) \
        and returned >= _OPTION_LIMIT_CEILING
    lines.head(f"{_scalar_text(returned)} names below; "
               f"option_count {_scalar_text(value.get('option_count'))}, "
               f"usable {_scalar_text(value.get('usable_count'))}, "
               f"reserved empty slots {_scalar_text(value.get('reserved_empty_slots'))}"
               + ((" — TRUNCATED, and `limit` is already at its "
                   f"{_OPTION_LIMIT_CEILING} ceiling: the rest cannot be listed"
                   if at_ceiling else " — TRUNCATED, raise `limit` for the rest")
                  if value.get("truncated") else ""))
    targets = list(value.get("write_targets") or [])
    if targets:
        lines.rows([f"write targets ({_scalar_text(value.get('write_target_count'))}): "
                    + ", ".join(_scalar_text(t) for t in targets)],
                   "(write targets omitted)", key="prose:write_targets")

    for key in ("note", "window_warning"):
        text = value.get(key)
        if text:
            lines.rows([f"{key}: {_scalar_text(text)}"], f"({key} omitted)",
                       key=f"prose:{key}")

    options = list(value.get("options") or [])
    if options:
        lines.head("options (copy one exactly):")
        # The remedy depends on WHO cut, and only one of the two is an action:
        # rows the producer never sent are recovered by a higher `limit`, rows
        # this render dropped are not — it would shed them again.
        lines.rows([f"  {_scalar_text(o)}" for o in options],
                   "  … {n} more names not shown — this page is full, so a higher "
                   "`limit` cannot add them; only the names above are safe to copy",
                   key=_G_OPTIONS)

    attributes = _mapping(value.get("attributes"))
    if attributes:
        lines.head("attributes:")
        lines.rows([f"  {_scalar_text(name)}: "
                    + ", ".join(f"{_scalar_text(k)} {_scalar_text(v)}"
                                for k, v in _mapping(attrs).items())
                    for name, attrs in attributes.items()],
                   "  … {n} more attribute rows not shown", key="prose:attributes")
    return lines


def _render_list_component_options(_args: dict, value: Any) -> str:
    return _page_list_component_options(value).text()


def _presentation_list_component_options(_args: dict, _value: Any) -> dict:
    """``{"card": "options"}`` — the view this payload belongs in, unconditionally.

    **Why it reads neither argument.** The card names a VIEW CLASS, and which
    class a tool's output belongs to is a property of the TOOL, not of the run:
    every success payload this executor can return is a catalogue of certified
    component names with an attribute row each — whether it carries 4 names or 84,
    whether ``lever`` resolved or ``apply_with.how`` refused, and whether a
    breaking write slot was found. Branching on the payload would mean two runs of
    one tool opening two different panels for a reason the user cannot see. The
    parameters stay in the signature because ``ToolSpec.presentation_meta`` is
    declared ``Callable[[dict, Any], dict]``; they are ``_``-prefixed exactly as
    the seven renders in this module mark ``_args``, which is this module's own
    way of saying "read, and deliberately unused".

    **A FRESH dict per call, never a module constant returned by reference.**
    ``tool_spec.assert_pure_render`` compares two calls with ``_dump``
    (``tool_spec.py:1312``), so a shared object would pass its purity check just
    as happily. The consumer is ``events.tool_result``, which today only reads
    ``meta["card"]`` — but one caller that ever pops or rewrites the key would
    re-key every subsequent call of this tool for the life of the worker, silently:
    the same class of defect as ``tool_spec._NO_ATTRS`` before it was made a
    ``MappingProxyType`` (CLAUDE.md, 2026-08-24). The literal costs **0.000069 ms**
    a call (``timeit``, 1e6 reps, best of 5, this machine), against a tool that
    compiles a workbook — 88 s in the container, and 2.326 s for a warm-cache
    ``compare_files`` measured here. (That 88 s anchored a ``_SESSION_TIMEOUT_S``
    = 120 s this module used to declare and no longer does; the workload figure is
    unchanged, the withdrawal is explained at the registration block below.)

    **Not validated against ``events.CARD_KINDS`` here, deliberately.** This
    module describes payloads; ``app/events.py`` describes the wire, and a spec
    module that imported the emitter to check its own spelling would put the
    vocabulary's only guard inside the thing it guards. The membership is asserted
    in this group's test against ``events.CARD_KINDS`` itself, so a typo is red in
    the fast suite rather than a WARNING line in production — and the seven names
    still live in exactly one place.
    """
    # `list_component_options` -> `ComponentOptionsView` in
    # `web/src/components/ToolResultView.tsx` (`TOOL_VIEWS`, read 2026-08-30).
    # The group's test asserts that component is both DEFINED and REGISTERED
    # there: a card whose view is named in the key domain but missing from the
    # dispatch is the empty-expanded-box defect that file's own docstring records.
    return {"card": "options"}


# ── the continuation: how much of the result you are looking at ───────────────
#
# A `render` is authored before `brain._fit_text` runs, so no string it emits can
# state both how many rows the producer had and how many survived the cutter —
# `tool_spec`'s module docstring measures both halves of that. The fact therefore
# travels BESIDE the render, as the descriptor `tool_spec.CONTINUATION_SCHEMA`
# describes, allocated by `brain._tool_message` as its own payload key.
#
# **`shown` is what the RENDER EMITTED, and every continuation below gets it by
# running the render.** That is the correction of 2026-08-29 and it is the whole
# unit. The renders here shed rows against `_BODY_BUDGET_CHARS` *before*
# `brain._fit_text` is ever reached, so a descriptor that counts the payload
# describes a page that does not exist: measured on `trace_cell` at the advertised
# `max_nodes=60` default with 60 production-shaped rows, `{"shown": 60, "total":
# 60, "basis": "complete"}` over a page carrying 10 node rows and saying so.
# The five tools measured with the same probe reported `complete` while withholding
# 30 (`get_node_neighbors`, 40 rows), 40 (`search_nodes`, limit 50), 50
# (`trace_cell`) and 39 (`list_component_options`, 60 names) items.
#
# The render is PURE — `tool_spec.assert_pure_render` proves it on every golden —
# so "what the render emitted" is a deterministic function of `(args, value)` and
# a 2-argument continuation can compute it. It does so by BUILDING THE PAGE, not
# by re-deriving the budget arithmetic: a second implementation of "how many rows
# fit in 4,000 characters" is a second thing to keep in step, and this module's
# own history says what a copied rule costs. Each render is therefore split into a
# `_page_*` that returns the `_Lines` and a `_render_*` that calls `.text()` on
# it; the continuation calls the same `_page_*` and reads `_Lines.count`.
#
# The cost is one extra render per tool result. Measured on this worktree
# (`timeit`, best of 5 x 1,000 calls, at the same worst-case shapes the group's
# ceiling test drives — 200 production-shaped node rows, the 84-name catalogue
# with an attribute row each): `_page_trace_cell` **0.435 ms**,
# `_page_list_component_options` **0.179 ms**. Against a tool call this module
# declares a 120-second ceiling for, and a workbook compile CLAUDE.md measures at
# 88 s, that is not a cost to reason about.
#
# **The five graph tools' continuations are still NOT written here.** They live in
# `app/harness/graph_tools.py` beside their executors and reach this module as
# `graph_tools.CONTINUATIONS`, which that module publishes as the seam for this
# one. The reason is the one this module's own docstring opens with: a
# continuation has to reason about the caps that cut the result, those caps are
# `graph_tools`' constants (`SEARCH_LIMIT_MAX`, `WINDOW_NODES_MAX`,
# `MAX_WALK_DEPTH`), and a copy of them here would be a second source of truth for
# the same numbers — the defect `graph_tools._file_path` already paid for once,
# when a copied resolver went on opening another owner's workbook after the
# original was fenced. Wiring a callable across the seam costs nothing; copying
# three integers across it costs the next person who changes one.
#
# What this module now adds to them is the half `graph_tools` cannot see, and only
# that half: `graph_tools` owns `basis`, `total`, `scanned` and `next_arg` because
# it owns the caps; this module owns `shown` and the refusal of `complete` because
# it owns the page. `_render_aware` below is that composition, and it never reads
# a cap.
#
# The two tools whose continuations ARE here are `toolkit`'s, and they are the two
# that can state a real total:
#
# * `compare_files` — `derivation.diff_graphs` walks the full node intersection
#   with no early stop and returns `changed_count` / `only_in_a_count` /
#   `only_in_b_count` beside the sliced lists. Those are measured totals.
# * `list_component_options` — `usable` is built from every non-placeholder row of
#   the validation list and only then cut to `limit`, so `usable_count` counts a
#   set that was fully enumerated.
#
# Neither ever early-stops, so neither ever emits `scanned`, and `basis:
# "complete"` from either is a claim the payload's own numbers AND the page prove.
#
# **Counts are counted, never read off a count field**, wherever both are
# available. A self-reported count is what `harness/graph_tools.py` published as
# `"total": len(hits)` on three tools until 2026-08-28 — a shown-count wearing the
# name "total", capped by the loop's own `limit` and therefore unable to exceed
# what was already on the page. Trusting such a field is how it would have spread
# from the executor into the contract.

#: The ceiling `toolkit.list_component_options` clamps `limit` to
#: (`toolkit._OPTION_ROWS_MAX`), advertised to the model in the argument's own
#: description as "Options to return (1-60, default 30)". A `next_arg` has to know
#: when the knob is already at its stop: suggesting `limit=84` to a tool that
#: clamps at 60 is a continuation that returns 60 and then says the same thing
#: again next turn.
#:
#: Not imported from `toolkit`: `app/tool_specs/*` is imported by
#: `tool_spec.load_specs()` and `toolkit` imports `tool_spec`, so the import would
#: be a cycle in service of one integer. This is the one bound in this module that
#: cannot be reached for across a seam, and the group's test asserts the two agree
#: rather than assuming it — `toolkit._OPTION_ROWS_MAX == _OPTION_LIMIT_CEILING`,
#: plus the advertised description still saying "1-60".
_OPTION_LIMIT_CEILING = 60


def _count(value: Any, key: str) -> int | None:
    """A non-negative integer count out of the payload, or ``None`` if it is not one.

    ``bool`` is rejected explicitly. It is an ``int`` subclass in Python and is
    NOT an integer to the validator (``tool_spec.PRIMITIVE_TYPES``), so a ``True``
    arriving here as a count would build a descriptor that
    ``tool_spec.check_continuation`` rejects and ``continuation_for`` then drops —
    the note lost for a reason nobody reading the payload could see.
    """
    n = _mapping(value).get(key)
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        return None
    return n


def _rows(value: Any, key: str) -> int | None:
    """How many elements the PAYLOAD carries under ``key``, or ``None``.

    ``None`` for a missing or non-list key rather than ``0``: every key this is
    called with is ``required`` in its tool's own output schema, so its absence
    means the payload is not the shape being described, and a zero there would be
    a count of a list nobody found.

    This is no longer where ``shown`` comes from — that is ``_Lines.count`` — and
    it is deliberately kept for the one thing it is still right about: proving
    that a stated population is not BELOW what the payload already holds.
    """
    rows = _mapping(value).get(key)
    return len(rows) if isinstance(rows, list) else None


def _from_page(page: _Lines, parts: list[tuple[tuple[str, ...], int | None]], *,
               next_arg: dict | None = None,
               also_cut: bool = False) -> dict | None:
    """The descriptor for a page made of counted groups. One arithmetic, one place.

    ``parts`` pairs the ``_Lines`` groups whose population is published with that
    population — ``None`` where nobody counted it. A tuple of keys rather than one
    key because ``trace_cell``'s payload states a single count (``returned``) over
    two groups, the centre row and the window, and splitting a number the producer
    did not split would be inventing one.

    Three ways a page can be shorter than the answer, and they are decided in this
    order because the order is the order of the REMEDY:

    1. **the render dropped items** — from a counted group, or from any other
       group on the page (``_Lines.shed``). ``basis`` is ``render_capped`` and
       ``next_arg`` is dropped whatever the caller offered: a knob that feeds more
       rows to a render already shedding them changes nothing the model reads, and
       an argument that changes nothing is a false promise. This is the branch that
       did not exist before 2026-08-29, and its absence is what let ``complete``
       stand over a ``trace_cell`` page that had dropped 50 of 60 node rows.
    2. **the producer sliced** — a stated population exceeds what the payload
       carried, or the caller says so through ``also_cut`` (``write_targets`` is
       ``targets[:8]`` beside a real count, which no arithmetic over the rendered
       page can see). ``basis`` is ``capped_by_limit`` and ``next_arg`` stands.
    3. otherwise **nothing was left out** — ``complete``, which by construction has
       ``total == shown``: every group emitted everything it was handed and every
       population equalled what was handed.

    ``total`` in branch 1 is dropped to ``None`` when it does not strictly exceed
    ``shown``. Two ways that happens and both are honest as ``null``: a group with
    no published population lost rows (an edge, an attribute row), so what exists
    is genuinely not known; or one of the counted populations is ``None`` already.
    ``check_continuation`` forbids ``render_capped`` with ``total == shown`` for
    exactly this reason — that pair is ``complete`` wearing another label.

    ``None`` — no descriptor at all — when a stated population is BELOW what the
    payload holds. That is not a smaller answer but a self-contradicting payload,
    and publishing it as a total would put "2 of 1" in front of the model.
    """
    counted: list[str] = [key for keys, _ in parts for key in keys]
    shown = 0
    total = 0
    total_known = True
    render_cut = False
    producer_cut = bool(also_cut)
    for keys, population in parts:
        emitted = sum(page.count(key)[0] for key in keys)
        handed = sum(page.count(key)[1] for key in keys)
        shown += emitted
        if emitted < handed:
            render_cut = True
        if population is None:
            total_known = False
        elif population < handed:
            return None
        else:
            producer_cut = producer_cut or population > handed
            total += population
    if page.shed(ignore=counted):
        render_cut = True

    if render_cut:
        stated = total if total_known else None
        if stated is not None and stated <= shown:
            stated = None
        return {"shown": shown, "total": stated, "basis": "render_capped",
                "next_arg": None}
    if producer_cut:
        return {"shown": shown, "total": total if total_known else None,
                "basis": "capped_by_limit", "next_arg": next_arg}
    if not total_known:
        return None
    return {"shown": shown, "total": total, "basis": "complete", "next_arg": None}


def _continuation_compare_files(_args: dict, value: Any) -> dict | None:
    """One descriptor over all three row families, because a diff is one answer.

    The render prints three lists — the changed cells, then the coordinates only
    in A, then those only in B — and ``diff_graphs`` measured the true size of
    each before cutting it. So ``total`` is the sum of three engine counts of a
    full walk, and ``shown`` is the sum of what the page actually carries of each.

    Summing is what makes ``complete`` trustworthy. Describing ``changed`` alone
    would let a diff with 3 changed cells and 200 of 5,000 coordinates unique to A
    report ``complete`` — "nothing was left out" about a result that left out
    4,800 rows. The per-family detail is not lost: the render's second line quotes
    all three of the engine's counts, and quotes them ABOVE the rows through
    ``head``, so a budget cut takes rows and never the totals.

    ``next_arg`` is ``None`` and cannot be otherwise: ``compare_files`` advertises
    ``file_a`` and ``file_b``, and nothing else. There is no argument that returns
    more of this result, so there is no argument to name — which is the rule that
    stops a descriptor inventing an ``offset`` no tool of this group accepts.
    """
    totals = [_count(value, k) for k in
              ("changed_count", "only_in_a_count", "only_in_b_count")]
    held = [_rows(value, k) for k in ("changed", "only_in_a", "only_in_b")]
    if any(part is None for part in totals + held):
        return None
    page = _page_compare_files(value)
    return _from_page(page, [((_G_CHANGED,), totals[0]),
                             ((_G_ONLY_A,), totals[1]),
                             ((_G_ONLY_B,), totals[2])])


def _continuation_list_component_options(_args: dict, value: Any) -> dict | None:
    """``usable_count`` is a real total, so this tool can say "N of M" and mean it.

    **The published population is the option NAMES and nothing else**, and that is
    a decision rather than an omission. ``attributes`` and ``ranked_by_u`` are
    decorations of names that are already on the page — losing an attribute row
    hides a number about a name the model can still see and copy, not a name — and
    the payload states no count for either that a total could be built from. So
    they are uncounted groups: their loss cannot shrink ``shown``, and through
    ``_Lines.shed`` it does the one thing it must, which is to make ``complete``
    unsayable. That is also the answer to the failure CLAUDE.md records for
    2026-08-23, where a dropped ``ranked_by_u`` was read as "the tool returned
    nothing".

    **``next_arg`` must be an action the model can actually take**, and here there
    are three ways it is not:

    * the payload already holds the ceiling's worth. ``limit`` is advertised
      "1-60" and the executor clamps at :data:`_OPTION_LIMIT_CEILING`, so 60 is a
      stop, not a step. The suggestion is clamped to it and then withheld when it
      would not exceed what is already shown.
    * the RENDER dropped names. Then the knob does not control the page at all: a
      higher ``limit`` hands this render more rows to shed. ``_from_page`` drops
      ``next_arg`` on that branch, and the render's own trailer says the same
      thing in the sentence the model reads.
    * nothing was cut. Then there is nothing to continue to.

    ``complete`` additionally requires the write-target list to be whole.
    ``write_targets`` is ``targets[:8]`` beside a real ``write_target_count``, so a
    lever writing more than eight slots would otherwise let a payload with a short
    list of cells report that nothing was left out — a producer slice no reading of
    the page can detect, which is what ``also_cut`` exists for.
    """
    held = _rows(value, "options")
    total = _count(value, "usable_count")
    if held is None or total is None or total < held:
        return None
    targets_shown = _rows(value, "write_targets")
    targets_total = _count(value, "write_target_count")
    targets_cut = (targets_shown is None or targets_total is None
                   or targets_shown != targets_total)
    reachable = min(total, _OPTION_LIMIT_CEILING)
    next_arg = ({"name": "limit", "value": reachable}
                if reachable > held else None)
    page = _page_list_component_options(value)
    return _from_page(page, [((_G_OPTIONS,), total)],
                      next_arg=next_arg, also_cut=targets_cut)


def _graph_continuation(name: str):
    """``graph_tools``' own continuation for ``name``, across the published seam.

    Raises at import time when the seam is missing an entry, for the reason every
    other check in this module raises at import time: the alternative is a spec
    registering with ``continuation=None``, which is byte-identical to a tool that
    was considered and found always-complete. A silent downgrade from "declared" to
    "declined" is the shape of gap this wave exists to close.
    """
    fn = graph_tools.CONTINUATIONS.get(name)
    if not callable(fn):
        raise ToolSpecError(
            f"graph_and_compare: graph_tools.CONTINUATIONS has no continuation for "
            f"{name!r} — the spec would register without one, which reads as "
            "'this tool is always complete' rather than as a missing wire")
    return fn


def _render_aware(name: str, page_of, keys: tuple[str, ...]):
    """``graph_tools``' continuation for ``name``, corrected by what the page shows.

    The seam stays exactly where it was: ``graph_tools`` decides ``basis``,
    ``total``, ``scanned`` and ``next_arg``, because those are functions of the
    caps it owns, and **not one cap is read here**. What this wrapper adds is the
    half that module cannot see — how many of the rows it handed over survived
    this module's render.

    Four outcomes:

    * **the render dropped nothing.** The descriptor is returned unchanged, after
      one check: the rows this render emitted must equal the ``shown`` the producer
      published. They are two counts of the same set, and a disagreement means
      ``keys`` no longer names the groups that carry the producer's population —
      a wiring fault, so the descriptor is DECLINED rather than published with
      whichever number happens to be at hand.
    * **the producer had already stopped walking** (``early_stopped``).
      ``shown`` becomes what the page carries and everything else stands.
      ``early_stopped`` is kept in preference to ``render_capped`` because it is
      the stronger statement — ``total: null``, nobody counted the rest — and
      because it is the only basis allowed to carry ``scanned``, which is a
      measurement this walk actually made. Relabelling would trade a fact for an
      adjective. ``next_arg`` goes, for the reason it goes everywhere else: raising
      ``max_nodes`` cannot help a render that is already shedding.
    * **the producer said the result was whole** and the render then cut it. That
      is the blocker this unit closes, and the honest label is ``render_capped``.
      The producer's total stands when it strictly exceeds what the page shows;
      otherwise it drops to ``null``, because what was lost was an edge or a note
      whose population nobody published.
    * **the producer declared no continuation at all** (``query_passivhaus_metric``
      and ``get_thermal_bridge_data``, class D — one computed scalar, one catalogue
      record). ``None`` stands while the page is whole, which on those two is every
      real payload: the longest of the 28 catalogue entries renders to 1,200
      characters against a 4,000-character budget. If one ever did shed, silence
      would be the same defect in the one place nobody was watching, so a
      ``render_capped`` descriptor is emitted instead.
    """
    producer = _graph_continuation(name)

    def continuation(args: dict, value: Any) -> dict | None:
        # Declined before the page is built, not caught after. `graph_tools`'
        # own `_payload` refuses a non-dict for the reason this module's group
        # test states: `tool_spec.continuation_for` would catch the AttributeError
        # a render raises on it and drop the descriptor, but "declined" and
        # "crashed and was swallowed" are different states to debug, and the
        # second costs a log line on a result that may have taken 55 seconds.
        if not isinstance(value, dict):
            return None
        page = page_of(value)
        emitted = sum(page.count(key)[0] for key in keys)
        handed = sum(page.count(key)[1] for key in keys)
        cut = emitted < handed or bool(page.shed(ignore=keys))
        base = producer(args, value)
        if base is None:
            if not cut:
                return None
            return {"shown": emitted, "total": None, "basis": "render_capped",
                    "next_arg": None}
        if not isinstance(base, dict) or "shown" not in base:
            return None
        if not cut:
            return base if base["shown"] == emitted else None
        if base.get("basis") == "early_stopped":
            return {"shown": emitted, "total": None, "basis": "early_stopped",
                    "scanned": base.get("scanned"), "next_arg": None}
        total = base.get("total")
        stated = total if isinstance(total, int) and not isinstance(total, bool) \
            and total > emitted else None
        return {"shown": emitted, "total": stated, "basis": "render_capped",
                "next_arg": None}

    continuation.__name__ = f"{name}_continuation_over_the_page"
    #: The seam, kept reachable so the group's test can assert the delegation is
    #: to `graph_tools`' own callable and not to a re-implementation of it.
    continuation.delegates_to = producer  # type: ignore[attr-defined]
    return continuation


# ── registration ──────────────────────────────────────────────────────────────
#
# NO SPEC HERE DECLARES `timeout_s`, AND THAT IS THE MEASUREMENT, NOT AN OMISSION.
# ==============================================================================
# This block used to declare seven of them — 120.0 on `list_component_options`,
# `get_node_neighbors`, `search_nodes` and `trace_cell`; 300.0 on `compare_files`;
# `settings.BRAIN_EXPENSIVE_TOOL_S` (10.0) on `query_passivhaus_metric` and
# `get_thermal_bridge_data` — each with a paragraph anchoring the number to a real
# compile measurement. Every one of those anchors was true. The declarations were
# still false, because a ceiling is a promise about STOPPING and none of these
# tools can stop.
#
# `timeout_s` means, per `tool_spec.ToolSpec`: *while I run I read*
# `tool_spec.check_cancelled()` *often enough that a spent budget stops me.*
# Measured 2026-08-31 on this branch, through the real `toolkit.dispatch` seam,
# against the real 589,838-node / 1,415,930-edge compiled graph
# (`phpp-graph/build/compiled_graph.json.gz`), with each spec's budget replaced by
# **1 ms** — already spent before the executor's first statement — and a
# read-counting `CancelToken` installed:
#
#   tool                       budget   elapsed   token reads   outcome
#   compare_files               300 s    2.326 s        0        ran to COMPLETION
#   search_nodes                120 s    0.124 s        0        ran to COMPLETION
#   query_passivhaus_metric      10 s    0.000 s        0        ran to COMPLETION
#   get_thermal_bridge_data      10 s    0.000 s        0        ran to COMPLETION
#   get_node_neighbors          120 s    0.000 s        0        ran to its own error
#   trace_cell                  120 s    0.000 s        0        ran to its own error
#   list_component_options      120 s    0.000 s        0        ran to its own error
#
# (medians of 3 warm reps each. "ran to its own error" is an unrelated
# pre-existing failure, reported alongside this unit -- not a stop; a tool that
# cannot run at all certainly cannot honour a ceiling.)
#
# **Zero reads, zero stops, seven for seven.** `compare_files` is the clearest:
# handed a budget of one millisecond it delivered a COMPLETE comparison 2,326
# milliseconds later, and would have done the same at 300 s against two real
# workbooks the container compiles at 88 s each. That is the
# `ventilation_hr_efficiency` shape CLAUDE.md records — accepted, reported
# applied, and wrong — and it is why the correct repair is to withdraw the
# declaration rather than to lower the number.
#
# The control, same harness, same process: a probe executor spinning 0.400 s under
# a 0.05 s budget stops at **0.050 s** with `TOOL_TIMEOUT` when it calls
# `tool_spec.check_cancelled()`, and runs the full **0.400 s** when it does not.
# The mechanism works. Nothing here uses it.
#
# **To declare one again**, in this file or any other: make the executor call
# `tool_spec.check_cancelled()` in the loop where it spends its time (for these
# tools that is `graph_tools._iter_coord_label`'s consumer, `graph_tools._neighbors`'
# BFS frontier, and `toolkit.compare_files`' per-sheet walk — none of them owned by
# this file), then add the tool to `DRIVE_CASES` in
# `tests/test_timeout_declaration.py`. That gate fails on a declaration with no
# drive case AND on a drive case that does not stop, so neither half can be
# skipped. The numbers above are kept because they were right about the workload
# and are the ceilings to reinstate on the day the polling lands.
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



LIST_COMPONENT_OPTIONS = register(ToolSpec(
    name="list_component_options",
    parameters=_parameters(tool_schemas.TOOLS, "list_component_options"),
    output_schema=LIST_COMPONENT_OPTIONS_SCHEMA,
    render=_render_list_component_options,
    presentation_meta=_presentation_list_component_options,
    continuation=_continuation_list_component_options,
))

COMPARE_FILES = register(ToolSpec(
    name="compare_files",
    parameters=_parameters(tool_schemas.TOOLS, "compare_files"),
    output_schema=COMPARE_FILES_SCHEMA,
    render=_render_compare_files,
    continuation=_continuation_compare_files,
))

# The five graph specs are BUILT unconditionally and REGISTERED only under
# ``PLATFORM_HARNESS_GRAPH_TOOLS`` — the same flag that merges their executors into
# ``toolkit.EXECUTORS`` and their schemas into ``tool_schemas.TOOLS``. Registering
# them unconditionally would make ``tool_spec.unexpected_specs()`` report five
# specs for tools nothing can dispatch the moment the flag is turned off, and
# ``tests/test_tool_spec.py`` asserts that list is empty. Their PARAMETERS come
# from ``graph_tools.TOOLS`` rather than ``tool_schemas.TOOLS`` for the same
# reason: that list exists whatever the flag says.
#
# Building them outside the guard keeps one property the guard would otherwise
# cost: a schema outside the validator's subset raises at REGISTRATION, so with
# the flag off nothing would check these five. The group's test module calls
# ``check_schema`` on every spec in :data:`SPECS` directly, which puts that check
# back in both configurations.

GET_NODE_NEIGHBORS = ToolSpec(
    name="get_node_neighbors",
    parameters=_parameters(graph_tools.TOOLS, "get_node_neighbors"),
    output_schema=GET_NODE_NEIGHBORS_SCHEMA,
    render=_render_get_node_neighbors,
    continuation=_render_aware("get_node_neighbors",
                               _page_get_node_neighbors, (_G_NODES,)),
    presentation_meta=_presentation_cells,
)

QUERY_PASSIVHAUS_METRIC = ToolSpec(
    name="query_passivhaus_metric",
    parameters=_parameters(graph_tools.TOOLS, "query_passivhaus_metric"),
    output_schema=QUERY_PASSIVHAUS_METRIC_SCHEMA,
    render=_render_query_passivhaus_metric,
    continuation=_render_aware("query_passivhaus_metric",
                               _page_query_passivhaus_metric, ()),
)

GET_THERMAL_BRIDGE_DATA = ToolSpec(
    name="get_thermal_bridge_data",
    parameters=_parameters(graph_tools.TOOLS, "get_thermal_bridge_data"),
    output_schema=GET_THERMAL_BRIDGE_DATA_SCHEMA,
    render=_render_get_thermal_bridge_data,
    continuation=_render_aware("get_thermal_bridge_data",
                               _page_get_thermal_bridge_data, ()),
)

SEARCH_NODES = ToolSpec(
    name="search_nodes",
    parameters=_parameters(graph_tools.TOOLS, "search_nodes"),
    output_schema=SEARCH_NODES_SCHEMA,
    render=_render_search_nodes,
    continuation=_render_aware("search_nodes", _page_search_nodes, (_G_NODES,)),
    presentation_meta=_presentation_cells,
)

TRACE_CELL = ToolSpec(
    name="trace_cell",
    parameters=_parameters(graph_tools.TOOLS, "trace_cell"),
    output_schema=TRACE_CELL_SCHEMA,
    render=_render_trace_cell,
    continuation=_render_aware("trace_cell", _page_trace_cell,
                               (_G_CENTRE, _G_NODES)),
    presentation_meta=_presentation_cells,
)

#: Every spec this module declares, registered or not — what the tests check.
GRAPH_SPECS: tuple[ToolSpec, ...] = (
    GET_NODE_NEIGHBORS, QUERY_PASSIVHAUS_METRIC, GET_THERMAL_BRIDGE_DATA,
    SEARCH_NODES, TRACE_CELL,
)
SPECS: tuple[ToolSpec, ...] = (LIST_COMPONENT_OPTIONS, COMPARE_FILES, *GRAPH_SPECS)

if settings.HARNESS_GRAPH_TOOLS:
    for _graph_spec in GRAPH_SPECS:
        register(_graph_spec)
