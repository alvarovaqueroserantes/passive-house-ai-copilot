from __future__ import annotations

import pytest

from app import brain, toolkit
from app.web_search import WebSearchError, WebResult, configured_provider, validate_web_url


@pytest.mark.parametrize(
    "raw",
    [
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://127.0.0.1/internal",
        "http://localhost:8011/ready",
        "http://169.254.169.254/latest/meta-data",
        "https://user:pass@example.com/secret",
    ],
)
def test_web_url_policy_rejects_unsafe_targets(raw: str):
    with pytest.raises(WebSearchError):
        validate_web_url(raw)


def test_web_url_policy_canonicalizes_and_strips_fragments():
    url = validate_web_url("HTTPS://Example.com:443/path#section")

    assert url.domain == "example.com"
    assert url.canonical == "https://example.com/path"


def test_web_url_policy_limits_domains():
    assert validate_web_url(
        "https://docs.example.com/manual.pdf",
        allowed_domains=["example.com"],
    ).domain == "docs.example.com"
    with pytest.raises(WebSearchError, match="allowed domains"):
        validate_web_url("https://other.example/manual.pdf", allowed_domains=["example.com"])


def test_web_result_serializes_source_metadata():
    url = validate_web_url("https://example.com/window")
    result = WebResult(
        title="Window detail",
        url=url,
        snippet="Installation psi value",
        publisher="Example Manufacturer",
        source_type="manufacturer",
        terms_status="allowed",
        retrieved_at="2026-09-14T00:00:00Z",
    )

    assert result.as_dict()["url"] == "https://example.com/window"
    assert result.as_dict()["terms_status"] == "allowed"


class StaticProvider:
    name = "brave"

    def search(self, query: str, *, limit: int, domains=()):
        return [WebResult(
            title="Window detail",
            url=validate_web_url("https://example.com/window"),
            snippet=f"Result for {query}",
            publisher="Example Manufacturer",
            source_type="manufacturer",
            terms_status="allowed",
            retrieved_at="2026-09-14T00:00:00Z",
        )][:limit]


def test_web_search_is_opt_in_and_emits_citable_web_evidence():
    disabled = toolkit.web_search({"query": "window psi"}, {"web_mode": "off"})
    assert disabled["error"]
    assert disabled["info"]["code"] == "WEB_DISABLED"

    enabled = toolkit.web_search(
        {"query": "window psi"},
        {"web_mode": "search", "web_search_provider": StaticProvider()},
    )
    assert enabled["data"]["returned"] == 1
    assert enabled["evidence"][0]["lane"] == "web"
    assert enabled["evidence"][0]["url"] == "https://example.com/window"


#: THE FOUR TOOLS THAT LEAVE THE MACHINE, written as literals on purpose.
#: Reading this off ``brain.WEB_TOOLS`` would make every assertion below a
#: tautology — the set under test would supply its own expectation, and moving
#: a fifth name back into it would stay green forever.
EGRESS_TOOLS = {"web_search", "web_open", "save_web_knowledge", "web_research"}


@pytest.fixture()
def empty_knowledge_store(tmp_path, monkeypatch):
    """An isolated, empty external-knowledge store.

    ``conftest._isolate_state`` repoints ``settings.DB_PATH`` but does NOT reset
    ``web_knowledge._conn`` — that module is absent from its ``stores`` tuple —
    so a cached handle from an earlier test survives into this one. Every test
    here that touches the store therefore isolates it itself.

    The dense accelerator is switched off rather than exercised: SQLite is the
    authoritative half (``web_knowledge_vector``'s own module docstring says so)
    and it is the half these tests are about, so no assertion should depend on
    whether a 100 MB embedder happens to be cached on the machine.
    """
    from app import conversations, settings as app_settings, web_knowledge, web_knowledge_vector
    monkeypatch.setattr(app_settings.settings, "DB_PATH",
                        str(tmp_path / "web_knowledge.sqlite3"))
    monkeypatch.setattr(web_knowledge_vector, "index_chunk", lambda **kw: None)
    monkeypatch.setattr(web_knowledge_vector, "search", lambda **kw: [])
    monkeypatch.setattr(conversations, "_conn", None)
    conversations.init_db()
    web_knowledge._conn = None
    web_knowledge.init_db()
    yield web_knowledge
    if web_knowledge._conn is not None:
        web_knowledge._conn.close()
    web_knowledge._conn = None
    if conversations._conn is not None:
        conversations._conn.close()
        conversations._conn = None


def _confirmed_web_source(knowledge):
    from app import conversations
    from tests.test_observed_knowledge_tools import PAGE
    cid = conversations.create("Confirmed web source", owner="alice")["id"]
    page = {**PAGE, "text": "Installation psi value 0.041 W/(mK) for the timber frame."}
    observation = knowledge.record_observation(owner="alice", conversation_id=cid, project_id=None, page=page)
    prepared = toolkit.dispatch("save_web_knowledge", {"observation_id": observation["observation_id"]},
                                {"owner": "alice", "conversation_id": cid, "web_mode": "search"})
    assert not prepared.get("error"), prepared
    assert knowledge.search(owner="alice", project_id=None, query="timber") == []
    intent = prepared["data"]["intent"]
    return knowledge.confirm_save(intent_id=intent["intent_id"], intent_version=intent["intent_version"],
                                  owner="alice", conversation_id=cid, project_id=None)["receipt"]


def test_writing_web_knowledge_refuses_when_web_mode_is_off_and_reading_it_does_not(
        empty_knowledge_store):
    """The gate is on the egress, not on the store.

    This test used to dispatch ``search_agent_knowledge`` with ``{}`` and assert
    ``searched["error"]``, which passed for the wrong reason: the executor
    refuses an empty ``query`` before it looks at anything, so the assertion held
    whether or not there was a web gate. There is not one — that executor is the
    only one of the five with no ``web_mode`` check, because it reads the local
    SQLite store in ``app/web_knowledge.py`` and makes no request.
    """
    saved = toolkit.dispatch("save_web_knowledge", {}, {"web_mode": "off"})
    assert saved["info"]["code"] == "WEB_DISABLED"

    searched = toolkit.dispatch("search_agent_knowledge", {"query": "window psi"},
                                {"web_mode": "off", "owner": "alice"})
    assert not searched.get("error"), searched
    assert searched["data"]["query"] == "window psi"
    assert searched["data"]["returned"] == 0


def test_the_web_tools_are_not_offered_when_mode_is_off_but_the_local_store_is():
    """The rule ``_tools_for`` enforces is *needs a provider*, not *was built
    alongside the web*.

    ``search_agent_knowledge`` searches an owner-scoped SQLite store: no Brave
    key, no provider, no network. Gating it on the web switch closed the only
    door onto the one thing this platform accumulates — a user researches a
    supplier in conversation 1 with the switch on, ``save_web_knowledge``
    persists it, and in conversation 2 with the switch off the agent could not
    reach it. Saving is an egress; reading back what was already saved is not.
    """
    off = {tool["function"]["name"] for tool in brain._tools_for({"web_mode": "off"})}
    assert not EGRESS_TOOLS & off, sorted(EGRESS_TOOLS & off)
    assert "search_agent_knowledge" in off, (
        "stored knowledge is unreachable with the web switch off — it is a local "
        "SQLite read with no provider and no egress, so it does not belong in "
        "brain.WEB_TOOLS")

    on = {tool["function"]["name"] for tool in brain._tools_for({"web_mode": "search"})}
    assert EGRESS_TOOLS <= on
    assert "search_agent_knowledge" in on

    # …and the same in workbook mode, which strips WEB_TOOLS through the same
    # line. A fix that only reached knowledge mode would leave the commonest
    # turn on the platform — a workbook loaded, the web switch off — unable to
    # read what the previous conversation paid for.
    with_file = {tool["function"]["name"]
                 for tool in brain._tools_for({"file_path": "x.xlsx", "web_mode": "off"})}
    assert not EGRESS_TOOLS & with_file, sorted(EGRESS_TOOLS & with_file)
    assert "search_agent_knowledge" in with_file


def test_the_store_carries_a_candidate_across_conversations(empty_knowledge_store):
    """Conversation 1 saves with the web switch on; the store keeps it, still a
    candidate, still visible to the owner who saved it.

    The read query does not filter ``status='candidate'`` out for that owner —
    ``web_knowledge.search``'s WHERE clause is *approved-and-global OR mine* —
    so candidate content is durable and retrievable, which is the premise the
    whole accumulation story rests on. Asserted here rather than assumed.
    """
    stored = _confirmed_web_source(empty_knowledge_store)
    assert stored["verification"] == "persisted"
    assert stored["status"] == "candidate"

    mine = empty_knowledge_store.search(owner="alice", project_id=None,
                                        query="installation psi timber frame")
    assert len(mine) == 1 and mine[0]["status"] == "candidate"
    assert "0.041" in mine[0]["text"]
    # …and only mine. An owner-scoped candidate is not somebody else's evidence.
    assert empty_knowledge_store.search(owner="bob", project_id=None,
                                        query="installation psi") == []


def test_stored_knowledge_comes_back_through_the_tool_with_the_web_off(
        empty_knowledge_store):
    """The whole point, end to end through ``dispatch``: conversation 1 stores
    with the switch on, conversation 2 reads with the switch off.

    This ran as a strict xfail for as long as it took to find an owner for the
    two call sites it indicts. ``search_agent_knowledge`` and ``web_open`` both
    called ``web_search_lib.web_ref(...)``; ``app/web_search.py`` exports
    ``web_ref_from_result`` and the factory is ``evidence.web_ref``, so both
    executors raised ``AttributeError`` the moment they had a row to mint a ref
    for, and ``dispatch`` turned that into a tool failure.

    An EMPTY store hides it — every prior test of the read path either called
    ``web_knowledge.search`` directly or searched a store with nothing in it, so
    the suite was green over an executor that could not return a result. That is
    the shape to remember: the door this test walks through is the one the
    tool-offering fix just opened, and it opened onto a crash.
    """
    stored = _confirmed_web_source(empty_knowledge_store)
    assert stored["verification"] == "persisted"

    read_back = toolkit.dispatch("search_agent_knowledge",
                                 {"query": "installation psi timber frame"},
                                 {"web_mode": "off", "owner": "alice"})
    assert not read_back.get("error"), read_back
    assert read_back["data"]["returned"] == 1
    assert "0.041" in read_back["data"]["results"][0]["text"]
    # It comes back on the `web` lane and says what it is. A candidate external
    # page is not the standard and is not a PHPP result.
    assert read_back["evidence"][0]["lane"] == "web"
    assert "does not establish BODYE criteria" in read_back["data"]["note"]


def test_provider_is_unavailable_without_explicit_configuration(monkeypatch):
    monkeypatch.setattr("app.settings.settings.WEB_SEARCH_PROVIDER", "")
    assert configured_provider() is None


def test_web_open_requires_research_mode():
    result = toolkit.web_open({"url": "https://example.com"}, {"web_mode": "off"})
    assert result["info"]["code"] == "WEB_DISABLED"


def test_saved_web_knowledge_is_reusable_and_owner_scoped(tmp_path, monkeypatch):
    from app import settings as app_settings, web_knowledge
    monkeypatch.setattr(app_settings.settings, "DB_PATH", str(tmp_path / "knowledge.sqlite3"))
    web_knowledge._conn = None
    web_knowledge.init_db()
    saved = web_knowledge.save_source(
        owner="alice", scope="owner", status="candidate", project_id=None,
        url="https://example.com/window", canonical_url="https://example.com/window",
        domain="example.com", title="Window detail", source_type="manufacturer",
        terms_status="allowed", text="Installation psi value 0.04",
    )
    assert saved["created"] is True
    assert len(web_knowledge.search(owner="alice", project_id=None, query="psi value")) == 1
    assert web_knowledge.search(owner="bob", project_id=None, query="psi value") == []
    assert web_knowledge.approve_source(saved["source_id"]) is True
    approved = web_knowledge.search(owner="bob", project_id=None, query="psi value")
    assert approved[0]["status"] == "approved"
    assert approved[0]["scope"] == "global"


def test_web_research_requires_research_mode():
    result = toolkit.web_research({"url": "https://example.com"}, {"web_mode": "off"})
    assert result["info"]["code"] == "WEB_DISABLED"


def test_web_search_on_allows_deep_research_tool(monkeypatch):
    from app import job_types
    monkeypatch.setattr(job_types, "start", lambda *args, **kwargs: {"id": "job-test"})
    result = toolkit.web_research({"url": "https://example.com"}, {"web_mode": "search"})
    assert result.get("error") != "Web research requires research mode."


def test_web_research_follows_same_domain_and_requires_confirmation(empty_knowledge_store, monkeypatch):
    from app import conversations, job_types, web_knowledge, web_search
    cid = conversations.create("Research observations", owner="alice")["id"]
    pages = {
        "https://example.com/": {
            "url": "https://example.com/", "domain": "example.com", "title": "Home",
            "text": "Company technical information", "links": ["/manual.pdf", "https://other.test/no"],
            "document_type": "html", "retrieved_at": "2026-09-14T00:00:00Z",
        },
        "https://example.com/manual.pdf": {
            "url": "https://example.com/manual.pdf", "domain": "example.com", "title": "Manual",
            "text": "Window installation psi", "links": [], "document_type": "pdf",
            "retrieved_at": "2026-09-14T00:00:00Z",
        },
    }
    monkeypatch.setattr(web_search, "open_web_url", lambda url: pages[url])
    captured = {}

    def submit(name, fn, **kwargs):
        captured["result"] = fn()
        return {"id": "job-1", "name": name}

    monkeypatch.setattr(job_types.jobs_runner, "submit", submit)
    row = job_types.start("web_research", {"url": "https://example.com", "max_pages": 3,
                                         "conversation_id": cid}, owner="alice")
    assert row["id"] == "job-1"
    assert captured["result"]["visited"] == 2
    assert len(captured["result"]["observations"]) == 2
    assert web_knowledge.search(owner="alice", project_id=None, query="psi") == []
    observation = next(item for item in captured["result"]["observations"] if item["url"].endswith("manual.pdf"))
    intent = web_knowledge.prepare_save(owner="alice", conversation_id=cid, project_id=None,
                                       observation_id=observation["observation_id"])
    web_knowledge.confirm_save(intent_id=intent["intent_id"], intent_version=intent["intent_version"],
                               owner="alice", conversation_id=cid, project_id=None)
    results = web_knowledge.search(owner="alice", project_id=None, query="psi")
    assert any(row["url"].endswith("manual.pdf") for row in results)


def test_web_search_uses_cache_without_limiting_complex_turns(tmp_path, monkeypatch):
    from app import settings as app_settings, web_knowledge
    monkeypatch.setattr(app_settings.settings, "DB_PATH", str(tmp_path / "cache.sqlite3"))
    web_knowledge._conn = None
    web_knowledge.init_db()
    calls = {"count": 0}

    class Provider(StaticProvider):
        def search(self, query, *, limit, domains=()):
            calls["count"] += 1
            return super().search(query, limit=limit, domains=domains)

    ctx = {"web_mode": "search", "web_search_provider": Provider()}
    first = toolkit.web_search({"query": "window psi"}, ctx)
    second = toolkit.web_search({"query": "window psi"}, {"web_mode": "search", "web_search_provider": Provider()})
    assert first["data"]["returned"] == 1
    assert second["data"]["returned"] == 1
    assert calls["count"] == 1
    third = toolkit.web_search({"query": "another query"}, ctx)
    assert third["data"]["returned"] == 1
    assert calls["count"] == 2


def test_web_search_can_serve_cached_results_without_provider(tmp_path, monkeypatch):
    from app import settings as app_settings, web_knowledge
    monkeypatch.setattr(app_settings.settings, "DB_PATH", str(tmp_path / "cache-only.sqlite3"))
    monkeypatch.setattr(app_settings.settings, "WEB_SEARCH_PROVIDER", "")
    web_knowledge._conn = None
    web_knowledge.init_db()
    provider = StaticProvider()
    warm = toolkit.web_search({"query": "cached psi"}, {"web_mode": "search", "web_search_provider": provider})
    assert warm["data"]["returned"] == 1
    cold = toolkit.web_search({"query": "cached psi"}, {"web_mode": "search"})
    assert cold["data"]["returned"] == 1


def test_system_ssl_context_keeps_certificate_verification_enabled():
    from app.web_search import _system_ssl_context
    context = _system_ssl_context()
    assert context.verify_mode.name == "CERT_REQUIRED"
