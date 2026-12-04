"""Tests for the MCP graph tools — sub-tree access to the PHPP formula graph.

The search-first discipline is the contract: every result is capped and reports
total + truncated so the agent knows a list is a sample; ambiguity is a typed
error naming the candidates.
"""
from __future__ import annotations

import pytest

from app.harness import graph_tools as gt
from app.harness.graph_tools import TOOLS
# The graph tools have one dispatcher and it is the production one: their
# executors are merged into ``toolkit.EXECUTORS``, so ``toolkit.dispatch`` is what
# every real request runs. ``graph_tools`` used to carry a second loop that these
# tests called instead — and that loop skipped ``toolkit._observe`` (F3
# read-before-write), the property the patch engine's gate depends on.
from app import toolkit
from app.toolkit import dispatch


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
        for u, vs in self._succ.items():
            for v in vs:
                yield (u, v)


class _FakeGraph:
    """The model half: the node store and the names, and NO traversal methods."""

    def __init__(self, nodes, named_ranges=None, pred=None, succ=None):
        self.nodes = nodes
        self.named_ranges = named_ranges or {}
        self.graph = _FakeDag(pred, succ)


class _FakeSession:
    def __init__(self, nodes, named_ranges=None, pred=None, succ=None):
        self.graph = _FakeGraph(nodes, named_ranges, pred, succ)


NODES = {
    "Verification!I36": {"sheet": "Verification", "value": 15.2, "formula": "=SUM(I35:I35)"},
    "Verification!I35": {"sheet": "Verification", "value": 14.0},
    "Verification!I37": {"sheet": "Verification", "value": 16.0},
}
SUCC = {"Verification!I35": {"Verification!I36"}, "Verification!I36": {"Verification!I37"}}
PRED = {"Verification!I36": {"Verification!I35"}, "Verification!I37": {"Verification!I36"}}


def _session():
    return _FakeSession(dict(NODES), pred=PRED, succ=SUCC)


# ── the pure metric tool ───────────────────────────────────────────────────

def test_query_passivhaus_metric_transmission_coefficient():
    res = gt.query_passivhaus_metric({"surface_area": 100, "u_value": 0.15}, {})
    assert "error" not in res
    assert res["data"]["value"] == 15.0
    assert res["data"]["unit"] == "W/K"


def test_query_passivhaus_metric_heat_loss_rate():
    res = gt.query_passivhaus_metric(
        {"surface_area": 100, "u_value": 0.15, "delta_t": 20, "metric": "heat_loss_rate"}, {})
    assert res["data"]["value"] == 300.0
    assert res["data"]["unit"] == "W"
    # The third input to the number, in the payload rather than only inside a ref
    # that no longer exists. Without it the model sees `Q = U * A * delta_t` and
    # two of the three factors.
    assert res["data"]["delta_t"] == 20.0


# ── the number this tool may NOT make citable (W6.2) ──────────────────────────
#
# MEASURED BEFORE THE FIX:
#
#   query_passivhaus_metric({'metric': 'transmission_coefficient',
#                            'surface_area': 500.0, 'u_value': 0.15}, {})
#     -> data.value = 75.0 W/K
#     -> 1 evidence ref: kind=computed, lane=derived, ref_id=cf1f972bffa,
#        inputs=['surface_area=500.0', 'u_value=0.15']
#
# The arithmetic is exact. The provenance is not: BOTH numbers came out of the
# model, and the ref put them in the same citable clothing as a KPI recalculated
# from the user's own workbook. The tool is offered in knowledge-only mode, where
# there is no workbook for A and U to have been read from at all — so the inputs
# cannot be checked here, and the honest answer is a number with no id.
#
# The alternative fix — require the inputs to be ref ids already on the turn's
# ledger — is not reachable from this executor: `ctx` is the turn's grounding and
# carries no refs (`main.ask`), and the loop's ledger is a local in `brain`.

@pytest.mark.parametrize("args", [
    {"metric": "transmission_coefficient", "surface_area": 500.0, "u_value": 0.15},
    {"surface_area": 100, "u_value": 0.15},
    {"surface_area": 100, "u_value": 0.15, "delta_t": 20,
     "metric": "heat_loss_rate"},
])
def test_query_passivhaus_metric_mints_no_citable_ref(args):
    """The invariant, over every shape of a successful call: a number this tool
    computed out of caller-supplied inputs is never citable."""
    res = gt.query_passivhaus_metric(args, {})

    assert res.get("error") is None, res
    assert res["evidence"] == [], (
        "query_passivhaus_metric published a citable ref for arithmetic over "
        f"numbers nobody sourced: {res['evidence']}")


def test_the_payload_says_where_the_inputs_came_from_instead():
    """A number with no id AND no caveat is indistinguishable from a measured one.

    So the provenance is not merely absent evidence — it is a stated fact in the
    payload, machine-readable and then in words, and the spec's render puts the
    sentence in front of the model as an unsheddable head line.
    """
    res = gt.query_passivhaus_metric({"surface_area": 500.0, "u_value": 0.15}, {})

    assert res["data"]["inputs_source"] == gt.CALLER_SUPPLIED
    assert res["data"]["caveat"] == gt.CALLER_SUPPLIED_CAVEAT
    caveat = res["data"]["caveat"].lower()
    assert "not a reading" in caveat and "no citable evidence id" in caveat


def test_query_passivhaus_metric_rejects_bad_bounds():
    assert "error" in gt.query_passivhaus_metric({"surface_area": -5, "u_value": 0.15}, {})
    assert "error" in gt.query_passivhaus_metric({"surface_area": 100, "u_value": 50}, {})
    assert "error" in gt.query_passivhaus_metric({"surface_area": 100, "u_value": "x"}, {})


# ── the thermal bridge tool ────────────────────────────────────────────────

def test_thermal_bridge_exact_id():
    res = gt.get_thermal_bridge_data({"junction_id": "module_vertical_timber"}, {})
    assert "error" not in res
    assert res["data"]["psi"] == 0.08
    assert res["evidence"][0]["dataset"] == "junction_catalog"
    assert res["evidence"][0]["unit"] == "W/(mK)"


def test_thermal_bridge_ambiguous_prefix_names_candidates():
    res = gt.get_thermal_bridge_data({"junction_id": "lifting_lug"}, {})
    assert "error" in res
    assert "Candidates" in res["error"]
    assert "lifting_lug_steel_4pt" in res["error"]


def test_thermal_bridge_unknown_id():
    res = gt.get_thermal_bridge_data({"junction_id": "no_such_junction"}, {})
    assert "error" in res


# ── the graph tools (fake session injected) ────────────────────────────────

def test_get_node_neighbors(monkeypatch, tmp_path):
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session", lambda args, ctx: _session())
    res = gt.get_node_neighbors(
        {"node_id": "Verification!I36", "direction": "both", "depth": 1},
        {"file_path": str(wb)},
    )
    assert "error" not in res
    data = res["data"]
    ids = {n["coordinate"] for n in data["nodes"]}
    assert "Verification!I36" in ids
    assert "Verification!I35" in ids  # predecessor
    assert "Verification!I37" in ids  # successor
    assert data["truncated"] is False
    assert res["evidence"][0]["kind"] == "cell"


def test_get_node_neighbors_unknown_node_is_typed_error(monkeypatch, tmp_path):
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session", lambda args, ctx: _session())
    res = gt.get_node_neighbors({"node_id": "Verification!Z99"}, {"file_path": str(wb)})
    assert "error" in res


def test_trace_cell_footer_contract(monkeypatch, tmp_path):
    """The window's size, under the name of the thing it actually counts.

    This assertion read ``res["data"]["total"] == 3`` until 2026-08-28. The key was
    removed from ``graph_tools.trace_cell`` because it could never exceed
    ``max_nodes`` — a shown-count wearing the name of the number it is a subset of,
    on a tool that deliberately does not walk the whole cone (a true neighbour
    total means ``forward_cone_membership``, measured at 4.3-6 s on the real
    589,838-node graph, and unbounded). The replacement keys are ``returned`` and
    ``reached``, and this consumer is updated to them rather than to whichever key
    happened to be present.

    ``returned`` is the WINDOW, centre included; ``nodes`` is the window with the
    centre lifted out into ``center``. On this fixture that is 3 against 2, and the
    off-by-one is asserted rather than described — it is exactly the kind of
    difference the old name hid, and the producer's own comment calls it out
    ("these differ by one on a normal result, and the render says which is which").

    ``truncated is False`` with ``reached == returned`` is the walk exhausting its
    frontier rather than stopping at a cap: I35 and I37 have no further
    predecessors or successors in ``PRED``/``SUCC``, so there was nowhere left to
    go. That is the one state in which this module's continuation may say
    ``basis: "complete"``, which is why it is pinned here rather than left implied.
    """
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session", lambda args, ctx: _session())
    res = gt.trace_cell({"coord": "Verification!I36"}, {"file_path": str(wb)})
    assert "error" not in res
    data = res["data"]
    assert data["center"]["value"] == 15.2
    assert data["returned"] == 3, "the window: the centre and both neighbours"
    assert len(data["nodes"]) == 2, "`nodes` excludes the centre, `returned` counts it"
    assert data["reached"] == 3
    assert data["truncated"] is False
    assert "total" not in data, (
        "`total` was removed from this module because it could never exceed "
        "`max_nodes`; a key by that name here would be the same lie returning")


def test_search_nodes_bounded_and_reports_sample(monkeypatch, tmp_path):
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session", lambda args, ctx: _session())
    res = gt.search_nodes({"query": "I3"}, {"file_path": str(wb)})
    assert "error" not in res
    assert len(res["data"]["nodes"]) == 3
    # A sheet filter narrows the scan.
    res2 = gt.search_nodes({"query": "I3", "sheet": "Other"}, {"file_path": str(wb)})
    assert res2["data"]["nodes"] == []


def test_graph_tools_need_a_workbook():
    res = gt.get_node_neighbors({"node_id": "A1"}, {})
    assert "error" in res
    assert "workbook" in res["error"]


# ── the registration surface ───────────────────────────────────────────────

def test_tools_are_registered_with_schemas():
    names = {t["function"]["name"] for t in TOOLS}
    assert names == {"get_node_neighbors", "query_passivhaus_metric",
                     "get_thermal_bridge_data", "search_nodes", "trace_cell"}


def test_dispatch_never_raises():
    res = dispatch("no_such_tool", {}, {})
    assert "error" in res


def test_dispatch_of_a_graph_tool_observes_the_coordinates_it_showed(monkeypatch, tmp_path):
    """The reason the second dispatcher was deleted, asserted rather than assumed.

    Retargeting the import above at ``toolkit.dispatch`` does NOT by itself prove
    the graph tools now get ``_observe``: the only other dispatch call in this file
    is the unknown-tool path, which returns before any executor runs. This is the
    test that reaches an executor through the production registry and checks the
    F3 read-before-write bookkeeping actually recorded what the payload showed —
    the property the deleted loop silently skipped, and the one the patch engine's
    gate is satisfied by.
    """
    wb = tmp_path / "fake.xlsx"
    wb.write_bytes(b"PK")
    monkeypatch.setattr(gt, "_session", lambda args, ctx: _session())
    ctx: dict = {"file_path": str(wb)}
    res = dispatch("get_node_neighbors", {"node_id": "Verification!I36"}, ctx)
    assert "error" not in res
    assert "Verification!I36" in ctx[toolkit._OBSERVED_KEY]
