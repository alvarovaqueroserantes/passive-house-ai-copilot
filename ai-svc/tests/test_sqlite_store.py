"""The SQLite pragma vector, asserted — because nothing asserted it before.

Six modules in ``app`` open the same database file, and until 2026-08-29 each
carried its own hand-rolled ``sqlite3.connect`` + pragma block. The blocks had
drifted, and **the drift was invisible in both directions**: no test read a
pragma back off a live connection, so a wrong value would have passed silently,
and so would a "fix" that changed one.

The vector below was measured on 2026-08-29 by reading the pragmas off live
connections — not by reading source, which is how the drift survived. It is
recorded here so that changing any one of the fourteen numbers has to be a
deliberate edit to this file, defended on its own evidence.

Two of the six are deliberately NOT routed through ``app.sqlite_store``:
``projects`` (whose ``foreign_keys = 0`` is load-bearing — ``design_versions``
declares an ON DELETE CASCADE that has never fired against production rows) and
``telemetry`` (no cached connection at all; one per call, in five places). They
are asserted here anyway. The point of this file is the vector every store
actually runs, not the vector of the ones that happen to share a helper — a test
that only covered the routed four would stop noticing exactly the two stores
whose numbers are still open questions.
"""
from __future__ import annotations

import inspect
import sqlite3
from pathlib import Path

import pytest

from app import (conversations, memory, phpp_graph_store, phpp_projects,
                 projects, sqlite_store, web_knowledge)


# module name -> (foreign_keys, busy_timeout)
#
# The three 5000s are the Python default leaking through, not a decision:
# ``sqlite3.connect`` with no ``timeout=`` kwarg reads back ``busy_timeout``
# 5000, and ``timeout=10.0`` reads back 10000 (asserted below, so the claim in
# this comment is checked rather than believed). ``projects``,
# ``phpp_graph_store`` and ``telemetry`` are the three that omit it.
ROOT = Path(__file__).resolve().parent.parent

EXPECTED = {
    "conversations":    (1, 10000),
    "memory":           (0, 10000),
    "projects":         (0,  5000),
    "phpp_projects":    (1, 10000),
    "phpp_graph_store": (1,  5000),
    "telemetry":        (0,  5000),
    "web_knowledge":    (1, 10000),
}

_SINGLETON_STORES = {
    "conversations":    conversations,
    "memory":           memory,
    "projects":         projects,
    "phpp_projects":    phpp_projects,
    "phpp_graph_store": phpp_graph_store,
    "web_knowledge":    web_knowledge,
}


def _vector(conn: sqlite3.Connection) -> tuple[int, int]:
    return (
        conn.execute("PRAGMA foreign_keys").fetchone()[0],
        conn.execute("PRAGMA busy_timeout").fetchone()[0],
    )


@pytest.mark.parametrize("name", sorted(_SINGLETON_STORES))
def test_each_singleton_store_runs_the_pragmas_it_is_recorded_as_running(name):
    """Read the pragmas back off the live connection, not out of the source."""
    assert _vector(_SINGLETON_STORES[name]._connect()) == EXPECTED[name], name


def test_telemetry_opens_one_connection_per_call_and_configures_nothing():
    """``telemetry`` has no cached ``_conn``; it opens one per call, in five
    places, inside ``with sqlite3.connect(...)`` — which commits on exit but does
    NOT close, so the connection it opened is still readable afterwards."""
    from app import telemetry

    opened: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def _recording_connect(*a, **kw):
        conn = real_connect(*a, **kw)
        opened.append(conn)
        return conn

    # Same shape as tests/test_backup.py: ``telemetry.sqlite3`` IS the sqlite3
    # module, and pytest's monkeypatch puts ``connect`` back afterwards.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(telemetry.sqlite3, "connect", _recording_connect)
        telemetry.init_db()

    assert opened, "no sqlite3.connect was recorded — the patch missed it"
    try:
        assert _vector(opened[0]) == EXPECTED["telemetry"]
    finally:
        for conn in opened:
            conn.close()


def test_every_store_is_covered():
    """The vector is seven rows. If an EIGHTH store appears, this fails rather
    than quietly testing seven of it.

    It DISCOVERS the stores; it does not compare two literals.

    The first version of this test asserted
    ``set(EXPECTED) == set(_SINGLETON_STORES) | {"telemetry"}`` — two literals
    declared thirty lines apart in this same file. That passes forever, because
    both sides are things this file already believes. A reviewer measured it: an
    AST walk finds six ``app`` modules defining a module-level ``_connect``, this
    test performed no discovery at all (no ``pkgutil``, no ``iter_modules``, no
    ``rglob``, no ``importlib``), and an eighth store added to ``app/`` would pass
    it silently.

    That is the same shape as the defect this whole unit exists to close. S1's
    justification is that the pragma drift *was invisible in both directions*; a
    coverage test that cannot see a new store is that invisibility, re-created in
    the test that was supposed to end it.

    ``telemetry`` is expected here and is deliberately NOT routed through the
    provider — it opens a fresh connection per call and has no module-level
    ``_connect`` to find, so it is named as the one discovery cannot see, with
    the reason.
    """
    import ast

    found = set()
    for path in sorted((ROOT / "app").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for node in tree.body:                      # module level ONLY
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))                     and node.name == "_connect":
                found.add(path.stem)

    assert found, "discovery found no store at all — the walk itself is broken"
    assert found | {"telemetry"} == set(EXPECTED), (
        f"stores on disk {sorted(found | {'telemetry'})} != the measured vector "
        f"{sorted(EXPECTED)}. A new store must be added to the 7x2 table with its "
        f"pragmas READ BACK from a live connection, not guessed.")
    # …and the singleton list this file uses elsewhere must not drift from it.
    assert set(_SINGLETON_STORES) <= found


def test_the_5000s_are_the_module_default_not_a_decision(tmp_path):
    """The claim the table above rests on, measured rather than asserted."""
    omitted = sqlite3.connect(str(tmp_path / "a.db"))
    stated = sqlite3.connect(str(tmp_path / "b.db"), timeout=10.0)
    try:
        assert omitted.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert stated.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
    finally:
        omitted.close()
        stated.close()


# ── the provider itself ─────────────────────────────────────────────────────────

def test_no_parameter_carries_a_default_a_call_site_could_inherit():
    """The whole point of the provider: four invisible omissions became four
    visible arguments. A default on any of these would let the next store go back
    to inheriting a value nobody chose."""
    sig = inspect.signature(sqlite_store.connect)
    params = list(sig.parameters.values())
    assert params[0].name == "db_path"
    for p in params[1:]:
        assert p.kind is inspect.Parameter.KEYWORD_ONLY, p.name
        assert p.default is inspect.Parameter.empty, f"{p.name} has a default"
    assert [p.name for p in params[1:]] == [
        "check_same_thread", "busy_timeout_ms", "journal_mode", "foreign_keys",
    ]


def test_a_pragma_inside_a_transaction_is_silently_ignored(tmp_path):
    """The trap the provider's shape exists to avoid: no exception, no warning,
    no effect. This is why every pragma is issued immediately after connect()
    and before the caller's first statement."""
    conn = sqlite3.connect(str(tmp_path / "trap.db"))
    try:
        conn.execute("CREATE TABLE a(id INTEGER PRIMARY KEY)")
        conn.execute("BEGIN")
        conn.execute("PRAGMA foreign_keys=ON")        # accepted, and discarded
        assert conn.in_transaction
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys=ON")
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()


@pytest.mark.parametrize("foreign_keys,busy_timeout_ms", [
    (True, 10000), (False, 10000), (True, 5000), (False, 5000),
])
def test_the_provider_actually_applies_what_it_is_asked_for(tmp_path, foreign_keys,
                                                            busy_timeout_ms):
    conn = sqlite_store.connect(
        str(tmp_path / "nested" / "deeper" / "p.db"),
        check_same_thread=True,
        busy_timeout_ms=busy_timeout_ms,
        journal_mode="WAL",
        foreign_keys=foreign_keys,
    )
    try:
        assert _vector(conn) == (int(foreign_keys), busy_timeout_ms)
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.row_factory is sqlite3.Row
    finally:
        conn.close()


def test_the_provider_creates_the_parent_directory(tmp_path):
    target = tmp_path / "a" / "b" / "c" / "db.sqlite3"
    assert not target.parent.exists()
    conn = sqlite_store.connect(
        str(target), check_same_thread=False, busy_timeout_ms=5000,
        journal_mode="WAL", foreign_keys=True,
    )
    conn.close()
    assert target.parent.is_dir()


@pytest.mark.parametrize("kwargs,exc", [
    ({"busy_timeout_ms": "10000"}, TypeError),
    ({"busy_timeout_ms": True}, TypeError),      # bool is an int, and is not one here
    ({"busy_timeout_ms": -1}, ValueError),
    ({"journal_mode": "wal; DROP TABLE x"}, ValueError),
    ({"journal_mode": "NONSENSE"}, ValueError),
])
def test_the_two_interpolated_arguments_are_closed_sets(tmp_path, kwargs, exc):
    """``busy_timeout_ms`` and ``journal_mode`` go into SQL text — a pragma value
    cannot be bound as a parameter — so the accepted set is closed, not escaped."""
    base = dict(check_same_thread=False, busy_timeout_ms=5000,
                journal_mode="WAL", foreign_keys=True)
    base.update(kwargs)
    with pytest.raises(exc):
        sqlite_store.connect(str(tmp_path / "bad.db"), **base)


# ── maintenance: PRAGMA optimize (R2.12, 2026-09-07) ────────────────────────────
#
# SQLite's own guidance for an application that holds connections open: run
# `PRAGMA optimize=0x10002` when the connection opens, then plain `PRAGMA optimize`
# periodically. Every store in this package holds one for the life of the process,
# which is exactly the case the guidance is written for, and until now none of them
# ran either call — the query planner worked from whatever statistics existed when
# the tables were created, on a database that has been growing ever since.

def test_the_open_time_optimize_uses_the_mask_that_does_something(tmp_path):
    """Plain `PRAGMA optimize` at open time is a no-op, and looks identical.

    Without the 0x10000 bit, `optimize` only considers tables the CONNECTION has
    already queried — and a connection that has just opened has queried nothing. So
    the "simplification" to a bare `PRAGMA optimize` here would leave no trace: no
    error, no behaviour, and a comment claiming maintenance that does not happen.
    """
    assert sqlite_store._OPTIMIZE_ON_OPEN == "0x10002", (
        "the open-time mask must keep the 0x10000 bit (analyse tables regardless of "
        "what this connection has queried); 0x00002 alone does nothing at open time")
    src = inspect.getsource(sqlite_store.connect)
    assert "_optimize_on_open(conn)" in src, (
        "connect() no longer runs the open-time optimize")


def test_the_periodic_optimize_refuses_to_join_someone_elses_transaction(tmp_path):
    """`optimize` may run ANALYZE, which WRITES sqlite_stat1.

    Issued inside a caller's open transaction, those writes become part of their
    commit — or are lost with their rollback. Neither is this function's decision to
    make, so it declines and says so through its return value.
    """
    conn = sqlite_store.connect(str(tmp_path / "o.db"), check_same_thread=True,
                                busy_timeout_ms=5000, journal_mode="WAL",
                                foreign_keys=True)
    try:
        conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
        assert sqlite_store.optimize(conn) is True     # autocommit: runs

        conn.execute("BEGIN")
        conn.execute("INSERT INTO t(v) VALUES ('x')")
        assert conn.in_transaction
        assert sqlite_store.optimize(conn) is False, (
            "optimize ran inside an open transaction — ANALYZE's writes would ride "
            "the caller's commit")
        conn.rollback()
        assert sqlite_store.optimize(conn) is True     # and works again after
    finally:
        conn.close()


class _NoOptimize(sqlite3.Connection):
    """A connection that refuses `PRAGMA optimize` and is otherwise ordinary.

    A subclass passed through ``factory=``, not a monkeypatched method:
    ``sqlite3.Connection`` is an immutable type from Python 3.11 and
    ``setattr(sqlite3.Connection, "execute", ...)`` raises. Subclassing is also the
    truer test — the object `sqlite_store.connect` receives is a real connection
    that really rejects the pragma, which is the failure mode being modelled (an
    SQLite too old to know it, a read-only database, a locked one).
    """

    def execute(self, sql, *a, **kw):  # noqa: D102
        if "optimize" in str(sql).lower():
            raise sqlite3.OperationalError("no such pragma: optimize")
        return super().execute(sql, *a, **kw)


def test_a_connection_that_cannot_optimize_still_opens(tmp_path, monkeypatch):
    """A maintenance hint may never be the reason a process cannot open its database.

    Read-only media, a locked database, an SQLite too old to know the pragma — all
    reasons to run slightly slower, none a reason to refuse to start.
    """
    real_connect = sqlite3.connect
    monkeypatch.setattr(
        sqlite_store.sqlite3, "connect",
        lambda *a, **kw: real_connect(*a, factory=_NoOptimize, **kw))

    conn = sqlite_store.connect(str(tmp_path / "old.db"), check_same_thread=True,
                                busy_timeout_ms=5000, journal_mode="WAL",
                                foreign_keys=True)
    try:
        assert isinstance(conn, _NoOptimize)   # the refusal really was in the way
        assert _vector(conn) == (1, 5000)      # opened, configured, usable
        assert sqlite_store.optimize(conn) is False
    finally:
        conn.close()


def test_the_two_scheduled_callers_are_still_wired():
    """`optimize` is periodic or it is nothing.

    Two callers, both off every request path: the six-hourly housekeeping sweep and
    the start of a backup pass. Asserted against the parsed source rather than the
    text, because both files discuss `PRAGMA optimize` at length in prose and a
    guard that reads its own explanation is a guard that passes with the call
    deleted — which is how five guards in Phase 0 passed against removed code.
    """
    import ast as _ast

    repo = Path(__file__).resolve().parents[2]
    for rel, fn in (("ai-svc/app/main.py", "sqlite_store.optimize"),
                    ("ai-svc/app/backup.py", "sqlite_store.optimize")):
        tree = _ast.parse((repo / rel).read_text(encoding="utf-8"))
        calls = [
            n for n in _ast.walk(tree)
            if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Attribute)
            and n.func.attr == "optimize"
            and isinstance(n.func.value, _ast.Name)
            and n.func.value.id == "sqlite_store"
        ]
        assert calls, f"{rel} no longer calls {fn}()"
