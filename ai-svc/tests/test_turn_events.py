"""``turn_events`` — the durable shape of a turn, and the rules it must not break.

The table is an INSTRUMENT bolted to the load-bearing answer path, so the tests that
matter most here are not the round-trip ones. They are:

  * a failed write returns and does not raise, because an instrument that can cost a
    turn is worse than no instrument;
  * a row is owner-scoped by INNER JOIN, and an ownerless row is unreachable rather
    than everyone's — the ruling ``GET /ops/turns`` already carries, after the
    2026-08-24 audit found the platform-wide view handed every conversation id to
    anyone who could reach the port;
  * the flag actually switches it off.
"""
import json
import os

import pytest


@pytest.fixture()
def store():
    """The conversation store, pointed at this test's isolated database.

    No DB_PATH juggling here on purpose: the rootdir ``conftest.py``'s autouse
    ``_isolate_state`` has already repointed ``settings.DB_PATH`` into ``tmp_path``
    and nulled the cached connection. The assertion below is the belt to that pair
    of braces — if isolation ever silently stops applying, this fails loudly instead
    of writing ``turn_events`` rows into the live database.
    """
    from app import conversations as cv
    from app.settings import settings

    assert cv.PRODUCTION_DB_PATH != os.path.realpath(settings.DB_PATH), (
        "the isolation fixture is not applying — this test was about to write into "
        f"the production database at {settings.DB_PATH}")
    cv.init_db()
    return cv


def _event(store, cid, turn, seq, **kw):
    kw.setdefault("type", "tool/call")
    kw.setdefault("t_start", 1000.0 + seq)
    return store.append_turn_event(conversation_id=cid, turn_id=turn, seq=seq, **kw)


# ── round trip ──────────────────────────────────────────────────────────────────

def test_rows_round_trip_with_contiguous_seq(store):
    c = store.create("T", owner="a@example.com")
    for i in range(5):
        assert _event(store, c["id"], "turn-1", i, name=f"tool_{i}") != ""

    evs = store.turn_events_for(c["id"], owner="a@example.com")
    assert [e["seq"] for e in evs] == [0, 1, 2, 3, 4]
    assert [e["name"] for e in evs] == [f"tool_{i}" for i in range(5)]
    assert {e["turn_id"] for e in evs} == {"turn-1"}


def test_every_column_survives_the_round_trip(store):
    c = store.create("T", owner="a@example.com")
    store.append_turn_event(
        conversation_id=c["id"], turn_id="t1", seq=0, type="tool/result",
        t_start=10.0, t_end=12.5, round=3, name="read_file", ok=True,
        code="OK", card="heating 80.99 kWh/(m2a)",
        meta={"ms": 2500, "cells": 4}, refs=["ref_1", "ref_2"])
    e = store.turn_events_for(c["id"], owner="a@example.com")[0]
    assert (e["type"], e["round"], e["name"], e["ok"]) == ("tool/result", 3, "read_file", True)
    assert (e["t_start"], e["t_end"], e["code"]) == (10.0, 12.5, "OK")
    assert e["card"] == "heating 80.99 kWh/(m2a)"
    assert e["meta"] == {"ms": 2500, "cells": 4}
    assert e["refs"] == ["ref_1", "ref_2"]
    assert e["message_id"] is None          # unbound until the turn ends


def test_ok_none_is_not_false(store):
    """A round boundary has no pass/fail. NULL and False are different facts."""
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0, type="round/start", ok=None)
    _event(store, c["id"], "t1", 1, type="tool/result", ok=False)
    evs = store.turn_events_for(c["id"], owner="a@example.com")
    assert evs[0]["ok"] is None
    assert evs[1]["ok"] is False


def test_turns_are_ordered_by_when_they_started_not_by_turn_id(store):
    """A turn id is a uuid; uuids sort lexicographically, not chronologically."""
    c = store.create("T", owner="a@example.com")
    # "zzz" started first and "aaa" second, so turn_id order would invert them.
    _event(store, c["id"], "zzz", 0, t_start=100.0)
    _event(store, c["id"], "zzz", 1, t_start=101.0)
    _event(store, c["id"], "aaa", 0, t_start=200.0)
    evs = store.turn_events_for(c["id"], owner="a@example.com")
    assert [(e["turn_id"], e["seq"]) for e in evs] == [("zzz", 0), ("zzz", 1), ("aaa", 0)]


def test_turn_id_filter_selects_one_turn(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    _event(store, c["id"], "t2", 0)
    evs = store.turn_events_for(c["id"], owner="a@example.com", turn_id="t2")
    assert [e["turn_id"] for e in evs] == ["t2"]


# ── owner scoping ───────────────────────────────────────────────────────────────

def test_owner_a_row_is_invisible_to_owner_b(store):
    a = store.create("A", owner="a@example.com")
    b = store.create("B", owner="b@example.com")
    _event(store, a["id"], "t1", 0, name="a-only")
    _event(store, b["id"], "t1", 0, name="b-only")

    assert [e["name"] for e in store.turn_events_for(a["id"], owner="a@example.com")] == ["a-only"]
    # B asking for A's conversation gets nothing — not a filtered row, not an error.
    assert store.turn_events_for(a["id"], owner="b@example.com") == []
    assert [e["name"] for e in store.turn_events_for(b["id"], owner="b@example.com")] == ["b-only"]


def test_owner_is_a_required_keyword(store):
    """Forgetting the scope is a TypeError, not a leak — the 2026-08-25 ruling."""
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    with pytest.raises(TypeError):
        store.turn_events_for(c["id"])          # noqa: F821 — the point of the test


def test_owner_is_matched_on_the_normalised_spelling(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    assert len(store.turn_events_for(c["id"], owner="  A@example.com ")) == 1


def test_explicit_none_owner_is_the_unscoped_admin_shape(store):
    a = store.create("A", owner="a@example.com")
    _event(store, a["id"], "t1", 0)
    assert len(store.turn_events_for(a["id"], owner=None)) == 1


def test_deleting_the_conversation_makes_its_events_unreachable(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    assert store.delete(c["id"]) is True
    assert store.turn_events_for(c["id"], owner="a@example.com") == []
    conn = store._connect()
    left = conn.execute("SELECT COUNT(*) FROM turn_events WHERE conversation_id = ?",
                        (c["id"],)).fetchone()[0]
    assert left == 0, "ON DELETE CASCADE did not fire"


def test_an_ownerless_row_reads_as_nobodys_not_as_yours(store):
    """The second lock: the INNER JOIN, tested with CASCADE deliberately disabled.

    ``PRAGMA foreign_keys`` is per-connection, so a delete performed on a connection
    that never set it leaves orphans behind. A LEFT JOIN would then hand those rows
    to whichever owner asked. This forces exactly that state.
    """
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    conn = store._connect()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("DELETE FROM conversations WHERE id = ?", (c["id"],))
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys=ON")

    orphans = conn.execute("SELECT COUNT(*) FROM turn_events WHERE conversation_id = ?",
                           (c["id"],)).fetchone()[0]
    assert orphans == 1, "the orphan this test is about was not created"
    assert store.turn_events_for(c["id"], owner="a@example.com") == []
    assert store.turn_events_for(c["id"], owner=None) == []


# ── the 64 KiB ceiling ──────────────────────────────────────────────────────────

def test_meta_over_the_cap_is_stored_truncated_and_marked(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0,
           meta={"tool": "sweep_changes", "ms": 55000, "card": "x" * 70000})

    conn = store._connect()
    raw = conn.execute("SELECT meta_json FROM turn_events").fetchone()[0]
    assert len(raw.encode("utf-8")) <= store.TURN_EVENT_META_CAP
    stored = json.loads(raw)
    assert stored["truncated"] is True
    assert stored["dropped"] == ["card"]        # the payload went, largest first
    assert stored["tool"] == "sweep_changes"    # the scalars a human reads stayed
    assert stored["ms"] == 55000
    assert store.turn_events_for(c["id"], owner="a@example.com")[0]["meta"]["truncated"] is True


def test_meta_just_under_the_cap_is_stored_whole(store):
    c = store.create("T", owner="a@example.com")
    payload = "y" * (store.TURN_EVENT_META_CAP - 100)
    _event(store, c["id"], "t1", 0, meta={"card": payload})
    e = store.turn_events_for(c["id"], owner="a@example.com")[0]
    assert e["meta"] == {"card": payload}
    assert "truncated" not in e["meta"]


def test_an_oversized_refs_list_keeps_a_prefix_and_says_how_many_it_dropped(store):
    """A quietly shortened list reads exactly like a complete one, so it isn't one."""
    c = store.create("T", owner="a@example.com")
    refs = [f"ref_{i}_" + "z" * 200 for i in range(1000)]
    _event(store, c["id"], "t1", 0, refs=refs)
    stored = store.turn_events_for(c["id"], owner="a@example.com")[0]["refs"]
    assert isinstance(stored, dict) and stored["truncated"] is True
    assert stored["kept"] == refs[:len(stored["kept"])]
    assert stored["dropped"] == 1000 - len(stored["kept"]) > 0

    conn = store._connect()
    raw = conn.execute("SELECT refs_json FROM turn_events").fetchone()[0]
    assert len(raw.encode("utf-8")) <= store.TURN_EVENT_META_CAP


def test_absent_payload_stays_null_which_is_not_an_empty_one(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    conn = store._connect()
    meta, refs = conn.execute("SELECT meta_json, refs_json FROM turn_events").fetchone()
    assert meta is None and refs is None


# ── the flag ────────────────────────────────────────────────────────────────────

def test_append_is_a_no_op_when_the_flag_is_off(store, monkeypatch):
    from app.settings import settings
    c = store.create("T", owner="a@example.com")
    monkeypatch.setattr(settings, "TURN_EVENTS", False)

    assert _event(store, c["id"], "t1", 0) == ""
    conn = store._connect()
    assert conn.execute("SELECT COUNT(*) FROM turn_events").fetchone()[0] == 0
    assert store.turn_events_for(c["id"], owner="a@example.com") == []


def test_reading_still_works_after_the_flag_goes_off(store, monkeypatch):
    """Rows written while it was on stay readable and bindable; the flag gates the
    WRITE, and a log you can no longer read is not a log you turned off."""
    from app.settings import settings
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    monkeypatch.setattr(settings, "TURN_EVENTS", False)
    assert len(store.turn_events_for(c["id"], owner="a@example.com")) == 1
    assert store.bind_turn_events_to_message(c["id"], "t1", 42) == 1


# ── a write failure costs a row, never a turn ───────────────────────────────────

def test_a_write_failure_does_not_raise_into_the_caller(store, monkeypatch):
    c = store.create("T", owner="a@example.com")

    def _boom():
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(store, "_connect", _boom)
    assert _event(store, c["id"], "t1", 0) == ""      # returned, did not raise


def test_an_event_for_a_conversation_that_does_not_exist_is_dropped_not_raised(store):
    """The real shape of the failure: a thread deleted while its turn is in flight.

    The FK refuses the INSERT. ``POST /ask`` must not learn about it.
    """
    assert _event(store, "no-such-conversation", "t1", 0) == ""
    conn = store._connect()
    assert conn.execute("SELECT COUNT(*) FROM turn_events").fetchone()[0] == 0


def test_a_failed_write_leaves_the_shared_connection_usable(store):
    """The connection ``append`` writes the TURN through is the same object.

    A rolled-back-nothing would poison the next real write, which is the failure
    this instrument is forbidden to cause.
    """
    c = store.create("T", owner="a@example.com")
    assert _event(store, "no-such-conversation", "t1", 0) == ""
    mid = store.append(c["id"], "assistant", "the answer", tokens={"prompt": 10,
                                                                   "completion": 5})
    assert mid > 0
    assert store.messages(c["id"])[0]["content"] == "the answer"


def test_an_unserialisable_meta_is_marked_not_fatal(store):
    class Opaque:
        def __repr__(self):
            raise ValueError("not even repr")

    c = store.create("T", owner="a@example.com")
    assert _event(store, c["id"], "t1", 0, meta={"x": Opaque()}) != ""
    assert store.turn_events_for(c["id"], owner="a@example.com")[0]["meta"]["truncated"] is True


# ── binding to the message the turn produced ────────────────────────────────────

def test_bind_attaches_this_turns_events_and_only_this_turns(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    _event(store, c["id"], "t1", 1)
    _event(store, c["id"], "t2", 0)
    mid = store.append(c["id"], "assistant", "answer")

    assert store.bind_turn_events_to_message(c["id"], "t1", mid) == 2
    by_turn = {(e["turn_id"], e["seq"]): e["message_id"]
               for e in store.turn_events_for(c["id"], owner="a@example.com")}
    # messages.id is an INTEGER rowid stored in a TEXT column, so it reads back as
    # its decimal spelling. Compare it as one.
    assert by_turn[("t1", 0)] == str(mid)
    assert by_turn[("t1", 1)] == str(mid)
    assert by_turn[("t2", 0)] is None


def test_binding_twice_does_not_repoint_an_already_bound_turn(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    first = store.append(c["id"], "assistant", "answer")
    second = store.append(c["id"], "assistant", "another")

    assert store.bind_turn_events_to_message(c["id"], "t1", first) == 1
    assert store.bind_turn_events_to_message(c["id"], "t1", second) == 0
    assert store.turn_events_for(c["id"], owner="a@example.com")[0]["message_id"] == str(first)


def test_bind_with_no_message_id_is_zero(store):
    c = store.create("T", owner="a@example.com")
    _event(store, c["id"], "t1", 0)
    assert store.bind_turn_events_to_message(c["id"], "t1", None) == 0


# ── messages.header_json ────────────────────────────────────────────────────────

def test_header_is_written_at_append_time_and_reads_back(store):
    """Written in the INSERT, never by a startup migration — the failure on record
    twice in this module is a column filled only by ``init_db``, which made
    ``/ops/turns`` blind to every turn since the last restart."""
    c = store.create("T", owner="a@example.com")
    store.append(c["id"], "assistant", "a", header={"tools": 12, "workbook": "EN V10.6"})
    msg = store.messages(c["id"])[0]
    assert msg["header"] == {"tools": 12, "workbook": "EN V10.6"}

    conn = store._connect()
    raw = conn.execute("SELECT header_json FROM messages WHERE id = ?",
                       (msg["id"],)).fetchone()[0]
    assert json.loads(raw)["tools"] == 12


def test_no_header_stays_null_and_reads_as_empty(store):
    c = store.create("T", owner="a@example.com")
    store.append(c["id"], "assistant", "a")
    msg = store.messages(c["id"])[0]
    assert msg["header"] == {}
    conn = store._connect()
    assert conn.execute("SELECT header_json FROM messages WHERE id = ?",
                        (msg["id"],)).fetchone()[0] is None


def test_header_column_is_added_to_a_legacy_database(store):
    """A database that predates the column meets ``ALTER TABLE``, not a 500."""
    conn = store._connect()
    conn.execute("ALTER TABLE messages DROP COLUMN header_json")
    conn.commit()
    store._message_cols = None
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    assert "header_json" not in cols

    store.init_db()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    assert "header_json" in cols


def test_a_turn_is_still_stored_when_the_header_column_is_missing(store):
    """``_message_columns`` degrades the record; it never loses the turn."""
    conn = store._connect()
    conn.execute("ALTER TABLE messages DROP COLUMN header_json")
    conn.commit()
    store._message_cols = None
    c = store.create("T", owner="a@example.com")
    mid = store.append(c["id"], "assistant", "the answer", header={"tools": 12})
    assert mid > 0
    assert store.messages(c["id"])[0]["content"] == "the answer"
    assert store.messages(c["id"])[0]["header"] == {}


# ── AG2-T7's remains ────────────────────────────────────────────────────────────

def test_the_dead_checkpoint_pair_is_gone(store):
    """``save_checkpoint``/``get_last_checkpoint`` had zero callers and a sprint
    acceptance box ("[ ] On resume, restores from last checkpoint") never ticked,
    while the startup swept the table on every boot. ``turn_events`` replaced the
    half that had a caller."""
    assert not hasattr(store, "save_checkpoint")
    assert not hasattr(store, "get_last_checkpoint")


def test_the_startup_sweeper_survives_the_table_it_swept(store):
    """``main.py`` still calls this on every startup, and ``main.py`` is not this
    unit's file. It must return 0 rather than raise a ``no such table`` that
    main.py's ``except Exception: pass`` would make invisible."""
    conn = store._connect()
    assert conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='agent_checkpoints'"
    ).fetchone()[0] == 0, "a fresh database should no longer declare the table"
    assert store.cleanup_old_checkpoints() == 0
