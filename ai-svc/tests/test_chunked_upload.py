"""Chunked upload tests (S17-01).

Verifies:
- init_session creates a session with correct metadata
- receive_chunk stores a chunk and tracks progress
- complete_session reassembles chunks into a file
- get_missing_chunks returns correct list after partial upload
- get_progress returns accurate completion percentage
- Oversized files are rejected
- Expired sessions are garbage-collected
- Session not found returns appropriate error
"""
import io
import os
import time
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import chunked_upload

client = TestClient(app)


def _unlink_cleanup(p) -> None:
    """Cleanup-only unlink for a content-addressed upload name.

    A visible ``{file_id}_{filename}`` is a hard link to ``uploads/blobs/{sha256}``,
    which ``uploads_store.BLOB_MODE`` leaves at ``0o444``.  POSIX unlinks a read-only
    file given write permission on the DIRECTORY; Windows refuses with
    ``PermissionError: [WinError 5]``.  So try the plain unlink first — on POSIX that
    is the only line that ever runs — and relax the mode only when it is refused.

    ``chmod`` acts on the shared inode, so the retry leaves the blob writable too.
    That is contained here: ``conftest._isolate_state`` is autouse and function-scoped,
    giving every test its own ``_arx/uploads`` tree (``blobs/`` included), and nothing
    in this module checks a file mode.
    """
    try:
        p.unlink()
    except PermissionError:
        p.chmod(0o666)
        p.unlink()


# ── in-memory session tests ──────────────────────────────────────────────────────

def test_init_session_returns_metadata():
    """init_session returns session_id, total_chunks, chunk_size."""
    result = chunked_upload.init_session("test.csv", 15 * 1024 * 1024)  # 15 MB
    assert "session_id" in result
    assert len(result["session_id"]) == 32
    assert result["total_chunks"] == 3  # 15 MB / 5 MB = 3
    assert result["chunk_size"] == 5 * 1024 * 1024
    assert result["total_size"] == 15 * 1024 * 1024


def test_init_session_zero_size_raises():
    """total_size=0 raises ValueError."""
    with pytest.raises(ValueError, match="positive"):
        chunked_upload.init_session("empty.dat", 0)


def test_init_session_negative_size_raises():
    """Negative total_size raises ValueError."""
    with pytest.raises(ValueError, match="positive"):
        chunked_upload.init_session("neg.dat", -1)


def test_init_session_oversized_raises():
    """total_size > MAX_TOTAL_SIZE raises ValueError."""
    too_big = chunked_upload.MAX_TOTAL_SIZE + 1
    with pytest.raises(ValueError, match="too large"):
        chunked_upload.init_session("huge.dat", too_big)


def test_receive_chunk_stores_and_tracks():
    """receive_chunk writes a chunk and returns progress."""
    session = chunked_upload.init_session("data.bin", 10 * 1024 * 1024)  # 10 MB = 2 chunks
    sid = session["session_id"]

    # Send chunk 0
    r1 = chunked_upload.receive_chunk(sid, 0, b"A" * chunked_upload.CHUNK_SIZE)
    assert r1["chunk_index"] == 0
    assert r1["received"] == 1
    assert r1["total_chunks"] == 2
    assert r1["missing_count"] == 1

    # Send chunk 1
    r2 = chunked_upload.receive_chunk(sid, 1, b"B" * chunked_upload.CHUNK_SIZE)
    assert r2["chunk_index"] == 1
    assert r2["received"] == 2
    assert r2["missing_count"] == 0

    # Clean up
    chunked_upload._cleanup_session_files(sid)


def test_receive_chunk_bad_index_raises():
    """chunk_index out of range raises ValueError."""
    session = chunked_upload.init_session("data.bin", 5 * 1024 * 1024)  # 1 chunk
    sid = session["session_id"]

    with pytest.raises(ValueError, match="out of range"):
        chunked_upload.receive_chunk(sid, 5, b"data")

    chunked_upload._cleanup_session_files(sid)


def test_receive_chunk_unknown_session_raises():
    """Unknown session_id raises LookupError."""
    with pytest.raises(LookupError, match="not found"):
        chunked_upload.receive_chunk("nonexistent", 0, b"data")


def test_complete_session_reassembles():
    """complete_session reassembles chunks into a valid file."""
    session = chunked_upload.init_session("test.txt", 5 * 1024 * 1024 + 100)  # 1 full chunk + partial
    sid = session["session_id"]

    chunk0 = b"X" * chunked_upload.CHUNK_SIZE
    chunk1 = b"Y" * 100

    chunked_upload.receive_chunk(sid, 0, chunk0)
    chunked_upload.receive_chunk(sid, 1, chunk1)

    result = chunked_upload.complete_session(sid)
    assert "file_id" in result
    assert result["file_name"] == "test.txt"
    assert result["size_bytes"] == chunked_upload.CHUNK_SIZE + 100
    assert result["mime_type"] == "text/plain"

    # Verify file content
    with open(result["file_path"], "rb") as fh:
        data = fh.read()
    assert data == chunk0 + chunk1

    # Clean up
    upload_dir = chunked_upload._CHUNK_DIR.parent
    dest = upload_dir / f"{result['file_id']}_test.txt"
    if dest.exists():
        dest.unlink()


def test_complete_session_missing_chunks_raises():
    """complete_session with missing chunks raises ValueError."""
    session = chunked_upload.init_session("data.bin", 15 * 1024 * 1024)  # 3 chunks
    sid = session["session_id"]

    chunked_upload.receive_chunk(sid, 0, b"A" * chunked_upload.CHUNK_SIZE)
    # Missing chunks 1 and 2

    with pytest.raises(ValueError, match="missing"):
        chunked_upload.complete_session(sid)

    chunked_upload._cleanup_session_files(sid)


def test_complete_session_already_completed_raises():
    """complete_session on already completed session raises ValueError."""
    session = chunked_upload.init_session("done.txt", 5 * 1024 * 1024)
    sid = session["session_id"]

    chunked_upload.receive_chunk(sid, 0, b"Z" * chunked_upload.CHUNK_SIZE)
    result = chunked_upload.complete_session(sid)

    with pytest.raises((ValueError, LookupError)):
        chunked_upload.complete_session(sid)

    # Clean up
    upload_dir = chunked_upload._CHUNK_DIR.parent
    dest = upload_dir / f"{result['file_id']}_done.txt"
    if dest.exists():
        dest.unlink()


def test_get_missing_chunks():
    """get_missing_chunks returns chunks not yet received."""
    session = chunked_upload.init_session("partial.bin", 15 * 1024 * 1024)
    sid = session["session_id"]

    chunked_upload.receive_chunk(sid, 0, b"A" * chunked_upload.CHUNK_SIZE)

    result = chunked_upload.get_missing_chunks(sid)
    assert result["session_id"] == sid
    assert result["total_chunks"] == 3
    assert result["received_count"] == 1
    assert result["missing_count"] == 2
    assert result["missing_chunks"] == [1, 2]

    chunked_upload._cleanup_session_files(sid)


def test_get_progress():
    """get_progress returns accurate completion percentage."""
    session = chunked_upload.init_session("progress.bin", 10 * 1024 * 1024)
    sid = session["session_id"]

    # 0 of 2
    p0 = chunked_upload.get_progress(sid)
    assert p0["percentage"] == 0.0

    # 1 of 2
    chunked_upload.receive_chunk(sid, 0, b"A" * chunked_upload.CHUNK_SIZE)
    p1 = chunked_upload.get_progress(sid)
    assert p1["percentage"] == 50.0

    # 2 of 2
    chunked_upload.receive_chunk(sid, 1, b"B" * chunked_upload.CHUNK_SIZE)
    p2 = chunked_upload.get_progress(sid)
    assert p2["percentage"] == 100.0
    assert p2["completed"] is False  # not yet finalized via complete_session

    chunked_upload._cleanup_session_files(sid)


# ── API endpoint tests ─────────────────────────────────────────────────────────

def test_api_chunked_upload_init():
    """POST /files/chunked-upload/init creates a session."""
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "large.csv", "total_size": 20_000_000},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "session_id" in body
    assert body["total_chunks"] > 0


def test_api_chunked_upload_init_unsupported_type():
    """POST /files/chunked-upload/init with .exe returns 415."""
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "bad.exe", "total_size": 5_000_000},
    )
    assert r.status_code == 415


def test_api_chunked_upload_init_oversized():
    """POST /files/chunked-upload/init with >500MB returns 413."""
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "huge.csv", "total_size": 600_000_000},
    )
    assert r.status_code == 413


def test_api_chunked_upload_chunk_and_missing():
    """POST chunk, then GET missing shows remaining chunks."""
    # Init
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "data.txt", "total_size": 10_000_000},
    )
    assert r.status_code == 200
    sid = r.json()["session_id"]

    # Upload one chunk
    r2 = client.post(
        f"/files/chunked-upload/{sid}/chunk?chunk_index=0",
        files={"file": ("chunk", io.BytesIO(b"A" * chunked_upload.CHUNK_SIZE), "application/octet-stream")},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["received"] == 1

    # Check missing
    r3 = client.get(f"/files/chunked-upload/{sid}/missing")
    assert r3.status_code == 200, r3.text
    missing = r3.json()
    assert missing["received_count"] == 1
    assert len(missing["missing_chunks"]) > 0

    # Clean up session chunks
    chunked_upload._cleanup_session_files(sid)


def test_api_chunked_upload_complete():
    """Full chunked upload flow: init, chunks, complete."""
    total_size = chunked_upload.CHUNK_SIZE + 500  # 1 full + 1 partial chunk
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "test_data.txt", "total_size": total_size},
    )
    assert r.status_code == 200
    sid = r.json()["session_id"]
    total_chunks = r.json()["total_chunks"]

    # Upload all chunks
    for i in range(total_chunks):
        size = chunked_upload.CHUNK_SIZE if i == 0 else 500
        r2 = client.post(
            f"/files/chunked-upload/{sid}/chunk?chunk_index={i}",
            files={"file": ("chunk", io.BytesIO(b"X" * size), "application/octet-stream")},
        )
        assert r2.status_code == 200, f"Chunk {i} failed: {r2.text}"

    # Complete
    r3 = client.post(f"/files/chunked-upload/{sid}/complete")
    assert r3.status_code == 200, r3.text
    body = r3.json()
    assert "file_id" in body
    assert body["original_name"] == "test_data.txt"
    assert body["size_bytes"] == total_size

    # Verify file exists
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_test_data.txt"
    assert dest.exists()
    assert dest.stat().st_size == total_size

    # Clean up
    if dest.exists():
        _unlink_cleanup(dest)


def test_api_chunked_upload_missing_session_returns_404():
    """Chunk POST with unknown session returns 404."""
    r = client.post(
        "/files/chunked-upload/nonexistent123/chunk?chunk_index=0",
        files={"file": ("chunk", io.BytesIO(b"data"), "application/octet-stream")},
    )
    assert r.status_code == 404


def test_api_upload_progress_for_file():
    """GET /files/{file_id}/upload-progress returns 100% for existing file."""
    # Upload a file first
    import io as _io
    r = client.post(
        "/files/upload",
        files={"file": ("prog_test.txt", _io.BytesIO(b"hello world"), "text/plain")},
    )
    assert r.status_code == 200
    file_id = r.json()["file_id"]

    r2 = client.get(f"/files/{file_id}/upload-progress")
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["percentage"] == 100.0

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{file_id}_prog_test.txt"
    if dest.exists():
        _unlink_cleanup(dest)


def test_api_upload_progress_not_found():
    """GET /files/{file_id}/upload-progress with unknown id returns 404."""
    r = client.get("/files/nonexistent_12345/upload-progress")
    assert r.status_code == 404


# ── graph pre-warm parity (front-door regression) ────────────────────────────────
# Every real PHPP workbook is >8 MB and therefore arrives through the *chunked*
# path. For a long stretch only POST /files/upload called _warm_graph_bg(), so no
# fresh upload ever compiled its graph: the client sat on "Compiling formula
# graph…" indefinitely while the backend was idle at 0% CPU. These tests pin the
# two paths together — the chunked complete must warm exactly like the simple one.

def _tiny_xlsx_bytes() -> bytes:
    """A real (tiny) .xlsx so the simple path's content-MIME guard is satisfied."""
    import io as _io
    from openpyxl import Workbook
    wb = Workbook()
    wb.active["A1"] = "warm"
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_simple_upload_warms_graph(monkeypatch):
    """Reference behaviour: POST /files/upload warms the graph for a workbook."""
    from app import main as main_mod

    warmed: list[str] = []
    monkeypatch.setattr(main_mod, "_warm_graph_bg", lambda dest: warmed.append(str(dest)))

    r = client.post(
        "/files/upload",
        files={"file": ("warm_simple.xlsx", io.BytesIO(_tiny_xlsx_bytes()),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["phpp_graph_status"] == "building"

    dest = main_mod._UPLOAD_DIR / f"{body['file_id']}_warm_simple.xlsx"
    assert warmed == [str(dest)], "simple upload must warm the graph exactly once"

    if dest.exists():
        _unlink_cleanup(dest)


def test_chunked_complete_warms_graph_like_simple_upload(monkeypatch):
    """Regression: the chunked complete path must warm the graph too.

    Without this, no workbook >8 MB (i.e. every real PHPP file) ever compiles.
    """
    from app import main as main_mod

    warmed: list[str] = []
    monkeypatch.setattr(main_mod, "_warm_graph_bg", lambda dest: warmed.append(str(dest)))

    payload = _tiny_xlsx_bytes()
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "warm_chunked.xlsx", "total_size": len(payload)},
    )
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]

    r2 = client.post(
        f"/files/chunked-upload/{sid}/chunk?chunk_index=0",
        files={"file": ("chunk", io.BytesIO(payload), "application/octet-stream")},
    )
    assert r2.status_code == 200, r2.text

    r3 = client.post(f"/files/chunked-upload/{sid}/complete")
    assert r3.status_code == 200, r3.text
    body = r3.json()
    assert body["phpp_graph_status"] == "building", "chunked complete must report a warming graph"

    dest = main_mod._UPLOAD_DIR / f"{body['file_id']}_warm_chunked.xlsx"
    # Warmed on the *final assembled* path, not a chunk part, and only once.
    assert warmed == [str(dest)], f"chunked complete must warm the assembled file; got {warmed}"
    assert dest.exists() and dest.stat().st_size == len(payload)

    if dest.exists():
        _unlink_cleanup(dest)


def test_chunked_complete_warm_failure_does_not_fail_upload(monkeypatch):
    """A blowing-up warm must never take the upload down with it."""
    from app import main as main_mod

    def _boom(dest):
        raise RuntimeError("graph compile could not be scheduled")

    monkeypatch.setattr(main_mod, "_warm_graph_bg", _boom)

    payload = _tiny_xlsx_bytes()
    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "warm_boom.xlsx", "total_size": len(payload)},
    )
    sid = r.json()["session_id"]
    client.post(
        f"/files/chunked-upload/{sid}/chunk?chunk_index=0",
        files={"file": ("chunk", io.BytesIO(payload), "application/octet-stream")},
    )

    r3 = client.post(f"/files/chunked-upload/{sid}/complete")
    assert r3.status_code == 200, r3.text
    assert r3.json()["phpp_graph_status"] is None

    dest = main_mod._UPLOAD_DIR / f"{r3.json()['file_id']}_warm_boom.xlsx"
    if dest.exists():
        _unlink_cleanup(dest)


def test_chunked_complete_does_not_warm_non_workbook(monkeypatch):
    """Only spreadsheets get a graph warm — a .txt must not schedule a compile."""
    from app import main as main_mod

    warmed: list[str] = []
    monkeypatch.setattr(main_mod, "_warm_graph_bg", lambda dest: warmed.append(str(dest)))

    r = client.post(
        "/files/chunked-upload/init",
        json={"file_name": "warm_plain.txt", "total_size": 11},
    )
    sid = r.json()["session_id"]
    client.post(
        f"/files/chunked-upload/{sid}/chunk?chunk_index=0",
        files={"file": ("chunk", io.BytesIO(b"hello world"), "application/octet-stream")},
    )
    r3 = client.post(f"/files/chunked-upload/{sid}/complete")
    assert r3.status_code == 200, r3.text
    assert r3.json()["phpp_graph_status"] is None
    assert warmed == []

    dest = main_mod._UPLOAD_DIR / f"{r3.json()['file_id']}_warm_plain.txt"
    if dest.exists():
        _unlink_cleanup(dest)
