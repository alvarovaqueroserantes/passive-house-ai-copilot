"""Output contracts for the change-and-eval group — the tools this wave exists for.

``evaluate_change``, ``sweep_changes``, ``propose_change``, ``change_plan``,
``find_levers``.

**All three recorded failures happened here.** CLAUDE.md records them:

* ``citable_evidence`` — 33 refs, 7,044 chars — evicted ``results`` from a
  6,000-char cap;
* ``ranked_by_u`` was dropped by compaction because 60 option names filled the
  keep budget;
* a 9,009-char write-details block ate the *raised* 9,000-char recalc cap and
  evicted ``results`` a second time.

Each one is a generic byte counter shredding a dict it does not understand. A
55-second LibreOffice recalculation that then loses its after-values to that
counter is the most expensive bug this platform can have. What follows is the
knowledge the counter did not have, written down where it belongs — in the tool.

**Survival order, and it is the same order in every render here.** The
irreplaceable material goes first, because a budget trims from the tail:

1. anything that changes what the numbers MEAN — ``relabelled`` (a
   certification-pathway claim), the recalc status, ``effect``;
2. the recalculated KPI after-values, with the baseline and the engine's own
   delta beside them;
3. the certification verdicts read from the recalculated copy;
4. ``write_details`` (cell, old, new) and ``partial_write`` — the proof a write
   happened, and the named slot where it did not. Test 6 (2026-08-21) is why:
   a true number pinned to a false cause is worse than no number.

What is compressible, and is compressed here: option-name lists, the per-kind
"what this lever takes" prose (printed once as a legend instead of once per
row), per-slot diagnostics beyond the slot that broke, and cone rows this
platform cannot write anyway.

**A render may re-order and omit. It may never compute, round or reformat a
figure the engine produced.** Every number below goes through
:func:`app.tool_spec.number_text`, which round-trips a float exactly. Nothing
here subtracts, sums, averages or rounds: a delta is printed only when
``deltas`` carries one, and a KPI with no delta is reported as *the engine not
reporting one* rather than as "unchanged".

**Validation is log-only in this wave** (see :func:`app.tool_spec.render_output`);
nothing in this module raises on a payload.

**A render that carries less than the payload holds says so OUTSIDE the render** —
:attr:`app.tool_spec.ToolSpec.continuation`. A render is composed before
``brain._fit_text`` cuts it, so no string it can produce states both how many rows
the producer had and how many survived. The descriptor carries the producer's half;
``brain._tool_message`` writes the cutter's half (``delivered_lines`` /
``render_lines``) into it afterwards. Measured on this worktree (2026-08-28, three
probes reproduced in this unit's report): the recorded stacked 3-variant sweep
renders to **7,514 characters over 81 lines and 30 of those lines are delivered**
behind 40 fat refs — 42.3% — and a ``change_plan`` at the executor's own 8-step
slice renders 87 lines and delivers 22. Without a descriptor the model cannot know
either figure.

**The unit ``shown``/``total`` count here is rows of this render's BOUNDED lists** —
the lists whose length the render, or the executor that built the payload, limits.
A field printed in full on every call (the KPI block, ``write_details``,
``not_writable``, ``partial_write``, the lever catalogue) is not counted: the count
exists to answer "is there more", and a field that is never held back contributes
nothing to that question in either direction. Which lists those are is written out
per tool below, and ``tests/test_tool_specs_change_eval.py`` pins each count to the
render's own ``(+N …)`` notes rather than to a number retyped here — a counter that
can drift away from the render it describes is a footer again, in a new costume.
When a payload has no bounded list at all the descriptor is ``0 of 0, complete``,
and that is the honest reading of it: nothing was held back.

Three rules this group holds itself to, each a defect in this tree before it was a
rule:

* ``basis: "complete"`` is the strong claim — *nothing* was left out — so it is made
  only when EVERY bounded list on the page is whole. One withheld element-U sub-row
  is enough to make it ``capped_by_limit``.
* ``total`` is a count somebody made. ``change_plan``'s steps are sliced by
  ``toolkit.change_plan`` (``toolkit.py:1811``) **before the payload is built**, so
  the pre-slice length does not exist in ``(args, value)`` and that descriptor
  writes ``total: None``. ``step_count`` in the same payload is ``len(steps)`` — the
  SURVIVORS — and re-publishing that as a total is the dishonesty this contract
  exists to end.
* ``next_arg`` names an argument the tool advertises AND that actually lifts the
  cut. ``sweep_changes`` gets one (``variants`` — the change-sets that were never
  run); ``change_plan`` does not, because its advertised ``limit`` bounds the
  assemblies and cells considered upstream (``change_plan.py:409,510,531`` —
  ``[:limit]``) and cannot lift the ``[:8]`` slice that cut the steps.

``propose_change`` is the group's Class D: it declares no continuation because no
list in its render is bounded — every verified metric and every rule verdict is
printed. Re-measured 2026-09-17, after its verdicts started arriving from the
recalculated copy with their limits' provenance: the golden's six real Passive
House criteria rows render to 2,163 characters over 18 lines and reach the model
whole behind 0, 20, 25 and 40 fat refs against its 9,000-char cap. A descriptor
there could only ever say ``0 of 0, complete``, and a promise that cannot vary is
not one. The argument for not capping the rows instead is at
:data:`PROPOSE_CHANGE`.

**One ``presentation_meta`` in this group — ``change_plan`` → ``recalc`` — and four
abstentions, which are a measurement and not an omission.** A card names the view
the client is to render the payload in, and the client's registry of views is
``web/src/components/ToolResultView.tsx``'s ``TOOL_VIEWS``: measured 2026-08-30,
five keys against 27 registered tools, and ``change_plan`` is the only one of this
group's five in it. Declaring a card on ``evaluate_change``, ``sweep_changes``,
``find_levers`` or ``propose_change`` would name a view that does not exist — the
"in the Set, missing from the switch" defect that file's own docstring records,
where the user got an empty expanded box over a completed measurement. They stay
undeclared, which the contract reads as ``generic``, which is the correct card for
a payload with no view and not a gap. ``tests/test_tool_specs_change_eval.py``
holds the rule rather than the list — a spec here declares a card **if and only
if** its tool is a key of ``TOOL_VIEWS`` — so the day one of the four gets a view
the gate stops refusing the declaration and starts requiring it, in the same edit.
The compromise inside ``recalc`` itself — its gloss in ``events.py`` describes a
before/after this tool cannot produce — is argued at
:func:`_presentation_change_plan`.
"""
from __future__ import annotations

import json
from typing import Any

from ..settings import settings
from ..tool_schemas import TOOLS
from ..tool_spec import ToolSpec, ToolSpecError, number_text, register

__all__ = ["EVALUATE_CHANGE", "SWEEP_CHANGES", "CHANGE_PLAN", "FIND_LEVERS",
           "PROPOSE_CHANGE"]


# ── the input schema comes from the one place that already owns it ───────────

def _parameters(name: str) -> dict:
    """The tool's EXISTING OpenAI-format input schema, by reference, unchanged.

    Read out of ``tool_schemas.TOOLS`` rather than restated here. ``parameters``
    is what goes on the wire to the model every round; a second copy would be a
    second contract, and the loser would be decided by which file someone edited.
    ``tests/test_wiring_invariants.py`` already pins ``TOOLS`` equal to
    ``toolkit.EXECUTORS``, so this index is the same set the registry's gap
    query is derived from.

    The dict is carried BY REFERENCE and must never be mutated — see
    :class:`app.tool_spec.ToolSpec`.
    """
    for tool in TOOLS:
        fn = tool.get("function") or {}
        if fn.get("name") == name:
            params = fn.get("parameters")
            if not isinstance(params, dict):
                raise ToolSpecError(
                    f"{name}: tool_schemas.TOOLS carries no parameters object")
            return params
    raise ToolSpecError(f"{name}: not advertised in tool_schemas.TOOLS")


def _is_advertised(name: str) -> bool:
    """Whether ``name`` is on the live tool surface at all.

    ``propose_change`` is behind ``settings.HARNESS_PROPOSE_CHANGE`` — both its
    schema (``tool_schemas``) and its executor (``toolkit.EXECUTORS``) appear
    only when the flag is on. Registering a spec for a tool nothing can dispatch
    is exactly what ``tool_spec.unexpected_specs()`` reports as drift, so the
    registration below asks the surface rather than re-reading the flag: one
    condition, in the place that already decides it.
    """
    return any((tool.get("function") or {}).get("name") == name for tool in TOOLS)


# ── shared schema fragments ───────────────────────────────────────────────────
#
# The restricted subset (app/tool_spec.py) has no ``$ref``, so these are plain
# dicts reused by value. They are never mutated; a variant is built with ``{**x}``.

#: A cell value as this workbook hands it back: a number, PHPP's own ``"-"``
#: no-criterion marker, a ``FALSE``, or nothing. ``evaluate_designs``' extras are
#: documented as arriving raw and uncoerced, and a criteria row carries whatever
#: the cell held.
_WORKBOOK_SCALAR = {"type": ["string", "number", "boolean", "null"]}

_STRINGS = {"type": "array", "items": {"type": "string"}}

#: KPI key -> value. Keys are ``phpp_importer._VALIDATION_OUTPUT_RANGES``'
#: (``specific_heating_demand_kwh_m2`` and friends), resolved per workbook from
#: its own ``Output_*`` defined names, so they are data and not a fixed list.
_KPI_NUMBERS = {"type": "object", "additionalProperties": {"type": "number"}}

#: One refusal, from ``phpp_graph_eval._apply_changes`` (``lever``/``action``) or
#: from ``toolkit._component_preflight`` (which adds the legal values). Closed:
#: those are the only two producers, and a third would be worth a log line.
_NOT_WRITABLE_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["lever", "action"],
    "properties": {
        "lever": {"type": "string"},
        "action": {"type": "string"},
        "suggestions": _STRINGS,
        "get_values_from": {"type": "string"},
    },
}

_NOT_WRITABLE = {"type": "array", "items": _NOT_WRITABLE_ROW}

#: One row of ``toolkit._compact_verdict_rows``. ``value``/``limit`` are cells of
#: the recalculated copy and can legitimately be the string ``"-"``.
_VERDICT_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["criterion", "value", "limit", "verdict"],
    "properties": {
        "criterion": {"type": "string"},
        "value": _WORKBOOK_SCALAR,
        "limit": _WORKBOOK_SCALAR,
        "verdict": {"type": "string"},
        "limit_exactness": {"type": "string"},
        "alt_limit": _WORKBOOK_SCALAR,
        "alt_verdict": {"type": ["string", "null"]},
    },
}

_VERDICT_BLOCK = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "standard": _WORKBOOK_SCALAR,
        "criteria": {"type": "array", "items": _VERDICT_ROW},
        "component": {"type": "array", "items": _VERDICT_ROW},
    },
}

#: ``verdicts["file"]`` is ``None`` when ``Verification!T11`` names a standard
#: this platform has no criteria table for — a real state, not an omission.
_VERDICT_BLOCK_OR_NULL = {**_VERDICT_BLOCK, "type": ["object", "null"]}

#: ``toolkit._verdicts_from_after``'s two shapes in one object: the four-standard
#: report, or ``{"recognised": false, "reason": ...}`` when the workbook's
#: criteria layout was not recognised. The subset has no ``oneOf`` and does not
#: need one here — the two key sets are disjoint.
_VERDICTS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "recognised": {"type": "boolean"},
        "reason": {"type": "string"},
        "file": _VERDICT_BLOCK_OR_NULL,
        "passive_house": _VERDICT_BLOCK,
        "enerphit": _VERDICT_BLOCK,
        "enerphit_component": _VERDICT_BLOCK,
    },
}

#: One assembly inside an ``element_u`` role. Open on purpose: this dict is
#: forwarded VERBATIM from ``phpp_graph_eval._element_u_report`` (A3's RULE 1 —
#: quote ``cell``/``before``/``after`` only when they are non-None), the area keys
#: appear per side and only when both sides read exactly, and the render quotes
#: only the four fields named below. Declaring it closed would turn a future
#: engine field into a logged violation on a payload the render already handles.
_ELEMENT_U_ASSEMBLY = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "assembly": {"type": ["string", "null"]},
        "plane": {"type": ["string", "null"]},
        "named_range": {"type": ["string", "null"]},
        "label": {"type": ["string", "null"]},
        "cell": {"type": ["string", "null"]},
        "before": {"type": ["number", "null"]},
        "after": {"type": ["number", "null"]},
        "before_source": {"type": "string"},
        "area_rows": {"type": "integer"},
        "area_m2": {"type": ["number", "null"]},
    },
}

_ELEMENT_U_ROLE = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "unit": {"type": "string"},
        "levers": _STRINGS,
        # Presence of a role is NOT evidence of a write: `applied` lists the
        # levers that actually landed and is empty when the pick was refused.
        "applied": _STRINGS,
        "assemblies": {"type": "array", "items": _ELEMENT_U_ASSEMBLY},
        "planes": {"type": "array", "items": _ELEMENT_U_ASSEMBLY},
        "cell": {"type": ["string", "null"]},
        "before": {"type": ["number", "null"]},
        "after": {"type": ["number", "null"]},
        "before_source": {"type": "string"},
        "cells": _STRINGS,
        "mean_basis": {"type": "string"},
        "unresolved": {"type": "array", "items": {
            "type": "object", "additionalProperties": True,
            "properties": {"assembly": {"type": ["string", "null"]},
                           "why": {"type": ["string", "null"]}}}},
        "note": {"type": "string"},
    },
}

_ELEMENT_U = {"type": "object", "additionalProperties": _ELEMENT_U_ROLE}

#: ``phpp_graph_eval._partial_write``: what a multi-slot component write left
#: unchanged. CLAUDE.md's ``Variants!G614`` case is this field — a real
#: −22.3 kWh/(m²a) hid behind a slot that breaks the model, and the answer has to
#: name the slot that was left alone or the measurement is misdescribed.
_PARTIAL_WRITE = {
    "type": "object",
    "additionalProperties": {
        "type": "object",
        "additionalProperties": False,
        "required": ["written", "skipped", "note"],
        "properties": {
            "written": _STRINGS,
            "skipped": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"coord": {"type": "string"},
                               "current": _WORKBOOK_SCALAR,
                               "why": {"type": "string"}}}},
            "note": {"type": "string"},
        },
    },
}

_SLOT_DIAGNOSIS = {
    "type": ["object", "null"],
    "additionalProperties": False,
    "properties": {
        "lever": {"type": ["string", "null"]},
        "breaking": {"type": ["array", "null"], "items": {"type": "string"}},
        "per_slot": {"type": "object", "additionalProperties": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "status": {"type": ["string", "null"]},
                "current": _WORKBOOK_SCALAR,
                "deltas": {"type": "object", "additionalProperties": {"type": "number"}},
                "broken_kpis": _STRINGS,
            }}},
    },
}

#: ``toolkit._lever_catalogue`` — every lever this platform knows and whether it
#: can be written HERE. ``writable`` is ``null`` when the graph-derived catalogue
#: was unavailable, which is "cannot judge" and must never read as "no".
_LEVER_CATALOGUE = {
    "type": "array",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["lever", "writable", "kind", "value_type", "action"],
        "properties": {
            "lever": {"type": "string"},
            "writable": {"type": ["boolean", "null"]},
            "kind": {"type": ["string", "null"]},
            "value_type": {"type": "string"},
            "action": {"type": ["string", "null"]},
            "option_list": {"type": ["string", "null"]},
            "get_values_from": {"type": "string"},
            "instead": {"type": "string"},
        },
    },
}

_BREAKAGE_DIAGNOSIS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "broken_kpis": {"type": ["array", "null"], "items": {"type": "string"}},
        "unreadable_cells": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "count": {"type": ["integer", "null"]},
                # LibreOffice writes no readable `#DIV/0!` — a broken cell is
                # simply absent, so this per-sheet census is the whole evidence.
                "by_sheet": {"type": ["object", "null"],
                             "additionalProperties": {"type": "integer"}},
                "first_by_sheet": {"type": ["object", "null"],
                                   "additionalProperties": _STRINGS},
            }},
        "slot_diagnosis": _SLOT_DIAGNOSIS,
    },
}


# ── putting engine figures and workbook values on the page ───────────────────

def _num(value: Any) -> str:
    """An engine figure as text, losslessly — or the value's own text when it is
    not a number.

    ``number_text`` is the only sanctioned way to print a figure here: ``repr``
    of a float is the shortest string that round-trips, so ``80.9877408`` stays
    ``80.9877408``. Non-numbers reach this because a criteria cell legitimately
    holds PHPP's ``"-"`` marker or a ``FALSE``; they are echoed, never coerced.
    """
    if isinstance(value, bool):
        # Before the numeric branch: Python's `bool` is an `int` subclass, and a
        # `True` printed as `1` beside a limit would read as a measurement.
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return number_text(value)
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    return _dump(value)


def _dump(value: Any) -> str:
    """A last-resort serialisation that never raises and never loses the payload."""
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001 — a render must not cost the measurement
        return str(value)


def _text(value: Any) -> str:
    """A string field, or ``""`` when the payload does not carry one."""
    return value if isinstance(value, str) else ""


def _rows(value: Any) -> list:
    return value if isinstance(value, list) else []


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _join(names: Any) -> str:
    """A list of names, in the order the engine produced them — never sorted.

    ``applied`` is the order the levers were written; re-sorting it would be the
    render inventing an ordering the engine did not state.
    """
    return ", ".join(_num(n) for n in _rows(names))


#: KPI print order. The keys are ``phpp_importer._VALIDATION_OUTPUT_RANGES``'
#: own; the first four are the ones CLAUDE.md quotes for every recorded what-if
#: (heating −9.08, load −1.36, PER −11.98, overheating +0.51 pp for the certified
#: glazing swap), which is what an answer states first. Anything this tuple does
#: not name keeps its position in the payload — a KPI nobody ranked is still a
#: KPI, and dropping it because it is unfamiliar is the failure this wave is about.
_KPI_ORDER: tuple[str, ...] = (
    "specific_heating_demand_kwh_m2",
    "heating_load_w_m2",
    "per_demand_kwh_m2a",
    "overheating_frequency_pct",
    "specific_cooling_demand_kwh_m2",
    "n50",
    "per_primary_kwh_m2a",
    "treated_floor_area",
)


def _kpi_keys(values: dict) -> list[str]:
    """``values``' keys, ranked ones first, everything else in payload order."""
    index = {name: i for i, name in enumerate(_KPI_ORDER)}
    order = list(values)
    return sorted(order, key=lambda k: (index.get(k, len(_KPI_ORDER)), order.index(k)))


def _kpi_lines(after: Any, baseline: Any, deltas: Any, *, indent: str = "  ") -> list[str]:
    """One line per recalculated KPI: the after-value, the baseline, the delta.

    The after-value comes first on the line because it is what the next turn has
    to state and what got evicted twice. The delta is the ENGINE's — never
    ``after - baseline`` computed here; test 6 did that subtraction by hand,
    correctly, and a hand sum is one slip from a wrong table.

    ``evaluate_designs`` only records a delta for a KPI that actually moved
    (``_close`` filters the rest), so a KPI with no delta is reported as *the
    engine reporting none*, not as "unchanged" — that is a different claim and
    this render is not entitled to make it.
    """
    after, baseline, deltas = _mapping(after), _mapping(baseline), _mapping(deltas)
    lines = []
    for key in _kpi_keys(after):
        parts = []
        if key in baseline:
            parts.append(f"baseline {_num(baseline[key])}")
        if key in deltas:
            parts.append(f"delta {_num(deltas[key])}")
        elif key in baseline:
            parts.append("no delta reported")
        note = f"  [{', '.join(parts)}]" if parts else ""
        lines.append(f"{indent}{key} = {_num(after[key])}{note}")
    return lines


#: Verdict rows printed per standard before the rest are counted rather than
#: shown. The reference EN V10.6 workbook produces 8 + 8 + 8 + (8 + 18) = 50 rows
#: across the four standards; 24 per standard therefore prints every row of it in
#: full and the cap only bites on a workbook with a larger criteria table.
_VERDICT_ROWS_PER_STANDARD = 24


def _verdict_row_text(row: Any) -> str:
    row = _mapping(row)
    limit = _num(row.get("limit"))
    exactness = _text(row.get("limit_exactness"))
    if exactness:
        # PHPP's own limit column was not read exactly; saying so beside the
        # number is the difference between a limit and an approximation of one.
        limit += f" ({exactness})"
    text = f"{_num(row.get('criterion'))} {_num(row.get('value'))} vs {limit} -> {_num(row.get('verdict'))}"
    if row.get("alt_verdict") is not None:
        # PHPP's alternative column — Passive House's heating demand-OR-load
        # path. A group passes if EITHER path clears in full, so an answer that
        # sees only the criterion column can call a passing building a failure.
        text += f" |alt {_num(row.get('alt_limit'))} -> {_num(row['alt_verdict'])}"
    return text


def _verdict_rows_text(rows: Any) -> str:
    """The rows of one standard on one line, in the workbook's own table order.

    When the cap bites, FAILING rows are kept first — the same policy
    ``toolkit._verdict_refs`` already applies to the citable refs, for the same
    reason: "why does it still fail" is answered from the fail rows, and a
    passing row's own value is recoverable from ``check_compliance``.
    """
    rows = _rows(rows)
    kept = rows
    if len(rows) > _VERDICT_ROWS_PER_STANDARD:
        ranked = [r for r in rows if _mapping(r).get("verdict") == "fail"]
        ranked += [r for r in rows if _mapping(r).get("verdict") != "fail"]
        kept = ranked[:_VERDICT_ROWS_PER_STANDARD]
    text = "; ".join(_verdict_row_text(r) for r in kept)
    if len(rows) > len(kept):
        text += (f" (+{len(rows) - len(kept)} row(s) not shown — call check_compliance "
                 "for this standard's full table)")
    return text


#: The order the standards are printed in. ``file`` first because it is the one
#: the workbook is actually verified against (``Verification!T11``); the other
#: three are printed whatever T11 says, which is what test 7 (2026-08-21) had no
#: number for and answered from memory.
_STANDARD_ORDER: tuple[str, ...] = ("file", "passive_house", "enerphit",
                                    "enerphit_component")


def _verdict_lines(verdicts: Any, *, indent: str = "  ") -> list[str]:
    verdicts = _mapping(verdicts)
    if not verdicts:
        return []
    if verdicts.get("recognised") is False:
        return [f"{indent}criteria layout not recognised: "
                f"{_num(verdicts.get('reason'))}"]
    lines = []
    for standard in _STANDARD_ORDER:
        if standard not in verdicts:
            continue
        block = verdicts[standard]
        if block is None:
            # T11 names a standard this platform carries no criteria table for.
            # Said out loud, because a missing standard and a passing one look
            # identical once the line is gone.
            lines.append(f"{indent}{standard}: no criteria table for the standard "
                         "this file selects")
            continue
        block = _mapping(block)
        named = _text(block.get("standard"))
        head = f"{standard} [{named}]" if named else standard
        for field in ("criteria", "component"):
            rows = _rows(block.get(field))
            if not rows:
                continue
            label = head if field == "criteria" else f"{head} [component method]"
            lines.append(f"{indent}{label}: {_verdict_rows_text(rows)}")
    return lines


#: Assemblies (or window planes) listed under a role before the rest are counted.
#: A role with more than this is a wall split across many constructions; the
#: role's own ``note`` already says why no single U is reported.
_ELEMENT_U_SUBROWS = 6


def _element_u_lines(element_u: Any, *, indent: str = "  ", notes: bool = True) -> list[str]:
    """Per role: the U-value this workbook computed before and after.

    ``cell``/``before``/``after`` are quoted only when they are non-None — A3's
    RULE 1, and the reason is in ``phpp_graph_eval``: a partial served in the
    shape of the whole is a true number on a false cause. When they are None the
    assemblies that WERE read are listed and the role's ``note`` says why no
    single figure is reported.
    """
    element_u = _mapping(element_u)
    lines = []
    for role, info in element_u.items():
        info = _mapping(info)
        unit = _text(info.get("unit"))
        applied = _join(info.get("applied"))
        # An empty `applied` is load-bearing: presence of a role is not evidence
        # of a write, and before/after are then two readings of the same input.
        tail = f" — applied: {applied}" if applied else " — NO lever of this role was written"
        if info.get("cell") and info.get("after") is not None:
            lines.append(f"{indent}{role}: {_num(info['cell'])} "
                         f"{_num(info.get('before'))} -> {_num(info['after'])}"
                         f"{' ' + unit if unit else ''}{tail}")
        else:
            lines.append(f"{indent}{role}: no single U-value reported{tail}")
            sub = _rows(info.get("assemblies")) or _rows(info.get("planes"))
            for row in sub[:_ELEMENT_U_SUBROWS]:
                row = _mapping(row)
                name = _num(row.get("assembly") if row.get("assembly") is not None
                            else row.get("plane"))
                lines.append(f"{indent}  {name} {_num(row.get('cell'))} "
                             f"{_num(row.get('before'))} -> {_num(row.get('after'))}")
            if len(sub) > _ELEMENT_U_SUBROWS:
                lines.append(f"{indent}  (+{len(sub) - _ELEMENT_U_SUBROWS} more)")
        note = _text(info.get("note"))
        if note and notes:
            lines.append(f"{indent}  note: {note}")
    return lines


#: Slots reported individually in a breakage diagnosis. The one that broke is the
#: finding; the rest are the control that proves it was that slot.
_SLOT_ROWS = 8


def _slot_diagnosis_lines(diag: Any, *, indent: str = "  ") -> list[str]:
    diag = _mapping(diag)
    if not diag:
        return []
    lever = _text(diag.get("lever"))
    breaking = _join(diag.get("breaking"))
    head = f"{indent}slot diagnosis"
    if lever:
        head += f" ({lever})"
    head += f": breaking {breaking}" if breaking else ": no slot proven to break"
    lines = [head]
    per_slot = _mapping(diag.get("per_slot"))
    for coord in list(per_slot)[:_SLOT_ROWS]:
        row = _mapping(per_slot[coord])
        bits = [_num(row.get("status"))]
        if row.get("current") is not None:
            bits.append(f"current {_num(row['current'])}")
        deltas = _mapping(row.get("deltas"))
        if deltas:
            bits.append("deltas " + ", ".join(f"{k} {_num(v)}" for k, v in deltas.items()))
        broken = _join(row.get("broken_kpis"))
        if broken:
            bits.append(f"broken KPIs {broken}")
        lines.append(f"{indent}  {coord}: {', '.join(bits)}")
    if len(per_slot) > _SLOT_ROWS:
        lines.append(f"{indent}  (+{len(per_slot) - _SLOT_ROWS} more slot(s))")
    return lines


def _partial_write_lines(partial: Any, *, indent: str = "  ") -> list[str]:
    """Which slots a component write reached, and which it deliberately did not.

    Never omitted and never summarised away: this is the field that says the
    measurement covers the written slots only. Dropping it would report a
    partial write as a whole one.
    """
    partial = _mapping(partial)
    if not partial:
        return []
    lines = [f"{indent}PARTIAL WRITE — the measurement covers the written slots only:"]
    for lever, info in partial.items():
        info = _mapping(info)
        lines.append(f"{indent}  {lever}: {_num(info.get('note'))}")
        written = _join(info.get("written"))
        if written:
            lines.append(f"{indent}    written: {written}")
        for row in _rows(info.get("skipped")):
            row = _mapping(row)
            why = _text(row.get("why"))
            lines.append(f"{indent}    NOT written: {_num(row.get('coord'))}"
                         + (f" — {why}" if why else ""))
    return lines


def _not_writable_lines(rows: Any, *, indent: str = "  ") -> list[str]:
    rows = _rows(rows)
    if not rows:
        return []
    lines = [f"{indent}not written:"]
    for row in rows:
        row = _mapping(row)
        lines.append(f"{indent}  {_num(row.get('lever'))}: {_num(row.get('action'))}")
        suggestions = _join(row.get("suggestions"))
        if suggestions:
            # The legal values the file itself can hand over. A refusal that does
            # not carry the vocabulary invites the next guess.
            lines.append(f"{indent}    try: {suggestions}")
    return lines


def _catalogue_lines(catalogue: Any, *, indent: str = "  ") -> list[str]:
    """The write vocabulary, as NAMES.

    On the "nothing was written" path this is the one field that lets the next
    call succeed, so it survives — but as names grouped by whether they can be
    written here, not as ~40 rows of ``action`` prose. The prose for the levers
    the caller actually asked for is already in ``not_writable`` above, and
    ``find_levers`` / ``change_plan`` carry the rest.
    """
    rows = _rows(catalogue)
    if not rows:
        return []
    writable, refused, unknown, components = [], [], [], []
    for row in rows:
        row = _mapping(row)
        name = _text(row.get("lever"))
        if not name:
            continue
        can = row.get("writable")
        (writable if can is True else refused if can is False else unknown).append(name)
        if can is True and row.get("value_type") == "component_name":
            components.append(name)
    lines = []
    if writable:
        lines.append(f"{indent}levers writable on THIS workbook: {', '.join(writable)}")
    if components:
        lines.append(f"{indent}  of those, these take a component NAME verbatim from "
                     f"list_component_options: {', '.join(components)}")
    if refused:
        lines.append(f"{indent}levers this platform knows but cannot write here: "
                     f"{', '.join(refused)}")
    if unknown:
        # `writable: null` is "the graph-derived catalogue was unavailable",
        # which is not the same fact as "no" and must not be printed as one.
        lines.append(f"{indent}levers whose writability could not be judged "
                     f"(catalogue unavailable): {', '.join(unknown)}")
    return lines


# ── counting what the render withheld ─────────────────────────────────────────
#
# One counter per bounded list above, each a MIRROR of the renderer directly
# beside it — same constant, same branch conditions, same skips. A mirror can
# drift, which is why the drift is what the tests check: they read the render's
# own `(+N …)` notes back out and assert the sum equals `total - shown`. Nothing
# here re-derives a number from a second source, and nothing here counts a list
# the render prints in full.
#
# `(shown, total)` throughout, and both halves are counts of ROWS. `brain`'s
# `delivered_lines`/`render_lines` are counts of LINES and are named so; letting
# a reader divide one pair by the other would be the head-footer lie again.

def _capped(rows: Any, cap: int) -> tuple[int, int]:
    """``(printed, held)`` for a list the render prints at most ``cap`` rows of."""
    held = len(_rows(rows))
    return min(held, cap), held


def _pairs_total(pairs: Any) -> tuple[int, int]:
    """Column-wise sum of ``(shown, total)`` pairs."""
    shown = total = 0
    for one_shown, one_total in pairs:
        shown += one_shown
        total += one_total
    return shown, total


def _verdict_row_counts(verdicts: Any) -> tuple[int, int]:
    """Mirror of :func:`_verdict_lines` + :func:`_verdict_rows_text`.

    Same walk, same skips: an unrecognised criteria layout prints a reason and no
    rows, a ``None`` block prints the "no criteria table" line and no rows, and a
    standard absent from the payload is not walked at all. Each surviving list is
    capped at :data:`_VERDICT_ROWS_PER_STANDARD` INDEPENDENTLY, because
    ``_verdict_rows_text`` is called once per field.
    """
    verdicts = _mapping(verdicts)
    if not verdicts or verdicts.get("recognised") is False:
        return 0, 0
    pairs = []
    for standard in _STANDARD_ORDER:
        if standard not in verdicts:
            continue
        block = verdicts[standard]
        if block is None:
            continue
        block = _mapping(block)
        for field in ("criteria", "component"):
            rows = _rows(block.get(field))
            if not rows:
                continue
            pairs.append(_capped(rows, _VERDICT_ROWS_PER_STANDARD))
    return _pairs_total(pairs)


def _element_u_counts(element_u: Any) -> tuple[int, int]:
    """Mirror of :func:`_element_u_lines`' sub-row cap.

    A role that reports a single U-value contributes NOTHING to either half. Its
    assemblies are not withheld: the render prints the one figure PHPP computed
    for the whole role, which is the answer, and the per-assembly rows exist only
    on the branch where no single figure could be read. Counting them as "held
    back" would report a complete answer as a partial one.
    """
    pairs = []
    for _role, info in _mapping(element_u).items():
        info = _mapping(info)
        if info.get("cell") and info.get("after") is not None:
            continue
        sub = _rows(info.get("assemblies")) or _rows(info.get("planes"))
        pairs.append(_capped(sub, _ELEMENT_U_SUBROWS))
    return _pairs_total(pairs)


def _slot_counts(diag: Any) -> tuple[int, int]:
    """Mirror of :func:`_slot_diagnosis_lines`' ``per_slot`` cap."""
    diag = _mapping(diag)
    if not diag:
        return 0, 0
    per_slot = _mapping(diag.get("per_slot"))
    return min(len(per_slot), _SLOT_ROWS), len(per_slot)


def _sweep_verdict_counts(verdicts: Any) -> tuple[int, int]:
    """Mirror of :func:`_sweep_verdict_lines`, which counts FAILING rows only.

    ``_SWEEP_VERDICT_ROWS`` is one running budget across all four standards, not a
    per-standard cap — so the mirror is ``min(failing_total, cap)`` and not a sum
    of per-standard minima.

    The passing rows are deliberately outside this count. They are not held back
    by a cap: the head line states ``{failing} failing criterion/criteria of
    {rows_total}`` in full, so their number is on the page. A row whose count is
    printed is accounted for, and counting it again here as "not shown" would
    inflate the one number this descriptor exists to make trustworthy.
    """
    verdicts = _mapping(verdicts)
    if not verdicts or verdicts.get("recognised") is False:
        return 0, 0
    failing = rows_total = 0
    for standard in _STANDARD_ORDER:
        block = _mapping(verdicts.get(standard))
        rows = _rows(block.get("criteria")) + _rows(block.get("component"))
        rows_total += len(rows)
        failing += sum(1 for row in rows if _mapping(row).get("verdict") == "fail")
    if not rows_total:
        return 0, 0
    return min(failing, _SWEEP_VERDICT_ROWS), failing


#: The five JSON types a lever value may legitimately be. ``next_arg.value`` is
#: bounded in DEPTH by ``tool_spec.CONTINUATION_SCHEMA`` and a variant that nests
#: deeper than a flat ``{lever: scalar}`` would fail that check — costing the
#: whole descriptor, since ``continuation_for`` drops a malformed one entirely.
#: So the pointer is offered only for variants that can carry it, and the
#: arithmetic survives either way.
_SCALARS = (str, int, float, bool)


def _flat_scalar_variants(variants: list) -> list | None:
    """``variants`` as a value the descriptor may carry, or ``None``.

    ``variants`` is model-supplied JSON echoed straight back out of ``args``, so it
    is not trusted to be the ``{lever: number|name}`` the schema advertises. A copy
    is returned rather than the caller's own dicts: a continuation must not hand a
    reference to ``args`` back to a consumer that might annotate it.
    """
    out: list[dict] = []
    for variant in variants:
        if not isinstance(variant, dict) or not variant:
            return None
        for key, value in variant.items():
            if not isinstance(key, str):
                return None
            if value is not None and not isinstance(value, _SCALARS):
                return None
        out.append(dict(variant))
    return out


# ── 1. evaluate_change ────────────────────────────────────────────────────────

EVALUATE_CHANGE_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    # The intersection of the two payloads `toolkit.evaluate_change` returns: the
    # recalculated one, and `_no_changes_applied`'s honest terminal state. Both
    # carry these nine; anything that appears on only one path is optional below.
    "required": ["applied", "not_writable", "exact_outputs", "baseline_outputs",
                 "deltas", "effect", "verification", "method", "disclaimer"],
    "properties": {
        # WHICH FILE, AND WHICH CHANGE. Neither was on this payload, and without
        # them the client cannot offer the reader their own workbook back: the
        # download needs the upload id to write into and the change set to apply.
        #
        # This was very nearly the fifth mechanism in this repository built end to
        # end and reachable by nobody — the button, the route, the surgical writer
        # and the registry were all finished before anyone asked whether the
        # payload the button reads carries what it needs. It did not.
        #
        # They earn their place for the model too: `changes` echoed back is what
        # lets a later turn say WHICH change produced these numbers without
        # re-deriving it from `write_details`, which is prose.
        "file_id": {"type": ["string", "null"],
                    "description": "The upload this measurement was made on."},
        "changes": {"type": "object", "additionalProperties": True,
                    "description": "The change set, echoed back."},
        # The recalculated copy's own KPI values — what a 55 s recalculation
        # bought, and what got evicted twice.
        "exact_outputs": _KPI_NUMBERS,
        "baseline_outputs": _KPI_NUMBERS,
        "deltas": _KPI_NUMBERS,
        "applied": _STRINGS,
        "partial_write": _PARTIAL_WRITE,
        # lever -> "which cell, from what, to what". The number is only as honest
        # as the cause it is pinned to (test 6, 2026-08-21).
        "write_details": {"type": "object", "additionalProperties": {"type": "string"}},
        "rescued": {"type": ["string", "null"]},
        "slot_diagnosis": _SLOT_DIAGNOSIS,
        "not_writable": _NOT_WRITABLE,
        "effect": {"type": ["string", "null"]},
        "verdicts": _VERDICTS,
        "element_u": _ELEMENT_U,
        "verification": {
            "type": "object",
            "additionalProperties": False,
            "required": ["status"],
            "properties": {
                "status": {"type": "string",
                           "enum": ["verified", "no_changes_applied"]},
                "kpis_checked": {"type": ["integer", "null"]},
                "means": {"type": "string"},
            }},
        "method": {"type": "string"},
        "disclaimer": {"type": "string"},
        # Present only when `new_build_or_retrofit` actually applied: a
        # certification-PATHWAY claim about the building, not a design change.
        "relabelled": {"type": "string"},
        # Present only on the "nothing was written" path.
        "levers_available": _LEVER_CATALOGUE,
    },
}


def _changes_asked(args: Any) -> dict:
    """``args["changes"]``, defensively — it is model-supplied JSON."""
    return _mapping(_mapping(args).get("changes"))


def _applied_line(args: dict, applied: Any) -> str:
    """``lever=value`` for everything that landed, values from the CALL.

    The payload names the levers that applied but not the values they were set
    to; those are in ``args``. Printing them together is what pins the number to
    its cause — the same shape ``toolkit``'s own lever refs use (``"{k} set to
    {v}"``). A lever with no value in ``args`` is printed bare rather than
    guessed at.
    """
    asked = _changes_asked(args)
    names = [n for n in _rows(applied)]
    if not names:
        return "applied: nothing"
    parts = [f"{_num(n)}={_num(asked[n])}" if n in asked else _num(n) for n in names]
    return "applied: " + ", ".join(parts)


def _render_evaluate_change(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return _dump(value)

    # THE DISCLAIMER GOES FIRST, and the previous version of this render is the
    # argument for why.
    #
    # It was appended LAST, under a comment reading "Never moved, never rephrased,
    # never conditional" - and `brain._fit_text` cuts from the END. Review measured
    # the consequence on this wave's own recorded shape: at the production 9,000-char
    # cap the sweep render came out 8,982 chars with the disclaimer ABSENT, and
    # absent again at 6,000, 4,000 and 3,000. The pre-wave path kept it at every one
    # of those caps, because `_fit` shed long values and left short top-level strings
    # alone. The render inverted that.
    #
    # So it was a REGRESSION introduced by the thing meant to protect the payload, on
    # the two tools that most need it: the ones producing recalculated KPIs. CLAUDE.md
    # requires the "design-stage estimate - not a certification" line preserved
    # everywhere it appears, and the standing system-prompt line is a backstop, not a
    # substitute for the per-result disclaimer.
    #
    # `app/tool_specs/compliance.py` got this right and said why: "the failure mode is
    # truncation, and truncation eats tails."
    disclaimer = _text(value.get("disclaimer"))
    lines: list[str] = [disclaimer] if disclaimer else []

    # 1 — anything that changes what the numbers MEAN, before the numbers.
    relabelled = _text(value.get("relabelled"))
    if relabelled:
        lines.append(f"RELABELLED: {relabelled}")

    verification = _mapping(value.get("verification"))
    status = _text(verification.get("status")) or "unreported"
    head = f"recalc: {status}"
    checked = verification.get("kpis_checked")
    if isinstance(checked, int) and not isinstance(checked, bool):
        head += f" ({checked} baseline KPI(s) checked)"
    method = _text(value.get("method"))
    if method:
        # Provenance frames every figure below it, and on the "nothing was
        # written" path `method` is where the reason lives. `verification.means`
        # is the same fixed sentence on every verified call and is the one piece
        # of boilerplate this render spends nothing on.
        head += f" — {method}"
    lines.append(head)

    effect = _text(value.get("effect"))
    if effect:
        lines.append(f"effect: {effect}")

    # 2 — the recalculated after-values.
    kpi = _kpi_lines(value.get("exact_outputs"), value.get("baseline_outputs"),
                     value.get("deltas"))
    if kpi:
        lines.append("KPIs after the change, read from the recalculated copy:")
        lines.extend(kpi)
        lines.append("Cite each before, after and delta using its own scalar evidence ref. "
                     "An after-value ref does not support a delta. Do not invent percentages.")

    # 3 — what was written, and where it did not land.
    lines.append(_applied_line(args, value.get("applied")))
    details = _mapping(value.get("write_details"))
    if details:
        lines.append("write details — what each lever physically wrote:")
        lines.extend(f"  {lever}: {_num(text)}" for lever, text in details.items())
    lines.extend(_partial_write_lines(value.get("partial_write"), indent=""))
    rescued = _text(value.get("rescued"))
    if rescued:
        # Why this measurement is the measurement of a rescued write. Without it
        # the delta looks like a plain component swap, which it is not.
        lines.append(f"RESCUED: {rescued}")

    # 4 — the verdicts, from the same recalculated copy the KPIs came from.
    verdicts = _verdict_lines(value.get("verdicts"))
    if verdicts:
        lines.append("verdicts, from this recalculated copy's own criteria cells "
                     "(not a certification):")
        lines.extend(verdicts)

    element_u = _element_u_lines(value.get("element_u"))
    if element_u:
        lines.append("element U-values, from the recalculated copy:")
        lines.extend(element_u)

    lines.extend(_not_writable_lines(value.get("not_writable"), indent=""))
    lines.extend(_catalogue_lines(value.get("levers_available"), indent=""))
    lines.extend(_slot_diagnosis_lines(value.get("slot_diagnosis"), indent=""))

    return "\n".join(lines)


def _continuation_evaluate_change(args: dict, value: Any) -> dict | None:
    """Rows of the three bounded lists ``_render_evaluate_change`` prints.

    They are the verdict rows (``_VERDICT_ROWS_PER_STANDARD`` per criteria list),
    the element-U sub-rows on the branch where no single U-value could be read
    (``_ELEMENT_U_SUBROWS`` per role), and the per-slot diagnosis rows
    (``_SLOT_ROWS``). Everything else this render prints — the KPI block, the write
    details, ``partial_write``, ``not_writable``, the lever catalogue — goes out
    whole on every call and is therefore in neither half.

    ``total`` is always a number here and never a guess: this payload holds every
    row it was built from, so what the render did not print is still in ``value``
    and countable. That is what separates this tool from ``change_plan``, whose
    rows were cut before the payload existed.

    Measured on this worktree (2026-08-28). On the EN V10.6 reference workbook's own
    criteria set — 8 + 8 + 8 + (8 + 18) = 50 rows across the four standards — every
    list is under the 24-row cap, so the honest answer is ``50 of 50, complete``,
    and the render (3,031 chars, 21 lines) is delivered whole behind 40 fat refs.
    The caps do bite elsewhere and are not decoration: a wall split across 11
    assemblies with no readable mean prints 6 and holds 5, and a synthetic
    4x-reference criteria set (200 rows) renders to 5,771 chars of which 3,047
    (15 of 20 lines) are delivered behind 40 fat refs.

    ``next_arg`` is ``None`` and this tool cannot have one:
    ``evaluate_change`` advertises ``file_path``, ``changes`` and
    ``confirm_relabel``, and not one of them widens a criteria table. The render
    itself already names the tool that carries the rest — ``check_compliance`` —
    inline, beside the row it belongs to, which is where a reader needs it.
    """
    if not isinstance(value, dict):
        return None
    shown, total = _pairs_total((
        _verdict_row_counts(value.get("verdicts")),
        _element_u_counts(value.get("element_u")),
        _slot_counts(value.get("slot_diagnosis")),
    ))
    return {
        "shown": shown,
        "total": total,
        "basis": "complete" if shown == total else "capped_by_limit",
        "next_arg": None,
    }


def _presentation_recalc(args: dict, value: Any) -> dict:
    """``{"card": "recalc"}`` — a measured before/after from a real recalculation.

    Declared by ``evaluate_change`` and ``sweep_changes``, which are the same kind
    of thing at two sizes: one recalculated variant, or several ranked against each
    other. ``RecalcView`` branches on ``results`` and renders both.

    THESE TWO DECLARED NOTHING UNTIL NOW, and it was not an oversight — the key
    that describes them was occupied by ``change_plan`` (see
    ``_presentation_change_plan``). The consequence was measured: 22 of 27 tools
    fell through to ``JSON.stringify(data).slice(0, 2000)`` in a small scrolling
    box, and these two were among them. The heating demand this platform spends 55
    seconds computing arrived as an escaped fragment.

    What the view must not lose, and why each is a guardrail rather than a nicety:

    * ``verification.status`` leads. A recalculation that is not ``verified`` must
      never read like one that is — CLAUDE.md's ``ventilation_hr_efficiency`` case
      is a write that reported ``applied``, ``not_writable: []`` and a verified
      recalc, and returned an impossible number as an exact one.
    * ``not_writable`` and ``partial_write`` are shown beside the numbers, not
      below them. The ``Variants!G614`` slot broke the model for any frame and the
      artefact reached three real answers; a card that renders the deltas and hides
      the slot that did not take is that failure with better typography.
    * a sweep row's ``dead_end`` and ``dead_end_unproven`` are different claims.
      One means every slot was tried and the model broke; the other means the
      diagnosis budget was spent elsewhere and nobody looked. Rendering them alike
      tells the reader a change was tested when it was not.
    * ``disclaimer`` renders unconditionally.
    """
    return {"card": "recalc"}


EVALUATE_CHANGE = register(ToolSpec(
    name="evaluate_change",
    parameters=_parameters("evaluate_change"),
    output_schema=EVALUATE_CHANGE_OUTPUT,
    render=_render_evaluate_change,
    presentation_meta=_presentation_recalc,
    continuation=_continuation_evaluate_change,
))


# ── 2. sweep_changes ──────────────────────────────────────────────────────────

_SWEEP_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["changes", "applied", "not_writable", "recalc_status", "deltas",
                 "after", "write_details", "effect"],
    "properties": {
        # Model-supplied JSON, echoed back: a lever value is a number for a
        # scalar and a certified component NAME for a pick, so the map is open.
        "changes": {"type": "object", "additionalProperties": _WORKBOOK_SCALAR},
        "applied": {"type": ["array", "null"], "items": {"type": "string"}},
        "not_writable": {"type": ["array", "null"], "items": _NOT_WRITABLE_ROW},
        "recalc_status": {"type": ["string", "null"]},
        "recalc_code": {"type": ["string", "null"]},
        "recalc_reason": {"type": ["string", "null"]},
        # `toolkit.baseline_finding`: the gate compared this workbook's cache and
        # it did not reproduce. KPI keys only, never their values.
        "verification": {
            "type": "object", "additionalProperties": False,
            "required": ["status", "mismatched"],
            "properties": {"status": {"type": "string"},
                           "checked": {"type": ["integer", "null"]},
                           "mismatched": {"type": "array", "items": {"type": "string"}}}},
        "deltas": _KPI_NUMBERS,
        # The KPI values AFTER this variant, from the recalculated copy — so
        # "how would the design look" is a tool number and not the model's own
        # subtraction. This is the field the 2026-08-23 finding lost.
        "after": _KPI_NUMBERS,
        "write_details": {"type": "object", "additionalProperties": {"type": "string"}},
        "effect": {"type": ["string", "null"]},
        "partial_write": _PARTIAL_WRITE,
        "rescued": {"type": "string"},
        "diagnosis": _BREAKAGE_DIAGNOSIS,
        "dead_end": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"kind": {"type": "string"}, "tool": {"type": "string"},
                           "changes": {"type": "object",
                                       "additionalProperties": _WORKBOOK_SCALAR}}},
        "verdicts": _VERDICTS,
        "element_u": _ELEMENT_U,
        "relabelled": {"type": "string"},
    },
}

SWEEP_CHANGES_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["variant_count", "results", "ranked_by", "note", "disclaimer"],
    "properties": {
        "variant_count": {"type": "integer"},
        "results": {"type": "array", "items": _SWEEP_ROW},
        "ranked_by": {"type": "string"},
        "note": {"type": "string"},
        "disclaimer": {"type": "string"},
    },
}

#: Verdict rows printed per variant of a sweep, per standard. Deliberately far
#: below `evaluate_change`'s: `toolkit.sweep_changes`' own verdicts ref already
#: says the full criterion-by-criterion table is only GUARANTEED by calling
#: `evaluate_change` with that variant's own `changes` (repair-round finding #5,
#: measured: with a stacked sweep exactly one row's `verdicts` survived the cap).
#: A sweep answers "which variant, and by how much"; the full compliance table is
#: one call away and this render says so.
_SWEEP_VERDICT_ROWS = 6


def _sweep_verdict_lines(verdicts: Any, *, indent: str) -> list[str]:
    """Failing criteria first, capped — a sweep is a comparison, not a submission."""
    verdicts = _mapping(verdicts)
    if not verdicts:
        return []
    if verdicts.get("recognised") is False:
        return [f"{indent}verdicts: criteria layout not recognised"]
    shown, failing_total, rows_total = [], 0, 0
    for standard in _STANDARD_ORDER:
        block = _mapping(verdicts.get(standard))
        rows = _rows(block.get("criteria")) + _rows(block.get("component"))
        rows_total += len(rows)
        fails = [r for r in rows if _mapping(r).get("verdict") == "fail"]
        failing_total += len(fails)
        for row in fails:
            if len(shown) < _SWEEP_VERDICT_ROWS:
                shown.append(f"{standard} {_verdict_row_text(row)}")
    if not rows_total:
        return []
    if not failing_total:
        return [f"{indent}verdicts: no failing criterion in {rows_total} row(s) across "
                f"{', '.join(s for s in _STANDARD_ORDER if s in verdicts)}"]
    head = (f"{indent}verdicts: {failing_total} failing criterion/criteria of "
            f"{rows_total} — call evaluate_change with this variant's own changes "
            f"for the full table")
    return [head] + [f"{indent}  {row}" for row in shown] + (
        [f"{indent}  (+{failing_total - len(shown)} more failing row(s))"]
        if failing_total > len(shown) else [])


def _changes_text(changes: Any) -> str:
    """``lever=value`` for a variant, WHOLE — never abbreviated.

    ``toolkit._changes_brief`` abbreviates values because it builds a ref LABEL
    of bounded length. This is not a label: the model passes these strings back
    into the next write, and a shortened certified-component name is a name that
    does not exist. So the full value goes on the page.
    """
    changes = _mapping(changes)
    return ", ".join(f"{k}={_num(v)}" for k, v in changes.items()) or "(no change)"


def _render_sweep_changes(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return _dump(value)

    count = value.get("variant_count")
    ranked_by = _text(value.get("ranked_by"))
    head = f"sweep_changes: {_num(count)} variant(s) measured"
    if ranked_by:
        head += f", ranked by {ranked_by}"
    _disc = _text(value.get("disclaimer"))
    # First, for the reason spelled out in `_render_evaluate_change`: the
    # truncation this wave introduced eats tails, and this is a recalc tool.
    lines = ([_disc, head] if _disc else [head])
    note = _text(value.get("note"))
    if note:
        # Carries the two honesty rules a reader needs before the rows: report
        # the design after a change from `after`, never by adding a delta to the
        # baseline; and a row with `applied: []` was not written at all.
        lines.append(note)

    # Rows in the order the engine ranked them — biggest mover first. Re-sorting
    # here would be the render inventing a ranking.
    for n, row in enumerate(_rows(value.get("results")), 1):
        row = _mapping(row)
        lines.append(f"variant {n}: {_changes_text(row.get('changes'))}")
        relabelled = _text(row.get("relabelled"))
        if relabelled:
            lines.append(f"  RELABELLED: {relabelled}")
        status = _text(row.get("recalc_status")) or "unreported"
        lines.append(f"  recalc: {status}")
        effect = _text(row.get("effect"))
        if effect:
            lines.append(f"  effect: {effect}")
        kpi = _kpi_lines(row.get("after"), None, row.get("deltas"), indent="    ")
        if kpi:
            lines.append("  KPIs after this variant, from its own recalculated copy:")
            lines.extend(kpi)
        # The variant header already lists every `lever=value` in full. Repeating
        # them under `applied` costs ~200 chars per variant and says nothing new
        # — but ONLY when the two sets are identical. A strict subset is the case
        # test 4 (2026-08-21) made expensive: a variant asked for
        # {wall_u, roof_u, floor_u}, only wall_u applied, and the wall-only delta
        # was later attributed to the whole package. That case is spelled out.
        asked, applied = _mapping(row.get("changes")), _rows(row.get("applied"))
        if applied and set(applied) == set(asked):
            lines.append(f"  applied: {_join(applied)}")
        else:
            lines.append("  " + _applied_line({"changes": row.get("changes")}, applied))
        details = _mapping(row.get("write_details"))
        if details:
            lines.append("  write details — what each lever physically wrote:")
            lines.extend(f"    {lever}: {_num(text)}" for lever, text in details.items())
        lines.extend(_partial_write_lines(row.get("partial_write"), indent="  "))
        rescued = _text(row.get("rescued"))
        if rescued:
            lines.append(f"  RESCUED: {rescued}")
        lines.extend(_sweep_verdict_lines(row.get("verdicts"), indent="  "))
        # Notes suppressed: a role's prose note repeats per variant and the
        # numbers are what a comparison reads. The role with no number still
        # prints "no single U-value reported", so nothing is claimed silently.
        element_u = _element_u_lines(row.get("element_u"), indent="    ", notes=False)
        if element_u:
            lines.append("  element U-values:")
            lines.extend(element_u)
        lines.extend(_not_writable_lines(row.get("not_writable"), indent="  "))
        diagnosis = _mapping(row.get("diagnosis"))
        if diagnosis:
            broken = _join(diagnosis.get("broken_kpis"))
            cells = _mapping(diagnosis.get("unreadable_cells"))
            by_sheet = _mapping(cells.get("by_sheet"))
            where = ", ".join(f"{sheet} ({_num(n_cells)} cells)"
                              for sheet, n_cells in by_sheet.items())
            lines.append(f"  BROKEN by this change — KPIs unreadable: {broken or 'unreported'}"
                         + (f"; unreadable cells on {where}" if where else ""))
            lines.extend(_slot_diagnosis_lines(diagnosis.get("slot_diagnosis"),
                                               indent="  "))

    return "\n".join(lines)


def _continuation_sweep_changes(args: dict, value: Any) -> dict | None:
    """The variants, and every bounded list inside the ones that ran.

    **This is the descriptor this wave was written for.** Measured on this
    worktree (2026-08-28) against the real ``brain._tool_message``: the recorded
    stacked 3-variant shape renders to 7,514 characters over 81 lines, and behind
    40 fat refs **30 of those 81 lines are delivered** — 3,182 characters, 42.3%.
    It does not level off: the same row repeated 6, 10 and 20 times renders 14,327
    / 23,473 / 46,343 characters and still delivers ~3,183, i.e. 22.2% / 13.6% /
    6.9%. More than half of a LibreOffice measurement the platform paid ~55 s a
    variant for stops at the byte counter, and until now nothing told the model.

    Two levels are counted, in one unit — a row the render could have carried:

    * a VARIANT. ``toolkit.sweep_changes`` builds ``clean`` (every non-empty object
      in ``variants``), slices it at ``settings.BRAIN_SWEEP_MAX_VARIANTS`` and
      never runs the rest. Those change-sets are in ``args``, so unlike
      ``change_plan``'s steps the total IS knowable and is counted, not guessed;
    * inside each variant that ran, its own bounded lists: the failing verdict rows
      (``_SWEEP_VERDICT_ROWS`` across all standards together), the element-U
      sub-rows, and the slot rows of a breakage diagnosis.

    Both levels feed one pair because ``basis: "complete"`` means *nothing was left
    out*. A sweep whose three variants all ran but whose second variant had four
    failing rows held back is not complete, and a descriptor counting only variants
    would have said it was.

    ``next_arg`` is the un-run change-sets themselves, under ``variants`` — the
    argument this tool advertises and the literal value that runs them. It is
    offered only when all three of these hold, and dropped rather than approximated
    otherwise: variants were genuinely dropped; the row count matches what the
    executor's own cap predicts, so ``runnable[shown:]`` is provably the un-run
    tail and not a variant that already cost a recalculation; and every dropped
    change-set is a flat ``{lever: scalar}`` that ``CONTINUATION_SCHEMA``'s depth
    bound can carry. The arithmetic survives all three failures — only the pointer
    goes.

    ``None`` when the payload or the arguments cannot be read as what they claim to
    be. A descriptor is a statement about a result; if the two halves it is derived
    from disagree, the honest output is no statement.
    """
    if not isinstance(value, dict):
        return None
    results = value.get("results")
    if not isinstance(results, list):
        return None
    asked = _mapping(args).get("variants")
    if not isinstance(asked, list):
        # The tool requires `variants`, so this is a payload nobody can pair with a
        # call. `total` would have to be invented, and there is no honest basis to
        # put it under.
        return None
    runnable = [v for v in asked if isinstance(v, dict) and v]
    variants_shown, variants_total = len(results), len(runnable)
    if variants_total < variants_shown:
        # More rows than change-sets: `evaluate_designs` documents one row per
        # variant, in order, so this pair cannot be reconciled and is not described.
        return None

    pairs = [(variants_shown, variants_total)]
    for row in results:
        row = _mapping(row)
        pairs.append(_sweep_verdict_counts(row.get("verdicts")))
        pairs.append(_element_u_counts(row.get("element_u")))
        pairs.append(_slot_counts(_mapping(row.get("diagnosis")).get("slot_diagnosis")))
    shown, total = _pairs_total(pairs)

    next_arg = None
    if variants_total > variants_shown:
        cap = settings.BRAIN_SWEEP_MAX_VARIANTS
        if variants_shown == min(variants_total, cap):
            dropped = _flat_scalar_variants(runnable[variants_shown:])
            if dropped:
                next_arg = {"name": "variants", "value": dropped}
    return {
        "shown": shown,
        "total": total,
        "basis": "complete" if shown == total else "capped_by_limit",
        "next_arg": next_arg,
    }


SWEEP_CHANGES = register(ToolSpec(
    name="sweep_changes",
    parameters=_parameters("sweep_changes"),
    output_schema=SWEEP_CHANGES_OUTPUT,
    render=_render_sweep_changes,
    presentation_meta=_presentation_recalc,
    continuation=_continuation_sweep_changes,
))


# ── 3. change_plan ────────────────────────────────────────────────────────────

_PLAN_STEP = {
    "type": "object",
    "additionalProperties": False,
    # No `required`: `toolkit._plan_step` strips every key whose value is None,
    # so any of these can be legitimately absent from a row.
    "properties": {
        "action": {"type": "string"},
        "write_at": {"type": "string"},
        "writable": {"type": "boolean"},
        "mechanism": {"type": "string"},
        "quantity": {"type": "string"},
        "verb": {"type": "string"},
        "current_value": _WORKBOOK_SCALAR,
        # Set only when the write does not land where it is shown — a PHPP
        # address is a chain, and the cell a person reads is often a mirror.
        "shown_at": {"type": "string"},
        "lever": {"type": "string"},
        "write_via": {"type": "string"},
        "options": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "option_count": {"type": ["integer", "null"]},
                "usable_count": {"type": "integer"},
                "some_values": {"type": "array", "items": _WORKBOOK_SCALAR},
                "all_values_from": {"type": "string"},
                "source": {"type": ["string", "null"]},
            }},
        # Whatever the plan's knowledge layer attached to this step. Open, and
        # said so out loud: the render quotes nothing from it.
        "context": {"type": "object", "additionalProperties": True},
        "refusal": {"type": "string"},
        "driven_by": _STRINGS,
        "change_instead": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"coordinate": {"type": ["string", "null"]},
                           "label": {"type": ["string", "null"]},
                           "value": _WORKBOOK_SCALAR,
                           "why": {"type": ["string", "null"]}}}},
        "editable": {"type": "string"},
        "protection": {"type": "string"},
    },
}

CHANGE_PLAN_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "intent", "direction", "lever", "step_count",
                 "executable_levers", "levers_available", "notes", "steps", "blocked"],
    "properties": {
        # Composed FIRST by the executor, on purpose: it says whether any step is
        # executable at all and whether the intent matched a lever this platform
        # knows. A truncation that ate it would leave the steps standing with no
        # statement of what may be claimed for them.
        "note": {"type": "string"},
        "intent": {"type": ["string", "null"]},
        "direction": {"type": ["string", "null"]},
        "lever": {"type": ["string", "null"]},
        "step_count": {"type": "integer"},
        "executable_levers": _STRINGS,
        "levers_available": _LEVER_CATALOGUE,
        "notes": {"type": "array", "items": {"type": "string"}},
        "steps": {"type": "array", "items": _PLAN_STEP},
        "blocked": {"type": "array", "items": _PLAN_STEP},
    },
}

#: Legal values previewed per step. The full catalogue is 84 glazings on the
#: reference workbook; `list_component_options` is the cheap call that returns
#: all of them, and the step names it. This is the list the 2026-08-23 finding
#: watched fill a keep budget — here it is bounded by the tool that knows it is
#: spendable, not by a counter that does not.
_PLAN_OPTION_VALUES = 4


def _plan_step_lines(step: Any, *, indent: str = "  ") -> list[str]:
    step = _mapping(step)
    head = _text(step.get("action")) or _text(step.get("quantity")) or "step"
    lines = [f"{indent}{head}"]
    where = _text(step.get("write_at"))
    if where:
        detail = f"{indent}  write at {where}"
        shown = _text(step.get("shown_at"))
        if shown:
            # The write does not land where the value is read. Naming both is
            # what stops a person editing the mirror.
            detail += f" (shown at {shown})"
        if step.get("current_value") is not None:
            detail += f", currently {_num(step['current_value'])}"
        lines.append(detail)
    lever = _text(step.get("lever"))
    via = _text(step.get("write_via"))
    if lever:
        # The one field that turns a plan row into an executable call.
        lines.append(f"{indent}  lever: {lever} (pass it to evaluate_change)")
    elif via:
        lines.append(f"{indent}  write_via: {via}")
    mechanism = _text(step.get("mechanism"))
    if mechanism:
        lines.append(f"{indent}  mechanism: {mechanism}")
    refusal = _text(step.get("refusal"))
    if refusal:
        lines.append(f"{indent}  REFUSED: {refusal}")
    for alt in _rows(step.get("change_instead")):
        alt = _mapping(alt)
        text = f"{indent}  change instead: {_num(alt.get('coordinate'))}"
        label = _text(alt.get("label"))
        if label:
            text += f" ({label})"
        if alt.get("value") is not None:
            text += f" = {_num(alt['value'])}"
        why = _text(alt.get("why"))
        if why:
            text += f" — {why}"
        lines.append(text)
    options = _mapping(step.get("options"))
    if options:
        some = [_num(v) for v in _rows(options.get("some_values"))[:_PLAN_OPTION_VALUES]]
        text = (f"{indent}  legal values: {_num(options.get('usable_count'))} usable of "
                f"{_num(options.get('option_count'))}")
        if some:
            text += " — e.g. " + "; ".join(some)
        text += f" (all of them: {_text(options.get('all_values_from')) or 'list_component_options'})"
        lines.append(text)
    driven = _join(step.get("driven_by"))
    if driven:
        lines.append(f"{indent}  driven by: {driven}")
    return lines


def _render_change_plan(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return _dump(value)

    lines: list[str] = []
    note = _text(value.get("note"))
    if note:
        lines.append(note)
    intent = _text(value.get("intent"))
    direction = _text(value.get("direction"))
    lever = _text(value.get("lever"))
    head = f"intent: {intent or '(none given)'}"
    if direction:
        head += f" — direction {direction}"
    head += f" — matched lever: {lever}" if lever else " — matched NO known lever"
    lines.append(head)
    lines.append(f"steps: {_num(value.get('step_count'))}; executable here: "
                 f"{_join(value.get('executable_levers')) or 'none'}")
    # This tool writes nothing and recalculates nothing, so it claims no KPI
    # effect. Saying so where the plan is read is cheaper than a wrong claim.
    lines.append("change_plan writes nothing and recalculates nothing — no KPI "
                 "effect may be claimed from it.")
    for message in _rows(value.get("notes")):
        lines.append(f"  note: {_num(message)}")

    steps = _rows(value.get("steps"))
    if steps:
        lines.append("steps:")
        for step in steps:
            lines.extend(_plan_step_lines(step))
    blocked = _rows(value.get("blocked"))
    if blocked:
        lines.append("blocked (not directly writable — read `change instead`):")
        for step in blocked:
            lines.extend(_plan_step_lines(step))
    lines.extend(_catalogue_lines(value.get("levers_available")))
    return "\n".join(lines)


def _continuation_change_plan(args: dict, value: Any) -> dict | None:
    """The plan rows on the page, and ``total: None`` — because nobody counted it.

    **``step_count`` is not a total and this descriptor will not launder it into
    one.** ``toolkit.change_plan`` (``toolkit.py:1811-1814``) does::

        steps   = [_plan_step(...) for s in (out.get("steps")   or [])[:_PLAN_STEPS]]
        blocked = [_plan_step(...) for s in (out.get("blocked") or [])[:_PLAN_STEPS]]
        ...
        "step_count": len(steps),

    — so ``step_count`` counts the SURVIVORS of a slice taken before the payload
    existed, and ``out["steps"]``' real length is not in ``(args, value)`` and
    cannot be recovered from it. Publishing ``len(steps)`` as ``total`` would put a
    number nobody measured under the one key the contract reserves for a number
    somebody did. So ``total`` is ``None``: the explicit "this was not measured",
    which is neither ``0`` nor an omitted key, and which a reader cannot mistake
    for "you have them all".

    The slice ITSELF is not in doubt — it runs on every call — so the basis is
    ``capped_by_limit``, which the contract documents as compatible with a null
    total: "a producer can know it cut without having counted the remainder".

    ``shown`` counts BOTH lists, because both are sliced at ``_PLAN_STEPS`` and both
    are printed. A blocked row is a plan row: it is the cell that was considered and
    refused, carried so the reason is visible, and a count that ignored it would
    under-report the page whenever the blocked list is the one that got cut.

    ``next_arg`` is ``None`` and this is a measurement, not a shrug. ``change_plan``
    advertises ``file_path``, ``intent`` and ``limit``; ``limit`` is bounded to 1-5
    by the executor and is spent upstream on assemblies and candidate cells
    (``change_plan.py:409`` ``assemblies[:limit]``, ``:510`` ``cells[:limit]``,
    ``:531`` ``results[:limit]``). The ``[:8]`` slice runs AFTER it and is a
    constant, so raising ``limit`` produces more candidates and the same eight
    steps. Naming it would be pointing the model at an argument that cannot deliver
    what the descriptor just said was missing.

    Measured on this worktree (2026-08-28, with this descriptor live and paying
    for itself): a plan at the executor's own ceiling — 8 steps and 8 blocked —
    renders to 6,187 characters over 87 lines and delivers 1,915 characters over 22
    lines behind 40 fat refs, 31.0%. At 0 refs it delivers 76 of 87, so this render
    overruns its own 6,000-char cap with no ref block at all.
    """
    if not isinstance(value, dict):
        return None
    return {
        "shown": len(_rows(value.get("steps"))) + len(_rows(value.get("blocked"))),
        "total": None,
        "basis": "capped_by_limit",
        "next_arg": None,
    }


def _presentation_change_plan(args: dict, value: Any) -> dict:
    """``{"card": "plan"}`` — an ordered set of proposed changes, nothing measured.

    **THIS USED TO SAY ``recalc``, AND THE PARAGRAPH BELOW EXPLAINED WHY THAT WAS
    A COMPROMISE.** It was: of the seven kinds then defined, ``recalc`` was the
    only remaining key that could reach ``ChangePlanView`` — while ``events.py``
    glosses ``recalc`` as "a measured before/after from a real recalculation",
    which this payload is not. The compromise was recorded honestly and it was
    still wrong, and the cost was borne by two other tools: ``evaluate_change``
    and ``sweep_changes``, which DO produce a measured before/after, could not
    have the key that describes them and so declared nothing and rendered as raw
    JSON — the tools this product exists to run.
    ``events.CardKind`` has an eighth member now and this is it. The old reasoning
    is kept below because it is the record of how a naming compromise quietly
    became the reason the most important payload on the platform had no view.

    The seven card kinds are written ONCE, in ``events.CardKind``; this returns one
    of them so the client dispatches on a key the producer declared instead of on
    the tool's NAME — which today is ``web/src/components/ToolResultView.tsx``'s
    ``TOOL_VIEWS``, five entries against 27 tools, a list somebody has to remember
    to edit when the 28th arrives.

    **Why ``recalc``, and the compromise in it, recorded so nobody re-derives it.**
    Measured 2026-08-30 on this worktree: ``TOOL_VIEWS`` holds exactly five keys —
    ``kpi_breakdown``, ``change_plan``, ``list_component_options``,
    ``trace_impact``, ``read_result`` — and four of them are named by a card of
    their own (``kpis``, ``options``, ``graph``, ``text``). ``ChangePlanView`` is
    the fifth, and of the seven kinds ``recalc`` is the only remaining key that can
    reach it. But ``events.py`` glosses ``recalc`` as *"a measured before/after
    from a real recalculation"*, and this payload is not that:
    :func:`_render_change_plan` prints, on every call, "change_plan writes nothing
    and recalculates nothing — no KPI effect may be claimed from it." The gloss is
    narrower than the key it labels.

    The alternative is worse, and that is the whole argument. ``generic`` is
    glossed "no declared view — render the payload plainly", so declaring it would
    route a payload that HAS a view into the raw-JSON fallback and delete
    ``ChangePlanView`` — the exact outcome the amendment from six kinds to seven
    was made to prevent.

    **The hazard this leaves, named rather than left to be tripped over:** if
    ``evaluate_change`` or ``sweep_changes`` ever declares ``recalc`` as well, one
    key will name two incompatible payload shapes, and ``ChangePlanView`` — which
    reads ``data.steps`` and ``data.blocked`` — will render "no plan" over a
    55-second recalculation. Neither declares a card today, and neither may until
    it has a view: ``tests/test_tool_specs_change_eval.py`` holds this module to
    the biconditional — a spec declares a card **if and only if** its tool is a key
    of ``TOOL_VIEWS`` — so the declaration is refused until the view exists, and
    required from the moment it does.

    **Pure by construction.** The return is a constant, so there is no clock, no
    counter, no dependence on object identity, and nothing of the caller's to
    mutate. The one branch mirrors :func:`_render_change_plan`'s own first line:
    when the payload is not a dict that render abandons its ordering and dumps the
    value, and a card declared over that dump would send ``ChangePlanView`` to
    print "no plan" over something that was never a plan. The two degrade
    TOGETHER — no recognised payload, no card, and the client's raw-JSON fallback
    shows what actually arrived.

    ``args`` is unread, deliberately: which view a payload belongs in is a fact
    about the payload, not about what was asked for.
    """
    if not isinstance(value, dict):
        return {}
    return {"card": "plan"}


CHANGE_PLAN = register(ToolSpec(
    name="change_plan",
    parameters=_parameters("change_plan"),
    output_schema=CHANGE_PLAN_OUTPUT,
    render=_render_change_plan,
    presentation_meta=_presentation_change_plan,
    continuation=_continuation_change_plan,
))


# ── 4. find_levers ────────────────────────────────────────────────────────────

FIND_LEVERS_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "blocked_by_dormant_terms", "target", "kpi", "lever_count",
                 "levers", "also_in_cone", "also_in_cone_note"],
    "properties": {
        # Composed FIRST by the executor for exactly the reason this wave exists:
        # a truncation that ate the reason a lever cannot work would leave the
        # recommendation standing without it. It carries three separate claims —
        # graph silence, a truncated reachability walk, and levers the workbook
        # itself refutes — and none of them may be dropped.
        "note": {"type": "string"},
        "blocked_by_dormant_terms": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"coordinate": {"type": ["string", "null"]},
                           "label": {"type": ["string", "null"]},
                           "condition": {"type": ["string", "null"]},
                           "switched_off_by": _STRINGS}}},
        "target": {"type": "string"},
        "kpi": {"type": ["string", "null"]},
        "lever_count": {"type": "integer"},
        "levers": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["lever", "cell_count", "writable_by_platform", "reaches_kpi",
                         "takes"],
            "properties": {
                "lever": {"type": "string"},
                "coordinate": {"type": ["string", "null"]},
                "cell_count": {"type": "integer"},
                "kind": {"type": ["string", "null"]},
                "writable_by_platform": {"type": "string"},
                "reaches_kpi": {"type": "boolean"},
                "reached_via": {"type": ["string", "null"]},
                # What evaluate_change expects for this lever. On the row itself,
                # because a lever whose input format has to be guessed gets
                # guessed wrong — a real transcript spent two turns decoding
                # wall_u=100 as a U-value when it is a thickness cell.
                "takes": {"type": "string"},
                "value": _WORKBOOK_SCALAR,
                "current": {"type": "string"},
            }}},
        # Influences the KPI but this platform cannot write it. Rows are
        # None-stripped, so only `coordinate` is guaranteed.
        "also_in_cone": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["coordinate"],
            "properties": {
                "coordinate": {"type": "string"},
                "label": {"type": "string"},
                "named_range": {"type": "string"},
                "value": _WORKBOOK_SCALAR,
                "kind": {"type": "string"},
                "distance": {"type": "number"},
                "writable_by_platform": {"type": "string"},
                "reaches_kpi": {"type": "boolean"},
            }}},
        "also_in_cone_note": {"type": "string"},
    },
}

#: Cone rows printed before the rest are counted. These are cells this platform
#: cannot write, so they are the most compressible thing in the payload — but the
#: list is a completeness claim ("cells outside this list cannot change it"), and
#: a silently shortened completeness claim is a false one. Hence the count.
_CONE_ROWS = 8


def _render_find_levers(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return _dump(value)

    lines: list[str] = []
    target = _text(value.get("target"))
    kpi = _text(value.get("kpi"))
    head = f"levers for {kpi or 'the target'}"
    if target:
        head += f" ({target})"
    lines.append(f"{head}: {_num(value.get('lever_count'))} writable on this workbook")
    note = _text(value.get("note"))
    if note:
        lines.append(note)

    # The write vocabulary. Each row names its kind; the prose for what a kind
    # takes is printed ONCE below as a legend — several levers share a kind, and
    # `_LEVER_TAKES["u_value"]` alone is ~250 characters repeated per row.
    kinds: dict[str, str] = {}
    rows = _rows(value.get("levers"))
    if rows:
        lines.append("levers this platform can WRITE here (pass one to evaluate_change):")
    for row in rows:
        row = _mapping(row)
        kind = _text(row.get("kind"))
        takes = _text(row.get("takes"))
        if kind and takes and kind not in kinds:
            kinds[kind] = takes
        head_bits = f"  {_num(row.get('lever'))}" + (f" [{kind}]" if kind else "")
        bits = []
        reaches = row.get("reaches_kpi")
        if reaches is True:
            bits.append("reaches this KPI")
        elif reaches is False:
            # NOT "cannot reach": the note above says whether this is graph
            # silence, a workbook that refutes the lever, or a walk that ran out
            # of budget. Three different facts that must not read alike.
            via = _text(row.get("reached_via"))
            bits.append("reaches_kpi: false" + (f" ({via})" if via else ""))
        coordinate = _text(row.get("coordinate"))
        if coordinate:
            bits.append(f"at {coordinate}")
        count = row.get("cell_count")
        if isinstance(count, int) and not isinstance(count, bool) and count > 1:
            bits.append(f"{count} cell(s)")
        if "value" in row:
            bits.append(f"currently {_num(row['value'])}")
        current = _text(row.get("current"))
        if current:
            # The u_value rows carry a pointer here, not a number: the raw first
            # cell is a thickness, and printing it as a U-value is the trap.
            bits.append(f"current: {current}")
        lines.append(f"{head_bits} — {', '.join(bits)}" if bits else head_bits)
    if kinds:
        lines.append("what each kind takes as its evaluate_change value:")
        lines.extend(f"  {kind}: {takes}" for kind, takes in kinds.items())

    dormant = _rows(value.get("blocked_by_dormant_terms"))
    if dormant:
        lines.append("terms this workbook has switched off (every route through them "
                     "is dead — recommending them would be advice the file refutes):")
        for row in dormant:
            row = _mapping(row)
            text = f"  {_num(row.get('coordinate'))}"
            label = _text(row.get("label"))
            if label:
                text += f" ({label})"
            condition = _text(row.get("condition"))
            if condition:
                text += f": {condition}"
            switched = _join(row.get("switched_off_by"))
            if switched:
                text += f" — switched off by {switched}"
            lines.append(text)

    cone = _rows(value.get("also_in_cone"))
    if cone:
        lines.append("also in the KPI's dependency cone, NOT writable here:")
        cone_note = _text(value.get("also_in_cone_note"))
        if cone_note:
            # A completeness claim about the cone — kept whole, because a
            # shortened completeness claim is a false one.
            lines.append(f"  {cone_note}")
        for row in cone[:_CONE_ROWS]:
            row = _mapping(row)
            text = f"  {_num(row.get('coordinate'))}"
            label = _text(row.get("label")) or _text(row.get("named_range"))
            if label:
                text += f" ({label})"
            if "value" in row:
                text += f" = {_num(row['value'])}"
            if row.get("reaches_kpi") is False:
                text += " — reaches_kpi: false"
            lines.append(text)
        if len(cone) > _CONE_ROWS:
            lines.append(f"  (+{len(cone) - _CONE_ROWS} more cone row(s) not shown; "
                         "none of them is writable by this platform)")
    return "\n".join(lines)


FIND_LEVERS = register(ToolSpec(
    name="find_levers",
    parameters=_parameters("find_levers"),
    output_schema=FIND_LEVERS_OUTPUT,
    render=_render_find_levers,
))


# ── 5. propose_change (behind settings.HARNESS_PROPOSE_CHANGE) ────────────────

#: One rule-check row, as ``eval_runner._rule_row`` builds it out of the
#: recalculated copy's own criteria table.
#:
#: The row shape used to be ``{rule, verdict, detail}``, which flattens the one
#: distinction CLAUDE.md says an answer must never flatten: a limit read from
#: the customer's own criteria cell and a Passive House constant this platform
#: supplies because the workbook states none would arrive indistinguishable, and
#: the platform would present the constant as if the workbook had stated it. So
#: ``limit``, ``limit_source`` and ``limit_exactness`` are all on the row now.
#:
#: **``required`` is ``rule``/``verdict`` only, and that is a measurement rather
#: than a loose contract.** The provenance pair was required here first; driven
#: over the two DIAGNOSTIC rows this tool can publish — an unrecognised criteria
#: layout and a crash inside the rule step — it logged
#: ``$.verdicts[0].limit_source: required property is missing`` on payloads
#: production really produces, because neither row has a limit for a provenance
#: to be about. A contract that a producer cannot satisfy is a contract that gets
#: read as noise. The invariant is conditional — *a row that states a ``limit``
#: states where the limit came from* — which this restricted JSON-Schema subset
#: has no ``if``/``then`` to express, so it is held by
#: ``tests/test_tool_specs_change_eval.py`` and by the executor's own guard in
#: ``tests/test_harness_propose_change.py`` instead of being weakened to fit.
#:
#: Both enums are ``app/tool_specs/compliance.py``'s, by value — the same words
#: ``toolkit`` writes on every ``check_compliance`` row. A second spelling of one
#: distinction is two distinctions the day either moves.
_RULE_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["rule", "verdict"],
    "properties": {
        # Which standard judged this row. A verdict against Passive House must
        # never be readable as a verdict against the standard the file selects.
        "standard": {"type": "string"},
        "rule": {"type": "string"},
        # `toolkit._STATUS_WORDS`' vocabulary: PHPP's own `None` and `"-"` are
        # normalised to `unknown` (could not judge) and `no_criterion` (no
        # requirement here), which are different facts and neither is a failure.
        # `error` is the rule step itself failing.
        "verdict": {"enum": ["pass", "fail", "unknown", "no_criterion", "error"]},
        "value": _WORKBOOK_SCALAR,
        "limit": _WORKBOOK_SCALAR,
        "limit_source": {"enum": ["workbook", "bodye_constant"]},
        "limit_exactness": {"enum": ["exact", "selector_dependent", "zone_dependent",
                                     "unknown", "not_evaluable", "not_from_workbook"]},
        # PHPP's own alternative column — Passive House's heating
        # demand-OR-load path. Present only when it judged something.
        "alt_limit": _WORKBOOK_SCALAR,
        "alt_verdict": {"type": "string"},
        # Prose, and only where there is prose: an unrecognised criteria layout
        # or a crash inside the rule step. A criteria row carries none.
        "detail": {"type": "string"},
    },
}

PROPOSE_CHANGE_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["disclaimer", "ok", "rule_verdict", "feedback", "patch",
                 "metrics", "verdicts", "limits_source", "steps"],
    "properties": {
        # First, because the budget composer trims from the tail and this tool
        # now reports criteria verdicts off a recalculated copy of the user's
        # own workbook — the payload CLAUDE.md's "never present an estimate as
        # certified" rule is about.
        "disclaimer": {"type": "string"},
        "ok": {"type": "boolean"},
        # The rule check's own headline, separate from `ok` because `ok` folds in
        # validation and calculation too. `check_compliance`'s own three words
        # plus `not_measured` — the `None`-versus-`{}` distinction
        # `toolkit.evaluate_change` protects at source, carried this far: a run
        # that measured no criteria table has NOT found the design compliant.
        "rule_verdict": {"enum": ["pass", "fail", "incomplete", "not_measured"]},
        "feedback": {"type": "string"},
        "patch": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "action": {"type": "string"},
                "target": {"type": "string"},
                "attr": {"type": "string"},
                # A lever value is a number or a certified component NAME. A dict
                # here would be a malformed call, and logging that is the point.
                "value": _WORKBOOK_SCALAR,
                "expect_old": _WORKBOOK_SCALAR,
                "reason": {"type": "string"},
            }},
        # The verified after-values `EvalRunner` read out of the recalc.
        "metrics": {"type": "object", "additionalProperties": {"type": "number"}},
        "verdicts": {"type": "array", "items": _RULE_ROW},
        # `toolkit.LIMITS_SOURCE`, forwarded: what `limit_source` MEANS. The
        # vocabulary without its legend is a field the answer cannot use.
        "limits_source": {"type": "string"},
        "steps": {"type": "integer"},
    },
}


#: What each `rule_verdict` means, spelled out where the answer is written.
#:
#: The `fail` line is the one this wave exists for. A verified recalculation
#: whose criteria do not clear used to reach the model as `evidence.error` with
#: `data: None` and zero refs; it is now a payload, and a payload whose headline
#: did not say what it was would be the same defect with better plumbing — the
#: model would read exact KPIs beside `ok=false` and have to guess whether the
#: measurement failed or the building did.
_RULE_VERDICT_HEADLINES: dict[str, str] = {
    "pass": ("rule check: PASS — every criterion row below is met by the "
             "recalculated design. Not a certification."),
    "fail": ("rule check: FAIL — the recalculation VERIFIED and the metrics "
             "below are exact; at least one criterion row of the recalculated "
             "design does not meet its limit. Claim no compliance. Read the "
             "rows before calling the design non-compliant: Passive House's "
             "heating demand-OR-load path is two rows and this headline does "
             "not fold it."),
    "incomplete": ("rule check: INCOMPLETE — a criterion row could not be "
                   "judged on the recalculated copy. No pass may be claimed."),
    "not_measured": ("rule check: NOT MEASURED — no criteria table came back "
                     "from the recalculated copy, so no pass and no failure "
                     "may be claimed for this change."),
}


def _limit_with_provenance(row: dict) -> str:
    """The limit and WHERE IT CAME FROM, in one phrase.

    `app/tool_specs/compliance.py`'s own spelling (``limit <source>/<exactness>``),
    reused rather than re-invented: these are the same criteria rows
    ``check_compliance`` prints, and one distinction deserves one spelling.

    Rendered unconditionally when the row carries either field, because the
    silence is the failure mode. A `bodye_constant` limit printed as a bare number
    beside a workbook-read one is the platform presenting a Passive House
    constant as if the user's file had stated it.
    """
    source = _text(row.get("limit_source"))
    exactness = _text(row.get("limit_exactness"))
    if not source and not exactness:
        return ""
    return f"limit {source or 'source unstated'}/{exactness or 'exactness unstated'}"


def _rule_line(row: Any, *, indent: str = "  ") -> str:
    row = _mapping(row)
    standard = _text(row.get("standard"))
    head = f"{indent}{_num(row.get('rule'))}: {_num(row.get('verdict'))}"
    if standard:
        # Which standard judged it, on the row. A verdict against Passive House
        # must never be readable as a verdict against the one the file selects.
        head = f"{indent}[{standard}] {_num(row.get('rule'))}: {_num(row.get('verdict'))}"
    parts = []
    if "value" in row or "limit" in row:
        parts.append(f"{_num(row.get('value'))} vs limit {_num(row.get('limit'))}")
    provenance = _limit_with_provenance(row)
    if provenance:
        parts.append(provenance)
    if row.get("alt_verdict") is not None:
        # PHPP's alternative column — Passive House's heating demand-OR-load
        # path. A group passes if EITHER path clears in full, so a row read on
        # its criterion column alone can call a passing building a failure.
        parts.append(f"alternative limit {_num(row.get('alt_limit'))} "
                     f"-> {_num(row['alt_verdict'])}")
    detail = _text(row.get("detail"))
    if detail:
        parts.append(detail)
    return head + (" — " + "; ".join(parts) if parts else "")


def _render_propose_change(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return _dump(value)

    # THE DISCLAIMER GOES FIRST, for the reason `_render_evaluate_change` spells
    # out: `brain._fit_text` cuts from the END, and this is a recalc tool.
    disclaimer = _text(value.get("disclaimer"))
    lines: list[str] = [disclaimer] if disclaimer else []

    patch = _mapping(value.get("patch"))
    lines.append(f"propose_change: ok={_num(value.get('ok'))}, "
                 f"{_num(value.get('steps'))} step(s) of validate -> calculate -> rule-check")

    # 1 — anything that changes what the numbers MEAN, before the numbers.
    headline = _RULE_VERDICT_HEADLINES.get(_text(value.get("rule_verdict")))
    if headline:
        lines.append(headline)

    target = _text(patch.get("target"))
    if target:
        # What was actually written, before the numbers it produced: an anchored
        # patch is only meaningful together with its target and its anchor.
        text = f"patch: {_text(patch.get('action')) or 'patch'} {target}"
        attr = _text(patch.get("attr"))
        if attr and attr != "value":
            text += f".{attr}"
        text += f" = {_num(patch.get('value'))}"
        if patch.get("expect_old") is not None:
            text += f" (anchored on old value {_num(patch['expect_old'])})"
        lines.append(text)

    metrics = _mapping(value.get("metrics"))
    if metrics:
        lines.append("verified metrics after the patch:")
        lines.extend(f"  {key} = {_num(val)}" for key, val in metrics.items())

    verdicts = _rows(value.get("verdicts"))
    if verdicts:
        lines.append("rule check, from the recalculated copy's own criteria "
                     "cells (not a certification):")
        lines.extend(_rule_line(row) for row in verdicts)
        limits_source = _text(value.get("limits_source"))
        if limits_source:
            # Against the limits it qualifies, not at the end — the same
            # placement `app/tool_specs/file_reading.py` argues for: "a caveat
            # read after the reader has moved on is a caveat nobody applied".
            lines.append(limits_source)

    feedback = _text(value.get("feedback"))
    if feedback:
        lines.append(f"feedback: {feedback}")
    reason = _text(patch.get("reason"))
    if reason:
        # The caller's own stated reason, echoed last: surfaced in the ledger,
        # never trusted (`Patch.reason`'s own docstring).
        lines.append(f"stated reason (the model's, not the engine's): {reason}")
    return "\n".join(lines)


#: **No ``continuation``, and it is a decision rather than an omission.**
#: ``_render_propose_change`` bounds nothing: every entry of ``metrics`` and every
#: row of ``verdicts`` is printed, ``steps`` is an integer (the pipeline's
#: validate -> calculate -> rule-check count, not a list), and ``patch`` is one
#: record. There is no list whose length this render limits, so ``shown`` would
#: equal ``total`` on every call this tool can ever make and the descriptor could
#: only ever read ``0 of 0, complete``. A promise that cannot vary is not one, and
#: it is not free: the survey measured a continuation at ~120 characters of render
#: budget, and ``brain._tool_message`` would then have to weigh it against the
#: result floor on a tool that does not need it.
#:
#: **Nothing is capped even though the payload got much wider**, and that is the
#: choice, re-measured on this worktree (2026-09-17) after the verdicts started
#: arriving from the recalculated copy. The golden — six real Passive House
#: criteria rows, each with its limit's provenance, plus the disclaimer and
#: ``limits_source`` — renders to **2,163 characters over 18 lines** and reaches
#: the model at **2,194 / 5,886 / 6,806 / 7,787** characters behind 0, 20, 25 and
#: 40 fat refs, against its 9,000-char cap: delivered whole at every one. The
#: earlier measurement was 1,832 characters over 26 lines at 8 synthetic metrics
#: and 12 rule rows, and the payload's own golden was 448.
#:
#: Capping the verdict rows was considered and refused. They are a completeness
#: claim about a certification check ("these are the criteria and this is how the
#: patched design does against each"), and this module's own rule is that "a
#: silently shortened completeness claim is a false one" — so the alternative to
#: printing them all is a descriptor, which is the Class-D decision reopened for a
#: list that measurably fits. If a payload ever does overrun, the model gets
#: ``brain``'s truncation note — the cut landed on a line boundary, nothing above
#: it is half a number — which is the designed Class-D behaviour and the thing to
#: revisit if a real transcript shows this render being cut.
PROPOSE_CHANGE: ToolSpec | None = None
if _is_advertised("propose_change"):
    PROPOSE_CHANGE = register(ToolSpec(
        name="propose_change",
        parameters=_parameters("propose_change"),
        output_schema=PROPOSE_CHANGE_OUTPUT,
        render=_render_propose_change,
    ))


# ── search_design ─────────────────────────────────────────────────────────────
#
# THE ONLY TOOL IN THE REGISTRY THAT DOES NOT ANSWER. It starts a job and returns
# a handle, because one exact recalculation is 30-56 s and a search needs six to
# twelve of them against a 600 s turn deadline.
#
# That shape is what its schema has to describe, and it is why the payload is a
# union of three states rather than one result: `started`, `running`, `done`.

SEARCH_DESIGN_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    # `state` is the ONLY universally required field, and that is deliberate: the
    # three states genuinely carry different things, and a `required` list that
    # demanded `job_id` on all of them would be describing a payload this tool
    # cannot produce. The client branches on `state` first, like the reader does.
    "required": ["state"],
    "properties": {
        "state": {
            "type": "string",
            "enum": ["started", "running", "done", "failed"],
            "description": (
                "`started`: the search is queued — say so and finish the turn. "
                "`running`: one is already under way on this workbook; report it "
                "rather than starting a second, which would contend for the single "
                "session slot and measure the same building twice. "
                "`done`: the result, every number of it an exact recalculation. "
                "`failed`: the last search for this target did not finish — say "
                "so and report NO figure for it, because there is none."
            ),
        },
        "job_id": {"type": "string"},
        "asked": {
            "type": "object", "additionalProperties": True,
            "description": "the kpi, limit and standard this search is working to",
        },
        "will_measure": {
            "type": "array", "items": {"type": "string"},
            "description": "the levers it will probe, one exact recalculation each",
        },
        "excluded": {
            "type": "object", "additionalProperties": {"type": "string"},
            "description": (
                "writable levers this search refuses, each with its reason. Two of "
                "them change WHICH STANDARD the building is judged against rather "
                "than the building, and an optimiser that found either would "
                "'solve' any brief by relabelling."
            ),
        },
        "result": {
            "type": "string",
            "description": "the finished search, as the job wrote it",
        },
        "note": {"type": "string"},
        "disclaimer": {"type": "string"},
    },
}


def _render_search_design(args: dict, value: Any) -> str:
    """One line the model can act on, and never a number it did not measure.

    `(args, value)`, like every other render in this registry. The first version
    took `value` alone and would have raised `TypeError` on every call — caught by
    the golden gate the moment this spec was given a payload to render, which is
    what that gate is for.
    """
    state = str((value or {}).get("state") or "")
    asked = (value or {}).get("asked") or {}
    if state == "failed":
        # Its own line, and before `done`. Rendered as `done` with an empty
        # `result` this read "design search finished —" with nothing after the
        # dash: a finished search that reports nothing, which invites the model to
        # fill the silence. It has to say the failure out loud.
        return ("the last design search for this target DID NOT FINISH and "
                "produced no result — say so, report no figure for it, and do not "
                "infer one: " + str((value or {}).get("note") or "").strip())
    if state == "done":
        return (f"design search finished — {(value or {}).get('result') or ''}").strip()
    target = ""
    if asked.get("kpi") is not None:
        target = f" for {asked.get('kpi')} <= {asked.get('limit')}"
    if state == "running":
        return (f"a design search{target} is already under way on this workbook; "
                "report it and ask again on a later turn")
    levers = (value or {}).get("will_measure") or []
    return (f"design search started{target}; it will measure {len(levers)} levers, "
            "30-56 s each. Tell the reader it is running and finish the turn.")


def _presentation_search_design(args: dict, value: Any) -> dict:
    """``{"card": "run"}`` — work that has started, not an answer.

    Unconditional across all three states, and that is the point of the kind: the
    reader has to be able to tell `started` from `running` from `done` at a
    glance, and a card withheld on the first two would render exactly the states
    that are hardest to read as raw JSON.

    NOT `plan`: that kind is an ordered set of proposed changes awaiting a human
    decision, and rendering a run as one would put an Approve button under work
    that is already running. NOT `recalc`: on `started` and `running` there are no
    numbers yet, and `RecalcView` over a payload with no `exact_outputs` renders
    "The recalculation returned no KPI values." — a true sentence about the wrong
    thing.
    """
    return {"card": "run"}


SEARCH_DESIGN = register(ToolSpec(
    name="search_design",
    parameters=_parameters("search_design"),
    output_schema=SEARCH_DESIGN_OUTPUT,
    render=_render_search_design,
    presentation_meta=_presentation_search_design,
))
