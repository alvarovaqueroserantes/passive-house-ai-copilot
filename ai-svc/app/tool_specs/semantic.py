"""Output contract for the optional typed RDF semantic graph query."""
from __future__ import annotations

import json
from typing import Any

from .. import tool_spec, tool_schemas
from ..settings import settings


def _render_query_semantic_graph(args: dict, value: Any) -> str:
    return ("Semantic graph result. Vocabulary and relations guide retrieval; they are "
            "not factual evidence.\n" + json.dumps(value, ensure_ascii=False,
                                                   sort_keys=True, default=str))


def _render_execute_cognitive_plan(args: dict, value: Any) -> str:
    return ("Evidence plan execution. Use only the attached source-lane references for "
            "factual claims.\n" + json.dumps(value, ensure_ascii=False,
                                             sort_keys=True, default=str))


QUERY_SEMANTIC_GRAPH = tool_spec.ToolSpec(
    name="query_semantic_graph",
    parameters=tool_schemas.SEMANTIC_GRAPH_PARAMETERS,
    output_schema={"type": "object", "additionalProperties": True},
    render=_render_query_semantic_graph,
)

EXECUTE_COGNITIVE_PLAN = tool_spec.ToolSpec(
    name="execute_cognitive_plan",
    parameters=tool_schemas.EXECUTE_COGNITIVE_PLAN_PARAMETERS,
    output_schema={"type": "object", "additionalProperties": True},
    render=_render_execute_cognitive_plan,
)

if settings.SEMANTIC_GRAPH_ENABLED:
    tool_spec.register(QUERY_SEMANTIC_GRAPH)
    tool_spec.register(EXECUTE_COGNITIVE_PLAN)
