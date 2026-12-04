"""
Chunked file upload — session tracking, reassembly, progress, resume.

Supports 100 MB+ files by accepting 5 MB chunks from the frontend, tracking
which chunks have been received, and reassembling on completion.  Interrupted
uploads can be resumed by querying missing chunks.

Sessions are tracked in an in-memory dict (production hardening: replace with
Redis for multi-worker deployments).  Chunk data is stored as individual files
on disk under ``data/uploads/chunks/``.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ── constants ────────────────────────────────────────────────────────────────────
CHUNK_SIZE = 5 * 1024 * 1024       # 5 MB per chunk
MAX_TOTAL_SIZE = 500 * 1024 * 1024  # 500 MB hard cap
SESSION_TTL_S = 3600               # 1 hour before session is garbage-collected
SESSION_GC_INTERVAL_S = 300        # run GC every 5 minutes

_CHUNK_DIR: Path = Path(__file__).resolve().parent.parent / "data" / "uploads" / "chunks"


# ── session model ────────────────────────────────────────────────────────────────

@dataclass
class ChunkSession:
    session_id: str
    file_name: str
    total_size: int               # declared total size in bytes
    total_chunks: int             # ceil(total_size / CHUNK_SIZE)
    chunk_size: int = CHUNK_SIZE
    chunks_received: set[int] = field(default_factory=set)
    created_at: float = field(default_factory=time.monotonic)
    completed: bool = False
    error: Optional[str] = None


# ── in-memory session store (thread-safe) ────────────────────────────────────────
_sessions: dict[str, ChunkSession] = {}
_lock = threading.Lock()
_gc_last_run: float = time.monotonic()


def _gc_sessions() -> None:
    """Remove expired sessions (older than SESSION_TTL_S)."""
    global _gc_last_run
    now = time.monotonic()
    if now - _gc_last_run < SESSION_GC_INTERVAL_S:
        return
    with _lock:
        expired = [
            sid for sid, s in _sessions.items()
            if now - s.created_at > SESSION_TTL_S
        ]
        for sid in expired:
            _cleanup_session_files(sid)
            del _sessions[sid]
    _gc_last_run = now


def _cleanup_session_files(session_id: str) -> None:
    """Remove all chunk files for a session."""
    _CHUNK_DIR.mkdir(parents=True, exist_ok=True)
    for f in _CHUNK_DIR.glob(f"{session_id}_chunk_*"):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass


# ── public API ───────────────────────────────────────────────────────────────────

def init_session(file_name: str, total_size: int) -> dict:
    """Create a new chunked upload session.

    Returns a dict with ``session_id``, ``total_chunks``, ``chunk_size``.
    Raises ``ValueError`` if *total_size* exceeds ``MAX_TOTAL_SIZE``.
    """
    if total_size <= 0:
        raise ValueError("total_size must be positive")
    if total_size > MAX_TOTAL_SIZE:
        raise ValueError(
            f"File too large ({total_size / 1024 / 1024:.1f} MB). "
            f"Maximum is {MAX_TOTAL_SIZE / 1024 / 1024:.0f} MB."
        )

    _gc_sessions()

    session_id = uuid.uuid4().hex
    total_chunks = (total_size + CHUNK_SIZE - 1) // CHUNK_SIZE

    session = ChunkSession(
        session_id=session_id,
        file_name=file_name,
        total_size=total_size,
        total_chunks=total_chunks,
        chunk_size=CHUNK_SIZE,
    )

    with _lock:
        _sessions[session_id] = session

    _CHUNK_DIR.mkdir(parents=True, exist_ok=True)

    return {
        "session_id": session_id,
        "total_chunks": total_chunks,
        "chunk_size": CHUNK_SIZE,
        "total_size": total_size,
    }


def receive_chunk(session_id: str, chunk_index: int, data: bytes) -> dict:
    """Store a single chunk for *session_id*.

    *chunk_index* is 0-based.  Returns ``{chunk_index, received, missing_count}``.
    Raises ``ValueError`` or ``LookupError``.
    """
    _gc_sessions()

    with _lock:
        session = _sessions.get(session_id)
        if session is None:
            raise LookupError(f"Session {session_id} not found or expired")
        if session.completed:
            raise ValueError("Session already completed")
        if chunk_index < 0 or chunk_index >= session.total_chunks:
            raise ValueError(
                f"chunk_index {chunk_index} out of range [0, {session.total_chunks - 1}]"
            )

        # Write chunk to disk
        chunk_path = _CHUNK_DIR / f"{session_id}_chunk_{chunk_index:06d}"
        chunk_path.write_bytes(data)

        session.chunks_received.add(chunk_index)

        received = len(session.chunks_received)
        missing = session.total_chunks - received

    return {
        "chunk_index": chunk_index,
        "received": received,
        "total_chunks": session.total_chunks,
        "missing_count": missing,
    }


def complete_session(session_id: str) -> dict:
    """Reassemble all chunks into the final file and clean up.

    Returns ``{file_id, file_name, file_path, size_bytes, mime_type}``.
    The reassembled file is written to ``data/uploads/{file_id}_{file_name}``.
    """
    _gc_sessions()

    with _lock:
        session = _sessions.get(session_id)
        if session is None:
            raise LookupError(f"Session {session_id} not found or expired")
        if session.completed:
            raise ValueError("Session already completed")

        expected = set(range(session.total_chunks))
        missing = sorted(expected - session.chunks_received)
        if missing:
            raise ValueError(
                f"Cannot complete: {len(missing)} chunk(s) missing: "
                f"{missing[:10]}{'...' if len(missing) > 10 else ''}"
            )

        session.completed = True

    # Reassemble outside the lock (file I/O can be slow)
    upload_dir = _CHUNK_DIR.parent  # data/uploads/
    file_id = uuid.uuid4().hex
    dest_path = upload_dir / f"{file_id}_{session.file_name}"

    try:
        with open(dest_path, "wb") as outf:
            for i in range(session.total_chunks):
                chunk_path = _CHUNK_DIR / f"{session_id}_chunk_{i:06d}"
                if not chunk_path.exists():
                    raise FileNotFoundError(f"Chunk file missing: {chunk_path}")
                outf.write(chunk_path.read_bytes())

        actual_size = dest_path.stat().st_size
    except Exception:
        # Clean up partial reassembly
        try:
            dest_path.unlink(missing_ok=True)
        except OSError:
            pass
        session.completed = False
        raise

    # Clean up chunk files
    _cleanup_session_files(session_id)

    # Remove session from memory
    with _lock:
        _sessions.pop(session_id, None)

    from . import file_processing

    return {
        "file_id": file_id,
        "file_name": session.file_name,
        "file_path": str(dest_path),
        "size_bytes": actual_size,
        "mime_type": file_processing.get_mime_type(session.file_name),
    }


def get_progress(session_id: str) -> dict:
    """Return progress info for *session_id*."""
    _gc_sessions()

    with _lock:
        session = _sessions.get(session_id)
        if session is None:
            raise LookupError(f"Session {session_id} not found or expired")

        received = len(session.chunks_received)
        total = session.total_chunks
        percentage = round(100.0 * received / total, 1) if total else 0.0

    return {
        "session_id": session_id,
        "file_name": session.file_name,
        "total_size": session.total_size,
        "chunks_received": received,
        "total_chunks": total,
        "percentage": percentage,
        "completed": session.completed,
    }


def get_file_upload_progress(file_id: str) -> dict:
    """Return progress for the reassembly / processing of a completed file upload.

    Currently a stub — real implementation would track post-upload processing
    (virus scan, preview generation, etc.) separately.  For now, returns
    ``{file_id, chunks_received, total_chunks, percentage: 100}`` for any
    file that exists on disk.
    """
    upload_dir = _CHUNK_DIR.parent
    candidates = list(upload_dir.glob(f"{file_id}_*"))
    if not candidates:
        raise LookupError(f"File {file_id} not found")
    file_path = candidates[0]
    size = file_path.stat().st_size
    return {
        "file_id": file_id,
        "chunks_received": 1,
        "total_chunks": 1,
        "percentage": 100.0,
        "size_bytes": size,
    }


def get_missing_chunks(session_id: str) -> dict:
    """Return the list of chunk indices not yet received for *session_id*.
    Used by the client to resume an interrupted upload.
    """
    _gc_sessions()

    with _lock:
        session = _sessions.get(session_id)
        if session is None:
            raise LookupError(f"Session {session_id} not found or expired")

        expected = set(range(session.total_chunks))
        missing = sorted(expected - session.chunks_received)

    return {
        "session_id": session_id,
        "file_name": session.file_name,
        "total_chunks": session.total_chunks,
        "received_count": len(session.chunks_received),
        "missing_count": len(missing),
        "missing_chunks": missing,
        "percentage": round(100.0 * len(session.chunks_received) / session.total_chunks, 1),
    }
