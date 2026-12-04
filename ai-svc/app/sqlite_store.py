"""One place that opens a SQLite connection, so the pragmas are a decision.

Six modules in this package open ``settings.DB_PATH``
(``workspace`` was the seventh until 2026-09-08, when it was deleted: it created
a table nothing ever read — see A3.6) (``phpp_graph_store``
copies it at import, so it is the same file in production and a different one
under ``conftest.py``). Each carried its own hand-rolled ``sqlite3.connect`` +
pragma block, and the blocks had drifted. Measured on 2026-08-29 by reading the
pragmas back off live connections — not by reading source, which is how the
drift survived this long:

    module              foreign_keys  busy_timeout  journal_mode  synchronous
    conversations             1          10000          wal            2
    memory                    0          10000          wal            2
    projects                  0           5000          wal            2
    phpp_projects             1          10000          wal            2
    phpp_graph_store          1           5000          wal            2
    telemetry (per call)      0           5000          wal            2

**The three 5000s are the Python default leaking through, not a decision.**
``sqlite3.connect`` with no ``timeout=`` kwarg yields ``busy_timeout 5000``;
``timeout=10.0`` yields ``10000``. ``projects``, ``phpp_graph_store`` and
``telemetry`` simply omit the kwarg. That is exactly the kind of fact a
per-module copy of the same six lines is good at hiding, and it is why the
parameters below have **no defaults**: every caller states its own value, so an
omission has to be typed rather than inherited.

WHO IS NOT ROUTED THROUGH HERE, AND WHY
---------------------------------------
Four of the six use this function: ``conversations``, ``memory``,
``phpp_projects``, ``phpp_graph_store``. Those four are a pure
move — the pragma vector above is reproduced value for value.

``projects`` and ``telemetry`` keep their own bodies, on purpose. They are the
only two whose migration would CHANGE BEHAVIOUR, and mixing that into four
zero-delta moves is what would make this commit unreviewable.

``projects`` runs ``foreign_keys = 0`` and, unlike ``memory``, that is **not**
inert: ``design_versions.project_id`` declares ``REFERENCES projects(id) ON
DELETE CASCADE``. Measured on 2026-08-29 by driving the real ``app.projects``
API against a scratch database::

    today (foreign_keys = 0):  design_versions 3 -> 3 after projects.delete()
                               INSERT naming a non-existent project: ACCEPTED
    with  foreign_keys = 1:    design_versions 3 -> 0   (the CASCADE fires)
                               INSERT naming a non-existent project: REJECTED
                               (sqlite3.IntegrityError: FOREIGN KEY constraint failed)

Turning it on would begin enforcing a cascade that has never been enforced
against real production rows, and would begin rejecting writes the store accepts
today. That is a behaviour change and it does not ride a refactor commit. It is
the follow-up unit: **route ``projects`` (and decide its foreign_keys value on
its own evidence) as a separate, behaviour-changing change.**

``telemetry`` has no cached connection at all — it opens a fresh one per call in
five places, inside ``with sqlite3.connect(...)``, and reads ``settings.DB_PATH``
each time. Routing it is a different shape of change from the six singleton
stores and belongs with the ``projects`` unit, not with these five.

Neither file carries an in-file pointer back to this note, because both are
outside this change's writer set. That is recorded here instead.

SYNCHRONOUS STAYS AT FULL. MEASURED, THEN REFUSED (R2.12, 2026-09-07)
---------------------------------------------------------------------
``synchronous=NORMAL`` is the standard WAL recommendation and it was evaluated
here rather than adopted or dismissed. Method: the real
``conversations.append_turn_event`` against a scratch database, 200 events per
arm, four alternating FULL/NORMAL blocks so any drift in disk-cache state is
shared between the arms rather than given to whichever ran second::

    arm       median ms     p95 ms    mean ms
    FULL          0.884      1.269      0.939
    NORMAL        0.033      0.096      0.046

**0.851 ms per event.** The ratio is 27x and the absolute number is not: a turn
emits on the order of ten to thirty of these, so the whole saving is about 25 ms
on a turn that spends seconds in an LLM call and a LibreOffice recalculation.
What it would buy in exchange is the one guarantee this file is for — under
NORMAL a WAL commit is not fsynced, so a power loss can lose recently committed
transactions, and the transactions here are conversations and the evidence
ledger: the un-re-derivable data ``app/backup.py`` exists to protect.

Twenty-five milliseconds is not worth a durability guarantee on that data. FULL
stays. (The measurement was taken while a 5,737-chunk re-index was writing to the
same disk, which can only have made FULL look worse than it is — so the decision
does not depend on re-measuring on a quiet machine.)

WHAT THIS FUNCTION DELIBERATELY DOES NOT DO
-------------------------------------------
It does not call ``conversations.guard_production_db``. That stays at each call
site, for two measured reasons:

* ``conversations._connect`` interleaves the guard with a module-global reset
  (``_message_cols = None``) that must happen after the guard and before the
  connect, and ``tests/test_production_db_guard.py::
  test_connect_refuses_before_it_opens_anything`` pins the guard as happening
  before the parent ``mkdir`` this function performs.
* ``phpp_graph_store`` deliberately does **not** guard. ``conftest.py`` records
  why: a refusal there turns five tests in ``test_phpp_graph_levers.py`` into
  skips, because their module-scoped ``reference_session`` reads a real
  ``phpp_imports`` row.

So the guard is a visible statement in the five callers that want it and a
visible absence in the one that does not — which is more honest than a boolean.

THE TRAP THIS SHAPE EXISTS TO AVOID
-----------------------------------
``PRAGMA foreign_keys`` is a **silent no-op inside a transaction** — no
exception, no warning. Measured (sqlite 3.45.1)::

    c.execute("BEGIN"); c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA foreign_keys").fetchone()[0]   -> 0

A provider that set pragmas lazily, or after a caller's first statement, would
appear to work and configure nothing. Here every pragma is issued immediately
after ``connect()`` and before any other statement, and ``foreign_keys`` is read
back and asserted before the connection is handed out. The caller runs its own
``executescript(_SCHEMA)`` afterwards.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Union

__all__ = ["connect", "optimize"]

# Interpolated into SQL (a pragma value cannot be bound as a parameter), so the
# accepted set is closed rather than escaped.
_JOURNAL_MODES = frozenset({"DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF"})


def connect(
    db_path: Union[str, Path],
    *,
    check_same_thread: bool,
    busy_timeout_ms: int,
    journal_mode: str,
    foreign_keys: bool,
) -> sqlite3.Connection:
    """Open ``db_path``, configure it, and return the connection.

    Creates the parent directory, opens the connection with
    ``timeout=busy_timeout_ms / 1000`` (the kwarg and the pragma are the same
    knob — see the module docstring), sets ``row_factory`` to ``sqlite3.Row``,
    and applies the three pragmas before any other statement runs.

    Every keyword is required on purpose. Callers state the value they are
    already getting today; nothing is inherited from a default.

    ``row_factory`` is not a parameter because all four routed call sites set
    ``sqlite3.Row`` — there is no difference here to make visible.
    """
    if not isinstance(busy_timeout_ms, int) or isinstance(busy_timeout_ms, bool):
        raise TypeError(f"busy_timeout_ms must be an int, got {busy_timeout_ms!r}")
    if busy_timeout_ms < 0:
        raise ValueError(f"busy_timeout_ms must be >= 0, got {busy_timeout_ms!r}")
    mode = str(journal_mode).upper()
    if mode not in _JOURNAL_MODES:
        raise ValueError(
            f"journal_mode must be one of {sorted(_JOURNAL_MODES)}, got {journal_mode!r}"
        )

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        db_path,
        check_same_thread=check_same_thread,
        timeout=busy_timeout_ms / 1000,
    )
    conn.row_factory = sqlite3.Row

    # Immediately after connect(), before anything can open a transaction.
    conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")  # fail fast on lock, never hang
    conn.execute(f"PRAGMA journal_mode={mode}")
    conn.execute(f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}")

    # Read back, because the pragma above can be ignored without saying so. This
    # cannot fire on any current caller (measured: the table in the module
    # docstring is reproduced exactly through this function); it exists so that a
    # future caller who moves it, or wraps it in a transaction, finds out loudly.
    got = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    if bool(got) is not bool(foreign_keys):
        conn.close()
        raise RuntimeError(
            f"PRAGMA foreign_keys was ignored for {db_path!r}: asked for "
            f"{bool(foreign_keys)}, connection reports {bool(got)}. A pragma issued "
            "inside a transaction is silently discarded."
        )

    _optimize_on_open(conn)
    return conn


#: The mask SQLite's own documentation prescribes for a connection that is about to
#: be held open: analyse the tables whose statistics are missing or stale, and do it
#: now rather than at some unlucky moment later. Every connection this module hands
#: out is long-lived — five modules keep one at module scope for the life of the
#: process — which is exactly the case the guidance is written for.
#:
#: Spelled as a constant rather than inline because the number is otherwise
#: unreadable and invites being "simplified" to plain ``PRAGMA optimize``, which at
#: open time does nothing useful: without the 0x10000 bit it only considers tables
#: this connection has already queried, and a connection that has just opened has
#: queried nothing.
_OPTIMIZE_ON_OPEN = "0x10002"


def _optimize_on_open(conn: sqlite3.Connection) -> None:
    """Best-effort ``PRAGMA optimize`` for a freshly opened connection.

    Swallowed on failure on purpose. This is a performance hint, and the one thing
    it may never do is stop a process from opening its database — a read-only
    filesystem, a database another writer is holding, or an SQLite too old to know
    the pragma are all reasons to run slightly slower, not to refuse to start.
    """
    try:
        conn.execute(f"PRAGMA optimize={_OPTIMIZE_ON_OPEN}")
    except sqlite3.Error:
        pass


def optimize(conn: sqlite3.Connection) -> bool:
    """Run the periodic ``PRAGMA optimize`` on an already-open connection.

    The companion to the open-time call above: SQLite asks for this "periodically,
    perhaps once per day" on a long-lived connection, and Platform has two natural
    boundaries for it — the six-hourly housekeeping sweep and the end of a backup
    pass, both of which already exist and neither of which is on a request path.

    Returns whether it ran. Refuses inside a transaction rather than issuing it:
    ``optimize`` may run ANALYZE, which writes ``sqlite_stat1``, and doing that
    inside somebody else's open transaction makes their commit carry writes they
    did not make.
    """
    if conn.in_transaction:
        return False
    try:
        conn.execute("PRAGMA optimize")
        return True
    except sqlite3.Error:
        return False
