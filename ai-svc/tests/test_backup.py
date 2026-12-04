"""The backup protects exactly the state nothing can re-derive.

arx.sqlite3, chunks.jsonl and the uploads are all gitignored; until this module
existed a disk failure lost 583+ messages of conversations, the corpus and the
user's workbooks silently.
"""
from __future__ import annotations

import sqlite3

import pytest

from app import backup


@pytest.fixture()
def tiny_db(tmp_path):
    db = tmp_path / "arx.sqlite3"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE conversations (id INTEGER PRIMARY KEY)")
    c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, t TEXT)")
    c.executemany("INSERT INTO messages (t) VALUES (?)", [("x",)] * 5)
    c.execute("INSERT INTO conversations DEFAULT VALUES")
    c.commit(); c.close()
    return db


def test_sqlite_backup_is_verified_by_comparison_not_literals(tiny_db, tmp_path):
    report = backup._backup_sqlite(tiny_db, tmp_path / "db")
    assert report["verified_counts"] == {"conversations": 1, "messages": 5}
    out = list((tmp_path / "db").glob("platform-*.sqlite3"))
    assert len(out) == 1
    check = sqlite3.connect(out[0])
    assert check.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 5
    check.close()


def test_no_sqlite_handle_survives_a_backup(tiny_db, tmp_path, monkeypatch):
    """`Connection.__exit__` commits; it does not close.

    The three connections `_backup_sqlite` opens used to outlive it in a
    reference cycle, holding the snapshot open until the collector ran. There is
    deliberately no `gc.collect()` anywhere in this test: collecting the cycle is
    what used to hide the bug, so a test that collects proves nothing.

    Two independent assertions, because each is blind on one platform. The
    closed-connection check is exact everywhere — a closed handle raises
    `ProgrammingError`, a leaked one answers `1`. The rename+unlink is the real
    consequence and only bites on Windows, where an open handle makes both raise
    WinError 32 (this is the failure the retention prune hit from the second
    pass onward); POSIX renames and unlinks open files happily, so there it
    merely documents intent.
    """
    opened: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def _recording_connect(target, *a, **kw):
        conn = real_connect(target, *a, **kw)
        # `sqlite3.connect` is patched module-wide for the duration of the call,
        # so anything else in the process that opens a database lands here too.
        # Only this test's own paths are ours to assert on.
        if str(tmp_path) in str(target):
            opened.append(conn)
        return conn

    monkeypatch.setattr(backup.sqlite3, "connect", _recording_connect)
    report = backup._backup_sqlite(tiny_db, tmp_path / "db")
    monkeypatch.undo()

    # Non-empty, or the patch above missed the call site (e.g. a future
    # `from sqlite3 import connect`) and the loop would assert nothing.
    assert opened, "no sqlite3.connect was recorded — the patch missed it"
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    snapshot = tmp_path / "db" / report["file"]
    moved = snapshot.with_name("moved.sqlite3")
    snapshot.rename(moved)
    moved.unlink()


def test_old_snapshots_are_pruned_and_the_newest_survive(tiny_db, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "KEEP_DB_SNAPSHOTS", 2)
    dest = tmp_path / "db"
    for i in range(4):
        r = backup._backup_sqlite(tiny_db, dest)
        # distinct timestamps: rename to force ordering without sleeping
        newest = dest / r["file"]
        newest.rename(dest / f"platform-2026010{i}-000000.sqlite3")
    kept = sorted(p.name for p in dest.glob("platform-*.sqlite3"))
    assert len(kept) == 2 and kept == ["platform-20260102-000000.sqlite3",
                                       "platform-20260103-000000.sqlite3"]


def test_uploads_copy_is_incremental_and_never_deletes(tmp_path, monkeypatch):
    # The uploads directory used to be a symlink to a second tmp directory. That
    # is unrelated to anything this test asserts and it cannot be created on
    # Windows without SeCreateSymbolicLinkPrivilege — `OSError: [WinError 1314]`,
    # measured on the developer machine. REPO is monkeypatched, so the path
    # `_backup_uploads` reads can simply BE the source. Identical on Linux: the
    # function only iterates `REPO/ai-svc/data/uploads`.
    monkeypatch.setattr(backup, "REPO", tmp_path)
    src = tmp_path / "ai-svc" / "data" / "uploads"
    src.mkdir(parents=True)
    (src / "aaa_wb.xlsx").write_bytes(b"one")

    dest = tmp_path / "b"
    first = backup._backup_uploads(dest)
    # The report gained `blobs`/`loose`/`bytes` when the copy stopped walking
    # visible names — additive, so `/ops/backup` consumers reading copied/total
    # are unaffected. This file has no blob, hence loose.
    assert first["copied"] == 1 and first["total"] == 1
    assert first["blobs"] == 0 and first["loose"] == 1
    # A deletion at the source must NOT propagate — recovering from one is half
    # the backup's job.
    (src / "aaa_wb.xlsx").unlink()
    (src / "bbb_wb.xlsx").write_bytes(b"two")
    second = backup._backup_uploads(dest)
    assert second["copied"] == 1
    assert sorted(p.name for p in dest.iterdir()) == ["aaa_wb.xlsx", "bbb_wb.xlsx"]


def test_the_scheduler_refuses_to_run_under_pytest():
    """A TestClient starting the app must not copy 360 MB of uploads."""
    assert backup.start_scheduler() is None
