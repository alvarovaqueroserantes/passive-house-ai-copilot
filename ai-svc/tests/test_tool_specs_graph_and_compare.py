"""Golden payloads for the five graph tools and the two comparison tools.

**The payloads are BUILT BY THE PRODUCERS, not typed out.** Five of the seven
goldens below are what ``app/harness/graph_tools.py``'s own executors return for a
fake graph, and ``compare_files``'s is what ``derivation.diff_graphs`` really
builds for two of them. A golden payload the executor cannot produce demonstrates
nothing about the contract it claims to demonstrate — it only proves that the
schema matches the fixture. ``list_component_options`` is the one exception and
says so where it is defined: its executor needs a compiled workbook with data
validations, which no unit test has.

Each tool gets one byte-for-byte golden through ``tool_spec.assert_render_matches``
— which checks conformance, then purity (three calls, one of them on an equal but
distinct value, plus a mutation check after the first), then the exact bytes.

The property tests after them are the four rulings this module's renders rest on:
a number is quoted, never reformatted; a formula is omitted whole rather than cut
through a constant; ``search_nodes`` never states a total nobody measured; and
``ranked_by_u`` survives a budget the 84-name option list does not — the failure
CLAUDE.md records for 2026-08-23.
"""
from __future__ import annotations

import copy
import pathlib

import pytest

from app import derivation, tool_schemas, tool_spec, toolkit
from app.harness import graph_tools as gt
from app.tool_spec import (assert_pure_continuation, assert_pure_render,
                           assert_render_matches, check_schema, validate)
from app.tool_specs import graph_and_compare as gac

# The registry is filled by importing the package; `get()` below reads the live
# one, which is what production reads.
tool_spec.load_specs()


# ── the fake graph the five graph goldens are produced from ──────────────────
#
# Shaped like the real EN V10.6 workbook rather than like a minimal fixture:
# PHPP taxonomies, two German named ranges (all 2,216 defined names in the
# English V10.6 file are German — CLAUDE.md), the recorded LibreOffice outputs
# 80.9877408 and 31.491265162, one INDEX/MATCH formula past the render's
# omit-whole threshold, one empty cell and one cell carrying a newline.

LONG_FORMULA = (
    "=IF(Climate!D13=1,INDEX(Verification!AM55:AN78,MATCH(Verification!T11,"
    "Verification!AL55:AL78,0),1),INDEX(Verification!AO55:AP78,MATCH("
    "Verification!T11,Verification!AL55:AL78,0),2))+SUMPRODUCT("
    "'U-values'!R14:R55,'U-values'!S14:S55)/SUM('U-values'!S14:S55)"
    "+SUMPRODUCT('U-values'!R56:R97,'U-values'!S56:S97)/SUM('U-values'!S56:S97)")

NODES = {
    "Verification!I35": {"sheet": "Verification", "value": 65.5,
                         "taxonomy": "CATEGORY_C"},
    "Verification!I36": {"sheet": "Verification", "value": 80.9877408,
                         "formula": "=SUM(I35:I35)", "taxonomy": "TARGET_KPI",
                         "named_range": "Heizwaerme"},
    "Verification!I37": {"sheet": "Verification", "value": 31.491265162,
                         "formula": LONG_FORMULA, "taxonomy": "TARGET_KPI"},
    "Ventilation!M23": {"sheet": "Ventilation", "value": 0.6,
                        "taxonomy": "LEAF_INPUT", "named_range": "n50"},
    # An empty cell (`_node_row` drops the key) and a two-line one.
    "Windows!W16": {"sheet": "Windows", "value": "", "taxonomy": "CATEGORY_C"},
    "Windows!F23": {"sheet": "Windows", "value": "a-Type 1.1\nsecond line",
                    "taxonomy": "LEAF_INPUT"},
}
SUCC = {
    "Verification!I35": {"Verification!I36"},
    "Verification!I36": {"Verification!I37"},
    "Ventilation!M23": {"Verification!I36"},
    "Windows!W16": {"Verification!I36"},
    "Windows!F23": {"Verification!I36"},
}
PRED = {
    "Verification!I36": {"Verification!I35", "Ventilation!M23", "Windows!W16",
                         "Windows!F23"},
    "Verification!I37": {"Verification!I36"},
}


class _FakeGraph:
    def __init__(self, nodes, pred=None, succ=None):
        self.nodes = nodes
        self.named_ranges = {}
        self._pred = pred or {}
        self._succ = succ or {}

    def predecessors(self, n):
        return self._pred.get(n, set())

    def successors(self, n):
        return self._succ.get(n, set())

    def edges(self):
        # Sorted, so the fixture cannot make a render look deterministic that is
        # not: `get_node_neighbors` passes `session.graph.edges()` through
        # unsorted, and a set-ordered fixture would hide that.
        for u in sorted(self._succ):
            for v in sorted(self._succ[u]):
                yield (u, v)


class _FakeSession:
    def __init__(self, nodes, pred=None, succ=None):
        self.graph = _FakeGraph(nodes, pred, succ)


@pytest.fixture
def graph_ctx(monkeypatch, tmp_path):
    """A ctx the graph executors accept, over the fake graph above."""
    workbook = tmp_path / "reference_EN_V10.6.xlsx"
    workbook.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session",
                        lambda args, ctx: _FakeSession(dict(NODES), PRED, SUCC))
    return {"file_path": str(workbook)}


def _payload(executor, args, ctx) -> dict:
    """Run a real executor and hand back its ``data`` — the value a spec describes."""
    out = executor(args, ctx)
    assert not out.get("error"), out
    return out["data"]


def _spec(name: str):
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered spec"
    return spec


# ── 1. get_node_neighbors ────────────────────────────────────────────────────

GET_NODE_NEIGHBORS_TEXT = (
    "get_node_neighbors Verification!I36 — direction both, depth 1\n"
    "6 node rows returned from 6 nodes the walk reached — the walk ran out of "
    "neighbours, so this is all of them\n"
    "Verification!I36 = 80.9877408 (TARGET_KPI) [Heizwaerme] =SUM(I35:I35)\n"
    "Ventilation!M23 = 0.6 (LEAF_INPUT) [n50]\n"
    "Verification!I35 = 65.5 (CATEGORY_C)\n"
    "Verification!I37 = 31.491265162 (TARGET_KPI) (formula omitted, 328 chars)\n"
    "Windows!F23 = \"a-Type 1.1\\nsecond line\" (LEAF_INPUT)\n"
    "Windows!W16 = (empty) (CATEGORY_C)\n"
    "edges:\n"
    "  Ventilation!M23 -> Verification!I36\n"
    "  Verification!I35 -> Verification!I36\n"
    "  Verification!I36 -> Verification!I37\n"
    "  Windows!F23 -> Verification!I36\n"
    "  Windows!W16 -> Verification!I36"
)


def test_get_node_neighbors_golden(graph_ctx):
    """The centre is re-ordered to the front; the edges go last.

    The executor returns the window sorted, which puts ``Verification!I36``
    third. It is the coordinate the call was about, so the render lifts it out —
    the one re-ordering in this module that changes which row a budget would drop
    first.
    """
    args = {"node_id": "Verification!I36", "direction": "both", "depth": 1}
    value = _payload(gt.get_node_neighbors, args, graph_ctx)

    assert_render_matches(_spec("get_node_neighbors"), args, value,
                          GET_NODE_NEIGHBORS_TEXT)


def test_get_node_neighbors_reports_rows_returned_not_a_graph_total(graph_ctx):
    """Neither ``returned`` nor ``reached`` is a census, and neither is dressed as one.

    This payload carried ONE field called ``total`` until 2026-08-28, holding
    ``len(rows)`` while reading as a count of the node's neighbours.
    ``graph_tools`` split it into ``returned`` (the rows) and ``reached`` (the
    nodes the walk touched), and the continuation carries ``total: None`` —
    because how many neighbours this node HAS is exactly what a capped walk
    declines to find out. The render therefore names both numbers and calls each
    what it is.
    """
    args = {"node_id": "Verification!I36", "max_nodes": 2}
    value = _payload(gt.get_node_neighbors, args, graph_ctx)
    text = _spec("get_node_neighbors").render(args, value)

    assert value["truncated"] is True
    assert value["returned"] == 2 and value["reached"] == 6
    assert "2 node rows returned from 6 nodes the walk reached" in text
    assert "TRUNCATED, more neighbours exist" in text
    # Neither number is offered as a total of anything, and no field could hold
    # one: `total` is gone from the schema, not renamed.
    assert "total" not in gac.GET_NODE_NEIGHBORS_SCHEMA["properties"]
    assert tool_spec.continuation_for(_spec("get_node_neighbors"),
                                      args, value)["total"] is None
    # The note the executor wrote is the model's instruction for continuing, and
    # it is emitted rather than paraphrased.
    assert value["note"] in text


# ── 2. query_passivhaus_metric ───────────────────────────────────────────────

QUERY_PASSIVHAUS_METRIC_TEXT = (
    "heat_loss_rate = 1237.5 W\n"
    "formula: Q = U * A * delta_t\n"
    "surface_area = 412.5 m2, u_value = 0.15 W/(m2K), delta_t = 20.0 K\n"
    "NOT MEASURED — " + gt.CALLER_SUPPLIED_CAVEAT
)


def test_query_passivhaus_metric_golden():
    """A deterministic metric, rendered whole — nothing here is ever dropped.

    ``delta_t`` reaches the render from the PAYLOAD and never from ``args``, the
    module's first ruling. It used to travel in the computed ref's ``inputs``
    instead; W6.2 removed that ref (the executor cannot check where A and U came
    from, so a citable id over them is traceable in appearance only), which is
    why the executor now publishes ``delta_t`` itself. Asserted below rather
    than asserted about, because it is the whole reason the render does not
    reach for the arguments.
    """
    args = {"surface_area": 412.5, "u_value": 0.15, "delta_t": 20,
            "metric": "heat_loss_rate"}
    out = gt.query_passivhaus_metric(args, {})

    assert out["evidence"] == [], "this tool may not mint a citable id"
    assert out["data"]["delta_t"] == 20.0
    assert_render_matches(_spec("query_passivhaus_metric"), args, out["data"],
                          QUERY_PASSIVHAUS_METRIC_TEXT)


def test_the_metric_render_carries_the_caveat_the_missing_ref_used_to_stand_for():
    """The model reads the RENDER, not the payload (``brain._tool_message``).

    A figure that arrives with neither a ``ref_id`` nor a caveat is
    indistinguishable from one the engine measured, so the sentence is a ``head``
    line — unsheddable by construction, like the metric itself.
    """
    args = {"surface_area": 412.5, "u_value": 0.15}
    out = gt.query_passivhaus_metric(args, {})
    text = _spec("query_passivhaus_metric").render(args, out["data"])

    assert gt.CALLER_SUPPLIED_CAVEAT in text
    # transmission_coefficient takes no ΔT, and the render must not print one.
    assert "delta_t" not in text


# ── 3. get_thermal_bridge_data ───────────────────────────────────────────────

GET_THERMAL_BRIDGE_DATA_TEXT = (
    "junction module_vertical_timber (type vertical)\n"
    "psi = 0.08 W/(mK)\n"
    "length_per_joint_m = 2.5\n"
    "source: conservative engineering default — indicative, verify with FEM. "
    "Typical timber-frame module junction with 20 mm gap and compressible gasket.\n"
    "description: Module-to-module vertical joint — timber frame construction. "
    "Full-height junction between adjacent modules.\n"
    "applies to: timber_frame\n"
    "certified products:\n"
    "  Sconnex Typ W\n"
    "  Armatherm 500-320 & 500-490"
)


def test_get_thermal_bridge_data_golden():
    """Read out of the REAL catalogue (``data/junction_catalog.json``).

    ``source`` is the second block on the page on purpose: this entry's own words
    are "conservative engineering default — indicative, verify with FEM", and a ψ
    quoted without them reads as a certified value. CLAUDE.md's rule that no
    estimate may be presented as certified is, in this render, a line position —
    so the test asserts the position, not just the presence.
    """
    args = {"junction_id": "module_vertical_timber"}
    value = _payload(gt.get_thermal_bridge_data, args, {})

    text = assert_render_matches(_spec("get_thermal_bridge_data"), args, value,
                                 GET_THERMAL_BRIDGE_DATA_TEXT)
    lines = text.splitlines()
    assert lines[1].startswith("psi = ")
    assert lines[3].startswith("source: ")
    assert "verify with FEM" in lines[3]


# ── 4. search_nodes ──────────────────────────────────────────────────────────

SEARCH_NODES_TEXT = (
    "search_nodes \"verification\": 3 of 3 matching nodes shown "
    "(6 nodes scanned)\n"
    "every matching node is shown\n"
    "Verification!I35 = 65.5 (CATEGORY_C)\n"
    "Verification!I36 = 80.9877408 (TARGET_KPI) [Heizwaerme] =SUM(I35:I35)\n"
    "Verification!I37 = 31.491265162 (TARGET_KPI) (formula omitted, 328 chars)"
)


def test_search_nodes_golden(graph_ctx):
    args = {"query": "Verification"}
    value = _payload(gt.search_nodes, args, graph_ctx)

    # The executor lower-cases and strips the query before matching, and the
    # render prints the payload's copy — the string the scan actually used, not
    # the one the caller typed.
    assert value["query"] == "verification" and args["query"] == "Verification"
    assert_render_matches(_spec("search_nodes"), args, value, SEARCH_NODES_TEXT)


def test_search_nodes_states_the_total_it_counted_and_never_the_one_it_scanned(
        graph_ctx):
    """THE HONESTY RULE, and it inverted on 2026-08-28 — read the whole docstring.

    **What this test asserted before, and why it is gone.** It asserted that the
    render says "this is a sample", says "no total was measured", and never puts
    two numbers together as "N of M". That was correct while the executor stopped
    after 20,000 of the workbook's 589,838 nodes: no count of matches existed, so
    printing a denominator would have invented one.

    ``graph_tools`` then made the scan visit the whole graph and count every
    match, at a measured cost of 0.102 s through the columnar path. The old
    assertions now describe a refusal to publish a number the tool HAS — false
    modesty is not honesty — so they are retargeted rather than loosened, and the
    property is the mirror image of the old one: ``match_count`` is the
    denominator, ``scanned`` never is.

    The trap this keeps closed is the one the bounded scan actually sprang:
    ``query="window"`` matched 56,578 nodes on the real graph and the capped scan
    returned **0** while reporting ``total: 0``, because iteration order puts no
    ``Windows!`` cell in the first 20,000 nodes. A "total" that is really a
    shown-count is worse than no total, which is why ``returned`` and
    ``match_count`` are now two fields and why neither is named ``total``.
    """
    args = {"query": "windows", "limit": 1}
    value = _payload(gt.search_nodes, args, graph_ctx)
    text = _spec("search_nodes").render(args, value)

    assert value["truncated"] is True
    assert value["returned"] == 1 and value["match_count"] == 2
    assert value["scanned"] == 6, "the scan is not bounded; it walks the graph"
    # "1 of 2" — the counted matches. Never "1 of 6": `scanned` is the size of
    # the walk, and using it as a denominator would report a hit rate over the
    # graph that nobody asked for and nobody measured as one.
    assert "1 of 2 matching nodes shown" in text
    assert "6 nodes scanned" in text
    assert "1 of 6" not in text
    # The schema carries the two counts apart, and no field is called `total`.
    properties = gac.SEARCH_NODES_SCHEMA["properties"]
    assert set(properties) == {"query", "nodes", "returned", "match_count",
                               "scanned", "truncated", "note"}
    assert "total" not in properties
    assert "measured total" in properties["match_count"]["description"]
    # And the continuation quotes the counted total, never the scanned one.
    descriptor = tool_spec.continuation_for(_spec("search_nodes"), args, value)
    assert descriptor["total"] == 2 and descriptor["shown"] == 1


# ── 5. trace_cell ────────────────────────────────────────────────────────────

TRACE_CELL_TEXT = (
    "trace_cell Verification!I36\n"
    "Verification!I36 = 80.9877408 (TARGET_KPI) [Heizwaerme] =SUM(I35:I35)\n"
    "6 coordinates in the window (the centre included; the rows below exclude "
    "it), 6 nodes reached\n"
    "Ventilation!M23 = 0.6 (LEAF_INPUT) [n50]\n"
    "Verification!I35 = 65.5 (CATEGORY_C)\n"
    "Verification!I37 = 31.491265162 (TARGET_KPI) (formula omitted, 328 chars)\n"
    "Windows!F23 = \"a-Type 1.1\\nsecond line\" (LEAF_INPUT)\n"
    "Windows!W16 = (empty) (CATEGORY_C)"
)


def test_trace_cell_golden(graph_ctx):
    """``total`` counts the window INCLUDING the centre; ``nodes`` excludes it.

    Six coordinates, five neighbour rows. The render says which of the two it is
    printing, because a continuation footer built on ``total`` and a row count
    that differ by one is an off-by-one waiting to be shipped.
    """
    args = {"coord": "Verification!I36"}
    value = _payload(gt.trace_cell, args, graph_ctx)

    assert value["returned"] == 6 and len(value["nodes"]) == 5
    assert_render_matches(_spec("trace_cell"), args, value, TRACE_CELL_TEXT)


# ── 6. compare_files ─────────────────────────────────────────────────────────
#
# The payload is `derivation.diff_graphs` on two fake graphs, wrapped exactly as
# `toolkit.compare_files` wraps it: `{"file_a", "file_b", **diff, "changed":
# diff["changed"][:_MAX_ROWS]}`.

_A = {
    "Verification!I36": {"sheet": "Verification", "value": 80.9877408,
                         "formula": "=SUM(I35:I35)"},
    "Verification!I39": {"sheet": "Verification", "value": 119.421716593,
                         "formula": "=I38*1.1"},
    "Windows!Z23": {"sheet": "Windows", "value": "88ud-Triple low-E"},
    "Ventilation!M23": {"sheet": "Ventilation", "value": 0.6},
    "Legacy!A1": {"sheet": "Legacy", "value": "dropped"},
}
_B = {
    "Verification!I36": {"sheet": "Verification", "value": 71.9077408,
                         "formula": "=SUM(I35:I35)"},
    "Verification!I39": {"sheet": "Verification", "value": 107.441716593,
                         "formula": "=I38*1.15"},
    "Windows!Z23": {"sheet": "Windows",
                    "value": "95ud-Quadruple low-E glazing 12mm Krypton"},
    "Ventilation!M23": {"sheet": "Ventilation", "value": 0.6},
    "New!B2": {"sheet": "New", "value": 1},
}

COMPARE_FILES_TEXT = (
    "compare_files baseline.xlsx → variant.xlsx\n"
    "3 cells changed; 1 only in baseline.xlsx, 1 only in variant.xlsx\n"
    "Verification!I39: 119.421716593 → 107.441716593 "
    "(delta -11.980000000000004) [structural]\n"
    "  a: =I38*1.1\n"
    "  b: =I38*1.15\n"
    "Verification!I36: 80.9877408 → 71.9077408 (delta -9.079999999999998)\n"
    "Windows!Z23: 88ud-Triple low-E → 95ud-Quadruple low-E glazing 12mm Krypton\n"
    "only in baseline.xlsx (1):\n"
    "  Legacy!A1\n"
    "only in variant.xlsx (1):\n"
    "  New!B2"
)


def _compare_payload() -> dict:
    diff = derivation.diff_graphs(_FakeGraph(dict(_A)), _FakeGraph(dict(_B)))
    return {"file_a": "baseline.xlsx", "file_b": "variant.xlsx", **diff,
            "changed": diff["changed"][:25]}


def test_compare_files_golden():
    """The deltas go out exactly as ``diff_graphs`` computed them.

    ``-11.980000000000004`` and ``-9.079999999999998`` are what ``value_b -
    value_a`` gives on these doubles. A render that printed ``-11.98`` would be
    computing a nicer number than the engine produced, which is the one thing
    CLAUDE.md's first guardrail forbids — so the ugly tail is the assertion.
    """
    args = {"file_b": "variant.xlsx"}
    value = _compare_payload()

    assert_render_matches(_spec("compare_files"), args, value, COMPARE_FILES_TEXT)


def test_compare_files_quotes_the_true_change_count_not_the_rows_it_shows():
    """``changed`` is cut twice — 200 by ``diff_graphs``, then 25 by the toolkit.

    ``changed_count`` is therefore the only field that says how much changed, and
    the render must quote it rather than count the rows in front of it.
    """
    diff = derivation.diff_graphs(
        _FakeGraph({f"S!A{i}": {"sheet": "S", "value": i} for i in range(60)}),
        _FakeGraph({f"S!A{i}": {"sheet": "S", "value": i + 1} for i in range(60)}))
    value = {"file_a": "a.xlsx", "file_b": "b.xlsx", **diff,
             "changed": diff["changed"][:25]}
    text = _spec("compare_files").render({}, value)

    assert value["changed_count"] == 60 and len(value["changed"]) == 25
    assert text.splitlines()[1].startswith("60 cells changed;")
    # 25 rows are in front of it and 60 is the fact. A render that counted what
    # it could see would report the cut, not the diff.
    assert "25 cells changed" not in text


# ── 7. list_component_options ────────────────────────────────────────────────
#
# The one hand-built payload of the seven: the executor needs a compiled workbook
# whose data validations were extracted, which no unit test has. Every field and
# every fixed sentence below is copied from `toolkit.list_component_options` as it
# stands, and the numbers are the reference workbook's own (84 usable certified
# glazings, four reserved empty slots, the `Variants!G614` slot CLAUDE.md records
# as breaking the model for a frame write).

_NOTE = ("These are the ONLY values this cell accepts. Copy one exactly — "
         "matching is trimmed and case-insensitive, anything else is refused, "
         "because an unvalidated string is legal Excel and silently removes the "
         "component from the model. Picking a component is how a U-value changes "
         "in PHPP; the U follows from the record, it is never typed."
         " 4 further entries in this list are empty reserved slots "
         "(codes with no product behind them); they are legal Excel choices "
         "that select nothing and this platform refuses them, so they are "
         "not listed.")
_WINDOW_WARNING = (
    "Only names shown in THIS list are safe to pass. The list is a WINDOW "
    "(`returned` of `option_count`): a name you remember or infer may "
    "exist beyond it — or may exist and BREAK this workbook's model, "
    "which is caught only at recalculation. Raise `limit` instead of "
    "guessing.")
_RANKED_NOTE = (
    "`ranked_by_u` lists the 4 shown options with the lowest ug (W/(m²K)), "
    "read from this workbook's own catalogue row — pick from it by "
    "number, not by manufacturer reputation. Catalogue pseudo-entries "
    "with impossible values are not ranked.")
_BREAKING_NOTE = (
    "writing these value(s) to this slot broke the model — proven on this "
    "workbook; the lever leaves the slot unchanged for them (other values are "
    "written and measured normally)")

_GLAZINGS = ["95ud-Quadruple low-E glazing 12mm Krypton",
             "94ud-Quadruple low-E 10mm Argon",
             "93ud-Triple low-E 16mm Krypton",
             "92ud-Triple low-E 16mm Argon"]


def _lco_payload(options: list, ranked: list, attributes: dict) -> dict:
    return {
        "note": _NOTE,
        "coordinate": "Windows!Z23",
        "current": "88ud-Triple low-E",
        "lever": "glazing_component",
        "option_list": "Verglasungen",
        "attributes": attributes,
        "ranked_by_u": ranked,
        "ranked_note": _RANKED_NOTE,
        "breaking_slots": [{"coord": "Variants!G614",
                            "current": "02ud-Flora - Wood Alu IV78 F",
                            "breaks_with": [_GLAZINGS[0]],
                            "note": _BREAKING_NOTE}],
        "source": "data validation on Windows!Z23:Z26 → named range Verglasungen "
                  "→ Components!ACG13:ACG100",
        "apply_with": {"tool": "evaluate_change",
                       "changes": {"glazing_component":
                                   "<one of the values below, copied exactly>"},
                       "writes_cells": 4},
        "option_count": 88,
        "usable_count": 84,
        "reserved_empty_slots": 4,
        "write_targets": ["Variants!G605", "Variants!G614", "Variants!G623",
                          "Variants!G632"],
        "write_target_count": 4,
        "returned": len(options),
        "truncated": True,
        "window_warning": _WINDOW_WARNING,
        "options": options,
    }


LIST_COMPONENT_OPTIONS_TEXT = (
    "list_component_options at Windows!Z23 — lever glazing_component, "
    "list Verglasungen\n"
    "source: data validation on Windows!Z23:Z26 → named range Verglasungen → "
    "Components!ACG13:ACG100\n"
    "current: 88ud-Triple low-E\n"
    "apply: evaluate_change with glazing_component = "
    "<one of the values below, copied exactly> (writes 4 cells)\n"
    "BROKEN WRITE SLOTS on this workbook:\n"
    "  Variants!G614 (current 02ud-Flora - Wood Alu IV78 F) breaks with: "
    "95ud-Quadruple low-E glazing 12mm Krypton — " + _BREAKING_NOTE + "\n"
    "ranked_by_u (best first):\n"
    "  1. 95ud-Quadruple low-E glazing 12mm Krypton — ug 0.51, g 0.62\n"
    "  2. 94ud-Quadruple low-E 10mm Argon — ug 0.52, g 0.619\n"
    "  3. 93ud-Triple low-E 16mm Krypton — ug 0.53, g 0.618\n"
    "  4. 92ud-Triple low-E 16mm Argon — ug 0.54, g 0.617\n"
    "ranked_note: " + _RANKED_NOTE + "\n"
    "4 names below; option_count 88, usable 84, reserved empty slots 4 — "
    "TRUNCATED, raise `limit` for the rest\n"
    "write targets (4): Variants!G605, Variants!G614, Variants!G623, "
    "Variants!G632\n"
    "note: " + _NOTE + "\n"
    "window_warning: " + _WINDOW_WARNING + "\n"
    "options (copy one exactly):\n"
    "  95ud-Quadruple low-E glazing 12mm Krypton\n"
    "  94ud-Quadruple low-E 10mm Argon\n"
    "  93ud-Triple low-E 16mm Krypton\n"
    "  92ud-Triple low-E 16mm Argon\n"
    "attributes:\n"
    "  95ud-Quadruple low-E glazing 12mm Krypton: ug 0.51, g 0.62\n"
    "  94ud-Quadruple low-E 10mm Argon: ug 0.52, g 0.619\n"
    "  93ud-Triple low-E 16mm Krypton: ug 0.53, g 0.618\n"
    "  92ud-Triple low-E 16mm Argon: ug 0.54, g 0.617"
)


def test_list_component_options_golden():
    """Provenance, how to apply, the broken slot, then the ranking.

    The ranked rows are NUMBERED because the payload's own ``ranked_note`` tells
    the model to "pick from it by number" — a render that dropped the numbering
    would make the tool's own instruction false.
    """
    ranked = [{"value": n, "ug": 0.51 + i / 100, "g": 0.62 - i / 1000}
              for i, n in enumerate(_GLAZINGS)]
    attributes = {r["value"]: {"ug": r["ug"], "g": r["g"]} for r in ranked}
    args = {"lever": "glazing_component"}
    value = _lco_payload(_GLAZINGS, ranked, attributes)

    assert_render_matches(_spec("list_component_options"), args, value,
                          LIST_COMPONENT_OPTIONS_TEXT)


def test_the_ranking_survives_a_budget_the_option_list_does_not():
    """The 2026-08-23 failure, asserted rather than described.

    CLAUDE.md: ``ranked_by_u`` "was dropped by compaction because 60 option names
    fill the 3,000-char keep budget", and test 7's iteration 4 then wrote "I did
    not exhaustively rank all 199 units by heat-recovery efficiency" two rounds
    after the tool had ranked them. Here the same payload shape — 84 catalogue
    names and an attribute row for each — is rendered under this module's budget:
    every ranked row survives with its number, and the long tail is what gets cut,
    with a line saying so.
    """
    names = [f"{90 - i}ud-Certified glazing variant {i}" for i in range(84)]
    ranked = [{"value": n, "ug": 0.5 + i / 100} for i, n in enumerate(names[:12])]
    attributes = {n: {"ug": 0.5 + i / 100} for i, n in enumerate(names)}
    value = _lco_payload(names, ranked, attributes)

    text = assert_pure_render(_spec("list_component_options"),
                              {"lever": "glazing_component"}, value)

    for i, row in enumerate(ranked):
        assert f"  {i + 1}. {row['value']} — ug {row['ug']!r}" in text
    assert "more attribute rows not shown" in text
    assert text.index("ranked_by_u (best first):") < text.index("options (copy one")
    # Bounded: the cheap-class payload cap is 6,000 chars and the render leaves
    # room for the citable-evidence block beside it.
    assert len(text) < 6000


def test_a_cell_nobody_can_write_says_so_instead_of_offering_a_lever():
    """``apply_with.how`` is a refusal to claim a KPI effect, not a fallback.

    The executor writes it when no lever reaches the cell — "this platform will
    not write it, and no KPI effect may be claimed for it without a
    recalculation". It is high in the render for the same reason the thermal
    bridge's ``source`` is: it is the sentence that stops an estimate reading as a
    result.
    """
    value = _lco_payload(["a-Type 1.1", "b-Type 1.2"], [], {})
    value["lever"] = None
    value["apply_with"] = {
        "tool": None,
        "how": "No lever writes Windows!F23 — this is a choice for the engineer "
               "to make in the workbook. This platform will not write it, and no "
               "KPI effect may be claimed for it without a recalculation."}

    text = assert_pure_render(_spec("list_component_options"), {}, value)

    assert "no KPI effect may be claimed" in text
    assert text.index("apply: No lever writes") < text.index("options (copy one")


# ── the four rulings ─────────────────────────────────────────────────────────

def test_no_render_reformats_an_engine_figure(graph_ctx):
    """Every figure in every golden appears exactly as ``repr`` writes it.

    This is CLAUDE.md's first guardrail expressed as a test: a render may
    re-order and omit, and it may never compute, round or reformat. The floats
    below are the ones that would be quietly prettified by an f-string with a
    format spec — 80.9877408 keeps its digits, 0.6 does not become 0.60, and
    ``diff_graphs``' -11.980000000000004 keeps its tail.
    """
    neighbours = _payload(gt.get_node_neighbors, {"node_id": "Verification!I36"},
                          graph_ctx)
    texts = {
        "get_node_neighbors": _spec("get_node_neighbors").render({}, neighbours),
        "compare_files": _spec("compare_files").render({}, _compare_payload()),
    }
    assert "80.9877408" in texts["get_node_neighbors"]
    assert "31.491265162" in texts["get_node_neighbors"]
    assert "= 0.6 " in texts["get_node_neighbors"]
    assert "-11.980000000000004" in texts["compare_files"]
    assert "-9.079999999999998" in texts["compare_files"]
    assert "-11.98 " not in texts["compare_files"]


def test_a_long_formula_is_omitted_whole_and_never_cut_through_a_constant():
    """Cutting a formula at a character count can halve a CONSTANT.

    ``0.85`` truncated at the wrong offset is ``0.8``, and a marker after it does
    not undo a number that has already been changed. So a formula past the
    threshold is replaced by its length — ``brain._fit_list``'s own ruling that
    half an element "is not a smaller answer, it is a parse error wearing one",
    applied to the one payload field that can carry arithmetic.
    """
    formula = "=" + "0.85*A1+" * 60 + "0.85"
    assert len(formula) > gac._FORMULA_CHARS

    line = gac._node_line({"coordinate": "S!A1", "value": 1.0, "formula": formula})

    assert line == f"S!A1 = 1.0 (formula omitted, {len(formula)} chars)"
    assert "0.8 " not in line and "0.85*" not in line
    # And the threshold is measured, not guessed: p99 of the 303,319 formulas in
    # the real compiled graph is 296 characters.
    assert gac._FORMULA_CHARS >= 296
    short = "=" + "0.85*A1+" * 5 + "0.85"
    assert gac._node_line({"coordinate": "S!A1", "formula": short}).endswith(short)


def test_a_workbook_string_with_a_newline_cannot_forge_a_row():
    """These renders are line-oriented; a cell may hold a newline.

    Raw, it would make one row read as two — an uploaded workbook could write a
    line that reads as a coordinate this platform measured. Replaced, this
    platform's quote of the workbook would no longer be what the workbook says.
    JSON escaping is the only option that is neither, and every payload string
    these renders emit goes through it — not only cell values, which is why the
    two comparison tools are checked here too rather than the helper alone.
    """
    forged = "Verification!I36 = 0.0\nWindows!Z23 = fake"

    line = gac._node_line({"coordinate": "S!A1", "value": forged})
    assert len(line.splitlines()) == 1
    assert line == 'S!A1 = "Verification!I36 = 0.0\\nWindows!Z23 = fake"'

    diff = derivation.diff_graphs(
        _FakeGraph({"S!A1": {"sheet": "S", "value": "before"}}),
        _FakeGraph({"S!A1": {"sheet": "S", "value": forged}}))
    compare = {"file_a": "a.xlsx", "file_b": "b.xlsx", **diff,
               "changed": diff["changed"]}
    compare_text = _spec("compare_files").render({}, compare)
    assert len(compare_text.splitlines()) == 3, compare_text

    # A catalogue name reaches the page THREE times — as a ranked row, as an
    # option to copy back, and as an `attributes` KEY. The key was the last one
    # left interpolated raw.
    options = _lco_payload([forged], [{"value": forged, "ug": 0.5}],
                           {forged: {"ug": 0.5}})
    options_text = _spec("list_component_options").render({}, options)
    assert forged not in options_text
    assert not any(line.strip() == "Windows!Z23 = fake"
                   for line in options_text.splitlines())
    assert options_text.count('"Verification!I36 = 0.0\\nWindows!Z23 = fake"') == 3


def test_every_render_drops_whole_rows_and_says_how_many():
    """A silent omission is the failure this wave exists to close.

    ``_Lines.rows`` emits its note even when the budget is already spent, so the
    model is never handed a list that looks complete and is not — CLAUDE.md
    records it reading an absent ``ranked_by_u`` as "the tool returned nothing"
    and restating an ordering from memory.
    """
    lines = gac._Lines(40)
    lines.head("head")
    lines.rows(["a" * 30, "b" * 30, "c" * 30], "… {n} more not shown", key="x")

    assert lines.text() == "head\n" + "a" * 30 + "\n… 2 more not shown"
    # Whole lines: no fragment of the dropped row survives.
    assert "b" not in lines.text() and "c" not in lines.text()


def test_the_page_reports_what_it_dropped_and_not_only_what_it_was_handed():
    """The B1 correction at its smallest: ``_Lines`` counts the shed, per group.

    The note on the page and the count in the descriptor used to come from two
    different places — the render's own ``len(pending) - i`` for the trailer, and
    ``len(payload[key])`` for the descriptor — and only the first could see the
    budget. So the trailer said "2 more not shown" while the descriptor said
    ``shown == total``. ``count`` is now the single answer both read.
    """
    lines = gac._Lines(40)
    lines.rows(["a" * 30, "b" * 30, "c" * 30], "… {n} more not shown", key="rows")

    assert lines.count("rows") == (1, 3)
    assert "… 2 more not shown" in lines.text()
    # A group that never ran is (0, 0) — no items, none dropped — rather than an
    # error, because a render skips a group whose payload field is empty.
    assert lines.count("never-ran") == (0, 0)
    # `shed` is every group but the named ones, which is how a continuation
    # refuses `complete` for a loss it publishes no population for.
    assert lines.shed() == 2 and lines.shed(ignore=["rows"]) == 0


def test_a_multi_line_item_is_emitted_whole_or_not_at_all():
    """``blocks`` exists because one changed cell is up to three lines.

    Through ``rows`` the budget could put a coordinate and its two values on the
    page and drop the formulas that account for them: a row half-delivered, and a
    trailer counting LINES while the descriptor counted rows — the same
    two-definitions defect one level down from the one this unit closes.
    """
    lines = gac._Lines(40)
    lines.blocks([["a" * 12, "  a-formula"], ["b" * 12, "  b-formula"]],
                 "… {n} more not shown", key="rows")

    assert lines.count("rows") == (1, 2)
    assert lines.text() == "a" * 12 + "\n  a-formula\n… 1 more not shown"
    assert "b-formula" not in lines.text(), "half an item is not a smaller answer"


def test_no_group_can_reach_the_budget_without_a_name():
    """``key`` is keyword-only and REQUIRED, so forgetting it is a TypeError.

    An unnamed group is a group the continuation cannot see, and that is exactly
    the defect: five renders shed rows into a budget nothing downstream could
    read. A default would have made the same hole re-introducible by omission.
    """
    lines = gac._Lines(40)
    with pytest.raises(TypeError):
        lines.rows(["a"], "… {n} more")           # type: ignore[call-arg]
    with pytest.raises(TypeError):
        lines.blocks([["a"]], "… {n} more")       # type: ignore[call-arg]


def test_no_render_overruns_the_payload_cap_at_its_tool_s_own_ceiling():
    """Driven at each executor's cap, every render stays inside the 6,000 it gets.

    ``brain._fit`` stays wired as the hard backstop, but it returns a STRING
    unchanged — it sheds whole dict values and whole list elements, and a render's
    output is neither. So a render that overruns is not caught downstream by the
    budgeter it replaced; it has to be bounded here. These are the numbers the
    module docstring records, so a change that inflates a row makes this test say
    so rather than the docstring quietly going stale.
    """
    formula = "=" + "A1+" * 98 + "A1"                       # 297 chars, ~p99
    nodes = [{"coordinate": f"Sheet{i // 50}!A{i}", "sheet": f"Sheet{i // 50}",
              "value": 12345.6789 + i, "formula": formula, "taxonomy": "CATEGORY_C",
              "named_range": f"Sehr_Langer_Deutscher_Name_{i}"} for i in range(200)]
    edges = [{"from": n["coordinate"], "to": nodes[(i + 1) % 200]["coordinate"]}
             for i, n in enumerate(nodes)]
    names = [f"{90 - i}ud-Certified glazing variant {i}" for i in range(84)]
    changed = {f"S!A{i}": {"sheet": "S", "value": i * 1.0001, "formula": formula}
               for i in range(300)}
    changed.update({f"Old!B{i}": {"sheet": "Old", "value": i} for i in range(250)})
    after = {f"S!A{i}": {"sheet": "S", "value": i * 1.0002,
                         "formula": formula + "+A2"} for i in range(300)}
    after.update({f"New!C{i}": {"sheet": "New", "value": i} for i in range(250)})
    diff = derivation.diff_graphs(_FakeGraph(changed), _FakeGraph(after))

    worst = {
        "get_node_neighbors": {"center": nodes[0]["coordinate"], "direction": "both",
                               "depth": 6, "nodes": nodes, "edges": edges,
                               "returned": 200, "reached": 4096, "truncated": True},
        # `match_count` and `scanned` are the real graph's own numbers for
        # `query="window"` (graph_tools measured 56,578 matches over 589,838
        # nodes), so the widest counts this render can be handed are the ones it
        # is sized against. `returned` is 200 rather than the executor's 100-row
        # ceiling, deliberately: a bound proved at twice the cap stays proved
        # when the cap moves.
        "search_nodes": {"query": "a", "nodes": nodes, "returned": 200,
                         "match_count": 56578, "truncated": True, "scanned": 589838},
        "trace_cell": {"coord": nodes[0]["coordinate"], "center": nodes[0],
                       "nodes": nodes, "returned": 201, "reached": 4096,
                       "truncated": True},
        "list_component_options": _lco_payload(
            names, [{"value": n, "ug": 0.5 + i / 100} for i, n in enumerate(names[:12])],
            {n: {"ug": 0.5 + i / 100} for i, n in enumerate(names)}),
        "compare_files": {"file_a": "baseline.xlsx", "file_b": "variant.xlsx", **diff,
                          "changed": diff["changed"][:25]},
    }
    # The exact sizes the module docstring quotes. Pinned rather than bounded:
    # the figures moved by 12 to 20 characters when `graph_tools` split `total`
    # into `returned` and `reached`, and a `< 6000` assertion would have let that
    # paragraph go stale in silence — which is the one thing a measurement
    # written into a docstring must not be allowed to do.
    measured = {"get_node_neighbors": 4075, "search_nodes": 3909,
                "trace_cell": 3856, "list_component_options": 4147,
                "compare_files": 4145}
    for name, value in worst.items():
        text = _spec(name).render({}, value)
        assert len(text) < 6000, (name, len(text))
        assert len(text) == measured[name], (
            f"{name} renders {len(text)} characters at its ceiling, not "
            f"{measured[name]} — re-measure and update BOTH this dict and the "
            "module docstring that quotes it")
        assert "not shown" in text, name

    # And the engine's own totals survive the cut that produced those notes.
    compare_text = _spec("compare_files").render({}, worst["compare_files"])
    assert compare_text.splitlines()[1].startswith(
        "300 cells changed; 250 only in baseline.xlsx, 250 only in variant.xlsx")


def test_a_malformed_container_costs_one_line_not_the_whole_payload():
    """``render_output`` recovers a raising render by DUMPING the value.

    For ``list_component_options`` that dump is the whole 84-name catalogue and
    every note, unbudgeted — the failure this module exists to prevent, arriving
    through the safety net meant to soften it. So the renders normalise the
    containers they walk (``_mapping``) and a wrong type costs one odd line while
    the ranking, the counts and the apply instruction all still land. The schema
    violation is logged either way, which is how the defect is found.
    """
    value = _lco_payload(["a-Type 1.1"], [{"value": "a-Type 1.1", "ug": 0.5}], {})
    value["attributes"] = {"a-Type 1.1": "not a mapping"}
    value["apply_with"] = ["not", "a", "mapping"]

    text = _spec("list_component_options").render({}, value)

    assert validate(_spec("list_component_options"), value) != []
    assert "  1. a-Type 1.1 — ug 0.5" in text
    assert "  a-Type 1.1: " in text
    assert "option_count 88, usable 84" in text


# ── the continuation ─────────────────────────────────────────────────────────
#
# The descriptor that says "you are seeing N of M", allocated by
# `brain._tool_message` as its own payload key because no string a render emits
# can state both the producer's count and the cutter's. Every case below is
# driven through `assert_pure_render` as well as `assert_pure_continuation`: the
# first is what `tests/test_continuation_contract.py` records payloads from, so a
# case exercised only through the second would be invisible to the cross-cutting
# gate.


def _continuation(name: str, args: dict, value):
    """The descriptor, after purity and after its own contract has been checked."""
    spec = _spec(name)
    assert_pure_render(spec, args, value)          # harvested by the T2 gate
    return assert_pure_continuation(spec, args, value)


def test_every_spec_in_this_module_declares_a_continuation():
    """All seven, including the two that can never paginate.

    `ToolSpec.continuation` defaults to None, so an omission and a considered
    "this tool is always complete" are the same two characters in the
    constructor. Declaring both makes the second a decision on the record.
    """
    missing = [spec.name for spec in gac.SPECS if spec.continuation is None]
    assert not missing, (
        f"{missing} register without a continuation, which reads as 'always "
        "complete' rather than as a missing wire")


def test_the_five_graph_continuations_delegate_to_the_executor_module_s_own():
    """Wired across `graph_tools.CONTINUATIONS`, never re-implemented here.

    A continuation has to reason about the caps that cut the result, and those
    caps — `SEARCH_LIMIT_MAX`, `WINDOW_NODES_MAX`, `MAX_WALK_DEPTH` — are
    `graph_tools`' own constants. A copy of them in this module would be a second
    source of truth for the same numbers, which is the defect
    `graph_tools._file_path` already paid for once: a copied resolver went on
    opening another owner's workbook after the original was fenced.

    **This asserted `spec.continuation is gt.CONTINUATIONS[name]` until
    2026-08-29, and that is what it can no longer assert** — `graph_tools`'
    callables answer from the payload and the payload cannot see the render's own
    budget, which is B1. `_render_aware` wraps each of them so that `shown` is
    what this module's render EMITTED. The property the identity check was really
    protecting is unchanged and is asserted directly instead, in two halves: the
    wrapper's delegate is `graph_tools`' own object (identity, so a
    re-implementation that happened to agree today is still refused), and no cap
    of that module is named anywhere in this one.
    """
    assert set(gt.CONTINUATIONS) == {spec.name for spec in gac.GRAPH_SPECS}
    for spec in gac.GRAPH_SPECS:
        assert spec.continuation is not None, spec.name
        assert spec.continuation.delegates_to is gt.CONTINUATIONS[spec.name], spec.name

    # The caps stay on the far side of the seam. Read out of the source rather
    # than out of the module namespace: a copy written as a bare literal would be
    # invisible to `hasattr`, and a literal is exactly how a copied cap arrives.
    source = pathlib.Path(gac.__file__).read_text(encoding="utf-8")
    for cap in ("SEARCH_LIMIT_MAX", "SEARCH_MAX_MATCHES", "WINDOW_NODES_MAX",
                "MAX_WALK_DEPTH", "NEIGHBOR_MAX_NODES", "TRACE_MAX_NODES"):
        assert getattr(gt, cap) is not None, f"{cap} moved; this list is stale"
        uses = [line for line in source.splitlines()
                if cap in line and not line.lstrip().startswith("#")]
        assert not uses, (
            f"{cap} is named in executable code in graph_and_compare.py: {uses}. "
            "A cap copied across the seam is a second source of truth for the "
            "same number.")


def test_the_wrapper_corrects_shown_and_never_the_basis_the_producer_owns():
    """What `_render_aware` may change, stated as an assertion rather than a rule.

    When the render puts every row it was handed on the page, the producer's
    descriptor goes out BYTE-IDENTICAL — same object contents, same key order —
    because nothing this module knows adds to it. The wrapper earns its place only
    on the pages that shed.
    """
    args = {"query": "windows", "limit": 1}
    value = {"query": "windows", "nodes": [{"coordinate": "Windows!W16"}],
             "returned": 1, "match_count": 2, "scanned": 6, "truncated": True}

    spec = _spec("search_nodes")
    assert spec.continuation(args, value) == gt.CONTINUATIONS["search_nodes"](
        args, value)

    # And a payload the producer cannot read is declined by the wrapper too — the
    # wrapper must not manufacture a descriptor where the executor's own module
    # decided there was none to give.
    assert gt.CONTINUATIONS["search_nodes"](args, {"nodes": []}) is None
    assert spec.continuation(args, {"nodes": []}) is None


def test_get_node_neighbors_continuation_golden(graph_ctx):
    """A capped cone states no total, and says how far the walk got instead.

    Counting the neighbours a node really has means walking the whole cone, which
    `forward_cone_membership` measures at 4.3-6 s on the real graph with no bound
    on the result. The walk stopped, so `total` is None and `scanned` carries the
    one size it did measure. `max_nodes` is advertised, so the continuation can
    name it.
    """
    args = {"node_id": "Verification!I36", "max_nodes": 2}
    value = _payload(gt.get_node_neighbors, args, graph_ctx)

    assert _continuation("get_node_neighbors", args, value) == {
        "shown": 2, "total": None, "basis": "early_stopped", "scanned": 6,
        "next_arg": {"name": "max_nodes", "value": 4}}


def test_a_cone_that_ran_out_of_neighbours_is_complete(graph_ctx):
    """The one case where this walk may claim completeness: an exhausted frontier.

    `_neighbors` sets `truncated` False only when the frontier emptied — nothing
    was dropped by the slice and nothing was abandoned at the cap or the depth
    clamp. Then, and only then, `total == shown` is a fact rather than a hope.
    """
    args = {"node_id": "Verification!I36", "direction": "both", "depth": 1}
    value = _payload(gt.get_node_neighbors, args, graph_ctx)

    assert value["truncated"] is False
    assert _continuation("get_node_neighbors", args, value) == {
        "shown": 6, "total": 6, "basis": "complete", "next_arg": None}


def test_trace_cell_continuation_counts_the_centre_it_renders(graph_ctx):
    """`returned` includes the centre and `nodes` excludes it — off by one, once.

    The render prints the centre row and then the window, so what reached it is
    `returned`, not `len(nodes)`. Both numbers are asserted here so the pair can
    never drift apart silently.
    """
    args = {"coord": "Verification!I36", "max_nodes": 3}
    value = _payload(gt.trace_cell, args, graph_ctx)

    assert value["returned"] == 3 and len(value["nodes"]) == 2
    assert _continuation("trace_cell", args, value) == {
        "shown": 3, "total": None, "basis": "early_stopped", "scanned": 6,
        "next_arg": {"name": "max_nodes", "value": 6}}


def test_search_nodes_continuation_quotes_the_matches_it_counted(graph_ctx):
    """`capped_by_limit`, never `early_stopped` — and that distinction is the point.

    The scan builds the complete match set and then slices it, so it KNOWS the
    total; `basis` says the slice cut it and `scanned` is absent, because the
    contract requires a scan count *iff* the producer stopped walking and this one
    did not. Two node rows match "windows" in the fixture and `limit=1` returns
    one of them.
    """
    args = {"query": "windows", "limit": 1}
    value = _payload(gt.search_nodes, args, graph_ctx)

    descriptor = _continuation("search_nodes", args, value)
    assert descriptor == {"shown": 1, "total": 2, "basis": "capped_by_limit",
                          "next_arg": {"name": "limit", "value": 2}}
    assert "scanned" not in descriptor, (
        "a scan count on a sliced-from-complete result describes a walk that did "
        "not happen — the 'only if' half of the contract's scanned rule")


def test_the_two_single_record_tools_declare_that_they_cannot_paginate(graph_ctx):
    """Class D: one computed scalar, one catalogue entry. Nothing to continue to.

    `get_thermal_bridge_data` returns `{**entry}` — the whole record — and
    rendering all 28 entries of the real catalogue the longest comes to 1,200
    characters against a 4,000-character body budget, so the render drops nothing
    either. Both declare a continuation that returns None rather than declaring
    none, so "cannot paginate" is on the record.
    """
    metric_args = {"surface_area": 412.5, "u_value": 0.15, "delta_t": 20.0,
                   "metric": "heat_loss_rate"}
    metric = _payload(gt.query_passivhaus_metric, metric_args, graph_ctx)
    assert _continuation("query_passivhaus_metric", metric_args, metric) is None

    bridge_args = {"junction_id": "module_vertical_timber"}
    bridge = _payload(gt.get_thermal_bridge_data, bridge_args, graph_ctx)
    assert _continuation("get_thermal_bridge_data", bridge_args, bridge) is None


def test_compare_files_continuation_golden():
    """A whole diff says so, and `complete` here is proved by the engine's counts.

    `derivation.diff_graphs` walks the full node intersection with no early stop,
    so `changed_count`, `only_in_a_count` and `only_in_b_count` are measurements.
    Three changed cells and one coordinate unique to each side, none of them cut.
    """
    args = {"file_b": "variant.xlsx"}
    value = _compare_payload()

    assert (value["changed_count"], value["only_in_a_count"],
            value["only_in_b_count"]) == (3, 1, 1)
    assert _continuation("compare_files", args, value) == {
        "shown": 5, "total": 5, "basis": "complete", "next_arg": None}


def test_a_diff_is_complete_only_when_all_three_row_families_are_whole():
    """The reason the descriptor sums instead of describing `changed` alone.

    A diff with every changed cell shown but 200 of 5,000 coordinates unique to A
    would report `complete` — "nothing was left out" about a result that left out
    4,800 rows. Both halves are asserted: the changed rows cut on their own, and
    the coordinates cut on their own, each still reporting `capped_by_limit`.

    `compare_files` advertises `file_a` and `file_b` and nothing else, so there is
    no argument that returns more of this result and `next_arg` is None on every
    path. That is the rule that stops a descriptor inventing the `offset` that 0
    of the platform's 26 tools accepts.
    """
    changed = derivation.diff_graphs(
        _FakeGraph({f"S!A{i}": {"sheet": "S", "value": i} for i in range(60)}),
        _FakeGraph({f"S!A{i}": {"sheet": "S", "value": i + 1} for i in range(60)}))
    cut_rows = {"file_a": "a.xlsx", "file_b": "b.xlsx", **changed,
                "changed": changed["changed"][:25]}
    assert _continuation("compare_files", {}, cut_rows) == {
        "shown": 25, "total": 60, "basis": "capped_by_limit", "next_arg": None}

    # Every changed row shown, and the coordinates unique to one side cut instead.
    wide = derivation.diff_graphs(
        _FakeGraph({f"Old!B{i}": {"sheet": "Old", "value": i} for i in range(500)}),
        _FakeGraph({"S!A1": {"sheet": "S", "value": 1}}))
    only_side = {"file_a": "a.xlsx", "file_b": "b.xlsx", **wide,
                 "changed": wide["changed"][:25]}
    assert only_side["changed_count"] == 0 and only_side["only_in_a_count"] == 500
    assert len(only_side["only_in_a"]) == 200, "diff_graphs' own 200-row limit"
    assert _continuation("compare_files", {}, only_side) == {
        "shown": 201, "total": 501, "basis": "capped_by_limit", "next_arg": None}


def test_list_component_options_continuation_golden():
    """The one tool of the seven whose `next_arg` is advertised AND provably useful.

    `usable` is built from every non-placeholder row of the validation list and
    only then cut to `limit`, so `usable_count` is a real total: four of the
    reference workbook's 84 certified glazings are shown, and raising `limit` to
    the 60 the executor clamps at returns more of them.
    """
    args = {"lever": "glazing_component"}
    value = _lco_payload(_GLAZINGS, [], {})

    assert value["usable_count"] == 84 and len(value["options"]) == 4
    assert _continuation("list_component_options", args, value) == {
        "shown": 4, "total": 84, "basis": "capped_by_limit",
        "next_arg": {"name": "limit", "value": 60}}


def test_the_option_continuation_stops_offering_a_limit_that_is_already_maxed():
    """A continuation that does not continue is worse than none.

    At the executor's ceiling a bigger `limit` is clamped straight back down, so
    the model would spend a session-backed call to receive the identical rows and
    be told the same thing again. `next_arg` is withheld, and `total` still says
    how many exist — the descriptor stays informative without being actionable,
    which is the honest shape when the knob is at its stop.
    """
    names = [f"{i}ud-glazing" for i in range(gac._OPTION_LIMIT_CEILING)]
    value = {**_lco_payload(names, [], {}), "returned": len(names)}

    descriptor = _continuation("list_component_options", {}, value)
    assert descriptor == {"shown": 60, "total": 84, "basis": "capped_by_limit",
                          "next_arg": None}


def test_the_option_ceiling_is_the_one_the_executor_actually_clamps_to():
    """`_OPTION_LIMIT_CEILING` is a copy, so it is CHECKED rather than trusted.

    It cannot be imported: `app/tool_specs/*` is imported by
    `tool_spec.load_specs()` and `toolkit` imports `tool_spec`, so the import
    would be a cycle in service of one integer. A test can import both, so the
    coupling is asserted here — against the executor's constant AND against the
    description the model actually reads, because those are the two things that
    would have to move together and the second is the one a refactor forgets.
    """
    assert gac._OPTION_LIMIT_CEILING == toolkit._OPTION_ROWS_MAX
    described = _spec("list_component_options").parameters["properties"]["limit"]
    assert f"1-{gac._OPTION_LIMIT_CEILING}" in described["description"]


def test_a_complete_result_offers_nothing_to_continue_to():
    """`complete` forces `total == shown` and forbids `next_arg`, on both classes.

    Asserted over the two tools built in this module rather than through
    `check_continuation`, which is the code that enforces it: a test that
    delegates its assertion to the thing it guards goes green the moment that
    thing is loosened.
    """
    whole_options = {**_lco_payload(_GLAZINGS, [], {}),
                     "usable_count": len(_GLAZINGS), "truncated": False}
    for name, args, value in (("compare_files", {}, _compare_payload()),
                              ("list_component_options", {}, whole_options)):
        descriptor = _continuation(name, args, value)
        assert descriptor["basis"] == "complete", name
        assert descriptor["total"] == descriptor["shown"], name
        assert descriptor["next_arg"] is None, name


def test_a_lever_that_writes_more_slots_than_it_lists_is_not_complete():
    """`write_targets` is `targets[:8]` beside a real `write_target_count`.

    So a lever writing more than eight slots would otherwise let a payload whose
    option list is whole report that nothing was left out, while eight of twelve
    cells the write would touch are missing from the page. The options are still
    all of them, so `shown == total` — and `basis` is what carries the difference,
    which is why the two are read separately rather than one being inferred from
    the other.
    """
    value = {**_lco_payload(_GLAZINGS, [], {}),
             "usable_count": len(_GLAZINGS), "truncated": False,
             "write_targets": [f"Variants!G{600 + i}" for i in range(8)],
             "write_target_count": 12}

    assert _continuation("list_component_options", {}, value) == {
        "shown": 4, "total": 4, "basis": "capped_by_limit", "next_arg": None}


def test_no_continuation_here_names_an_argument_its_tool_does_not_advertise():
    """The rule the whole descriptor contract exists for, checked on this group.

    Measured over the live registry: 0 of the 26 advertised input schemas has an
    `offset`, so a footer saying "use offset=13 to continue" would name a
    non-existent argument on every one of them. `next_arg.name` is read straight
    out of `parameters.properties` here rather than through `check_continuation`,
    for the same reason the assertion above does not delegate.
    """
    cases = [
        ("get_node_neighbors", {"node_id": "S!A1", "max_nodes": 2}),
        ("trace_cell", {"coord": "S!A1", "max_nodes": 3}),
        ("search_nodes", {"query": "windows", "limit": 1}),
        ("list_component_options", {"lever": "glazing_component"}),
        ("compare_files", {"file_b": "variant.xlsx"}),
    ]
    values = {"list_component_options": _lco_payload(_GLAZINGS, [], {}),
              "compare_files": _compare_payload()}
    named = 0
    for name, args in cases:
        value = values.get(name)
        if value is None:
            continue
        descriptor = _spec(name).continuation(args, value)
        next_arg = (descriptor or {}).get("next_arg")
        if next_arg is None:
            continue
        named += 1
        advertised = _spec(name).parameters.get("properties") or {}
        assert next_arg["name"] in advertised, (
            f"{name}: next_arg names {next_arg['name']!r}, not one of "
            f"{sorted(advertised)}")
    assert named, "no case exercised a populated next_arg"


# ── B1: the descriptor counts what the RENDER emitted ────────────────────────
#
# The five tools whose renders shed rows against `_BODY_BUDGET_CHARS`. Every case
# below is driven at the tool's own advertised default or ceiling with
# production-shaped rows — a 297-character formula (p99 on the real compiled
# graph) and a long German named range — because that is the shape that made the
# renders shed in production, and a minimal fixture does not.

_SHEDDING_FORMULA = "=" + "A1+" * 98 + "A1"                 # 297 chars, ~p99


def _wide_nodes(n: int) -> list[dict]:
    """``n`` production-shaped node rows, each with a coordinate unique to it."""
    return [{"coordinate": f"Sheet{i // 50}!A{i}", "sheet": f"Sheet{i // 50}",
             "value": 12345.6789 + i, "formula": _SHEDDING_FORMULA,
             "taxonomy": "CATEGORY_C",
             "named_range": f"Sehr_Langer_Deutscher_Name_{i}"} for i in range(n)]


def _delivered(page: str, marks: list[str]) -> int:
    """How many of ``marks`` reached the page — counted, not asked for.

    Each mark is a string only one row of the payload carries, so this is an
    independent count of delivery: it reads the page and never the descriptor,
    which is the whole point of a check on a descriptor that used to be computed
    from the payload.

    The marks carry their own separator (``"Sheet0!A1 = "``, not ``"Sheet0!A1"``)
    because a bare coordinate is a PREFIX of another one — ``Sheet0!A1`` sits
    inside ``Sheet0!A10`` — and a probe that over-counts would agree with a
    descriptor that over-counts. Asserted here rather than assumed: the marks must
    be pairwise non-containing, or this function measures nothing.
    """
    assert not any(a != b and a in b for a in marks for b in marks), (
        "the marks are not distinguishable, so this count is not a measurement")
    return sum(1 for mark in marks if mark in page)


def _shedding_cases() -> list[tuple[str, dict, dict, list[str], int]]:
    """``(tool, args, payload, per-row marks, rows the payload holds)``, all five."""
    nodes = _wide_nodes(60)
    neighbours = _wide_nodes(40)
    matches = _wide_nodes(50)
    names = [f"{90 - i}ud-Certified glazing variant {i}" for i in range(60)]
    changed = {f"S!A{i}": {"sheet": "S", "value": i * 1.0001,
                           "formula": _SHEDDING_FORMULA} for i in range(300)}
    after = {f"S!A{i}": {"sheet": "S", "value": i * 1.0002,
                         "formula": _SHEDDING_FORMULA + "+A2"} for i in range(300)}
    diff = derivation.diff_graphs(_FakeGraph(changed), _FakeGraph(after))
    return [
        # trace_cell at its advertised `max_nodes` default of 60 — the tech
        # lead's own reproduction of B1.
        ("trace_cell", {"coord": nodes[0]["coordinate"], "max_nodes": 60},
         {"coord": nodes[0]["coordinate"], "center": nodes[0], "nodes": nodes[1:],
          "returned": 60, "reached": 60, "truncated": False},
         [f'{r["coordinate"]} = ' for r in nodes], 60),
        # get_node_neighbors at its advertised `max_nodes` default of 40.
        ("get_node_neighbors",
         {"node_id": neighbours[0]["coordinate"], "max_nodes": 40},
         {"center": neighbours[0]["coordinate"], "direction": "both", "depth": 1,
          "nodes": neighbours, "edges": [], "returned": 40, "reached": 40,
          "truncated": False},
         [f'{r["coordinate"]} = ' for r in neighbours], 40),
        # search_nodes with every match returned — `limit` did not cut, the
        # render did.
        ("search_nodes", {"query": "a", "limit": 50},
         {"query": "a", "nodes": matches, "returned": 50, "match_count": 50,
          "scanned": 589838, "truncated": False},
         [f'{r["coordinate"]} = ' for r in matches], 50),
        # list_component_options at the 60 its `limit` clamps to.
        ("list_component_options", {"lever": "glazing_component"},
         {**_lco_payload(names, [], {}), "returned": 60, "usable_count": 60,
          "truncated": False},
         names, 60),
        # compare_files: 300 changed cells, cut by `diff_graphs` then `_MAX_ROWS`.
        ("compare_files", {"file_b": "b.xlsx"},
         {"file_a": "a.xlsx", "file_b": "b.xlsx", **diff,
          "changed": diff["changed"][:25]},
         [f'{row["coordinate"]}: ' for row in diff["changed"][:25]], 25),
    ]


_SHEDDING = _shedding_cases()


@pytest.mark.parametrize("name,args,value,marks,held", _SHEDDING,
                         ids=[case[0] for case in _SHEDDING])
def test_a_render_that_sheds_rows_reports_the_count_it_delivered(
        name, args, value, marks, held):
    """B1, pinned per tool: ``shown`` is what reached the page.

    Every one of these five reported ``{"shown": N, "total": N, "basis":
    "complete", "next_arg": null}`` before 2026-08-29 while its own page said "…
    M more not shown". Six mutually consistent numbers, all wrong — and
    ``complete`` is the one word that cannot be walked back, because
    ``list_component_options``' own ``window_warning`` tells the model that only
    the names in THIS list are safe to pass.

    Three assertions, and the first could not be made before: the descriptor's
    ``shown`` equals the rows COUNTED ON THE PAGE, found by looking for text only
    that row carries. The second is that it no longer says ``complete``. The third
    is that ``shown`` plus the page's own stated shed reconciles to what the
    payload held — so the trailer and the descriptor are two readings of one
    number rather than two numbers.
    """
    spec = _spec(name)
    page = assert_pure_render(spec, args, value)
    descriptor = assert_pure_continuation(spec, args, value, page=page)

    delivered = _delivered(page, marks)
    assert 0 < delivered < held, (
        f"{name}: this case must SHED to be the case it claims to be — "
        f"{delivered} of {held} rows delivered")
    assert descriptor is not None, f"{name}: the shed page lost its descriptor"
    assert descriptor["shown"] == delivered, (
        f"{name}: descriptor says shown={descriptor['shown']} while {delivered} "
        f"of {held} rows are on the page")
    assert descriptor["basis"] != "complete"
    assert descriptor["shown"] + tool_spec.page_shed_count(page) == held, (
        f"{name}: the page's own trailer and the descriptor disagree about the "
        f"same list")


@pytest.mark.parametrize("name,args,value,marks,held", _SHEDDING,
                         ids=[case[0] for case in _SHEDDING])
def test_a_shed_descriptor_survives_the_contract_gate_instead_of_being_dropped(
        name, args, value, marks, held):
    """Honest is not enough — it has to reach the model.

    ``tool_spec.continuation_for`` refuses a ``complete`` over a page that admits
    withholding rows and DROPS the descriptor. That refusal is correct, and it is
    not a fix: the result then travels with no note at all, which is the state
    these five were in the moment RA's page rule landed. So the check is that the
    descriptor comes back through the production call site with the page attached,
    not merely that the callable returned something.
    """
    spec = _spec(name)
    page = spec.render(args, value)
    assert tool_spec.continuation_for(spec, args, value, page=page) is not None
    assert tool_spec.check_continuation(
        spec, spec.continuation(args, value), page=page) == []


def test_no_shed_page_offers_an_argument_that_would_change_nothing():
    """A knob that feeds more rows to a shedding render is a false promise.

    `next_arg` is "the argument to change to see more". When the render is the
    thing that cut, raising `limit` or `max_nodes` hands it more rows to shed and
    the model spends a session-backed call — 120 s of declared ceiling — to
    receive a page of the same length. So every `render_capped`, and every
    `early_stopped` over a shed page, withholds it.
    """
    for name, args, value, _marks, _held in _SHEDDING:
        descriptor = _spec(name).continuation(args, value)
        assert descriptor["next_arg"] is None, (name, descriptor)


def test_the_names_trailer_stops_telling_the_model_to_raise_a_limit_it_cannot():
    """Point 3: whatever this page advises has to be an action the model can take.

    `limit` is advertised "Options to return (1-60, default 30)" and the executor
    clamps at `_OPTION_ROWS_MAX`, so 60 is a stop and not a step — and when the
    RENDER is what dropped the names, no `limit` at all puts them back. The old
    trailer said "raise `limit` rather than guessing one" on both pages. What
    replaces it is the sentence that is true either way, and it is the
    safety-critical one: only the names above are safe to copy.
    """
    names = [f"{90 - i}ud-Certified glazing variant {i}" for i in range(60)]
    ranked = [{"value": n, "ug": 0.5 + i / 100} for i, n in enumerate(names[:12])]
    value = {**_lco_payload(names, ranked, {n: {"ug": 0.5 + i / 100}
                                            for i, n in enumerate(names)}),
             "returned": 60, "usable_count": 84}
    text = _spec("list_component_options").render({}, value)

    assert "more names not shown" in text
    assert "raise `limit` rather than guessing one" not in text
    assert "only the names above are safe to copy" in text
    # And the head line's own advice is conditional on the same ceiling.
    assert (f"TRUNCATED, and `limit` is already at its "
            f"{gac._OPTION_LIMIT_CEILING} ceiling") in text
    assert "TRUNCATED, raise `limit` for the rest" not in text

    # This is the reference workbook's own shape — 84 usable certified glazings,
    # `limit` clamped to 60, an attribute row per returned name — and it is the
    # payload the `window_warning` matters most on. Measured: 39 of the 60 names
    # the payload carried reach the page. The old descriptor said `{"shown": 60,
    # "total": 84, "basis": "capped_by_limit"}`, overstating the safe-to-copy list
    # by 21 names; the tool's own warning says a name that is not in THIS list may
    # break the workbook's model, caught only at recalculation.
    delivered = sum(1 for n in names if f"\n  {n}\n" in text or text.endswith(f"\n  {n}"))
    assert delivered == 39, f"re-measure: {delivered} names delivered, not 39"
    assert _continuation("list_component_options", {}, value) == {
        "shown": 39, "total": 84, "basis": "render_capped", "next_arg": None}


def test_the_names_head_still_says_raise_limit_when_raising_it_would_work():
    """The other half, so the sentence above is a condition and not a deletion.

    Below the ceiling with the producer's own slice in force, a higher `limit` DOES
    return names this call did not — the head line says so, and the descriptor
    names the argument.
    """
    value = _lco_payload(_GLAZINGS, [], {})               # 4 of 84, truncated
    text = _spec("list_component_options").render({}, value)

    assert "TRUNCATED, raise `limit` for the rest" in text
    assert _continuation("list_component_options", {}, value)["next_arg"] == {
        "name": "limit", "value": 60}


def test_a_loss_the_descriptor_publishes_no_population_for_costs_the_total():
    """The corner where `total` is `null` on purpose, so nobody re-derives it.

    `list_component_options` publishes ONE population — the option names — and
    `attributes` is a decoration of names that are already on the page. Losing an
    attribute row hides a number about a name the model can still see and copy, so
    it cannot shrink `shown`; what it must do is stop the page claiming
    `complete`. With the names whole that leaves `total == shown`, which
    `check_continuation` forbids for `render_capped` — correctly, because that
    pair IS `complete` with another label. `total: null` is the honest reading:
    the page cut something nobody counted.
    """
    names = [f"{90 - i}ud-glazing {i}" for i in range(60)]
    attributes = {n: {"ug": 0.5 + i / 100, "g": 0.6 - i / 1000,
                      "psi_installation": 0.04 + i / 1000}
                  for i, n in enumerate(names)}
    value = {**_lco_payload(names, [], attributes), "returned": 60,
             "usable_count": 60, "truncated": False}

    page = _spec("list_component_options").render({}, value)
    descriptor = _continuation("list_component_options", {}, value)

    assert all(n in page for n in names), "every NAME is on the page"
    assert "more attribute rows not shown" in page
    assert descriptor == {"shown": 60, "total": None, "basis": "render_capped",
                          "next_arg": None}


def test_an_edge_the_page_dropped_costs_the_total_and_never_the_node_count():
    """`get_node_neighbors` publishes one population — its node rows.

    `edges` cannot be a second one: the executor builds them as
    `[...][: cap * 4]` and publishes NO count beside the slice, so `len(edges)` is
    what arrived and not what exists. Claiming it as a population would be the
    `"total": len(hits)` defect this group already removed from three tools.

    So a dropped edge cannot shrink `shown` — the node rows are all there and the
    model can still read every one — but it does stop the page claiming
    `complete`, and with the nodes whole that leaves `total == shown`, which
    `check_continuation` forbids under `render_capped`. `total: null` is the
    honest reading and is what comes out.
    """
    nodes = _wide_nodes(10)
    edges = [{"from": f"Sheet0!A{i}", "to": f"Sheet0!A{(i + 1) % 10}"}
             for i in range(10)]
    value = {"center": nodes[0]["coordinate"], "direction": "both", "depth": 1,
             "nodes": nodes, "edges": edges, "returned": 10, "reached": 10,
             "truncated": False}

    page = _spec("get_node_neighbors").render({}, value)
    assert all(f'{r["coordinate"]} = ' in page for r in nodes), "every NODE row"
    assert "more edges not shown" in page
    assert _continuation("get_node_neighbors", {}, value) == {
        "shown": 10, "total": None, "basis": "render_capped", "next_arg": None}
    # And the producer, reading the payload alone, still says `complete` — which
    # is why the correction lives on this side of the seam.
    assert gt.CONTINUATIONS["get_node_neighbors"]({}, value)["basis"] == "complete"


def test_the_window_tools_keep_the_scan_count_a_relabelling_would_have_cost():
    """A shed page does not turn `early_stopped` into `render_capped`.

    Both are true of a cone the walk abandoned and the render then cut, and the
    contract allows one basis. `early_stopped` is kept because it is the stronger
    statement — `total: null`, nobody counted the rest — and because it is the
    only basis allowed to carry `scanned`, which is a measurement this walk
    actually made. Relabelling would trade a number for an adjective.
    """
    nodes = _wide_nodes(60)
    value = {"coord": nodes[0]["coordinate"], "center": nodes[0],
             "nodes": nodes[1:], "returned": 60, "reached": 4096,
             "truncated": True}
    args = {"coord": nodes[0]["coordinate"], "max_nodes": 60}

    descriptor = _continuation("trace_cell", args, value)
    assert descriptor["basis"] == "early_stopped"
    assert descriptor["scanned"] == 4096 and descriptor["total"] is None
    assert descriptor["shown"] < 60
    # The producer offered `max_nodes=120` here; the shed page withdraws it.
    assert gt.CONTINUATIONS["trace_cell"](args, value)["next_arg"] == {
        "name": "max_nodes", "value": 120}
    assert descriptor["next_arg"] is None


def test_a_page_that_dropped_nothing_still_says_complete():
    """The correction must not make `complete` unreachable — that is its own lie.

    Two shapes that genuinely leave nothing out — a cone whose frontier emptied
    and a diff with every row shown — still report it, with `total == shown` and
    no `next_arg`. A `basis` nobody can reach is a contract that has stopped
    describing anything.
    """
    small = _wide_nodes(3)
    neighbours = {"center": small[0]["coordinate"], "direction": "both", "depth": 1,
                  "nodes": small, "edges": [], "returned": 3, "reached": 3,
                  "truncated": False}
    assert _continuation("get_node_neighbors", {}, neighbours) == {
        "shown": 3, "total": 3, "basis": "complete", "next_arg": None}
    assert _continuation("compare_files", {}, _compare_payload()) == {
        "shown": 5, "total": 5, "basis": "complete", "next_arg": None}


def test_a_payload_this_module_cannot_read_costs_the_note_and_never_the_result():
    """A continuation declines rather than guessing, and never raises.

    `tool_spec.continuation_for` catches a raising callable and drops the
    descriptor, which is the right production behaviour and a bad thing to depend
    on: "declined for a stated reason" and "crashed and was swallowed" are
    different states to debug. These shapes are declined at the top of each
    callable instead, so the result — which may have cost a 55-second
    recalculation — goes out with no note and no log noise.
    """
    for value in (None, [], "changed", {}, {"changed": None},
                  {"changed": [], "only_in_a": [], "only_in_b": [],
                   "changed_count": True, "only_in_a_count": 0,
                   "only_in_b_count": 0}):
        assert gac._continuation_compare_files({}, value) is None, value
    # A total below what is already on the page is a self-contradicting payload,
    # not a smaller answer: 2 rows cannot be "2 of 1".
    assert gac._continuation_list_component_options(
        {}, {**_lco_payload(_GLAZINGS, [], {}), "usable_count": 1}) is None
    # And the same for the three wrapped graph tools, whose continuations now
    # BUILD A PAGE before they read anything. A render raises on a non-dict, so
    # the shape has to be refused before the page rather than caught after it:
    # `continuation_for` would swallow the AttributeError and log, which turns a
    # decision into a crash report on a result that may have cost 55 seconds.
    for name in ("trace_cell", "get_node_neighbors", "search_nodes"):
        for value in (None, [], "changed", 7):
            assert _spec(name).continuation({}, value) is None, (name, value)


# ── the contract itself ──────────────────────────────────────────────────────

def test_every_spec_this_module_declares_is_inside_the_validator_subset():
    """Checked for all seven whatever ``PLATFORM_HARNESS_GRAPH_TOOLS`` says.

    ``SpecRegistry.register`` refuses a schema outside the subset, but the five
    graph specs are registered only under that flag — so with it off nobody would
    ever check them. This puts the check back in both configurations.
    """
    assert len(gac.SPECS) == 7
    for spec in gac.SPECS:
        assert check_schema(spec.output_schema) == [], spec.name


def test_the_seven_names_match_what_the_platform_can_dispatch():
    from app import toolkit

    names = {spec.name for spec in gac.SPECS}
    assert names <= set(toolkit.EXECUTORS)
    assert names <= tool_spec.registered_names()


def test_parameters_are_the_live_input_schema_not_a_second_copy():
    """Identity, not equality: a copy is a copy that drifts.

    ``parameters`` goes verbatim onto the wire to an OpenAI-compatible endpoint,
    so the spec has to carry the same object the model is shown rather than a
    hand-written twin of it.
    """
    advertised = {entry["function"]["name"]: entry["function"]["parameters"]
                  for entry in tool_schemas.TOOLS}
    for spec in gac.SPECS:
        assert spec.parameters is advertised[spec.name], spec.name


def test_no_spec_here_declares_a_timeout_it_cannot_keep():
    """CORRECTED 2026-08-31, and the direction of the correction is the point.

    This test used to read
    ``test_every_timeout_is_a_positive_ceiling_and_the_cheap_two_are_the_cheapest``
    and pinned seven declarations: 300.0 on ``compare_files``,
    ``settings.BRAIN_EXPENSIVE_TOOL_S`` on the two that touch no workbook, 120.0
    on the other four. Every one of those numbers was anchored to a real
    measurement of the WORKLOAD, and every one was a promise about STOPPING that
    the tool could not keep, which is a different claim and the only one
    ``timeout_s`` makes (``tool_spec.ToolSpec``).

    Measured through the real ``toolkit.dispatch`` seam against the real
    589,838-node compiled graph, each budget replaced by 1 ms — already spent
    before the executor's first statement — with a read-counting ``CancelToken``:
    **all seven ran to completion or to their own unrelated error, with zero token
    reads.** ``compare_files`` delivered a complete comparison 2.043 s after being
    handed a 1 ms budget. The full table is in
    ``app/tool_specs/graph_and_compare.py``'s registration block; the gate that
    keeps it honest is ``tests/test_timeout_declaration.py``.

    So the assertion is not weakened, it is inverted: the fleet-wide rule
    (declaration implies a passing drive case) lives in that gate, and what
    belongs *here* is the fact about THIS file — it declares none.
    """
    timeouts = {spec.name: spec.timeout_s for spec in gac.SPECS}
    assert set(timeouts) == {
        "list_component_options", "compare_files", "get_node_neighbors",
        "query_passivhaus_metric", "get_thermal_bridge_data", "search_nodes",
        "trace_cell"}, "the census below is over all seven of this module's specs"
    assert timeouts == {name: None for name in timeouts}, (
        "a timeout_s here is a promise to stop; add the tool to DRIVE_CASES in "
        "tests/test_timeout_declaration.py and make it pass first")


def test_no_render_mutates_the_payload_it_was_handed(graph_ctx):
    """The same ``data`` object goes to ``events.tool_result`` for the client.

    ``assert_pure_render`` checks this per golden; this checks it once across all
    seven at the same time, against a deep snapshot including key order.
    """
    payloads = {
        "get_node_neighbors": _payload(gt.get_node_neighbors,
                                       {"node_id": "Verification!I36"}, graph_ctx),
        "trace_cell": _payload(gt.trace_cell, {"coord": "Verification!I36"},
                               graph_ctx),
        "search_nodes": _payload(gt.search_nodes, {"query": "windows"}, graph_ctx),
        "query_passivhaus_metric": _payload(
            gt.query_passivhaus_metric, {"surface_area": 100, "u_value": 0.15}, {}),
        "get_thermal_bridge_data": _payload(
            gt.get_thermal_bridge_data, {"junction_id": "module_vertical_timber"}, {}),
        "compare_files": _compare_payload(),
        "list_component_options": _lco_payload(_GLAZINGS, [], {}),
    }
    for name, value in payloads.items():
        before = copy.deepcopy(value)
        args = {"probe": "unused"}
        assert_pure_render(_spec(name), args, value)
        assert value == before, name
        assert list(value) == list(before), name
        assert args == {"probe": "unused"}, name


def test_every_golden_payload_conforms_to_its_own_schema(graph_ctx):
    """A payload the schema rejects would make the golden prove only itself."""
    checks = [
        ("get_node_neighbors", _payload(gt.get_node_neighbors,
                                        {"node_id": "Verification!I36"}, graph_ctx)),
        ("trace_cell", _payload(gt.trace_cell, {"coord": "Verification!I36"},
                                graph_ctx)),
        ("search_nodes", _payload(gt.search_nodes, {"query": "windows"}, graph_ctx)),
        ("compare_files", _compare_payload()),
        ("list_component_options", _lco_payload(_GLAZINGS, [], {})),
    ]
    for name, value in checks:
        assert validate(_spec(name), value) == [], name


def test_the_schemas_refuse_a_boolean_where_a_figure_belongs():
    """``True`` is an ``int`` in Python and would serialise as a measurement.

    The one that matters here is ``psi``: a junction whose ψ arrived as ``true``
    would render as ``psi = true W/(mK)`` and cite as a thermal bridge.
    """
    broken = {"junction_id": "x", "psi": True}
    assert validate(_spec("get_thermal_bridge_data"), broken) == [
        "$.psi: expected number or null, got boolean"]

    metric = {"metric": "transmission_coefficient", "surface_area": 100.0,
              "u_value": 0.15, "value": True, "unit": "W/K", "formula": "H_tr = U * A",
              # Required since W6.2 — this tool mints no citable ref, so its
              # payload has to state where the inputs came from.
              "inputs_source": "caller_supplied", "caveat": "…"}
    assert validate(_spec("query_passivhaus_metric"), metric) == [
        "$.value: expected number, got boolean"]


# ── the presentation card ────────────────────────────────────────────────────
#
# `list_component_options` declares `{"card": "options"}` and the other six of
# this module's seven declare nothing. The module docstring carries the rule —
# the card is claimed by the tool whose payload a view already renders, and by no
# other — and the last two tests in this section are what hold it: one reads the
# client and proves the view exists, the other proves the six that stay silent
# have no view to claim.
#
# `presentation_meta` is held to `render`'s purity rule by
# `tool_spec.assert_pure_render`, which is the harness every test here goes
# through. It is NOT a complete check of that rule, and the gap is measured
# rather than assumed: `tool_spec.py:1305-1313` calls `presentation_meta` TWICE,
# both times on the same objects, where the render gets a third call on
# independently-constructed EQUAL objects (`tool_spec.py:1297`) — the call that
# catches a memo keyed on `id(value)`. The harness docstring at
# `tool_spec.py:1266` says "the same four properties" and, read against its own
# body, promises one more than it performs. That is `tool_spec.py`'s to correct;
# what this module can do is not rely on the missing half, so
# `test_the_card_is_a_function_of_nothing_at_all` makes the third call here.

CARD_TOOL = "list_component_options"
CARD_KIND = "options"

#: card kind -> the client component that renders it, for every card this module
#: declares. Read from `web/src/components/ToolResultView.tsx`, not imported —
#: Python cannot import TSX, and a name copied without a check is the drift this
#: section exists to catch, so the tests at the end read that file and check it.
#:
#: A MAP looked up by the card the SPEC declares, rather than one constant beside
#: `CARD_KIND`: re-declaring the card as another of the seven — `graph`, say,
#: which fits a formula-path payload and has no view — has to fail here, not pass
#: by naming a component that was chosen for the old card.
CARD_VIEWS = {"options": "ComponentOptionsView"}

TOOL_RESULT_VIEW_TSX = (pathlib.Path(__file__).resolve().parents[2]
                        / "web" / "src" / "components" / "ToolResultView.tsx")


def _tool_views() -> dict[str, str]:
    """`TOOL_VIEWS` from the client, parsed as ``{key: component name}``.

    Deliberately NOT a regex over the whole file: the block is located by its
    declaration and closed at the first line that is exactly ``};``, so a later
    map with the same row shape elsewhere in the file cannot be mistaken for this
    one. A missing file, a missing block or an unterminated one FAILS rather than
    yielding ``{}`` — an empty registry would make every assertion below vacuous,
    which is the one failure mode a gate may not have.
    """
    assert TOOL_RESULT_VIEW_TSX.is_file(), (
        f"{TOOL_RESULT_VIEW_TSX} is missing — the file that holds every card's "
        "view. A card with no view is the defect this section exists to catch, "
        "so this is a failure and not a skip.")
    text = TOOL_RESULT_VIEW_TSX.read_text(encoding="utf-8")
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln.startswith("const TOOL_VIEWS")]
    assert len(starts) == 1, (
        f"expected exactly one TOOL_VIEWS declaration in "
        f"{TOOL_RESULT_VIEW_TSX.name}, found {len(starts)} — that file's own "
        "docstring says the key domain is declared once, and two declarations "
        "are the split domain it removed.")
    views: dict[str, str] = {}
    for line in lines[starts[0] + 1:]:
        if line.strip() == "};":
            return views
        row = line.strip().rstrip(",")
        if not row or row.startswith("//"):
            continue
        key, _, component = row.partition(":")
        views[key.strip()] = component.strip()
    raise AssertionError(
        f"TOOL_VIEWS in {TOOL_RESULT_VIEW_TSX.name} is not closed by a line "
        "reading `};` — the loop above would have read the rest of the file as "
        "registry rows.")


def test_only_the_tools_with_a_view_declare_a_card():
    """Four of the seven declare one; the three with no view declare none.

    The module docstring's paragraph used to read "No ``presentation_meta`` on any
    of the seven, deliberately", and its reason — "inventing one would add a
    surface nothing consumes" — expired when Wave 3 minted the consumer
    (``events.tool_result``'s optional ``card``). This asserts what replaced it.

    2026-09-01: ``search_nodes``, ``trace_cell`` and ``get_node_neighbors`` joined
    on the new ``cells`` kind. Their ``nodes[]`` rows carry byte-identical field
    sets, so one view serves all three — and ``get_node_neighbors`` earns it
    outright rather than by family resemblance: it emits ``reached`` and
    ``truncated`` as its fifth and sixth scalars, so ``brain._summarise``'s four
    slots never reach them AND they sit past the client's 2,000-character slice.
    Its own statement that the answer is PARTIAL was invisible at both levels.

    The three that stay silent are silent on method, not by omission.
    ``compare_files`` has never been measured on two real workbooks — the only
    payload anyone has is the degenerate identical-file case — and designing a
    view from a schema reading is how a card ends up promising a shape nobody has
    seen. ``get_thermal_bridge_data`` returns indicative defaults for 23 of its 28
    entries, so a table would lend them a precision they do not have.
    ``query_passivhaus_metric`` returns four scalars, and a view around four
    scalars is worse than the four scalars.
    """
    declared = {spec.name: spec.presentation_meta for spec in gac.SPECS}
    assert len(declared) == 7
    assert declared[CARD_TOOL] is gac._presentation_list_component_options
    for name in ("search_nodes", "trace_cell", "get_node_neighbors"):
        assert declared[name] is gac._presentation_cells, (
            f"{name} must share the module's one cells declaration, not a copy — "
            "five copies of one sentence is five places for it to drift")
    silent = sorted(n for n, meta in declared.items() if meta is None)
    assert silent == ["compare_files", "get_thermal_bridge_data",
                      "query_passivhaus_metric"]


def test_the_card_is_exactly_the_options_kind_and_nothing_else():
    """The golden. A card is a one-key literal, so this is its whole content."""
    assert _spec(CARD_TOOL).presentation_meta({}, {}) == {"card": CARD_KIND}


def test_the_card_is_one_of_the_seven_the_wire_will_carry():
    """Against ``events.CARD_KINDS`` itself, never against a copy of the word.

    ``graph_and_compare`` does not import ``app.events``: a spec module that
    imported the emitter to check its own spelling would put the vocabulary's
    only guard inside the thing it guards. This is where that check lives, so a
    typo is red in the fast suite instead of a WARNING line in production and a
    ``generic`` panel for the user.
    """
    from app import events

    assert CARD_KIND in events.CARD_KINDS
    assert _spec(CARD_TOOL).presentation_meta({}, {})["card"] in events.CARD_KINDS


def test_the_card_survives_the_emitter_rather_than_being_dropped_by_it():
    """The end of the wire, driven — membership proven where it is enforced.

    ``events.tool_result`` DROPS a card outside the seven and logs a WARNING, so
    "this string is in the frozenset" and "this string reaches the client" are two
    different facts. This asserts the second one, on a real payload.
    """
    from app import events

    value = _lco_payload(_GLAZINGS, [], {})
    meta = _spec(CARD_TOOL).presentation_meta({"lever": "glazing_component"}, value)
    event = events.tool_result("call_1", CARD_TOOL, ok=True, data=value,
                               summary="84 options", card=meta["card"])
    assert event["card"] == CARD_KIND


def test_the_card_is_a_function_of_nothing_at_all():
    """Pure and deterministic under three calls, across four payload shapes.

    ``assert_pure_render`` is the harness and makes the first two calls plus the
    mutation check; the third — on independently-constructed EQUAL objects, which
    is what catches a memo keyed on ``id(value)`` — is made here because that
    harness makes it for ``render`` (``tool_spec.py:1297``) and not for
    ``presentation_meta`` (``tool_spec.py:1305-1313``, measured by reading it).

    The four shapes are ones this module already exercises: the golden, an 84-name
    catalogue that overruns the body budget, a cell no lever writes, and a value
    that is not a mapping at all. All four must give the same card — a tool whose
    card changed with its payload would open two different panels for one tool and
    the user could not see why.
    """
    spec = _spec(CARD_TOOL)
    ranked = [{"value": n, "ug": 0.51 + i / 100} for i, n in enumerate(_GLAZINGS)]
    names = [f"{90 - i}ud-Certified glazing variant {i}" for i in range(84)]
    no_lever = _lco_payload(["a-Type 1.1"], [], {})
    no_lever["lever"] = None
    no_lever["apply_with"] = {"tool": None, "how": "No lever writes Windows!F23"}
    shapes = [
        ({"lever": "glazing_component"},
         _lco_payload(_GLAZINGS, ranked,
                      {r["value"]: {"ug": r["ug"]} for r in ranked})),
        ({"limit": 84}, _lco_payload(names, [], {n: {"ug": 0.5} for n in names})),
        ({}, no_lever),
        ({}, None),
    ]
    for args, value in shapes:
        first = spec.presentation_meta(args, value)
        second = spec.presentation_meta(args, value)
        third = spec.presentation_meta(copy.deepcopy(args), copy.deepcopy(value))
        assert first == second == third == {"card": CARD_KIND}, args
        if isinstance(value, dict):
            # The harness's own checks, over a payload it can also render.
            assert_pure_render(spec, args, value)


def test_a_caller_that_mutates_the_card_cannot_re_key_the_next_one():
    """A fresh dict per call, not a module constant handed out by reference.

    ``assert_pure_render`` compares two calls with ``_dump``
    (``tool_spec.py:1312``), so a shared object passes its purity check exactly as
    a fresh one does. This is the assertion that shared object would fail: one
    consumer popping ``card`` would otherwise re-key every subsequent call of this
    tool for the life of the worker, silently.
    """
    spec = _spec(CARD_TOOL)
    first = spec.presentation_meta({}, {})
    first.pop("card")
    first["card"] = "compliance"

    second = spec.presentation_meta({}, {})
    assert second == {"card": CARD_KIND}
    assert second is not first


def test_a_presentation_meta_that_raises_costs_the_card_and_never_the_result():
    """Log-only, driven through the seam production will use.

    ``tool_spec.presentation_meta_for`` swallows a raise into ``{}`` and a log
    line. This module's own meta cannot raise — it reads neither argument — so the
    property is proven on a spec built to raise, and the real one goes through the
    same function to show it reaches a value by that path. A 55-second
    recalculation must never be lost to a garnish.
    """
    real = _spec(CARD_TOOL)
    assert tool_spec.presentation_meta_for(real, {}, None) == {"card": CARD_KIND}

    def _boom(_args, _value):
        raise RuntimeError("presentation is not worth a measurement")

    broken = tool_spec.ToolSpec(
        name="broken_card", parameters={"type": "object", "properties": {}},
        output_schema={"type": "object", "additionalProperties": True},
        render=lambda args, value: "x", presentation_meta=_boom)
    assert tool_spec.presentation_meta_for(broken, {}, {"a": 1}) == {}


def test_the_card_this_module_declares_has_a_view_in_the_client():
    """The one that matters: a card naming no view is an empty expanded box.

    ``ToolResultView.tsx``'s own docstring records that defect — a name in the
    ``STRUCTURED_TOOLS`` Set but missing from the ``switch`` made
    ``ToolResultView`` return ``null`` into an already-committed bordered panel.
    A card is the same defect one layer up, so both halves are checked: the
    component is DEFINED in that file, and it is REGISTERED in the dispatch.

    The registry is keyed by tool NAME today (read 2026-08-30: 5 entries) and Wave
    3 may re-key it on ``card``. Both keys are accepted, because both are on the
    wire for this result — ``ToolResultEvent.name`` and ``ToolResultEvent.card`` —
    so either one reaches the view. A key that is neither would mean the client
    cannot get there from anything this tool sends, which is the failure.

    The card is read off the SPEC, not off ``CARD_KIND``, so re-declaring it as
    one of the six that have no panel fails here instead of passing on the old
    card's component name.
    """
    declared = _spec(CARD_TOOL).presentation_meta({}, {})["card"]
    component = CARD_VIEWS.get(declared)
    assert component is not None, (
        f"{CARD_TOOL} declares card {declared!r} and CARD_VIEWS names no client "
        f"component for it (has {sorted(CARD_VIEWS)}) — a card is a promise that "
        "a view is there.")

    views = _tool_views()
    text = TOOL_RESULT_VIEW_TSX.read_text(encoding="utf-8")
    assert f"function {component}(" in text, (
        f"{component} is not defined in {TOOL_RESULT_VIEW_TSX.name}")

    reachable = {key for key, registered in views.items() if registered == component}
    assert reachable, (
        f"{component} is defined but registered under no key in TOOL_VIEWS "
        f"({sorted(views)}) — card {declared!r} would render nothing.")
    assert reachable & {CARD_TOOL, declared}, (
        f"{component} is registered under {sorted(reachable)}, and the wire "
        f"carries neither: this result sends name={CARD_TOOL!r} and "
        f"card={declared!r}.")


def test_the_six_that_declare_no_card_have_no_view_to_claim_one():
    """The module docstring's rule, held from the client's side.

    "The card is claimed by the tool whose payload a view already renders, and by
    no other." If a view for ``compare_files`` or one of the five graph tools ever
    lands in ``TOOL_VIEWS``, this goes red — and the fix is to declare that tool's
    card, not to delete this test. A card the client cannot render is a promise
    broken quietly; a view the producer never points at is a panel nobody opens.
    """
    views = _tool_views()
    assert views, "TOOL_VIEWS parsed empty — every check below would be vacuous"
    silent = {spec.name for spec in gac.SPECS if spec.presentation_meta is None}
    claimed = sorted(silent & set(views))
    assert claimed == [], (
        f"{claimed} now has a view in {TOOL_RESULT_VIEW_TSX.name} but declares no "
        "presentation_meta — declare that tool's card in graph_and_compare.py "
        "rather than leaving the client to dispatch on the tool's name.")
