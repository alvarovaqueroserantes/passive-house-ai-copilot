"""Golden-payload tests for the file-reading group's output contracts.

One golden test per tool, each of them three assertions in one call
(``tool_spec.assert_render_matches``): the payload satisfies the schema it is
meant to demonstrate, the render is PURE — byte-identical across calls, identical
on an equal-but-distinct value, and mutating nothing — and the bytes are exactly
what is written down here.

The golden string alone would be a tautology: it can be regenerated from whatever
the render happens to do. So every tool also carries a second test that names, in
its own words, the fields that must survive — the engine figures, the verdict, the
disclaimer, the derivation path — and asserts them independently of the byte pin.
When a render changes deliberately, the golden string is updated and those keep
their teeth.

The payloads are the shapes the executors in ``app/toolkit.py`` really build, with
figures measured on the reference EN V10.6 workbook and recorded in CLAUDE.md:
heating 80.9877408 kWh/(m²a), load 31.491265162 W/m², PER 119.421716593, a
592,804-node graph with 2,216 defined names, and the climate catalogue's one live
row out of 1,232.
"""
from __future__ import annotations

import collections
import copy
import dataclasses
import pathlib
import re

import pytest

from app import events, tool_schemas, tool_spec
from app.tool_specs import file_reading

GROUP = ("read_file", "find_cells", "explain_number", "kpi_breakdown", "audit_file")

#: Verbatim from ``toolkit.DISCLAIMER`` — pinned as payload here, and pinned
#: against the live constant by ``test_the_disclaimer_survives_the_render``.
DISCLAIMER = ("Design-stage estimate from the uploaded workbook — not a Passive "
              "House certification.")

LIMITS_SOURCE = (
    "`limit_source: bodye_constant` rows use a Passive House Classic figure this "
    "platform applies only because the workbook states none for that KPI — that "
    "figure is NOT from the user's workbook. `limit_source: workbook` rows ARE "
    "read from THIS file's own criteria tables (Verification!AL:BT, PHPP's copy "
    "of the BODYE matrix; see check_compliance's `standard` argument) — real cells, "
    "but still not the origin of the standard's TEXT. Either way, call "
    "search_knowledge to learn what a limit means or why — only that lane can "
    "cite the standard."
)


@pytest.fixture(autouse=True, scope="module")
def _specs_loaded():
    """The registry is filled by importing the package, not by being asked."""
    tool_spec.load_specs()


def _spec(name: str) -> tool_spec.ToolSpec:
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered spec"
    return spec


# ── the group's own wiring ────────────────────────────────────────────────────

def test_every_tool_in_the_group_is_registered():
    assert {s.name for s in file_reading.SPECS} == set(GROUP)
    for name in GROUP:
        assert tool_spec.get(name) is not None


def test_parameters_are_the_live_input_schema_object():
    """Not a copy — the SAME dict ``tool_schemas.TOOLS`` puts on the wire.

    ``parameters`` is frozen this wave, and identity is a stronger guarantee than
    equality: a copy could drift, a shared object cannot.
    """
    by_name = {e["function"]["name"]: e["function"]["parameters"]
               for e in tool_schemas.TOOLS if "function" in e}
    for name in GROUP:
        assert _spec(name).parameters is by_name[name]


def test_output_schemas_are_inside_the_validator_subset():
    """``register`` already refuses otherwise; asserted here so the reason a spec
    failed to load is a named schema path rather than a collection error."""
    for name in GROUP:
        assert tool_spec.check_schema(_spec(name).output_schema) == []


def test_no_spec_in_this_group_declares_a_timeout():
    """The wall-clock budget for these five is DERIVED — ``tool_schemas.
    TOOL_COST_CLASS`` prices them "cheap" and ``brain.CLASS_COST_S`` maps a class
    to settings-tunable seconds. A literal here would be a second source of truth
    for the same number, and Wave 4 has not decided that policy yet."""
    for name in GROUP:
        assert _spec(name).timeout_s is None


# ── 1. read_file ──────────────────────────────────────────────────────────────

#: Imported, not restated. A caveat kept in two places is a caveat that
#: drifts, and the drifted copy is the one a reader sees.
from app.toolkit import _CRITERION_QUALIFICATIONS as QUALIFICATIONS  # noqa: E402
from app.tool_specs.file_reading import (  # noqa: E402
    _QUALIFICATION_CHARS, _clip, _flat)


def _clipped(text: str) -> str:
    """The render's own clip, not a second copy of the rule.

    The full caveat lives in the payload; the render carries the first clause and
    says how much it cut. Restating that here by hand is how a golden and a
    renderer drift apart while both look right.
    """
    return _clip(_flat(text), _QUALIFICATION_CHARS)

READ_FILE_VALUE: dict = {
    "file": "PHPP_EN_V10.6_Variants_AKTUELL.xlsm",
    "template": {"template_type": "variants", "phpp_version": "10.6",
                 "language": "EN"},
    "kpis": [
        # A limit THIS workbook states, in its own criteria column.
        {"kpi": "specific_heating_demand", "label": "Heating demand",
         "coordinate": "Verification!I36", "value": 80.9877408,
         "sheet": "Verification", "unit": "kWh/(m²a)", "limit": 15,
         "limit_source": "workbook", "limit_exactness": "exact",
         "limit_cell": "Verification!K36", "qualification": None,
         "verdict": "fail", "margin": -65.9877408},
        # A limit the PLATFORM supplies because the workbook states none — and
        # one of the three the plain number flattens.
        {"kpi": "peak_heating_load", "label": "Heating load",
         "coordinate": "Verification!I38", "value": 31.491265162,
         "sheet": "Verification", "unit": "W/m²", "limit": 10,
         "limit_source": "bodye_constant", "limit_exactness": "not_from_workbook",
         "limit_cell": None,
         "qualification": QUALIFICATIONS["peak_heating_load"],
         "verdict": "fail", "margin": -21.491265162},
        {"kpi": "per_demand", "label": "PER demand",
         "coordinate": "Verification!I48", "value": 119.421716593,
         "sheet": "Verification", "unit": "kWh/(m²a)", "limit": 60,
         "limit_source": "bodye_constant", "limit_exactness": "not_from_workbook",
         "limit_cell": None, "qualification": None,
         "verdict": "fail", "margin": -59.421716593},
        # No limit and nothing to judge: `verdict` and `margin` are None, and the
        # render must print neither rather than inventing a pass. With no limit
        # there is no provenance to state either — None, not a guess.
        {"kpi": "treated_floor_area", "label": "Treated floor area",
         "coordinate": "Verification!I19", "value": 128.9, "sheet": "Verification",
         "unit": "m²", "limit": None, "limit_source": None,
         "limit_exactness": None, "limit_cell": None, "qualification": None,
         "verdict": None, "margin": None},
        # A blank KPI cell WITH a limit — the second unjudgeable case.
        {"kpi": "overheating_frequency", "label": "Overheating frequency",
         "coordinate": "Verification!I42", "value": None, "sheet": "Verification",
         "unit": "%", "limit": 10, "limit_source": "bodye_constant",
         "limit_exactness": "not_from_workbook", "limit_cell": None,
         "qualification": QUALIFICATIONS["overheating_frequency"],
         "verdict": None, "margin": None},
    ],
    "sheets": ["Areas", "Climate", "Components", "Heating", "U-values",
               "Variants", "Ventilation", "Verification", "Windows"],
    "integrity": {"cycles": 0, "crashed": 0, "unresolved": 3},
    "graph": {"cells": 592804, "named_ranges": 2216},
    "active_selections": {
        "climate": {"selected": "NL - De Bilt", "row": 955,
                    "selector_named_range": "Klima_Standort", "of_rows": 1232},
    },
    "limits_source": LIMITS_SOURCE,
    "disclaimer": DISCLAIMER,
}

READ_FILE_EXPECTED = """\
read_file — PHPP_EN_V10.6_Variants_AKTUELL.xlsm
Design-stage estimate from the uploaded workbook — not a Passive House certification.

KPIs (5):
  specific_heating_demand  [Verification!I36]  "Heating demand"  = 80.9877408 kWh/(m²a)  limit 15 (this workbook, Verification!K36)  margin -65.9877408  fail
  peak_heating_load  [Verification!I38]  "Heating load"  = 31.491265162 W/m²  limit 10 (BODYE constant, not from this workbook)  margin -21.491265162  fail
      — {load_note}
  per_demand  [Verification!I48]  "PER demand"  = 119.421716593 kWh/(m²a)  limit 60 (BODYE constant, not from this workbook)  margin -59.421716593  fail
  treated_floor_area  [Verification!I19]  "Treated floor area"  = 128.9 m²
  overheating_frequency  [Verification!I42]  "Overheating frequency"  = (blank) %  limit 10 (BODYE constant, not from this workbook)
      — {overheating_note}
Limits: {limits}
Workbook: template type variants, phpp version 10.6, language EN

Active catalogue selections (which row of each embedded catalogue this building is on):
  climate: NL - De Bilt  (row 955 of 1232)  selector Klima_Standort

Integrity: cycles 0  crashed cells 0  unresolved names 3
Graph: 592804 cells, 2216 named ranges
Sheets (9): Areas, Climate, Components, Heating, U-values, Variants, Ventilation, \
Verification, Windows""".format(limits=LIMITS_SOURCE,
           load_note=_clipped(QUALIFICATIONS["peak_heating_load"]),
           overheating_note=_clipped(QUALIFICATIONS["overheating_frequency"]))


def test_read_file_golden():
    tool_spec.assert_render_matches(_spec("read_file"), {}, READ_FILE_VALUE,
                                    READ_FILE_EXPECTED)


def test_read_file_keeps_every_engine_figure_and_verdict():
    text = _spec("read_file").render({}, READ_FILE_VALUE)
    for figure in ("80.9877408", "31.491265162", "119.421716593", "128.9",
                   "-65.9877408", "-21.491265162", "-59.421716593",
                   "592804", "2216", "955", "1232"):
        assert figure in text, f"{figure} was lost by the render"
    # Every KPI must still be identifiable by its own coordinate.
    for coordinate in ("Verification!I36", "Verification!I38", "Verification!I48"):
        assert coordinate in text
    # COUNTED ON THE KPI LINES, not across the whole render.
    #
    # This was `text.count("fail") == 3`, and W4.2 broke it by adding a
    # qualification line that explains what a `fail` on the load criterion means.
    # A substring count over the whole document cannot tell a VERDICT from a
    # sentence about verdicts — so it would go on being loosened every time the
    # prose grows, until it counted nothing. A verdict is the last field of a KPI
    # row; that is what is counted.
    kpi_lines = [ln for ln in text.splitlines()
                 if ln.startswith("  ") and "[Verification!" in ln]
    verdicts = [ln.rsplit("  ", 1)[-1].strip() for ln in kpi_lines]
    assert verdicts.count("fail") == 3, verdicts
    # The two unjudgeable KPIs print no verdict at all — silence is the honest
    # answer where the workbook states no limit or holds no value.
    assert "pass" not in verdicts, verdicts
    assert "NL - De Bilt" in text, "the active climate row is how the model knows WHERE"


def test_read_file_puts_the_disclaimer_where_a_cut_cannot_reach_it():
    text = _spec("read_file").render({}, READ_FILE_VALUE)
    assert text.splitlines()[1] == DISCLAIMER


def test_the_disclaimer_the_executor_attaches_is_the_one_pinned_here():
    """The house rule is that the disclaimer never moves. If ``toolkit`` reworded
    it, this test — not a silent golden refresh — is what says so."""
    from app import toolkit

    assert toolkit.DISCLAIMER == DISCLAIMER
    assert toolkit.LIMITS_SOURCE == LIMITS_SOURCE


# ── 2. find_cells ─────────────────────────────────────────────────────────────

FIND_CELLS_NOTE = (
    "Structural filter over this workbook's own cells, ranked so cells that can "
    "move a KPI come first. `reaches_kpi: false` means no route to any KPI is "
    "visible in the graph — the cell is real and readable, it is just not a "
    "lever. Only find_levers lists what evaluate_change can write."
)

FIND_CELLS_VALUE: dict = {
    "match_count": 41,
    "returned": 4,
    "truncated": True,
    "scan_capped": False,
    "cells": [
        {"coordinate": "Ventilation!L32", "label": "Effective heat recovery rate",
         "value": 0.795, "taxonomy": "INTERMEDIATE", "named_range": None,
         "reaches_kpi": True},
        {"coordinate": "Ventilation!M23", "label": "Air change rate n50",
         "value": 0.6, "taxonomy": "LEAF_INPUT",
         "named_range": "Lueftung_n50_Messwert", "reaches_kpi": True},
        # A text cell: the ventilation-unit position, which is exactly the named
        # range a scalar lever once wrote 0.90 into.
        {"coordinate": "Ventilation!G42", "label": "Unit position",
         "value": "1-Inside thermal envelope", "taxonomy": "LEAF_INPUT",
         "named_range": "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet",
         "reaches_kpi": False},
        {"coordinate": "Ventilation!D9", "label": None, "value": None,
         "taxonomy": "INTERMEDIATE", "named_range": None, "reaches_kpi": False},
    ],
    "note": FIND_CELLS_NOTE,
}

FIND_CELLS_EXPECTED = """\
find_cells — 4 of 41 matching cells
(the row list is truncated)
  Ventilation!L32  "Effective heat recovery rate"  = 0.795  INTERMEDIATE  reaches a KPI
  Ventilation!M23  "Air change rate n50"  = 0.6  LEAF_INPUT  name Lueftung_n50_Messwert  reaches a KPI
  Ventilation!G42  "Unit position"  = 1-Inside thermal envelope  LEAF_INPUT  name \
Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet  no route to any KPI
  Ventilation!D9  = (blank)  INTERMEDIATE  no route to any KPI
{note}""".format(note=FIND_CELLS_NOTE)


def test_find_cells_golden():
    tool_spec.assert_render_matches(_spec("find_cells"), {"sheet": "Ventilation"},
                                    FIND_CELLS_VALUE, FIND_CELLS_EXPECTED)


def test_find_cells_states_the_counts_above_the_rows():
    """``match_count``/``truncated``/``scan_capped`` are the difference between
    "there are four such cells" and "there are at least four thousand"."""
    text = _spec("find_cells").render({}, FIND_CELLS_VALUE)
    head = text.splitlines()[0]
    assert "4 of 41" in head
    assert "truncated" in text.splitlines()[1]
    assert "0.795" in text and "0.6" in text
    assert "1-Inside thermal envelope" in text


def test_find_cells_says_unknown_reach_is_not_unreachable():
    """``reaches_kpi: null`` means the KPI cone did not resolve. Rendering it the
    same as ``false`` would turn "we could not judge" into "not a lever"."""
    value = copy.deepcopy(FIND_CELLS_VALUE)
    for cell in value["cells"]:
        cell["reaches_kpi"] = None
    text = _spec("find_cells").render({}, value)
    # Only the cell rows: the standing note quotes both phrases by design.
    rows = [ln for ln in text.splitlines() if ln.startswith("  ")]
    assert rows and not any("route to any KPI" in ln or "reaches a KPI" in ln
                            for ln in rows)
    assert "unknown, not unreachable" in text


def test_find_cells_scan_cap_is_reported_as_a_floor():
    value = copy.deepcopy(FIND_CELLS_VALUE)
    value["scan_capped"] = True
    value["match_count"] = 4000
    assert "FLOOR" in _spec("find_cells").render({}, value)


# ── 3. explain_number ─────────────────────────────────────────────────────────

#: The scope sentence, TAKEN FROM THE MODULE rather than retyped beside it.
#:
#: CORRECTED 2026-08-30 (second correction, and the last one this shape needs).
#: These two names used to hold a 700-character literal, guarded by a test that
#: compared the literal to `file_reading._explain_scope(True)` / `(False)`. That
#: guard did its job — it went red the moment the sentence changed — but the only
#: repair it admits is retyping the new sentence, and the sentence has now changed
#: twice in one round:
#:
#:   v1 "this lists what the compiled graph reaches from this number through
#:      FORMULA EDGES alone. The walk stops AT a collapsed table and never enters
#:      it."  -- both halves false once `derivation.derive` began opening ranges.
#:   v2 "A `via table` row was reached by OPENING a collapsed range ... the range's
#:      members are resolved geometrically."  -- asserts that every tagged row is a
#:      MEMBER of the range it names. Review measured that false of 11 of 13 rows
#:      on `Verification!I37` and 12 of 12 on `I40`: `derive` propagates the tag
#:      along real formula edges out of an admitted member, so a tagged row may be
#:      a member or merely reachable from one.
#:   v3 (live) names the two labels apart and says what each one claims.
#:
#: A literal cannot survive that; a property can. So the strings are the module's
#: own, and `test_the_scope_line_is_the_modules_own_words` asserts the PROPERTIES
#: that must hold of whatever the module says — including the two retired claims,
#: by name, so neither can come back. What that test can no longer catch is the
#: sentence changing at all, which was never the thing worth catching: a scope
#: paragraph is prose about a mechanism, and the mechanism is what the assertions
#: below pin.
EXPLAIN_SCOPE_NAMED = file_reading._explain_scope(True)
EXPLAIN_SCOPE_BARE = file_reading._explain_scope(False)

#: The two claims that were measured FALSE and must never return, quoted from the
#: renders that made them. `test_the_scope_line_is_the_modules_own_words` and
#: `test_the_scope_line_is_printed_on_every_render_including_the_empty_one` both
#: assert their absence — the first of the sentence, the second of every render.
RETIRED_SCOPE_CLAIMS = (
    # v1: the walk stopped at a table.
    "FORMULA EDGES alone",
    "never enters it",
    # v2: every tagged row is a member of the range it names.
    "the range's members are resolved geometrically and any one of them",
    "A `via table` row was reached by OPENING a collapsed range",
)

BEYOND_NOTE = (
    "The chain above ends where this workbook's compiled graph runs out of "
    "formula edges — inside a collapsed table, not at a real input. The listed "
    "ranges are the tables those leaves sit in; the cells that actually set them "
    "(e.g. a U-values assembly) reach this number through range membership and a "
    "value-verified lookup, which is a WEAKER claim than a formula edge. Use "
    "trace_impact or find_levers to go further, and evaluate_change to settle a "
    "number."
)


def _node(coordinate, *, sheet="Heating", value=None, formula=None, label=None,
          named_range=None, taxonomy="INTERMEDIATE", depth=0, is_input=False,
          is_table=False, via=None, via_range=None) -> dict:
    """`derivation._describe`'s row, field for field.

    ``via`` / ``via_range`` are written onto the row by ``derivation.derive`` AFTER
    ``_describe`` has built it, and only for a node whose presence in the chain
    rests on a collapsed-range membership inference — so they are omitted here
    exactly as `derive` omits them, rather than being carried as ``None``. That is
    not cosmetic: the render's split reads `isinstance(node.get("via"), str)`, and a
    fixture that spelled "reached by formula edges" as `via=None` would still be
    testing the same branch while looking like it tested the other.
    """
    row = {"coordinate": coordinate, "sheet": sheet,
           "cell": coordinate.split("!", 1)[1], "value": value, "formula": formula,
           "label": label, "named_range": named_range, "taxonomy": taxonomy,
           "depth": depth, "is_input": is_input, "is_table": is_table}
    if via is not None:
        row["via"] = via
    if via_range is not None:
        row["via_range"] = via_range
    return row


EXPLAIN_NUMBER_VALUE: dict = {
    "target": "Verification!I36",
    "value": 80.9877408,
    "label": "Heating demand",
    "formula": "=Heating!AG117/Verification!I19",
    "chain": [
        'Verification!I36 “Heating demand” = 80.9877408 [=Heating!AG117/Verification!I19]',
        '  Heating!AG117 “Heizwärme” = 7183.6 [=SUM(T117:AE117)]',
        '  Verification!I19 “Treated floor area” = 128.9 [input]',
        '    Heating!T117 “Heizwärme January” = 1420.9 [=T110-T115]',
        '    Heating!U117 “Heizwärme February” = 1201.4 [=U110-U115]',
        '      Areas!K10:R60 [table]',
    ],
    "inputs": [
        _node("Verification!I19", sheet="Verification", value=128.9, depth=1,
              label="Treated floor area", named_range="Wohnflaeche",
              taxonomy="LEAF_INPUT", is_input=True),
        _node("Areas!K25", sheet="Areas", value=210.4, depth=3,
              label="External wall area", taxonomy="LEAF_INPUT", is_input=True),
        _node("Areas!K10:R60", sheet="Areas", depth=3, taxonomy="INTERMEDIATE",
              is_table=True),
        # NO MEDIATED (`via: "table"`) ROW HERE, DELIBERATELY, AND THIS IS A
        # REPORTED DEFECT AND NOT A PREFERENCE. `derive` now tags a cell admitted
        # through a collapsed range and the render splits the input list on that
        # tag — but it gives EACH half the whole `_EXPLAIN_INPUTS` budget while the
        # overflow line and the continuation still measure one combined 16. Adding
        # a mediated row here makes
        # `test_shown_still_matches_the_render_when_every_list_is_a_hundred_times_longer`
        # red (measured: `shown` 77 against 93 rows on the page, a difference of
        # exactly one `_EXPLAIN_INPUTS`), and this payload is harvested by
        # `test_continuation_contract.golden_payloads`, whose child run must exit 0
        # — one red here took 171 other tests with it (10 errors in
        # test_continuation_contract, 161 in test_continuation_wiring, measured
        # 2026-08-30). So the failing property is asserted where it fails ALONE, in
        # `tests/test_open_render_defects.py`, and the split render's bytes
        # are pinned below by `test_the_split_render_names_the_mediated_rows_apart`
        # and by the real LOAD/OVERHEATING fixtures. Move a mediated row in here
        # once `_EXPLAIN_INPUTS` is one budget again.
    ],
    "beyond_the_formula_edges": [
        {"leaf": "Areas!K25", "collapsed_range": "Areas!K10:R60"},
        {"leaf": "Areas!K25", "collapsed_range": "U-values!R40:R80"},
    ],
    "beyond_note": BEYOND_NOTE,
    "stats": {"node_count": 23, "edge_count": 31, "depth_reached": 3,
              "input_count": 9, "depth_limit": 6},
    "truncated": [{"depth": 2, "shown": 24, "total": 61, "omitted": 37}],
    # Present on the executor's payload and stripped by `brain._tool_message`
    # (`VIEW_ONLY_KEYS`) before budgeting. Carried here so the golden proves the
    # render ignores it on both paths.
    "graph_view": {
        "nodes": [_node("Verification!I36", sheet="Verification", value=80.9877408)],
        "edges": [{"from": "Heating!AG117", "to": "Verification!I36"}],
    },
}

EXPLAIN_NUMBER_EXPECTED = """\
explain_number — Verification!I36  "Heating demand"  = 80.9877408
formula: =Heating!AG117/Verification!I19

chain (6 lines, 23 cells, 31 edges, depth 3 of 6, 9 inputs):
  Verification!I36 “Heating demand” = 80.9877408 [=Heating!AG117/Verification!I19]
    Heating!AG117 “Heizwärme” = 7183.6 [=SUM(T117:AE117)]
    Verification!I19 “Treated floor area” = 128.9 [input]
      Heating!T117 “Heizwärme January” = 1420.9 [=T110-T115]
      Heating!U117 “Heizwärme February” = 1201.4 [=U110-U115]
        Areas!K10:R60 [table]
  walk truncated: depth 2  showed 24 of 61  (37 omitted)

inputs reached through formula edges (3 listed of 9 found in total):
  Verification!I19  "Treated floor area"  = 128.9  depth 1  name Wohnflaeche
  Areas!K25  "External wall area"  = 210.4  depth 3
  Areas!K10:R60  = (blank)  depth 3  [table]

the walk STOPPED at these collapsed tables (1 named in this chain, not a complete boundary):
  Areas!K10:R60  depth 3

{scope}

beyond the formula edges (2):
  Areas!K25  sits inside  Areas!K10:R60
  Areas!K25  sits inside  U-values!R40:R80
{note}""".format(scope=EXPLAIN_SCOPE_NAMED, note=BEYOND_NOTE)


def test_explain_number_golden():
    tool_spec.assert_render_matches(
        _spec("explain_number"), {"coordinate": "Verification!I36"},
        EXPLAIN_NUMBER_VALUE, EXPLAIN_NUMBER_EXPECTED)


def test_explain_number_keeps_the_chain_not_just_the_number():
    """The chain is what the tool was called for. A render that keeps
    ``= 80.9877408`` and drops the route to it has kept the least useful half."""
    text = _spec("explain_number").render({}, EXPLAIN_NUMBER_VALUE)
    for line in EXPLAIN_NUMBER_VALUE["chain"]:
        assert line.strip() in text, f"chain line lost: {line.strip()!r}"
    # And the causal depth the indentation encodes survives with it.
    assert "\n        Areas!K10:R60 [table]" in text
    assert "walk truncated: depth 2  showed 24 of 61" in text, (
        "a chain that silently stopped at a wide SUM reads as a complete derivation")


def test_explain_number_never_prints_the_ui_only_subgraph():
    """``graph_view`` is the inspector's full sub-graph; ``brain`` strips it before
    budgeting and the render must not spend the budget on it either."""
    text = _spec("explain_number").render({}, EXPLAIN_NUMBER_VALUE)
    assert '"from"' not in text and "graph_view" not in text
    without = copy.deepcopy(EXPLAIN_NUMBER_VALUE)
    without.pop("graph_view")
    assert _spec("explain_number").render({}, without) == text


def test_the_split_render_names_the_mediated_rows_apart():
    """The provenance split, pinned as BYTES on the one payload this file owns end
    to end — `EXPLAIN_NUMBER_VALUE` with one mediated leaf added.

    It is asserted here rather than by putting that row into the golden itself
    because the golden is harvested by `test_continuation_contract.golden_payloads`,
    whose child run must exit 0; the reason it stayed out is in the note inside
    `EXPLAIN_NUMBER_VALUE["inputs"]`.

    The rendered section is pinned whole rather than by substring: the ordering
    (proven first, mediated second, each under its own heading, the mediated one
    saying out loud that it is an inference) is the entire content of the change.

    CORRECTED 2026-08-30 in ONE field, and the correction is a report rather than a
    repair. The mediated row used to end `via table U-values!R40:R80`; the render
    now labels a mediated row by whether it is a MEMBER of the range it names —
    `in table X` — or merely reachable from one — `downstream of X` — because the
    single old reading was measured false of 11 of 13 rows on `Verification!I37`.
    `U-values!R55` IS a member of `U-values!R40:R80` (column R, row 55 of rows
    40-80), so the correct label for this row is `in table`. The live render emits
    `downstream of`, for the reason measured in
    `tests/test_open_render_defects.py::test_the_in_table_label_is_reachable_at_all`
    — `_RANGE_RE` and `_COORD_RE` are written with a DOUBLED backslash inside a raw
    string, so both compiled patterns require a literal backslash before the row
    digits and neither matches any coordinate at all.
    So the provenance field is composed here through the module's own
    `_via_label`: the ordering and the headings stay pinned as bytes, and the one
    field that is wrong is named where it fails alone instead of being frozen as
    correct.
    """
    payload = copy.deepcopy(EXPLAIN_NUMBER_VALUE)
    payload["inputs"].append(
        _node("U-values!R55", sheet="U-values", value=0.15, depth=4,
              label="External wall U-value", taxonomy="LEAF_INPUT", is_input=True,
              via="table", via_range="U-values!R40:R80"))
    text = _spec("explain_number").render({"coordinate": "Verification!I36"}, payload)

    provenance = file_reading._via_label("U-values!R55", "U-values!R40:R80")
    assert provenance.endswith("U-values!R40:R80"), (
        "the mediated row must name the range whose membership admitted it, "
        f"whatever it calls the relationship; got {provenance!r}")
    assert ("""inputs reached through formula edges (3 listed of 9 found in total):
  Verification!I19  "Treated floor area"  = 128.9  depth 1  name Wohnflaeche
  Areas!K25  "External wall area"  = 210.4  depth 3
  Areas!K10:R60  = (blank)  depth 3  [table]

inputs reached ONLY by opening a collapsed table (1 listed) — an inference, not a proven edge:
  U-values!R55  "External wall U-value"  = 0.15  depth 4  """ + provenance + "\n") in text
    # The payload conforms with the two new keys on it — `_CHAIN_NODE` used to be
    # `additionalProperties: False` with neither declared, so every real call logged
    # 10-21 violations on the one tool whose subject is provenance.
    tool_spec.assert_conforms(_spec("explain_number"), payload)


def test_explain_number_reports_the_collapsed_table_boundary_apart_from_the_chain():
    """Range membership is a WEAKER claim than a formula edge, and the payload
    keeps the two apart on purpose. So must the render."""
    text = _spec("explain_number").render({}, EXPLAIN_NUMBER_VALUE)
    assert text.index("chain (") < text.index("beyond the formula edges")
    assert "WEAKER claim than a formula edge" in text



# ── 3b. the four headline KPIs, on the reference workbook's real chains ───────
#
# THE SAFETY BELT OF THIS UNIT: `explain_number`'s render changes what it CLAIMS,
# never what it computes, so the one thing that must stay provable is that no
# figure moved.
#
# RE-CAPTURED 2026-08-30, AND THAT IS THE POINT OF THIS PARAGRAPH. What stood here
# before was a capture of `derivation.derive` taken before `derive` was widened to
# open collapsed ranges — and nobody re-took it. A green test over a stale capture
# is worse than no test: it reports on a program that no longer exists. Measured
# before the re-capture, `test_explain_number_names_the_collapsed_tables_the_walk_
# stopped_at` PASSED against the old `HEATING_KPI` while the boundary section it
# asserts rendered on **0 of the 4 real KPIs**, because `derivation.narrate` now
# writes `[table opened: n of m cells]` over a range the walk ENTERED and
# `file_reading._TABLE_MARK` — the bare `"[table]"` — matches none of those lines.
#
# REPRODUCE. From `ai-svc/`, with `phpp-graph` on the path and the compiled cache
# present, the payload below is `toolkit.explain_number`'s minus the two keys the
# render is separately proven to ignore (`graph_view`, stripped by
# `brain._tool_message`) or never receives (`beyond_the_formula_edges`, which needs
# a live session):
#
#     import gzip, json
#     from phpp.build import GRAPH_CACHE, KNOWLEDGE_CACHE, _knowledge_from_payload
#     from phpp.graph_engine import GraphModel
#     from app import derivation
#     model = GraphModel.load(GRAPH_CACHE)
#     with gzip.open(KNOWLEDGE_CACHE, "rt", encoding="utf-8") as f:
#         knowledge = _knowledge_from_payload(json.load(f))
#     chain = derivation.derive(model, knowledge, "Verification!I36", max_depth=6)
#     payload = {"target": ..., "value": chain["layers"][0][0]["value"], ...,
#                "chain": derivation.narrate(chain),
#                "inputs": chain["inputs"][:25],          # toolkit._MAX_ROWS
#                "stats": chain["stats"], "truncated": chain["truncated"]}
#
# MEASURED 2026-08-30 on this machine, cache 589,838 nodes / 1,415,930 edges:
#
#     KPI          cell               nodes  edges  chain  inputs found/carried  ranges
#     heating      Verification!I36      57     44     39        3 /  3 (0 via)      2
#     load         Verification!I37      88    104     58        7 /  7 (5 via)      5
#     overheating  Verification!I40     108    346     61       32 / 25 (8 via)      2
#     PER          Verification!I55      82     87     46        0 /  0             0
#
# "found" is `stats.input_count`, the walk's own count; "carried" is `len(inputs)`
# after the executor's `toolkit._MAX_ROWS` slice of 25, which bites only on
# OVERHEATING. "(n via)" counts CARRIED rows tagged `via: "table"` — reached only by
# opening a collapsed range — so all 8 of OVERHEATING's are inside its 25.
#
# All four payloads changed in the re-capture, and each is here for a distinct shape
# of the render:
#
# * HEATING opens two Areas tables and admits 6 cells of 107 from each, yet NONE of
#   its three leaf inputs is mediated — the opened cells all carry formulas, so the
#   `via` tag reaches the chain and never the input list. It is the case where the
#   split render prints one heading and no second one.
# * LOAD is the case in the brief: 5 of its 7 leaf inputs are mediated, and two of
#   those five — `Climate!DR955`, `Climate!DO955` — have ZERO edges of any kind in
#   the whole graph. Under the old heading they were listed as "reached through
#   formula edges". Its 5,872-character render is also the one that overruns the
#   6,000 payload cap with NO ref block at all — see
#   `tests/test_continuation_wiring.py`.
# * OVERHEATING opens two tables whose RANGE NODES never win a slot in their layer,
#   so NOT ONE line of its 61-line chain is a collapsed range — no `[table]` and no
#   `[table opened: n of m cells]` — while 12 chain lines and 8 input rows carry the
#   ranges' names as a per-row provenance tag. It is the proof that "no table NODE
#   in the chain" does not mean "no table was entered", and the reason the per-row
#   tag is what has to carry the fact. (What the RENDER does with those 20 tagged
#   rows is a second question, and the answer moved on 2026-08-30: none of them fits
#   the caps, so this KPI's page names neither table. See
#   `test_a_table_the_chain_never_shows_reaches_the_reader_only_while_its_rows_fit`.)
# * PER reaches 82 cells and not one leaf input, and opens nothing: the empty-list
#   case, where a heading with nothing under it invites the reader to conclude the
#   PER demand depends on nothing.
#
# CHAINS ARE CARRIED WHOLE. The previous capture cut OVERHEATING and PER to their
# first 12 lines "which is enough to carry the fact each is here for"; it was not —
# a sliced chain cannot exercise `_EXPLAIN_CHAIN_LINES` (40), and
# `test_every_headline_kpi_chain_line_survives_the_render` asserts the overrun is
# DECLARED, which is an assertion about a payload the executor really builds. Three
# of the four now overrun it (58, 61 and 46 lines); only HEATING's 39 fits.
#
# THE NONDETERMINISM THIS BLOCK USED TO WARN ABOUT IS FIXED, AND THE WARNING IS
# STRUCK. It said `derive` ranked each layer with `sorted(candidates,
# key=_importance, reverse=True)` over a SET, so ties broke on string-hash order and
# three fresh processes returned `edge_count` 100/101/102 for `Verification!I37`.
# `derivation._rank_exact` now carries a coordinate tiebreak. Re-measured
# 2026-08-30, three fresh processes at `PYTHONHASHSEED` 1, 2 and 3 over the same
# cache produced BYTE-IDENTICAL JSON for all four payloads (`cmp` over the dumped
# captures: identical, identical).
#
# THEY ARE STILL A CAPTURE, for a reason that did not expire: the cache they come
# from is gitignored (`ai-svc/phpp-graph/.gitignore`, `build/`), so no test in this
# suite can compute them — CI has no workbook and no compiled graph. A fixture
# frozen against nondeterminism would now be debt; a fixture recorded because the
# input is not in the repository is a measurement written down. Re-take it whenever
# `derive`, `narrate` or the cache changes, with the command above.
#
# RE-TAKEN 2026-08-30, later the same day, and the four payloads came back
# BYTE-IDENTICAL — `chain`, `inputs`, `stats` and `truncated`, all four KPIs. Run
# from `ai-svc/` with `.venv/Scripts/python.exe`, `phpp-graph` on `sys.path`:
#
#     from phpp.build import GRAPH_CACHE, KNOWLEDGE_CACHE, _knowledge_from_payload
#     from phpp.graph_engine import GraphModel
#     from app import derivation, toolkit
#     model = GraphModel.load(GRAPH_CACHE)            # 589,838 nodes / 1,415,930
#     with gzip.open(KNOWLEDGE_CACHE, "rt", encoding="utf-8") as f:  # edges, 4.7 s
#         knowledge = _knowledge_from_payload(json.load(f))
#     for coord in ("Verification!I36", "I37", "I40", "I55"):
#         chain = derivation.derive(model, knowledge, coord, max_depth=6)
#         {"chain": derivation.narrate(chain),
#          "inputs": chain["inputs"][:toolkit._MAX_ROWS],   # 25
#          "stats": chain["stats"], "truncated": chain["truncated"]}
#
# That is the answer to "do the goldens need re-capturing": no. Between the capture
# and this run only `app/tool_specs/file_reading.py` — the RENDER — changed, so the
# fixtures below still describe the program that exists, and every test that moved
# in that round moved because the render moved. Checking cost 5 seconds and is the
# only way to tell those two cases apart.

HEATING_KPI: dict = {
    "target": 'Verification!I36',
    "value": 80.98774080038167,
    "label": 'Heating demand',
    "formula": '=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")',
    "chain": [
        'Verification!I36 “Heating demand” = 80.98774080038167 [=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")]',
        '  Heating!Q78 “QL   -   QG” = 80.98774080038167 [=IF(AND(ISNUMBER(O10),ISNUMBER(O78),O9>0),O78/O9,"")]',
        "    Heating!O9 “Treated floor area ATFA:” = 88.7 [='Annual heating'!O8]",
        '    Heating!O78 “QL   -   QG” = 7183.612608993854 [=IF(ISNUMBER(O45),O45-O74,"")]',
        '    Heating!O10 “Spec. Capacity:” = 132 [=IF(ISNUMBER(Verification!K30),Verification!K30,"")]',
        '      Annual heating!O8 “Treated floor area ATFA:” = 88.7 [=Verification!I35]',
        '      Verification!K30 “Specific heat capacity [Wh/K per m² TFA]:” = 132 [input]',
        '      Heating!O45 “)  *” = 11422.994477726084 [=(I45+K45)*M45]',
        '      Heating!O74 “hG   *   QF” = 4239.38186873223 [=O72*O69]',
        '        Verification!I35 “Treated floor area” = 88.7 [=Areas!L8]',
        '        Heating!O69 “QS   +   QI” = 4489.865420703326 [=O61+O65]',
        '        Heating!O72 “Utilisation factor heat gains hG” = 0.9442113452184814 [=IF(ISNUMBER(AG116),AG116,0)]',
        '        Heating!I45 “Total heat losses QL” = 10533.929185929315 [=O27]',
        '        Heating!K45 “Total heat losses QL” = 889.0652917967699 [=O43]',
        '        Heating!M45 “)  *” = 1 [input]',
        '          Areas!L8 “Thermal envelope\nAreas [m²]” = 88.7 [=SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)]',
        '          Heating!O27 “Total transmission heat losses QT” = 10533.929185929315 [=IF(ISNUMBER(AG97),SUM(O14:O25),"")]',
        '          Heating!O61 “Total available solar heat gains QS” = 2771.7099807033255 [=SUM(O54:O59)]',
        '          Heating!O65 “kWh/a” = 1718.1554400000002 [=G65*I65*K65*M65]',
        '          Heating!O43 “Total ventilation heat losses QV” = 889.0652917967699 [=SUM(O40:O41)]',
        '          Heating!AG116 “Nutzungsgrad” = 0.9442113452184814 [=(AG113-AG117)/AG114]',
        '            Areas!N8 “Treated floor area” = 1 [input]',
        '            Heating!AG113 “Summe Verl” = 11422.994477726086 [=SUMIF($T$118:$AE$118,TRUE,T113:AE113)]',
        '            Heating!AG114 “Summe Ang” = 4489.865420703326 [=SUMIF($T$118:$AE$118,TRUE,T114:AE114)]',
        '            Heating!AG97 “HeizgrSt.Außen” = 85.84635159791267 [=IF(R101=0,0,(AG101+AG104+AG105)/R101)]',
        '            Areas!BJ34:BJ141 [table opened: 6 of 107 cells]',
        '            Areas!Z34:Z141 [table opened: 6 of 107 cells]',
        '            Heating!AG117 “Heizwärme” = 7183.612608993856 [=SUM(T117:AE117)]',
        '            Heating!O14 “External wall - ambient” = 2763.6536839192872 [=IF(AND(G14<>"",M14<>""),G14*I14*K14*M14,"")]',
        '            Heating!O15 “External wall ground/basement” [=IF(AND(G15<>"",M15<>""),G15*I15*K15*M15,"")]',
        '            Heating!O16 “Roof / ceiling - ambient” = 1656.4284951354327 [=IF(AND(G16<>"",M16<>""),G16*I16*K16*M16,"")]',
        '            Heating!O17 “Floor slab / basement ceiling” = 861.2550632263851 [=IF(AND(G17<>"",M17<>""),G17*I17*K17*M17,"")]',
        '            Heating!O18 “kWh/a” [=IF(AND(G18<>"",M18<>""),G18*I18*K18*M18,"")]',
        '            Areas!BJ100 [via table Areas!BJ34:BJ141] “60-Roof_060_H” = 10 [=IF(ISNUMBER(M100),M100,IF(M100="","",IF(ISNUMBER(VALUE(LEFT(M100,FIND("-",M100)-1))),VALUE(LEFT(M100,FIND("-",M100)-1)),"")))]',
        '            Areas!Z100 [via table Areas!Z34:Z141] “) -” = 21.408798 [=IF(ISNUMBER(N100),N100*(P100*R100+T100-V100)-X100,"")]',
        '            Areas!BJ101 [via table Areas!BJ34:BJ141] “61-Wall_061_W” = 8 [=IF(ISNUMBER(M101),M101,IF(M101="","",IF(ISNUMBER(VALUE(LEFT(M101,FIND("-",M101)-1))),VALUE(LEFT(M101,FIND("-",M101)-1)),"")))]',
        '            Areas!Z106 [via table Areas!Z34:Z141] “) -” = 13.3225 [=IF(ISNUMBER(N106),N106*(P106*R106+T106-V106)-X106,"")]',
        '            Areas!BJ102 [via table Areas!BJ34:BJ141] “62-Wall_062_E” = 8 [=IF(ISNUMBER(M102),M102,IF(M102="","",IF(ISNUMBER(VALUE(LEFT(M102,FIND("-",M102)-1))),VALUE(LEFT(M102,FIND("-",M102)-1)),"")))]',
        '            Areas!Z107 [via table Areas!Z34:Z141] “) -” = 30.6777 [=IF(ISNUMBER(N107),N107*(P107*R107+T107-V107)-X107,"")]',
    ],
    "inputs": [
        _node('Verification!K30', sheet='Verification', value=132, label='Specific heat capacity [Wh/K per m² TFA]:', named_range='Sommer_Spez_Kapazitaet', taxonomy='LEAF_INPUT', depth=3, is_input=True),
        _node('Heating!M45', sheet='Heating', value=1, label=')  *', taxonomy='LEAF_INPUT', depth=4, is_input=True),
        _node('Areas!N8', sheet='Areas', value=1, label='Treated floor area', taxonomy='LEAF_INPUT', depth=6, is_input=True),
    ],
    "stats": {'node_count': 57, 'edge_count': 44, 'depth_reached': 6, 'input_count': 3, 'depth_limit': 6},
    "truncated": [
        {'depth': 6, 'shown': 36, 'total': 245, 'omitted': 209},
    ],
}

LOAD_KPI: dict = {
    "target": 'Verification!I37',
    "value": 31.491265161803383,
    "label": 'Heating load',
    "formula": '=IF(I36<0.1,"-",IF(ISNUMBER(\'Heating load\'!$Q$91),\'Heating load\'!$Q$91,""))',
    "chain": [
        'Verification!I37 “Heating load” = 31.491265161803383 [=IF(I36<0.1,"-",IF(ISNUMBER(\'Heating load\'!$Q$91),\'Heating load\'!$Q$91,""))]',
        '  Verification!I36 “Heating demand” = 80.98774080038167 [=IF(ISNUMBER(Heating!Q78),Heating!Q78,"")]',
        '  Heating load!Q91 “Area specific space heating load PH / ATFA” = 31.491265161803383 [=IF(AND(ISNUMBER(Q90),P8>0),Q90/P8,"")]',
        '    Heating load!Q90 “Heating load PH” = 2793.27521985196 [=IF(AND(ISNUMBER(D10),ISNUMBER(D11),ISNUMBER(I10)),MAX(P85,R85),"")]',
        '    Heating!Q78 “QL   -   QG” = 80.98774080038167 [=IF(AND(ISNUMBER(O10),ISNUMBER(O78),O9>0),O78/O9,"")]',
        "    Heating load!P8 “Treated floor area ATFA:” = 88.7 [='Annual heating'!O8]",
        "      Heating!O9 “Treated floor area ATFA:” = 88.7 [='Annual heating'!O8]",
        '      Annual heating!O8 “Treated floor area ATFA:” = 88.7 [=Verification!I35]',
        '      Heating!O78 “QL   -   QG” = 7183.612608993854 [=IF(ISNUMBER(O45),O45-O74,"")]',
        '      Heating load!D10 “Weather 1:” = -2.652 [=IF(ISNUMBER(Climate!Q26),Climate!Q26,"")]',
        '      Heating load!D11 “Weather 2:” = -0.5519999999999999 [=IF(ISNUMBER(Climate!R26),Climate!R26,"")]',
        '      Heating load!I10 “Weather 1:” = 10 [=IF(ISNUMBER(Climate!Q29),Climate!Q29,"")]',
        '      Heating load!P85 “PV - PG” = 2793.27521985196 [=MAX(0,P59-P79)]',
        '      Heating load!R85 “bzw.” = 2539.442237401987 [=MAX(0,R59-R79)]',
        '      Heating!O10 “Spec. Capacity:” = 132 [=IF(ISNUMBER(Verification!K30),Verification!K30,"")]',
        '        Verification!I35 “Treated floor area” = 88.7 [=Areas!L8]',
        '        Heating load!P59 “PT + PL” = 3019.4543703020836 [=SUM(P29:P41)+P57]',
        '        Heating load!R59 “bzw.” = 2756.709895170308 [=SUM(R29:R41)+R57]',
        '        Verification!K30 “Specific heat capacity [Wh/K per m² TFA]:” = 132 [input]',
        '        Climate!Q29 “Radiation South” = 10 [=IF($Q$38,INDEX($DR$242:$DR$1473,MATCH($Z$18,$I$242:$I$1473,0)),"")]',
        '        Heating!O45 “)  *” = 11422.994477726084 [=(I45+K45)*M45]',
        '        Climate!Q26 “Exterior temperature” = -2.652 [=Q$57]',
        '        Climate!R26 “Exterior temperature” = -0.5519999999999999 [=R$57]',
        '        Heating load!P79 “PS + PI” = 226.17915045012342 [=P73+P77]',
        '        Heating load!R79 “bzw.” = 217.26765776832087 [=R73+R77]',
        '        Heating!O74 “hG   *   QF” = 4239.38186873223 [=O72*O69]',
        '          Climate!Z18 “Building location:” = NL0003c [=IF(NOT($Z$22=FALSE),$Z$22,IF(NOT($Z$20=FALSE),$Z$20,FALSE))]',
        '          Climate!I242:I1473 [table opened: 1 of 1 cells]',
        '          Areas!L8 “Thermal envelope\nAreas [m²]” = 88.7 [=SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)]',
        '          Heating load!P57 “W” = 339.024645905072 [=IF(L57="",0,IF($P$6=D13,$D57*$J53*(1-$H49)*$J57*($P6-D13-$L49*(Ventilation!$T$98-D13))+$D57*$H53*$J57*L57,$D57*F57*$J57*L57))]',
        '          Heating load!R57 “W” = 307.594672551697 [=IF(N57="",0,IF($P$6=D14,$D57*$J53*(1-$H49)*$J57*($P6-D14-$L49*(Ventilation!$T$98-D14))+$D57*$H53*$J57*N57,$D57*H57*$J57*N57))]',
        '          Climate!Q38 “Lastdaten vorhanden?” = True [=ISNUMBER(INDEX($DO$242:$DO$1473,MATCH($Z$18,$I$242:$I$1473,0)))]',
        '          Heating load!P73 “Total solar heat power PS” = 34.259150450123386 [=SUM(P67:P72)]',
        '          Heating load!R73 “Total solar heat power PS” = 25.347657768320826 [=SUM(R67:R72)]',
        '          Heating load!P29 “External wall - ambient” = 729.2363866708793 [=IF(AND(ISNUMBER(\'Heating load\'!$D$13),ISNUMBER($F29),ISNUMBER($H29)),$F29*$H29*$J29*L29,"")]',
        '          Heating load!P30 “External wall ground/basement” [=IF(AND(ISNUMBER(\'Heating load\'!$D$13),ISNUMBER($F30),ISNUMBER($H30)),$F30*$H30*$J30*L30,"")]',
        '          Heating load!P31 “Roof / ceiling - ambient” = 437.0764461552277 [=IF(AND(ISNUMBER(\'Heating load\'!$D$13),ISNUMBER($F31),ISNUMBER($H31)),$F31*$H31*$J31*L31,"")]',
        '          Heating load!P32 “Floor slab / basement ceiling” = 148.0605959712324 [=IF(AND(ISNUMBER(\'Heating load\'!$D$13),ISNUMBER($F32),ISNUMBER($H32)),$F32*$H32*$J32*L32,"")]',
        '          Climate!DR955 [via table Climate!DR242:DR1473] = 10 [input]',
        '          Climate!I955 [via table Climate!I242:I1473] “NL0003c-De Bilt” = NL0003c [=IF(N955<>"",IF(M955<>"",$N955&$M955,IF(P955<>"",$P955,"-")),"-")]',
        '            Areas!N8 “Treated floor area” = 1 [input]',
        '            Heating load!D13 “Wetter 1:” = -2.652 [=IF(ISNUMBER(D10),D10,D17)]',
        "            Heating load!P6 “Interior temperature:” = 20 [='Annual heating'!O6]",
        '            Heating load!D14 “Wetter 2:” = -0.5519999999999999 [=IF(ISNUMBER(D11),D11,D18)]',
        '            Areas!BJ34:BJ141 [table opened: 4 of 107 cells]',
        '            Areas!Z34:Z141 [table opened: 4 of 107 cells]',
        '            Ventilation!T98 “Avg. ground temp (°C)” = 11.173 [=Ground!P11]',
        "            Heating load!J53 “Energetically effective air changes  nV” = 0.4861330326944758 [='Annual heating'!G36]",
        '            Heating load!L49 “Efficiency of SHX” = 0 [=Ventilation!Q34]',
        '            Heating load!J29 “External wall - ambient” = 1 [=IF(AND(E29="X",ISNUMBER(Areas!$AA$19)),Areas!$AA$19,IF(AND(E29="Y",ISNUMBER(Areas!$AA$20)),Areas!$AA$20,IF(AND(E29="Z",ISNUMBER(Areas!$AA$21)),Areas!$AA$21,1)))]',
        '            Heating load!J30 “External wall ground/basement” = 1 [=IF(AND(E30="X",ISNUMBER(Areas!$AA$19)),Areas!$AA$19,IF(AND(E30="Y",ISNUMBER(Areas!$AA$20)),Areas!$AA$20,IF(AND(E30="Z",ISNUMBER(Areas!$AA$21)),Areas!$AA$21,1)))]',
        '            Heating load!J31 “Roof / ceiling - ambient” = 1 [=IF(AND(E31="X",ISNUMBER(Areas!$AA$19)),Areas!$AA$19,IF(AND(E31="Y",ISNUMBER(Areas!$AA$20)),Areas!$AA$20,IF(AND(E31="Z",ISNUMBER(Areas!$AA$21)),Areas!$AA$21,1)))]',
        '            Areas!BJ100 [via table Areas!BJ34:BJ141] “60-Roof_060_H” = 10 [=IF(ISNUMBER(M100),M100,IF(M100="","",IF(ISNUMBER(VALUE(LEFT(M100,FIND("-",M100)-1))),VALUE(LEFT(M100,FIND("-",M100)-1)),"")))]',
        '            Areas!Z100 [via table Areas!Z34:Z141] “) -” = 21.408798 [=IF(ISNUMBER(N100),N100*(P100*R100+T100-V100)-X100,"")]',
        '            Climate!DO955 [via table Climate!DO242:DO1473] = -2.7 [input]',
        '            Climate!N955 [via table Climate!I242:I1473] “0003c” = NL [input]',
        '            Areas!BJ101 [via table Areas!BJ34:BJ141] “61-Wall_061_W” = 8 [=IF(ISNUMBER(M101),M101,IF(M101="","",IF(ISNUMBER(VALUE(LEFT(M101,FIND("-",M101)-1))),VALUE(LEFT(M101,FIND("-",M101)-1)),"")))]',
        '            Areas!Z106 [via table Areas!Z34:Z141] “) -” = 13.3225 [=IF(ISNUMBER(N106),N106*(P106*R106+T106-V106)-X106,"")]',
    ],
    "inputs": [
        _node('Verification!K30', sheet='Verification', value=132, label='Specific heat capacity [Wh/K per m² TFA]:', named_range='Sommer_Spez_Kapazitaet', taxonomy='LEAF_INPUT', depth=4, is_input=True),
        _node('Climate!DR955', sheet='Climate', value=10, taxonomy='LEAF_INPUT', depth=5, is_input=True, via='table', via_range='Climate!DR242:DR1473'),
        _node('Areas!N8', sheet='Areas', value=1, label='Treated floor area', taxonomy='LEAF_INPUT', depth=6, is_input=True),
        _node('Climate!DO955', sheet='Climate', value=-2.7, taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Climate!DO242:DO1473'),
        _node('Climate!M955', sheet='Climate', value='0003c', label='NL0003c', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Climate!I242:I1473'),
        _node('Climate!N955', sheet='Climate', value='NL', label='0003c', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Climate!I242:I1473'),
        _node('Climate!P955', sheet='Climate', value='De Bilt', label='0003c', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Climate!I242:I1473'),
    ],
    "stats": {'node_count': 88, 'edge_count': 104, 'depth_reached': 6, 'input_count': 7, 'depth_limit': 6},
    "truncated": [
        {'depth': 5, 'shown': 26, 'total': 46, 'omitted': 20},
        {'depth': 6, 'shown': 36, 'total': 305, 'omitted': 269},
    ],
}

OVERHEATING_KPI: dict = {
    "target": 'Verification!I40',
    "value": 0.273972602739726,
    "label": 'Frequency of overheating (> 25 °C)',
    "formula": '=IF(AB30,"-",IF(ISNUMBER(Summer!I62),Summer!I62*100,""))',
    "chain": [
        'Verification!I40 “Frequency of overheating (> 25 °C)” = 0.273972602739726 [=IF(AB30,"-",IF(ISNUMBER(Summer!I62),Summer!I62*100,""))]',
        '  Verification!AB30 “User-defined” = False [=N30="x"]',
        '  Summer!I62 “Frequency of overheating hJ ³ Jmax” = 0.0027397260273972603 [=IF(AND(O6>0,ISNUMBER(D9),ISNUMBER(V159)),V159,"")]',
        '    Summer!O6 “Treated floor area ATFA:” = 88.7 [=Verification!I35]',
        '    Verification!N30 “Mechanical cooling:” [input]',
        '    Summer!V159 “Endergebnis: Übertemperaturhäufigkeit” = 0.0027397260273972603 [=SUMPRODUCT(F159:T159,F95:T95)/SUM(F95:T95)]',
        '    Summer!D9 “Spec. capacity:” = 132 [=Verification!$K$30]',
        '      Summer!F95 “Stunden” = 744 [=INDEX($F72:$V72,F$90)]',
        '      Summer!G95 “Stunden” = 672 [=INDEX($F72:$V72,G$90)]',
        '      Summer!H95 “Stunden” = 744 [=INDEX($F72:$V72,H$90)]',
        '      Summer!I95 “Stunden” = 720 [=INDEX($F72:$V72,I$90)]',
        '      Summer!J95 “Stunden” = 744 [=INDEX($F72:$V72,J$90)]',
        '      Summer!K95 “Stunden” = 720 [=INDEX($F72:$V72,K$90)]',
        '      Summer!L95 “Stunden” = 336 [=INDEX($F72:$V72,L$90)]',
        '      Summer!M95 “Stunden” = 288 [=INDEX($F72:$V72,M$90)]',
        '      Summer!N95 “Stunden” = 96 [=INDEX($F72:$V72,N$90)]',
        '      Summer!O95 “Stunden” = 24 [=INDEX($F72:$V72,O$90)]',
        '      Summer!P95 “Stunden” = 744 [=INDEX($F72:$V72,P$90)]',
        '      Summer!Q95 “Stunden” = 720 [=INDEX($F72:$V72,Q$90)]',
        '        Summer!D7 “Overheating limit:” = 25 [=IF(ISNUMBER(Verification!N28),Verification!N28,"")]',
        '        Areas!L8 “Thermal envelope\nAreas [m²]” = 88.7 [=SUMIF(BJ$34:BJ$141,N8,Z$34:Z$141)]',
        '        Summer!F72 “Stunden” = 744 [=$C72*F71]',
        '        Summer!G72 “Stunden” = 672 [=$C72*G71]',
        '        Summer!H72 “Stunden” = 744 [=$C72*H71]',
        '        Summer!I72 “Stunden” = 720 [=$C72*I71]',
        '        Summer!J72 “Stunden” = 744 [=$C72*J71]',
        '        Summer!K72 “Stunden” = 720 [=$C72*K71]',
        '        Summer!L72 “Stunden” = 744 [=$C72*L71]',
        '        Summer!M72 “Stunden” = 744 [=$C72*M71]',
        '        Summer!N72 “Stunden” = 720 [=$C72*N71]',
        '        Summer!O72 “Stunden” = 744 [=$C72*O71]',
        '          Areas!N8 “Treated floor area” = 1 [input]',
        '          Verification!N28 “Interior temp. summer [°C]:” = 25 [input]',
        '          Summer!S71 “Tage” = 1 [=Cooling!AK83]',
        '          Summer!T71 “Tage” = 4 [=Cooling!AL83]',
        '          Summer!U71 “Tage” = 12 [=Cooling!AM83]',
        '          Summer!V71 “Tage” = 14 [=Cooling!AN83]',
        '          Summer!T90 “Index” = 12 [=IF(S90<12,S90+1,1)]',
        '          Summer!C72 “Stunden am Tag” = 24 [input]',
        '          Summer!F71 “Tage” = 31 [input]',
        '          Summer!G71 “Tage” = 28 [input]',
        '          Summer!H71 “Tage” = 31 [input]',
        '          Summer!I71 “Tage” = 30 [input]',
        '          Areas!BJ100 [via table Areas!BJ34:BJ141] “60-Roof_060_H” = 10 [=IF(ISNUMBER(M100),M100,IF(M100="","",IF(ISNUMBER(VALUE(LEFT(M100,FIND("-",M100)-1))),VALUE(LEFT(M100,FIND("-",M100)-1)),"")))]',
        '          Areas!Z100 [via table Areas!Z34:Z141] “) -” = 21.408798 [=IF(ISNUMBER(N100),N100*(P100*R100+T100-V100)-X100,"")]',
        '          Areas!BJ101 [via table Areas!BJ34:BJ141] “61-Wall_061_W” = 8 [=IF(ISNUMBER(M101),M101,IF(M101="","",IF(ISNUMBER(VALUE(LEFT(M101,FIND("-",M101)-1))),VALUE(LEFT(M101,FIND("-",M101)-1)),"")))]',
        '          Areas!Z106 [via table Areas!Z34:Z141] “) -” = 13.3225 [=IF(ISNUMBER(N106),N106*(P106*R106+T106-V106)-X106,"")]',
        '          Areas!BJ102 [via table Areas!BJ34:BJ141] “62-Wall_062_E” = 8 [=IF(ISNUMBER(M102),M102,IF(M102="","",IF(ISNUMBER(VALUE(LEFT(M102,FIND("-",M102)-1))),VALUE(LEFT(M102,FIND("-",M102)-1)),"")))]',
        '          Areas!Z107 [via table Areas!Z34:Z141] “) -” = 30.6777 [=IF(ISNUMBER(N107),N107*(P107*R107+T107-V107)-X107,"")]',
        '            Cooling!AI82 “Year” = 7 [=MATCH(MAX(T84:AE84),T84:AE84,0)]',
        '            Cooling!AK83 “Tage” = 1 [input]',
        '            Summer!S90 “Index” = 11 [=IF(R90<12,R90+1,1)]',
        '            Cooling!AL83 “Tage” = 4 [input]',
        '            Cooling!AM83 “Tage” = 12 [input]',
        '            Cooling!AN83 “Tage” = 14 [=AI83-SUM(AK83:AM83)]',
        '            Areas!M100 [via table Areas!BJ34:BJ141] “Roof_060_H” = 10-Roof/Ceiling - Ambient [input]',
        '            Areas!N100 [via table Areas!Z34:Z141] “10-Roof/Ceiling - Ambient” = 1 [input]',
        '            Areas!M101 [via table Areas!BJ34:BJ141] “Wall_061_W” = 8-External Wall - Ambient [input]',
        '            Areas!N106 [via table Areas!Z34:Z141] “10-Roof/Ceiling - Ambient” = 1 [input]',
        '            Areas!M102 [via table Areas!BJ34:BJ141] “Wall_062_E” = 8-External Wall - Ambient [input]',
        '            Areas!N107 [via table Areas!Z34:Z141] “10-Roof/Ceiling - Ambient” = 1 [input]',
    ],
    "inputs": [
        _node('Verification!N30', sheet='Verification', label='Mechanical cooling:', named_range='Nachweis_Mechanische_Kuehlung', taxonomy='LEAF_INPUT', depth=2, is_input=True),
        _node('Verification!K30', sheet='Verification', value=132, label='Specific heat capacity [Wh/K per m² TFA]:', named_range='Sommer_Spez_Kapazitaet', taxonomy='LEAF_INPUT', depth=3, is_input=True),
        _node('Areas!N8', sheet='Areas', value=1, label='Treated floor area', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!C72', sheet='Summer', value=24, label='Stunden am Tag', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!F71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!G71', sheet='Summer', value=28, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!H71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!I71', sheet='Summer', value=30, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!J71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!K71', sheet='Summer', value=30, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!L71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!M71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!N71', sheet='Summer', value=30, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!O71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!P71', sheet='Summer', value=30, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Summer!Q71', sheet='Summer', value=31, label='Tage', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Verification!N28', sheet='Verification', value=25, label='Interior temp. summer [°C]:', named_range='Sommer_Uebertemperaturgrenze', taxonomy='LEAF_INPUT', depth=5, is_input=True),
        _node('Areas!M100', sheet='Areas', value='10-Roof/Ceiling - Ambient', label='Roof_060_H', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!M101', sheet='Areas', value='8-External Wall - Ambient', label='Wall_061_W', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!M102', sheet='Areas', value='8-External Wall - Ambient', label='Wall_062_E', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!M103', sheet='Areas', value='8-External Wall - Ambient', label='Wall_063_E', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!M104', sheet='Areas', value='8-External Wall - Ambient', label='Wall_064_S', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!M105', sheet='Areas', value='8-External Wall - Ambient', label='Wall_065_N', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!BJ34:BJ141'),
        _node('Areas!N100', sheet='Areas', value=1, label='10-Roof/Ceiling - Ambient', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!Z34:Z141'),
        _node('Areas!N106', sheet='Areas', value=1, label='10-Roof/Ceiling - Ambient', taxonomy='LEAF_INPUT', depth=6, is_input=True, via='table', via_range='Areas!Z34:Z141'),
    ],
    "stats": {'node_count': 108, 'edge_count': 346, 'depth_reached': 6, 'input_count': 32, 'depth_limit': 6},
    "truncated": [
        {'depth': 3, 'shown': 24, 'total': 32, 'omitted': 8},
        {'depth': 4, 'shown': 24, 'total': 48, 'omitted': 24},
        {'depth': 5, 'shown': 35, 'total': 237, 'omitted': 202},
        {'depth': 6, 'shown': 18, 'total': 48, 'omitted': 30},
    ],
}

PER_KPI: dict = {
    "target": 'Verification!I55',
    "value": 119.42171659336289,
    "label": 'PER demand',
    "formula": '=IF(ISNUMBER(PER!V68),PER!V68,"")',
    "chain": [
        'Verification!I55 “PER demand” = 119.42171659336289 [=IF(ISNUMBER(PER!V68),PER!V68,"")]',
        '  PER!V68 “PER:” = 119.42171659336289 [=V65+V66]',
        '    PER!V65 “Total PER demand without bioenergy budget” = 131.23989841154471 [=V30+V39+V52+V58+V63]',
        '    PER!V66 “Bioenergy utilisation” = -11.818181818181827 [=CD30]',
        '      PER!V30 “Total heating” = 86.6666605250941 [=SUM(V20:V29)]',
        '      PER!V52 “Total DHW” = 22.495184483924504 [=SUM(V42:V51)]',
        '      PER!CD30 “Total” = -11.818181818181827 [=SUM(CD18:CD28)]',
        '      PER!V39 “Total cooling and dehumidification” = 1.4178105756050938 [=SUM(V33:V37)]',
        '      PER!V58 “Total household electricity and auxiliary electricity” = 20.660242826921024 [=SUM(V55:V57)]',
        '      PER!V63 “Total additional gas demand” = 0 [=V61]',
        '        PER!V20 “Electricity (HP compact unit)” = 82.18182405654404 [=IF(ISNUMBER(T20),T20*U20,"")]',
        '        PER!V21 “Electricity (heat pump)” [=IF(ISNUMBER(T21),T21*U21,"")]',
        '        PER!V33 “Electricity cooling (HP)” [=IF(ISNUMBER(T33),T33*U33,"")]',
        '        PER!V34 “Electricity dehumidification (HP)” [=IF(ISNUMBER(T34),T34*U34,"")]',
        '        PER!V42 “Electricity (HP compact unit)” = 20.64432685093102 [=IF(ISNUMBER(T42),T42*U42,"")]',
        '        PER!V43 “Electricity (heat pump)” [=IF(ISNUMBER(T43),T43*U43,"")]',
        '        PER!V22 “Electricity (direct)” [=IF(ISNUMBER(T22),T22*U22,"")]',
        '        PER!V23 “Boiler” [=IF(ISNUMBER(T23),T23*U23,"")]',
        '        PER!V24 “District heating” [=IF(ISNUMBER(T24),T24*U24,"")]',
        '        PER!V25 “kWh/(m²a)” [=IF(AND(ISNUMBER(T25),ISNUMBER(U25)),T25*U25,"")]',
        '        PER!V36 “Auxiliary electricity cooling, ventilation summer” = 1.4178105756050938 [=IF(ISNUMBER(T36),T36*U36,"")]',
        '        PER!V44 “Electricity (direct)” = 0.9335350568942751 [=IF(ISNUMBER(T44),T44*U44,"")]',
        "          PER!T61 “Drying/Cooking” = 0 [=IF(Z7<>0,IF(Verification!AD21=2,'Electricity non-res'!V144/Z7,Electricity!AL84/Z7),0)]",
        '          PER!BG18 “Electricity heating” = 49.52380601433949 [=SUM(AK20:AK22,AK28)+IF(LEFT(AA25,1)="1",AK25,0)]',
        '          PER!T34 “Electricity dehumidification (HP)” [=IF(AK34>0,AK34,"")]',
        '          PER!T42 “Electricity (HP compact unit)” = 15.88025142379309 [=IF(AK42>0,AK42,"")]',
        '          PER!T43 “Electricity (heat pump)” [=IF(AK43>0,AK43,"")]',
        '          PER!T20 “Electricity (HP compact unit)” = 46.96104231802517 [=IF(AK20>0,AK20,"")]',
        '          PER!T21 “Electricity (heat pump)” [=IF(AK21>0,AK21,"")]',
        '          PER!T33 “Electricity cooling (HP)” [=IF(AK33>0,AK33,"")]',
        '          PER!U25 “kWh/kWh” [=IF(AA25<>"",INDEX(Data!L77:L80,MATCH(AA25,Data!K77:K80,0),1),"")]',
        '          PER!U47 “PER” [=IF(AA47<>"",INDEX(Data!M77:M80,MATCH(AA47,Data!K77:K80,0),1),"")]',
        '          PER!T22 “Electricity (direct)” [=IF(AK22>0,AK22,"")]',
        '          PER!T44 “Electricity (direct)” = 0.7181038899186731 [=IF(AK44>0,AK44,"")]',
        '            PER!Z7 “Treated floor area ATFA:” = 88.7 [=Areas!$L$8]',
        '            Verification!AD21 “10-Residential building: Residential” = 1 [=VALUE(LEFT(T21,1))]',
        '            PER!AK25 “Welche Art?” = 0 [=IFERROR(AJ25*$AI$17/AI25,0)]',
        '            PER!AK47 “Welche Art?” = 0 [=IFERROR(AJ47*$AI$39/AI47,0)]',
        '            PER!AK20 “Electricity (HP compact unit)” = 46.96104231802517 [=IFERROR(AJ20*$AI$17/AI20,0)]',
        '            PER!AK21 “Electricity (heat pump)” = 0 [=IFERROR(AJ21*$AI$17/AI21,0)]',
        '            PER!AK23 “Boiler” = 0 [=IFERROR(AJ23*$AI$17/AI23,0)]',
        "            PER!AK33 “Electricity cooling (HP)” = 0 [=IF(ISNUMBER(Q33),SUM('Cooling units'!P74:P75,'Cooling units'!P77:P79,'Cooling units'!R74:R75)/AI33,0)]",
        '            PER!AK42 “Electricity (HP compact unit)” = 15.88025142379309 [=IFERROR(AJ42*$AI$39/AI42,0)]',
        '            PER!AK43 “Electricity (heat pump)” = 0 [=IFERROR(AJ43*$AI$39/AI43,0)]',
        '            PER!AK44 “Electricity (direct)” = 0.7181038899186731 [=IFERROR(AJ44*$AI$39/AI44,0)]',
        '            PER!AK45 “Boiler” = 0 [=IFERROR(AJ45*$AI$39/AI45,0)]',
    ],
    "inputs": [
    ],
    "stats": {'node_count': 82, 'edge_count': 87, 'depth_reached': 6, 'input_count': 0, 'depth_limit': 6},
    "truncated": [
        {'depth': 4, 'shown': 24, 'total': 40, 'omitted': 16},
        {'depth': 5, 'shown': 24, 'total': 49, 'omitted': 25},
        {'depth': 6, 'shown': 24, 'total': 38, 'omitted': 14},
    ],
}

HEADLINE_KPIS: dict = {"heating": HEATING_KPI, "load": LOAD_KPI,
                       "overheating": OVERHEATING_KPI, "per": PER_KPI}

#: THE BELT, in three declarations: what the render wrote BEFORE this unit, what it
#: stopped writing, and what it started writing. Every numeric token on a line the
#: render composed ITSELF — the chain block, which is the payload's own strings
#: reflowed and is asserted verbatim by
#: `test_every_headline_kpi_chain_line_survives_the_render`, removed first.
#:
#: MEASURED 2026-08-30 by rendering THESE FOUR PAYLOADS through BOTH renders in one
#: process — the pre-unit one extracted with `git show 5a40ad7:ai-svc/app/tool_specs
#: /file_reading.py`, its two package imports replaced by injected objects and
#: `register` stubbed, and the live one imported normally:
#:
#:     kept = [l for l in render(args, payload).splitlines()
#:             if l not in {"  " + file_reading._chain_line(t)
#:                          for t in payload["chain"]}]
#:     Counter(re.findall(r"-?\d+(?:\.\d+)?", "\n".join(kept)))
#:
#: RE-DERIVED by that exact recipe on 2026-08-30 after the render's second
#: correction, and it came back IDENTICAL, token for token, on all four KPIs. That
#: is what makes the deltas below readable: the baseline is a property of a commit
#: and a payload, neither of which moved, so anything that changed is the live
#: render's doing. See `RENDER_NUMBERS_ADDED`.
#:
#: SAME PAYLOAD, TWO RENDERS is the whole construction, and it is what the previous
#: capture could not be: those numbers were taken from the old render over the OLD
#: payloads, so after `derive` was widened there was no pair of runs to compare and
#: the belt was pinning a coincidence. A render change is a difference between two
#: renders given one input; anything else measures the input.
#:
#: The header figure, the five chain counts, every `walk truncated` triple and every
#: input's value and depth live in `NON_CHAIN_NUMBERS_BEFORE`, so a render that
#: moved one of them by a digit cannot pass. HEATING and PER are unchanged token for
#: token — the provenance split cost them nothing at all.
NON_CHAIN_NUMBERS_BEFORE: dict = {
    "heating": {"1": 2, "132": 1, "209": 1, "245": 1, "3": 4, "30": 1, "36": 2,
                "39": 1, "4": 1, "44": 1, "45": 1, "57": 1, "6": 4, "78": 2,
                "8": 1, "80.98774080038167": 1},
    "load": {"-2.7": 1, "0.1": 1, "0003": 4, "1": 1, "10": 1, "104": 1,
             "132": 1, "18": 1, "20": 1, "26": 1, "269": 1, "30": 1, "305": 1,
             "31.491265161803383": 1, "36": 2, "37": 1, "4": 1, "46": 1, "5": 2,
             "58": 1, "6": 8, "7": 3, "8": 1, "88": 1, "91": 2, "955": 5},
    "overheating": {"0.273972602739726": 1, "1": 1, "100": 1, "108": 1,
                    "132": 1, "18": 1, "2": 1, "202": 1, "21": 1, "237": 1,
                    "24": 4, "25": 2, "28": 1, "3": 2, "30": 8, "31": 7,
                    "32": 3, "346": 1, "35": 1, "4": 1, "40": 1, "48": 2,
                    "5": 15, "6": 3, "61": 1, "62": 2, "71": 12, "72": 1,
                    "8": 2, "9": 1},
    "per": {"0": 3, "119.42171659336289": 1, "14": 1, "16": 1, "24": 3,
            "25": 1, "38": 1, "4": 1, "40": 1, "46": 1, "49": 1, "5": 1,
            "55": 1, "6": 4, "68": 2, "82": 1, "87": 1},
}

#: The only numbers this unit is allowed to STOP writing, and there is exactly one
#: per affected KPI: the single combined count in the old heading `inputs the chain
#: rests on (N listed of M found)`.
#:
#: Declared rather than allowed as "anything may vanish": a figure the render used
#: to write and now does not is exactly how an engine number goes missing.
#:
#: RE-MEASURED 2026-08-30 and UNCHANGED — the paragraph explaining it was not. It
#: read *"the split replaced that one N with two — LOAD's `7` became `2` + `5`,
#: OVERHEATING's `25` became `17` + `8`"*, which is true of LOAD and false of
#: OVERHEATING. OVERHEATING's old `25` never became two counts: 17 proven rows
#: already exceed the 16-row budget, so the mediated section wins no slot and the
#: only count under that heading is `16`. What retires there is not a count
#: splitting in two, it is a count that was WRONG — the old heading said
#: `(25 listed of 32 found)` over sixteen printed rows, measured by rendering
#: `OVERHEATING_KPI` through `git show 5a40ad7:…/file_reading.py`. See
#: `RENDER_NUMBERS_ADDED`.
RENDER_NUMBERS_DROPPED: dict = {
    "heating": {},
    "load": {"7": 1},
    "overheating": {"25": 1},
    "per": {},
}

#: The only numbers this unit is allowed to ADD, declared one KPI at a time so that
#: a render which quietly grew a number cannot pass by being "more".
#:
#: RE-MEASURED 2026-08-30, by rendering these four payloads through the pre-unit
#: render (`git show 5a40ad7:ai-svc/app/tool_specs/file_reading.py`, its two package
#: imports injected and `register` stubbed) and the live one IN ONE PROCESS, and
#: diffing the two counters. `NON_CHAIN_NUMBERS_BEFORE` was re-derived the same way
#: and came back identical, token for token, on all four — so the baseline is
#: confirmed and only the deltas below moved.
#:
#: OVERHEATING's entry was the big one and is now a single token. It used to list
#: the six `Areas!M10x` rows, the two `Areas!N10x` rows and their `via table`
#: ranges, because the render it was measured against gave EACH provenance group
#: the whole `_EXPLAIN_INPUTS` budget and printed 24 rows. The render now spends one
#: budget across both groups, so it prints the SAME SIXTEEN ROWS THE PRE-UNIT RENDER
#: PRINTED — the mediated rows sit past the cut in both — and the only token that
#: moves is the heading's own count, `25` out and `16` in.
#:
#: That is the answer to the question this belt exists to ask: **no engine-derived
#: value moved on any of the four.** The two tokens in flight are structural counts
#: of rows on a page, and the one that arrives (`16`) is the one the page can
#: support — the one that leaves (`25`) was a count of rows the render did not print.
#:
#: LOAD's entry is unchanged and re-measured identical: five mediated rows fit
#: inside the budget, so five `Climate!…242:…1473` range names arrive with them, plus
#: the split's `2` and second `5`. Nothing there is a quantity — those rows' VALUES
#: were already in `NON_CHAIN_NUMBERS_BEFORE`, because the pre-unit render listed
#: the same rows, just under a heading that said formula edges had reached them.
#:
#: HEATING and PER add and drop nothing at all: HEATING opened two tables and none
#: of its leaf inputs came through one, PER opened none.
RENDER_NUMBERS_ADDED: dict = {
    # `via table Climate!DO242:DO1473` / `DR242:DR1473` / `I242:I1473` on five
    # rows, and the split's `2` and second `5`.
    "load": {"1473": 5, "2": 1, "242": 5, "5": 1},
    # The proven heading's `16`, and nothing else: the sixteen rows under it are the
    # sixteen the pre-unit render printed.
    "overheating": {"16": 1},
    "heating": {},
    "per": {},
}

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _render_kpi(kpi: str) -> str:
    payload = HEADLINE_KPIS[kpi]
    return _spec("explain_number").render({"coordinate": payload["target"]}, payload)


def _numbers_the_render_wrote(kpi: str) -> collections.Counter:
    """Every numeric token on a line the render composed itself.

    The chain block is excluded by rebuilding it through `_chain_line`, the render's
    own reflow — so the exclusion is defined by the payload and not by matching the
    render's wording, which is the half this unit is changing.
    """
    payload = HEADLINE_KPIS[kpi]
    chain_rendered = {"  " + file_reading._chain_line(text)
                      for text in payload["chain"]}
    kept = [line for line in _render_kpi(kpi).splitlines()
            if line not in chain_rendered]
    return collections.Counter(_NUMBER.findall("\n".join(kept)))


@pytest.mark.parametrize("kpi", sorted(HEADLINE_KPIS))
def test_the_render_moved_no_number_on_any_headline_kpi(kpi):
    """THE BELT. Every figure the render writes is the one the PRE-UNIT render wrote
    on the very same payload, minus a declared drop and plus a declared addition.

    Stated as an exact equality in three directions rather than as a superset: an
    undeclared loss catches a figure that changed or vanished, an undeclared gain
    catches one that appeared out of nowhere, and a declared-but-missing entry
    catches a declaration that has itself gone stale. All three matter — a render
    that starts printing a number nobody measured is the failure this whole tool
    group exists to prevent, and a render that stops printing one is how an engine
    figure goes quiet.

    CORRECTED 2026-08-30: `expected` used to be `before + added` with no drop term,
    which forced `dict(before - after) == {}` — "nothing may ever be lost". The
    provenance split legitimately retires ONE token per affected KPI, the single
    combined count in the old heading, and a belt with no way to say so can only be
    satisfied by leaving that heading in place. So the drop is DECLARED, per KPI,
    rather than the assertion being loosened: `RENDER_NUMBERS_DROPPED` names two
    tokens in the whole file and everything else is still forbidden to move.

    RE-MEASURED 2026-08-30 (second time), because the belt did its job and went red
    on OVERHEATING when the render moved to one input budget. **The answer it was
    asked for: no engine-derived value moved, on any of the four.** Verified by
    re-deriving all three declarations in one process — the pre-unit render at
    `5a40ad7` and the live render, over the same four payloads:

        KPI          NON_CHAIN_NUMBERS_BEFORE   dropped      added
        heating      identical                  {}           {}
        load         identical                  {"7": 1}     {1473:5, 2:1, 242:5, 5:1}
        overheating  identical                  {"25": 1}    {"16": 1}
        per          identical                  {}           {}

    The baseline came back token for token identical on all four, so the only thing
    that moved is the delta. OVERHEATING's is `25 → 16` in the proven heading, and
    both are counts of ROWS ON A PAGE: the pre-unit heading read
    `inputs the chain rests on (25 listed of 32 found)` above SIXTEEN printed rows,
    so the token that leaves was itself a false count, and the one that arrives is
    the number the page can support. Every value with a unit behind it —
    0.273972602739726, 132, 25 °C, the twelve `Tage`, the four `walk truncated`
    triples, 108 cells, 346 edges — is present in `after` with the same multiplicity
    it had in `before`.
    """
    after = _numbers_the_render_wrote(kpi)
    before = collections.Counter(NON_CHAIN_NUMBERS_BEFORE[kpi])
    dropped = collections.Counter(RENDER_NUMBERS_DROPPED[kpi])
    assert dict(dropped - before) == {}, (
        f"{kpi}: RENDER_NUMBERS_DROPPED names a token the old render never wrote, "
        "so the declaration is describing something other than this render")
    expected = before - dropped + collections.Counter(RENDER_NUMBERS_ADDED[kpi])
    assert dict(expected - after) == {}, (
        f"{kpi}: a figure the render is expected to write is gone or changed")
    assert dict(after - expected) == {}, (
        f"{kpi}: the render wrote a number that was never declared")


@pytest.mark.parametrize("kpi", sorted(HEADLINE_KPIS))
def test_every_headline_kpi_chain_line_survives_the_render(kpi):
    """The other half of the belt: the chain block is untouched, line for line.

    Together with `test_the_render_moved_no_number_on_any_headline_kpi` — which
    covers every line the render composes — this says no digit anywhere in the
    output moved. `LOAD`'s chain is 50 lines against a 40-line cap, so the overrun
    is asserted to be DECLARED rather than silently dropped.
    """
    payload = HEADLINE_KPIS[kpi]
    text = _render_kpi(kpi)
    shown = payload["chain"][:file_reading._EXPLAIN_CHAIN_LINES]
    for line in shown:
        assert file_reading._chain_line(line) in text, f"chain line lost: {line!r}"
    hidden = len(payload["chain"]) - len(shown)
    if hidden:
        assert f"(+{hidden} more chain lines)" in text


@pytest.mark.parametrize("kpi", sorted(HEADLINE_KPIS))
def test_every_headline_kpi_payload_satisfies_the_contract(kpi):
    """These are the executor's real shapes, so they must pass the executor's real
    schema — and the render must be pure on each."""
    payload = HEADLINE_KPIS[kpi]
    tool_spec.assert_conforms(_spec("explain_number"), payload)
    tool_spec.assert_pure_render(
        _spec("explain_number"), {"coordinate": payload["target"]}, payload)


@pytest.mark.parametrize("kpi", sorted(HEADLINE_KPIS))
def test_the_render_no_longer_says_the_chain_rests_on_its_leaf_inputs(kpi):
    """INVERTED from the golden this unit replaced, which asserted the sentence
    *"inputs the chain rests on (3 listed of 3 found)"* byte for byte.

    "Rests on" is a causal claim about the workbook. What the list holds is whatever
    one traversal reached, and on `Verification!I36` the two differ completely: the
    three listed are a heat-capacity constant, a stray `")  *"` multiplier and
    `Areas!N8`, while the U-values, areas, airtightness and heat recovery that set
    the 80.99 sit behind `Areas!Z34:Z141` and `Areas!BJ34:BJ141`. The figure was
    exact; the sentence about where it came from was false, and false causation is
    the more expensive error because an engineer acts on it.
    """
    text = _render_kpi(kpi)
    assert "rests on" not in text
    assert "inputs reached through formula edges" in text


def _input_sections(text: str) -> list[tuple[str, list[str]]]:
    """``[(heading, rows printed under it)]`` for the input block of a render.

    Bounded by the headings themselves at the top and by the scope paragraph at the
    bottom — the scope line is printed on EVERY render including the empty one, so
    it is the one landmark that always exists. Neither the overflow line nor the
    "(none — …)" line is a row: both are the render TALKING ABOUT rows, and counting
    them as rows is how a section's own count and its overflow stop agreeing.
    """
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.startswith("inputs reached through formula edges"))
    end = next(i for i, line in enumerate(lines) if line.startswith("scope:"))
    sections: list[tuple[str, list[str]]] = []
    for line in lines[start:end]:
        if line.startswith("inputs reached"):
            sections.append((line, []))
        elif (line.startswith("  ") and sections
              and not line.lstrip(" ").startswith("… (+")
              and not line.lstrip(" ").startswith("(none —")):
            sections[-1][1].append(line)
    return sections


@pytest.mark.parametrize("kpi", sorted(HEADLINE_KPIS))
def test_the_split_heading_counts_agree_with_the_rows_beneath_them(kpi):
    """Every count in the input block, checked against the rows the render actually
    put on the page — not against the payload, and not against a remembered wording.

    RE-MEASURED AND WIDENED 2026-08-30. This test was right and it did its job: it
    went red when the render started spending ONE `_EXPLAIN_INPUTS` budget across
    both sections instead of giving each the whole of it, which moved two of the
    numbers it pins. What it checked was `len(proven)` and `len(opened)` from the
    PAYLOAD, and that is only the same thing as "the rows beneath the heading" while
    nothing is ever cut. `Verification!I40` cuts: 25 rows carried, 16 printed.

    So the property is now read off the render itself, in four parts:

    * each heading's own N equals the number of rows printed under THAT heading;
    * the first heading's M is `stats.input_count`, the walk's own count before the
      executor's `toolkit._MAX_ROWS` slice — a different kind of number from N, and
      the only one in this block that is about the walk rather than the page;
    * the second heading exists exactly when a mediated row was printed (it states
      only an N: there is no per-provenance total in the payload to state);
    * the overflow line states rows CARRIED minus rows PRINTED, across both
      sections, and is absent when nothing was withheld.

    Measured on the four real payloads, 2026-08-30:

        KPI          carried  proven  opened  printed  headings  overflow
        heating           3       3       0       3     3 / -       -
        load              7       2       5       7     2 / 5       -
        overheating      25      17       8      16    16 / -      +9
        per               0       0       0       0     0 / -       -

    OVERHEATING is the case that makes the difference matter: 17 proven rows exceed
    the 16-row budget on their own, so the mediated section wins no slot and the
    second heading is not printed at all — while nine rows, eight of them mediated,
    are declared withheld by the overflow line. Three numbers from three
    denominators is what this round found on this KPI; here they are checked as one.
    """
    payload = HEADLINE_KPIS[kpi]
    text = _render_kpi(kpi)
    sections = _input_sections(text)

    assert sections, "the render printed no input block at all"
    assert sections[0][0].startswith("inputs reached through formula edges"), (
        "the proven section must come first: a mediated row is a weaker claim and "
        "must never be the first thing under the heading a reader trusts")
    assert len(sections) <= 2, f"unexpected input headings: {[s[0] for s in sections]}"

    # 1. every heading counts the rows beneath it.
    for heading, rows in sections:
        stated = int(re.search(r"\((\d+) listed", heading).group(1))
        assert stated == len(rows), (
            f"{kpi}: {heading!r} claims {stated} rows and {len(rows)} are printed "
            "beneath it")

    # 2. the first heading's second number is the walk's own total, not the page's.
    assert f"of {payload['stats']['input_count']} found in total):" in sections[0][0]

    # 3. the mediated heading exists exactly when a mediated row was printed, and
    #    every one of its rows names the range whose membership admitted it. The
    #    LABEL for that relationship is checked in tests/test_open_render_defects.py
    #    — `in table X` when the cell is a member of X, `downstream of X` when it is
    #    not — because `_via_label` cannot currently emit the first of the two.
    printed = sum(len(rows) for _, rows in sections)
    by_coordinate = {n["coordinate"]: n for n in payload["inputs"]}

    def _node_of(row: str) -> dict:
        # `_row` joins fields with two spaces and a PHPP sheet name carries only
        # single ones (`Heating load!Q91`), so the head up to the first double space
        # is the coordinate.
        coordinate = row.strip().split("  ", 1)[0]
        assert coordinate in by_coordinate, (
            f"{kpi}: the render printed an input row for {coordinate!r}, which is "
            "not a coordinate in the payload's `inputs`")
        return by_coordinate[coordinate]

    if len(sections) == 2:
        assert sections[1][0] == (
            f"inputs reached ONLY by opening a collapsed table "
            f"({len(sections[1][1])} listed) — an inference, not a proven edge:")
        assert sections[1][1], "the mediated heading is printed over no rows"
        for row in sections[1][1]:
            node = _node_of(row)
            assert node.get("via"), (
                f"{kpi}: {node['coordinate']} carries no `via` tag and is printed "
                "under the mediated heading")
            assert node["via_range"] in row, (
                f"{kpi}: {node['coordinate']} is on the page without naming the "
                f"range that admitted it ({node['via_range']})")
    else:
        assert "inputs reached ONLY by opening a collapsed table" not in text
    # And the proven section holds none of them, which is the whole split — checked
    # on both shapes, because "no mediated section" must mean "no mediated row",
    # never "the mediated rows went under the heading a reader trusts".
    for row in sections[0][1]:
        node = _node_of(row)
        assert not node.get("via"), (
            f"{kpi}: {node['coordinate']} was reached by opening "
            f"{node.get('via_range')} and is printed under the formula-edge heading")

    # 4. the overflow line is the rows carried minus the rows printed — one number
    #    for the whole block, because there is one budget for the whole block.
    withheld = len(payload["inputs"]) - printed
    stated = re.search(r"\(\+(\d+) more listed inputs\)", text)
    if withheld:
        assert stated is not None, (
            f"{kpi}: the render withheld {withheld} input rows and said nothing")
        assert int(stated.group(1)) == withheld
    else:
        assert stated is None, (
            f"{kpi}: the render printed every carried row and still declared "
            f"{stated.group(1)} withheld")


def test_the_walk_no_longer_stops_at_the_tables_it_now_opens():
    """CORRECTED 2026-08-30, and this is the assertion the brief calls stale.

    It used to read: *"`Verification!I36`, the case in the brief: both boundaries,
    by name"* — `derivation.derive` treated a collapsed range as a leaf, so
    `Areas!Z34:Z141` and `Areas!BJ34:BJ141` were the edge of the derivation and the
    render named them under "the walk STOPPED at these collapsed tables". It passed
    on a capture taken before `derive` was widened.

    Measured 2026-08-30 on the real cache: the walk ENTERS both, admitting 6 member
    cells of 107 from each, and `narrate` marks them `[table opened: 6 of 107
    cells]`. So the boundary section must NOT name them: printing "the walk STOPPED
    at Areas!Z34:Z141" over a table it walked into is exactly the specific,
    checkable, false claim this unit exists to remove. The tables are still named —
    in the chain, saying what really happened to them.

    Consequence worth stating rather than discovering twice: the boundary section
    renders on **0 of the 4 headline KPIs**, because `file_reading._TABLE_MARK` is
    the bare `"[table]"` and nothing at the default settings emits it any more. It
    is not dead code — a range refused by `phpp.analysis.
    MEMBERSHIP_MAX_MEMBERS_PER_RANGE`, or any range at all when `derive` is called
    with `table_layer_cap=0`, still ends the walk and still prints `[table]`. That
    branch is covered by `test_the_table_marker_is_derivation_narrates_own`.
    """
    payload = HEADLINE_KPIS["heating"]
    text = _render_kpi("heating")

    opened = [line.strip() for line in payload["chain"] if "[table opened:" in line]
    assert opened == ["Areas!BJ34:BJ141 [table opened: 6 of 107 cells]",
                      "Areas!Z34:Z141 [table opened: 6 of 107 cells]"]
    assert not any(line.rstrip().endswith(file_reading._TABLE_MARK)
                   for line in payload["chain"])

    assert "the walk STOPPED at these collapsed tables" not in text
    # The consequence, asserted rather than described: 0 of 4.
    for other in HEADLINE_KPIS:
        assert "the walk STOPPED at these collapsed tables" not in _render_kpi(other)
    # Named, but as what they are: the chain lines survive the render whole.
    for line in opened:
        assert line in text
    # And with no boundary list on the page, the scope line drops the one sentence
    # that refers to one.
    assert EXPLAIN_SCOPE_BARE in text
    assert "The collapsed tables listed above" not in text


def test_a_table_the_chain_never_shows_reaches_the_reader_only_while_its_rows_fit():
    """CORRECTED 2026-08-30 (second correction), and the correction inverts the
    conclusion — which is why the name changed with it.

    It was `test_a_table_the_chain_never_shows_is_still_reported_by_its_member_rows`,
    and it asserted `"via table Areas!BJ34:BJ141" in text`. That is now FALSE, and
    it is false for a reason worth writing down rather than patching over.

    The payload half is unchanged and re-measured: `Verification!I40` opens
    `Areas!BJ34:BJ141` and `Areas!Z34:Z141`, and NEITHER range node wins a slot in
    its layer, so not one line of the 61-line chain is a collapsed range — no
    `[table]` and no `[table opened: n of m cells]`. Twelve chain lines and eight
    input rows carry the tables' names instead, as `[via table <range>]` and as the
    input rows' provenance field. "No table NODE in the chain" therefore never means
    "no table was entered", and that is still the property the per-row tag exists to
    carry.

    The RENDER half is what changed. Measured on the live render, 2026-08-30:

    * all twelve `[via table …]` chain lines sit at chain indices 43-60, and
      `_EXPLAIN_CHAIN_LINES` is 40 — so none survives the chain cut;
    * all eight mediated input rows sit behind seventeen proven ones, and
      `_EXPLAIN_INPUTS` is 16 — so none survives the input budget either, now that
      one budget is spent across both sections;
    * `_boundary_tables` finds nothing, because a `[table]`-shaped reader is what
      the payload does not contain.

    Net: **the render of `Verification!I40` does not contain the string
    `Areas!BJ34:BJ141` or `Areas!Z34:Z141` anywhere**, while the walk entered both.
    Nothing false is printed — both losses are declared, `(+21 more chain lines)` and
    `(+9 more listed inputs)` — but on the one headline KPI with the most mediated
    inputs, the provenance fact reaches the reader through the overflow counts alone.
    That is the honest statement of where the render stands, and it is what this test
    now asserts, so the next round finds it stated rather than re-derives it.
    """
    payload = HEADLINE_KPIS["overheating"]
    ranges = [line for line in payload["chain"]
              if line.rstrip().endswith(file_reading._TABLE_MARK)
              or "[table opened:" in line]
    assert ranges == [], "fixture no longer has the shape this test is about"
    tagged = [i for i, line in enumerate(payload["chain"]) if "[via table " in line]
    assert len(tagged) == 12
    assert min(tagged) >= file_reading._EXPLAIN_CHAIN_LINES, (
        "a tagged chain line now fits inside the cut; re-measure this test")

    text = _render_kpi("overheating")
    assert "the walk STOPPED at these collapsed tables" not in text
    for coordinate in ("Areas!BJ34:BJ141", "Areas!Z34:Z141"):
        assert coordinate not in text, (
            f"{coordinate} now reaches the render; the budgets moved and the "
            "measurement in this docstring is stale")
    # What DOES reach the reader: both cuts, declared, with the counts they cut by.
    hidden_lines = len(payload["chain"]) - file_reading._EXPLAIN_CHAIN_LINES
    assert f"(+{hidden_lines} more chain lines)" in text
    hidden_rows = len(payload["inputs"]) - file_reading._EXPLAIN_INPUTS
    assert f"(+{hidden_rows} more listed inputs)" in text
    assert EXPLAIN_SCOPE_BARE in text
    assert "The collapsed tables listed above" not in text


def test_at_least_one_headline_kpi_puts_a_mediated_row_on_the_page():
    """Anti-vacuity floor for the provenance split.

    Three of the four headline KPIs print no mediated section — HEATING and PER have
    no mediated leaf at all, and OVERHEATING's eight sit past the budget (above). If
    LOAD ever joined them, `test_the_split_heading_counts_agree_with_the_rows_beneath
    _them` would still be green on all four while never once exercising the second
    heading, the second count, or the provenance field. This is what says so.

    Measured 2026-08-30: LOAD, and LOAD alone, prints 5 mediated rows of 5.
    """
    with_a_section = {kpi for kpi in HEADLINE_KPIS
                      if "inputs reached ONLY by opening a collapsed table"
                      in _render_kpi(kpi)}
    assert with_a_section == {"load"}, (
        "the set of headline KPIs that print a mediated input section moved; "
        f"expected {{'load'}}, measured {with_a_section}")


def test_a_kpi_with_no_leaf_input_says_so_instead_of_leaving_a_heading_empty():
    """`Verification!I55`: 82 cells walked, 0 leaf inputs, 0 boundaries visible.

    The old render's last line was the heading `inputs the chain rests on (0 listed
    of 0 found):` with nothing under it — an invitation to conclude that the PER
    demand depends on nothing. The emptiness is now said out loud, and the scope
    line follows it.
    """
    text = _render_kpi("per")
    # CORRECTED 2026-08-30: the heading gained " in total" and the empty-list line
    # gained the mediated half of the walk. The old wording — "no leaf cell through
    # formula edges" — would now be a narrower claim than the render can make,
    # because this walk reached no leaf cell by ANY route, opened or proven.
    assert "inputs reached through formula edges (0 listed of 0 found in total):" in text
    assert "(none — this walk reached no leaf cell at all)" in text
    assert text.rstrip().endswith(EXPLAIN_SCOPE_BARE)


def test_the_none_line_is_never_printed_over_a_list_that_was_merely_sliced():
    """An empty `inputs` beside a non-zero `input_count` is a SLICE, not an absence,
    and the heading already reports it as one. Saying "none reached" there would
    turn a budgeting decision into a claim about the workbook."""
    sliced = copy.deepcopy(HEADLINE_KPIS["heating"])
    sliced["inputs"] = []
    text = _spec("explain_number").render({"coordinate": sliced["target"]}, sliced)
    # CORRECTED 2026-08-30 for the heading's " in total" only; the property is
    # unchanged and so is the fixture's own `input_count` of 3.
    assert "(0 listed of 3 found in total)" in text
    assert "none — this walk reached no leaf cell" not in text


def test_the_table_marker_is_derivation_narrates_own():
    """`_TABLE_MARK` is a token borrowed from a producer, so it is pinned against
    the producer — exactly like the ceilings in `_producer_limits`.

    This is what makes reading `chain` legitimate rather than string-matching prose:
    the marker is emitted by `derivation.narrate` from the same `is_table` flag that
    defines the boundary, and if `narrate` ever spells it differently this test goes
    red instead of the render going quiet.

    CORRECTED 2026-08-30. This test used to hand `narrate` a bare `{"is_table":
    True}` node with no `ranges_opened` beside it and assert the resulting line ends
    in `"[table]"`. That still passes, and it was pinning HALF a producer: `narrate`
    now emits TWO markers off the same flag, and the one it emits for every table
    the real workbook reaches is the other one. So both are read off the live
    function here, and the discriminator between them is asserted — which is the
    whole content of the token.
    """
    from app import derivation

    def _narrate(*, opened=None):
        chain = {"found": True, "layers": [[{
            "coordinate": "Areas!Z34:Z141", "label": None, "value": None,
            "formula": None, "is_input": False, "is_table": True}]]}
        if opened is not None:
            chain["ranges_opened"] = opened
        line, = derivation.narrate(chain)
        return line

    # A range the walk did NOT enter — refused by the members-per-range gate, or
    # reached with `derive(..., table_layer_cap=0)`. This is the only shape that
    # ends the walk, and the only one `_boundary_tables` may publish.
    stopped = _narrate()
    assert stopped.endswith(file_reading._TABLE_MARK)
    assert file_reading._boundary_tables({"chain": [stopped]}) == [
        {"coordinate": "Areas!Z34:Z141"}]

    # A range the walk DID enter. `narrate` reports both numbers because "opened"
    # and "shown" are different claims, and the line must not be read as a boundary:
    # `_TABLE_MARK` is a suffix test, and `[table opened: …]` does not end with it.
    entered = _narrate(opened=[{"range": "Areas!Z34:Z141", "members": 107,
                                "admitted": 6}])
    assert entered.endswith("[table opened: 6 of 107 cells]")
    assert not entered.endswith(file_reading._TABLE_MARK)
    assert file_reading._boundary_tables({"chain": [entered]}) == [], (
        "a table the walk went through is the opposite of a boundary; publishing "
        "it as one is the false-but-checkable claim this unit exists to remove")


def test_a_table_row_in_inputs_is_preferred_over_the_chain_line():
    """The structured source is read first, so widening what `derive` returns needs
    no change here — and a widened row's label and depth are the ones printed.

    `derivation.derive`'s `is_input` is "no formula AND not a range", so no table can
    reach `inputs` today; measured on all four headline KPIs, `inputs` carries zero
    `is_table` rows. This asserts the hook works before anything uses it.
    """
    rows = file_reading._boundary_tables({
        "inputs": [_node("Areas!Z34:Z141", sheet="Areas", depth=6,
                         label="Thermal envelope areas", is_table=True)],
        "chain": ["            Areas!Z34:Z141 [table]"],
    })
    assert len(rows) == 1, "the same range must not be listed twice"
    assert rows[0]["label"] == "Thermal envelope areas"
    assert rows[0]["depth"] == 6


def test_the_boundary_is_never_read_from_the_ui_only_subgraph():
    """`brain._tool_message` strips `graph_view` (`VIEW_ONLY_KEYS`) before any render
    runs, so a boundary sourced from it would appear under test and be missing in
    production — the render saying one thing on the path that is measured and another
    on the path that ships.

    `derive`'s full node list survives ONLY in `graph_view`, so this is the reason
    `Verification!I40`'s two boundaries cannot be recovered at all rather than an
    oversight.
    """
    payload = copy.deepcopy(EXPLAIN_NUMBER_VALUE)
    payload["graph_view"]["nodes"].append(
        _node("Windows!A1:Z99", sheet="Windows", depth=4, is_table=True))
    text = _spec("explain_number").render({"coordinate": "Verification!I36"}, payload)
    assert "Windows!A1:Z99" not in text
    payload.pop("graph_view")
    assert _spec("explain_number").render(
        {"coordinate": "Verification!I36"}, payload) == text


def test_a_cell_is_never_published_as_a_collapsed_table():
    """Two marks are required, `!` and `:`, and the coordinate is taken from the
    head of the line rather than its first whitespace token.

    PHPP sheet names carry spaces — `Heating load`, `Annual heating` — so a
    `split(" ")[0]` would publish `Heating` as a range, and a bare cell reference
    would be published as a boundary it is not.
    """
    rows = file_reading._boundary_tables({"chain": [
        "  Heating load!A34:B141 “Monthly table” [table]",
        "  Heating load!Q91 “Area specific space heating load” = 31.49 [=Q90/P8]",
        "  not a coordinate at all [table]",
    ]})
    assert [row["coordinate"] for row in rows] == ["Heating load!A34:B141"]


def test_the_scope_line_is_the_modules_own_words():
    """The properties the scope paragraph must state, whatever words it uses.

    RE-PINNED 2026-08-30 (see the note above `EXPLAIN_SCOPE_NAMED`). This used to
    compare a 700-character literal to the callable, which meant "the sentence
    changed" and "the sentence became false" were one red with one repair: retype
    it. The sentence has changed twice in this round and was false in a DIFFERENT
    way each time, so what is asserted here is the mechanism it has to describe.

    Six properties, and each one is a claim some version of this paragraph got
    wrong:

    1. it is the module's own text, not a copy (both constants come from the
       callable, so this is the anti-vacuity check that the callable answers);
    2. the named and bare forms differ by exactly ONE sentence, and that sentence
       is the one that refers to a list — so it can never be printed beside no
       list (`Verification!I40` has no boundary list, measured);
    3. it names BOTH labels the render can print on a mediated row and gives them
       DIFFERENT meanings — v2's single "`via table`" reading is what made 11 of 13
       rows carry a false claim;
    4. it says a mediated row is not a proof;
    5. it says the ranges too big to open were never entered, so the list is not a
       complete set of causes;
    6. it makes none of the four retired claims, by name.
    """
    assert file_reading._explain_scope(True) == EXPLAIN_SCOPE_NAMED
    assert file_reading._explain_scope(False) == EXPLAIN_SCOPE_BARE
    assert EXPLAIN_SCOPE_NAMED and EXPLAIN_SCOPE_BARE, (
        "the module returned an empty scope paragraph; every property below would "
        "then be vacuous")

    # 2. one sentence apart, and it is the one that refers to a list.
    assert EXPLAIN_SCOPE_BARE != EXPLAIN_SCOPE_NAMED
    assert EXPLAIN_SCOPE_NAMED.startswith(
        EXPLAIN_SCOPE_BARE[:EXPLAIN_SCOPE_BARE.index(" Read this as")]), (
        "the two forms no longer share a head, so the difference between them is "
        "not the boundary clause any more")
    only_named = EXPLAIN_SCOPE_NAMED.replace(
        EXPLAIN_SCOPE_BARE[:EXPLAIN_SCOPE_BARE.index(" Read this as")], "", 1)
    only_named = only_named[:only_named.index(" Read this as")]
    assert only_named.count(".") == 1, (
        f"the named form adds more than one sentence: {only_named!r}")
    assert "listed above" in only_named
    assert "listed above" not in EXPLAIN_SCOPE_BARE

    # 3. both labels, defined apart. `_via_label` emits exactly these two prefixes.
    for form in (EXPLAIN_SCOPE_NAMED, EXPLAIN_SCOPE_BARE):
        assert "`in table X`" in form and "`downstream of X`" in form, (
            "the paragraph must define both labels a mediated row can carry; a "
            "single reading is what made 11 of 13 rows false on Verification!I37")
        assert "sits inside X" in form and "reached it from a cell that does" in form
        # 4. and neither is offered as proof.
        assert "Neither is a proof" in form
        # 5. the boundary the walk never crossed is admitted.
        assert "Ranges too large to open are named as boundaries and never entered" in form
        assert "not as the list of causes" in form
        # 6. and none of the retired claims comes back.
        for claim in RETIRED_SCOPE_CLAIMS:
            assert claim not in form, f"a retired scope claim is back: {claim!r}"


def test_the_two_labels_the_scope_line_defines_are_the_two_the_render_can_print():
    """Anti-vacuity for property 3 above: the paragraph defines the labels the code
    actually emits, not two words someone liked.

    `_via_label` has exactly two return shapes and both are formatted through
    `_field`, so this drives it rather than reading it. The pair
    (`Areas!M100`, `Areas!BJ34:BJ141`) is a real mediated row of the OVERHEATING
    payload: column M is not in column BJ, so it is a cell the walk reached FROM a
    member — the case the second label exists for.
    """
    emitted = {file_reading._via_label("Areas!M100", "Areas!BJ34:BJ141"),
               file_reading._via_label("U-values!R55", "U-values!R40:R80")}
    prefixes = {label.split(" ", 1)[0] + " " + label.split(" ")[1]
                for label in emitted}
    assert prefixes <= {"in table", "downstream of"}, (
        f"the render emits a mediated-row label the scope line does not define: "
        f"{prefixes}")


def test_the_scope_line_is_printed_on_every_render_including_the_empty_one():
    """It qualifies the input list, so it goes wherever the list goes — and the list
    is at its most misleading when it is short.

    CORRECTED 2026-08-30 (second correction). The phrase pinned here was
    `"an inference, not a proven edge"`, which moved: it is the SECOND HEADING's
    wording, not the scope paragraph's, and that heading is printed only when a
    mediated row wins a slot — measured, on 1 of the 4 headline KPIs (LOAD). So
    asserting it "on every render" was asserting the presence of a section three of
    the four do not have. What the scope line itself now says about the same fact is
    "The other rows are inferences, not proven edges", and it is on all four.
    """
    for kpi in HEADLINE_KPIS:
        text = _render_kpi(kpi)
        assert "every row above says how it was reached" in text
        assert "inferences, not proven edges" in text
        assert "not as the list of causes" in text
        # And never a retired claim, on any of the four.
        for claim in RETIRED_SCOPE_CLAIMS:
            assert claim not in text, f"{kpi}: a retired scope claim is back: {claim!r}"
        # Whole, and last: the paragraph qualifies everything above it, so a render
        # that ends before it ends without its own caveat.
        assert text.rstrip().endswith(EXPLAIN_SCOPE_BARE) or EXPLAIN_SCOPE_NAMED in text


# ── 4. kpi_breakdown ──────────────────────────────────────────────────────────

KPI_BREAKDOWN_NOTE = (
    "Every row is a cell of this workbook and can be opened. `share` is the only "
    "derived number here: contributor value / group total. This says what the KPI "
    "is MADE OF, never what changing anything would do — for that, change_plan "
    "then evaluate_change."
)
KPI_BREAKDOWN_METHOD = (
    "the KPI's own formula chain, decomposed at each aggregation it sums over; "
    "contributor labels and units come from the sheet's own row labels and column "
    "headers"
)

KPI_BREAKDOWN_VALUE: dict = {
    "note": KPI_BREAKDOWN_NOTE,
    "target": {"coordinate": "Verification!I36", "label": "Heating demand",
               "value": 80.9877408, "unit": "kWh/(m²a)"},
    "normalizer": {"coordinate": "Verification!I19", "label": "Treated floor area",
                   "value": 128.9, "unit": "m²"},
    "group_count": 3,
    "totals": [
        {"coordinate": "Heating!K30", "label": "Transmission losses",
         "total": 4210.2, "unit": "kWh", "row_count": 14},
        {"coordinate": "Heating!K44", "label": "Ventilation losses",
         "total": 1811.3, "unit": "kWh", "row_count": 3},
        {"coordinate": "Heating!AG117", "label": "Heizwärme", "total": 7183.6,
         "unit": "kWh", "row_count": 12, "over_time_series": True},
    ],
    "method": KPI_BREAKDOWN_METHOD,
    "notes": ["roll-up aggregations were dropped in favour of the tables beneath "
              "them: Heating!K12"],
    "groups": [
        {
            "coordinate": "Heating!K30", "label": "Transmission losses",
            "total": 4210.2, "unit": "kWh", "row_count": 14, "truncated": True,
            "omitted_total": 120.45,
            "path": ["Heating demand", "Losses", "Transmission losses"],
            "contributors": [
                {"coordinate": "Areas!K25", "label": "External wall",
                 "value": 2100.1, "unit": "kWh", "share": 0.4988,
                 "inputs": [
                     {"coordinate": "Areas!M25", "header": "Area", "value": 210.4,
                      "unit": "m²"},
                     {"coordinate": "U-values!R55", "header": "U-value",
                      "value": 0.15, "unit": "W/(m²K)"},
                 ]},
                {"coordinate": "Areas!K27", "label": "Roof", "value": 1189.9,
                 "unit": "kWh", "share": 0.2826,
                 "inputs": [{"coordinate": "Areas!M27", "header": "Area",
                             "value": 96.0, "unit": "m²"}]},
                # A row whose label and share the executor dropped as None — the
                # coordinate is all that is left, and it is still openable.
                {"coordinate": "Areas!K29", "value": 0, "unit": "kWh"},
            ],
        },
        {
            "coordinate": "Heating!K44", "label": "Ventilation losses",
            "total": 1811.3, "unit": "kWh", "row_count": 3,
            "path": ["Heating demand", "Losses", "Ventilation losses"],
            # `_fit_groups` strips the operands off every table but the first, so a
            # contributor with no `inputs` key is the normal shape here.
            "contributors": [
                {"coordinate": "Ventilation!K12", "label": "Infiltration",
                 "value": 812.5, "unit": "kWh", "share": 0.4486},
                {"coordinate": "Ventilation!K14", "label": "Residual after HR",
                 "value": 998.8, "unit": "kWh", "share": 0.5514},
            ],
        },
    ],
}

KPI_BREAKDOWN_EXPECTED = """\
kpi_breakdown — Verification!I36  "Heating demand"  = 80.9877408 kWh/(m²a)
normaliser (what divides this KPI into its unit): Verification!I19  "Treated floor area"  = 128.9 m²
{note}

totals — every table found (3):
  Heating!K30  "Transmission losses"  = 4210.2 kWh  14 rows
  Heating!K44  "Ventilation losses"  = 1811.3 kWh  3 rows
  Heating!AG117  "Heizwärme"  = 7183.6 kWh  12 rows  over-time series

[Heating!K30]  "Transmission losses"  total 4210.2 kWh  (3 of 14 rows)  omitted rows total 120.45
  path: Heating demand › Losses › Transmission losses
  Areas!K25  "External wall"  = 2100.1 kWh  share 0.4988
      Areas!M25  Area  = 210.4 m²
      U-values!R55  U-value  = 0.15 W/(m²K)
  Areas!K27  "Roof"  = 1189.9 kWh  share 0.2826
      Areas!M27  Area  = 96.0 m²
  Areas!K29  = 0 kWh

[Heating!K44]  "Ventilation losses"  total 1811.3 kWh  (2 of 3 rows)
  path: Heating demand › Losses › Ventilation losses
  Ventilation!K12  "Infiltration"  = 812.5 kWh  share 0.4486
  Ventilation!K14  "Residual after HR"  = 998.8 kWh  share 0.5514

notes:
  - roll-up aggregations were dropped in favour of the tables beneath them: Heating!K12
method: {method}""".format(note=KPI_BREAKDOWN_NOTE, method=KPI_BREAKDOWN_METHOD)


def test_kpi_breakdown_golden():
    tool_spec.assert_render_matches(
        _spec("kpi_breakdown"), {"kpi": "specific_heating_demand"},
        KPI_BREAKDOWN_VALUE, KPI_BREAKDOWN_EXPECTED)


def test_kpi_breakdown_keeps_totals_above_the_tables():
    """``totals`` is snapshotted before the executor trims, so it names every table
    that was FOUND — including one the budget dropped. It has to outrank the
    tables it summarises, or a trimmed result loses that they existed."""
    text = _spec("kpi_breakdown").render({}, KPI_BREAKDOWN_VALUE)
    assert text.index("totals — every table found") < text.index("[Heating!K30]")
    # The third table has no `groups` entry at all and survives only here.
    assert "Heating!AG117" in text and "over-time series" in text


def test_kpi_breakdown_keeps_the_path_and_the_operands():
    text = _spec("kpi_breakdown").render({}, KPI_BREAKDOWN_VALUE)
    assert "path: Heating demand › Losses › Transmission losses" in text
    for figure in ("2100.1", "0.4988", "210.4", "0.15", "1189.9", "96.0",
                   "120.45", "4210.2", "1811.3", "7183.6"):
        assert figure in text, f"{figure} was lost by the render"
    # A row the executor stripped to a bare coordinate is still openable.
    assert "Areas!K29  = 0 kWh" in text


def test_kpi_breakdown_share_is_printed_exactly_as_the_executor_rounded_it():
    """``share`` is rounded to 4 dp in ``toolkit._breakdown_row`` and declared
    derived in the payload's own evidence. The render prints what it was handed
    and does no arithmetic of its own."""
    value = copy.deepcopy(KPI_BREAKDOWN_VALUE)
    value["groups"][0]["contributors"][0]["share"] = 0.30000000000000004
    text = _spec("kpi_breakdown").render({}, value)
    assert "share 0.30000000000000004" in text
    assert "share 0.3\n" not in text


# ── 5. audit_file ─────────────────────────────────────────────────────────────

DORMANT_NOTE = (
    "These terms feed a Passive House KPI but evaluate to blank, because the "
    "workbook's own IF guard found a required quantity missing or zero — so the "
    "KPI is computed without them. Some are legitimate (a system that is not "
    "installed); others mean an input was never filled in. Check `switched_off_by` "
    "before judging which — a named range there is a field a human was meant to "
    "fill. Showing the 2 most consequential of 41."
)

AUDIT_FILE_VALUE: dict = {
    "file": "PHPP_EN_V10.6_Variants_AKTUELL.xlsm",
    "cycles": [],
    "crashed": 0,
    "crashed_cells": [],
    "unresolved": 2,
    "unresolved_names": ["Kuehlung_Bedarf", "PER_Faktor_Netz"],
    "dormant_terms": [
        {"coordinate": "Cooling!AB33", "sheet": "Cooling",
         "label": "Cooling demand contribution",
         "formula": '=IF(Kuehlung_Vorhanden="";"";AB30*AB31)', "reach": 5,
         "condition": 'Kuehlung_Vorhanden=""',
         "switched_off_by": [
             {"coordinate": "Cooling!D12", "value": None,
              "label": "Cooling system installed",
              "named_range": "Kuehlung_Vorhanden", "is_input": True},
         ],
         "feeds": ["Verification!I36", "Verification!I48"],
         "distance_to_kpi": 2, "blocks_named_input": True,
         "similar_terms": ["Cooling!AB34", "Cooling!AB35", "Cooling!AB36"],
         "similar_term_count": 11},
        {"coordinate": "PER!H61", "sheet": "PER", "label": None,
         "formula": '=IF(H60=0;"";H60*H59)', "reach": 2, "condition": "H60=0",
         "switched_off_by": [
             {"coordinate": "PER!H60", "value": 0, "label": None,
              "named_range": None, "is_input": False},
         ],
         "feeds": ["Verification!I48"], "distance_to_kpi": 4,
         "blocks_named_input": False, "similar_terms": [], "similar_term_count": 0},
    ],
    "dormant_term_count": 41,
    "dormant_note": DORMANT_NOTE,
    "rule_findings": [
        {"id": "E03", "category": "E", "severity": "MEDIUM",
         "description": "User-defined components detected: 2 item(s) with 01ud-/02ud- "
                        "prefixes. These are not BODYE-certified and may be rejected at "
                        "certification.",
         "detected_value": ["glazing: 01ud-Triple", "assembly: 02ud-Wall"],
         "expected_range": "All components should use BODYE-certified products",
         "fix_suggestion": "Replace user-defined components with certified equivalents.",
         "confidence": "high"},
        {"id": "B04", "category": "B", "severity": "HIGH",
         "description": "Airtightness n50 above the Passive House limit.",
         "detected_value": 0.85,
         "expected_range": "n50 ≤ 0.6 h⁻¹", "fix_suggestion": None,
         "confidence": "high"},
        {"id": "D02", "category": "D", "severity": "LOW",
         "description": "Shading factors are all 1.0, which usually means they were "
                        "never entered.",
         "detected_value": "all shading = 1.0", "expected_range": None,
         "fix_suggestion": "Enter the real shading reduction factors.",
         "confidence": "medium"},
    ],
    "verdict": "sound, with switched-off terms",
}

AUDIT_FILE_EXPECTED = """\
audit_file — PHPP_EN_V10.6_Variants_AKTUELL.xlsm  verdict: sound, with switched-off terms
cycles 0  crashed cells 0  unresolved names 2  dormant terms 41 (2 listed)  rule findings 3
  unresolved names: Kuehlung_Bedarf, PER_Faktor_Netz

{dormant_note}

switched-off terms:
  Cooling!AB33  "Cooling demand contribution"  [Cooling]  feeds Verification!I36, \
Verification!I48  distance 2  BLOCKS A NAMED INPUT — a field a human was meant to fill
    condition: Kuehlung_Vorhanden=""
    switched off by: Cooling!D12  "Cooling system installed"  = (blank)  name \
Kuehlung_Vorhanden  input
    11 sibling terms share this condition: Cooling!AB34, Cooling!AB35, Cooling!AB36
  PER!H61  [PER]  feeds Verification!I48  distance 4
    condition: H60=0
    switched off by: PER!H60  = 0  formula

rule findings (3, most severe first):
  B04  B/HIGH  Airtightness n50 above the Passive House limit.
    detected 0.85  expected n50 ≤ 0.6 h⁻¹  confidence high
  E03  E/MEDIUM  User-defined components detected: 2 item(s) with 01ud-/02ud- prefixes. \
These are not BODYE-certified and may be rejected at certification.
    detected ["glazing: 01ud-Triple", "assembly: 02ud-Wall"]  expected All components \
should use BODYE-certified products  confidence high
    fix: Replace user-defined components with certified equivalents.
  D02  D/LOW  Shading factors are all 1.0, which usually means they were never entered.
    detected all shading = 1.0  confidence medium
    fix: Enter the real shading reduction factors.""".format(dormant_note=DORMANT_NOTE)


def test_audit_file_golden():
    tool_spec.assert_render_matches(_spec("audit_file"), {}, AUDIT_FILE_VALUE,
                                    AUDIT_FILE_EXPECTED)


def test_audit_file_puts_the_verdict_first():
    """``brain._fit``'s docstring records why: audit_file "used to spend its whole
    allowance on dormant terms and lose the verdict those terms were evidence
    for"."""
    text = _spec("audit_file").render({}, AUDIT_FILE_VALUE)
    first = text.splitlines()[0]
    assert "verdict: sound, with switched-off terms" in first
    assert text.index("verdict:") < text.index("switched-off terms:")


def test_audit_file_orders_findings_by_severity_not_by_rule_registration():
    """``error_scanner._RULES`` runs in registration order, which carries no
    severity — so an unsorted list lets a LOW finding evict a HIGH one."""
    text = _spec("audit_file").render({}, AUDIT_FILE_VALUE)
    assert text.index("B04") < text.index("E03") < text.index("D02")


def test_audit_file_severity_ordering_is_stable_within_a_rank():
    """Two findings of one severity keep the order the scanner produced — the sort
    adds a rank, it does not invent a second one."""
    value = copy.deepcopy(AUDIT_FILE_VALUE)
    value["rule_findings"] = [
        {**value["rule_findings"][1], "id": "H1"},
        {**value["rule_findings"][1], "id": "H2"},
        {**value["rule_findings"][1], "id": "H3"},
    ]
    text = _spec("audit_file").render({}, value)
    assert text.index("H1") < text.index("H2") < text.index("H3")


def test_audit_file_keeps_the_cell_that_switched_a_term_off():
    """"This term is switched off" is only actionable together with "and this named
    field is what switched it off"."""
    text = _spec("audit_file").render({}, AUDIT_FILE_VALUE)
    assert "Cooling!D12" in text and "Kuehlung_Vorhanden" in text
    assert "BLOCKS A NAMED INPUT" in text
    assert "41 (2 listed)" in text, "the dormant total must not be read off the list"


def test_audit_file_reports_a_cycle_it_could_not_resolve():
    value = copy.deepcopy(AUDIT_FILE_VALUE)
    value["cycles"] = [{"cells": [], "note": "cycle detected but could not be resolved"},
                       {"cells": ["A!B1", "A!B2", "A!B3"], "length": 3}]
    value["verdict"] = "problems found"
    text = _spec("audit_file").render({}, value)
    assert "cycles 2" in text
    assert "cycle detected but could not be resolved" in text
    assert "length 3  A!B1, A!B2, A!B3" in text


# ── properties that hold for every render in the group ────────────────────────

ALL_CASES = (
    ("read_file", {}, READ_FILE_VALUE),
    ("find_cells", {"sheet": "Ventilation"}, FIND_CELLS_VALUE),
    ("explain_number", {"coordinate": "Verification!I36"}, EXPLAIN_NUMBER_VALUE),
    ("kpi_breakdown", {"kpi": "specific_heating_demand"}, KPI_BREAKDOWN_VALUE),
    ("audit_file", {}, AUDIT_FILE_VALUE),
)


@pytest.mark.parametrize("name,args,value", ALL_CASES,
                         ids=[c[0] for c in ALL_CASES])
def test_golden_payloads_conform_and_render_purely(name, args, value):
    spec = _spec(name)
    tool_spec.assert_conforms(spec, value)
    tool_spec.assert_pure_render(spec, args, value)


@pytest.mark.parametrize("name,args,value", ALL_CASES,
                         ids=[c[0] for c in ALL_CASES])
def test_render_output_reports_no_violation_for_a_real_payload(name, args, value):
    """The whole boundary, not just the render: validate (log-only) then render."""
    result = tool_spec.render_output(_spec(name), args, value)
    assert result.violations == ()
    assert result.render_failed is False
    assert result.text


@pytest.mark.parametrize("name,args,value", ALL_CASES,
                         ids=[c[0] for c in ALL_CASES])
def test_a_realistic_payload_lands_inside_the_cheap_tool_budget(name, args, value):
    """``brain.MAX_TOOL_PAYLOAD_CHARS`` is 6,000 for all five (none is in an
    expensive cost class) and ``REF_BLOCK_SHARE`` of it goes to the citable ids.
    4,500 is the room the render actually has; a render that needs the backstop on
    an ORDINARY payload has not done its job, even though the backstop would hold.
    """
    text = _spec(name).render(args, value)
    assert len(text) <= 4500, f"{name} rendered {len(text)} chars"


@pytest.mark.parametrize("name", GROUP)
def test_a_degenerate_payload_renders_rather_than_raising(name):
    """A render that raises costs the measurement. ``render_output`` catches it and
    falls back to a plain dump — which is the pre-contract behaviour and loses the
    ordering these renders exist to impose, so the renders take the defensive path
    themselves and the fallback stays unused."""
    spec = _spec(name)
    for value in ({}, None, [], {"unexpected": object()}):
        text = spec.render({}, value)
        assert isinstance(text, str) and text.startswith(name)


@pytest.mark.parametrize("name,args,value", ALL_CASES,
                         ids=[c[0] for c in ALL_CASES])
def test_no_render_reformats_an_engine_figure(name, args, value):
    """Every float in the payload appears in the text with ``repr``'s digits.

    The tail of ``0.30000000000000004`` is the whole test: a render that rounded it
    to ``0.3`` would still look right, which is exactly why this is checked
    mechanically rather than by reading the output.
    """
    def floats(node):
        if isinstance(node, bool):
            return
        if isinstance(node, float):
            yield node
        elif isinstance(node, dict):
            for sub in node.values():
                yield from floats(sub)
        elif isinstance(node, (list, tuple)):
            for sub in node:
                yield from floats(sub)

    text = _spec(name).render(args, value)
    for number in floats(value):
        assert repr(number) in text, f"{name}: {number!r} was reformatted or dropped"


@pytest.mark.parametrize("name,args,value", ALL_CASES,
                         ids=[c[0] for c in ALL_CASES])
def test_a_render_bounds_its_own_output_and_declares_what_it_dropped(name, args, value):
    """Every list in the payload multiplied a hundredfold.

    ``brain._fit`` stays wired behind these renders as the hard backstop, and the
    wiring unit owns the test that it still fires. This is the other half: a render
    is the thing that knows WHICH rows are worth keeping, so it caps itself, and
    every cap it applies says so in the text rather than cutting silently.
    """
    def blow_up(node):
        if isinstance(node, dict):
            return {k: blow_up(v) for k, v in node.items()}
        if isinstance(node, list):
            return [blow_up(x) for x in node] * 100
        return node

    huge = blow_up(copy.deepcopy(value))
    text = _spec(name).render(args, huge)
    assert len(text) <= 25000, f"{name} rendered {len(text)} chars unbounded"
    assert "… (+" in text, f"{name} dropped rows without saying so"


def test_a_clipped_string_says_how_much_it_lost():
    """A truncation nobody can see is the same defect one layer down: the reader
    cannot tell a short label from a shortened one."""
    value = copy.deepcopy(READ_FILE_VALUE)
    value["kpis"][0]["label"] = "L" * 500
    text = _spec("read_file").render({}, value)
    assert "… (+428 chars)" in text


def test_a_value_python_cannot_serialise_is_named_by_type_not_by_repr():
    """``repr(object())`` carries a memory address, so a render that printed it
    would differ between two runs on equal payloads — an impurity that surfaces
    only on the one payload that happens to carry such a value."""
    class Exotic:
        pass

    value = copy.deepcopy(FIND_CELLS_VALUE)
    value["cells"][0]["value"] = Exotic()
    spec = _spec("find_cells")
    text = spec.render({}, value)
    assert "(unrenderable Exotic)" in text
    assert "0x" not in text
    # Equal-but-distinct payloads must still render identically, which is what
    # `assert_pure_render`'s third call checks.
    twin = copy.deepcopy(FIND_CELLS_VALUE)
    twin["cells"][0]["value"] = Exotic()
    assert spec.render({}, twin) == text


# ══════════════════════════════════════════════════════════════════════════════
# THE CONTINUATION — "you are seeing N of M", as data beside the render
# ══════════════════════════════════════════════════════════════════════════════
#
# Every render above declares its own caps in text, and every one of those
# declarations is a TAIL line — the first thing `brain._fit_text` cuts. So the five
# tools also declare a `continuation`, and these are its tests.
#
# The golden descriptors below are pinned the way the golden render strings are,
# and for the same reason: a descriptor regenerated from whatever the callable
# happens to do proves nothing. Each pin is followed by tests that name, in their
# own words, the property the number stands for — a total that is a real count, a
# total that is honestly absent, an argument the tool actually takes.

CONTINUATION_GOLDENS: dict = {
    # Nothing was cut anywhere: 5 KPI rows, 1 catalogue selection, 9 sheet names,
    # and `toolkit.read_file` slices none of the three.
    "read_file": {"shown": 15, "total": 15, "basis": "complete",
                  "scanned": None, "next_arg": None},
    # 4 rows of a measured 41 matches, under the 4,000 scan cap — so 41 is a TOTAL
    # and `limit` is worth raising, because 4 rows is well under the render's 30.
    "find_cells": {"shown": 4, "total": 41, "basis": "capped_by_limit",
                   "scanned": None,
                   "next_arg": {"name": "limit", "value": 30}},
    # 6 chain lines + 1 walk-truncation row + 3 inputs + 1 collapsed-table boundary
    # + 2 collapsed ranges = 13. The boundary row is `Areas!K10:R60`, the node this
    # chain stopped at, and it was 12 until U1-A started naming it — `shown` counts
    # rows on the page, so a new row is a new row even when its coordinate also
    # appears as a chain line. The walk cut a layer (24 of 61 at depth 2), so nobody
    # counted the cone: total is null and `scanned` is the 23 nodes the walk did
    # keep. No `depth` offer — depth 3 of 6 means the ceiling is not what stopped it,
    # and a deeper walk does not widen a layer.
    "explain_number": {"shown": 13, "total": None, "basis": "early_stopped",
                       "scanned": 23, "next_arg": None},
    # 3 table totals + 2 tables + 5 contributor rows = 10, against 3 + 3 + (14+3+12)
    # = 35. `group_count` 3 is below the default `max_groups` 4, which is what
    # proves it a real count of tables rather than a count of survivors.
    "kpi_breakdown": {"shown": 10, "total": 35, "basis": "capped_by_limit",
                      "scanned": None, "next_arg": None},
    # 0 cycles + 0 crashed + 2 unresolved names + 2 dormant terms + 3 findings = 7,
    # against 0 + 0 + 2 + 41 + 3 = 46. The 41 is `dormant_term_count`, not the
    # length of the list — reading it off the list is the defect this replaces.
    "audit_file": {"shown": 7, "total": 46, "basis": "capped_by_limit",
                   "scanned": None, "next_arg": None},
}


def _continuation(name: str, args, value):
    """The RAW callable, never ``continuation_for``.

    ``continuation_for`` drops a malformed descriptor and returns ``None``, which is
    right in production and blinding in a test: every assertion here would then be
    checking the guard rather than the tool.
    """
    return _spec(name).continuation(args, value)


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_the_golden_continuation_descriptor(name, args, value):
    """Pinned bytes, plus the contract's own checks through the shared harness."""
    descriptor = tool_spec.assert_pure_continuation(_spec(name), args, value)
    assert descriptor == CONTINUATION_GOLDENS[name]


@pytest.mark.parametrize("name", GROUP)
def test_every_tool_in_the_group_declares_a_continuation(name):
    """All five can return less than they found, so all five owe a descriptor.

    None of them is Class D: ``read_file`` caps its own KPI, selection and sheet
    lists, and the other four sit behind a producer that slices as well.
    """
    assert _spec(name).continuation is not None


# ── shown is what the RENDER emitted, counted off the render's own text ───────
#
# `shown` is the one figure a continuation cannot read out of a payload field: it
# is a statement about what this module's render did. Counting it a second way —
# off the rendered string — is the only check that catches a cap changed in one
# place and not the other, which is exactly how a "shown" count goes stale.

def _rows_at_the_row_indent(text: str) -> int:
    """Lines at the render's row indent — exactly two spaces, overflow excluded.

    Anything deeper is detail hanging off the row above it — a contributor's
    operands, a dormant term's ``switched off by`` — which the descriptor does not
    count either.
    """
    return sum(1 for line in text.splitlines()
               if line.startswith("  ") and not line.startswith("  … (+")
               and not line.startswith("    "))


def _rows_at_any_indent(text: str) -> int:
    """``explain_number``'s counter: its chain lines carry their CAUSAL depth.

    ``_chain_line`` measures a line's leading spaces and restores them around the
    flatten, because that indent is the whole information content of the layout —
    so a chain row can sit four or eight spaces in and is still one row. Nothing in
    this render nests underneath a row, so every indented line that is not a MARKER
    is one item. Getting this wrong is what the first draft of this test did: it
    counted 7 of 12 rows and blamed the descriptor.

    Two markers, and both say what is NOT on the page rather than putting something
    on it: ``… (+n more …)``, and the ``(none — …)`` line the render prints under an
    empty input heading. Excluding the second is the same rule as the first, not a
    concession — a line whose content is "there are no rows here" cannot be counted
    as a row without making ``shown`` disagree with itself.
    """
    return sum(1 for line in text.splitlines()
               if line.startswith("  ")
               and not line.lstrip(" ").startswith("… (+")
               and not line.lstrip(" ").startswith("(none —"))


def _read_file_rows(text: str) -> int:
    rows = _rows_at_the_row_indent(text)
    names = 0
    for line in text.splitlines():
        if line.startswith("Sheets (") and ": " in line:
            listed = line.split(": ", 1)[1].split(", ")
            names = sum(1 for item in listed if not item.startswith("… (+"))
    return rows + names


def _kpi_breakdown_rows(text: str) -> int:
    """Totals rows and contributor rows at one indent, plus the table headings.

    ``path:`` and ``notes:`` bullets sit at the same indent and are excluded here
    for the same reason the descriptor excludes them: a breadcrumb is a property of
    its table, and a note is commentary rather than an answer row.
    """
    rows = sum(1 for line in text.splitlines()
               if line.startswith("  ") and not line.startswith("  … (+")
               and not line.startswith("    ")
               and not line.startswith("  path: ")
               and not line.startswith("  - "))
    headings = sum(1 for line in text.splitlines() if line.startswith("["))
    return rows + headings


def _audit_file_rows(text: str) -> int:
    """Cycle rows, dormant rows and finding rows, plus the two comma lists.

    ``crashed cells:`` and ``unresolved names:`` print their entries inside one
    line, so they are counted as entries rather than as lines — the same way the
    descriptor counts them, because ``_listing`` drops them past its cap exactly as
    a row cap would.
    """
    total = 0
    for line in text.splitlines():
        if (not line.startswith("  ") or line.startswith("    ")
                or line.startswith("  … (+")):
            continue
        for prefix in ("  crashed cells: ", "  unresolved names: "):
            if line.startswith(prefix):
                listed = line[len(prefix):].split(", ")
                total += sum(1 for item in listed
                             if not item.startswith("… (+"))
                break
        else:
            total += 1
    return total


ROW_COUNTERS = {
    "read_file": _read_file_rows,
    "find_cells": _rows_at_the_row_indent,
    "explain_number": _rows_at_any_indent,
    "kpi_breakdown": _kpi_breakdown_rows,
    "audit_file": _audit_file_rows,
}


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_shown_is_the_number_of_rows_the_render_actually_put_on_the_page(
        name, args, value):
    counted = ROW_COUNTERS[name](_spec(name).render(args, value))
    assert _continuation(name, args, value)["shown"] == counted


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_shown_still_matches_the_render_when_every_list_is_a_hundred_times_longer(
        name, args, value):
    """The caps are what ``shown`` has to track, and they only fire on a big payload.

    The same blow-up the render's own bound test uses, so both exercise one shape:
    every list in the payload multiplied a hundredfold.
    """
    def blow_up(node):
        if isinstance(node, dict):
            return {k: blow_up(v) for k, v in node.items()}
        if isinstance(node, list):
            return [blow_up(x) for x in node] * 100
        return node

    huge = blow_up(copy.deepcopy(value))
    descriptor = tool_spec.assert_pure_continuation(_spec(name), args, huge)
    assert descriptor is not None, f"{name} lost every cap it declares"
    assert descriptor["shown"] == ROW_COUNTERS[name](_spec(name).render(args, huge))
    assert descriptor["basis"] in ("capped_by_limit", "early_stopped")


# ── an argument nobody advertises is an argument nobody can send ──────────────

@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_a_next_arg_names_an_argument_the_tool_advertises(name, args, value):
    """Measured while writing this: 0 of the 26 advertised input schemas has an
    ``offset``, so "use offset=13 to continue" would name an argument that does not
    exist on every one of them. These five advertise ``limit`` (find_cells),
    ``depth`` (explain_number) and ``max_groups``/``max_rows`` (kpi_breakdown);
    ``read_file`` and ``audit_file`` advertise only ``file_path``, which chooses a
    workbook and not a number of rows."""
    spec = _spec(name)
    descriptor = _continuation(name, args, value)
    if descriptor is None or descriptor.get("next_arg") is None:
        return
    assert descriptor["next_arg"]["name"] in spec.parameters["properties"]


@pytest.mark.parametrize("name", ("read_file", "audit_file"))
def test_the_two_tools_with_no_row_argument_never_offer_one(name):
    """``file_path`` is the only thing either advertises, and it selects a workbook.

    Checked over the golden AND over a payload with every list blown up, because
    the branch that would invent one is the truncating branch.
    """
    assert set(_spec(name).parameters["properties"]) == {"file_path"}
    value = next(v for n, _a, v in ALL_CASES if n == name)

    def blow_up(node):
        if isinstance(node, dict):
            return {k: blow_up(v) for k, v in node.items()}
        if isinstance(node, list):
            return [blow_up(x) for x in node] * 100
        return node

    for payload in (value, blow_up(copy.deepcopy(value))):
        descriptor = _continuation(name, {}, payload)
        assert descriptor is None or descriptor["next_arg"] is None


# ── the borrowed constants, pinned against the producers that own them ────────

def test_the_producer_ceilings_this_module_copies_are_still_the_producers():
    """Four limits belong to other modules and are copied into ``file_reading``.

    A copy nobody checks is a fifth place for a limit to drift to, so each is
    asserted against its real definition rather than trusted. If one of these fails,
    the fix is the constant in ``file_reading.py`` — not this assertion.
    """
    from app import derivation, toolkit

    assert file_reading._EXPLAIN_NODE_CAP == derivation._NODE_CAP
    assert file_reading._EXECUTOR_ROWS == toolkit._MAX_ROWS
    assert file_reading._BREAKDOWN_MAX_GROUPS_ARG == toolkit._BREAKDOWN_GROUPS
    assert file_reading._BREAKDOWN_MAX_ROWS_ARG == toolkit._BREAKDOWN_ROWS


def test_the_deepest_walk_a_next_arg_may_ask_for_is_the_one_the_model_is_offered():
    """``_EXPLAIN_MAX_DEPTH`` is what ``explain_number`` advertises, and the
    advertised description is what the model reads before choosing a value. A
    ``next_arg`` past it would be clamped away by ``toolkit.explain_number``'s own
    ``min(int(...), 12)``, and the model would have been told to ask for something
    it cannot have."""
    described = _spec("explain_number").parameters["properties"]["depth"]["description"]
    assert f"1-{file_reading._EXPLAIN_MAX_DEPTH}" in described


# ── read_file: the only producer here that slices nothing ─────────────────────

def test_read_file_can_prove_completeness_because_its_executor_slices_nothing():
    descriptor = _continuation("read_file", {}, READ_FILE_VALUE)
    assert descriptor["basis"] == "complete"
    assert descriptor["total"] == descriptor["shown"] == 15
    # 5 KPI rows + 1 catalogue selection + 9 sheet names, each countable in the
    # payload — no field of `read_file`'s is a count of survivors.
    assert len(READ_FILE_VALUE["kpis"]) == 5
    assert len(READ_FILE_VALUE["active_selections"]) == 1
    assert len(READ_FILE_VALUE["sheets"]) == 9


def test_read_file_reports_the_cut_when_its_own_sheet_cap_fires():
    """The cap sits above the reference workbook's ~40 sheets on purpose, so this is
    the only way to see it fire — and a cap that only holds while the producer
    behaves is not a cap."""
    value = copy.deepcopy(READ_FILE_VALUE)
    value["sheets"] = [f"Sheet{i}" for i in range(200)]
    descriptor = _continuation("read_file", {}, value)
    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["total"] == 5 + 1 + 200
    assert descriptor["shown"] == 5 + 1 + file_reading._READ_FILE_SHEETS


def test_read_file_counts_no_rows_when_the_sheet_graph_did_not_resolve():
    """``sheets: null`` is ``sheet_meta`` failing for the session. There are no sheet
    rows and none were lost — reporting a cut there would be a loss the payload does
    not describe."""
    value = copy.deepcopy(READ_FILE_VALUE)
    value["sheets"] = None
    assert _continuation("read_file", {}, value) == {
        "shown": 6, "total": 6, "basis": "complete",
        "scanned": None, "next_arg": None}


# ── find_cells: the tool that already got this right ──────────────────────────

def test_find_cells_at_412_matches_states_412_as_a_real_total():
    """``412 >= 4000`` is False, so ``scan_capped`` is False and 412 is the whole
    answer, not a floor. Written down because it is easy to "fix" into a hedge."""
    value = copy.deepcopy(FIND_CELLS_VALUE)
    value["match_count"] = 412
    descriptor = _continuation("find_cells", {}, value)
    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["total"] == 412


def test_find_cells_above_the_scan_cap_states_no_total_and_says_how_far_it_got():
    """Past ``toolkit._FIND_CELLS_SCAN`` the scan breaks, so ``match_count`` is a
    FLOOR. The render already calls it one; the descriptor must not publish it as a
    total in the next breath."""
    value = copy.deepcopy(FIND_CELLS_VALUE)
    value["scan_capped"] = True
    value["match_count"] = 4000
    descriptor = _continuation("find_cells", {}, value)
    assert descriptor["basis"] == "early_stopped"
    assert descriptor["total"] is None
    assert descriptor["scanned"] == 4000
    assert "FLOOR" in _spec("find_cells").render({}, value)


def test_find_cells_offers_a_bigger_limit_only_when_a_bigger_limit_would_show_more():
    """The render shows at most ``_FIND_CELLS_ROWS`` rows. Once the payload already
    carries that many, a larger ``limit`` buys citable refs and not one line of
    text — and an argument that changes nothing the reader sees is a false promise.
    """
    assert _continuation("find_cells", {}, FIND_CELLS_VALUE)["next_arg"] == {
        "name": "limit", "value": file_reading._FIND_CELLS_ROWS}

    full = copy.deepcopy(FIND_CELLS_VALUE)
    full["cells"] = (full["cells"] * 10)[:40]
    full["returned"] = 40
    full["truncated"] = True
    descriptor = _continuation("find_cells", {}, full)
    assert descriptor["next_arg"] is None
    assert descriptor["shown"] == file_reading._FIND_CELLS_ROWS


def test_find_cells_says_complete_when_it_returned_every_match():
    value = copy.deepcopy(FIND_CELLS_VALUE)
    value["match_count"] = 4
    value["truncated"] = False
    assert _continuation("find_cells", {}, value) == {
        "shown": 4, "total": 4, "basis": "complete",
        "scanned": None, "next_arg": None}


# ── explain_number: a layer-local truncation is not a global total ────────────

def test_explain_number_never_sums_the_layer_truncations_into_a_global_total():
    """``truncated`` reads ``showed 24 of 61`` and every number in it is honest about
    ONE layer. ``derivation.derive`` never enumerates what it did not walk into, so
    the size of the cone is a quantity nobody measured — and 61, or any sum built
    from it, must not appear as this result's total."""
    descriptor = _continuation("explain_number", {"coordinate": "Verification!I36"},
                               EXPLAIN_NUMBER_VALUE)
    assert descriptor["basis"] == "early_stopped"
    assert descriptor["total"] is None
    assert descriptor["scanned"] == EXPLAIN_NUMBER_VALUE["stats"]["node_count"] == 23
    assert EXPLAIN_NUMBER_VALUE["truncated"][0]["total"] == 61


def _whole_walk() -> dict:
    """``EXPLAIN_NUMBER_VALUE`` with a walk that ran out rather than being cut.

    ``node_count`` equals the chain's own length — what ``narrate`` emits when it
    dropped nothing — and ``depth_reached`` is short of ``depth_limit``.
    """
    value = copy.deepcopy(EXPLAIN_NUMBER_VALUE)
    value["truncated"] = []
    value["stats"] = {"node_count": 6, "edge_count": 5, "depth_reached": 3,
                      "input_count": 3, "depth_limit": 6}
    return value


def test_explain_number_can_be_complete_when_the_walk_ran_out_on_its_own():
    # 6 chain lines + 0 truncations + 3 inputs + 1 boundary + 2 collapsed ranges.
    # 11 before U1-A: the boundary row is the one added, and it is `complete`
    # because the render shows every one of them.
    assert _continuation("explain_number", {}, _whole_walk()) == {
        "shown": 12, "total": 12, "basis": "complete",
        "scanned": None, "next_arg": None}


def test_explain_number_sees_a_narrator_that_dropped_lines_no_field_flags():
    """``derivation.narrate`` caps each layer at 12 lines and records nothing when it
    does. ``stats.node_count`` is the number of lines a full narration would have
    produced, so ``len(chain) < node_count`` is the only visible trace of it —
    without which a shortened chain reads as a complete derivation."""
    value = _whole_walk()
    value["stats"]["node_count"] = 20
    descriptor = _continuation("explain_number", {}, value)
    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["total"] == 20 + 0 + 3 + 1 + 2  # + the one boundary row


def test_explain_number_offers_more_depth_only_when_depth_is_what_stopped_it():
    """A layer cut is not answered by a deeper walk: more depth does not widen a
    layer. Only the depth ceiling is, and only while there is ceiling left."""
    hit = _whole_walk()
    hit["stats"]["depth_reached"] = 6
    assert _continuation("explain_number", {}, hit)["next_arg"] == {
        "name": "depth", "value": file_reading._EXPLAIN_MAX_DEPTH}

    at_ceiling = _whole_walk()
    at_ceiling["stats"]["depth_reached"] = 12
    at_ceiling["stats"]["depth_limit"] = 12
    assert _continuation("explain_number", {"depth": 12},
                         at_ceiling)["next_arg"] is None

    assert _continuation("explain_number", {},
                         EXPLAIN_NUMBER_VALUE)["next_arg"] is None


def test_explain_number_treats_the_node_cap_as_a_stop_and_not_as_a_finish():
    """``derivation._NODE_CAP`` ends the walk with the frontier still populated. It
    flags nothing, so a chain at the cap would otherwise read as the whole cone."""
    value = _whole_walk()
    value["stats"]["node_count"] = file_reading._EXPLAIN_NODE_CAP
    descriptor = _continuation("explain_number", {}, value)
    assert descriptor["basis"] == "early_stopped"
    assert descriptor["scanned"] == file_reading._EXPLAIN_NODE_CAP
    assert descriptor["total"] is None


# ── kpi_breakdown: group_count counts survivors, so it is read with care ──────

def test_kpi_breakdown_states_a_total_only_when_max_groups_provably_did_not_cut():
    """``kpi_breakdown.kpi_breakdown`` writes ``kept = kept[:max_groups]`` and
    ``toolkit`` then publishes ``group_count = len(totals)`` — the tables that got
    through that cut. The slice can only have fired at the caller's own ceiling, so
    ``group_count < max_groups`` is the proof that the figure is a real count."""
    below = _continuation("kpi_breakdown", {"kpi": "specific_heating_demand"},
                          KPI_BREAKDOWN_VALUE)
    assert KPI_BREAKDOWN_VALUE["group_count"] == 3
    assert 3 < file_reading._BREAKDOWN_MAX_GROUPS_ARG
    assert below["total"] == 35

    at_ceiling = _continuation("kpi_breakdown", {"max_groups": 3},
                               KPI_BREAKDOWN_VALUE)
    assert at_ceiling["total"] is None, (
        "group_count reached the ceiling the caller asked for, so it counts "
        "survivors and nobody counted the tables it cut")
    assert at_ceiling["next_arg"] == {
        "name": "max_groups", "value": file_reading._BREAKDOWN_MAX_GROUPS_ARG}


def test_kpi_breakdown_row_totals_come_from_the_snapshot_not_from_the_rows_left():
    """``totals`` is snapshotted before ``_fit_groups`` drops whole tables, so it
    still carries the ``row_count`` of a table the payload no longer holds. This
    golden is exactly that case: three tables found, two survived."""
    assert len(KPI_BREAKDOWN_VALUE["totals"]) == 3
    assert len(KPI_BREAKDOWN_VALUE["groups"]) == 2
    rows = sum(t["row_count"] for t in KPI_BREAKDOWN_VALUE["totals"])
    assert rows == 29
    assert _continuation("kpi_breakdown", {},
                         KPI_BREAKDOWN_VALUE)["total"] == 3 + 3 + rows


def test_kpi_breakdown_never_claims_completeness_at_all():
    """Its walk stops at ``kpi_breakdown.NODE_CAP`` and reports that only as an
    English sentence in ``notes``. A descriptor built by string-matching prose breaks
    the day somebody rewords a note, so when nothing observable was cut this asserts
    nothing at all: no descriptor, no key, no claim."""
    value = copy.deepcopy(KPI_BREAKDOWN_VALUE)
    value["group_count"] = 2
    value["totals"] = [{"coordinate": "Heating!K30", "row_count": 3},
                       {"coordinate": "Heating!K44", "row_count": 2}]
    for group in value["groups"]:
        group.pop("truncated", None)
        group.pop("omitted_total", None)
        group["row_count"] = len(group["contributors"])
    assert _continuation("kpi_breakdown", {}, value) is None

    for name, args, payload in ALL_CASES:
        if name == "kpi_breakdown":
            got = _continuation(name, args, payload)
            assert got is None or got["basis"] != "complete"


def test_kpi_breakdown_prefers_the_missing_table_over_the_missing_rows():
    """A missing TABLE loses a whole category of contribution, while missing rows
    lose the tail of one the reader can already see — and ``totals`` still names the
    missing table, so the model knows what it is asking for."""
    descriptor = _continuation("kpi_breakdown", {"max_groups": 2, "max_rows": 4},
                               KPI_BREAKDOWN_VALUE)
    assert descriptor["next_arg"]["name"] == "max_groups"

    rows_only = copy.deepcopy(KPI_BREAKDOWN_VALUE)
    rows_only["group_count"] = 2
    rows_only["totals"] = rows_only["totals"][:2]
    assert _continuation("kpi_breakdown", {"max_rows": 4}, rows_only)["next_arg"] == {
        "name": "max_rows", "value": file_reading._BREAKDOWN_MAX_ROWS_ARG}


def test_kpi_breakdown_reads_a_zero_max_groups_the_way_the_executor_does():
    """``toolkit`` reads it as ``int(args.get("max_groups") or 4)``, so a 0 and an
    absent argument both mean 4. A continuation that took 0 literally would decide a
    slice had fired when it had not, and would suppress a total it could state."""
    for args in ({}, {"max_groups": 0}, {"max_groups": None}, {"max_groups": 99}):
        assert _continuation("kpi_breakdown", args,
                             KPI_BREAKDOWN_VALUE)["total"] == 35


# ── audit_file: five lists, five different answers to "how many?" ─────────────

def test_audit_file_takes_the_dormant_total_from_the_count_not_from_the_list():
    """41 dormant terms exist and 2 are in the payload. The list length is the one
    number that must never become the total here."""
    descriptor = _continuation("audit_file", {}, AUDIT_FILE_VALUE)
    assert AUDIT_FILE_VALUE["dormant_term_count"] == 41
    assert len(AUDIT_FILE_VALUE["dormant_terms"]) == 2
    assert descriptor["total"] == 46 and descriptor["shown"] == 7


def test_audit_file_states_no_total_for_findings_the_executor_may_have_sliced():
    """``toolkit.audit_file`` slices ``rule_findings`` to ``_MAX_ROWS`` and carries no
    count — ``error_scanner.scan_file`` returns a ``finding_count`` and it is
    dropped. So a list AT that length may be a slice of any size and its population
    is unknowable; below it, the slice provably did not fire."""
    at_the_slice = copy.deepcopy(AUDIT_FILE_VALUE)
    at_the_slice["rule_findings"] = [
        {**AUDIT_FILE_VALUE["rule_findings"][0], "id": f"E{i:02d}"}
        for i in range(file_reading._EXECUTOR_ROWS)]
    descriptor = _continuation("audit_file", {}, at_the_slice)
    assert descriptor["total"] is None
    assert descriptor["basis"] == "capped_by_limit", (
        "the render showed 20 of the 25 in hand, which is a cut whatever the "
        "population turns out to be")

    below = copy.deepcopy(at_the_slice)
    below["rule_findings"] = below["rule_findings"][:file_reading._EXECUTOR_ROWS - 1]
    assert _continuation("audit_file", {}, below)["total"] == 0 + 0 + 2 + 41 + 24


def test_audit_file_counts_the_cycles_now_that_the_producer_takes_a_census():
    """This test used to assert the OPPOSITE, and was right to.

    ``phpp_bridge.detect_cycles`` returned ``nx.find_cycle``'s first cycle and
    stopped, so a non-empty list was one example whose population was unknowable
    and this descriptor refused to publish ``len(cycles)`` as a total. That
    refusal protected the descriptor and nothing else: the same false number
    went on reaching the Briefing's integrity tile, the audit card, the E02 rule
    and ``read_file``'s model-facing render. Measured on the reference workbook,
    **19 independent cycles were reported as 1**.

    The producer is a census now — one entry per strongly connected component
    plus one per self-loop — and nothing slices the list on the way here, so the
    length IS the total. `_AUDIT_CYCLES` stays a render ceiling.
    """
    with_cycles = copy.deepcopy(AUDIT_FILE_VALUE)
    with_cycles["cycles"] = [
        {"cells": [f"A!B{i}", f"A!B{i + 1}"], "length": 2} for i in range(0, 12, 2)
    ]
    d = _continuation("audit_file", {}, with_cycles)
    assert d["total"] == 46 + 6, "six real cycles must reach the total"
    # Shown is capped by the render ceiling; the total is not.
    assert d["shown"] == 2 + 2 + 3 + min(6, file_reading._AUDIT_CYCLES)

    # An empty list is still a real zero: the graph was tested acyclic.
    assert AUDIT_FILE_VALUE["cycles"] == []
    assert _continuation("audit_file", {}, AUDIT_FILE_VALUE)["total"] == 46


def test_audit_file_keeps_the_crashed_and_unresolved_totals_across_two_slices():
    """Both lists are cut twice — ``phpp_brain.query``'s ``integrity`` branch and
    then ``toolkit._MAX_ROWS`` — and the workbook's own counts ride along beside
    them, so the total survives both."""
    value = copy.deepcopy(AUDIT_FILE_VALUE)
    value["crashed"] = 900
    value["crashed_cells"] = [f"A!B{i}" for i in range(file_reading._EXECUTOR_ROWS)]
    value["unresolved"] = 77
    descriptor = _continuation("audit_file", {}, value)
    assert descriptor["total"] == 0 + 900 + 77 + 41 + 3
    assert descriptor["shown"] == 0 + file_reading._AUDIT_CELL_LIST + 2 + 2 + 3


def test_a_sound_workbook_is_complete_and_says_so():
    value = {"file": "clean.xlsx", "cycles": [], "crashed": 0, "crashed_cells": [],
             "unresolved": 0, "unresolved_names": [], "dormant_terms": [],
             "dormant_term_count": 0, "dormant_note": None, "rule_findings": [],
             "verdict": "sound"}
    tool_spec.assert_conforms(_spec("audit_file"), value)
    assert _continuation("audit_file", {}, value) == {
        "shown": 0, "total": 0, "basis": "complete",
        "scanned": None, "next_arg": None}


# ── properties that hold for every continuation in the group ──────────────────

@pytest.mark.parametrize("name", GROUP)
def test_a_degenerate_payload_produces_a_continuation_rather_than_raising(name):
    """A continuation that raises costs the note; one that raises where a render
    would not is worse, because the render is what the model was waiting for.
    ``continuation_for`` swallows it in production, so this asserts that the
    callable itself never gets there."""
    spec = _spec(name)
    for value in ({}, None, [], "", {"unexpected": object()},
                  {"kpis": None, "cells": None, "chain": None, "groups": None,
                   "rule_findings": None, "stats": None, "totals": None}):
        for args in ({}, None, [], {"limit": "twenty"}, {"max_groups": "all"},
                     {"depth": None}):
            descriptor = spec.continuation(args, value)
            assert descriptor is None or tool_spec.check_continuation(
                spec, descriptor) == []


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_a_total_is_never_below_what_is_already_on_the_page(name, args, value):
    """``population >= present >= shown`` holds termwise by construction, so the sum
    does too. Asserted over the goldens and over payloads whose lists were made
    longer than every cap, because that is where two counts come apart."""
    def stretch(node, factor):
        if isinstance(node, dict):
            return {k: stretch(v, factor) for k, v in node.items()}
        if isinstance(node, list):
            return [stretch(x, factor) for x in node] * factor
        return node

    for factor in (1, 3, 50):
        descriptor = _continuation(name, args, stretch(copy.deepcopy(value), factor))
        if descriptor is None:
            continue
        assert descriptor["shown"] >= 0
        if descriptor["total"] is not None:
            assert descriptor["total"] >= descriptor["shown"]


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_early_stopped_never_carries_a_total_and_always_carries_a_scan(
        name, args, value):
    """The rule the contract enforces, asserted against the real descriptors rather
    than a constructed one: a producer that stopped walking never counted the rest,
    and "I stopped" without "after how much" is not a measurement."""
    for payload in (value, {**copy.deepcopy(value), "scan_capped": True}):
        descriptor = _continuation(name, args, payload)
        if descriptor is None or descriptor["basis"] != "early_stopped":
            continue
        assert descriptor["total"] is None
        assert isinstance(descriptor["scanned"], int)
        assert descriptor["scanned"] >= 0


@pytest.mark.parametrize("name,args,value", ALL_CASES, ids=[c[0] for c in ALL_CASES])
def test_a_continuation_reads_its_arguments_without_writing_to_them(name, args, value):
    """``continuation`` is pure in exactly the sense ``render`` is. The harness runs
    it three times, one of them on an equal-but-distinct payload, and refuses a
    descriptor that violates its own contract."""
    tool_spec.assert_pure_continuation(_spec(name), args, value)


# ── the card: which client view each payload belongs in ───────────────────────
#
# `ToolSpec.presentation_meta` returns `{"card": ...}` and `events.tool_result`
# puts it on the wire as an additive, optional key. Wave 3's frozen contract: an
# absent, unrecognised or malformed card falls back to `generic` rather than
# throwing, and the vocabulary is the seven in `events.CardKind`.

#: The pin — the ONE place this group's expected mapping is written down, in the
#: same spirit as the golden strings above. Every test below reads the card out of
#: the SPEC and compares it here, rather than restating it; a tool absent from this
#: table must declare no `presentation_meta` at all.
#:
#: `kpi_breakdown -> "kpis"` is the vocabulary's own reading: `events.CardKind`
#: annotates that member "a KPI table with limits and verdicts — kpi_breakdown".
CARD_BY_TOOL: dict = {"kpi_breakdown": "kpis", "find_cells": "cells",
                      "audit_file": "findings"}

CARD_CASES = tuple(case for case in ALL_CASES if case[0] in CARD_BY_TOOL)
CARD_IDS = [case[0] for case in CARD_CASES]

#: The client's structured-view registry, read as TEXT. A Python test cannot
#: import TSX, and shelling out to the frontend's own tooling would make the
#: backend gate depend on `node_modules` being installed; so these tests parse the
#: source. The parse is asserted rather than assumed — see `_tool_views`.
TOOL_RESULT_VIEW = (pathlib.Path(__file__).resolve().parents[2]
                    / "web" / "src" / "components" / "ToolResultView.tsx")


def _tool_views() -> dict:
    """``TOOL_VIEWS`` from ``ToolResultView.tsx``, as ``{tool name: component}``.

    Fails loudly when the literal stops being findable. A regex over source that
    quietly matched nothing would turn every assertion below into a tautology over
    an empty dict — a gate that cannot fail, which is the shape CLAUDE.md records
    the old CI RAG job having (``continue-on-error: true``, green while failing).
    """
    source = TOOL_RESULT_VIEW.read_text(encoding="utf-8")
    literal = re.search(r"const TOOL_VIEWS\b[^=]*=\s*\{(?P<body>.*?)\n\};",
                        source, re.S)
    assert literal is not None, (
        f"{TOOL_RESULT_VIEW} no longer declares a TOOL_VIEWS object literal this "
        "test can read; until that is repaired the card-has-a-view check below "
        "asserts nothing")
    entries = dict(re.findall(r"^\s*(\w+)\s*:\s*(\w+)\s*,\s*$",
                              literal.group("body"), re.M))
    assert entries, f"{TOOL_RESULT_VIEW}: TOOL_VIEWS parsed as empty — see above"
    return entries


def _view_for(name: str, card=None):
    """The component the client would reach for this result, under EITHER keying.

    ``TOOL_VIEWS`` is keyed by TOOL NAME today — ``ToolActivity.tsx:48`` gates on
    ``hasStructuredView(call.name)`` and passes ``call.name`` — and Wave 3's frozen
    contract moves that dispatch onto the ``card`` the producer declares. Both keys
    are accepted here deliberately. What these tests assert is that a declared card
    HAS a view, and that link is intact under either domain; pinning the domain
    itself would turn this backend file red the moment the frontend does exactly
    what it was asked to do — in a file whose writer cannot edit this one.
    """
    views = _tool_views()
    return views.get(name) or (views.get(card) if card else None)


def test_the_client_view_registry_is_readable_and_holds_the_components_it_does():
    """The parse itself, pinned once, so a failure below is never ambiguous.

    Pinned on the VALUES, measured 2026-09-01 by ``sed -n
    '/const TOOL_VIEWS/,/^};/p' web/src/components/ToolResultView.tsx``. The
    component set is the half that means "these payloads have a view", and it
    fails — correctly — when a view is added or lost. It did, on both counts:

    * ``ComplianceView`` is new. ``compliance`` had been one of the card kinds
      since the vocabulary was frozen and named NOTHING, which is why
      ``check_compliance`` — the tool that says whether a building passes —
      rendered as a JSON dump.
    * ``RecalcView`` is new, and ``ChangePlanView`` moved off ``recalc`` to make
      room for it. ``recalc`` is glossed as "a measured before/after from a real
      recalculation"; it had been pointing at a view that renders plan steps, and
      the two tools that ARE that measurement had no card at all.

    The KEY half is deliberately not pinned; see :func:`_view_for`.
    """
    views = _tool_views()
    assert set(views.values()) == {
        "KpiBreakdownView", "ChangePlanView", "ComponentOptionsView",
        "TraceImpactView", "ReadResultView", "ComplianceView", "RecalcView",
        # 2026-09-01: the three that took 7 of the 19 tools which reached the
        # reader as a raw-JSON `<pre>` clipped at 200 px. `CellsView` has five
        # producers, `PassagesView` and `FindingsView` one each — and the two
        # singles earn their place on what the reader cannot otherwise see:
        # whether the corpus actually answered (grounding is a dict, so the
        # collapsed line cannot reach it), and `audit_file`'s own verdict (last
        # of eleven keys, and past the client's 2,000-character slice).
        "CellsView", "PassagesView", "FindingsView",
        # `run` — work that has started, which is not an answer. The first
        # payload in the registry with a job id and no numbers in it.
        "RunView",
        # `submission` — whether a certifier would ACCEPT the evidence, which is
        # not whether the numbers meet the limits (`compliance`). Added because
        # its producer had begun ordering its own return dict around the
        # client's 2,000-character raw-JSON slice.
        "SubmissionView",
        "WebResultsView",
    }
    assert len(views) == 13, f"TOOL_VIEWS keys and components disagree: {views}"


@pytest.mark.parametrize("name", GROUP)
def test_a_card_is_declared_exactly_where_the_client_has_a_view(name):
    """Declaration and view stand or fall together, measured against the TSX.

    Both directions are asserted, and each catches a real defect. A card with NO
    view is the "in the Set, missing from the switch" failure ``ToolResultView.tsx``
    records in its own docstring: the client committed a bordered panel and then
    rendered ``null`` into it, so the user opened an empty box. A view with no card
    is the other half — the client keeps dispatching on the tool NAME and nothing
    breaks today, but the payload's own producer has stopped saying where it
    belongs, which is the whole point of moving the decision to the wire.

    Of this group's five, THREE may declare one as of 2026-09-01:
    ``kpi_breakdown`` (``kpis``), ``find_cells`` (``cells``) and ``audit_file``
    (``findings``).

    ``read_file`` and ``explain_number`` deliberately do NOT, and the reason is
    worth keeping because both look like obvious candidates. Each already has a
    purpose-built renderer reached through the SAME executor: ``GET
    /files/{id}/briefing`` IS ``_inspect("read_file", …)`` (``main.py:3740``) and
    ``Briefing.tsx`` draws it; ``GET /files/{id}/cell`` IS
    ``_inspect("explain_number", …)`` and ``CellInspector.tsx`` draws that. Routing
    them into an existing card would mean a shape-BRANCH inside a component built
    for another payload, and both of those components have a measured false-text
    failure mode when the branch guesses wrong — ``KpiBreakdownView`` renders "No
    contributor table for this KPI." over ``read_file``'s nine measured KPIs, and
    ``TraceImpactView`` renders "No Passive House KPI is reachable…" over a real
    39-step derivation. A confident false sentence is worse than the raw JSON it
    replaces. If either is ever given a card the kinds are ``briefing`` and
    ``derivation``, extracted from the components that already draw them.
    """
    spec = _spec(name)
    has_view = _view_for(name, CARD_BY_TOOL.get(name)) is not None
    assert (spec.presentation_meta is not None) == has_view, (
        f"{name}: presentation_meta declared={spec.presentation_meta is not None} "
        f"but a client view exists={has_view}")
    assert (name in CARD_BY_TOOL) == has_view, (
        f"{name}: CARD_BY_TOOL and ToolResultView.tsx disagree about whether this "
        "tool has a view")


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_every_card_this_group_declares_has_a_component_behind_it(name, args, value):
    """The whole chain to a rendered pixel, not just the registry key.

    The card is read out of the SPEC, not out of ``CARD_BY_TOOL``, so this test
    fails on a card the client cannot serve even if the pin above was updated to
    match the mistake. ``_view_for`` resolves it under either key domain; the
    second step — the component that entry names is really DECLARED in the file —
    is the one that catches the recorded defect, whose shape was a registered name
    resolving to nothing and rendering ``null`` into a committed panel.

    Measured 2026-08-30: ``web/src/lib/types.ts`` declares
    ``card?: CardKind | (string & {})`` and nothing in ``web/src`` dispatches on it
    yet, so today the resolution is by tool name.
    """
    card = _spec(name).presentation_meta(args, value)["card"]
    component = _view_for(name, card)
    assert component, (
        f"{name} declares card {card!r} and ToolResultView.tsx has no view under "
        f"either {name!r} or {card!r} — the client would render it raw")
    source = TOOL_RESULT_VIEW.read_text(encoding="utf-8")
    assert re.search(rf"^function {re.escape(component)}\b", source, re.M), (
        f"{name} -> {component} is registered in TOOL_VIEWS but {component} is not "
        f"declared in {TOOL_RESULT_VIEW.name}")


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_the_card_is_the_value_pinned_here_and_carries_nothing_else(name, args, value):
    """Equality against the whole dict, not ``meta["card"]``.

    A second key would be written on every result of this tool and read by no one —
    ``events.tool_result`` looks at ``card`` and nothing else — which is the
    ``usage_json`` failure CLAUDE.md records twice. If a second presentation fact is
    ever wanted, it gets a consumer first and this pin second.
    """
    assert _spec(name).presentation_meta(args, value) == {"card": CARD_BY_TOOL[name]}


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_the_card_is_one_of_the_seven_and_survives_the_emitter(name, args, value):
    """Membership AND the round trip, because only the second one is the promise.

    ``events.tool_result`` drops a card outside ``CARD_KINDS`` and logs a warning,
    so a typo here does not raise anywhere — it silently becomes ``generic``, which
    is a bug nobody would ever see. Emitting the real card through the real
    constructor is what makes that typo a red gate instead of a shrug.
    """
    card = _spec(name).presentation_meta(args, value)["card"]
    assert card in events.CARD_KINDS, (
        f"{name}: {card!r} is not one of {sorted(events.CARD_KINDS)} — "
        "events.tool_result would drop it and the client would render generic")
    emitted = events.tool_result("call-1", name, ok=True, data=value,
                                 summary="", card=card)
    assert emitted["card"] == card


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_the_card_holds_the_harness_purity_rule_on_shapes_the_golden_lacks(
        name, args, value):
    """``assert_pure_render`` is the harness; this widens what it is run over.

    It already checks ``presentation_meta`` returns a dict, mutates neither input
    (compared against a deep snapshot, key order included) and is deterministic
    across two calls — ``tool_spec.py:1304-1313`` — and the golden test above routes
    the golden payload through it. What the golden cannot cover is the degenerate
    shape: a card that consulted a payload it was not handed would raise on ``None``
    and cost the model a result. The payloads here stay JSON-shaped because the
    harness compares inputs with ``_first_difference``, which reports a sentinel
    ``object()`` as mutated on the deep copy where it never was.
    """
    for payload in (value, {}, None, [], "", 0,
                    {"target": None, "groups": None, "totals": None},
                    {"groups": [], "totals": [], "group_count": 0}):
        for call_args in (args, {}, None, [], {"kpi": None}, {"max_groups": "all"}):
            tool_spec.assert_pure_render(_spec(name), call_args, payload)


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_the_card_is_a_function_of_its_arguments_not_of_their_identity(
        name, args, value):
    """The one purity property the shared harness does not check for a card.

    Read at the line: ``assert_pure_render`` calls ``render`` a THIRD time on
    independently-constructed equal objects (``tool_spec.py:1300``) — the call that
    catches a memo keyed on ``id(value)`` — but calls ``presentation_meta`` only
    twice, both times on the SAME objects (``:1304-1313``). So a card memoised on
    object identity would pass the harness. Supplemented here rather than repaired
    there: ``app/tool_spec.py`` is not this unit's file to write, and the gap is
    reported with this unit so the harness can be closed by whoever owns it.

    ``is not`` is asserted too: a module-level dict returned by reference is a
    contract every caller shares and any caller can rewrite.
    """
    spec = _spec(name)
    first = spec.presentation_meta(args, value)
    second = spec.presentation_meta(copy.deepcopy(args), copy.deepcopy(value))
    assert first == second
    assert first is not second


@pytest.mark.parametrize("name,args,value", CARD_CASES, ids=CARD_IDS)
def test_a_presentation_meta_can_never_cost_the_call_that_produced_the_numbers(
        name, args, value):
    """Two halves: the shipped card never raises, and a raising one is survivable.

    The second half is asserted against a spec built from THIS one
    (``dataclasses.replace``, so ``parameters``, ``output_schema``, ``render`` and
    the continuation are the live objects) rather than a synthetic stand-in,
    because what is being checked is that this tool's own plumbing degrades to
    ``{}``. A non-dict return degrades the same way.

    The first half is the one that matters in production: hostile shapes, including
    a bare ``object()`` the harness above cannot be handed, straight into the real
    callable. ``kpi_breakdown`` is advertised at 35-60 s of graph walk; a garnish
    that raised on an unexpected payload would throw that away.
    """
    spec = _spec(name)

    def boom(call_args, payload):
        raise RuntimeError("presentation is not worth a measurement")

    assert tool_spec.presentation_meta_for(
        dataclasses.replace(spec, presentation_meta=boom), args, value) == {}
    assert tool_spec.presentation_meta_for(
        dataclasses.replace(spec, presentation_meta=lambda a, v: ["kpis"]),
        args, value) == {}

    expected = {"card": CARD_BY_TOOL[name]}
    for payload in (value, None, [], "", 0, object(), {"groups": object()},
                    {"totals": [object()]}):
        for call_args in (args, None, [], "", object(), {"kpi": object()}):
            assert spec.presentation_meta(call_args, payload) == expected
            assert tool_spec.presentation_meta_for(
                spec, call_args, payload) == expected
