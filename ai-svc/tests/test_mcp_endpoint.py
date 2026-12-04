"""The MCP surface, which had no test at all.

``GET /mcp/sse`` and ``POST /mcp/message`` carried zero coverage before this
module — no test literal anywhere in ``ai-svc``, no call from ``web/src``. That
is what makes the one-line change in H2 the riskiest edit in R2 despite being
the smallest: ``_dispatch_mcp`` reaches ``toolkit.dispatch`` and all 27 tools,
and nothing was watching what it returned.

Three things are pinned here.

**The tool list is asserted against ``tool_schemas.TOOLS``, never a literal.**
A number written out would go stale the day somebody registers a tool, and a
stale assertion that still passes is worse than none — it says the surface is
checked when what is checked is last month's surface.

**A ``tools/call`` with no file context errors GRACEFULLY**, which is what
``_dispatch_mcp``'s ``ctx: dict = {}  # no file context in MCP mode`` claims and
nothing verified.

**``read_result`` over MCP always refuses, and that is BY DESIGN.** ``ctx`` is
``{}``, so no owner reaches the executor, and the fourth of that tool's six
refusals is "no identity". It answers "this call carries no identity" every
time. Pinned as correct behaviour rather than logged as a gap: the alternative —
resolving a stored result under a shared or absent identity — is the
cross-tenant read this platform has already had once.
"""
from __future__ import annotations

from collections import defaultdict, deque

import pytest
from fastapi.testclient import TestClient

from app import main, tool_schemas
from app.settings import settings

HEADER = "Tailscale-User-Login"
ALVARO = "alvaro@example.com"


@pytest.fixture(autouse=True)
def _reset_rate_limiter(monkeypatch):
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)


@pytest.fixture()
def client(monkeypatch):
    """Single-owner mode: the MCP transport is what is under test, not identity."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    return TestClient(main.app)


@pytest.fixture()
def tailnet(monkeypatch):
    """A header names the caller and an anonymous request is refused."""
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    return TestClient(main.app)


def rpc(client, method, params=None, rid=1, headers=None):
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp/message", json=body, headers=headers or {})


# ── the JSON-RPC envelope ────────────────────────────────────────────────────

def test_initialize_reports_the_protocol_and_the_server(client):
    res = rpc(client, "initialize")
    assert res.status_code == 200
    body = res.json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 1
    from app import mcp_server
    assert body["result"]["protocolVersion"] == mcp_server.PROTOCOL_VERSION
    assert body["result"]["serverInfo"] == {"name": mcp_server.SERVER_NAME,
                                            "version": mcp_server.SERVER_VERSION}
    assert set(body["result"]["capabilities"]) == {"tools", "resources"}


def test_ping_answers_empty(client):
    assert rpc(client, "ping").json() == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_an_unknown_method_is_a_jsonrpc_error_not_an_http_error(client):
    """JSON-RPC carries its failures in the body. A 500 here would break every
    client that speaks the protocol correctly."""
    res = rpc(client, "no/such/method")
    assert res.status_code == 200
    body = res.json()
    assert body["error"]["code"] == -32601
    assert "method not found" in body["error"]["message"]
    assert "result" not in body


def test_the_request_id_is_echoed_including_a_string_id(client):
    """An MCP client may use any JSON value as an id and matches replies on it."""
    assert rpc(client, "ping", rid="abc-123").json()["id"] == "abc-123"


# ── tools/list ───────────────────────────────────────────────────────────────

def test_tools_list_returns_every_registered_tool(client):
    """Asserted against the registry, NEVER a literal count.

    A literal goes stale the day a tool is added, and a stale assertion that
    still passes is the worst kind: it reports that the surface is checked when
    what is checked is a surface that no longer exists.
    """
    tools = rpc(client, "tools/list").json()["result"]["tools"]
    assert len(tools) == len(tool_schemas.TOOLS)
    assert ([t["name"] for t in tools]
            == [t["function"]["name"] for t in tool_schemas.TOOLS])


def test_every_advertised_tool_carries_a_schema_and_annotations(client):
    """An MCP client builds its call UI from these; a missing inputSchema is a
    tool the client cannot invoke."""
    for t in rpc(client, "tools/list").json()["result"]["tools"]:
        assert t["description"], t["name"]
        assert isinstance(t["inputSchema"], dict), t["name"]
        assert isinstance(t["annotations"]["readOnlyHint"], bool), t["name"]


def test_a_read_only_tool_is_marked_read_only(client):
    """The hint is what tells a client it may call something without asking.
    Mis-marking a WRITE as read-only is the one error here that costs a file."""
    by_name = {t["name"]: t for t in rpc(client, "tools/list").json()["result"]["tools"]}
    assert by_name["search_knowledge"]["annotations"]["readOnlyHint"] is True
    assert by_name["evaluate_change"]["annotations"]["readOnlyHint"] is False


# ── tools/call, with no file context ─────────────────────────────────────────

def test_a_tool_that_needs_a_workbook_errors_gracefully_with_no_context(client):
    """``_dispatch_mcp`` passes ``ctx: dict = {}`` and its comment says tools
    that need a file "error gracefully". Nothing checked that until now."""
    res = rpc(client, "tools/call", {"name": "read_file", "arguments": {}})
    assert res.status_code == 200
    body = res.json()["result"]
    assert body["isError"] is True
    assert body["content"][0]["type"] == "text"
    assert body["content"][0]["text"]


def test_an_unknown_tool_name_is_reported_in_the_envelope(client):
    body = rpc(client, "tools/call",
               {"name": "definitely_not_a_tool", "arguments": {}}).json()["result"]
    assert body["isError"] is True


def test_read_result_over_mcp_always_refuses_for_want_of_an_identity(client):
    """The sharpest case on this transport, and it is BY DESIGN.

    ``_dispatch_mcp`` passes ``ctx = {}``, so no owner reaches the executor, and
    ``toolkit.read_result``'s fourth refusal is exactly that: an absent or
    anonymous ``ctx["owner"]`` is a REFUSAL, not a check to skip. The store is
    addressed BY owner (``{root}/o_{sha256(owner)[:32]}/{locator}``), so serving
    this call would mean reading a stored result under a shared identity — the
    cross-tenant read this platform has already had once.

    So: over MCP this tool answers "no identity" every time, for every locator,
    well-formed or not. That is pinned here rather than filed as a gap.
    """
    import json as _json

    locator = "sp_" + "a" * 32
    body = rpc(client, "tools/call",
               {"name": "read_result", "arguments": {"locator": locator}}).json()["result"]
    assert body["isError"] is True
    payload = _json.loads(body["content"][0]["text"])
    assert "no identity" in _json.dumps(payload)
    # …and NOT "no such result": telling the model the locator is bad would send
    # it hunting for one that may well exist.
    assert "expired" not in _json.dumps(payload).lower()


# ── resources ────────────────────────────────────────────────────────────────

def test_resources_list_is_non_empty_and_well_formed(client):
    resources = rpc(client, "resources/list").json()["result"]["resources"]
    assert resources
    for r in resources:
        assert r["uri"].startswith("bodye://")
        assert r["name"] and r["mimeType"] == "application/json"


def test_a_resource_reads_back_a_count_from_the_bodye_store(client):
    from app import data as _data

    body = rpc(client, "resources/read",
               {"uri": "bodye://components/count"}).json()["result"]
    assert body["contents"][0]["text"] == str(len(_data.get_store().components))


def test_an_unknown_resource_uri_is_a_jsonrpc_error(client):
    body = rpc(client, "resources/read", {"uri": "bodye://nope"}).json()
    assert body["error"]["code"] == -32602
    assert "resource not found" in body["error"]["message"]


# ── the discovery endpoint ───────────────────────────────────────────────────

def test_mcp_sse_publishes_the_same_tool_surface(client):
    res = client.get("/mcp/sse")
    assert res.status_code == 200
    body = res.json()
    assert len(body["tools"]) == len(tool_schemas.TOOLS)
    assert body["resources"]
    assert body["protocolVersion"]


def test_mcp_sse_is_rate_limited_and_key_guarded_like_its_sibling(monkeypatch, client):
    """L3: ``GET /mcp/sse`` carried NO ``dependencies=`` at all while
    ``POST /mcp/message`` one line below carried both.

    ``OwnerGate`` still 401s an anonymous caller, so this was never a leak. It
    was an unthrottled, un-keyed enumeration of the entire tool and resource
    surface to any authenticated caller — the one route on the platform where
    "who may ask" and "how often" had come apart.
    """
    monkeypatch.setattr(settings, "API_KEY", "s3cret")
    assert client.get("/mcp/sse").status_code == 401
    assert client.post("/mcp/message", json={"method": "ping"}).status_code == 401
    assert client.get("/mcp/sse", headers={"X-API-Key": "s3cret"}).status_code == 200


def test_the_rate_limiter_reaches_mcp_sse(monkeypatch, client):
    """The other half of the same guard: a limit that is declared but never hit
    proves nothing, so the bucket is squeezed to one request."""
    monkeypatch.setattr(main, "_RL_MAX", 1)
    assert client.get("/mcp/sse").status_code == 200
    assert client.get("/mcp/sse").status_code == 429


# ── identity still outranks the transport ────────────────────────────────────

@pytest.mark.parametrize("method,path", [("GET", "/mcp/sse"),
                                         ("POST", "/mcp/message")])
def test_an_anonymous_caller_reaches_neither_mcp_route(tailnet, method, path):
    """``OwnerGate`` is deny-by-default over every route but /health and /ready,
    and the MCP surface is not an exception to it."""
    res = tailnet.request(method, path, json={"jsonrpc": "2.0", "id": 1,
                                              "method": "tools/list"})
    assert res.status_code == 401
    assert "no authenticated identity" in res.text


def test_an_identified_caller_reaches_both(tailnet):
    h = {HEADER: ALVARO}
    assert tailnet.get("/mcp/sse", headers=h).status_code == 200
    assert rpc(tailnet, "tools/list", headers=h).status_code == 200
