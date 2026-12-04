"""Lightweight Model Context Protocol (MCP) server — JSON-RPC 2.0 over stdio.

Exposes the toolkit (``app/toolkit.py``) plus BODYE reference data as MCP tools and
resources. No SDK dependency (Python 3.9 compatible). The protocol is:

  {"jsonrpc":"2.0","id":<int|str>,"method":"<method>","params":{...}}
  → response: {"jsonrpc":"2.0","id":<same>,"result":{...}}
  → notification (no id): no response sent

Run:  python -m app.mcp_server          (stdio — for Claude Desktop / local agents)
      uvicorn mounts GET /mcp/sse       (SSE transport — for remote/web clients)

Protocol version: 2025-11-25
"""
from __future__ import annotations

import json
import logging
import sys
from typing import Any, Optional

from .settings import settings

log = logging.getLogger("arx.mcp")

PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "phcopilot"
SERVER_VERSION = "1.0.0"

# ── tool schema translation (OpenAI format → MCP format) ───────────────────────

# Tools that only read — no workbook copy is written, no recalculation is driven,
# no artefact or memory row is created.
_READ_ONLY = frozenset({
    "read_file", "explain_number", "find_levers", "audit_file",
    "check_compliance", "review_certification_submission", "locate_concept", "find_cells",
    "compare_files", "search_knowledge",
    "lookup_reference_data",
    # `read_result` is the strictest read on this surface: it opens one stored
    # file and never adopts, registers, creates a directory or writes a byte
    # (`app/spill.py` states that guarantee; `toolkit.read_result` holds it).
    #
    # SAYING SO HERE DOES NOT MAKE IT USABLE OVER MCP, and the note is worth more
    # than the flag: `_dispatch_mcp` below passes `ctx = {}`, so no owner reaches
    # the executor, and that tool REFUSES an absent owner rather than reading
    # under a shared identity. Over this transport it therefore answers "this
    # call carries no identity" every time — correctly, and by design. The hint
    # describes what the TOOL does; the transport decides whether it can be spent.
    "read_result",
})

if settings.SEMANTIC_GRAPH_ENABLED:
    _READ_ONLY = frozenset(_READ_ONLY) | {"query_semantic_graph"}

# Harness integration (F2): the graph tools only read — mark them so MCP
# clients can show readOnlyHint. Same flag as the registration in tool_schemas.
if settings.HARNESS_GRAPH_TOOLS:
    from .harness.graph_tools import READ_ONLY as _HARNESS_GRAPH_READ_ONLY

    _READ_ONLY = frozenset(_READ_ONLY) | _HARNESS_GRAPH_READ_ONLY


def _mcp_tools() -> list[dict]:
    """Read the canonical TOOLS list and translate to MCP `tools/list` format."""
    from .toolkit import TOOLS
    out: list[dict] = []
    for t in TOOLS:
        fn = t["function"]
        # This MCP transport intentionally constructs ctx={} in _dispatch_mcp.
        # The semantic query derives owner/project from authenticated chat context;
        # suppress it here instead of advertising a route that can only refuse.
        if fn["name"] in {"query_semantic_graph", "execute_cognitive_plan"}:
            continue
        out.append({
            "name": fn["name"],
            "description": fn["description"],
            "inputSchema": fn["parameters"],
            "annotations": {
                "title": fn["name"].replace("_", " ").title(),
                "readOnlyHint": fn["name"] in _READ_ONLY,
            },
        })
    return out


# ── resource listing ────────────────────────────────────────────────────────────

def _mcp_resources() -> list[dict]:
    """List available BODYE reference data resources."""
    from . import data as _data
    store = _data.get_store()
    resources: list[dict] = [
        {
            "uri": "bodye://components/count",
            "name": "Certified components — count",
            "description": f"Total number of BODYE-certified components in the database",
            "mimeType": "application/json",
        },
        {
            "uri": "bodye://buildings/count",
            "name": "Certified buildings — count",
            "description": "Total number of certified Passive House buildings in the benchmark corpus",
            "mimeType": "application/json",
        },
        {
            "uri": "bodye://climate/count",
            "name": "Climate datasets — count",
            "description": "Total number of BODYE climate datasets",
            "mimeType": "application/json",
        },
        {
            "uri": "bodye://manufacturers/count",
            "name": "Manufacturers — count",
            "description": "Total number of component manufacturers",
            "mimeType": "application/json",
        },
    ]
    # per-component resources (top 20 by category)
    cats = {c.get("type", "unknown") for c in store.components}
    for cat in sorted(cats)[:20]:
        count = sum(1 for c in store.components if c.get("type") == cat)
        resources.append({
            "uri": f"bodye://components/category/{cat}",
            "name": f"Components — {cat}",
            "description": f"{count} BODYE-certified {cat} components",
            "mimeType": "application/json",
        })
    return resources


def _read_resource(uri: str) -> Optional[dict]:
    from . import data as _data
    store = _data.get_store()
    if uri == "bodye://components/count":
        return {"contents": [{"uri": uri, "text": str(len(store.components))}]}
    if uri == "bodye://buildings/count":
        return {"contents": [{"uri": uri, "text": str(len(store.buildings))}]}
    if uri == "bodye://climate/count":
        return {"contents": [{"uri": uri, "text": str(len(store.climate))}]}
    if uri == "bodye://manufacturers/count":
        return {"contents": [{"uri": uri, "text": str(len(store.manufacturers))}]}
    if uri.startswith("bodye://components/category/"):
        cat = uri.split("/")[-1]
        count = sum(1 for c in store.components if c.get("type") == cat)
        names = [c.get("name", "?") for c in store.components if c.get("type") == cat][:50]
        return {"contents": [{"uri": uri, "text": json.dumps({"count": count, "top_components": names}, ensure_ascii=False)}]}
    return None


# ── JSON-RPC message handling ──────────────────────────────────────────────────

def _dispatch_mcp(method: str, params: dict | None) -> dict:
    params = params or {}
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {
                "tools": {},
                "resources": {},
            },
            "serverInfo": {
                "name": SERVER_NAME,
                "version": SERVER_VERSION,
            },
        }
    if method == "tools/list":
        return {"tools": _mcp_tools()}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments", {})
        from .toolkit import dispatch
        ctx: dict = {}  # no file context in MCP mode — tools that need it error gracefully
        result = dispatch(name, args, ctx)
        return {
            "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
            "isError": "error" in result if isinstance(result, dict) else False,
        }
    if method == "resources/list":
        return {"resources": _mcp_resources()}
    if method == "resources/read":
        uri = params.get("uri", "")
        res = _read_resource(uri)
        if res is None:
            return {"error": {"code": -32602, "message": f"resource not found: {uri}"}}
        return res
    if method == "ping":
        return {}
    return {"error": {"code": -32601, "message": f"method not found: {method}"}}


def _send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# ── stdio main loop ────────────────────────────────────────────────────────────

def run_stdio() -> None:
    """Blocking stdio JSON-RPC loop for Claude Desktop / local MCP clients."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params")
        # notifications (no id) — handle silently
        if rid is None:
            if method == "notifications/initialized":
                log.info("MCP client initialized")
            continue
        try:
            result = _dispatch_mcp(method, params)
        except Exception as e:  # noqa: BLE001
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(e)}})
            continue
        response: dict = {"jsonrpc": "2.0", "id": rid}
        if "error" in result:
            response["error"] = result["error"]
        else:
            response["result"] = result
        _send(response)


# The SSE transport was deleted on 2026-09-08 (A3.6). `SseSession` held the
# JSON-RPC state for one SSE client and had no reference anywhere in the
# repository — no route mounted it, no test built one, no client asked for it.
# `_dispatch_mcp` and `_mcp_tools`, which it wrapped, are still live and still
# reached by the stdio transport above.

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    run_stdio()
