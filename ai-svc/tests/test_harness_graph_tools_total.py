"""Counting honesty in ``app/harness/graph_tools.py``.

The defect this module exists to keep fixed: every list in ``graph_tools``
published ``"total": len(rows)`` — the rows RETURNED, wearing the name of the
number they are a subset of — and ``search_nodes`` produced that name after
walking 3.39% of the graph.

Four separate falsehoods came out of that one shape. Each has a test below
carrying the number that was measured when it was reproduced against HEAD
(``4b2b2bc``) on this branch:

===  ==========================================================  ==================
#    what was wrong                                              measured at HEAD
===  ==========================================================  ==================
1    ``total`` could never exceed ``limit``                       500 matches -> ``total: 20``
2    a limit-capped result reported ``truncated: False``          380 matches hidden, silently
3    ``scanned`` overstated the walk by one                       20,001 for 20,000 visited
4    a cap-abandoned BFS reported ``truncated: False``            45 nodes unvisited, no note
===  ==========================================================  ==================

Defect 1 is the one with teeth, and the fixture in
:func:`test_search_nodes_finds_matches_beyond_the_old_scan_cap` is the miniature
of a real measurement: on the real 589,838-node
``phpp-graph/build/compiled_graph.json.gz``, ``search_nodes(query="window")``
returned **0** rows while **56,578** nodes matched, because iteration order puts
no ``Windows!`` cell in the first 20,000. The tool was not returning a sample of
the answer; it was returning a different answer.

Two things this module does NOT test, deliberately:

* ``app/tool_specs/graph_and_compare.py``'s schemas and renders. Another unit
  writes that file, and the payload rename below requires changes in it that are
  listed in this unit's report. Asserting here against a schema that is mid-edit
  would make this module's colour a function of another agent's timing.
* Anything through ``assert_conforms``, for the same reason — it validates
  against that pending ``output_schema``. The CONTINUATION half has no such
  coupling and is checked against the real frozen contract, through the real
  harness, in :func:`_wired`.
"""
from __future__ import annotations

import copy
import dataclasses

import pytest

from app import tool_spec
from app.harness import graph_tools as gt
import app.tool_specs  # noqa: F401  — registers the specs `_spec` looks up


# ── fakes ─────────────────────────────────────────────────────────────────────

# ── the shape of the real thing ───────────────────────────────────────────────
#
# `session.graph` IS A `GraphModel`, AND A `GraphModel` IS NOT A GRAPH. It is a
# container: `.graph` holds the dependency graph (an `nx.DiGraph` while compiling,
# a `CompactGraph` after `load`) and `.nodes` holds the node store. `predecessors`
# / `successors` / `edges` live on the graph; `nodes` and `named_ranges` live on
# the model.
#
# THE DOUBLE HERE USED TO PUT ALL OF THEM ON ONE OBJECT — a shape production never
# has — and that is why `get_node_neighbors` and `trace_cell` shipped raising
# `'GraphModel' object has no attribute 'predecessors'` on EVERY call while these
# tests were green. `coord in session.graph.nodes` resolves against the model, so
# the membership check passed and the walk on the next line died. A third site,
# `search_nodes`'s `.edges()`, had the same defect and was simply never reached.
#
# Split in two so the double cannot pass what the real object would fail.

class _FakeDag:
    """The graph half: traversal only, exactly like `CompactGraph`."""

    def __init__(self, pred=None, succ=None):
        self._pred = pred or {}
        self._succ = succ or {}

    def predecessors(self, n):
        return self._pred.get(n, set())

    def successors(self, n):
        return self._succ.get(n, set())

    def edges(self):
        # Sorted: an unsorted fixture would let a non-deterministic payload look
        # deterministic, and these tests assert exact dicts.
        for u in sorted(self._succ):
            for v in sorted(self._succ[u]):
                yield (u, v)


class _FakeGraph:
    """The model half: the node store and the names, and NO traversal methods."""

    def __init__(self, nodes, pred=None, succ=None):
        self.nodes = nodes
        self.named_ranges = {}
        self.graph = _FakeDag(pred, succ)


class _FakeSession:
    def __init__(self, nodes, pred=None, succ=None):
        self.graph = _FakeGraph(nodes, pred, succ)


class _ColumnarNodes(dict):
    """A node store with the ``NodeStore`` columnar API :func:`_iter_coord_label` prefers.

    ``node_ids()`` and ``column(key)`` return two parallel lists, which is the
    real store's shape (``phpp-graph/phpp/compact_graph.py``). ``_bad_length``
    makes the two disagree, so the guard against a short column is exercised
    rather than assumed — a short column would silently shorten every scan.
    """

    def __init__(self, *args, bad_length: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._bad_length = bad_length
        self.column_calls: list[str] = []

    def node_ids(self):
        return list(self)

    def column(self, key):
        self.column_calls.append(key)
        values = [(meta or {}).get(key) for meta in self.values()]
        return values[:-1] if self._bad_length else values


@pytest.fixture
def workbook(tmp_path):
    """A ctx the executors accept. ``_need_file`` is satisfied by a real file."""
    path = tmp_path / "reference_EN_V10.6.xlsx"
    path.write_bytes(b"PK")
    return {"file_path": str(path)}


@pytest.fixture
def session(monkeypatch):
    """Install a graph for the executors to read. Returns the installer."""
    def install(nodes, pred=None, succ=None):
        monkeypatch.setattr(gt, "_session",
                            lambda args, ctx: _FakeSession(nodes, pred, succ))
    return install


def _rows(prefix: str, count: int, label: str, start: int = 0) -> dict:
    return {f"{prefix}{i:04d}": {"sheet": prefix.rstrip("!"), "label": label,
                                 "value": float(i)}
            for i in range(start, start + count)}


def _star(width: int, leaves: int):
    """A centre with ``width`` successors, each carrying ``leaves`` of its own.

    The shape that makes a capped BFS abandon a non-empty frontier: the walk can
    fill its node cap at depth 1 and still have every leaf unvisited.
    """
    centre = "V!C0"
    nodes = {centre: {"sheet": "V", "value": 1.0, "label": "centre"}}
    succ = {centre: {f"V!S{i}" for i in range(width)}}
    for i in range(width):
        nodes[f"V!S{i}"] = {"sheet": "V", "value": float(i), "label": "branch"}
        succ[f"V!S{i}"] = {f"V!T{i}_{j}" for j in range(leaves)}
        for j in range(leaves):
            nodes[f"V!T{i}_{j}"] = {"sheet": "V", "value": 0.0, "label": "leaf"}
    return centre, nodes, succ


def _data(out: dict) -> dict:
    assert not out.get("error"), out
    return out["data"]


def _spec(name: str):
    spec = tool_spec.get(name)
    assert spec is not None, f"{name} has no registered spec"
    return spec


def _wired(name: str):
    """The registered spec with this module's continuation attached.

    ``dataclasses.replace`` on the frozen ``ToolSpec`` builds exactly the object
    ``app/tool_specs/graph_and_compare.py`` will build when it wires
    :data:`graph_tools.CONTINUATIONS`, so these tests run the REAL
    ``assert_pure_continuation`` — three calls, mutation checks, and
    ``check_continuation`` — against the real advertised ``parameters``. Without
    this the harness would return early on ``spec.continuation is None`` and
    assert nothing.
    """
    return dataclasses.replace(_spec(name), continuation=gt.CONTINUATIONS[name])


ALL_TOOLS = ("get_node_neighbors", "query_passivhaus_metric",
             "get_thermal_bridge_data", "search_nodes", "trace_cell")


# ── 1. the four defects ───────────────────────────────────────────────────────

def test_search_nodes_counts_every_match_not_only_the_returned_rows(
        session, workbook):
    """DEFECT 1. ``total: len(hits)`` could never exceed ``limit``.

    Measured at HEAD with this exact fixture: ``total: 20`` for 500 matching
    nodes — a shown-count wearing the name of a total, understating by 480.
    """
    session(_rows("Verification!A", 500, "psi bridge"))
    data = _data(gt.search_nodes({"query": "psi", "limit": 20}, workbook))

    assert data["returned"] == 20, "20 rows were returned"
    assert data["match_count"] == 500, "and 500 nodes matched"
    assert len(data["nodes"]) == 20
    assert data["truncated"] is True


def test_search_nodes_reports_truncated_when_the_first_rows_fill_the_limit(
        session, workbook):
    """DEFECT 2. The boundary that made a capped result read as complete.

    ``truncated`` was ``(seen >= 20_000) or (len(hits) == limit and seen >
    limit)``. When the first ``limit`` nodes all match, ``seen == limit``, so the
    second clause is False and the result claimed to be everything. Measured at
    HEAD: 400 matches, ``limit=20``, ``truncated: False``, no ``note`` — 380
    nodes hidden with nothing in the payload saying so.
    """
    nodes = _rows("Verification!A", 20, "psi")
    nodes.update(_rows("Verification!B", 380, "psi"))
    session(nodes)
    data = _data(gt.search_nodes({"query": "psi", "limit": 20}, workbook))

    assert data["returned"] == 20 and data["match_count"] == 400
    assert data["truncated"] is True
    assert "20 of 400" in data["note"]


def test_search_nodes_scanned_counts_nodes_actually_visited(session, workbook):
    """DEFECT 3. ``scanned`` overstated the walk by one.

    The old break fired at ``seen > 20_000`` — i.e. at ``seen == 20_001``, and
    AFTER the increment but BEFORE that node was examined. So 20,000 visited
    nodes were published as 20,001. Reproduced at real scale on the 589,838-node
    graph before the fix.

    There is no scan cap now, so ``scanned`` is the graph, and 25,000 is the
    graph here — deliberately above the old cap so a re-introduced 20,000 would
    fail this test rather than pass it quietly.
    """
    session(_rows("S!A", 25_000, "zzz"))
    data = _data(gt.search_nodes({"query": "zzz", "limit": 20}, workbook))

    assert data["scanned"] == 25_000
    assert data["scanned"] != 20_001, "the off-by-one is back"
    assert data["match_count"] == 25_000, "every node matched and every one was counted"


def test_search_nodes_finds_matches_beyond_the_old_scan_cap(session, workbook):
    """DEFECT 1, in the shape that made it cost real answers.

    The miniature of a real measurement: on the real compiled graph
    ``query="window"`` matches 56,578 nodes and the 20,000-node scan returned
    **0**, because iteration order puts no ``Windows!`` cell in the first 20,000.

    Here 30,000 non-matching nodes come first and 40 matches follow. A scan that
    stops at 20,000 finds none of them and reports itself as a total.
    """
    nodes = _rows("Filler!A", 30_000, "nothing to see")
    nodes.update(_rows("Windows!W", 40, "window frame"))
    session(nodes)
    data = _data(gt.search_nodes({"query": "window", "limit": 20}, workbook))

    assert data["match_count"] == 40, "all 40 matches were counted past the old cap"
    assert data["returned"] == 20
    assert data["scanned"] == 30_040
    assert [n["coordinate"] for n in data["nodes"]][:2] == ["Windows!W0000",
                                                            "Windows!W0001"]


def test_a_walk_that_abandons_a_frontier_at_the_cap_reports_truncated(
        session, workbook):
    """DEFECT 4. ``truncated`` was ``len(selected) > cap``, so a walk that broke
    when the cap was hit EXACTLY reported itself complete.

    Measured at HEAD with this fixture: ``max_nodes=10``, ``depth=3``, the BFS
    broke at depth 1 with 45 leaves unvisited, and returned ``total: 10,
    truncated: False`` and no note.
    """
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    args = {"node_id": centre, "direction": "down", "depth": 3, "max_nodes": 10}
    data = _data(gt.get_node_neighbors(args, workbook))

    assert data["returned"] == 10
    assert data["truncated"] is True
    assert data["note"], "a truncated window has to say so"


def test_an_exhausted_walk_still_reports_complete(session, workbook):
    """The other half of defect 4, and the one that keeps the fix honest.

    Making ``truncated`` true whenever a cap is involved would be easy and
    useless — a flag that is always set carries no information. An exhausted
    frontier is genuinely complete and must still say so.
    """
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    args = {"node_id": centre, "direction": "down", "depth": 3, "max_nodes": 200}
    data = _data(gt.get_node_neighbors(args, workbook))

    assert data["returned"] == 55, "centre + 9 branches + 45 leaves"
    assert data["reached"] == 55
    assert data["truncated"] is False
    assert "note" not in data


def test_the_depth_clamp_is_truncation(session, workbook):
    """A walk cut short by the depth clamp has hidden nodes too.

    ``_neighbors`` walks at most ``MAX_WALK_DEPTH`` levels however deep the
    caller asks. A chain longer than the clamp leaves a non-empty frontier, and
    a non-empty frontier at the end of the walk is the definition of "there is
    more" — regardless of whether the node cap was ever reached.
    """
    nodes = {f"V!A{i}": {"sheet": "V", "value": float(i)} for i in range(20)}
    succ = {f"V!A{i}": {f"V!A{i + 1}"} for i in range(19)}
    session(nodes, succ=succ)
    args = {"node_id": "V!A0", "direction": "down", "depth": 12, "max_nodes": 200}
    data = _data(gt.get_node_neighbors(args, workbook))

    assert data["returned"] == gt.MAX_WALK_DEPTH + 1, "the centre plus six levels"
    assert data["truncated"] is True, "13 nodes of the chain were never walked"


def test_a_walk_within_the_clamp_and_the_cap_is_complete(session, workbook):
    """The clamp only truncates when it actually cuts something off."""
    nodes = {f"V!A{i}": {"sheet": "V", "value": float(i)} for i in range(4)}
    succ = {f"V!A{i}": {f"V!A{i + 1}"} for i in range(3)}
    session(nodes, succ=succ)
    args = {"node_id": "V!A0", "direction": "down", "depth": 6, "max_nodes": 200}
    data = _data(gt.get_node_neighbors(args, workbook))

    assert data["returned"] == 4 and data["truncated"] is False


# ── 2. the name is gone ───────────────────────────────────────────────────────

def test_no_payload_from_this_module_carries_a_key_named_total(session, workbook):
    """The defect was a NAME. This is the assertion that keeps it retired.

    ``returned`` is what was returned and ``match_count`` is a counted total; a
    total nobody measured is absent from the payload and ``None`` in the
    continuation. Nothing here may be called ``total`` again, under any of the
    five tools, because the one thing that name did reliably was get read as one.
    """
    centre, nodes, succ = _star(width=3, leaves=2)
    session(nodes, succ=succ)
    payloads = {
        "get_node_neighbors": _data(gt.get_node_neighbors({"node_id": centre}, workbook)),
        "trace_cell": _data(gt.trace_cell({"coord": centre}, workbook)),
        "search_nodes": _data(gt.search_nodes({"query": "branch"}, workbook)),
        "query_passivhaus_metric": _data(gt.query_passivhaus_metric(
            {"surface_area": 100, "u_value": 0.15}, {})),
        "get_thermal_bridge_data": _data(gt.get_thermal_bridge_data(
            {"junction_id": "module_vertical_timber"}, {})),
    }
    assert set(payloads) == set(ALL_TOOLS), "every tool in this module is covered"
    for name, data in payloads.items():
        assert "total" not in data, f"{name} still publishes a key named 'total'"


def test_search_nodes_publishes_returned_and_match_count_separately(
        session, workbook):
    """Two numbers, because they answer two questions and used to be one.

    This is the payload contract ``app/tool_specs/graph_and_compare.py`` has to
    declare. ``find_cells`` is the in-repo precedent for the vocabulary
    (``match_count`` / ``returned`` / ``truncated``) and this reuses it rather
    than inventing a third dialect for the same idea.
    """
    session(_rows("Verification!A", 500, "psi"))
    data = _data(gt.search_nodes({"query": "psi", "limit": 20}, workbook))

    assert set(data) == {"query", "nodes", "returned", "match_count",
                         "truncated", "scanned", "note"}
    assert data["returned"] == len(data["nodes"])
    assert data["match_count"] >= data["returned"]


@pytest.mark.parametrize("name,args", [
    ("get_node_neighbors", {"node_id": "V!C0"}),
    ("trace_cell", {"coord": "V!C0"}),
])
def test_the_window_tools_publish_returned_and_reached(name, args, session,
                                                       workbook):
    """``reached`` is load-bearing, not decoration.

    A continuation is a PURE function of ``(args, value)``, so a number it must
    report has to be IN the payload. ``basis: "early_stopped"`` requires
    ``scanned``, and ``scanned`` is how far the walk got — which only the walk
    knew. Without ``reached`` the descriptor could not state it, and a
    descriptor that substituted ``returned`` would be inventing one.
    """
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    data = _data(getattr(gt, name)({**args, "direction": "down", "depth": 3,
                                    "max_nodes": 10}, workbook))

    assert data["returned"] == 10 and data["reached"] == 10
    assert data["reached"] >= data["returned"], "the walk selects, then the slice cuts"


# ── 3. golden payloads, one per tool ──────────────────────────────────────────
#
# Real executor output, asserted whole. A partial assertion would not have caught
# the defects above: `total` was present, an integer, and non-negative in every
# one of them.

GOLDEN_CENTRE, GOLDEN_NODES, GOLDEN_SUCC = _star(width=2, leaves=1)
GOLDEN_PRED = {"V!S0": {GOLDEN_CENTRE}, "V!S1": {GOLDEN_CENTRE},
               "V!T0_0": {"V!S0"}, "V!T1_0": {"V!S1"}}


def test_golden_get_node_neighbors(session, workbook):
    session(GOLDEN_NODES, GOLDEN_PRED, GOLDEN_SUCC)
    args = {"node_id": GOLDEN_CENTRE, "direction": "down", "depth": 1}
    assert _data(gt.get_node_neighbors(args, workbook)) == {
        "center": "V!C0",
        "direction": "down",
        "depth": 1,
        # `V!S0` carries `value: 0.0` and it is KEPT: `_node_row` drops a field
        # only when it is `None` or `""`, and a zero is a reading. Asserted
        # rather than assumed — this expectation was wrong when first written.
        "nodes": [
            {"coordinate": "V!C0", "sheet": "V", "value": 1.0, "label": "centre"},
            {"coordinate": "V!S0", "sheet": "V", "value": 0.0, "label": "branch"},
            {"coordinate": "V!S1", "sheet": "V", "value": 1.0, "label": "branch"},
        ],
        "edges": [{"from": "V!C0", "to": "V!S0"}, {"from": "V!C0", "to": "V!S1"}],
        "returned": 3,
        "reached": 3,
        # The frontier {V!S0, V!S1} is non-empty, but depth 1 was asked for and
        # depth 1 was walked: nothing was cut, so this is not truncation.
        "truncated": False,
    }


def test_golden_trace_cell(session, workbook):
    session(GOLDEN_NODES, GOLDEN_PRED, GOLDEN_SUCC)
    args = {"coord": GOLDEN_CENTRE, "direction": "down", "depth": 1}
    assert _data(gt.trace_cell(args, workbook)) == {
        "coord": "V!C0",
        "center": {"coordinate": "V!C0", "sheet": "V", "value": 1.0,
                   "label": "centre"},
        # `nodes` EXCLUDES the centre while `returned` counts the window that
        # includes it, so these differ by one on every normal result.
        "nodes": [
            {"coordinate": "V!S0", "sheet": "V", "value": 0.0, "label": "branch"},
            {"coordinate": "V!S1", "sheet": "V", "value": 1.0, "label": "branch"},
        ],
        "returned": 3,
        "reached": 3,
        "truncated": False,
    }


def test_golden_search_nodes(session, workbook):
    session(GOLDEN_NODES, GOLDEN_PRED, GOLDEN_SUCC)
    args = {"query": "Branch", "limit": 1}
    assert _data(gt.search_nodes(args, workbook)) == {
        # Normalised: the executor lower-cases and strips before matching, and
        # the payload carries the string the scan actually used.
        "query": "branch",
        "nodes": [{"coordinate": "V!S0", "sheet": "V", "value": 0.0,
                   "label": "branch"}],
        "returned": 1,
        "match_count": 2,
        "truncated": True,
        "scanned": 5,
        "note": "Showing 1 of 2 matching nodes — raise `limit` (max 100), or "
                "narrow with a longer query or a sheet filter.",
    }


def test_golden_query_passivhaus_metric():
    assert _data(gt.query_passivhaus_metric(
        {"surface_area": 100, "u_value": 0.15}, {})) == {
        "metric": "transmission_coefficient",
        "surface_area": 100.0,
        "u_value": 0.15,
        # `None`, never 0.0: this metric takes no temperature difference, and a
        # zero here would be one somebody chose.
        "delta_t": None,
        "value": 15.0,
        "unit": "W/K",
        "formula": "H_tr = U * A",
        # W6.2. This tool returns no citable ref, so the payload is the only
        # place its provenance can be stated — see
        # `test_harness_graph_tools.py` for the measurement that removed it.
        "inputs_source": "caller_supplied",
        "caveat": gt.CALLER_SUPPLIED_CAVEAT,
    }


def test_golden_get_thermal_bridge_data():
    data = _data(gt.get_thermal_bridge_data(
        {"junction_id": "module_vertical_timber"}, {}))
    assert data["junction_id"] == "module_vertical_timber"
    assert data["psi"] == 0.08
    assert "total" not in data and "match_count" not in data


# ── 4. the continuation contract, per tool ────────────────────────────────────

def test_every_tool_in_this_module_declares_a_continuation():
    """Including the two that decline. An omission and a decision look identical
    from the outside unless the decision is written down."""
    assert set(gt.CONTINUATIONS) == set(ALL_TOOLS)
    assert set(gt.CONTINUATIONS) == set(gt.EXECUTORS)


@pytest.mark.parametrize("name,args,build", [
    ("query_passivhaus_metric", {"surface_area": 100, "u_value": 0.15},
     lambda: {"metric": "transmission_coefficient", "value": 15.0}),
    ("get_thermal_bridge_data", {"junction_id": "module_vertical_timber"},
     lambda: {"junction_id": "module_vertical_timber", "psi": 0.08}),
])
def test_class_d_tools_return_no_descriptor(name, args, build):
    """One record, never a list: there is nothing to continue to."""
    assert tool_spec.assert_pure_continuation(_wired(name), args, build()) is None


def test_search_nodes_continuation_states_the_total_it_measured(session, workbook):
    """``capped_by_limit``, never ``early_stopped`` — and the difference matters.

    The scan built the complete match set and then sliced it, which is exactly
    the distinction the two bases draw. So a total may be stated, and ``scanned``
    must be ABSENT: the contract requires it *iff* ``early_stopped``, and a scan
    count on a sliced-from-complete result describes a walk that did not happen.
    """
    session(_rows("Verification!A", 500, "psi"))
    args = {"query": "psi", "limit": 20}
    value = _data(gt.search_nodes(args, workbook))

    assert tool_spec.assert_pure_continuation(_wired("search_nodes"), args, value) == {
        "shown": 20, "total": 500, "basis": "capped_by_limit",
        "next_arg": {"name": "limit", "value": 100},
    }


def test_search_nodes_continuation_is_complete_when_nothing_was_cut(
        session, workbook):
    session(_rows("Verification!A", 5, "psi"))
    args = {"query": "psi", "limit": 20}
    value = _data(gt.search_nodes(args, workbook))

    assert tool_spec.assert_pure_continuation(_wired("search_nodes"), args, value) == {
        "shown": 5, "total": 5, "basis": "complete", "next_arg": None,
    }


@pytest.mark.parametrize("name,key", [("get_node_neighbors", "node_id"),
                                      ("trace_cell", "coord")])
def test_window_continuations_refuse_to_state_a_total(name, key, session,
                                                      workbook):
    """THE HONESTY RULE, for the two tools that cannot count.

    A true neighbour total means walking the whole cone —
    ``forward_cone_membership`` measures 4.3-6 s on the real graph and is
    unbounded. So the descriptor says ``total: None``, which the contract defines
    as "nobody measured this", and reports ``scanned`` instead: how far the walk
    got, which is the one size fact it did establish.

    ``None`` here is not a gap to be filled later. ``0`` and an omitted key both
    read as "there are none", and one of those is a lie.
    """
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    args = {key: centre, "direction": "down", "depth": 3, "max_nodes": 10}
    value = _data(getattr(gt, name)(args, workbook))

    assert tool_spec.assert_pure_continuation(_wired(name), args, value) == {
        "shown": 10, "total": None, "basis": "early_stopped", "scanned": 10,
        "next_arg": {"name": "max_nodes", "value": 20},
    }


@pytest.mark.parametrize("name,key", [("get_node_neighbors", "node_id"),
                                      ("trace_cell", "coord")])
def test_window_continuations_are_complete_on_an_exhausted_walk(name, key,
                                                                session, workbook):
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    args = {key: centre, "direction": "down", "depth": 3, "max_nodes": 200}
    value = _data(getattr(gt, name)(args, workbook))

    assert tool_spec.assert_pure_continuation(_wired(name), args, value) == {
        "shown": 55, "total": 55, "basis": "complete", "next_arg": None,
    }


# ── 5. next_arg — the rule U1's gate enforces across all 26 specs ─────────────

@pytest.mark.parametrize("name", ALL_TOOLS)
def test_next_arg_only_ever_names_an_advertised_argument(name, session, workbook):
    """A ``next_arg`` naming an argument the tool does not take is a dead end
    dressed as a way forward. Checked against the tool's OWN advertised
    ``parameters.properties``, which is where the model reads them from."""
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    advertised = set((_spec(name).parameters or {}).get("properties") or {})
    cases = {
        "get_node_neighbors": [({"node_id": centre, "max_nodes": 10},
                                gt.get_node_neighbors)],
        "trace_cell": [({"coord": centre, "max_nodes": 10}, gt.trace_cell)],
        "search_nodes": [({"query": "leaf", "limit": 1}, gt.search_nodes)],
        "query_passivhaus_metric": [],
        "get_thermal_bridge_data": [],
    }[name]
    for args, executor in cases:
        descriptor = gt.CONTINUATIONS[name](args, _data(executor(args, workbook)))
        next_arg = (descriptor or {}).get("next_arg")
        assert next_arg is not None, f"{name} should offer a way forward here"
        assert next_arg["name"] in advertised, (
            f"{name} offers {next_arg['name']!r}, which it does not advertise "
            f"({sorted(advertised)})")


def test_search_nodes_offers_no_next_arg_at_the_limit_ceiling(session, workbook):
    """At ``SEARCH_LIMIT_MAX`` the executor clamps anything larger back down, so
    a higher ``limit`` is not a way forward — it is the same call again."""
    session(_rows("Verification!A", 500, "psi"))
    args = {"query": "psi", "limit": gt.SEARCH_LIMIT_MAX}
    value = _data(gt.search_nodes(args, workbook))
    descriptor = gt.CONTINUATIONS["search_nodes"](args, value)

    assert descriptor["basis"] == "capped_by_limit" and descriptor["total"] == 500
    assert descriptor["next_arg"] is None


def test_window_continuation_offers_no_next_arg_at_the_node_ceiling(session,
                                                                    workbook):
    """The same rule for ``max_nodes``. The walk is still truncated and still
    says so; what it stops doing is suggesting an argument that cannot help."""
    centre, nodes, succ = _star(width=400, leaves=1)
    session(nodes, succ=succ)
    args = {"node_id": centre, "direction": "down", "depth": 3,
            "max_nodes": gt.WINDOW_NODES_MAX}
    value = _data(gt.get_node_neighbors(args, workbook))
    descriptor = gt.CONTINUATIONS["get_node_neighbors"](args, value)

    assert value["truncated"] is True
    assert descriptor["basis"] == "early_stopped" and descriptor["total"] is None
    assert descriptor["next_arg"] is None


# ── 6. the continuations are pure, and defensive ──────────────────────────────

@pytest.mark.parametrize("name", ALL_TOOLS)
def test_a_continuation_never_raises_on_a_shape_it_cannot_read(name):
    """A continuation runs on every turn beside a result that may have cost 55 s.

    ``tool_spec`` logs and drops on an exception, so a raise here is not fatal —
    it is silent, which is worse to debug than a stated refusal. Anything this
    module did not produce returns ``None`` instead of reaching an expression
    that would throw.
    """
    fn = gt.CONTINUATIONS[name]
    for value in (None, [], "text", 42, {}, {"returned": "twenty"},
                  {"returned": -1, "match_count": 5},
                  {"returned": True, "match_count": True},
                  {"returned": 10, "match_count": 3},          # total below shown
                  {"returned": 10, "reached": 3, "truncated": True}):  # reached < shown
        assert fn({}, value) is None, f"{name} accepted {value!r}"


@pytest.mark.parametrize("name,key", [("get_node_neighbors", "node_id"),
                                      ("trace_cell", "coord")])
def test_a_continuation_does_not_mutate_the_payload(name, key, session, workbook):
    """The payload is shared with the render and the ledger. ``assert_pure_continuation``
    checks this too; asserting the deep copy here names the failure directly."""
    centre, nodes, succ = _star(width=9, leaves=5)
    session(nodes, succ=succ)
    args = {key: centre, "direction": "down", "depth": 3, "max_nodes": 10}
    value = _data(getattr(gt, name)(args, workbook))
    before_args, before_value = copy.deepcopy(args), copy.deepcopy(value)

    gt.CONTINUATIONS[name](args, value)

    assert args == before_args and value == before_value


# ── 7. the columnar scan ──────────────────────────────────────────────────────

def test_the_columnar_path_and_the_dict_path_agree(session, workbook, monkeypatch):
    """The fast path is an optimisation, so it has to be indistinguishable.

    Measured on the real 589,838-node graph, query ``"window"``, 3 reps each:
    columnar 0.102 s, ``items()`` 0.517 s, both returning the identical 56,578
    matches. Here the same equality is asserted on a fixture, because a 5x that
    quietly changed the answer would be a worse bug than the one it replaced.
    """
    plain = _rows("Verification!A", 60, "psi bridge")
    plain.update(_rows("Other!B", 40, "nothing"))
    args = {"query": "psi", "limit": 10}

    session(plain)
    via_dict = _data(gt.search_nodes(args, workbook))

    columnar = _ColumnarNodes(plain)
    session(columnar)
    via_columns = _data(gt.search_nodes(args, workbook))

    assert columnar.column_calls == ["label"], "the fast path was actually taken"
    assert via_columns == via_dict


def test_a_short_label_column_falls_back_instead_of_truncating_the_scan(
        session, workbook, caplog):
    """A column shorter than the id list would silently shorten every scan —
    the exact class of defect this module is being repaired for. ``zip`` stops
    at the shorter one and would report a total nobody could question, so the
    length disagreement is checked before the pair is trusted."""
    plain = _rows("Verification!A", 60, "psi bridge")
    session(_ColumnarNodes(plain, bad_length=True))

    with caplog.at_level("WARNING"):
        data = _data(gt.search_nodes({"query": "psi", "limit": 10}, workbook))

    assert data["match_count"] == 60, "the fallback counted every node"
    assert data["scanned"] == 60
    assert any("columnar scan skipped" in r.message for r in caplog.records)


def test_a_null_node_store_is_an_empty_answer_not_a_crash(session, workbook):
    """``search_nodes`` read ``session.graph.nodes`` unguarded while both window
    tools wrote ``or {}``. Measured before the guard was added: ``AttributeError:
    'NoneType' object has no attribute 'items'`` — the caller lost the turn."""
    session(None)
    data = _data(gt.search_nodes({"query": "psi"}, workbook))

    assert data["match_count"] == 0 and data["scanned"] == 0
    assert data["returned"] == 0 and data["truncated"] is False


def test_the_sheet_filter_narrows_the_count_and_not_only_the_rows(session,
                                                                  workbook):
    """``match_count`` counts what the filter admits, so ``truncated`` stays a
    plain comparison rather than an inference about two different populations."""
    nodes = _rows("Verification!A", 30, "psi")
    nodes.update(_rows("Windows!W", 70, "psi"))
    session(nodes)
    data = _data(gt.search_nodes(
        {"query": "psi", "sheet": "Windows", "limit": 10}, workbook))

    assert data["match_count"] == 70, "only the Windows sheet matched"
    assert data["scanned"] == 100, "but the whole graph was visited to find out"
    assert data["returned"] == 10 and data["truncated"] is True
