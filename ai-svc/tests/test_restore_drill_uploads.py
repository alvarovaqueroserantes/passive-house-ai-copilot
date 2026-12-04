"""The half of a restore that the database drill cannot see.

`restore_drill.py` steps 1-5 open the SQLite snapshot, check its integrity and
compare its row counts against the live database. All of that can pass on a
backup that would lose every workbook: the `uploads` table is a REGISTRY of
content-addressed blobs, and if `uploads/blobs/` was never copied, the rows come
back pointing at bytes that are not there. The script said so itself and told the
operator to check by hand — and a hand-run drill is one nobody runs twice.

These tests drive `_drill_uploads` against real files on disk rather than mocks,
because the thing under test is precisely whether a path on disk holds bytes.

House style: pytest, no unittest.
"""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_drill():
    """Import the script by path — `scripts/` is not a package."""
    path = REPO / "ai-svc" / "scripts" / "restore_drill.py"
    spec = importlib.util.spec_from_file_location("restore_drill", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["restore_drill"] = module
    spec.loader.exec_module(module)
    return module


drill = _load_drill()


def _snapshot(tmp_path: Path, rows: list[tuple]) -> Path:
    """A snapshot holding just the registry table this drill reads."""
    snap = tmp_path / "platform-20260907-000000.sqlite3"
    with sqlite3.connect(snap) as db:
        db.execute("CREATE TABLE uploads (file_id TEXT PRIMARY KEY, owner TEXT, "
                   "filename TEXT, created_at TEXT, content_sha TEXT)")
        db.executemany(
            "INSERT INTO uploads (file_id, filename, content_sha) VALUES (?, ?, ?)",
            rows)
    return snap


def _workbook_bytes() -> bytes:
    """A real .xlsx, built rather than fixtured, so the test owns its own input."""
    import io

    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Verification"
    wb.active["A1"] = "Heating demand"
    wb.create_sheet("Windows")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_a_registry_row_whose_blob_was_never_copied_is_a_failure(tmp_path, capsys):
    """THE DEFECT THIS EXISTS FOR — and it is invisible to steps 1-5.

    The database restores perfectly. Every integrity check passes. And the
    workbook the row names is not in the backup, so the restore hands back an
    index to nothing.
    """
    snap = _snapshot(tmp_path, [("f1", "Project.xlsx", "a" * 64)])
    uploads = tmp_path / "uploads"
    (uploads / "blobs").mkdir(parents=True)  # the tree exists, the blob does not

    with pytest.raises(SystemExit) as exit_info:
        drill._drill_uploads(snap, uploads)
    assert exit_info.value.code == 1
    out = capsys.readouterr().out
    assert "Project.xlsx" in out, out
    assert "would come back and the workbooks would not" in out, out


def test_a_zero_byte_blob_counts_as_missing(tmp_path, capsys):
    """A file of the right name and no bytes is the shape a truncated copy takes.

    ASSERTS WHICH STEP FAILED, not merely that something did. An earlier version
    stopped at `pytest.raises(SystemExit)` and survived a mutant that deleted the
    byte check entirely — because a zero-byte blob then reached the workbook
    step and openpyxl refused it, so the drill still exited 1 for a reason that
    had nothing to do with what this test is named after.
    """
    sha = "b" * 64
    snap = _snapshot(tmp_path, [("f1", "Project.xlsx", sha)])
    uploads = tmp_path / "uploads"
    (uploads / "blobs").mkdir(parents=True)
    (uploads / "blobs" / sha).write_bytes(b"")

    with pytest.raises(SystemExit):
        drill._drill_uploads(snap, uploads)
    out = capsys.readouterr().out
    assert "resolve every registry row to bytes" in out, out
    assert "rows resolve to real bytes" not in out, (
        "the empty blob was counted as resolved and only failed later, "
        f"when something tried to read it:\n{out}")


def test_every_row_resolving_passes_and_the_workbook_opens(tmp_path, capsys):
    sha = "c" * 64
    snap = _snapshot(tmp_path, [("f1", "Project.xlsx", sha)])
    uploads = tmp_path / "uploads"
    (uploads / "blobs").mkdir(parents=True)
    (uploads / "blobs" / sha).write_bytes(_workbook_bytes())

    drill._drill_uploads(snap, uploads)
    out = capsys.readouterr().out
    assert "1 of 1 rows resolve to real bytes" in out, out
    # Opened, not just present: the sheet names came out of the restored bytes.
    assert "2 sheets" in out and "Verification" in out, out


def test_bytes_that_are_not_a_workbook_fail_even_at_the_right_size(tmp_path, capsys):
    """A blob can be present, non-empty, and still not a spreadsheet.

    This is the check that separates "the file came back" from "the file works",
    and it is the reason the drill opens one rather than counting them.
    """
    sha = "d" * 64
    snap = _snapshot(tmp_path, [("f1", "Project.xlsx", sha)])
    uploads = tmp_path / "uploads"
    (uploads / "blobs").mkdir(parents=True)
    (uploads / "blobs" / sha).write_bytes(b"PK\x03\x04" + b"\x00" * 4096)

    with pytest.raises(SystemExit) as exit_info:
        drill._drill_uploads(snap, uploads)
    assert exit_info.value.code == 1
    assert "openpyxl cannot read" in capsys.readouterr().out


def test_a_legacy_row_with_no_hash_is_looked_for_by_name(tmp_path, capsys):
    """Uploads predating content addressing were copied under their visible name.

    Calling them missing because they have no `content_sha` would fail a drill on
    a backup that is actually complete — the failure mode that gets drills
    switched off.
    """
    snap = _snapshot(tmp_path, [("f1", "Old.xlsx", None)])
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "f1_Old.xlsx").write_bytes(_workbook_bytes())

    drill._drill_uploads(snap, uploads)
    assert "1 of 1 rows resolve" in capsys.readouterr().out


def test_an_empty_registry_is_a_pass(tmp_path, capsys):
    """A fresh instance with no uploads backs up correctly and restores correctly."""
    snap = _snapshot(tmp_path, [])
    uploads = tmp_path / "uploads"
    uploads.mkdir()

    drill._drill_uploads(snap, uploads)
    assert "registry is empty" in capsys.readouterr().out


def test_a_registry_of_non_workbooks_does_not_pretend_to_open_one(tmp_path, capsys):
    """Nothing to open is not the same as opening nothing, and must not read as a pass."""
    sha = "e" * 64
    snap = _snapshot(tmp_path, [("f1", "notes.pdf", sha)])
    uploads = tmp_path / "uploads"
    (uploads / "blobs").mkdir(parents=True)
    (uploads / "blobs" / sha).write_bytes(b"%PDF-1.4\n")

    drill._drill_uploads(snap, uploads)
    out = capsys.readouterr().out
    assert "no .xlsx in the registry" in out, out
