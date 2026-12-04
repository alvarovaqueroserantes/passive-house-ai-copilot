"""Wave 0, the ops half: ctx carries the owner, and /ops/turns can be read.

Wave 0 changes no answer. It closes one measured hole, freezes the durable turn
log, and builds the instruments later waves are tuned against — so what this
module pins is that the instruments do not lie, and that the route they hang off
did not lose anything on the way.

THREE RULINGS THIS FILE ENFORCES, each of which is a defect already on record in
``CLAUDE.md``:

1. **A missing measurement is ABSENT, never zero.** ``tool_ms`` and
   ``header_json`` are omitted when there is nothing to report. A zero would be
   an answer — "no tools ran", "the header was empty" — where the truth is
   silence, and the whole reason ``usage_json`` had to be rescued twice is that
   nobody could tell the two apart.
2. **Telemetry never takes the route down.** An unreadable event log costs the
   caller a breakdown, not their turn list.
3. **Owner scoping is by INNER JOIN messages → conversations**, because a message
   whose conversation row is gone has no owner and "no owner" must never read as
   "yours". The tool breakdown is read through the same rule.

ONE CORRECTION TO THE BRIEF, made deliberately and visible here. The unit as
written asked for a test that ``/ops/turns`` "answers 403 to a non-admin when
PLATFORM_ADMIN_OWNERS is empty". It does not, and it must not: ``/ops/turns`` is
**owner-scoped for everyone** by design — the non-admin gets 200 and their own
turns, which is exactly what ``main._log_identity_posture`` tells the operator at
startup and what ``CLAUDE.md`` records. The admin-only pair is ``/ops/backup``
and ``/telemetry/errors``. Making ``/ops/turns`` 403 would have been a lost
feature dressed as a security fix, so both facts are pinned below instead.

NOTHING HERE SKIPS, AND THAT IS DELIBERATE. Wave 0 landed as six agents editing
one worktree at once, so ``conversations.append(header=…)``, ``append_turn_event``
and ``turn_events_for`` — the persistence half of a frozen contract — arrived
alongside this file rather than before it. The obvious move was a
``skipif(not hasattr(...))`` on each test that needs them; the obvious move is
also the gate-that-cannot-fail problem this repository names twice, because a
skip guarding a capability that has landed stops asking its question while still
reporting success. So the write half is asserted present
(``test_the_write_path_for_header_json_is_actually_live_in_this_tree``), the
legacy no-column database is BUILT rather than skipped past, and the stubbed
tests exist to pin the reader's rules — an unfinished tool, an unbound event, an
exploding log — which real rows cannot conveniently produce.
"""
from __future__ import annotations

import json
from collections import defaultdict, deque

import pytest
from fastapi.testclient import TestClient

from app import brain, conversations, events, identity, main
from app.settings import settings

HEADER = "Tailscale-User-Login"
ALVARO = "alvaro@example.com"
CLIENT = "other@example.com"


def _as(who: str) -> dict:
    return {HEADER: who}


@pytest.fixture(autouse=True)
def _reset_process_state(monkeypatch):
    """Three module globals outlive a test and must not.

    ``_loopback_breach`` is sticky by design, so a test that trips it turns
    ``/ready`` into a 503 for the rest of the session; ``_rl_hits`` buckets every
    TestClient request under one client id, so a module asking many questions
    trips 90/min and starts answering 429 — a failure that looks like a defect in
    what is under test and is not.
    """
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)
    monkeypatch.setattr(main, "_CHUNK_SESSION_OWNER", {}, raising=False)


@pytest.fixture()
def tailnet(monkeypatch):
    """The platform behind an identity proxy: a header names the caller, a
    request carrying none is refused, and two people share the machine."""
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    conversations.init_db()
    return TestClient(main.app)


@pytest.fixture()
def laptop(monkeypatch):
    """The platform on a laptop: no header, one owner, no refusals."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    conversations.init_db()
    return TestClient(main.app)


def _script_brain(monkeypatch, stream, seen: dict | None = None):
    """Replace the agent loop with a fixed event stream, recording the ctx it got.

    Nothing here should reach a model, a workbook or LibreOffice: what is under
    test is the route around the loop.
    """
    async def fake(history, ctx=None, *, request_id=None):
        if seen is not None:
            seen["ctx"] = dict(ctx or {})
        for event in stream:
            yield event
    monkeypatch.setattr(brain, "stream_reply", fake)


# ── UNIT 1: ctx carries the resolved owner ──────────────────────────────────────
#
# One line, and the owner fence rests on it. Before it, `grep -c owner
# app/toolkit.py` returned 1 — an unrelated comment — so no tool could tell who
# was asking, while `toolkit._file_path` documents "Explicit arg wins over
# session context": a `file_path` the MODEL supplied outranked the owner-scoped
# path `_grounding` resolved for the caller one line earlier.


def test_ctx_carries_the_resolved_owner(tailnet, monkeypatch):
    seen: dict = {}
    _script_brain(monkeypatch, [events.done(usage={"prompt": 1, "completion": 1})], seen)

    res = tailnet.post("/ask", json={"message": "heating demand?"}, headers=_as(ALVARO))

    assert res.status_code == 200
    assert seen["ctx"]["owner"] == ALVARO


def test_ctx_owner_is_the_caller_and_not_a_constant(tailnet, monkeypatch):
    """Two identities, two ctx owners. A fence fed a constant is not a fence."""
    seen: dict = {}
    _script_brain(monkeypatch, [events.done(usage={"prompt": 1, "completion": 1})], seen)

    tailnet.post("/ask", json={"message": "q"}, headers=_as(ALVARO))
    first = seen["ctx"]["owner"]
    tailnet.post("/ask", json={"message": "q"}, headers=_as(CLIENT))

    assert first == ALVARO
    assert seen["ctx"]["owner"] == CLIENT


def test_ctx_owner_is_the_NORMALISED_identity_not_the_raw_header(tailnet, monkeypatch):
    """``Alvaro@Example.COM`` and ``alvaro@example.com`` are one person, not two
    silos — and the fence compares owners, so it has to be the canonical one."""
    seen: dict = {}
    _script_brain(monkeypatch, [events.done(usage={"prompt": 1, "completion": 1})], seen)

    tailnet.post("/ask", json={"message": "q"}, headers=_as("Alvaro@Example.COM"))

    assert seen["ctx"]["owner"] == ALVARO
    assert seen["ctx"]["owner"] == identity.normalise("Alvaro@Example.COM")


def test_ctx_owner_in_single_owner_mode_is_the_default_owner(laptop, monkeypatch):
    """A laptop has no proxy and therefore no header. The fence still needs an
    owner, and it is the one every row on that machine is written under."""
    seen: dict = {}
    _script_brain(monkeypatch, [events.done(usage={"prompt": 1, "completion": 1})], seen)

    laptop.post("/ask", json={"message": "q"})

    assert seen["ctx"]["owner"] == "local"


def test_ctx_keeps_every_key_the_tool_layer_already_relied_on(tailnet, monkeypatch):
    """`owner` is ADDITIVE. A tool reading `file_path` or `project_files` must
    not discover that a telemetry wave moved its ground."""
    seen: dict = {}
    _script_brain(monkeypatch, [events.done(usage={"prompt": 1, "completion": 1})], seen)

    tailnet.post("/ask", json={"message": "q"}, headers=_as(ALVARO))

    assert set(seen["ctx"]) >= {"conversation_id", "file_id", "file_path",
                                "project_id", "project_files", "reasoning_effort",
                                "owner"}


# ── the gate on /ops/turns, and the gate it is NOT ──────────────────────────────


def test_ops_turns_refuses_an_anonymous_caller(tailnet):
    res = tailnet.get("/ops/turns")
    assert res.status_code == 401
    assert "no authenticated identity" in res.text


def test_ops_turns_answers_a_non_admin_owner_scoped_rather_than_403(tailnet):
    """Owner-scoped for everyone is this route's DESIGN, not a fallback.

    See the module docstring: the brief asked for 403 here. Returning 403 would
    delete a working view for every non-admin on the platform.
    """
    res = tailnet.get("/ops/turns", headers=_as(CLIENT))

    assert res.status_code == 200
    body = res.json()
    assert body["scope"] == "owner"
    assert body["owner"] == CLIENT


def test_the_admin_only_pair_answers_403_with_an_empty_allowlist(tailnet):
    """``PLATFORM_ADMIN_OWNERS`` empty means NOBODY is an operator — the safe default.
    This is the 403 the brief was reaching for, on the two routes that have it."""
    assert tailnet.get("/ops/backup", headers=_as(CLIENT)).status_code == 403
    assert tailnet.get("/telemetry/errors", headers=_as(CLIENT)).status_code == 403


def test_ops_turns_still_shows_only_the_callers_own_turns(tailnet):
    """The 2026-08-24 scoping ruling, re-asked after this wave touched the route:
    a removed WHERE clause here hands every conversation id on the platform to
    anyone who can reach the port."""
    mine = conversations.create("Mi casa", owner=ALVARO)["id"]
    theirs = conversations.create("Su casa", owner=CLIENT)["id"]
    conversations.append(mine, "assistant", "a", tokens={"prompt": 1, "completion": 2})
    conversations.append(theirs, "assistant", "b", tokens={"prompt": 10, "completion": 20})

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert body["returned"] == 1
    assert [t["conversation_id"] for t in body["turns"]] == [mine]


def test_ops_turns_keeps_every_key_it_had_before_this_wave(tailnet):
    """A removed key is a lost feature. These six are the documented surface."""
    conversations.append(
        conversations.create("T", owner=ALVARO)["id"], "assistant", "a",
        tokens={"prompt": 1, "completion": 2, "citation_value_mismatches": 1})

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert set(body) >= {"returned", "scope", "owner", "all_time",
                         "integrity_totals_in_window", "note", "turns"}
    assert body["integrity_totals_in_window"]["citation_value_mismatches"] == 1
    assert body["all_time"]["total_tokens"] == 3
    turn = body["turns"][0]
    assert set(turn) >= {"message_id", "conversation_id", "created_at", "total_tokens"}


# ── UNIT 0.4: header_json ───────────────────────────────────────────────────────
#
# The column is the persistence agent's; writing it at APPEND time is this
# agent's, and it is not a style choice. `usage_json` was filled only by the
# migration in `init_db`, so /ops/turns was blind to every turn written since the
# last restart — three of test 7's four turns were invisible until they were
# recovered from the legacy `tokens` column. Twice is a design rule.

HEADER_RECORD = {"system_chars": 4096, "sections": ["identity", "tools", "ledger"],
                 "tools_declared": 12}


def _add_header_column() -> bool:
    """Give this test's OWN database the column, if it does not have it.

    The database here is ``tmp_path``-scoped by the root ``conftest``'s autouse
    ``_isolate_state``; nothing production is touched. This exists so the READ
    half can be proven before the WRITE half lands — and it is a no-op once the
    persistence agent's migration is in the tree.
    """
    conn = conversations._connect()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if "header_json" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN header_json TEXT")
        conn.commit()
    return True


def test_a_stored_header_json_round_trips_through_ops_turns(tailnet):
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _add_header_column()
    conn = conversations._connect()
    conn.execute("UPDATE messages SET header_json = ? WHERE id = ?",
                 (json.dumps(HEADER_RECORD), mid))
    conn.commit()

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    # Parsed, not the stored string: a consumer must not have to json.loads twice.
    assert turn["header_json"] == HEADER_RECORD


def test_header_json_is_absent_not_null_when_the_turn_stored_none(tailnet):
    """A turn whose loop published no header carries NO key. `null` would be a
    claim that the header was empty; the truth is that nothing was recorded."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 2})
    _add_header_column()

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert "header_json" not in turn


def test_ops_turns_reads_a_database_that_has_no_header_json_column(monkeypatch, tmp_path):
    """The column arrives by migration. A database that has not had it yet — a
    restored backup, a legacy file, a process that never ran ``init_db`` — must
    still get its turn list, not a 500 from a SELECT naming a column that is not
    there.

    Built by hand rather than skipped: ``CREATE TABLE IF NOT EXISTS`` leaves a
    legacy table exactly as it was, so ``_connect`` on this file gives the
    pre-wave shape and the migration never runs. A test that skipped itself once
    the schema caught up would stop asking the question while still reporting
    success — the failure mode this repository names twice.
    """
    import sqlite3
    path = tmp_path / "legacy.sqlite3"
    legacy = sqlite3.connect(str(path))
    legacy.executescript("""
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, design_context TEXT,
            owner TEXT NOT NULL DEFAULT '');
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT, tool_calls TEXT, reasoning TEXT,
            tokens INTEGER DEFAULT 0, created_at REAL NOT NULL,
            usage_json TEXT, total_tokens INTEGER, ledger_json TEXT);
        INSERT INTO conversations VALUES ('c1', 'T', 1.0, 1.0, NULL, 'alvaro@example.com');
        INSERT INTO messages (conversation_id, role, content, created_at,
                              usage_json, total_tokens)
             VALUES ('c1', 'assistant', 'a', 2.0, '{"prompt": 1, "completion": 2}', 3);
    """)
    legacy.commit()
    legacy.close()

    monkeypatch.setattr(settings, "DB_PATH", str(path))
    monkeypatch.setattr(conversations, "_conn", None, raising=False)
    monkeypatch.setattr(conversations, "_message_cols", None, raising=False)
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    client = TestClient(main.app)

    assert "header_json" not in {
        r[1] for r in conversations._connect().execute("PRAGMA table_info(messages)")}

    res = client.get("/ops/turns", headers=_as(ALVARO))

    assert res.status_code == 200
    body = res.json()
    assert body["returned"] == 1
    assert "header_json" not in body["turns"][0]


def test_a_corrupt_header_json_costs_the_key_and_not_the_turn(tailnet):
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _add_header_column()
    conn = conversations._connect()
    conn.execute("UPDATE messages SET header_json = ? WHERE id = ?", ("{not json", mid))
    conn.commit()

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert body["returned"] == 1
    assert "header_json" not in body["turns"][0]


def test_ask_writes_the_done_events_header_at_append_time(tailnet, monkeypatch):
    """End to end: the loop publishes a header on `done`, the route stores it in
    the same INSERT as usage_json, and /ops/turns reads it back. NOT a startup
    migration — the row is readable without restarting anything."""
    # Built through the real constructor, so this also pins `done(header=…)` —
    # an additive OPTIONAL field on a FROZEN event type, which is what the wave
    # was allowed to add.
    done = events.done(usage={"prompt": 1, "completion": 2}, header=HEADER_RECORD)
    _script_brain(monkeypatch, [events.text("hi"), done])

    res = tailnet.post("/ask", json={"message": "q"}, headers=_as(ALVARO))
    assert res.status_code == 200

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]
    assert turn["header_json"] == HEADER_RECORD


def test_a_turn_whose_done_event_carries_no_header_stores_null(tailnet, monkeypatch):
    _script_brain(monkeypatch, [events.text("hi"),
                                events.done(usage={"prompt": 1, "completion": 2})])

    tailnet.post("/ask", json={"message": "q"}, headers=_as(ALVARO))

    row = conversations._connect().execute(
        "SELECT header_json FROM messages WHERE role = 'assistant'").fetchone()
    assert row["header_json"] is None


def test_the_write_path_for_header_json_is_actually_live_in_this_tree():
    """The guard must never become the reason the telemetry stopped.

    ``_append_turn_kwargs`` probes ``conversations.append``'s signature because
    it is called from ``gen()``'s ``finally``, AFTER the client has consumed the
    stream — a ``TypeError`` there loses the whole turn, silently, with the user
    looking at an answer that will not be in their history. That guard is exactly
    the shape that can absorb a regression without anyone noticing, so it is
    pinned open: in THIS tree ``append`` takes ``header``, and a revert of
    ``conversations.py`` fails here rather than going quiet.
    """
    assert main._APPEND_ACCEPTS_HEADER is True
    assert main._append_turn_kwargs({"a": 1}) == {"header": {"a": 1}}
    # …and a turn with no header passes no argument at all, so `append` writes
    # NULL by its own default rather than being handed an invented empty dict.
    assert main._append_turn_kwargs(None) == {}


# ── UNIT 0.5: tool_ms, derived from turn_events ─────────────────────────────────
#
# `turn_events_for(conversation_id, *, owner, turn_id=None)` is the frozen
# contract. Rows carry `type`, `name`, `message_id`, `t_start`, `t_end`. Where
# the writer has not landed, the reader is exercised against that exact shape.


def _event(mid, name, *, t_start=100.0, t_end=100.25, type="tool/result", **extra):
    return {"type": type, "name": name, "message_id": str(mid), "seq": 1,
            "t_start": t_start, "t_end": t_end, "ok": 1, **extra}


def _stub_events(monkeypatch, rows, calls: list | None = None):
    def reader(cid, *, owner, turn_id=None):
        if calls is not None:
            calls.append({"cid": cid, "owner": owner, "turn_id": turn_id})
        return list(rows)
    monkeypatch.setattr(conversations, "turn_events_for", reader, raising=False)
    monkeypatch.setattr(settings, "TURN_EVENTS", True, raising=False)


def test_tool_ms_is_absent_when_the_turn_has_no_events(tailnet):
    """ABSENT, not `{}` and not zero. An empty breakdown and "no tools ran" are
    different claims, and this wave exists so they can be told apart."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 2})

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert "tool_ms" not in turn


def test_tool_ms_appears_when_turn_events_rows_exist(tailnet, monkeypatch):
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _stub_events(monkeypatch, [
        _event(mid, "read_file", t_start=10.0, t_end=10.25),      # 250 ms
        _event(mid, "read_file", t_start=11.0, t_end=11.5),       # 500 ms
        _event(mid, "evaluate_change", t_start=12.0, t_end=68.0),  # 56 s
    ])

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert turn["tool_ms"] == {"read_file": 750.0, "evaluate_change": 56000.0}


def test_tool_ms_ignores_events_that_are_not_tool_results(tailnet, monkeypatch):
    """`round/start`, `compaction/prune` and `turn/end` are real rows in the same
    table. Summing them into a per-tool figure would invent time nobody spent."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _stub_events(monkeypatch, [
        _event(mid, "read_file", t_start=0.0, t_end=1.0, type="tool/call"),
        _event(mid, None, t_start=0.0, t_end=9.0, type="round/start"),
        _event(mid, None, t_start=0.0, t_end=9.0, type="turn/end"),
        _event(mid, "read_file", t_start=2.0, t_end=2.5),
    ])

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert turn["tool_ms"] == {"read_file": 500.0}


def test_an_unfinished_tool_contributes_no_time_at_all(tailnet, monkeypatch):
    """A `tool/result` with no `t_end` is a tool still running. Counting it as
    0 ms would report an instant tool; the honest report is that it is not in
    the breakdown."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _stub_events(monkeypatch, [_event(mid, "sweep_changes", t_start=5.0, t_end=None)])

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert "tool_ms" not in turn


def test_an_event_bound_to_no_message_is_not_attributed_to_a_turn(tailnet, monkeypatch):
    """`bind_turn_events_to_message` runs after the turn is stored, so rows exist
    with `message_id` NULL. They belong to no turn and are not guessed at."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    rows = [_event(mid, "read_file", t_start=0.0, t_end=0.1)]
    rows.append({**_event(mid, "check_compliance", t_start=0.0, t_end=9.0),
                 "message_id": None})

    _stub_events(monkeypatch, rows)
    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert turn["tool_ms"] == {"read_file": 100.0}


def test_the_events_read_is_scoped_to_the_caller(tailnet, monkeypatch):
    """The breakdown is read through the SAME owner rule as the turn list. If
    this ever passes something other than the caller, a turn's tool timings —
    which name the tools someone else's workbook was put through — cross a
    tenant boundary."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 2})
    calls: list = []
    _stub_events(monkeypatch, [], calls)

    tailnet.get("/ops/turns", headers=_as(ALVARO))

    assert calls and all(c["owner"] == identity.normalise(ALVARO) for c in calls)
    assert all(c["cid"] == cid for c in calls)


def test_an_unreadable_event_log_costs_the_breakdown_not_the_turn_list(
        tailnet, monkeypatch):
    """Telemetry must never take down the thing it reports on."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 2})

    def exploding(cid, *, owner, turn_id=None):
        raise sqlite_error()

    def sqlite_error():
        import sqlite3
        return sqlite3.OperationalError("no such table: turn_events")

    monkeypatch.setattr(conversations, "turn_events_for", exploding, raising=False)
    monkeypatch.setattr(settings, "TURN_EVENTS", True, raising=False)

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert body["returned"] == 1
    assert "tool_ms" not in body["turns"][0]


def test_turn_events_off_behaves_exactly_as_before_the_wave(tailnet, monkeypatch):
    """Every Wave 0 flag has the same contract: off means today's behaviour."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    _stub_events(monkeypatch, [_event(mid, "read_file", t_start=0.0, t_end=1.0)])
    monkeypatch.setattr(settings, "TURN_EVENTS", False, raising=False)

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert "tool_ms" not in turn


@pytest.mark.parametrize("event,expected", [
    ({"t_start": 1.0, "t_end": 1.5}, 500.0),
    ({"t_start": 1.0, "t_end": 1.0}, 0.0),          # a real instant, measured
    ({"t_start": 1.0, "t_end": None}, None),        # still running
    ({"t_start": None, "t_end": 1.0}, None),        # never started
    ({"t_start": 2.0, "t_end": 1.0}, None),         # clock went backwards
    ({"t_start": 1.0, "t_end": 9.0, "meta": {"ms": 42.0}}, 42.0),
    ({"t_start": 1.0, "t_end": 9.0, "meta_json": '{"ms": 7}'}, 7.0),
    ({"t_start": 1.0, "t_end": 1.5, "meta_json": "{oops"}, 500.0),
])
def test_event_ms_prefers_the_writers_measurement_and_refuses_to_guess(event, expected):
    """`meta["ms"]` wins because the writer measured the call; this reader would
    be subtracting two clock reads around it. `None` — never 0.0 — whenever the
    row cannot say."""
    assert main._event_ms(event) == expected


def test_tool_ms_over_the_real_turn_events_table(tailnet):
    """The same assertion, with no stub anywhere: real rows, real owner join."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    mid = conversations.append(cid, "assistant", "a",
                               tokens={"prompt": 1, "completion": 2})
    conversations.append_turn_event(
        conversation_id=cid, turn_id="t1", seq=1, type="tool/result",
        name="read_file", t_start=10.0, t_end=10.5, ok=1, message_id=str(mid))

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert turn["tool_ms"] == {"read_file": 500.0}


def test_the_platform_wide_view_asks_each_conversation_who_owns_it(laptop):
    """Single-owner mode IS the platform-wide branch — ``_require_admin``'s rule
    is that the sole user of a laptop is the operator — and it is the path a
    developer reads every day, so it gets its own measurement.

    The branch matters because ``turn_events_for`` is owner-scoped: passing the
    admin's own address for somebody else's conversation returns nothing, and
    nothing is indistinguishable from "no tools ran".
    """
    mine = conversations.create("Mine", owner="local")["id"]
    theirs = conversations.create("Theirs", owner="user-2c936c@example.com")["id"]
    a = conversations.append(mine, "assistant", "a", tokens={"prompt": 1, "completion": 2})
    b = conversations.append(theirs, "assistant", "b", tokens={"prompt": 1, "completion": 2})
    conversations.append_turn_event(
        conversation_id=mine, turn_id="t1", seq=1, type="tool/result",
        name="read_file", t_start=0.0, t_end=0.2, ok=1, message_id=str(a))
    conversations.append_turn_event(
        conversation_id=theirs, turn_id="t2", seq=1, type="tool/result",
        name="sweep_changes", t_start=0.0, t_end=3.0, ok=1, message_id=str(b))

    body = laptop.get("/ops/turns").json()

    assert body["scope"] == "platform"
    by_message = {t["message_id"]: t for t in body["turns"]}
    assert by_message[a]["tool_ms"] == {"read_file": 200.0}
    assert by_message[b]["tool_ms"] == {"sweep_changes": 3000.0}


def test_ask_binds_the_turns_events_to_the_message_it_wrote(tailnet, monkeypatch):
    """The whole instrument, end to end, with nothing stubbed but the loop.

    Events are written under ``header["turn_id"]`` while the loop runs, before
    any assistant message exists, so their ``message_id`` is NULL. If nothing
    binds them, ``turn_events`` fills up on every turn and ``/ops/turns`` reports
    a ``tool_ms`` on none of them — an instrument written by everyone and read by
    nobody, which is the ``usage_json`` failure this repository records twice.
    ``POST /ask`` is the only place both ids exist.
    """
    turn_id = "abc123"
    done = events.done(usage={"prompt": 1, "completion": 2},
                       header={**HEADER_RECORD, "turn_id": turn_id})
    _script_brain(monkeypatch, [events.text("hi"), done])

    cid = conversations.create("T", owner=ALVARO)["id"]
    # Written the way the loop writes them: bound to the turn, not to a message.
    conversations.append_turn_event(
        conversation_id=cid, turn_id=turn_id, seq=1, type="tool/result",
        name="check_compliance", t_start=1.0, t_end=1.75, ok=1)
    assert conversations.turn_events_for(cid, owner=ALVARO)[0]["message_id"] is None

    res = tailnet.post("/ask", json={"message": "q", "conversation_id": cid},
                       headers=_as(ALVARO))
    assert res.status_code == 200

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]
    assert turn["tool_ms"] == {"check_compliance": 750.0}


def test_a_turn_with_no_turn_id_binds_nothing_and_still_persists(tailnet, monkeypatch):
    """A loop that published no header — or a header without a turn id — leaves
    the events unbound rather than attaching them to a turn by guesswork."""
    _script_brain(monkeypatch, [events.text("hi"),
                                events.done(usage={"prompt": 1, "completion": 2})])
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append_turn_event(
        conversation_id=cid, turn_id="orphan", seq=1, type="tool/result",
        name="read_file", t_start=1.0, t_end=2.0, ok=1)

    res = tailnet.post("/ask", json={"message": "q", "conversation_id": cid},
                       headers=_as(ALVARO))
    assert res.status_code == 200

    assert conversations.turn_events_for(cid, owner=ALVARO)[0]["message_id"] is None
    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]
    assert "tool_ms" not in turn


# ── UNIT 0.5: the additive usage keys, and what they are NOT ────────────────────


def test_the_token_meter_keys_surface_on_the_turn(tailnet):
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={
        "prompt": 1, "completion": 2, "pressure_tokens": 48_000,
        "projected_tokens": 51_500, "context_window": 128_000,
        "malformed_tool_args": 2})

    turn = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()["turns"][0]

    assert turn["pressure_tokens"] == 48_000
    assert turn["projected_tokens"] == 51_500
    assert turn["context_window"] == 128_000
    assert turn["malformed_tool_args"] == 2


def test_pressure_and_projected_are_labelled_composition_not_cost(tailnet):
    """Said in the PAYLOAD, not only in the docstring: the consumer that would
    sum these into a bill is the one that never reads the docstring. On a long
    thread the pressure is most of the window, so a spend figure built from it
    would be wrong by that much."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={
        "prompt": 1, "completion": 2, "pressure_tokens": 48_000,
        "projected_tokens": 51_500, "context_window": 128_000})

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert set(body["composition_not_cost"]["keys"]) == {"pressure_tokens",
                                                         "projected_tokens"}
    assert "not what was billed" in body["composition_not_cost"]["note"]
    # …and the proof that it is not merely said: all_time counts prompt+completion.
    assert body["all_time"]["total_tokens"] == 3


def test_malformed_tool_args_is_counted_as_an_integrity_defect(tailnet):
    """A tool call the model emitted that would not parse belongs with the
    citation mismatches, not with the token counts."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a",
                         tokens={"prompt": 1, "completion": 2, "malformed_tool_args": 3})
    conversations.append(cid, "assistant", "b",
                         tokens={"prompt": 1, "completion": 2, "malformed_tool_args": 1})

    totals = tailnet.get("/ops/turns",
                         headers=_as(ALVARO)).json()["integrity_totals_in_window"]

    assert totals["malformed_tool_args"] == 4


def test_the_context_meter_window_is_absent_when_no_turn_carries_it(tailnet):
    """A window of turns written before the meter existed has nothing to say
    about context pressure. Zeroes would be an answer."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={"prompt": 1, "completion": 2})

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert "context_meter_in_window" not in body


def test_the_context_meter_window_reports_the_peak_it_measured(tailnet):
    cid = conversations.create("T", owner=ALVARO)["id"]
    conversations.append(cid, "assistant", "a", tokens={
        "prompt": 1, "completion": 2, "pressure_tokens": 10_000,
        "projected_tokens": 12_000, "context_window": 128_000})
    conversations.append(cid, "assistant", "b", tokens={
        "prompt": 1, "completion": 2, "pressure_tokens": 90_000,
        "projected_tokens": 95_000, "context_window": 128_000})

    meter = tailnet.get("/ops/turns",
                        headers=_as(ALVARO)).json()["context_meter_in_window"]

    assert meter["turns_with_meter"] == 2
    assert meter["max_pressure_tokens"] == 90_000
    assert meter["max_projected_tokens"] == 95_000
    assert meter["context_window"] == 128_000


def test_a_legacy_integer_usage_json_costs_its_row_and_not_the_endpoint(tailnet):
    """``init_db``'s migration copies the legacy ``tokens`` column into
    ``usage_json`` verbatim, and that column has held bare integers. Such a row
    parses as JSON and is not a usage dict — ``**usage`` raised on it, so ONE
    legacy row 500'd the whole telemetry view. It is skipped now."""
    cid = conversations.create("T", owner=ALVARO)["id"]
    good = conversations.append(cid, "assistant", "a",
                                tokens={"prompt": 1, "completion": 2})
    legacy = conversations.append(cid, "assistant", "b", tokens=7)
    conn = conversations._connect()
    conn.execute("UPDATE messages SET usage_json = '7' WHERE id = ?", (legacy,))
    conn.commit()

    body = tailnet.get("/ops/turns", headers=_as(ALVARO)).json()

    assert body["returned"] == 1
    assert body["turns"][0]["message_id"] == good
