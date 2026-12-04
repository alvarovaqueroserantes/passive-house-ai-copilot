"""``turn_events`` retention — the sweep that keeps the durable turn log bounded.

Wave 0 added the table and six writers and nothing that ever deletes a row. These
tests are about the four properties that make a sweep on a load-bearing path safe,
in the order they matter:

  * it deletes what the policy says and NOTHING ELSE — a turn inside the horizon,
    a turn straddling it, and another owner's thread all survive;
  * it deletes WHOLE TURNS. A half-logged turn reads exactly like a turn that
    crashed mid-round, which is the one fact this log exists to record, so a
    partial delete would corrupt the instrument rather than trim it;
  * it is idempotent, because it runs on every ``turn/end`` and once an hour and
    the second call must be a measurement of nothing rather than a second bite;
  * it CANNOT COST A TURN. ``prune_turn_events`` swallows its own failures and
    ``_prune_after_turn`` swallows the ones it cannot, so a broken database costs
    a sweep and never an answer — the same ruling ``append_turn_event`` already
    carries, tested here from the outside.

And the isolation property, asserted rather than assumed: this module writes
turns, prunes them, and breaks the store on purpose, so if ``conftest``'s
``_isolate_state`` ever stopped applying it would be doing all of that to the live
database.
"""
import os
import time

import pytest


@pytest.fixture()
def store(monkeypatch):
    """The conversation store on this test's isolated database, retention reset.

    ``_last_global_prune`` is module state that outlives a connection, so without
    the reset the first test in a session to trigger a global sweep would suppress
    it for every later one — and the tests after it would be measuring an hour's
    rate limit rather than the policy. Through ``monkeypatch`` so the restore is
    symmetric for whatever runs next.
    """
    from app import conversations as cv
    from app.settings import settings

    assert cv.PRODUCTION_DB_PATH != os.path.realpath(settings.DB_PATH), (
        "the isolation fixture is not applying — this test was about to prune the "
        f"production database at {settings.DB_PATH}")
    cv.init_db()
    monkeypatch.setattr(cv, "_last_global_prune", float("-inf"), raising=False)
    return cv


def _turn(store, cid, turn_id, *, t0, rows=4, end=False):
    """One turn's worth of events, the shape the agent loop writes.

    ``end=False`` by default and that is load-bearing for setup: a ``turn/end`` row
    is what fires the write-path sweep, so a test that wants to prune explicitly
    must be able to build a table without pruning it on the way.
    """
    for i in range(rows):
        store.append_turn_event(conversation_id=cid, turn_id=turn_id, seq=i,
                                type="tool/call", t_start=t0 + i, name=f"tool_{i}")
    if end:
        store.append_turn_event(conversation_id=cid, turn_id=turn_id, seq=rows,
                                type="turn/end", t_start=t0, t_end=t0 + rows, ok=True)


def _turn_ids(store, cid, owner="a@example.com"):
    return {e["turn_id"] for e in store.turn_events_for(cid, owner=owner)}


def _rows(store, cid, owner="a@example.com"):
    return len(store.turn_events_for(cid, owner=owner))


DAY = 86400.0


# ── rule B: the per-conversation turn cap ───────────────────────────────────────

def test_turns_beyond_the_count_cap_go_and_the_recent_ones_stay(store):
    """The case ON DELETE CASCADE cannot see: a conversation nobody deletes."""
    c = store.create("T", owner="a@example.com")
    for i in range(6):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                  max_turns=2)

    assert (rep["turns"], rep["by_count"], rep["by_age"]) == (4, 4, 0)
    assert rep["rows"] == 16                      # 4 rows each, whole turns
    assert "error" not in rep
    assert _turn_ids(store, c["id"]) == {"t4", "t5"}


def test_the_cap_counts_turns_and_not_rows(store):
    """A big turn and a small one are one turn each.

    The unit is deliberate: a turn writes between 4 and 48 rows in production, so a
    row-based cap would delete part of one — see the module docstring.
    """
    c = store.create("T", owner="a@example.com")
    _turn(store, c["id"], "small", t0=1000.0, rows=2)
    _turn(store, c["id"], "huge", t0=2000.0, rows=40)
    _turn(store, c["id"], "newest", t0=3000.0, rows=3)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                  max_turns=1)

    assert rep["turns"] == 2 and rep["rows"] == 42
    assert _turn_ids(store, c["id"]) == {"newest"}


def test_recency_is_when_the_turn_started_not_how_its_id_sorts(store):
    """``turn_id`` is a uuid4 hex. Lexicographic order is not chronological."""
    c = store.create("T", owner="a@example.com")
    _turn(store, c["id"], "zzz_oldest", t0=1000.0)
    _turn(store, c["id"], "aaa_newest", t0=9000.0)

    store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0, max_turns=1)

    assert _turn_ids(store, c["id"]) == {"aaa_newest"}


def test_a_scoped_sweep_leaves_every_other_conversation_alone(store):
    a = store.create("A", owner="a@example.com")
    b = store.create("B", owner="a@example.com")
    for i in range(4):
        _turn(store, a["id"], f"a{i}", t0=1000.0 + i * 100)
        _turn(store, b["id"], f"b{i}", t0=1000.0 + i * 100)

    store.prune_turn_events(conversation_id=a["id"], max_age_days=0.0, max_turns=1)

    assert _turn_ids(store, a["id"]) == {"a3"}
    assert _turn_ids(store, b["id"]) == {"b0", "b1", "b2", "b3"}


def test_the_global_sweep_reaches_every_conversation_over_the_cap(store):
    a = store.create("A", owner="a@example.com")
    b = store.create("B", owner="a@example.com")
    for i in range(3):
        _turn(store, a["id"], f"a{i}", t0=1000.0 + i * 100)
        _turn(store, b["id"], f"b{i}", t0=1000.0 + i * 100)

    rep = store.prune_turn_events(max_age_days=0.0, max_turns=1)

    assert rep["conversations"] == 2
    assert rep["turns"] == 4
    assert _turn_ids(store, a["id"]) == {"a2"}
    assert _turn_ids(store, b["id"]) == {"b2"}


# ── rule A: the age horizon ─────────────────────────────────────────────────────

def test_turns_past_the_horizon_go_and_recent_ones_stay(store):
    now = time.time()
    c = store.create("T", owner="a@example.com")
    _turn(store, c["id"], "ancient", t0=now - 400 * DAY)
    _turn(store, c["id"], "old", t0=now - 100 * DAY)
    _turn(store, c["id"], "recent", t0=now - 2 * DAY)

    rep = store.prune_turn_events(max_age_days=90.0, max_turns=0)

    assert (rep["turns"], rep["by_age"], rep["by_count"]) == (2, 2, 0)
    assert _turn_ids(store, c["id"]) == {"recent"}


def test_a_turn_straddling_the_horizon_survives_whole(store):
    """A row being old does not make its TURN old.

    A turn that starts just before the horizon and runs its full 600 s deadline has
    rows on both sides of it. Deleting the early ones would leave a turn whose log
    begins mid-round — the exact corruption the whole-turn rule exists to prevent.
    So the turn is judged by its LAST event and survives entirely until that is
    past too.
    """
    now = time.time()
    horizon = now - 90 * DAY
    c = store.create("T", owner="a@example.com")
    store.append_turn_event(conversation_id=c["id"], turn_id="straddle", seq=0,
                            type="turn/start", t_start=horizon - 300.0)
    store.append_turn_event(conversation_id=c["id"], turn_id="straddle", seq=1,
                            type="tool/result", t_start=horizon - 300.0,
                            t_end=horizon + 300.0, ok=True)

    rep = store.prune_turn_events(max_age_days=90.0, max_turns=0)

    assert rep["turns"] == 0
    assert _rows(store, c["id"]) == 2

    # And once the whole turn is past the horizon it goes, both rows together.
    rep2 = store.prune_turn_events(max_age_days=0.5, max_turns=0)
    assert (rep2["turns"], rep2["rows"]) == (1, 2)
    assert _rows(store, c["id"]) == 0


def test_the_scoped_age_path_agrees_with_the_global_one(store):
    """Two code paths, one ruling — the write path must not judge age differently."""
    now = time.time()
    horizon = now - 90 * DAY
    c = store.create("T", owner="a@example.com")
    store.append_turn_event(conversation_id=c["id"], turn_id="straddle", seq=0,
                            type="turn/start", t_start=horizon - 300.0)
    store.append_turn_event(conversation_id=c["id"], turn_id="straddle", seq=1,
                            type="tool/result", t_start=horizon - 300.0,
                            t_end=horizon + 300.0, ok=True)
    _turn(store, c["id"], "ancient", t0=now - 400 * DAY)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=90.0,
                                  max_turns=0)

    assert (rep["turns"], rep["by_age"]) == (1, 1)
    assert _turn_ids(store, c["id"]) == {"straddle"}


def test_the_scoped_age_sweep_looks_at_the_oldest_turns_not_the_newest(store):
    """A long thread must not hide its own old turns behind its budget.

    The scoped sweep can only examine ``budget`` turns per call. It used to take
    them NEWEST first and then filter for "old" — on any conversation longer than
    the budget that examines exactly the turns which cannot qualify, so it deletes
    nothing, forever, and reports success while doing it. Ten turns, a budget of
    two: the two it looks at must be the two oldest.
    """
    now = time.time()
    c = store.create("T", owner="a@example.com")
    for i in range(10):
        _turn(store, c["id"], f"t{i}", t0=now - (200 - i) * DAY)   # t0 oldest

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=90.0,
                                  max_turns=0, budget=2)

    assert (rep["turns"], rep["capped"]) == (2, True)
    assert "t0" not in _turn_ids(store, c["id"])
    assert "t1" not in _turn_ids(store, c["id"])
    assert len(_turn_ids(store, c["id"])) == 8


# ── whole turns, always ─────────────────────────────────────────────────────────

def test_a_pruned_turn_loses_every_row_never_some(store):
    c = store.create("T", owner="a@example.com")
    _turn(store, c["id"], "doomed", t0=1000.0, rows=25)
    _turn(store, c["id"], "kept", t0=5000.0, rows=25)

    store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0, max_turns=1)

    left = store.turn_events_for(c["id"], owner="a@example.com")
    assert {e["turn_id"] for e in left} == {"kept"}
    assert len(left) == 25
    assert [e["seq"] for e in left] == list(range(25))     # contiguous, not a stub


# ── idempotence and the budget ──────────────────────────────────────────────────

def test_pruning_is_idempotent(store):
    c = store.create("T", owner="a@example.com")
    for i in range(5):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    first = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                    max_turns=2)
    survivors = _turn_ids(store, c["id"])
    second = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                     max_turns=2)
    third = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                    max_turns=2)

    assert first["turns"] == 3
    assert (second["turns"], second["rows"]) == (0, 0)
    assert (third["turns"], third["rows"]) == (0, 0)
    assert _turn_ids(store, c["id"]) == survivors == {"t3", "t4"}


def test_a_sweep_is_bounded_by_its_budget_and_says_so(store):
    """``capped`` is the only signal that says "call me again"."""
    c = store.create("T", owner="a@example.com")
    for i in range(7):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    first = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                    max_turns=1, budget=2)
    assert (first["turns"], first["capped"]) == (2, True)

    second = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                     max_turns=1, budget=2)
    assert (second["turns"], second["capped"]) == (2, True)

    third = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                    max_turns=1, budget=99)
    assert (third["turns"], third["capped"]) == (2, False)
    assert _turn_ids(store, c["id"]) == {"t6"}


def test_the_age_sweep_reports_capped_when_it_fills_its_budget(store):
    now = time.time()
    c = store.create("T", owner="a@example.com")
    for i in range(5):
        _turn(store, c["id"], f"t{i}", t0=now - (300 + i) * DAY)

    rep = store.prune_turn_events(max_age_days=90.0, max_turns=0, budget=2)

    assert (rep["turns"], rep["by_age"], rep["capped"]) == (2, 2, True)
    assert _rows(store, c["id"]) == 12                      # 3 turns x 4 rows left


# ── the rules can be switched off, and off means off ────────────────────────────

def test_both_rules_off_deletes_nothing(store):
    now = time.time()
    c = store.create("T", owner="a@example.com")
    _turn(store, c["id"], "ancient", t0=now - 900 * DAY)
    for i in range(5):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                  max_turns=0)

    assert (rep["turns"], rep["rows"]) == (0, 0)
    assert _rows(store, c["id"]) == 24


def test_a_zero_budget_deletes_nothing(store):
    c = store.create("T", owner="a@example.com")
    for i in range(4):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                  max_turns=1, budget=0)

    assert rep["turns"] == 0
    assert _rows(store, c["id"]) == 16


# ── it may not cost a turn ──────────────────────────────────────────────────────

def _boom(*a, **k):
    raise RuntimeError("the database is on fire")


# NEVER call ``monkeypatch.undo()`` in this module. ``monkeypatch`` is
# function-scoped and the SAME instance is handed to ``conftest``'s autouse
# ``_isolate_state``, so ``undo()`` restores ``settings.DB_PATH`` to the
# PRODUCTION file mid-test. Measured while writing these tests: two of them then
# tripped ``guard_production_db`` — which is the tripwire working exactly as it
# was designed to, and the reason it exists. To put one attribute back, patch it
# back with another ``setattr``.


def test_a_prune_failure_does_not_raise_into_the_caller(store, monkeypatch):
    monkeypatch.setattr(store, "_connect", _boom)

    rep = store.prune_turn_events()          # must not raise

    assert rep["turns"] == 0 and rep["rows"] == 0
    assert rep["error"].startswith("RuntimeError")


def test_a_failing_delete_rolls_back_and_leaves_the_store_usable(store, monkeypatch):
    """The shared connection is the one ``append`` writes a TURN through."""
    c = store.create("T", owner="a@example.com")
    for i in range(4):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)
    real_delete = store._delete_turns
    monkeypatch.setattr(store, "_delete_turns", _boom)

    rep = store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0,
                                  max_turns=1)

    assert rep["error"].startswith("RuntimeError")
    assert _rows(store, c["id"]) == 16                     # nothing half-deleted
    monkeypatch.setattr(store, "_delete_turns", real_delete)
    # The connection is not stuck in a transaction: a real turn still lands.
    assert store.append(c["id"], "assistant", "still working") is not None
    assert store.append_turn_event(conversation_id=c["id"], turn_id="t9", seq=0,
                                   type="tool/call", t_start=9000.0) != ""


def test_a_database_without_the_table_is_not_an_error(store):
    """A database that never ran ``init_db`` has no events and no complaint.

    The same tolerance ``turn_events_for`` carries. "Missing" is not "broken", and
    reporting it as an error would put a warning in the log of every process that
    never wrote a turn.
    """
    with store._lock:
        store._connect().execute("DROP TABLE turn_events")

    rep = store.prune_turn_events()

    assert rep["turns"] == 0
    assert "error" not in rep


def test_the_event_id_survives_a_retention_failure(store, monkeypatch):
    """The row was written. Retention blowing up afterwards may not unsay that."""
    c = store.create("T", owner="a@example.com")
    monkeypatch.setattr(store, "prune_turn_events", _boom)

    ev = store.append_turn_event(conversation_id=c["id"], turn_id="t1", seq=0,
                                 type="turn/end", t_start=1000.0, t_end=1005.0,
                                 ok=True)

    assert ev != ""
    assert _rows(store, c["id"]) == 1        # the read path was never patched


def test_prune_after_turn_never_raises(store, monkeypatch):
    """The second of the three guards, exercised directly.

    ``prune_turn_events`` already swallows its own failures; what this covers is
    the failure it cannot — the function being absent or its signature having
    drifted, which is real in a wave where two agents write the two halves of one
    contract.
    """
    monkeypatch.setattr(store, "prune_turn_events", _boom)
    store._prune_after_turn("whatever")      # must not raise


# ── the write-path hook ─────────────────────────────────────────────────────────

def test_a_turn_end_prunes_the_conversation_that_just_grew(store, monkeypatch):
    """Also the deadlock test, and the reason it is worth naming.

    ``_lock`` is a plain ``threading.Lock`` and ``prune_turn_events`` takes it, so
    the hook has to fire after ``append_turn_event`` has released it. If it ever
    moves inside, this test does not fail — it HANGS, and a hang in a suite reads
    as an infrastructure problem rather than as this line.
    """
    monkeypatch.setattr(store, "TURN_EVENTS_MAX_TURNS", 2)
    monkeypatch.setattr(store, "TURN_EVENTS_MAX_AGE_DAYS", 0.0)
    c = store.create("T", owner="a@example.com")

    for i in range(4):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100, end=True)

    assert _turn_ids(store, c["id"]) == {"t2", "t3"}


def test_only_a_turn_end_triggers_the_sweep(store, monkeypatch):
    """Every other boundary is inside a turn the loop is still running."""
    seen = []
    monkeypatch.setattr(store, "_prune_after_turn", lambda cid: seen.append(cid))
    c = store.create("T", owner="a@example.com")

    for kind in ("turn/start", "round/start", "tool/call", "tool/result"):
        store.append_turn_event(conversation_id=c["id"], turn_id="t1", seq=0,
                                type=kind, t_start=1000.0)
    assert seen == []

    store.append_turn_event(conversation_id=c["id"], turn_id="t1", seq=9,
                            type="turn/end", t_start=1000.0, t_end=1002.0)
    assert seen == [c["id"]]


def test_the_hook_does_not_fire_when_the_log_is_switched_off(store, monkeypatch):
    """``PLATFORM_TURN_EVENTS=0`` writes nothing, so there is nothing to sweep.

    Named as a real gap rather than a feature: rows written while the flag was ON
    are then never pruned by the write path. The startup caller in this module's
    handoff note is what closes it.
    """
    from app.settings import settings
    seen = []
    monkeypatch.setattr(store, "_prune_after_turn", lambda cid: seen.append(cid))
    monkeypatch.setattr(settings, "TURN_EVENTS", False)
    c = store.create("T", owner="a@example.com")

    assert store.append_turn_event(conversation_id=c["id"], turn_id="t1", seq=0,
                                   type="turn/end", t_start=1000.0) == ""
    assert seen == []


def test_the_global_sweep_is_rate_limited_per_process(store, monkeypatch):
    """The age rule reads across the table, so it runs hourly and not per turn.

    The per-conversation rule is not gated by this — measured at 0.363 ms at the
    default cap, it is cheap enough to run on every turn end and that is what keeps
    the cap tight.
    """
    globals_seen = []
    scoped_seen = []
    real = store.prune_turn_events

    def spy(**kw):
        (scoped_seen if kw.get("conversation_id") else globals_seen).append(kw)
        return real(**kw)

    monkeypatch.setattr(store, "prune_turn_events", spy)
    monkeypatch.setattr(store, "TURN_EVENTS_PRUNE_EVERY_S", 3600.0)
    c = store.create("T", owner="a@example.com")

    for i in range(3):
        store.append_turn_event(conversation_id=c["id"], turn_id=f"t{i}", seq=0,
                                type="turn/end", t_start=1000.0 + i)

    assert len(scoped_seen) == 3          # every turn end
    assert len(globals_seen) == 1         # the first one only, then the hour gate


def test_the_hourly_gate_is_stamped_before_the_sweep_not_after(store, monkeypatch):
    """A failing sweep must not become a sweep retried on every turn end."""
    calls = []

    def angry(**kw):
        calls.append(kw)
        if not kw.get("conversation_id"):
            raise RuntimeError("global sweep is broken")
        return {"turns": 0}

    monkeypatch.setattr(store, "prune_turn_events", angry)
    monkeypatch.setattr(store, "TURN_EVENTS_PRUNE_EVERY_S", 3600.0)
    c = store.create("T", owner="a@example.com")

    for i in range(4):
        store.append_turn_event(conversation_id=c["id"], turn_id=f"t{i}", seq=0,
                                type="turn/end", t_start=1000.0 + i)

    assert len([k for k in calls if not k.get("conversation_id")]) == 1


# ── configuration reads that cannot take the service down ───────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("", 90.0),          # `NAME=` in a .env: the key IS present, with value ""
    ("   ", 90.0),
    ("not-a-number", 90.0),
    ("30", 30.0),
    ("0", 0.0),          # a real value that means "rule off", not a fallback
    ("-1", -1.0),
])
def test_a_blank_or_broken_env_number_falls_back_instead_of_raising(
        store, monkeypatch, raw, expected):
    """``float("")`` at import time would take ``app.main`` down at boot."""
    monkeypatch.setenv("PLATFORM_TURN_EVENTS_MAX_AGE_DAYS", raw)
    assert store._env_num("PLATFORM_TURN_EVENTS_MAX_AGE_DAYS", 90.0) == expected


def test_an_absent_env_number_is_the_default(store, monkeypatch):
    monkeypatch.delenv("PLATFORM_TURN_EVENTS_MAX_AGE_DAYS", raising=False)
    assert store._env_num("PLATFORM_TURN_EVENTS_MAX_AGE_DAYS", 90.0) == 90.0


def test_the_shipped_defaults_are_the_documented_ones(store):
    """The numbers the retention comment block is written against."""
    assert store.TURN_EVENTS_MAX_AGE_DAYS == 90.0
    assert store.TURN_EVENTS_MAX_TURNS == 100
    assert store.TURN_EVENTS_PRUNE_MAX_TURNS == 500
    assert store.TURN_EVENTS_PRUNE_EVERY_S == 3600.0


def test_the_age_index_exists(store):
    """Without it the sweep's opening question is a full table scan on the loop
    thread — measured at 33.41 ms against 0.0026 ms, on 150,000 rows."""
    with store._lock:
        names = {r[0] for r in store._connect().execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "  AND tbl_name='turn_events'")}
    assert "idx_turn_events_age" in names
    assert "idx_turn_events_conv" in names


# ── what the sweep must not change ──────────────────────────────────────────────

def test_pruning_does_not_touch_the_messages_it_belongs_to(store):
    """The shape goes; the turn's RESULT and the conversation do not."""
    c = store.create("T", owner="a@example.com")
    store.append(c["id"], "user", "how much heating?")
    store.append(c["id"], "assistant", "80.99 kWh/(m2a)")
    for i in range(4):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    store.prune_turn_events(conversation_id=c["id"], max_age_days=0.0, max_turns=1)

    assert len(store.messages(c["id"])) == 2
    assert store.get(c["id"], owner="a@example.com") is not None


def test_owner_scoping_survives_a_sweep(store):
    """Another owner's thread is not reachable, before or after pruning."""
    a = store.create("A", owner="a@example.com")
    b = store.create("B", owner="b@example.com")
    for i in range(4):
        _turn(store, a["id"], f"a{i}", t0=1000.0 + i * 100)
        _turn(store, b["id"], f"b{i}", t0=1000.0 + i * 100)

    store.prune_turn_events(max_age_days=0.0, max_turns=1)

    assert _turn_ids(store, a["id"], owner="a@example.com") == {"a3"}
    assert store.turn_events_for(a["id"], owner="b@example.com") == []
    assert _turn_ids(store, b["id"], owner="b@example.com") == {"b3"}
    assert store.turn_events_for(b["id"], owner="a@example.com") == []


def test_cascade_still_carries_the_deleted_conversation(store):
    """Retention covers the thread that never goes. The FK covers the one that does."""
    c = store.create("T", owner="a@example.com")
    for i in range(3):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100)

    store.delete(c["id"], owner="a@example.com")

    assert store.turn_events_for(c["id"], owner=None) == []


# ── isolation, asserted rather than assumed ─────────────────────────────────────

def test_the_isolation_property_still_holds(store):
    """This module prunes. If ``_isolate_state`` stopped applying it would prune
    the live database, and the first sign would be missing production rows.

    Two independent defences, both checked: the fixture has repointed
    ``settings.DB_PATH`` away from the production file, and the store itself
    refuses the production path while a test signal is set.
    """
    from app.settings import settings

    resolved = os.path.realpath(settings.DB_PATH)
    assert resolved != store.PRODUCTION_DB_PATH
    assert os.environ.get("PLATFORM_TESTING") or os.environ.get("PYTEST_CURRENT_TEST")

    with pytest.raises(RuntimeError, match="REFUSING to open the production"):
        store.guard_production_db(store.PRODUCTION_DB_PATH)


def test_the_production_database_is_not_the_one_being_pruned(store):
    """A prune runs, and the production file is untouched — checked by its bytes.

    Belt to the braces above: the guard proves the store WOULD refuse, this proves
    the sweep that just ran did not reach it.
    """
    prod = store.PRODUCTION_DB_PATH
    before = os.path.getsize(prod) if os.path.exists(prod) else None

    c = store.create("T", owner="a@example.com")
    for i in range(4):
        _turn(store, c["id"], f"t{i}", t0=1000.0 + i * 100, end=True)
    store.prune_turn_events(max_age_days=0.0, max_turns=1)

    after = os.path.getsize(prod) if os.path.exists(prod) else None
    assert after == before
