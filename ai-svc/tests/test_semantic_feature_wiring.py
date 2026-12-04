"""Wiring checks run in a process started with PLATFORM_SEMANTIC_GRAPH_ENABLED=1."""
from __future__ import annotations

from app import brain, mcp_server, tool_schemas, tool_spec, toolkit
from app.settings import settings


def test_feature_flag_registers_both_tools_and_their_output_contracts():
    names = {row["function"]["name"] for row in tool_schemas.TOOLS}
    semantic = {"query_semantic_graph", "execute_cognitive_plan"}
    if not settings.SEMANTIC_GRAPH_ENABLED:
        assert not (semantic & names)
        assert not (semantic & toolkit.EXECUTORS.keys())
        assert semantic.isdisjoint(tool_spec.advertised_tool_names())
        assert semantic.isdisjoint(brain.KNOWLEDGE_TOOLS)
        return
    assert semantic <= names
    assert semantic <= toolkit.EXECUTORS.keys()
    assert not (semantic & set(tool_spec.missing_specs()))
    assert not (semantic & set(tool_spec.unexpected_specs()))
    assert semantic <= brain.KNOWLEDGE_TOOLS


def test_unauthenticated_mcp_transport_does_not_advertise_scoped_tools():
    names = {row["name"] for row in mcp_server._mcp_tools()}
    assert "query_semantic_graph" not in names
    assert "execute_cognitive_plan" not in names
