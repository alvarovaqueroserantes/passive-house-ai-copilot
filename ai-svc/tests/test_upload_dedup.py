"""One copy of the bytes, one reference count, and a delete that cannot take
somebody else's file with it.

**The defect, measured on this machine on 2026-08-24** (``ai-svc/data/uploads``):

    89 files · 541.3 MiB · 24 distinct sha256

— 34 byte-identical copies of one 9.63 MiB PHPP workbook, 20 of another, and
four of a 437-byte test PDF.  Roughly two real buildings occupying half a
gigabyte, because an upload was stored under ``uuid4().hex`` and two random ids
are never equal.  The registry already carried ``content_sha``; the projects
table already deduplicated on a fingerprint of it; the compiled-graph cache was
already content-addressed by the same value under ``data/phpp_graphs/{sha}``.
Only the bytes were not.

**The dangerous edge, and the reason most of this file exists.**  The moment two
uploads share one inode, ``delete`` stops being a private act.  On the real
directory 34 rows point at one workbook's bytes; deleting one of them must leave
the other 33 readable, and the only thing standing between "deduplicated" and
"one user erased another user's building" is that the reference count is read
inside the transaction that removed the row — never before it, never after it.
``test_deleting_one_of_two_uploads_sharing_a_blob_keeps_the_other`` is that
proof, and it asserts on the *bytes* the survivor downloads, not on a 200.

The second dangerous edge is subtler and was already in the code: the upload
route wrote the file and then unlinked it when content-vs-extension detection
disagreed.  Harmless while every file was unique; with shared bytes it is a
two-line recipe for deleting a stranger's workbook — upload their exact bytes
under a ``.png`` name and let the mismatch fire.  See
``test_a_mime_mismatch_never_touches_an_existing_blob``.
"""
from __future__ import annotations

import hashlib
import io
import os
import sqlite3
import subprocess
import sys
import zipfile
from collections import defaultdict, deque
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import conversations, main, uploads_store
from app.settings import settings

HEADER = "Tailscale-User-Login"
ALVARO = "alvaro@example.com"
CLIENT = "other@example.com"

REPO = Path(__file__).resolve().parents[2]
MIGRATION = REPO / "ai-svc" / "scripts" / "migrate_uploads_cas.py"


@pytest.fixture(autouse=True)
def _reset_rate_limiter(monkeypatch):
    """Keep unrelated TestClient requests from exhausting the shared IP bucket.

    Upload deduplication does not measure rate limiting; that contract has its
    own tests. The in-memory limiter lives on the app module and otherwise
    carries requests from earlier tests into this file.
    """
    monkeypatch.setattr(main, "_rl_hits", defaultdict(deque), raising=False)
    monkeypatch.setattr(main, "_loopback_breach", None, raising=False)


def _as(who: str) -> dict:
    return {HEADER: who}


@pytest.fixture()
def tailnet(tmp_path, monkeypatch):
    """Two owners on one deployment, each carrying an identity header."""
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    conversations.init_db()
    return TestClient(main.app)


@pytest.fixture()
def laptop(tmp_path, monkeypatch):
    """This Mac: no header, one owner, no refusals."""
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.setattr(settings, "DEFAULT_OWNER", "local")
    monkeypatch.setattr(main, "_UPLOAD_DIR", tmp_path / "uploads")
    conversations.init_db()
    return TestClient(main.app)


# ── fixtures that stand in for a 9.63 MiB workbook ───────────────────────────

def _xlsx(marker: bytes = b"x") -> bytes:
    """A minimal but real .xlsx, so content-MIME detection agrees with .xlsx."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"><Default Extension="xml" '
                   'ContentType="application/xml"/></Types>')
        z.writestr("marker.txt", marker)
    return buf.getvalue()


def _upload(client: TestClient, content: bytes, name: str, who: str | None = None,
            mime: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"):
    return client.post("/files/upload",
                       files={"file": (name, io.BytesIO(content), mime)},
                       headers=_as(who) if who else {})


def _blobs(root: Path) -> list[Path]:
    d = uploads_store.blob_dir(root)
    return sorted(p for p in d.iterdir() if p.is_file()) if d.is_dir() else []


def _unlink(p: Path) -> None:
    """Remove a name over content-addressed bytes, from the TEST side only.

    A visible ``{file_id}_{filename}`` — and the blob itself — carries
    ``BLOB_MODE``, ``0o444``.  POSIX unlinks a read-only file given write
    permission on the DIRECTORY, so the first line is the only one that ever
    runs there and this is byte-for-byte ``p.unlink()`` on Linux.  Windows
    refuses it (WinError 5), and the only way through is to clear the read-only
    bit.

    That bit lives on the INODE, shared with the blob and with every other name
    on it, so a caller that still needs the blob immutable afterwards has to put
    the mode back itself.  No call site below checks a mode after this returns.

    Deliberately NOT ``uploads_store.unlink_name``: this module is that
    function's test suite, and a test that cleans up through the code under test
    stops being able to fail when that code breaks.
    """
    try:
        p.unlink()
    except PermissionError:
        p.chmod(0o666)
        p.unlink()


# ══ THE ONE THAT MATTERS ═════════════════════════════════════════════════════

def test_deleting_one_of_two_uploads_sharing_a_blob_keeps_the_other(tailnet, tmp_path):
    """Two owners upload byte-identical workbooks.  One deletes.  One survives.

    This is the failure mode content addressing introduces and the only reason
    reference counting is in this change at all.  It asserts three things a
    weaker test would miss:

    * the two uploads really are ONE blob (otherwise nothing is being proved);
    * after the first delete the survivor's download is byte-identical to what
      was uploaded — a 200 on a truncated or empty file would pass an
      ``assert status == 200``;
    * after the second delete the bytes are gone and the queue is empty, so the
      refcount collects rather than merely refusing to collect.
    """
    root = main._UPLOAD_DIR
    payload = _xlsx(b"one building, two people")
    sha = hashlib.sha256(payload).hexdigest()

    a = _upload(tailnet, payload, "Casa.xlsx", ALVARO)
    b = _upload(tailnet, payload, "Casa.xlsx", CLIENT)
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
    fid_a, fid_b = a.json()["file_id"], b.json()["file_id"]
    assert fid_a != fid_b

    # one blob, two rows
    assert [p.name for p in _blobs(root)] == [sha]
    assert conversations.uploads_with_sha(sha) == 2

    # …and two visible names, both hard links to it
    ino = uploads_store.blob_path(root, sha).stat().st_ino
    for fid in (fid_a, fid_b):
        vis = next(root.glob(f"{fid}_*"))
        assert vis.stat().st_ino == ino, "the visible name must BE the blob, not a copy"

    # Alvaro deletes his.
    d = tailnet.request("DELETE", f"/files/{fid_a}", headers=_as(ALVARO))
    assert d.status_code == 200, d.text
    assert d.json() == {"deleted": fid_a, "bytes_freed": 0}, (
        "a delete that freed nothing must not say it freed something — and must "
        "not report WHY, which would be an oracle for 'this platform holds a "
        "copy of that exact file'")

    assert tailnet.get(f"/files/{fid_a}/download", headers=_as(ALVARO)).status_code == 404
    assert not list(root.glob(f"{fid_a}_*"))
    assert conversations.uploads_with_sha(sha) == 1
    assert conversations.gc_pending() == []

    # Client's file is untouched — the BYTES, not the status code.
    got = tailnet.get(f"/files/{fid_b}/download", headers=_as(CLIENT))
    assert got.status_code == 200, got.text
    assert hashlib.sha256(got.content).hexdigest() == sha
    assert uploads_store.blob_path(root, sha).is_file()

    # Now the last reference goes, and so do the bytes.
    d2 = tailnet.request("DELETE", f"/files/{fid_b}", headers=_as(CLIENT))
    assert d2.status_code == 200, d2.text
    assert d2.json()["bytes_freed"] == len(payload)
    assert not uploads_store.blob_path(root, sha).exists()
    assert conversations.gc_pending() == []
    assert _blobs(root) == []


# ══ storage ══════════════════════════════════════════════════════════════════

def test_a_second_upload_of_identical_bytes_writes_no_new_blob(laptop):
    root = main._UPLOAD_DIR
    payload = _xlsx(b"same bytes")
    ids = [_upload(laptop, payload, "AKTUELL.xlsx").json()["file_id"] for _ in range(4)]

    assert len(set(ids)) == 4, "four uploads, four ids — dedup is invisible above this layer"
    assert len(_blobs(root)) == 1, "…and one copy of the bytes below it"

    usage = uploads_store.disk_usage(root)
    assert usage["visible_files"] == 4
    assert usage["apparent_bytes"] == 4 * len(payload)
    assert usage["actual_bytes"] == len(payload), (
        "this is the whole measurement: four names, one copy on disk")


def test_the_upload_response_is_identical_on_a_dedup_hit(laptop):
    """Nothing in the response may reveal that the platform already held these
    bytes.  No ``deduplicated`` flag, no ``content_sha``, a fresh ``file_id``."""
    payload = _xlsx(b"probe")
    first = _upload(laptop, payload, "probe.xlsx").json()
    second = _upload(laptop, payload, "probe.xlsx").json()

    assert first["file_id"] != second["file_id"]
    assert set(first) == set(second)
    assert "content_sha" not in second and "deduplicated" not in second
    ignore = {"file_id"}
    assert {k: v for k, v in first.items() if k not in ignore} == \
           {k: v for k, v in second.items() if k not in ignore}


def test_a_mime_mismatch_never_touches_an_existing_blob(laptop):
    """Owner A's workbook, re-uploaded by B under a .png name, is refused — and
    A's file is still there.

    The old route wrote first and unlinked on mismatch.  With shared bytes that
    unlink is a stranger's workbook.  Staging is what makes this a refusal
    instead of a deletion.
    """
    root = main._UPLOAD_DIR
    # A PDF, not a workbook: content sniffing passes a ZIP straight through
    # (`application/zip` is in the ambiguous set, because .xlsx/.xlsm/.docx are
    # all ZIPs), so a .xlsx renamed .png never reaches the mismatch branch at
    # all.  A PDF renamed .png does, which is what this test needs to exercise.
    payload = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
    sha = hashlib.sha256(payload).hexdigest()
    victim = _upload(laptop, payload, "Casa.pdf", mime="application/pdf").json()["file_id"]
    assert uploads_store.blob_path(root, sha).is_file()

    bad = _upload(laptop, payload, "innocent.png", mime="image/png")
    assert bad.status_code == 415, bad.text

    assert uploads_store.blob_path(root, sha).is_file(), "the blob was collateral"
    got = laptop.get(f"/files/{victim}/download")
    assert got.status_code == 200
    assert hashlib.sha256(got.content).hexdigest() == sha
    assert not list((root / uploads_store.INCOMING_DIRNAME).iterdir()), \
        "the staged copy must not survive its own refusal"


def test_the_visible_name_keeps_the_file_id_prefix(laptop):
    """``phpp_brain._resolve_file_id`` reads the file_id off the front of the
    path and falls back to the CONTENT hash when it cannot.

    Hand it a bare blob path and every one of the existing ``phpp_imports`` rows
    is re-keyed by sha, every workbook recompiles at ~88 s, and nothing says why.
    That is the failure this assertion exists to catch, and it is why the visible
    ``{file_id}_{filename}`` name survives content addressing.
    """
    from app import phpp_brain
    fid = _upload(laptop, _xlsx(b"keyed"), "Variants.xlsx").json()["file_id"]
    path = main._uploaded_path(fid, "local")
    assert path is not None
    assert Path(path).name == f"{fid}_Variants.xlsx"
    assert phpp_brain._resolve_file_id(path) == fid


def test_a_blob_is_read_only_so_a_shared_inode_cannot_be_written_through(laptop):
    root = main._UPLOAD_DIR
    fid = _upload(laptop, _xlsx(b"immutable"), "ro.xlsx").json()["file_id"]
    vis = next(root.glob(f"{fid}_*"))
    assert vis.stat().st_mode & 0o222 == 0, "mode is per inode; every link is read-only"
    with pytest.raises(PermissionError):
        with open(vis, "ab"):
            pass


def test_register_upload_records_the_size(laptop):
    payload = _xlsx(b"sized")
    fid = _upload(laptop, payload, "sized.xlsx").json()["file_id"]
    row = conversations.upload_row(fid)
    assert row["size_bytes"] == len(payload)
    assert row["content_sha"] == hashlib.sha256(payload).hexdigest()


def test_a_missing_visible_name_is_relinked_from_the_blob(laptop):
    """The name is derived state; the bytes and the row are what matter."""
    root = main._UPLOAD_DIR
    payload = _xlsx(b"relink me")
    fid = _upload(laptop, payload, "gone.xlsx").json()["file_id"]
    _unlink(next(root.glob(f"{fid}_*")))
    assert not list(root.glob(f"{fid}_*"))

    path = main._uploaded_path(fid, "local")
    assert path is not None and Path(path).name == f"{fid}_gone.xlsx"
    assert Path(path).read_bytes() == payload


def test_a_chunked_upload_lands_in_the_same_blob_as_a_simple_one(laptop):
    """Every real PHPP workbook is over the 10 MB single-shot limit and arrives
    through the chunked path, so dedup that skipped it would have deduplicated
    exactly the files nobody uploads."""
    root = main._UPLOAD_DIR
    payload = _xlsx(b"big in spirit")
    sha = hashlib.sha256(payload).hexdigest()
    simple = _upload(laptop, payload, "same.xlsx").json()["file_id"]

    init = laptop.post("/files/chunked-upload/init",
                       json={"file_name": "same.xlsx", "total_size": len(payload)})
    sid = init.json()["session_id"]
    laptop.post(f"/files/chunked-upload/{sid}/chunk?chunk_index=0",
                files={"file": ("chunk", io.BytesIO(payload), "application/octet-stream")})
    done = laptop.post(f"/files/chunked-upload/{sid}/complete")
    assert done.status_code == 200, done.text
    chunked = done.json()["file_id"]

    assert [p.name for p in _blobs(root)] == [sha]
    assert conversations.uploads_with_sha(sha) == 2
    ino = uploads_store.blob_path(root, sha).stat().st_ino
    for fid in (simple, chunked):
        assert next(root.glob(f"{fid}_*")).stat().st_ino == ino


# ══ delete ═══════════════════════════════════════════════════════════════════

def test_deleting_the_last_reference_unlinks_the_blob_and_clears_the_queue(laptop):
    root = main._UPLOAD_DIR
    payload = _xlsx(b"only copy")
    sha = hashlib.sha256(payload).hexdigest()
    fid = _upload(laptop, payload, "only.xlsx").json()["file_id"]

    assert laptop.request("DELETE", f"/files/{fid}").status_code == 200
    assert not uploads_store.blob_path(root, sha).exists()
    assert conversations.upload_row(fid) is None
    assert conversations.gc_pending() == []


def test_deleting_someone_elses_file_is_404_and_leaves_it_alone(tailnet):
    payload = _xlsx(b"not yours")
    fid = _upload(tailnet, payload, "mine.xlsx", ALVARO).json()["file_id"]

    r = tailnet.request("DELETE", f"/files/{fid}", headers=_as(CLIENT))
    assert r.status_code == 404, "403 would confirm the id names something"
    assert tailnet.get(f"/files/{fid}/download", headers=_as(ALVARO)).status_code == 200


def test_a_crash_between_commit_and_unlink_leaks_a_blob_but_never_loses_one(laptop, monkeypatch):
    """``unlink`` cannot be rolled back, so the row goes first and the queue row
    is the durable intent.  A process that dies in between must leave bytes
    nobody references — findable — not a row pointing at bytes that are gone."""
    root = main._UPLOAD_DIR
    payload = _xlsx(b"crash here")
    sha = hashlib.sha256(payload).hexdigest()
    fid = _upload(laptop, payload, "crash.xlsx").json()["file_id"]

    # A flag rather than `monkeypatch.undo()`: pytest hands one monkeypatch
    # object to the whole test, and conftest's `_isolate_state` applied its
    # production-isolation patches to that same object — undoing here would
    # point `_UPLOAD_DIR` and `DB_PATH` back at the real ones mid-test.
    real_forget, crashing = main._forget_blob, {"on": True}

    def _forget(sha: str) -> None:
        if crashing["on"]:
            raise OSError("power cut")
        real_forget(sha)

    monkeypatch.setattr(main, "_forget_blob", _forget)
    r = laptop.request("DELETE", f"/files/{fid}")
    assert r.status_code == 200, (
        "the delete SUCCEEDED — the row is gone and the file is unreachable. What "
        "failed is reclaiming the space. A 500 would tell the user their delete "
        "did not happen when it did, and invite them to retry a settled thing")
    assert r.json()["bytes_freed"] == 0, "nothing was freed, so do not claim it was"
    assert conversations.upload_row(fid) is None, "the row is gone — committed"
    assert uploads_store.blob_path(root, sha).is_file(), "the bytes leaked, which is the safe way"
    assert conversations.gc_pending() == [sha], "…and the leak is findable"

    crashing["on"] = False
    main._drain_blob_gc()
    assert not uploads_store.blob_path(root, sha).exists()
    assert conversations.gc_pending() == []


def test_a_resurrected_blob_survives_the_sweeper(laptop):
    """Between COMMIT and unlink, a concurrent upload of the same bytes inserts
    a row.  That upload must not find its file gone, so the sweeper re-checks
    the refcount under the write lock rather than trusting the queue."""
    root = main._UPLOAD_DIR
    payload = _xlsx(b"resurrection")
    sha = hashlib.sha256(payload).hexdigest()
    first = _upload(laptop, payload, "r.xlsx").json()["file_id"]

    res = conversations.delete_upload(first, "local")
    assert res["orphaned"] is True
    assert conversations.gc_pending() == [sha]

    # …and now someone uploads the same workbook again, before the sweep runs.
    second = _upload(laptop, payload, "r.xlsx").json()["file_id"]
    assert conversations.uploads_with_sha(sha) == 1

    main._drain_blob_gc()
    assert uploads_store.blob_path(root, sha).is_file(), "the sweeper collected a live blob"
    assert laptop.get(f"/files/{second}/download").status_code == 200
    assert conversations.gc_pending() == []


def test_delete_refuses_while_a_project_stands_on_the_file(laptop, monkeypatch):
    """A project's identity IS the fingerprint of its members' shas, so removing
    a member re-identifies it.  Recomputing that belongs to ``phpp_projects``;
    refusing, by name, loses nothing and leaves no project pointing at a file
    that is not there."""
    from app import phpp_projects
    fid = _upload(laptop, _xlsx(b"in a project"), "Casa.xlsx").json()["file_id"]
    monkeypatch.setattr(
        main, "_projects_holding",
        lambda owner, f: [{"id": "p1", "name": "Casa Flora"}] if f == fid else [])

    r = laptop.request("DELETE", f"/files/{fid}")
    assert r.status_code == 409
    assert "Casa Flora" in r.json()["detail"]
    assert conversations.upload_row(fid) is not None
    assert main._uploaded_path(fid, "local") is not None
    assert phpp_projects is not None  # imported to name the module this defers to


def test_the_download_returns_the_name_the_user_uploaded(laptop):
    """It used to return ``{file_id}_{filename}``.  The evidence that somebody
    then re-uploaded the result is on the real machine: an upload named
    ``3a8cd29d…_9c52a23b…_034_PHPP_EN_V10.6_…FloraWindows.xlsx``."""
    fid = _upload(laptop, _xlsx(b"named"), "Casa Flora.xlsx").json()["file_id"]
    r = laptop.get(f"/files/{fid}/download")
    assert r.status_code == 200
    disposition = r.headers.get("content-disposition", "")
    assert fid not in disposition
    assert "Casa%20Flora.xlsx" in disposition, disposition


def test_the_listing_shows_only_your_own_uploads_and_never_the_sha(tailnet):
    a = _upload(tailnet, _xlsx(b"a"), "a.xlsx", ALVARO).json()["file_id"]
    b = _upload(tailnet, _xlsx(b"b"), "b.xlsx", CLIENT).json()["file_id"]

    mine = tailnet.get("/uploads", headers=_as(ALVARO)).json()
    ids = {row["file_id"] for row in mine}
    assert a in ids and b not in ids
    assert all("content_sha" not in row for row in mine)
    assert all(row["size_bytes"] > 0 for row in mine)


# ══ the migration ════════════════════════════════════════════════════════════
#
# Run against a synthetic upload directory shaped like the measured one:
# duplicate shas, rows whose ``content_sha`` is '', files with no row at all,
# and orphan rows pointing at files that are gone.

def _legacy_dir(tmp_path: Path) -> tuple[Path, str, dict]:
    root = tmp_path / "legacy_uploads"
    root.mkdir()
    db = str(tmp_path / "legacy.sqlite3")
    payload = _xlsx(b"FloraWindows")
    other = _xlsx(b"AKTUELL")
    ids = {
        "dup_a": "a" * 32, "dup_b": "b" * 32, "dup_c": "c" * 32,
        "unrowed": "d" * 32, "blank_sha": "e" * 32, "other": "f" * 32,
    }
    (root / f"{ids['dup_a']}_Flora.xlsx").write_bytes(payload)
    (root / f"{ids['dup_b']}_Flora.xlsx").write_bytes(payload)
    (root / f"{ids['dup_c']}_Flora.xlsx").write_bytes(payload)
    (root / f"{ids['unrowed']}_Flora.xlsx").write_bytes(payload)
    (root / f"{ids['blank_sha']}_Flora.xlsx").write_bytes(payload)
    (root / f"{ids['other']}_AKTUELL.xlsx").write_bytes(other)

    conn = sqlite3.connect(db)
    conn.execute("""CREATE TABLE uploads (
        file_id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '',
        filename TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
        content_sha TEXT NOT NULL DEFAULT '', size_bytes INTEGER NOT NULL DEFAULT 0)""")
    sha = hashlib.sha256(payload).hexdigest()
    rows = [
        (ids["dup_a"], "local", "Flora.xlsx", 1.0, sha, len(payload)),
        (ids["dup_b"], "local", "Flora.xlsx", 2.0, sha, len(payload)),
        (ids["dup_c"], "local", "Flora.xlsx", 3.0, "", 0),
        (ids["blank_sha"], "local", "Flora.xlsx", 4.0, "", 0),
        (ids["other"], "local", "AKTUELL.xlsx", 5.0, "", 0),
        ("9" * 32, "local", "note.txt", 6.0, "", 0),          # orphan: no file
    ]
    conn.executemany("INSERT INTO uploads VALUES (?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return root, db, {"ids": ids, "sha": sha, "payload": payload, "other": other}


def _run_migration(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(MIGRATION), *args],
                          capture_output=True, text=True)


@pytest.mark.skipif(not MIGRATION.exists(), reason="migration script not present")
def test_the_migration_dedupes_verifies_and_is_idempotent(tmp_path):
    root, db, f = _legacy_dir(tmp_path)
    before = uploads_store.disk_usage(root)
    assert before["visible_files"] == 6
    assert before["actual_bytes"] == before["apparent_bytes"], "no sharing yet"

    r1 = _run_migration("--root", str(root), "--db", db, "--adopt-owner", "local",
                        "--reclaim")
    assert r1.returncode == 0, r1.stdout + r1.stderr

    after = uploads_store.disk_usage(root)
    assert after["visible_files"] == 6, "every original still has its name"
    assert after["blobs"] == 2
    assert after["actual_bytes"] == len(f["payload"]) + len(f["other"]), \
        "five copies of one workbook now cost one"

    # every name still reads back the right bytes
    for fid in f["ids"].values():
        p = next(root.glob(f"{fid}_*"))
        assert hashlib.sha256(p.read_bytes()).hexdigest() in (
            f["sha"], hashlib.sha256(f["other"]).hexdigest())

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = {r["file_id"]: dict(r) for r in conn.execute("SELECT * FROM uploads")}
    conn.close()
    assert rows[f["ids"]["dup_c"]]["content_sha"] == f["sha"], "a blank sha is filled in"
    assert rows[f["ids"]["blank_sha"]]["size_bytes"] == len(f["payload"])
    assert f["ids"]["unrowed"] in rows, "a file with no row is adopted"
    assert rows[f["ids"]["unrowed"]]["owner"] == "local"
    assert "9" * 32 in rows, "an orphan row is history, not garbage — it stays"

    # idempotent
    r2 = _run_migration("--root", str(root), "--db", db, "--adopt-owner", "local",
                        "--reclaim")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert uploads_store.disk_usage(root) == after


@pytest.mark.skipif(not MIGRATION.exists(), reason="migration script not present")
def test_the_migration_refuses_to_reclaim_when_a_blob_does_not_verify(tmp_path):
    """Corrupt a blob after ingest.  Phase 2 must fail and Phase 3 must not run —
    the original is the only remaining copy of those bytes."""
    root, db, f = _legacy_dir(tmp_path)
    assert _run_migration("--root", str(root), "--db", db,
                          "--adopt-owner", "local").returncode == 0

    # Replace the blob rather than write through it: phase 1 creates a blob by
    # hard-linking an original, so writing through the shared inode would corrupt
    # the very originals this test is checking survive.  Unlink-then-write is
    # also the realistic shape of the fault — a half-written file under a name
    # that promises exactly which bytes it holds.
    blob = uploads_store.blob_path(root, f["sha"])
    _unlink(blob)
    blob.write_bytes(b"corrupted")

    r = _run_migration("--root", str(root), "--db", db, "--adopt-owner", "local",
                       "--reclaim")
    assert r.returncode != 0, r.stdout
    assert "verif" in (r.stdout + r.stderr).lower()
    for fid in f["ids"].values():
        p = next(root.glob(f"{fid}_*"))
        assert p.stat().st_size in (len(f["payload"]), len(f["other"])), \
            "no original was replaced by a blob that does not verify"


@pytest.mark.skipif(not MIGRATION.exists(), reason="migration script not present")
def test_the_migration_refuses_without_an_owner_when_a_header_is_configured(tmp_path, monkeypatch):
    """Once a header is configured ``owner`` is an email and ``local`` matches
    nobody, so adopting 68 unowned files to the default would make them readable
    by no one.  The flag has to be typed."""
    root, db, _ = _legacy_dir(tmp_path)
    env = dict(os.environ, PLATFORM_OWNER_HEADER=HEADER)
    r = subprocess.run([sys.executable, str(MIGRATION), "--root", str(root), "--db", db],
                       capture_output=True, text=True, env=env)
    assert r.returncode != 0
    assert "--adopt-owner" in r.stdout + r.stderr


@pytest.mark.skipif(not MIGRATION.exists(), reason="migration script not present")
def test_a_dry_run_writes_nothing(tmp_path):
    root, db, _ = _legacy_dir(tmp_path)
    before = uploads_store.disk_usage(root)
    r = _run_migration("--root", str(root), "--db", db, "--adopt-owner", "local",
                       "--dry-run", "--reclaim")
    assert r.returncode == 0, r.stdout + r.stderr
    assert uploads_store.disk_usage(root) == before
    assert not uploads_store.blob_dir(root).exists()


# ══ the cutover: re-owning every row when the identity header is switched on ══
#
# Measured on the live database on 2026-08-24, with PLATFORM_OWNER_HEADER still empty:
#
#     uploads 611 · conversations 371 · projects_phpp 5      all owned "local"
#
# ``identity.owner_of`` returns ``settings.DEFAULT_OWNER`` only while no header is
# configured.  The moment ``PLATFORM_OWNER_HEADER`` names the header the authenticating
# proxy injects it returns Alvaro's verified address instead, ``_owner_clause``
# filters all 371 conversations out of every listing and ``_uploaded_path``
# returns None for every
# workbook.  Nothing is deleted; it simply all disappears, on the morning the
# platform is first shown to a second person.
#
# Drilled against a WAL-consistent copy of the production database before these
# tests were written.  Read as the new owner WITHOUT the remap: 0 uploads, 0
# conversations, 0 projects.  With it: 89 uploads, 371 conversations, 5 projects —
# and the sha256 of the sorted id lists is identical to the pre-remap read under
# "local" (ee9df0fcaebdd2fe / f9a0676719fd2744 / 2c54003eab480da0), so it is the
# same rows and not merely the same count.  Every one of the 20 tables kept its
# row count and five content digests were byte-identical either side.

REMAP = REPO / "ai-svc" / "scripts" / "remap_owner.py"

TAILNET_OWNER = "user-319257@example.com"


def _run_remap(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(REMAP), *args],
                          capture_output=True, text=True)


def _owned_db(tmp_path: Path, *, extra_project_for: str = "") -> tuple[str, dict]:
    """A database shaped like production: the three owner-scoped tables, the
    ``UNIQUE(owner, fingerprint)`` constraint, and a table with no owner at all
    (which must come through untouched)."""
    db = str(tmp_path / "cutover.sqlite3")
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE uploads (
            file_id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '',
            filename TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
            content_sha TEXT NOT NULL DEFAULT '', size_bytes INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, owner TEXT NOT NULL DEFAULT '', project_id TEXT);
        CREATE TABLE projects_phpp (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
            fingerprint TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
            UNIQUE(owner, fingerprint));
        CREATE TABLE project_files (
            project_id TEXT NOT NULL, file_id TEXT NOT NULL, content_sha TEXT NOT NULL,
            filename TEXT NOT NULL DEFAULT '', added_at REAL NOT NULL,
            PRIMARY KEY (project_id, file_id));
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL);
    """)
    conn.executemany("INSERT INTO uploads VALUES (?,?,?,?,?,?)",
                     [(f"{i:032x}", "local", f"w{i}.xlsx", 1.0, f"{i:064x}", 10)
                      for i in range(7)])
    conn.executemany("INSERT INTO conversations VALUES (?,?,?,?,?,?)",
                     [(f"c{i:011x}", f"thread {i}", 1.0, 2.0, "local", "p-old")
                      for i in range(4)])
    conn.execute("INSERT INTO projects_phpp VALUES ('p-old','local','Casa','FP',1.0,2.0)")
    conn.execute("INSERT INTO project_files VALUES ('p-old','%032x','sha','w0.xlsx',1.0)"
                 % 0)
    conn.executemany("INSERT INTO messages VALUES (?,?,?)",
                     [(f"m{i}", "c00000000000", "user") for i in range(3)])
    if extra_project_for:
        # The collision: NEW already has a project on the same fingerprint.
        conn.execute("INSERT INTO projects_phpp VALUES ('p-new',?,'Casa','FP',3.0,4.0)",
                     (extra_project_for,))
        conn.execute("INSERT INTO project_files VALUES "
                     "('p-new','%032x','sha','w0.xlsx',3.0)" % 0)
    conn.commit()
    conn.close()
    return db, {"uploads": 7, "conversations": 4, "projects_phpp": 1}


def _census(db: str) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out = {}
        for t in ("uploads", "conversations", "projects_phpp", "project_files", "messages"):
            out[f"n_{t}"] = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("uploads", "conversations", "projects_phpp"):
            out[f"owners_{t}"] = dict(conn.execute(
                f"SELECT owner, COUNT(*) FROM {t} GROUP BY owner"))
        out["upload_ids"] = [r[0] for r in conn.execute(
            "SELECT file_id FROM uploads ORDER BY file_id")]
        out["conv_ids"] = [r[0] for r in conn.execute(
            "SELECT id FROM conversations ORDER BY id")]
        return out
    finally:
        conn.close()


def test_the_remap_normalises_an_owner_exactly_as_identity_does():
    """The script carries its own two-line copy of ``identity.normalise`` so it
    can run against a database copy with no venv and no app on the path.  A copy
    that drifts is a copy that writes an owner no request will ever match, so the
    two are pinned together here rather than left to be noticed at cutover."""
    sys.path.insert(0, str(REMAP.parent))
    try:
        import remap_owner
    finally:
        sys.path.pop(0)
    from app import identity
    for probe in ("local", "user@example.com", "  spaced  ", "", None,
                  "user-d8153e@example.com", "x" * 400):
        assert remap_owner.normalise(probe) == identity.normalise(probe), probe


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_a_remap_dry_run_is_the_default_and_writes_nothing(tmp_path):
    db, _ = _owned_db(tmp_path)
    before = _census(db)
    r = _run_remap("--db", db, "local", TAILNET_OWNER)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "DRY RUN" in r.stdout
    assert "12 row(s) would be re-owned" in r.stdout
    assert _census(db) == before
    assert not list(Path(tmp_path).glob("*.bak")), "a dry run takes no backup either"


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_the_remap_re_owns_every_owner_scoped_table_and_loses_nothing(tmp_path):
    db, _ = _owned_db(tmp_path)
    before = _census(db)

    r = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr

    after = _census(db)
    for t in ("uploads", "conversations", "projects_phpp", "project_files", "messages"):
        assert after[f"n_{t}"] == before[f"n_{t}"], f"{t} changed row count"
    assert after["upload_ids"] == before["upload_ids"], "the same uploads, not just as many"
    assert after["conv_ids"] == before["conv_ids"]
    for t in ("uploads", "conversations", "projects_phpp"):
        assert after[f"owners_{t}"] == {TAILNET_OWNER: before[f"owners_{t}"]["local"]}, t

    # idempotent: a second run finds nothing and writes nothing, backup included
    backups = sorted(Path(tmp_path).glob("*.bak"))
    assert len(backups) == 1
    r2 = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes")
    assert r2.returncode == 0
    assert "Nothing to do" in r2.stdout
    assert sorted(Path(tmp_path).glob("*.bak")) == backups


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_the_backup_holds_the_state_before_the_change(tmp_path):
    """A backup that is taken after the write, or that misses the WAL, is not a
    rollback.  ``Connection.backup`` is used precisely because the live database
    runs in WAL mode — a ``cp`` of the ``.sqlite3`` file would have left the last
    committed rows behind."""
    db, _ = _owned_db(tmp_path)
    assert _run_remap("--db", db, "local", TAILNET_OWNER, "--apply",
                      "--yes").returncode == 0
    bak = next(iter(Path(tmp_path).glob("*.bak")))
    assert _census(str(bak))["owners_uploads"] == {"local": 7}
    assert _census(db)["owners_uploads"] == {TAILNET_OWNER: 7}


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_the_remap_refuses_when_it_cannot_back_the_database_up(tmp_path):
    db, _ = _owned_db(tmp_path)
    before = _census(db)
    # A backup destination whose PARENT is a file, not a directory — so
    # `make_backup`'s `dest.parent.mkdir` raises and the refusal is reached.
    # The literal "/dev/null/not-a-directory/x.bak" that stood here injects that
    # fault only on POSIX; on Windows it is an ordinary drive-relative path, the
    # backup SUCCEEDED, the remap ran, and the run left a stray tree at
    # C:\dev\null\.  A fault that is not injected does not test a refusal.
    not_a_directory = tmp_path / "not-a-directory"
    not_a_directory.write_bytes(b"")
    r = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes",
                   "--backup", str(not_a_directory / "x.bak"))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "could not back up" in r.stderr
    assert _census(db) == before, "nothing may move when the backup failed"


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_a_unique_owner_fingerprint_collision_is_refused_before_anything_is_written(tmp_path):
    """``projects_phpp`` is ``UNIQUE(owner, fingerprint)``.  If the new owner
    already has a project on the same workbooks, the UPDATE aborts the whole
    transaction — so the collision is found first and named, not discovered by
    SQLite half way through."""
    db, _ = _owned_db(tmp_path, extra_project_for=TAILNET_OWNER)
    before = _census(db)
    r = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "collision" in r.stdout
    assert "fingerprint" in r.stdout
    assert _census(db) == before


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_merge_projects_folds_the_old_project_into_the_new_one(tmp_path):
    """Same fingerprint means the same set of workbooks — literally the sha256 of
    their content hashes — so the two rows are one building reached twice.  The
    conversations that hung off the old project must follow it, or the merge is a
    quieter way of losing them."""
    db, _ = _owned_db(tmp_path, extra_project_for=TAILNET_OWNER)
    r = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes",
                   "--merge-projects")
    assert r.returncode == 0, r.stdout + r.stderr
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        projects = list(conn.execute("SELECT id, owner FROM projects_phpp"))
        assert projects == [("p-new", TAILNET_OWNER)], "one project survives, the new one"
        assert conn.execute("SELECT COUNT(*) FROM conversations WHERE project_id='p-new'"
                            ).fetchone()[0] == 4, "every conversation followed the merge"
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM project_files WHERE project_id='p-old'"
                            ).fetchone()[0] == 0, "no orphaned member rows"
    finally:
        conn.close()


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_the_owner_tables_are_discovered_not_hard_coded(tmp_path):
    """Three of the 20 tables carry an ``owner`` column today.  A fourth added
    later must be re-owned by the same run rather than silently skipped, so the
    set is read from ``PRAGMA table_info`` at run time and the ones this script
    did not know about are called out in the output."""
    db, _ = _owned_db(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE shares (id TEXT PRIMARY KEY, owner TEXT NOT NULL)")
    conn.execute("INSERT INTO shares VALUES ('s1','local')")
    conn.commit()
    conn.close()

    r = _run_remap("--db", db, "local", TAILNET_OWNER, "--apply", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NEW since this script was written: shares" in r.stdout
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT owner FROM shares").fetchone()[0] == TAILNET_OWNER
    finally:
        conn.close()


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_assert_empty_is_the_check_a_runbook_can_fail_on(tmp_path):
    """``verify.sh`` needs a question with an exit code: is any row still owned by
    the pre-cutover default while a header is configured?"""
    db, _ = _owned_db(tmp_path)
    r = _run_remap("--db", db, "--assert-empty", "local")
    assert r.returncode == 5
    assert "still owned by 'local'" in r.stderr
    assert _run_remap("--db", db, "local", TAILNET_OWNER, "--apply",
                      "--yes").returncode == 0
    r2 = _run_remap("--db", db, "--assert-empty", "local")
    assert r2.returncode == 0, r2.stdout + r2.stderr


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_a_remap_into_the_anonymous_bucket_is_refused(tmp_path):
    """``identity.ANONYMOUS`` is where a request the platform could not attribute
    lands.  Moving 611 real workbooks into it would make them readable by every
    unattributed caller at once."""
    db, _ = _owned_db(tmp_path)
    before = _census(db)
    r = _run_remap("--db", db, "local", "anonymous", "--apply", "--yes")
    assert r.returncode == 1
    assert "anonymous" in r.stderr
    assert _census(db) == before


@pytest.mark.skipif(not REMAP.exists(), reason="remap script not present")
def test_the_cutover_restores_what_switching_the_header_on_would_have_hidden(
        laptop, tmp_path, monkeypatch):
    """The whole thing, end to end, through the routes the UI calls.

    Upload and converse as this Mac does today (no header, owner ``local``), then
    switch the header on the way ``docs/deployment.md`` instructs.  Before the
    remap the workbook 404s and the sidebar is empty — the measured cutover-day
    failure.  After it, both come back.
    """
    payload = _xlsx(b"cutover")
    fid = _upload(laptop, payload, "Casa.xlsx").json()["file_id"]
    conversations.create(title="Casa Vaquero", owner="local")
    assert laptop.get(f"/files/{fid}/download").status_code == 200

    # the runbook's step 2.1, with no re-owning: the platform looks empty
    monkeypatch.setattr(settings, "OWNER_HEADER", HEADER)
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    tailnet = TestClient(main.app)
    assert tailnet.get(f"/files/{fid}/download", headers=_as(ALVARO)).status_code == 404
    assert tailnet.get("/conversations", headers=_as(ALVARO)).json() == []

    r = _run_remap("--db", settings.DB_PATH, "local", ALVARO, "--apply", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr

    got = tailnet.get(f"/files/{fid}/download", headers=_as(ALVARO))
    assert got.status_code == 200
    assert hashlib.sha256(got.content).hexdigest() == hashlib.sha256(payload).hexdigest()
    titles = [c["title"] for c in tailnet.get("/conversations", headers=_as(ALVARO)).json()]
    assert "Casa Vaquero" in titles
    # and it is still nobody else's
    assert tailnet.get(f"/files/{fid}/download", headers=_as(CLIENT)).status_code == 404


# ── the reference the registry cannot see ────────────────────────────────────

def test_a_blob_with_another_name_is_never_unlinked(tmp_path):
    """`gc_claim` counts `WHERE content_sha = ?`, and 395 live rows carry a
    BLANK content_sha. A sibling naming the same bytes is invisible to that
    query, so `gc_claim` can say "collect it" while a real reference stands.
    `forget` refuses on the one fact the registry cannot state: the inode still
    has another name."""
    body = b"PK\x03\x04 two names, one inode"
    sha = uploads_store.sha256_bytes(body)
    uploads_store.put_bytes(tmp_path, body, sha)
    blob = uploads_store.blob_path(tmp_path, sha)
    assert blob.is_file()

    sibling = tmp_path / "deadbeef_theirs.xlsx"
    os.link(blob, sibling)                       # what `materialise` does
    assert blob.stat().st_nlink == 2

    assert uploads_store.forget(tmp_path, sha) is False
    assert blob.is_file(), "the blob was unlinked with a name still on it"
    assert sibling.read_bytes() == body

    _unlink(sibling)                             # the last name goes…
    assert uploads_store.forget(tmp_path, sha) is True   # …now it may be collected
    assert not blob.exists()
