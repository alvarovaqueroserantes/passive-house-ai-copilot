"""Content-addressed storage for uploaded files.

Measured on this machine, 2026-08-24: ``ai-svc/data/uploads`` held **89 files
totalling 541.3 MiB over 24 distinct sha256** — 34 byte-identical copies of one
9.63 MiB PHPP workbook and 20 of another.  Roughly two real workbooks occupying
half a gigabyte, because an upload was stored under a random id and a random id
is never equal to another random id.

This module makes the *bytes* the unit of storage and leaves the *name* alone.

    {root}/{file_id}_{filename}     the visible path.  Unchanged, and still what
                                    every route, every tool and every test sees.
                                    After this change it is a HARD LINK.
    {root}/blobs/{sha256}           the storage of record.  One per distinct
                                    content, mode 0444, no extension.
    {root}/.incoming/{uuid}.part    a private staging file, never shared.

Two consequences are worth stating out loud, because they are what makes this
change small enough to be safe:

**The visible name survives.**  ``_uploaded_path`` still returns
``{root}/{file_id}_{filename}``; ``_original_name`` still strips the prefix;
``phpp_brain._resolve_file_id`` still reads the file_id off the front of the
name — and it matters that it does, because its fallback is ``_content_key``,
i.e. the *sha*, which would re-key every one of the 33 existing ``phpp_imports``
rows and silently recompile every workbook (88 s each, measured elsewhere in
this repo) with nothing in the log to say why.  Handing out bare blob paths
would have done exactly that.

**Nothing above this module has to know.**  A hard link is not a pointer to a
file, it *is* the file: same inode, same bytes, same size, indistinguishable
from an ordinary file to every reader.  ``du`` is what changes, not ``stat``.
This is also why ``app/backup.py`` — which walks the top level of the upload
directory with ``iterdir()`` and would have returned ``{"copied": 0}`` in
cheerful silence if the files had moved into a subdirectory — keeps working
without being touched.  The one thing it does not get is the saving: ``copy2``
does not preserve links, so the off-site copy is still one file per name.  That
is a job for whoever owns ``backup.py``; a backup that quietly protects nothing
would have been much worse than one that is merely larger than it needs to be.

**Blobs are 0444.**  Mode is a property of the inode, so every link to a blob is
read-only.  Nothing in this repo writes through an upload path today — every
what-if copies first (``change_plan.py`` ``shutil.copyfile``,
``phpp_graph_eval`` ``mkdtemp``, ``recalc`` ``mkdtemp``) — and this is what
stops that from silently becoming untrue, now that two owners' files can be one
inode.  ``unlink`` still works: removing a directory entry needs write
permission on the *directory*, not on the file.

Reference counting lives in the database, not in ``st_nlink``: a materialised
link inflates the link count, and the blob itself contributes one.  The refcount
is ``SELECT COUNT(*) FROM uploads WHERE content_sha = ?`` and nothing else —
see ``conversations.delete_upload``.

Every function takes ``root`` explicitly rather than reading a module global.
The test suite repoints ``main._UPLOAD_DIR`` per test (``tests/conftest.py``),
and a second module-level copy of that path would be a constant that patching
the first one silently fails to move — the exact failure ``conftest`` documents
about ``settings``-derived constants.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("arx.uploads_store")

BLOBS_DIRNAME = "blobs"
INCOMING_DIRNAME = ".incoming"
QUARANTINE_DIRNAME = ".quarantine"

_CHUNK = 1 << 20            # 1 MiB.  Measured: 2,156 MiB/s on a 9.63 MiB workbook.
BLOB_MODE = 0o444

SHA_LEN = 64


# ── hashing ──────────────────────────────────────────────────────────────────

def sha256_bytes(content: bytes) -> str:
    """The sha256 of ``content``, lowercase hex.

    The same function ``phpp_brain._content_key`` computes over a file, so "have
    I stored these bytes?" and "have I compiled these bytes?" cannot disagree.
    """
    return hashlib.sha256(content).hexdigest()


def sha256_path(path: str | Path, chunk: int = _CHUNK) -> str:
    """Streamed sha256 of a file. Raises ``OSError`` if it cannot be read."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(chunk)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def is_sha(value: str) -> bool:
    """Whether ``value`` looks like one of our blob names."""
    v = str(value or "")
    return len(v) == SHA_LEN and all(c in "0123456789abcdef" for c in v)


# ── layout ───────────────────────────────────────────────────────────────────

def blob_dir(root: str | Path) -> Path:
    return Path(root) / BLOBS_DIRNAME


def blob_path(root: str | Path, sha: str) -> Path:
    """Where the bytes named ``sha`` live.

    Flat, not fanned out.  At the real ceiling for this deployment — 2 to 6
    people, 24 distinct files after a year of use — 256 buckets would hold a
    tenth of an entry each, and a subdirectory level is the thing that would
    have broken ``backup._backup_uploads``.  Fanout is a decision to take when a
    directory listing actually costs something, with that cost measured.
    """
    if not is_sha(sha):
        raise ValueError(f"not a sha256: {sha!r}")
    return blob_dir(root) / sha


#: Names a filename must never be, whatever the caller believes it is.
_FORBIDDEN_NAMES = frozenset({"", ".", ".."})


def is_safe_filename(filename: Any) -> bool:
    """Whether ``filename`` is a NAME — one path component and nothing else.

    The upload routes take this string straight from the client
    (``UploadFile.filename``, ``ChunkedUploadInit.file_name``), and it was never
    checked. Measured on 2026-08-24:

        POST /files/upload  filename="../../../../../../../../../../tmp/
                                      platform_pwned_dir/PWNED.xlsx"   → 200
        /tmp/platform_pwned_dir/PWNED.xlsx exists, 7 bytes, -r--r--r--

    An arbitrary-path *write*, reachable from any page the operator visits,
    because ``multipart/form-data`` is CORS-simple and takes no preflight. The
    old code was accidentally narrower — it wrote into the upload directory and a
    traversal into a non-existent directory raised ``FileNotFoundError``; content
    addressing added ``mkdir(parents=True)`` and turned that into "create the
    tree, then write".

    **Rejected, never sanitised.** A sanitiser makes the name on disk differ from
    the name in the registry, and this platform hands the registry name back to
    the browser as a download filename and reads the disk name to recover the
    file_id. Two names that can disagree is a second bug waiting behind the
    first; one refusal is the whole fix.
    """
    name = str(filename or "")
    if name in _FORBIDDEN_NAMES or len(name) > 255:
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    if name != name.strip():
        return False
    # `Path("../x").name == "x"`, `Path("a/b").name == "b"` — anything that is
    # not already exactly its own basename is a path, not a name.
    return Path(name).name == name


def visible_path(root: str | Path, file_id: str, filename: str) -> Path:
    """The ``{file_id}_{filename}`` path every layer above this one uses.

    Raises ``ValueError`` for a filename that is not a plain name. The routes
    refuse such an upload before a byte is written; this is the second line, so
    that no future caller can reintroduce the traversal by forgetting the first.
    """
    if not is_safe_filename(filename):
        raise ValueError(f"not a filename: {str(filename)[:120]!r}")
    return Path(root) / f"{file_id}_{filename}"


def has(root: str | Path, sha: str) -> bool:
    try:
        return blob_path(root, sha).is_file()
    except ValueError:
        return False


# ── writing ──────────────────────────────────────────────────────────────────

def _finalise(tmp: Path, dest: Path) -> Path:
    """fsync, atomically rename into place, make read-only, fsync the directory.

    The same tmp+rename shape ``phpp_graph_store._write_gzip_json`` uses.  A
    crash mid-write leaves a ``.part`` file, never a blob whose name promises
    bytes it does not contain — which matters more here than there, because a
    truncated blob under the right name is a file the registry will hand out as
    the user's workbook.

    The fsync of the FILE is done here rather than left to the callers, because
    it was: ``put_bytes`` flushed its own fd, and ``put_file`` — the chunked
    path, i.e. every real PHPP workbook — did not. A power loss there could leave
    a durable directory entry over unflushed data: exactly the blob whose name
    promises bytes it does not hold that the paragraph above says cannot happen.
    Opening the temp file again to sync it costs one syscall pair on a file
    already in cache.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(tmp, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    os.replace(tmp, dest)
    try:
        os.chmod(dest, BLOB_MODE)
    except OSError:
        pass
    try:
        fd = os.open(dest.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass
    return dest


def incoming(root: str | Path, suffix: str = ".part") -> Path:
    """A private staging path under ``root``.  Never shared, safe to unlink.

    The upload route validates content-vs-extension here, BEFORE anything is
    stored.  It used to write the file and unlink it on mismatch — safe only
    while every file was unique.  With shared bytes that unlink is another
    owner's workbook: upload their exact bytes under a ``.png`` name, the
    mismatch fires, and their file is gone.  Staging is what makes that
    impossible rather than merely unlikely.
    """
    d = Path(root) / INCOMING_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{uuid.uuid4().hex}{suffix}"


def _existing_blob_is_usable(dest: Path, expect_size: Optional[int]) -> bool:
    """Whether an already-present blob may be accepted instead of rewriting.

    ``dest.is_file()`` alone is precisely the test :func:`verify`'s own docstring
    calls insufficient — *"a truncated or half-written blob exists too, and it
    exists under a name that promises exactly which bytes it holds"* — and both
    writers used it. On a dedup hit the caller's known-good bytes were discarded
    (with ``move=True``, unlinked) in favour of an unverified blob.

    Size is not a hash, and this does not pretend to be one: re-hashing every hit
    would read the whole file on every upload, which is what content addressing
    exists to avoid. But the one realistic corruption — a blob truncated by a
    crash between ``os.replace`` and the fsync above — changes the size, and this
    turns it from "served forever" into "rewritten from the bytes in hand".
    """
    if expect_size is None:
        return True
    try:
        return dest.stat().st_size == expect_size
    except OSError:
        return False


def _displace_corrupt_blob(root: str | Path, sha: str, dest: Path) -> None:
    """Move a wrong-sized blob aside so the correct bytes can take its name.

    Never deleted: whatever those bytes are, ``quarantine`` keeps them where
    somebody can ask what happened. Existing hard links to the old inode are
    untouched by the move — a directory entry is not the file.
    """
    try:
        st_size = dest.stat().st_size
    except OSError:
        st_size = -1
    log.error("blob %s is %d bytes, not what the caller holds — quarantining it "
              "and rewriting", sha[:12], st_size)
    try:
        quarantine(root, sha)
    except OSError as exc:
        log.error("could not quarantine %s (%s) — leaving it in place", sha[:12], exc)


def put_bytes(root: str | Path, content: bytes, sha: Optional[str] = None) -> Path:
    """Store ``content`` as a blob and return its path.  Idempotent."""
    sha = sha or sha256_bytes(content)
    dest = blob_path(root, sha)
    if dest.is_file():
        if _existing_blob_is_usable(dest, len(content)):
            return dest
        _displace_corrupt_blob(root, sha, dest)
    tmp = incoming(root)
    with open(tmp, "wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    return _finalise(tmp, dest)


def put_file(root: str | Path, src: str | Path, sha: str, *,
             move: bool = False) -> Path:
    """Store the bytes of ``src`` as blob ``sha``.  Idempotent.

    ``move=True`` consumes ``src`` (``os.replace`` when the blob is absent,
    ``unlink`` when it is already there) — that is the chunked-upload path,
    where the reassembled file is already on the same filesystem and copying a
    500 MB file to prove a point nobody needs proved would be absurd.

    ``move=False`` prefers ``os.link``: a hard link costs one directory entry
    and zero bytes, and it is how the migration turns 541 MiB of duplicates into
    33 MiB without reading or writing a single byte of file content.
    """
    src = Path(src)
    dest = blob_path(root, sha)
    try:
        src_size: Optional[int] = src.stat().st_size
    except OSError:
        src_size = None
    if dest.is_file():
        if _existing_blob_is_usable(dest, src_size):
            if move:
                try:
                    src.unlink()
                except OSError:
                    pass
            return dest
        # The blob under this name is not the size of the bytes the caller has.
        # Keep the caller's copy — it is the one we know is whole.
        _displace_corrupt_blob(root, sha, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if move:
        tmp = incoming(root)
        os.replace(src, tmp)
        return _finalise(tmp, dest)
    tmp = incoming(root)
    tmp.unlink(missing_ok=True)
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copyfile(src, tmp)
    return _finalise(tmp, dest)


def materialise(root: str | Path, file_id: str, filename: str, sha: str) -> Optional[Path]:
    """Give blob ``sha`` its visible ``{file_id}_{filename}`` name.

    Returns the visible path, or ``None`` when the blob is not there.

    Idempotent, and deliberately conservative about what it will overwrite:

    * already the same inode → nothing to do;
    * a *different* inode under that name → left exactly as it is.  That is a
      legacy upload, stored before this module existed and not yet migrated; its
      bytes are the ones the user uploaded and this function has no business
      replacing them on a hunch.  The migration relinks it, under verification.
    """
    try:
        dest = visible_path(root, file_id, filename)
    except ValueError as exc:
        # A registry row whose filename is not a name. Nothing legitimate writes
        # one any more (the routes refuse it), but a row written before that was
        # true must not be re-materialised into the traversal it describes — and
        # must not 500 a read either. `_uploaded_path` reports it as "not there",
        # which is the truth: there is no path this function will create.
        log.error("refusing to materialise %s: %s", file_id, exc)
        return None
    blob = blob_path(root, sha)
    if not blob.is_file():
        return None
    if dest.exists():
        # Either it is already this blob (nothing to do) or it is a legacy file
        # holding the user's bytes under their own inode.  Both are answered by
        # handing back the path that is there.
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = incoming(root)
    tmp.unlink(missing_ok=True)
    try:
        os.link(blob, tmp)
    except OSError as exc:      # cross-device, or a filesystem without links
        log.info("hard link unavailable for %s (%s) — copying instead", dest.name, exc)
        try:
            shutil.copyfile(blob, tmp)
        except OSError:
            tmp.unlink(missing_ok=True)
            return None
    try:
        os.replace(tmp, dest)
    except OSError:
        tmp.unlink(missing_ok=True)
        return None
    return dest


# ── verifying and forgetting ─────────────────────────────────────────────────

def verify(root: str | Path, sha: str, expect_size: Optional[int] = None) -> bool:
    """Re-hash the blob and compare.  Size first, because it is nearly free.

    "The file exists" is not verification.  A truncated or half-written blob
    exists too, and it exists under a name that promises exactly which bytes it
    holds.
    """
    try:
        p = blob_path(root, sha)
    except ValueError:
        return False
    try:
        st = p.stat()
    except OSError:
        return False
    if expect_size is not None and st.st_size != expect_size:
        return False
    try:
        return sha256_path(p) == sha
    except OSError:
        return False


def quarantine(root: str | Path, sha: str) -> Optional[Path]:
    """Move a blob that failed verification aside.  Never delete it.

    Whatever those bytes are, they are the only copy of something, and a
    corrupt file that can be looked at beats a corrupt file that was tidied
    away before anyone could ask what happened to it.
    """
    try:
        src = blob_path(root, sha)
    except ValueError:
        return None
    if not src.is_file():
        return None
    d = Path(root) / QUARANTINE_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{sha}.{uuid.uuid4().hex[:8]}"
    try:
        os.chmod(src, 0o644)
    except OSError:
        pass
    os.replace(src, dest)
    return dest


def forget(root: str | Path, sha: str) -> bool:
    """Unlink blob ``sha``.  The caller must have proved the refcount is zero.

    "Proved" means inside the write transaction that saw it — see
    ``conversations.gc_claim``.  This function does no checking of its own,
    because a second, weaker check here would be the one people trust.
    """
    try:
        p = blob_path(root, sha)
    except ValueError:
        return False

    # ONE check of our own, and it is not the "second, weaker check" the
    # docstring warns against — it is the single fact the registry cannot
    # state. `conversations.gc_claim` counts `WHERE content_sha = ?`, and 395
    # live rows carry a BLANK content_sha (they predate content addressing), so
    # a sibling naming these very bytes is invisible to that query and
    # `gc_claim` can return True with a real reference outstanding. The
    # filesystem sees it: `materialise` hard-links every visible
    # `{file_id}_{filename}` to the blob, so the inode's link count is 1 (the
    # blob itself) plus one per name. Exactly 1 means no name is left.
    try:
        links = p.stat().st_nlink
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.error("could not stat blob %s (%s) — NOT unlinking; it leaks, which "
                  "is the safe direction", sha[:12], exc)
        return False
    if links > 1:
        log.warning("blob %s still carries %d visible name(s) the registry did "
                    "not count — NOT unlinking", sha[:12], links - 1)
        return False

    # `unlink_name`, not a bare `p.unlink()`: this is the blob itself at BLOB_MODE
    # (0o444), and Windows refuses to unlink a read-only file. Leaving the twin of a
    # defect fixed one function away is how the tool layer came to have an owner
    # check in one module and not in the other. Measured 2026-08-27 on a throwaway
    # store: with zero names left, the bare form returned False and left the blob on
    # disk. Ordinary deletes hid it — `main.py` relaxes the shared inode through the
    # visible name first — but the orphan sweep at `main.py:2470` never touches a
    # name, so on Windows an orphan was never reclaimed.
    if unlink_name(p):
        return True
    log.error("could not unlink blob %s — it leaks, which is the safe direction",
              sha[:12])
    return False


def unlink_name(p: Path) -> bool:
    """Unlink a name over content-addressed bytes. Returns True if it is gone.

    WHY THIS IS NOT ``p.unlink()``, and why the obvious fix is wrong.

    A visible ``{file_id}_{filename}`` is a HARD LINK to ``blobs/{sha256}``, which
    :data:`BLOB_MODE` makes ``0o444`` so the bytes cannot be edited under a name that
    claims them. POSIX lets you unlink a read-only file given write permission on the
    DIRECTORY, so on Linux — where this service runs — ``p.unlink()`` has always been
    correct. Windows refuses it: measured 2026-08-27, ``DELETE /files/{id}`` logs
    ``could not unlink … [WinError 5]``, removes the registry row, and leaves the name
    on disk. The row is gone, the name is not.

    The obvious fix — chmod, then unlink — is a real defect wearing a fix's clothes.
    ``chmod`` acts on the INODE, and the inode is shared with the blob and with every
    other name on it. Doing it unconditionally would make the blob writable for as long
    as any other name survives, which is precisely the property ``BLOB_MODE`` exists to
    provide.

    So the relaxation is a FALLBACK, not a step: the ordinary path never touches the
    mode, and where it must, it puts the mode back if the unlink still fails. On POSIX
    the first attempt succeeds and nothing below the first line ever executes — this
    function is byte-for-byte today's behaviour there.
    """
    try:
        p.unlink()
        return True
    except FileNotFoundError:
        return True
    except PermissionError:
        pass

    try:
        os.chmod(p, 0o666)
    except OSError as exc:
        log.error("could not relax %s to unlink it (%s)", p.name, exc)
        return False

    try:
        p.unlink()
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        # It is still there AND now writable, which is worse than where we started:
        # the mode belongs to the blob and every other name on it.
        try:
            os.chmod(p, BLOB_MODE)
        except OSError:
            log.critical("%s is writable and could not be restored to %o — the blob "
                         "it links is no longer immutable", p.name, BLOB_MODE)
        log.error("could not unlink %s (%s)", p.name, exc)
        return False


def sweep_incoming(root: str | Path, max_age_s: float = 3600.0) -> int:
    """Remove staging files older than ``max_age_s``.  Returns how many.

    A ``.part`` file is a crashed request, nothing more; it is referenced by no
    row and named by nobody.
    """
    import time
    d = Path(root) / INCOMING_DIRNAME
    if not d.is_dir():
        return 0
    now = time.time()
    n = 0
    for p in d.iterdir():
        try:
            if p.is_file() and now - p.stat().st_mtime > max_age_s:
                p.unlink()
                n += 1
        except OSError:
            continue
    return n


def disk_usage(root: str | Path) -> dict:
    """Apparent bytes vs. bytes actually on disk, counting each inode once.

    The pair is the point: ``apparent`` is what a naive ``sum(st_size)`` reports
    and is what the directory cost before dedup; ``actual`` is what it costs
    now.  Hard links make the two diverge, and the difference is the saving.
    """
    root = Path(root)
    out = {"visible_files": 0, "apparent_bytes": 0, "actual_bytes": 0, "blobs": 0}
    if not root.is_dir():
        return out
    seen: set[tuple[int, int]] = set()

    def _walk(d: Path, visible: bool) -> None:
        for p in d.iterdir():
            try:
                if not p.is_file():
                    continue
                st = p.stat()
            except OSError:
                continue
            if visible:
                out["visible_files"] += 1
                out["apparent_bytes"] += st.st_size
            key = (st.st_dev, st.st_ino)
            if key not in seen:
                seen.add(key)
                out["actual_bytes"] += st.st_size

    _walk(root, visible=True)
    bd = blob_dir(root)
    if bd.is_dir():
        _walk(bd, visible=False)
        out["blobs"] = len([p for p in bd.iterdir() if p.is_file()])
    return out
