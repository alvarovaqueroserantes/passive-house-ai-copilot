"""Conversation store — CRUD, ordering, and cascade delete (SQLite)."""
import importlib

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    from app import conversations as cv
    importlib.reload(cv)          # rebind the module to the patched settings
    cv._conn = None
    cv.init_db()
    return cv


def test_create_list_get(store):
    c = store.create("First", {"climate": {"uid": "ES:1"}})
    assert store.exists(c["id"])
    store.append(c["id"], "user", "hi")
    store.append(c["id"], "assistant", "hello", tool_calls=[{"name": "run_energy_model"}], reasoning="r")
    got = store.get(c["id"])
    assert got["design_context"]["climate"]["uid"] == "ES:1"
    msgs = store.messages(c["id"])
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["tool_calls"][0]["name"] == "run_energy_model"
    listed = store.list_all()
    assert listed[0]["message_count"] == 2


def test_rename_and_delete_cascades(store):
    c = store.create("X")
    store.append(c["id"], "user", "q")
    assert store.rename(c["id"], "Renamed") is True
    assert store.get(c["id"])["title"] == "Renamed"
    assert store.delete(c["id"]) is True
    assert store.exists(c["id"]) is False
    assert store.messages(c["id"]) == []  # cascade removed the messages


def test_missing_ops_return_false(store):
    assert store.rename("nope", "x") is False
    assert store.delete("nope") is False
    assert store.get("nope") is None


def test_update_last_user_edits_and_truncates(store):
    c = store.create("E")
    store.append(c["id"], "user", "old question")
    store.append(c["id"], "assistant", "old answer")
    assert store.update_last_user(c["id"], "new question") is True
    msgs = store.messages(c["id"])
    assert [m["role"] for m in msgs] == ["user"]          # trailing assistant dropped
    assert msgs[0]["content"] == "new question"           # user content edited
    # no user turn → False
    empty = store.create("E2")
    assert store.update_last_user(empty["id"], "x") is False


def test_feedback_targets_latest_assistant(store):
    c = store.create("F")
    store.append(c["id"], "user", "q")
    aid = store.append(c["id"], "assistant", "a")
    assert store.set_feedback(c["id"], "up") is True
    assert store.get_feedback(aid) == "up"
    assert store.set_feedback(c["id"], "down") is True    # upsert
    assert store.get_feedback(aid) == "down"
    assert store.set_feedback(c["id"], "sideways") is False  # invalid value
    # no assistant turn → False
    c2 = store.create("F2")
    store.append(c2["id"], "user", "q")
    assert store.set_feedback(c2["id"], "up") is False


def test_delete_last_assistant_only_pops_assistant(store):
    c = store.create("R")
    store.append(c["id"], "user", "q1")
    store.append(c["id"], "assistant", "a1")
    # pops the trailing assistant turn (regenerate), leaving the user turn
    assert store.delete_last_assistant(c["id"]) is True
    roles = [m["role"] for m in store.messages(c["id"])]
    assert roles == ["user"]
    # with a trailing user turn, it must NOT delete anything
    assert store.delete_last_assistant(c["id"]) is False
    assert [m["role"] for m in store.messages(c["id"])] == ["user"]


# ── the turn record (test 7: GET /ops/turns was blind to every turn since a reload) ──
#
# Conversation 787d964f7cff: message 1266 was written before a reload at 13:36
# and had usage_json/total_tokens filled — by the startup migration. 1268, 1270
# and 1272 were written after it and had both NULL, because `append` wrote the
# usage dict into the legacy `tokens` column only. The ledger was never stored.

import json
import sqlite3

from fastapi.testclient import TestClient

from app import brain, events, main
from app.settings import settings


def test_append_writes_usage_json_and_total_tokens_at_insert_time(store):
    c = store.create("T")
    usage = {"prompt": 1, "completion": 2, "cached": 0,
             "citation_value_mismatches": 1, "unresolved_citations": 0}
    mid = store.append(c["id"], "assistant", "a", tokens=usage)

    # Read the row raw: the columns the endpoint reads, not what the API repairs.
    row = store._connect().execute(
        "SELECT tokens, usage_json, total_tokens FROM messages WHERE id = ?", (mid,)).fetchone()
    assert json.loads(row["usage_json"]) == usage
    assert row["total_tokens"] == 3                       # prompt + completion, derived
    assert json.loads(row["tokens"]) == usage             # legacy column unchanged

    m = store.messages(c["id"])[0]
    assert m["usage"] == usage
    assert m["tokens"] == usage                           # existing field kept
    assert m["ledger"] == []                              # none given → []


def test_total_tokens_is_zero_when_the_usage_has_no_counts(store):
    c = store.create("T")
    mid = store.append(c["id"], "assistant", "a", tokens={"citation_value_mismatches": 0})
    row = store._connect().execute(
        "SELECT total_tokens FROM messages WHERE id = ?", (mid,)).fetchone()
    assert row["total_tokens"] == 0


def test_numeric_tokens_fill_total_tokens_and_leave_usage_empty(store):
    c = store.create("T")
    uid = store.append(c["id"], "user", "q")                       # tokens defaults to 0
    aid = store.append(c["id"], "assistant", "a", tokens=42)
    rows = {r["id"]: r for r in store._connect().execute(
        "SELECT id, usage_json, total_tokens FROM messages").fetchall()}
    assert rows[uid]["usage_json"] is None and rows[uid]["total_tokens"] == 0
    assert rows[aid]["usage_json"] is None and rows[aid]["total_tokens"] == 42
    assert store.messages(c["id"])[1]["usage"] == {}
    # get()'s message_count filters on total_tokens IS NOT NULL — it used to
    # miss every message written since the last restart.
    assert store.get(c["id"])["message_count"] == 2
    assert store.get(c["id"])["total_tokens"] == 42


def test_a_json_string_tokens_value_is_treated_as_the_dict_it_encodes(store):
    c = store.create("T")
    mid = store.append(c["id"], "assistant", "a", tokens='{"prompt": 5, "completion": 7}')
    row = store._connect().execute(
        "SELECT usage_json, total_tokens FROM messages WHERE id = ?", (mid,)).fetchone()
    assert json.loads(row["usage_json"]) == {"prompt": 5, "completion": 7}
    assert row["total_tokens"] == 12


def test_the_ledger_is_persisted_and_read_back_per_message(store):
    c = store.create("T")
    ledger = [{"ref_id": "c1", "label": "Verification!I36", "value": 15.2, "lane": "file_graph"},
              {"ref_id": "p1", "label": "PHPP manual p. 12", "lane": "corpus"}]
    mid = store.append(c["id"], "assistant", "15.2 [c1]", tokens={"prompt": 1, "completion": 1},
                       ledger=ledger)
    row = store._connect().execute(
        "SELECT ledger_json FROM messages WHERE id = ?", (mid,)).fetchone()
    assert json.loads(row["ledger_json"]) == ledger
    assert store.messages(c["id"])[0]["ledger"] == ledger


def test_conversation_refs_unions_assistant_ledgers_in_order_later_wins(store):
    c = store.create("T")
    store.append(c["id"], "user", "q1")
    store.append(c["id"], "assistant", "a1", ledger=[
        {"ref_id": "a", "value": 1}, {"ref_id": "b", "value": 2}])
    store.append(c["id"], "user", "q2")
    # a user message carrying a ledger must not count — only answers cite
    store.append(c["id"], "user", "q3", ledger=[{"ref_id": "zzz", "value": 0}])
    store.append(c["id"], "assistant", "a2", ledger=[
        {"ref_id": "b", "value": 20}, {"ref_id": "c", "value": 3}, {"no_ref_id": True}])
    store.append(c["id"], "assistant", "a3 without a ledger")

    refs = store.conversation_refs(c["id"])
    assert list(refs) == ["a", "b", "c"]                   # b moved to the end: later wins
    assert refs["b"] == {"ref_id": "b", "value": 20}
    assert "zzz" not in refs
    assert store.conversation_refs("nope") == {}


def test_conversation_refs_keeps_the_newest_cap_entries(store):
    c = store.create("T")
    for turn in range(3):
        store.append(c["id"], "assistant", f"a{turn}",
                     ledger=[{"ref_id": f"r{turn}-{i}"} for i in range(10)])
    # the cap drops from the front, so the oldest turn goes first
    refs = store.conversation_refs(c["id"], cap=15)
    assert len(refs) == 15
    assert list(refs)[0] == "r1-5"
    assert list(refs)[-1] == "r2-9"
    assert store.CONVERSATION_REFS_CAP == 400
    assert len(store.conversation_refs(c["id"])) == 30     # under the default cap


def test_carry_round_trips_and_is_empty_when_unset(store):
    c = store.create("T")
    assert store.get_carry(c["id"]) == {}
    carry = {"pending": {"calls": [{"name": "evaluate_change", "args": {"wall_u": 0.12}}],
                         "note": "cut at round 6"},
             "dead_ends": [{"changes": {"frame_component": "x"}, "reason": "broke G614"}]}
    assert store.set_carry(c["id"], carry) is True
    assert store.get_carry(c["id"]) == carry
    assert store.set_carry(c["id"], {}) is True
    assert store.get_carry(c["id"]) == {}
    assert store.set_carry("nope", carry) is False
    assert store.get_carry("nope") == {}
    # the carry is not a user-visible edit, so it does not reorder the thread list
    before = store.get(c["id"])["updated_at"]
    store.set_carry(c["id"], carry)
    assert store.get(c["id"])["updated_at"] == before


def test_a_legacy_database_gains_the_columns_and_the_backfill_still_runs(tmp_path, monkeypatch):
    """A database from before the turn record: old CREATE TABLE, a JSON blob in
    ``tokens``. ``init_db`` must add the four columns, backfill usage/total from
    the blob, and new appends must land in the new columns directly."""
    path = tmp_path / "legacy.sqlite3"
    legacy = sqlite3.connect(str(path))
    legacy.executescript("""
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, design_context TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT NOT NULL, content TEXT, tool_calls TEXT, reasoning TEXT,
            tokens INTEGER DEFAULT 0, created_at REAL NOT NULL);
        INSERT INTO conversations VALUES ('old1', 'old', 1.0, 2.0, '{}');
        INSERT INTO messages(conversation_id, role, content, tokens, created_at)
            VALUES ('old1', 'user', 'q', 0, 1.0);
        INSERT INTO messages(conversation_id, role, content, tokens, created_at)
            VALUES ('old1', 'assistant', 'a',
                    '{"prompt": 98994, "completion": 9642, "citation_value_mismatches": 1}', 2.0);
    """)
    legacy.commit()
    legacy.close()

    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(path))
    from app import conversations as cv
    importlib.reload(cv)
    cv._conn = None
    cv.init_db()

    cols = {r[1] for r in cv._connect().execute("PRAGMA table_info(messages)")}
    assert {"usage_json", "total_tokens", "ledger_json"} <= cols
    conv_cols = {r[1] for r in cv._connect().execute("PRAGMA table_info(conversations)")}
    assert "carry_json" in conv_cols

    msgs = cv.messages("old1")
    assert msgs[1]["usage"]["citation_value_mismatches"] == 1      # backfilled from the blob
    assert msgs[1]["ledger"] == []                                  # nothing to backfill from
    assert cv.get("old1")["total_tokens"] == 108636
    assert cv.get_carry("old1") == {}
    assert cv.conversation_refs("old1") == {}

    cv.append("old1", "assistant", "b", tokens={"prompt": 1, "completion": 2},
              ledger=[{"ref_id": "n1"}])
    assert cv.conversation_refs("old1") == {"n1": {"ref_id": "n1"}}
    assert cv.get("old1")["total_tokens"] == 108636 + 3
    cv.init_db()                                                    # idempotent on the new shape


# ── the endpoints: what the store writes is what the API shows, immediately ─────

@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """A private database that has NEVER run ``init_db`` — so nothing here can be
    credited to the startup migration. Only ``_connect`` (CREATE TABLE) runs."""
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "fresh.sqlite3"))
    from app import conversations as cv
    importlib.reload(cv)
    cv._conn = None
    yield cv
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = None


@pytest.fixture
def client(fresh_db, tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    return TestClient(main.app)


def test_ops_turns_lists_a_turn_the_moment_it_is_written(client, fresh_db):
    c = fresh_db.create("T")
    mid = fresh_db.append(c["id"], "assistant", "a",
                          tokens={"prompt": 1, "completion": 2, "citation_value_mismatches": 1})

    res = client.get("/ops/turns")

    assert res.status_code == 200
    body = res.json()
    assert body["returned"] == 1
    turn = body["turns"][0]
    assert turn["message_id"] == mid
    assert turn["conversation_id"] == c["id"]
    assert turn["total_tokens"] == 3
    assert turn["citation_value_mismatches"] == 1
    assert body["integrity_totals_in_window"]["citation_value_mismatches"] == 1
    assert body["all_time"]["total_tokens"] == 3


def test_ops_turns_sums_the_number_check_and_the_citation_swap(client, fresh_db):
    """Telemetry whose false-flag rate must be read off real traffic before any
    enforcement is only useful where something sums it (`app/number_proof.py`)."""
    c = fresh_db.create("T")
    for n in (1, 2):
        fresh_db.append(c["id"], "assistant", "a", tokens={
            "prompt": 1, "completion": 1, "unbacked_numbers": n,
            "published_unbacked_numbers": n - 1, "citation_swaps": n})

    totals = client.get("/ops/turns").json()["integrity_totals_in_window"]

    assert (totals["unbacked_numbers"], totals["published_unbacked_numbers"],
            totals["citation_swaps"]) == (3, 1, 3)


def _script(monkeypatch, stream):
    async def fake(history, ctx=None, *, request_id=None):
        for event in stream:
            yield event
    monkeypatch.setattr(brain, "stream_reply", fake)


def test_ask_persists_the_done_ledger_and_usage_with_the_turn(client, fresh_db, monkeypatch):
    ledger = [{"ref_id": "c1", "label": "Verification!I36", "value": 15.2, "lane": "file_graph"}]
    usage = {"prompt": 10, "completion": 2, "citation_value_mismatches": 0,
             "unresolved_citations": 1, "tool_failures": 0, "refused_calls": 0,
             "deadline_hit": False}
    _script(monkeypatch, [events.tool_call("t1", "read_file", {}),
                          events.evidence(ledger),
                          events.text("15.2 kWh/(m²a) [c1]"),
                          events.done(ledger=ledger, lanes={"file_graph": 1}, usage=usage)])

    res = client.post("/ask", json={"message": "heating demand?"})
    cid = res.headers["X-Conversation-Id"]

    # the store
    assistant = fresh_db.messages(cid)[-1]
    assert assistant["ledger"] == ledger
    assert assistant["usage"] == usage
    assert assistant["tool_calls"] == [{"name": "read_file", "args": {}}]
    assert fresh_db.conversation_refs(cid) == {"c1": ledger[0]}

    # the read API carries both per message, alongside the existing fields
    conv = client.get(f"/conversations/{cid}").json()
    roles = [m["role"] for m in conv["messages"]]
    assert roles == ["user", "assistant"]
    got = conv["messages"][1]
    assert got["ledger"] == ledger
    assert got["usage"] == usage
    assert got["tokens"] == usage
    assert "cost" in got and "content" in got
    assert conv["messages"][0]["ledger"] == [] and conv["messages"][0]["usage"] == {}

    # and /ops/turns sees it without a restart
    turns = client.get("/ops/turns").json()
    assert [t["message_id"] for t in turns["turns"]] == [assistant["id"]]
    assert turns["turns"][0]["unresolved_citations"] == 1
    assert turns["integrity_totals_in_window"]["unresolved_citations"] == 1


def test_a_turn_that_never_reaches_done_is_still_persisted_without_a_ledger(
        client, fresh_db, monkeypatch):
    """The `finally` persistence is what keeps a disconnected client's turn; a
    stream that dies before `done` has no ledger and no usage, and the turn is
    stored honestly as such rather than dropped."""
    async def dying(history, ctx=None, *, request_id=None):
        yield events.text("partial answer")
        raise RuntimeError("stream died before done")
    monkeypatch.setattr(brain, "stream_reply", dying)

    broken = TestClient(main.app, raise_server_exceptions=False)
    try:
        res = broken.post("/ask", json={"message": "q"})
        cid = res.headers["X-Conversation-Id"]
    except Exception:  # noqa: BLE001 — the transport may drop a stream cut mid-body
        cid = fresh_db.list_all()[0]["id"]

    msgs = fresh_db.messages(cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "partial answer"
    assert msgs[1]["ledger"] == [] and msgs[1]["usage"] == {}
    # and /ops/turns does not list it: there is no usage to account for
    assert client.get("/ops/turns").json()["returned"] == 0


def test_readers_fail_open_on_a_database_that_never_ran_init_db(tmp_path, monkeypatch):
    """``_connect`` alone (no ``init_db``) on a legacy file leaves the columns
    absent; the carry readers report nothing to rebuild rather than raising."""
    path = tmp_path / "legacy2.sqlite3"
    legacy = sqlite3.connect(str(path))
    legacy.executescript("""
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, design_context TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            role TEXT NOT NULL, content TEXT, tool_calls TEXT, reasoning TEXT,
            tokens INTEGER DEFAULT 0, created_at REAL NOT NULL);
        INSERT INTO conversations VALUES ('old1', 'old', 1.0, 2.0, '{}');
        INSERT INTO messages(conversation_id, role, content, tokens, created_at)
            VALUES ('old1', 'assistant', 'a', '{"prompt": 1, "completion": 2}', 2.0);
    """)
    legacy.commit()
    legacy.close()
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(path))
    from app import conversations as cv
    importlib.reload(cv)
    cv._conn = None
    try:
        assert cv.get_carry("old1") == {}
        assert cv.conversation_refs("old1") == {}
        m = cv.messages("old1")[0]                 # SELECT * — the keys are simply absent
        assert m["usage"] == {} and m["ledger"] == []
        assert m["tokens"] == {"prompt": 1, "completion": 2}
    finally:
        if cv._conn is not None:
            cv._conn.close()
        cv._conn = None


# ── the turn record degrades; it never takes the turn with it ───────────────────
#
# A2's reviewer: ``_migrate_turn_record_columns`` swallowed every exception while
# ``append`` had started naming ``usage_json``/``total_tokens``/``ledger_json`` in
# its INSERT unconditionally. Skip the migration — a locked file, a read-only
# mount, a database that never ran ``init_db`` — and the next INSERT raises
# ``no such column`` and ``POST /ask`` 500s. The telemetry about a turn is worth
# less than the turn.

_LEGACY_SCHEMA = """
    CREATE TABLE conversations (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
        updated_at REAL NOT NULL, design_context TEXT);
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL, content TEXT, tool_calls TEXT, reasoning TEXT,
        tokens INTEGER DEFAULT 0, created_at REAL NOT NULL);
    INSERT INTO conversations VALUES ('old1', 'old', 1.0, 2.0, '{}');
"""


@pytest.fixture()
def legacy_store(tmp_path, monkeypatch):
    """A pre-turn-record database, connected but NOT migrated: ``_connect``'s
    ``CREATE TABLE IF NOT EXISTS`` leaves the old columns exactly as they were."""
    path = tmp_path / "legacy3.sqlite3"
    raw = sqlite3.connect(str(path))
    raw.executescript(_LEGACY_SCHEMA)
    raw.commit()
    raw.close()
    from app import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(path))
    from app import conversations as cv
    importlib.reload(cv)              # fresh module state: the "log once" flags too
    cv._conn = None
    cv._connect()
    yield cv
    if cv._conn is not None:
        cv._conn.close()
    cv._conn = None


def test_a_turn_is_stored_without_its_record_rather_than_lost(legacy_store, caplog):
    cv = legacy_store
    assert "usage_json" not in {r[1] for r in cv._connect().execute("PRAGMA table_info(messages)")}

    with caplog.at_level("ERROR"):
        mid = cv.append("old1", "assistant", "15.2 [c1]",
                        tokens={"prompt": 1, "completion": 2, "citation_value_mismatches": 1},
                        ledger=[{"ref_id": "c1", "value": 15.2}])
        cv.append("old1", "user", "q")            # and again: the probe is not re-logged

    assert mid > 0
    row = cv._connect().execute(
        "SELECT role, content, tokens FROM messages WHERE id = ?", (mid,)).fetchone()
    assert row["role"] == "assistant" and row["content"] == "15.2 [c1]"
    assert json.loads(row["tokens"])["citation_value_mismatches"] == 1   # legacy column intact
    msgs = cv.messages("old1")
    assert [m["role"] for m in msgs] == ["assistant", "user"]
    assert msgs[0]["usage"] == {} and msgs[0]["ledger"] == []            # honestly empty
    assert cv.conversation_refs("old1") == {}

    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1                                             # once per process
    said = errors[0].getMessage()
    assert "usage_json" in said and "ledger_json" in said and "init_db" in said


def test_a_migration_that_cannot_add_a_column_says_so_at_error(legacy_store, caplog, monkeypatch):
    """The failure used to be a WARNING with no consequence. It is the reason the
    next INSERT would have raised, so it is an ERROR and it names the cause."""
    cv = legacy_store

    class BlockedAlter:
        """The real connection, except that ALTER TABLE cannot get the lock."""
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            if sql.lstrip().upper().startswith("ALTER"):
                raise sqlite3.OperationalError("database is locked")
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(cv, "_connect", lambda conn=cv._conn: BlockedAlter(conn))
    with caplog.at_level("ERROR"):
        cv._migrate_turn_record_columns()                     # must not raise

    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    said = errors[0].getMessage()
    assert "OperationalError" in said and "database is locked" in said
    assert "migration FAILED" in said
    # and the turn that arrives next is still stored
    assert cv._message_cols is None                            # forced to re-probe
    assert cv.append("old1", "assistant", "a", tokens={"prompt": 1}) > 0
    assert cv.messages("old1")[0]["content"] == "a"


def test_the_columns_are_probed_once_and_re_probed_on_a_new_connection(store):
    """The probe is per connection, because repointing ``settings.DB_PATH`` (which
    every test in this file does) is the only way the table under us can change."""
    assert store._message_cols is None
    store.append(store.create("T")["id"], "user", "q")
    # `header_json` joined the probe in Wave 0: the record of WHICH model, effort
    # and tool set produced a turn, written at append time beside the other two.
    assert store._message_cols == ("usage_json", "total_tokens", "ledger_json",
                                   "header_json", "publication_json")
    store._conn.close()
    store._conn = None
    store._connect()
    assert store._message_cols is None


def test_set_carry_fails_open_on_a_database_that_cannot_hold_it(legacy_store, caplog):
    """No ``carry_json`` column: the carry is not persisted, the turn is not lost."""
    cv = legacy_store
    with caplog.at_level("WARNING"):
        assert cv.set_carry("old1", {"pending": None, "dead_ends": []}) is False
    assert cv.get_carry("old1") == {}
    assert any("carry not persisted" in r.getMessage() for r in caplog.records)
