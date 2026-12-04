"""`infra/analytics_snapshot.py` runs every five minutes against the LIVE database.

It had no test. Its sibling `infra/checks/restore_drill.py` has one, and the
asymmetry mattered: this is the only thing in the deployment that opens the
production database from a second process, and every safety property it claims —
read-only source, atomic replace, a failure that leaves the last good snapshot
alone — was a promise in a comment.

WHAT WAS MEASURED IN A CONTAINER, because the interesting behaviour is a
filesystem property that Windows does not reproduce. With the production mount
`app_data:/srv/data:ro`:

  * `-shm` PRESENT -> `VACUUM INTO` succeeds, and the copy contains rows that
    were still only in the `-wal`. A read-only WAL database opens fine when
    SQLite does not have to CREATE the shared-memory file.
  * `-shm` ABSENT  -> `OperationalError: unable to open database file`, forever,
    on a container that stays healthy. That is the state between a clean backend
    shutdown and its next open, and `depends_on: backend` does not wait for it.

The tests below pin the parts that are this repository's code rather than
SQLite's: the diagnosis, the read-only connection, the atomic replace, and what
survives a failure.
"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "infra" / "analytics_snapshot.py"


def _module():
    """Loaded by path: `infra/` is not a package and must not become one."""
    spec = importlib.util.spec_from_file_location("analytics_snapshot", SCRIPT)
    assert spec and spec.loader, f"cannot load {SCRIPT}"
    mod = importlib.util.module_from_spec(spec)
    sys.modules["analytics_snapshot"] = mod
    spec.loader.exec_module(mod)
    return mod


A = _module()


def _wal_db(path: Path, rows: int = 100) -> Path:
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE turn_events(turn_id TEXT, name TEXT)")
    conn.executemany("INSERT INTO turn_events VALUES (?, ?)",
                     [(f"t{i}", "search_knowledge") for i in range(rows)])
    conn.commit()
    conn.close()
    return path


def test_the_snapshot_carries_the_rows(tmp_path: Path):
    src = _wal_db(tmp_path / "arx.sqlite3")
    dst = tmp_path / "out" / "platform-analytics.sqlite3"
    dst.parent.mkdir()

    elapsed, size = A.snapshot(src, dst)
    assert elapsed >= 0 and size > 0

    conn = sqlite3.connect(dst)
    try:
        assert conn.execute("SELECT COUNT(*) FROM turn_events").fetchone()[0] == 100
    finally:
        conn.close()


def test_the_source_is_opened_read_only(tmp_path: Path, monkeypatch):
    """The design claim, asserted on the CONNECTION rather than on the mount.

    A read-only mount is defence in depth; this is the property that holds even
    when somebody mounts the volume read-write to debug something. Checked by
    capturing the URI `snapshot` actually connects with, because asserting on the
    file's mtime would pass for a connection that simply happened not to write.
    """
    # The database is built BEFORE the spy is installed, or the first connection
    # recorded is the fixture's own and the assertion below reads it instead of
    # the one under test — which is how the first draft of this test failed.
    src = _wal_db(tmp_path / "arx.sqlite3")
    dst = tmp_path / "platform-analytics.sqlite3"

    seen: list = []
    real = sqlite3.connect

    def spy(target, *args, **kwargs):
        seen.append((target, kwargs.get("uri", False)))
        return real(target, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    A.snapshot(src, dst)

    assert seen, "snapshot opened no connection at all"
    target, uri = seen[0]
    assert uri is True, "the source was opened without uri=True, so `mode=ro` in "\
                        "the string is a filename, not a mode"
    assert "mode=ro" in target, (
        f"the live database was opened as {target!r}. A sidecar with a writable "
        f"handle on the production database is the thing this script exists to "
        f"avoid.")


def test_a_failed_snapshot_leaves_the_previous_one_intact(tmp_path: Path,
                                                          monkeypatch):
    """The durability property: a stale dashboard beats a truncated one.

    Driven by making the VACUUM fail, which is what a full disk or a vanished
    source does — not by deleting the destination and asserting it is gone.
    """
    src = _wal_db(tmp_path / "arx.sqlite3")
    dst = tmp_path / "platform-analytics.sqlite3"
    A.snapshot(src, dst)
    good = dst.read_bytes()
    assert good

    real_connect = sqlite3.connect

    class Boom:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, *a, **k):
            raise sqlite3.OperationalError("disk I/O error")

        def close(self):
            self._inner.close()

    monkeypatch.setattr(sqlite3, "connect",
                        lambda *a, **k: Boom(real_connect(*a, **k)))
    with pytest.raises(sqlite3.Error):
        A.snapshot(src, dst)

    assert dst.read_bytes() == good, (
        "a failed snapshot overwrote the last good one — Metabase would be "
        "reading a truncated database")
    assert not dst.with_suffix(dst.suffix + ".partial").exists(), \
        "a .partial survived a failure and the next run would have to clean it"


def test_a_stale_partial_does_not_block_the_next_snapshot(tmp_path: Path):
    """`VACUUM INTO` refuses to write a file that exists. A crash mid-copy would
    otherwise wedge the sidecar permanently — every subsequent run failing on the
    debris of the first."""
    src = _wal_db(tmp_path / "arx.sqlite3")
    dst = tmp_path / "platform-analytics.sqlite3"
    partial = dst.with_suffix(dst.suffix + ".partial")
    partial.write_bytes(b"not a database")

    A.snapshot(src, dst)
    assert dst.exists() and not partial.exists()


def test_wal_without_shm_is_recognised(tmp_path: Path):
    """The diagnosis, over the three states that actually occur.

    This is the half of the container measurement that is OUR code: SQLite's
    behaviour on a read-only mount is SQLite's, but whether the operator gets
    "unable to open database file" or a sentence naming the cause is ours.
    """
    wal = _wal_db(tmp_path / "wal.sqlite3")
    assert not wal.with_name("wal.sqlite3-shm").exists(), \
        "a clean close should have removed the -shm; this fixture is wrong"
    assert A.wal_without_shm(wal) is True

    # The same database while a connection holds it open — the normal live state.
    holder = sqlite3.connect(wal)
    holder.execute("SELECT COUNT(*) FROM turn_events").fetchone()
    try:
        if wal.with_name("wal.sqlite3-shm").exists():
            assert A.wal_without_shm(wal) is False
    finally:
        holder.close()

    # A rollback-journal database is not in WAL mode and is never this problem.
    plain = tmp_path / "plain.sqlite3"
    conn = sqlite3.connect(plain)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("CREATE TABLE t(x)")
    conn.commit()
    conn.close()
    assert A.wal_without_shm(plain) is False

    # And something that is not a database at all does not raise.
    junk = tmp_path / "junk.bin"
    junk.write_bytes(b"nope")
    assert A.wal_without_shm(junk) is False
    assert A.wal_without_shm(tmp_path / "absent.sqlite3") is False
