"""Tests for the F2/F4 registration — the harness tools on the live surface.

The wiring invariant is one surface: every schema in TOOLS has an executor and
vice versa, and _READ_ONLY names only tools that exist. The harness tools are
registered under the PLATFORM_HARNESS_* flags (default ON) in both halves at once,
so the invariant cannot drift.
"""
from __future__ import annotations

from app import mcp_server, tool_schemas, toolkit

GRAPH_TOOL_NAMES = {"get_node_neighbors", "query_passivhaus_metric",
                    "get_thermal_bridge_data", "search_nodes", "trace_cell"}


def test_graph_tools_are_registered_on_both_surfaces():
    names = {t["function"]["name"] for t in toolkit.TOOLS}
    assert GRAPH_TOOL_NAMES <= names
    assert GRAPH_TOOL_NAMES <= set(toolkit.EXECUTORS)
    # The schema half and the executor half must stay in step (the wiring
    # invariant, asserted here so a flag flip cannot drift them).
    schema_names = {t.get("function", t).get("name") for t in tool_schemas.TOOLS}
    assert schema_names == set(toolkit.EXECUTORS)


def test_propose_change_is_registered_and_priced_like_a_recalc():
    names = {t["function"]["name"] for t in toolkit.TOOLS}
    assert "propose_change" in names
    assert "propose_change" in toolkit.EXECUTORS
    assert tool_schemas.cost_class("propose_change") == "recalc"


def test_read_only_flags_cover_the_graph_tools_but_not_propose_change():
    assert GRAPH_TOOL_NAMES <= mcp_server._READ_ONLY
    assert "propose_change" not in mcp_server._READ_ONLY


def test_dispatch_reaches_the_harness_tools():
    res = toolkit.dispatch("get_thermal_bridge_data",
                           {"junction_id": "module_vertical_timber"})
    assert res.get("data", {}).get("psi") == 0.08
    assert res.get("evidence")


def test_knowledge_mode_offers_the_file_free_graph_tools():
    # Smoke (dev, 2026): in knowledge mode the model answered "query_passivhaus_metric
    # is not available" — the two file-free graph tools were filtered out. They
    # are engine-grade citizens of the no-workbook brain now.
    import app.brain as brain

    offered = {t["function"]["name"] for t in brain._tools_for({"phpp_path": None})}
    assert "query_passivhaus_metric" in offered
    assert "get_thermal_bridge_data" in offered
    assert "get_node_neighbors" not in offered  # needs a workbook


def test_observe_records_coordinates_a_result_showed():
    ctx: dict = {}
    toolkit._observe(ctx, {"data": {"rows": [
        {"coordinate": "Verification!I36"}, {"coord": "A1"}, {"x": 1},
    ]}})
    assert ctx["_observed"] == {"Verification!I36", "A1"}


def test_observe_is_bounded_and_never_crashes():
    ctx: dict = {}
    big = {"data": {"nested": [{"coordinate": f"C{i}"} for i in range(5000)]}}
    toolkit._observe(ctx, big)
    assert len(ctx["_observed"]) <= 2000
    toolkit._observe(None, big)  # no ctx -> no-op
