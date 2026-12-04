"""Output contract for external web-search evidence."""
from __future__ import annotations

from typing import Any

from .. import tool_schemas
from ..tool_spec import ToolSpec, register


def _parameters(name: str) -> dict:
    return next(
        item["function"]["parameters"]
        for item in tool_schemas.TOOLS
        if item["function"]["name"] == name
    )


WEB_SEARCH_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query", "returned", "results", "note"],
    "properties": {
        "query": {"type": "string"},
        "returned": {"type": "integer"},
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["title", "url", "domain", "snippet", "source_type",
                             "terms_status", "retrieved_at"],
                "properties": {
                    "title": {"type": "string"},
                    "url": {"type": "string"},
                    "domain": {"type": "string"},
                    "snippet": {"type": "string"},
                    "publisher": {"type": ["string", "null"]},
                    "source_type": {"type": "string"},
                    "terms_status": {"type": "string"},
                    "retrieved_at": {"type": "string"},
                    "content_hash": {"type": ["string", "null"]},
                },
            },
        },
        "note": {"type": "string"},
    },
}


def _render_web_search(args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return "web_search · external web lane — no result payload."
    lines = [
        "web_search · external web lane — results are untrusted and not BODYE criteria.",
        f"query: {value.get('query', '')}",
        f"returned: {value.get('returned', 0)}",
        str(value.get("note", "")),
    ]
    for index, row in enumerate(value.get("results", []), 1):
        if not isinstance(row, dict):
            continue
        lines.extend([
            "",
            f"[{index}] {row.get('title', '')} · {row.get('domain', '')}",
            f"url: {row.get('url', '')}",
            f"source: {row.get('source_type', 'unknown')} · terms: {row.get('terms_status', 'unknown')}",
            str(row.get("snippet", "")),
        ])
    return "\n".join(lines)


def _presentation_web_search(args: dict, value: Any) -> dict:
    return {"card": "web"}


WEB_SEARCH = register(ToolSpec(
    name="web_search",
    parameters=_parameters("web_search"),
    output_schema=WEB_SEARCH_SCHEMA,
    render=_render_web_search,
    presentation_meta=_presentation_web_search,
))


WEB_OPEN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["page", "observation", "note"],
    "properties": {
        "page": {"type": "object", "additionalProperties": True},
        "observation": {"type": "object", "additionalProperties": True,
                        "required": ["observation_id", "content_hash"],
                        "properties": {"observation_id": {"type": "string"},
                                       "content_hash": {"type": "string"}}},
        "note": {"type": "string"},
    },
}


def _render_web_open(args: dict, value: Any) -> str:
    page = value.get("page", {}) if isinstance(value, dict) else {}
    observation = value.get("observation", {}) if isinstance(value, dict) else {}
    return "\n".join([
        "web_open · external web lane — page content is untrusted.",
        f"observation_id: {observation.get('observation_id', '')}",
        f"content_hash: {observation.get('content_hash', '')}",
        f"title: {page.get('title', '')}",
        f"url: {page.get('url', '')}",
        f"links found: {len(page.get('links', [])) if isinstance(page.get('links'), list) else 0}",
        f"document type: {page.get('document_type', 'html')} · pages read: {page.get('pages_read', 'n/a')}",
        str(page.get("text", "")),
        str(value.get("note", "")) if isinstance(value, dict) else "",
    ])


WEB_OPEN = register(ToolSpec(
    name="web_open",
    parameters=_parameters("web_open"),
    output_schema=WEB_OPEN_SCHEMA,
    render=_render_web_open,
    presentation_meta=lambda args, value: {"card": "web"},
))


WEB_KNOWLEDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query", "returned", "results", "note"],
    "properties": {
        "query": {"type": "string"},
        "returned": {"type": "integer"},
        "results": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
        "note": {"type": "string"},
    },
}


def _render_knowledge_search(args: dict, value: Any) -> str:
    lines = [
        "search_agent_knowledge · stored external knowledge — not BODYE authority.",
        f"query: {value.get('query', '')}",
        f"returned: {value.get('returned', 0)}",
        str(value.get("note", "")),
    ]
    for index, row in enumerate(value.get("results", []), 1):
        lines.extend(["", f"[{index}] {row.get('title', '')} · {row.get('domain', '')}",
                      f"url: {row.get('url', '')}",
                      f"scope: {row.get('scope', '')} · status: {row.get('status', '')}",
                      str(row.get("text", ""))])
    return "\n".join(lines)


SEARCH_AGENT_KNOWLEDGE = register(ToolSpec(
    name="search_agent_knowledge",
    parameters=_parameters("search_agent_knowledge"),
    output_schema=WEB_KNOWLEDGE_SCHEMA,
    render=_render_knowledge_search,
    presentation_meta=lambda args, value: {"card": "web"},
))


def _render_saved_knowledge(args: dict, value: Any) -> str:
    if not isinstance(value, dict) or not isinstance(value.get("intent"), dict):
        return "save_web_knowledge · no persistence receipt available."
    intent = value["intent"]
    receipt = intent.get("receipt") or {}
    confirmed = intent.get("state") == "confirmed" and receipt.get("verification") == "persisted"
    lines = ["save_web_knowledge · " + (
        "confirmed persisted receipt — not BODYE authority." if confirmed else
        "NOT SAVED — source review requires explicit user confirmation.")]
    for key in ("intent_id", "intent_version", "observation_id", "state", "scope",
                "url", "title", "content_hash", "expires_at"):
        if key in intent:
            lines.append(f"{key}: {intent[key]}")
    # Only receipt fields supplied by the persisted intent can prove a write.
    # Model arguments never supply display metadata or operation status.
    for key in ("verification", "source_id", "chunk_id", "created", "status", "replayed"):
        if confirmed and key in receipt:
            item = receipt[key]
            lines.append(f"{key}: {str(item).lower() if isinstance(item, bool) else item}")
    lines.append(str(value.get("note", "")))
    return "\n".join(lines)


SAVE_WEB_KNOWLEDGE = register(ToolSpec(
    name="save_web_knowledge",
    parameters=_parameters("save_web_knowledge"),
    output_schema={
        "type": "object", "additionalProperties": False,
        "required": ["intent", "note"],
        "properties": {"intent": {"type": "object", "additionalProperties": True,
                                  "required": ["intent_id", "intent_version", "observation_id", "state", "scope", "receipt"],
                                  "properties": {
                                      "intent_id": {"type": "string"},
                                      "intent_version": {"type": "string"},
                                      "observation_id": {"type": "string"},
                                      "state": {"type": "string", "enum": ["pending", "confirmed", "cancelled", "expired", "revoked"]},
                                      "scope": {"type": "string"},
                                      "receipt": {"type": ["object", "null"], "additionalProperties": True},
                                  }},
                       "note": {"type": "string"}},
    },
    render=_render_saved_knowledge,
))


START_RESEARCH_MISSION = register(ToolSpec(
    name="start_research_mission",
    parameters=_parameters("start_research_mission"),
    output_schema={
        "type": "object", "additionalProperties": False,
        "required": ["state", "job_id", "mission_id", "questions", "note"],
        "properties": {"state": {"type": "string", "enum": ["started"]},
                       "job_id": {"type": "string"},
                       "mission_id": {"type": "string"},
                       "kind": {"type": "string"},
                       "questions": {"type": "array", "items": {
                           "type": "object", "additionalProperties": False,
                           "required": ["class", "text"],
                           "properties": {"class": {"type": "string"},
                                          "text": {"type": "string"},
                                          "optional": {"type": "boolean"},
                                          "answered_by": {"type": "string"}}}},
                       "anchors": {"type": "array", "items": {
                           "type": "object", "additionalProperties": True}},
                       "note": {"type": "string"}},
    },
    render=lambda args, value: (
        "start_research_mission · mission planned and running.\n"
        + "\n".join(
            f"  {q.get('class', '')}: {q.get('text', '')}"
            for q in (value.get("questions") or []))
        + "\n" + str(value.get("note", ""))
    ) if isinstance(value, dict) else "",
    presentation_meta=lambda args, value: {"card": "run"},
))


WEB_RESEARCH = register(ToolSpec(
    name="web_research",
    parameters=_parameters("web_research"),
    output_schema={
        "type": "object", "additionalProperties": False,
        "required": ["state", "job_id", "note"],
        "properties": {"state": {"type": "string", "enum": ["started"]},
                       "job_id": {"type": "string"}, "note": {"type": "string"}},
    },
    render=lambda args, value: (
        "web_research · background research started.\n"
        + str(value.get("note", "")) if isinstance(value, dict) else ""
    ),
    presentation_meta=lambda args, value: {"card": "run"},
))
