"""Runtime retriever over the local knowledge corpus (Qdrant on-disk + fastembed).

Hybrid retrieval pipeline (CPU by default; CUDA is an opt-in local evaluation lane):
  1. embed the query with the encoder named by `settings.RAG_MODEL` (`PLATFORM_RAG_MODEL`,
     default `BAAI/bge-small-en-v1.5`). An E5 model wants its asymmetric prefixes, so
     "query: " is prepended only when the configured model name contains "e5" — the
     index is built with the matching "passage: " rule in `data/rag/embed_index.py`;
  2. **fuse dense + sparse**: a dense (semantic) prefetch and a BM25 (keyword) prefetch
     are combined with Reciprocal Rank Fusion in Qdrant's Query API — keyword hits
     (part numbers, "n50", clause refs) rank alongside semantic matches;
  3. over-fetch `RAG_CANDIDATES`, then **rerank** candidate windows with a cross-encoder
     (fastembed `TextCrossEncoder`); latency depends on pool size, windowing and runtime;
  4. apply a score threshold and return the top-k cited snippets.

In the standard CPU mode, no sparse model / non-hybrid store degrades to dense-only,
missing store/deps returns [] and an unavailable reranker leaves fused order intact.
Explicit CUDA mode fails clearly if CUDA cannot be activated instead of silently
reporting a CPU run. Snippets are capped short (cited excerpts, not wholesale
reproduction) — some sources are copyrighted BODYE material, internal use only.
"""
from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

from . import otel
from .settings import REPO_DIR, settings

logger = logging.getLogger("arx.rag")

#: The store this process reads. Configurable since 2026-08-24 (the value was
#: hard-coded here, which is half of why the service could only run one worker);
#: still a module-level name because `data/rag/eval.py` and the tests reassign it
#: to point the retriever at a scratch copy.
VECTORS = Path(settings.RAG_VECTORS_PATH)
MODEL = settings.RAG_MODEL  # embedding model (alias kept for tooling/tests)


class RAGDeviceError(RuntimeError):
    """An explicitly requested inference device is unavailable or not active."""


def _fastembed_provider_options() -> dict:
    """Return strict FastEmbed options for the configured local test device.

    CUDA is intentionally opt-in and strict: falling back to CPU after a user asks
    for GPU would produce a slow run while claiming to have exercised CUDA.
    """
    device = settings.RAG_DEVICE
    if device == "cpu":
        return {}
    if device != "cuda":
        raise RAGDeviceError(
            f"PLATFORM_RAG_DEVICE must be 'cpu' or 'cuda', got {device!r}")

    try:
        import onnxruntime as ort
    except Exception as exc:  # noqa: BLE001 — explain the optional GPU environment
        raise RAGDeviceError(
            "PLATFORM_RAG_DEVICE=cuda needs the local fastembed-gpu/onnxruntime-gpu "
            "environment; run scripts/setup_gpu_test_env.ps1") from exc

    available = ort.get_available_providers()
    if "CUDAExecutionProvider" not in available:
        raise RAGDeviceError(
            "PLATFORM_RAG_DEVICE=cuda was requested, but ONNX Runtime does not expose "
            f"CUDAExecutionProvider (available: {available})")

    preload = getattr(ort, "preload_dlls", None)
    if not callable(preload):
        raise RAGDeviceError(
            "PLATFORM_RAG_DEVICE=cuda needs ONNX Runtime with preload_dlls support; "
            "rebuild .venv-gpu using scripts/setup_gpu_test_env.ps1")
    try:
        preload()
    except Exception as exc:  # noqa: BLE001 — missing CUDA/cuDNN runtime DLLs
        raise RAGDeviceError(
            f"ONNX Runtime could not preload CUDA/cuDNN libraries: {exc}") from exc

    # Do not append CPUExecutionProvider: the real session must prove it created
    # a CUDA provider, and explicit CUDA mode must never quietly degrade to CPU.
    return {"providers": ["CUDAExecutionProvider"]}


def _require_cuda_session(model, model_label: str) -> None:
    """Reject a FastEmbed model whose initialized ONNX session did not activate CUDA."""
    current = model
    for _ in range(4):
        if current is None:
            break
        get_providers = getattr(current, "get_providers", None)
        if callable(get_providers):
            active = get_providers()
            if "CUDAExecutionProvider" not in active:
                raise RAGDeviceError(
                    f"{model_label} did not activate CUDAExecutionProvider "
                    f"(active: {active})")
            return
        current = getattr(current, "model", None)
    raise RAGDeviceError(
        f"Could not inspect the initialized ONNX session for {model_label}; "
        "refusing to claim a CUDA run without provider evidence")


def _text_embedding(model_name: str | None = None):
    """Construct the dense encoder on the selected provider."""
    name = model_name or settings.RAG_MODEL
    try:
        options = _fastembed_provider_options()
        from fastembed import TextEmbedding

        model = TextEmbedding(name, **options)
        if settings.RAG_DEVICE == "cuda":
            _require_cuda_session(model, f"dense encoder {name}")
        return model
    except RAGDeviceError:
        raise
    except Exception as exc:  # noqa: BLE001 — CUDA failures must not degrade silently
        if settings.RAG_DEVICE == "cuda":
            raise RAGDeviceError(
                f"Could not initialize dense encoder {name} on CUDA: {exc}") from exc
        raise

#: Pre-versioning name. An index built before collections carried their encoder.
_LEGACY_COLLECTION = "phpp_knowledge"


def _collection_for(model: str) -> str:
    """The collection this encoder's vectors live in.

    An index is only queryable by the encoder that built it — query a 1024-dim
    collection with a 384-dim model and you get an error, query the wrong index with
    a same-dim model and you get plausible neighbours from the wrong space. Naming
    the collection after the encoder makes a migration additive: the new index is
    built beside the old one, and a failed migration has something to roll back to.
    """
    return "phpp_knowledge__" + model.split("/")[-1].replace(".", "_")


def _resolve_collection(client) -> str:
    """This encoder's collection, or the legacy one when that is what exists."""
    want = _collection_for(MODEL)
    try:
        names = {c.name for c in client.get_collections().collections}
    except Exception:  # noqa: BLE001 — an unreadable store is handled by the caller
        return want
    if want in names:
        return want
    if _LEGACY_COLLECTION in names:
        return _LEGACY_COLLECTION
    return want


COLLECTION = _collection_for(MODEL)

# Module-level health flag: set to False if sparse/BM25 index or model is absent.
# Checked at startup and exposed via GET /status.
hybrid_sparse_available: bool | None = None  # None = not yet checked


_LOADED = None  # module-level cache — Qdrant local store allows only ONE client

#: Why the store could not be opened, when it could not. ``None`` while it is
#: open. "missing" (nothing at the configured path), "locked" (another process
#: holds Qdrant's exclusive flock) or "error: <ExcType>".
#:
#: These are three different operator actions and used to be one silent zero:
#: `_load()` swallowed every exception, `search()` returned [], and the answer
#: came back with no corpus lane and no explanation. "You are running two
#: processes against one store" and "your image shipped without its corpus" are
#: not the same problem and never had the same fix.
_LOAD_STATE: Optional[str] = None

#: Qdrant local mode raises a plain RuntimeError carrying this phrase when the
#: store's `.lock` is already flocked (qdrant_client/local/qdrant_local.py).
#: There is no typed exception to catch, so the message is the signal.
_LOCKED_MARKER = "already accessed by another instance"

#: Per-process copies live under the OS temp root with this prefix and the owning
#: PID in the name, so a later process can tell an abandoned copy from a live one.
_COPY_PREFIX = "platform_rag_vectors_"

_PRIVATE_COPY: Optional[Path] = None      # this process's copy, once made
_PRIVATE_COPY_SRC: Optional[Path] = None  # what it was copied FROM
_COPY_REAPED = False                      # sweep once per process, not per open

#: The source whose copy failed, if one did — a one-shot latch, NOT a counter.
#: Without it a failed copy is re-attempted on every `search()` AND twice per
#: 30 s health probe, and each attempt writes another partial 52 MB directory that
#: no sweep can reclaim while this worker lives (its own PID is alive). The
#: scenario that names it: three workers with the private copy on, worker 3's
#: `copytree` hits ENOSPC mid-way, and every question and every HEALTHCHECK then
#: pours another half-store into the already-full filesystem — which takes the
#: exact_recalc lane down too, because LibreOffice needs temp space. A RAG-lane
#: failure must not escape into the numbers lane. One attempt, then this worker
#: reads the shared store for the rest of its life; a restart tries again.
_COPY_FAILED_FOR: Optional[Path] = None


#: Production is Linux. This flag exists because one of the two liveness probes
#: below is a silent no-op on the developer machine, and the sweep rests on it.
_WINDOWS = os.name == "nt"

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000  # Vista+; the least this question needs
_STILL_ACTIVE = 259                          # STILL_ACTIVE (winbase.h)
_ERROR_INVALID_PARAMETER = 87                # OpenProcess's "no such pid"


@lru_cache(maxsize=1)
def _kernel32():
    """WINDOWS ONLY. kernel32 with the three signatures this module calls.

    Lazy and cached: importing this module on Linux must never reach ``WinDLL``,
    and a Windows worker should bind once rather than once per swept directory.
    The ``restype``/``argtypes`` lines are load-bearing rather than tidiness —
    ctypes defaults a return value to C ``int``, which truncates a 64-bit HANDLE,
    and the truncated value is what would then be handed to ``CloseHandle``.
    """
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k.OpenProcess.restype = ctypes.c_void_p
    k.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    k.GetExitCodeProcess.restype = ctypes.c_int
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    k.CloseHandle.restype = ctypes.c_int
    return k


def _pid_alive_windows(pid: int) -> bool:
    """WINDOWS ONLY. Liveness by asking the kernel, because signal 0 cannot.

    Measured on this box (Python 3.11.9, Windows 11) across every case the sweep
    can meet: a pid whose process has exited → ``OpenProcess`` fails with
    ERROR_INVALID_PARAMETER (87) → False; a live child, and ourselves → STILL_ACTIVE
    → True; System (pid 4) → ERROR_ACCESS_DENIED (5), which is "exists, and is not
    ours" → True. Anything but 87 is a question we could not ask, and an unanswered
    question counts as alive.

    The exit-code check is not decoration. A process that has exited while somebody
    still holds a handle to it — ``subprocess.Popen`` holds one until it is
    collected, which is exactly the shape of this sweep's own test — stays OPENABLE
    by pid: measured, ``OpenProcess`` succeeded and only ``GetExitCodeProcess``
    (0, not 259) reported it gone. Known and accepted, erring the safe way: a
    process that exits with code 259 cannot be told from a running one and reads
    as alive.
    """
    import ctypes
    k = _kernel32()
    handle = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
    if not handle:
        return ctypes.get_last_error() != _ERROR_INVALID_PARAMETER
    try:
        code = ctypes.c_uint32()
        if k.GetExitCodeProcess(handle, ctypes.byref(code)) == 0:
            return True  # could not read it — see the rule above
        return code.value == _STILL_ACTIVE
    finally:
        k.CloseHandle(handle)


def _pid_alive(pid: int) -> bool:
    """Whether `pid` still exists. Unknown counts as alive — never delete on a guess.

    ``os.kill(pid, 0)`` is a POSIX idiom and is NOT a liveness probe on Windows.
    CPython maps signal 0 onto ``CTRL_C_EVENT`` — they are the same number in
    ``wincon.h`` — so ``os.kill`` takes the ``GenerateConsoleCtrlEvent`` branch.
    What that branch DOES for an already-exited pid is condition-dependent, and
    measuring it twice is what established that: on this machine one probe raised
    ``OSError [WinError 87]`` and three later ones raised nothing at all, varying
    with console process-group state. The outcome is the same either way and that
    is the part that matters — success returns True, and ``WinError 87`` is
    absorbed by the ``except OSError`` catch-all below, which by design treats
    anything unclear as alive. So this function answered True for every dead pid, and
    ``_reap_stale_copies`` consequently reaped nothing, ever: each abandoned ~52 MB
    store copy survived until somebody emptied the temp directory by hand. The
    Windows branch asks the kernel instead, via ``ctypes`` — stdlib, so this costs
    no dependency.
    """
    if pid <= 0:
        return True
    if _WINDOWS:
        try:
            return _pid_alive_windows(pid)
        except Exception:  # noqa: BLE001 — no kernel32, no answer, so: alive
            return True
    try:
        os.kill(pid, 0)  # LINUX/POSIX path — the one production runs
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by another user
        return True
    except OSError:  # noqa: BLE001 — anything unclear is treated as live
        return True
    return True


def _copy_owner_pid(name: str) -> Optional[int]:
    head = name[len(_COPY_PREFIX):].split("_", 1)[0]
    return int(head) if head.isdigit() else None


def _reap_stale_copies(now: float | None = None) -> int:
    """Delete abandoned per-process store copies. Returns the count removed.

    Same shape as ``phpp-graph/phpp/recalc.py::_reap_stale`` — one readdir of the
    temp root, only our own prefix — with one difference that matters here: a copy
    is removed because its owning process is **gone**, not because it is old. A
    worker that has been up for a day still owns its copy, and 55 MB deleted out
    from under a live Qdrant client is a corrupted read, not a tidy-up. The age
    rule survives only for a directory whose name carries no readable PID.

    Known and accepted: a recycled PID makes an orphan permanent, because its
    number now belongs to something alive. Letting age decide in that case is the
    fix that looks obvious and is not — a worker up longer than the max age is the
    normal case, so the age rule applied to a live PID would delete the copy a
    healthy worker is reading. 52 MB stranded until reboot beats a corrupted read.
    """
    now = now or time.time()
    root = Path(tempfile.gettempdir())
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.name.startswith(_COPY_PREFIX) or not entry.is_dir():
            continue
        if _PRIVATE_COPY is not None and entry == _PRIVATE_COPY:
            continue
        pid = _copy_owner_pid(entry.name)
        try:
            if pid is not None:
                if _pid_alive(pid):
                    continue
            elif now - entry.stat().st_mtime <= settings.RAG_VECTORS_COPY_MAX_AGE_S:
                continue
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("RAG: reaped %d abandoned private vector-store copies", removed)
    return removed


def _drop_private_copy() -> None:
    """Release and delete this process's copy. Registered with ``atexit``."""
    global _PRIVATE_COPY, _PRIVATE_COPY_SRC, _LOADED
    copy, _PRIVATE_COPY, _PRIVATE_COPY_SRC = _PRIVATE_COPY, None, None
    loaded, _LOADED = _LOADED, None
    if loaded is not None:
        try:
            loaded["client"].close()
        except Exception:  # noqa: BLE001 — teardown must not raise
            pass
    if copy is not None:
        shutil.rmtree(copy, ignore_errors=True)


def _private_copy(src: Path) -> Optional[Path]:
    """This process's own copy of `src`, made once, or None if copying failed."""
    global _PRIVATE_COPY, _PRIVATE_COPY_SRC, _COPY_REAPED, _COPY_FAILED_FOR
    if _PRIVATE_COPY is not None and _PRIVATE_COPY_SRC == src and _PRIVATE_COPY.exists():
        return _PRIVATE_COPY
    if _COPY_FAILED_FOR == src:  # tried once, failed; see _COPY_FAILED_FOR
        return None
    if _PRIVATE_COPY is not None:  # VECTORS was repointed — the old copy is dead weight
        _drop_private_copy()
    if not _COPY_REAPED:
        _COPY_REAPED = True
        _reap_stale_copies()
    dest = None
    try:
        # mkdtemp, not a bare PID directory: PIDs are reused, and inheriting a dead
        # namesake's half-copied store would be worse than making a second copy.
        dest = Path(tempfile.mkdtemp(prefix=f"{_COPY_PREFIX}{os.getpid()}_"))
        # Skip Qdrant's `.lock`. The copy is opened read-only and Qdrant writes its
        # own lock file when one is absent (`qdrant_client/local/qdrant_local.py`,
        # `_load`: `if not os.path.exists(lock_file_path)` → create), so the
        # source's is not wanted in it — and on Windows it cannot be had at all.
        # Measured here: `copytree` of a store this process holds open fails with
        # `shutil.Error [Errno 13] Permission denied` on `.lock` ALONE, every other
        # file having copied cleanly; the whole private-copy feature was therefore
        # dead on Windows, which is what stopped the full gate at 68% inside
        # `test_a_second_process_can_search_when_it_reads_its_own_copy`. Same call
        # on both platforms — on Linux this changes no behaviour, because a flock
        # is a property of an open file description and is not carried by a copy,
        # so the `.lock` that used to be duplicated was a byte the destination
        # client immediately replaced with its own. Measured after the change: the
        # copy opens and returns the same point count while the original is held.
        shutil.copytree(src, dest, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".lock"))
    except Exception as exc:  # noqa: BLE001 — a failed copy degrades to the shared store
        # Remove what we got: the sweep provably cannot. It skips any directory
        # whose owning PID is alive, and the owner of this half-copy is us — so a
        # partial left here is unreclaimable for the life of the worker, not merely
        # untidy. Measured on the old code: 3 failed attempts left 3 orphan
        # directories, `_reap_stale_copies()` returned 0, and all 3 outlived the
        # process — 6, not 3, per health probe, because `check_health` opened the
        # store twice (fixed in `store_degradation(state)` below).
        if dest is not None:
            shutil.rmtree(dest, ignore_errors=True)
        _COPY_FAILED_FOR = src
        logger.warning("RAG: private store copy of %s failed (%s) — opening the shared "
                       "store instead, which is single-writer. Not retried in this "
                       "process; restart it once the cause (usually disk space) is fixed.",
                       src, exc)
        return None
    _PRIVATE_COPY, _PRIVATE_COPY_SRC = dest, src
    atexit.register(_drop_private_copy)
    logger.info("RAG: reading a private copy of the vector store at %s (pid %d)",
                dest, os.getpid())
    return dest


def _store_path(src: Path) -> Path:
    """The directory THIS process should open: the shared store, or its own copy."""
    if not settings.RAG_VECTORS_PRIVATE_COPY:
        return src
    return _private_copy(src) or src


def _classify_load_failure(exc: BaseException) -> str:
    return "locked" if _LOCKED_MARKER in str(exc) else f"error: {type(exc).__name__}"


#: `_load()` is retried on every search (so a worker recovers by itself the moment
#: the other process exits) and `/ready` probes it every 30 s. Warn once per
#: distinct failure, not once per query.
_WARNED: set[tuple[str, str]] = set()


def _warn_once(state: str, path: Path, msg: str, *args) -> None:
    key = (state, str(path))
    if key in _WARNED:
        return
    _WARNED.add(key)
    logger.warning(msg, *args)


#: The agent loop runs its 12 tools on a thread pool, so two searches can reach a
#: cold `_load()` at once. Serialised because both halves of it are racy: two
#: QdrantClients on one directory fail the flock even inside ONE process (flock is
#: per open file description), and two private copies would leave 55 MB behind
#: that no sweep can reclaim — the loser's PID is very much alive.
_LOAD_LOCK = threading.Lock()


def _load():
    if _LOADED is not None:  # fast path: the common case takes no lock
        return _LOADED
    with _LOAD_LOCK:
        return _open_store()


#: The portable index, if one was shipped: `data/knowledge/vectors.npz`, written by
#: `data/rag/embed_index.py` beside the Qdrant directory.
#:
#: Derived from `VECTORS` at call time rather than read from a setting, because the
#: two always travel together and a second env var would be a knob nobody sets —
#: `data/rag/eval.py` and the tests repoint `VECTORS` at a scratch copy, and this
#: follows it there. A scratch directory with no `.npz` beside it simply falls back
#: to the on-disk store, which is what those callers already expect.
def _npz_beside(src: Path) -> Path:
    return src.parent / "vectors.npz"


#: Why the portable index could not be used, when it was present and could not.
#: Read by `check_health`, so `/health` says it rather than a log line nobody tails.
_NPZ_REJECTED: Optional[str] = None


def npz_rejected() -> Optional[str]:
    """Why the shipped `vectors.npz` was not used, or None."""
    return _NPZ_REJECTED


def _open_from_npz(path: Path, chunks: Path):
    """Build an in-process `:memory:` collection from the portable index.

    WHY THIS PATH EXISTS. The on-disk Qdrant store is a directory under an
    exclusive flock, and every consequence of that has cost real code: the
    private-copy mechanism, the reaper for abandoned copies, the PID-keyed naming,
    the load lock, and four distinct degradation states — all answers to "two
    processes, one writer". An in-process collection has no lock, so a second worker
    is simply a second worker.

    THE ONE HAZARD, AND WHAT IS DONE ABOUT IT. The payloads are not in the archive;
    point ``i`` is line ``i`` of ``chunks.jsonl``, which ships beside it. A
    ``chunks.jsonl`` that has moved on by a single line would pair every vector with
    the wrong passage — and retrieval would still WORK, returning the neighbouring
    chunk with a plausible score and a citation pointing somewhere else. That is the
    worst available failure on a platform whose claim is traceability. So the digest
    of the exact bytes the vectors were built from is written into the archive and
    checked here, and a mismatch is refused rather than served.

    Returns the loaded dict, or None with ``_NPZ_REJECTED`` set — the caller then
    falls back to the on-disk store, which is a real index and not a guess.
    """
    global _NPZ_REJECTED
    import hashlib
    import json

    import numpy as np
    from qdrant_client import QdrantClient
    from qdrant_client.models import (Distance, Modifier, PointStruct, SparseVector,
                                      SparseVectorParams, VectorParams)

    t0 = time.perf_counter()
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        dense = z["dense"]
        sp_idx = z["bm25_indices"]
        sp_val = z["bm25_values"]
        sp_off = z["bm25_offsets"]

    if not chunks.exists():
        _NPZ_REJECTED = f"{chunks.name} is not beside it, so the passages have no text"
        return None
    digest = hashlib.sha256(chunks.read_bytes()).hexdigest()
    if digest != meta.get("chunks_sha256"):
        _NPZ_REJECTED = (
            f"{chunks.name} does not match the corpus these vectors were built from "
            f"({digest[:12]} vs {str(meta.get('chunks_sha256'))[:12]}). Every vector "
            "would be paired with the wrong passage and retrieval would look fine.")
        return None
    if meta.get("model") != settings.RAG_MODEL:
        _NPZ_REJECTED = (
            f"built with {meta.get('model')}, this process queries with "
            f"{settings.RAG_MODEL} — a different vector space, with no error to say so")
        return None

    rows = [json.loads(line) for line in chunks.read_text(
        encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != int(meta.get("chunks", -1)) or len(rows) != dense.shape[0]:
        _NPZ_REJECTED = (
            f"{len(rows)} passages, {dense.shape[0]} vectors, manifest says "
            f"{meta.get('chunks')} — the three must agree")
        return None

    client = QdrantClient(":memory:")
    collection = meta.get("collection") or COLLECTION
    client.create_collection(
        collection,
        vectors_config={"dense": VectorParams(size=int(meta["dim"]),
                                              distance=Distance.COSINE)},
        sparse_vectors_config={"bm25": SparseVectorParams(modifier=Modifier.IDF)},
    )
    keys = ("chunk_id", "doc_id", "title", "source", "url", "section", "licence", "text")
    batch, points = 512, []
    for i, r in enumerate(rows):
        lo, hi = int(sp_off[i]), int(sp_off[i + 1])
        points.append(PointStruct(
            id=i,
            vector={"dense": dense[i].tolist(),
                    "bm25": SparseVector(indices=sp_idx[lo:hi].tolist(),
                                         values=sp_val[lo:hi].tolist())},
            payload={k: r[k] for k in keys if k in r},
        ))
        if len(points) >= batch:
            client.upsert(collection, points)
            points = []
    if points:
        client.upsert(collection, points)

    sparse = None
    if settings.RAG_HYBRID:
        try:
            from fastembed import SparseTextEmbedding
            sparse = SparseTextEmbedding(settings.RAG_SPARSE_MODEL)
        except Exception:  # noqa: BLE001 — sparse model missing/offline → dense-only
            sparse = None
    logger.info("RAG: built an in-process index from %s (%d passages, %.1f s)",
                path.name, len(rows), time.perf_counter() - t0)
    return {"client": client, "collection": collection,
            "dense": _text_embedding(), "sparse": sparse,
            "named": True, "has_sparse": True, "path": path, "mode": "memory"}


def _open_store():
    global _LOADED, _LOAD_STATE, _NPZ_REJECTED
    if _LOADED is not None:
        return _LOADED

    src = Path(VECTORS)
    npz = _npz_beside(src)
    if npz.exists():
        _NPZ_REJECTED = None
        try:
            loaded = _open_from_npz(npz, src.parent / "chunks.jsonl")
        except Exception as exc:  # noqa: BLE001 — a bad archive degrades, never crashes
            if isinstance(exc, RAGDeviceError):
                raise
            loaded = None
            _NPZ_REJECTED = f"{type(exc).__name__}: {exc}"
        if loaded is not None:
            _LOADED, _LOAD_STATE = loaded, None
            return _LOADED
        # Fall through to the directory. A refused archive is a reason to use the
        # index that IS trustworthy, not a reason to have no corpus — but the
        # refusal is kept and reported, because a service quietly running on the
        # slower, single-writer path is exactly the state an operator is most
        # likely to be wrong about.
        logger.warning("RAG: the portable index at %s was not used (%s) — falling "
                       "back to the on-disk store", npz, _NPZ_REJECTED)

    if not src.exists():
        _LOAD_STATE = "missing"
        return None
    path = _store_path(src)
    try:
        from qdrant_client import QdrantClient
        client = QdrantClient(path=str(path))
        # Resolve per-connection rather than trusting the module constant: a store
        # built before collections were versioned still answers under the old name,
        # and a half-finished migration must not take the working index with it.
        collection = _resolve_collection(client)
        info = client.get_collection(collection)  # raises if not built
        params = info.config.params
        named = isinstance(getattr(params, "vectors", None), dict)
        has_sparse = bool(getattr(params, "sparse_vectors", None))
        sparse = None
        if has_sparse and settings.RAG_HYBRID:
            try:
                from fastembed import SparseTextEmbedding
                sparse = SparseTextEmbedding(settings.RAG_SPARSE_MODEL)
            except Exception:  # noqa: BLE001 — sparse model missing/offline → dense-only
                sparse = None
        _LOADED = {"client": client, "collection": collection,
                   "dense": _text_embedding(),
                "sparse": sparse, "named": named, "has_sparse": has_sparse,
                   "path": path, "mode": "disk"}
        _LOAD_STATE = None
        return _LOADED
    except Exception as exc:  # noqa: BLE001 — missing store/deps → RAG simply unavailable
        if isinstance(exc, RAGDeviceError):
            raise
        _LOAD_STATE = _classify_load_failure(exc)
        if _LOAD_STATE == "locked":
            _warn_once(
                _LOAD_STATE, path,
                "RAG: the vector store at %s is held by another process — this worker "
                "has NO corpus lane and every search will return zero passages. Run one "
                "worker, or set PLATFORM_RAG_VECTORS_PRIVATE_COPY=1 so each process reads its "
                "own copy of the (read-only) store.", path)
        else:
            _warn_once(_LOAD_STATE, path,
                       "RAG: could not open the vector store at %s (%s: %s)",
                       path, type(exc).__name__, exc)
        return None


#: Whether the cross-encoder has ever been constructed successfully in this
#: process, and whether it is currently held. Split from ``_reranker`` itself so
#: a health probe can report the reranker's state WITHOUT constructing it — see
#: ``reranker_state``. Before that split, ``/ready`` called ``_reranker()`` every
#: 30 s (the container HEALTHCHECK interval), which pinned 1.04 GB of fp32
#: weights in memory for the life of the process and made any unload scheme
#: pointless: whatever you freed came straight back on the next probe.
_reranker_ever_built: Optional[bool] = None


def reranker_state() -> Optional[bool]:
    """``True``/``False`` once known, ``None`` if never asked — and never builds it.

    ``None`` means "not yet constructed", which a probe should read as "fine, it
    is lazy", not as "missing". The distinction matters because the reranker is
    1.04 GB and a probe that forces it turns a liveness check into the largest
    allocation the process makes.
    """
    if not settings.RAG_RERANK:
        return False
    return _reranker_ever_built


@lru_cache(maxsize=1)
def _reranker():
    """Lazy cross-encoder; None if disabled or unavailable (offline / model missing)."""
    global _reranker_ever_built
    if not settings.RAG_RERANK:
        return None
    try:
        try:
            from fastembed.rerank.cross_encoder import TextCrossEncoder
        except Exception:  # noqa: BLE001 — older fastembed layout
            from fastembed import TextCrossEncoder  # type: ignore
        built = TextCrossEncoder(
            model_name=settings.RAG_RERANK_MODEL,
            enable_cpu_mem_arena=settings.RAG_RERANK_ARENA,
            **_fastembed_provider_options(),
        )
        if settings.RAG_DEVICE == "cuda":
            _require_cuda_session(built, f"cross-encoder {settings.RAG_RERANK_MODEL}")
        _reranker_ever_built = True
        return built
    except RAGDeviceError:
        _reranker_ever_built = False
        raise
    except Exception as exc:  # noqa: BLE001
        _reranker_ever_built = False
        if settings.RAG_DEVICE == "cuda":
            raise RAGDeviceError(
                f"Could not initialize cross-encoder {settings.RAG_RERANK_MODEL} "
                f"on CUDA: {exc}") from exc
        return None


def available() -> bool:
    return _load() is not None


def store_state() -> str:
    """``"available"`` | ``"missing"`` | ``"locked"`` | ``"error: <ExcType>"``."""
    if _load() is not None:
        return "available"
    return _LOAD_STATE or "missing"


#: The degradation line for a store that will not open — ready for
#: ``main._degradations`` to emit verbatim. The two cases are named apart because
#: the operator response is completely different: "locked" means you are running
#: two processes against one single-writer store (fix the deployment, or turn the
#: private copy on); "unavailable" means the corpus is not there at all (fix the
#: image). One of those is a five-minute config change and the other is a rebuild,
#: and until now both printed the same sentence.
#:
#: To surface it, ``main._degradations`` emits ``rag_health["store_degradation"]``
#: with the old string as the fallback (the wiring test passes a dict without the
#: key). Note that would change ``/ready``: ``BLOCKING_DEGRADATIONS`` matches on the
#: ``rag_store_unavailable`` prefix, so a locked worker starts answering 200 unless
#: ``rag_store_locked`` is added there too. It should be — a worker with no corpus
#: lane should not take traffic — but it is a deliberate decision, not a side effect.
_STORE_DEGRADATIONS = {
    "missing": "rag_store_unavailable: no corpus lane, so no citable BODYE source",
    "locked": ("rag_store_locked: another process holds the Qdrant single-writer lock "
               "on {path} — this worker has no corpus lane and every search returns "
               "zero passages. Run one worker, or set PLATFORM_RAG_VECTORS_PRIVATE_COPY=1 "
               "so each process reads its own copy of the read-only store."),
}


def _reported_path(path) -> str:
    """A store path fit to leave the process.

    ``/status`` is rate-limited but not api-key guarded, and it spreads this
    record verbatim — so the default path printed the install root, i.e. the
    operator's home directory, to anyone who asked. Relative to the repo it is
    ``data/knowledge/vectors``, which is the part that answers "which store am I
    reading". A path the operator set themselves is left as they wrote it: it is
    their own string, and shortening it would cost the only thing it is for. The
    log lines keep the absolute path — those stay on the server.

    The separator is normalised because this is a WIRE FORMAT, not a log line: it
    is the value of ``vectors_path`` on ``/status``, so a client may compare it,
    key on it, or diff two deployments' records against each other. ``str()``
    spells a path with the separator of whichever machine happened to answer, which
    made the same store report ``data/knowledge/vectors`` from the Linux VPS and
    ``data\\knowledge\\vectors`` from a developer box — one field, two values, no
    difference behind them. On Linux ``as_posix()`` is byte-for-byte what ``str()``
    returned (``PurePosixPath`` renders them identically), so the deployed wire
    value does not move; on Windows it is the same path spelled with ``/``.
    """
    p = Path(path)
    try:
        p = p.relative_to(REPO_DIR)
    except ValueError:
        pass
    return p.as_posix()


def store_degradation(state: Optional[str] = None) -> Optional[str]:
    """The degradation line for the store, or None when it is open.

    Pass ``state`` when the caller already has it: deriving it here calls
    ``_load()`` again, which on a store that will not open means a second full
    open attempt — and ``check_health`` runs on every ``/ready`` probe, 30 s apart.
    """
    state = state or store_state()
    if state == "available":
        return None
    loaded_from = _PRIVATE_COPY or VECTORS
    template = _STORE_DEGRADATIONS.get(
        state, "rag_store_unavailable: the store at {path} could not be opened (" + state + ")")
    return template.format(path=_reported_path(loaded_from))


def hybrid() -> bool:
    """True if the loaded store + models support dense+sparse fusion."""
    loaded = _load()
    return bool(loaded and loaded["has_sparse"] and loaded["sparse"] is not None)


def check_health() -> dict:
    """Return RAG subsystem health for the /status endpoint and warn on degraded retrieval."""
    global hybrid_sparse_available
    loaded = _load()
    store_ok = loaded is not None
    has_sparse = bool(loaded and loaded["has_sparse"] and loaded["sparse"] is not None)
    # Reported, never forced. `/health` and `/ready` both reach this, and the
    # container probes `/ready` every 30 s: calling `_reranker()` here made a
    # 1.04 GB allocation a side effect of a health check. `None` (never asked)
    # is reported as available-when-configured, because it is — lazily.
    rr_state = reranker_state()
    has_reranker = rr_state is not False
    hybrid_sparse_available = has_sparse
    if store_ok and not hybrid_sparse_available:
        logger.warning(
            "RAG: hybrid sparse retrieval unavailable — BM25 index or sparse model missing. "
            "Search is running in dense-only (basic) mode; exact-term searches may be less precise."
        )
    # Resolve model name from the loaded dense embedder, falling back to settings.
    model_name = settings.RAG_MODEL
    if loaded:
        try:
            model_name = loaded["dense"].model_name
        except Exception:  # noqa: BLE001
            pass
    # The index records the encoder it was built with. Querying it with a different
    # one returns plausible neighbours in the wrong vector space and nothing errors —
    # the failure looks like poor retrieval, not a misconfiguration, so it is the kind
    # that survives for months. Report the disagreement rather than average over it.
    index_model = _index_model(loaded.get("collection") if loaded else None)
    # Derived from the `_load()` already done above — `store_degradation()` would
    # otherwise re-derive it and open the store a second time on every probe.
    store = "available" if store_ok else (_LOAD_STATE or "missing")
    return {
        "store_available": store_ok,
        # Three states, not a bool: a store that is LOCKED by a second process and a
        # store that is ABSENT both read as `store_available: False`, and the fixes
        # have nothing in common. `store_degradation` is the line to print.
        "store_state": store,
        "store_locked": store == "locked",
        "store_degradation": None if store_ok else store_degradation(store),
        "vectors_path": _reported_path(loaded.get("path") if loaded else VECTORS),
        # "memory" (built at boot from the portable vectors.npz — no lock, no copy,
        # no reaper) or "disk" (the single-writer Qdrant directory). The whole
        # private-copy apparatus exists only for the second, so which one is running
        # decides whether half this record means anything.
        "store_mode": (loaded.get("mode") if loaded else None),
        "vectors_private_copy": _PRIVATE_COPY is not None,
        # Present only when a portable index WAS shipped and was refused. A service
        # silently running on the slower single-writer path is the state an operator
        # is most likely to be wrong about, and a digest mismatch here means the
        # vectors and the passages disagree — which retrieval cannot detect for
        # itself, because wrong-but-plausible neighbours look exactly like right ones.
        "portable_index_rejected": npz_rejected(),
        "hybrid_sparse_available": hybrid_sparse_available,
        "reranker_available": has_reranker,
        "embedding_model": model_name,
        "index_model": index_model,
        # Three states, not two. A missing manifest is not a match and not a
        # mismatch, and reporting it as True claimed a verification that never
        # happened — the same overclaim as reporting it as a failure, pointing the
        # other way.
        "model_matches_index": "unknown" if index_model is None else (index_model == model_name),
        # The encoder is what decides this, not aspiration: bge-small-en-v1.5 is an
        # English-only model. This key used to list twenty languages, which is the
        # multilingual claim the E5 experiment was run to earn and did not
        # (recall@6 fell), so advertising it was an unbacked promise.
        "query_languages_supported": ["en"],
        "query_language_note": (
            f"{model_name} is an English-language encoder; the corpus is English. "
            "Non-English queries are embedded in an English vector space and "
            "retrieval quality degrades — it does not fail loudly."
        ),
    }


#: Geometric decay of the per-rank text budget. 0.72 gives the top hit ~2.7x
#: the sixth's — enough to carry a median 1,550-char chunk whole.
_RANK_DECAY = 0.72


def _model_dim(model: str) -> int | None:
    """The configured encoder's output width, per fastembed."""
    try:
        from fastembed import TextEmbedding

        for spec in TextEmbedding.list_supported_models():
            if spec["model"] == model:
                return int(spec["dim"])
    except Exception:  # noqa: BLE001 — availability is not a runtime failure
        pass
    return None


def _index_model(collection: str | None = None) -> str | None:
    """The encoder that built the index actually being queried.

    A versioned collection carries its encoder in its name, so the name is the
    authority. The manifest is NOT: it records the last index built, and once a
    second index exists beside the first that is a different thing entirely — after
    building an e5 index next to the bge one, the manifest said e5 while the runtime
    queried bge, so a check trusting it reported a mismatch that was not real.

    For a legacy, unversioned collection there is no name to read, so fall back to
    the manifest only when its dimension matches what the configured encoder
    produces. Dimension cannot be stale in the way a model name can: an index of the
    wrong width is provably not this encoder's.
    """
    name = collection or COLLECTION
    prefix = _LEGACY_COLLECTION + "__"
    if name.startswith(prefix):
        suffix = name[len(prefix):]
        return MODEL if suffix == MODEL.split("/")[-1].replace(".", "_") else suffix

    try:
        import json
        from pathlib import Path

        manifest = Path(__file__).resolve().parents[2] / "data" / "knowledge" / "manifest.json"
        if not manifest.exists():
            return None
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        recorded, dim = payload.get("embedding_model"), payload.get("dim")
        want = _model_dim(MODEL)
        if want is not None and dim is not None and int(dim) != want:
            # The manifest describes a different index than the one in use. Saying
            # nothing is honest; naming the wrong encoder is not.
            return None
        return recorded
    except Exception:  # noqa: BLE001 — a missing manifest is not a runtime failure
        return None


# ═══════════════════════════════════════════════════════════════════════════
# R2.9 — MaxP: score a long passage in windows and keep the best one.
# ═══════════════════════════════════════════════════════════════════════════
#
# THE GAP, MEASURED ON THE COMMITTED CORPUS 2026-09-11. `bge-reranker-base` is a
# 512-token cross-encoder, so it reads roughly the first 2,048 characters of
# whatever it is handed and DISCARDS the rest without saying so:
#
#     5,740 chunks, median 1,556 chars, p90 4,390, max 93,892
#     1,413 chunks (24.6 %) are longer than the judge can read
#     1,846 chunks (32.2 %) are longer than the windowing threshold
#
# So a quarter of the corpus is ranked on its opening paragraph. A criterion
# stated in the third paragraph of a Passipedia article is invisible to the one
# precision component in the pipeline — and `_rerank`'s own docstring is about
# exactly this hazard one level up, where the caller must not hand it a display
# prefix. The same mistake was being made by the model's context window instead
# of by a caller.
#
# MaxP is the standard answer (Dai & Callan 2019): split, score every window
# against the query, and take the MAXIMUM rather than the mean. Maximum because
# relevance is not diluted by length — one paragraph that answers the question
# makes the passage relevant, and averaging would punish a long document for the
# parts that merely surround its answer.

#: Windows are measured in CHARACTERS, not tokens, and that is deliberate.
#: `TextCrossEncoder` takes strings and does its own tokenisation, so a token
#: count here would be a second guess at its tokeniser. 512 tokens is ~2,048
#: characters of English prose; the window is set below that so a window never
#: itself gets truncated, and the stride overlaps so a sentence spanning a
#: boundary is whole in one of the two windows that contain it.
RERANK_WINDOW_CHARS = 1_600
RERANK_STRIDE_CHARS = 1_200


def _windows(text: str) -> list[str]:
    """`text` as overlapping windows, or `[text]` when it already fits.

    A passage under the threshold produces ONE window and is therefore scored
    exactly as it was before this existed — which is what keeps the change
    confined to the quarter of the corpus that was losing text.
    """
    if not settings.RAG_RERANK_MAXP:
        return [text]
    if len(text) <= settings.RAG_RERANK_WINDOW_MIN_CHARS:
        return [text]
    out: list[str] = []
    start = 0
    cap = max(1, settings.RAG_RERANK_MAX_WINDOWS)
    while start < len(text) and len(out) < cap:
        out.append(text[start:start + RERANK_WINDOW_CHARS])
        if start + RERANK_WINDOW_CHARS >= len(text):
            break
        start += RERANK_STRIDE_CHARS
    return out


def _rerank(query: str, rows: list[dict], k: int) -> list[dict]:
    """Cross-encoder rerank. Expects ``rows[i]["text"]`` to be the FULL passage
    text (not the RAG_SNIPPET_CHARS display prefix) — the caller (search()) must
    truncate for display only after this returns, otherwise the one precision
    component in the pipeline is scoring a truncated prefix instead of the
    passage it is meant to judge.

    Long passages are scored in WINDOWS and keep their best one (R2.9, MaxP).
    Every window of every row goes into ONE `rerank` call, because the cost of
    this stage is dominated by the number of round trips and not by the token
    count — splitting it per row would multiply the latency the windows are
    meant to be worth.
    """
    rr = _reranker()
    if rr is None or len(rows) <= 1:
        return rows[:k]
    try:
        # One flat batch, plus the row each window belongs to.
        passages: list[str] = []
        owner: list[int] = []
        for i, r in enumerate(rows):
            for window in _windows(r["text"]):
                passages.append(window)
                owner.append(i)

        scores = list(rr.rerank(query, passages))
        if len(scores) != len(passages):
            # The provider returned a shape nobody promised. Keep the fused
            # order rather than pairing scores with the wrong passages — a
            # silently misaligned rerank is worse than no rerank.
            if settings.RAG_DEVICE == "cuda":
                raise RAGDeviceError(
                    f"CUDA cross-encoder returned {len(scores)} scores for "
                    f"{len(passages)} passages")
            logger.warning("rerank returned %d scores for %d passages; keeping "
                           "the fused order", len(scores), len(passages))
            return rows[:k]

        best: dict[int, float] = {}
        windows_per_row: dict[int, int] = {}
        for idx, score in zip(owner, scores):
            value = float(score)
            if idx not in best or value > best[idx]:
                best[idx] = value
            windows_per_row[idx] = windows_per_row.get(idx, 0) + 1
        bodye_weight = settings.RAG_BODYE_BUILDING_SCORE_WEIGHT
        for i, r in enumerate(rows):
            score = best.get(i, 0.0)
            # R2.10: static source down-weight. Applied here — after the cross-
            # encoder has scored every passage but before the sort — so building
            # records that occupy the top slots by raw score can be demoted,
            # allowing non-building chunks to surface. Only effective when the
            # gold chunk IS already in the 30-candidate pool; pool-pollution
            # misses (where the gold is never retrieved) are unaffected.
            if bodye_weight < 1.0 and r.get("source") == "BODYE certified buildings":
                score *= bodye_weight
            r["rerank_score"] = score
            if windows_per_row.get(i, 1) > 1:
                # Visible in a spilled render and in the evidence ledger: a
                # score that came from a window is a different claim from one
                # that read the whole passage.
                r["rerank_windows"] = windows_per_row[i]
        rows.sort(key=lambda r: r.get("rerank_score", 0.0), reverse=True)
    except RAGDeviceError:
        raise
    except Exception as exc:  # noqa: BLE001 — CPU fallback is graceful; CUDA is strict
        if settings.RAG_DEVICE == "cuda":
            raise RAGDeviceError(f"CUDA cross-encoder inference failed: {exc}") from exc
        return rows[:k]
    return rows[:k]


def _source_filter(source: str | None):
    if not source:
        return None
    from qdrant_client.models import FieldCondition, Filter, MatchValue
    return Filter(must=[FieldCondition(key="source", match=MatchValue(value=source))])


#: What scale a point's ``.score`` is on. THE WHOLE DEFECT WAS THAT NOTHING SAID.
#:
#: A dense query returns a cosine in 0..1, where 0.5 is a real statement about
#: similarity. A hybrid query returns Qdrant's RRF score, where the rank-1 point
#: of ANY prefetch is ``1/((0+1)/1 + 2 - 1)`` = **exactly 0.5** regardless of how
#: relevant it is — verified in `qdrant_client/hybrid/fusion.py`. Both arrived as
#: `score`, and `classify` compared whichever it got against a cosine threshold
#: of 0.5, so with the reranker unavailable **every non-empty hybrid result was
#: `grounded`**, including a query about nothing in the corpus.
#:
#: The names exist so that a future threshold cannot be compared against a scale
#: it was not written for. A scale with no threshold is not silently accepted.
SCORE_RRF = "rrf"
SCORE_COSINE = "cosine"
SCORE_RERANK = "rerank"


# ═══════════════════════════════════════════════════════════════════════════
# R2.8 — query union: the original query AND an English translation of it.
# ═══════════════════════════════════════════════════════════════════════════
#
# WHY THE POOL AND NOT THE RANKING. `tests/test_retrieval_gate.py` traced the
# misses that keep recall at 86/109 and found them in the RETRIEVER, not the
# judge: for two of them the first-stage pool is 150 of 150 certified-building
# records and the criterion chunk is not in it at any depth. "No reranking can
# reach a chunk the retriever never returns." So this adds a second pair of
# prefetches rather than a cleverer sort.
#
# It is worse across languages for a stated reason: `bge-small-en-v1.5` is an
# ENGLISH encoder, and the criteria text it must reach is English, while a
# building record's place names and standardised phrasing are closer to
# language-neutral. A German query therefore lands nearer the buildings than
# near the criterion. Translating the query moves it into the space the target
# chunks live in.
#
# THE TRANSLATION IS FOR RETRIEVAL AND IS NEVER SHOWN. It does not reach the
# model, the citation, or the reader — the reranker scores against the ORIGINAL
# query, so the ordering the user gets is still an answer to what they asked.

#: Function words. ASCII-folded on purpose: the gold set is transliterated
#: ("fuer", "termicos"), so an accent-dependent rule would score zero on exactly
#: the queries this exists for.
_EN_WORDS = {
    "the", "is", "are", "what", "which", "how", "does", "do", "for", "of", "in",
    "a", "an", "and", "to", "with", "on", "at", "by", "from", "this", "that",
    "must", "should", "can", "value", "why", "when", "where", "were",
    "it", "its", "be", "has", "have", "there", "between", "than", "or", "if",
}
_OTHER_WORDS = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer", "ist",
    "sind", "fuer", "wie", "welcher", "welche", "welches", "im", "ohne",
    "mit", "nach", "bei", "wird", "werden", "hoch", "gilt", "und", "auf", "von",
    "zu", "als", "nicht", "bezogen", "muss",
    "que", "cual", "cuales", "como", "se", "la", "el", "los", "las", "para",
    "con", "una", "uno", "del", "por", "es", "son", "esta", "este", "cuanto",
    "cuanta", "sobre", "entre", "sin", "hay", "tiene", "debe", "realiza",
    "quelle", "quel", "quels", "quelles", "est", "le", "les", "une",
    "dans", "pour", "au", "aux", "sur", "avec", "sans", "ce", "cette",
    "combien", "doit", "peut", "sa", "son", "ses", "sous",
    "wat", "het", "een", "voor", "hoe", "moet", "aan",
    "che", "di", "il", "per", "quale", "quali", "nella",
    "delle", "dei", "hanno", "sulla",
}
#: A word on both lists decides nothing, so it is removed from BOTH rather than
#: left to credit whichever set happens to be checked first.
_AMBIGUOUS_WORDS = _EN_WORDS & _OTHER_WORDS
_EN_WORDS -= _AMBIGUOUS_WORDS
_OTHER_WORDS -= _AMBIGUOUS_WORDS

_QUERY_WORD = re.compile(r"[a-z]+")


def looks_english(query: str) -> bool:
    """Language detection with no model and no network. 110/110 on the gold set.

    Two rules, and the second is not redundant. A CJK query contains no `[a-z]`
    at all, so a word-only test finds nothing, falls through to its default and
    calls Japanese English — three of the four `MULTILINGUAL_OTHER` gold queries
    are exactly that. Script decides those; function words decide the rest,
    because the gold set is ASCII-transliterated and has no accents to read.

    Ties go to English: the cost of a false "English" is one missed translation,
    and the cost of a false "not English" is an LLM call on every query.
    """
    latin = sum(1 for ch in query if "a" <= ch.lower() <= "z")
    letters = sum(1 for ch in query if ch.isalpha())
    if letters and latin / letters < 0.5:
        return False
    words = _QUERY_WORD.findall(query.lower())
    if not words:
        return True
    return (sum(w in _EN_WORDS for w in words)
            >= sum(w in _OTHER_WORDS for w in words))


_TRANSLATE_PROMPT = (
    "Translate this building-physics question into English. Keep every number, "
    "unit, product name and standard reference exactly as written. Return ONLY "
    "the translation, with no explanation.\n\nQuestion: {query}\nEnglish:")

#: Translations are pure functions of the query, so they are cached for the
#: life of the process. `eval.py` runs the same 110 queries repeatedly and a
#: paired A/B has to compare the same translation both times, not two samples
#: from a non-deterministic model.
_TRANSLATION_CACHE: dict[str, str] = {}


def translate_for_retrieval(query: str) -> str:
    """An English rendering of `query`, used ONLY to widen the retrieval pool.

    Returns the original on every failure — no key, no SDK, a timeout, an empty
    reply. A degraded translation path must cost recall, never an error: this
    runs inside `search`, and `search` is on the answer path.
    """
    if query in _TRANSLATION_CACHE:
        return _TRANSLATION_CACHE[query]

    # THE LIVE CONFIG PATH, not `settings.LLM_KEY`. `rewrite_query` — the
    # function this unit was told to reuse — reads LLM_KEY/LLM_BASE_URL/
    # LLM_MODEL_FAST, and measured 2026-09-10 all three resolve EMPTY on this
    # deployment. So it was not merely uncalled: called, it would have returned
    # the query unchanged every time. The working chain is the one `brain._client`
    # uses, and this uses the same one.
    # LLM_PROVIDERS, not LLM_PROVIDER: the singular holds the RAW env string, and
    # `PLATFORM_LLM_PROVIDER` legitimately carries a comma list because LLM_PROVIDERS
    # falls back to reading it. Measured on a deployment configured
    # `PLATFORM_LLM_PROVIDER=deepseek,anthropic`: PROVIDER_CONFIG has no key of that
    # name, so cfg was {}, the key lookup read "", and every query translated to
    # itself — silently, because this path returns the original on any failure.
    provider = settings.LLM_PROVIDERS[0] if settings.LLM_PROVIDERS else "deepseek"
    cfg = settings.PROVIDER_CONFIG.get(provider) or {}
    key = os.environ.get(cfg.get("api_key_env", ""))
    if not key:
        return query
    try:
        from openai import OpenAI
    except ImportError:
        return query
    try:
        client = OpenAI(api_key=key,
                        base_url=settings.provider_api_base(provider)
                        or "https://api.deepseek.com",
                        timeout=float(settings.RAG_TRANSLATE_TIMEOUT_S),
                        max_retries=1)
        reply = client.chat.completions.create(
            model=settings.provider_model(provider, fast=True),
            messages=[{"role": "user",
                       "content": _TRANSLATE_PROMPT.format(query=query)}],
            max_tokens=settings.RAG_TRANSLATE_MAX_TOKENS,
            extra_body={"thinking": {"type": "disabled"}},
        )
        out = (reply.choices[0].message.content or "").strip()
    except Exception:  # noqa: BLE001 — a retrieval aid never fails a search
        logger.warning("query translation failed — retrieving with the original",
                       exc_info=True)
        return query
    if not out:
        return query
    _TRANSLATION_CACHE[query] = out
    logger.debug("query union: %r -> %r", query, out)
    return out


def union_query(query: str) -> str | None:
    """The English half of the union, or None when the query is already English."""
    if not settings.RAG_QUERY_UNION or looks_english(query):
        return None
    translated = translate_for_retrieval(query)
    # A "translation" identical to the input bought nothing and must not cost a
    # second pair of prefetches.
    return translated if translated.strip() != query.strip() else None


def _points(loaded: dict, query: str, cand: int, flt):
    """Retrieve `cand` candidates — hybrid (dense+BM25→RRF) when available, else dense.

    Returns ``(points, score_kind)``: the caller must know which scale it got.
    """
    client, dense = loaded["client"], loaded["dense"]
    qtext = f"{settings.RAG_QUERY_INSTRUCTION}{query}"
    qv = list(dense.embed([qtext]))[0].tolist()

    if loaded["has_sparse"] and loaded["sparse"] is not None:
        from qdrant_client import models as qm
        sq = list(loaded["sparse"].query_embed(query))[0]
        prefetch = [
            qm.Prefetch(query=qv, using="dense", limit=cand, filter=flt),
            qm.Prefetch(
                query=qm.SparseVector(indices=sq.indices.tolist(), values=sq.values.tolist()),
                using="bm25", limit=cand, filter=flt),
        ]
        # R2.8: the same two lanes again, over an English rendering of the
        # query. FOUR prefetches under ONE RRF, so the union is fused by rank
        # rather than concatenated — a chunk both halves find rises, and the
        # judge's pool size is unchanged, which is why rerank latency does not
        # move.
        english = union_query(query)
        if english:
            ev = list(dense.embed(
                [f"{settings.RAG_QUERY_INSTRUCTION}{english}"]))[0].tolist()
            esq = list(loaded["sparse"].query_embed(english))[0]
            prefetch += [
                qm.Prefetch(query=ev, using="dense", limit=cand, filter=flt),
                qm.Prefetch(
                    query=qm.SparseVector(indices=esq.indices.tolist(),
                                          values=esq.values.tolist()),
                    using="bm25", limit=cand, filter=flt),
            ]
        return client.query_points(
            loaded.get("collection") or COLLECTION,
            prefetch=prefetch,
            query=qm.FusionQuery(fusion=qm.Fusion.RRF),
            limit=cand, with_payload=True,
        ).points, SCORE_RRF
    if loaded["named"]:
        return client.query_points(loaded.get("collection") or COLLECTION, query=qv,
                                   using="dense", limit=cand,
                                   query_filter=flt, with_payload=True).points, SCORE_COSINE
    # legacy unnamed-vector store
    return client.query_points(loaded.get("collection") or COLLECTION, query=qv, limit=cand,
                               query_filter=flt, with_payload=True).points, SCORE_COSINE


def search(query: str, k: int = 6, source: str | None = None) -> list[dict]:
    loaded = _load()
    if loaded is None or not query.strip():
        return []
    # The one span this module opens. It carries the SHAPE of the retrieval — k, the
    # namespace, how many rows survived the threshold — and never the query or the
    # passages. A corpus held under licence must not be reproduced into an
    # observability backend by the side door, and a user's question is their words.
    with otel.span(otel.RETRIEVAL, k=k, source=source or "") as _span:
        return _search_inner(query, k, source, _span)


def _search_inner(query: str, k: int, source: str | None, _span) -> list[dict]:
    loaded = _load()
    if loaded is None:
        return []
    try:
        cand = max(k, settings.RAG_CANDIDATES)
        pts, score_kind = _points(loaded, query, cand, _source_filter(source))
        rows = []
        for p in pts:
            pl = p.payload or {}
            rows.append({
                "chunk_id": pl.get("chunk_id", ""),
                # full text kept through reranking — the cross-encoder must score the
                # whole passage, not a display-length prefix (see _rerank). Truncated
                # to RAG_SNIPPET_CHARS only after rerank + threshold, right before return.
                "text": pl.get("text", "") or "",
                "title": pl.get("title", ""),
                "source": pl.get("source", ""),
                "url": pl.get("url", ""),
                "section": pl.get("section", ""),
                "licence": pl.get("licence", ""),
                "score": round(float(p.score), 4),
                # Which scale `score` is on, so nothing downstream has to guess.
                "score_kind": score_kind,
            })
        rows = _rerank(query, rows, k)
        thr = settings.RAG_MIN_SCORE
        if thr:
            rows = [r for r in rows if r.get("rerank_score", r.get("score", 0.0)) >= thr]
        rows = rows[:k]
        _allocate_snippets(rows)
        _span.set("hits", len(rows))
        return rows
    except RAGDeviceError:
        raise
    except Exception:  # noqa: BLE001
        return []



#: Licence labels whose material Platform holds under a licence rather than owning.
#:
#: `data/knowledge/SOURCES.md` is the authority and states the rule in words: the
#: PHPP manual, the MosArt course material and the PHPP templates are "licensed, not
#: owned", to be surfaced "only as short, attributed snippets with a link back" and
#: "never reproduced wholesale". Until now that rule lived only in prose, and the
#: retrieval path spent the same 2,400-character budget on a page of the PHPP manual
#: as on a public certified-building record. The other three labels — `public`
#: (BODYE's own building database), `passipedia-free` and `internal` (the platform's own
#: documents) — carry no such restriction.
#:
#: Taken from the corpus itself, measured 2026-09-07: 2,220 chunks
#: `mosart-licensed-internal`, 955 `bodye-licensed-internal`, 1,606 `public`, 676
#: `passipedia-free`, 280 `internal`. A licence label the corpus grows later and
#: this set does not know is treated as unrestricted — deliberately, because a
#: guessing ceiling applied to an unknown label would be a silent policy nobody
#: chose. `test_rag.py` asserts this set against the labels actually in the corpus,
#: so a new licensed source cannot arrive unnoticed.
LICENSED_SNIPPET_LICENCES = frozenset({
    "bodye-licensed-internal",
    "mosart-licensed-internal",
})


def _snippet_ceiling(licence: str | None) -> int:
    """The most text one passage of this licence may show."""
    if (licence or "") in LICENSED_SNIPPET_LICENCES:
        return min(settings.RAG_SNIPPET_CHARS_LICENSED, settings.RAG_SNIPPET_CHARS)
    return settings.RAG_SNIPPET_CHARS


def _spend_licence_budget(rows: list[dict], alloc: list[int], *, floor: int) -> None:
    """Cap the TOTAL characters one answer shows from each licensed source, in place.

    A per-passage ceiling alone does not bound an answer: six passages of the PHPP
    manual at the per-passage limit is still six times the per-passage limit of one
    licensed book in a single reply. This spends a per-answer, per-licence budget
    down the ranks — the passages the judge liked best get their full allowance, and
    the ones below get what is left.

    THE FLOOR WINS. A passage cut to nothing is a citation the reader cannot check,
    which is a worse failure than a slightly longer quotation: the platform's claim
    is that every number is traceable to the text it came from. So an exhausted
    budget shrinks a passage to ``RAG_SNIPPET_MIN_CHARS``, never below, and the
    resulting total may exceed the budget when many licensed passages rank together.
    That is a deliberate ordering of two obligations, not an oversight.
    """
    budget = settings.RAG_SNIPPET_LICENCE_BUDGET_CHARS
    if budget <= 0:
        return
    left: dict[str, int] = {}
    for i, r in enumerate(rows):
        lic = r.get("licence") or ""
        if lic not in LICENSED_SNIPPET_LICENCES:
            continue
        remaining = left.setdefault(lic, budget)
        grant = max(floor, min(alloc[i], remaining))
        alloc[i] = grant
        left[lic] = max(0, remaining - grant)


def _allocate_snippets(rows: list[dict]) -> None:
    """Spend the passage-text budget by rank, in place.

    A flat per-passage cap spends as much on the passage the cross-encoder ranked
    sixth as on the one it ranked first. At 700 chars that truncated 87% of chunks
    and dropped 76% of the characters retrieved, while leaving ~1,800 chars of the
    tool payload unspent — the retrieval was fine and the answer was starved.

    Weights decay geometrically, then anything a short passage does not need is
    handed back to the passages still truncated, so the budget is actually spent.
    """
    if not rows:
        return
    budget = settings.RAG_SNIPPET_BUDGET_CHARS
    floor = settings.RAG_SNIPPET_MIN_CHARS

    # A ceiling PER ROW, not one for the answer: a passage from the licensed PHPP
    # manual and one from a free Passipedia article are not the same permission.
    ceilings = [_snippet_ceiling(r.get("licence")) for r in rows]

    weights = [_RANK_DECAY ** i for i in range(len(rows))]
    total = sum(weights) or 1.0
    alloc = [min(c, int(budget * w / total)) for c, w in zip(ceilings, weights)]

    # Hand back what short passages do not use, to whoever is still cut off.
    # A licensed passage clamped by its own ceiling is not "needy" — the spare goes
    # to passages that may actually use it, which is the point of clamping first
    # rather than trimming at the end.
    for _ in range(3):
        spare = sum(a - len(r["text"]) for a, r in zip(alloc, rows) if len(r["text"]) < a)
        if spare <= 0:
            break
        needy = [i for i, (a, r) in enumerate(zip(alloc, rows))
                 if len(r["text"]) > a and a < ceilings[i]]
        if not needy:
            break
        share = spare // len(needy)
        if share <= 0:
            break
        for i in needy:
            alloc[i] = min(ceilings[i], alloc[i] + share)

    _spend_licence_budget(rows, alloc, floor=floor)

    for r, a in zip(rows, alloc):
        text = r["text"]
        if len(text) <= a:
            r["snippet_truncated"] = False
            continue
        cut = max(a, floor)
        # Break on a sentence end when one is near, so the passage does not end
        # mid-number — a half-printed threshold is worse than a shorter passage.
        window = text[:cut]
        stop = max(window.rfind(". "), window.rfind(".\n"))
        if stop > cut * 0.6:
            window = window[:stop + 1]
        r["text"] = window
        r["snippet_truncated"] = True
        r["full_chars"] = len(text)


def _passage_score(p: dict) -> float:
    """Effective relevance score for a passage — the post-rerank cross-encoder logit
    when present, else the fused (cosine/RRF) score. Mirrors ``search()``'s filter
    precedence (``rerank_score`` preferred over ``score``). Rejects ``None`` and NaN."""
    rs = p.get("rerank_score")
    if isinstance(rs, (int, float)) and rs == rs:  # reject None and NaN
        return float(rs)
    s = p.get("score", 0.0)
    return float(s) if isinstance(s, (int, float)) else 0.0


def classify(query: str, k: int = 6, source: str | None = None) -> dict:
    """Deterministic relevance gate between retrieval and answer generation.

    Runs :func:`search` once and classifies the result into one of three levels:

      - ``"grounded"`` — ≥1 passage with a post-rerank score ≥ the high threshold.
      - ``"weak"`` — passages returned, but none clears the high threshold.
      - ``"none"`` — the corpus was searched and matched nothing.
      - ``"unavailable"`` — the corpus could not be searched at all. Distinct from
        ``"none"``: an absent corpus is a degraded service, not evidence of absence.

    Pure threshold logic (no LLM call). The caller uses ``level`` to decide whether to
    answer from grounded context with inline citations, answer parametrically with no
    injected context (honest, no fake citations), or say "I don't have specific data
    on that". Returns ``{"level", "passages", "top_score"}`` where ``top_score`` is the
    best effective score across the returned passages (0.0 when empty).
    """
    passages = search(query, k=k, source=source)
    top_score = max((_passage_score(p) for p in passages), default=0.0)
    if not passages:
        # "the corpus says nothing" and "there is no corpus" are different answers:
        # the first is an honest I-don't-know, the second is a degraded service that
        # must not be reported as an absence of evidence.
        level = "none" if available() else "unavailable"
    elif any("rerank_score" in p for p in passages):
        # The judge ran. Its logits are the scale RAG_GROUNDED_SCORE was written
        # for (~-12..+12), and this is the ordinary production path.
        level = "grounded" if top_score >= settings.RAG_GROUNDED_SCORE else "weak"
    else:
        # NO JUDGE. The remaining score is whatever `_points` returned, and that
        # is where this gate used to be inert.
        #
        # A dense query gives a cosine, and 0.5 is a real statement about
        # similarity. A HYBRID query gives Qdrant's RRF score, where the rank-1
        # point of any prefetch scores exactly `1/((0+1)/1 + 2 - 1)` = 0.5 —
        # read from `qdrant_client/hybrid/fusion.py`, not inferred — no matter
        # how irrelevant it is. Both arrived here as `score` and were compared
        # against RAG_GROUNDED_SCORE_COSINE = 0.5, so `0.5 >= 0.5` made EVERY
        # non-empty hybrid result "grounded". The gate could not say "weak", and
        # `retrieval_env.json` records a deployment configuration that runs with
        # the reranker off.
        #
        # The fix is to measure the thing the threshold describes. One extra
        # dense-only query, on the path where the reranker is already missing —
        # so the ordinary path pays nothing — and a cosine to compare against a
        # cosine threshold. If that query cannot run, the honest answer is
        # "weak": an unmeasurable score is not evidence of grounding.
        kind = passages[0].get("score_kind")
        if kind == SCORE_COSINE:
            cosine = top_score
        else:
            cosine = _dense_top_score(query, k=k, source=source)
        level = ("grounded" if cosine is not None
                 and cosine >= settings.RAG_GROUNDED_SCORE_COSINE else "weak")
    return {"level": level, "passages": passages, "top_score": round(top_score, 4)}


def _dense_top_score(query: str, *, k: int, source: str | None) -> float | None:
    """The best DENSE cosine for this query, or None if it cannot be measured.

    Only called when the reranker is unavailable and the fused score is an RRF
    rank artefact rather than a similarity. Deliberately not cached: this path
    runs when the platform is already degraded, and a stale grounding decision
    is worse than one extra query.
    """
    loaded = _load()
    if loaded is None or not query.strip():
        return None
    try:
        client, dense = loaded["client"], loaded["dense"]
        qtext = f"{settings.RAG_QUERY_INSTRUCTION}{query}"
        qv = list(dense.embed([qtext]))[0].tolist()
        flt = _source_filter(source)
        kwargs = {"limit": max(1, k), "query_filter": flt, "with_payload": False}
        if loaded["named"]:
            kwargs["using"] = "dense"
        pts = client.query_points(
            loaded.get("collection") or COLLECTION, query=qv, **kwargs).points
        return max((float(p.score) for p in pts), default=0.0)
    except Exception:  # noqa: BLE001 — an unmeasurable score is not a grounded one
        logger.warning("could not measure a dense cosine for the grounding gate; "
                       "reporting weak", exc_info=True)
        return None


# ── query rewrite (agentic pre-retrieval) ──────────────────────────────────────

_REWRITE_PROMPT = """Rewrite this building-physics query for a technical knowledge-base search.
- Expand acronyms (e.g., MVHR → Mechanical Ventilation with Heat Recovery)
- Add Passive House context terms if relevant
- Keep it concise (≤50 words)
- Return ONLY the rewritten query, no explanation.

User query: {query}
Rewritten:"""


async def rewrite_query(user_query: str, client=None) -> tuple[str, dict]:
    """Rewrite a user query with the cheap LLM tier (V4-Flash) to improve retrieval recall.

    Returns ``(rewritten_query, meta)`` where *meta* carries token counts and the
    model used (for cost tracking).  Degrades gracefully: returns the original query
    when the LLM key is missing, the SDK is not installed, or the call fails.
    """
    if not user_query.strip():
        return user_query, {}

    if client is None:
        key = settings.LLM_KEY
        if not key:
            logger.debug("rewrite_query: no LLM key configured — returning original query")
            return user_query, {"note": "no LLM key configured"}
        try:
            from openai import AsyncOpenAI
        except ImportError:
            logger.debug("rewrite_query: openai SDK not installed")
            return user_query, {"note": "openai SDK not installed"}
        client = AsyncOpenAI(
            api_key=key, base_url=settings.LLM_BASE_URL,
            timeout=15.0, max_retries=1,
        )

    prompt = _REWRITE_PROMPT.format(query=user_query)

    try:
        response = await client.chat.completions.create(
            model=settings.LLM_MODEL_FAST,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=80,
            stream=False,
        )
        rewritten = (response.choices[0].message.content or "").strip()
        usage = response.usage
        meta = {
            "model": settings.LLM_MODEL_FAST,
            "prompt_tokens": usage.prompt_tokens if usage else 0,
            "completion_tokens": usage.completion_tokens if usage else 0,
        }
        if rewritten:
            logger.debug("query rewrite: %r → %r", user_query, rewritten)
            return rewritten, meta
        else:
            logger.debug("rewrite_query: empty response — returning original query")
            return user_query, meta
    except Exception:  # noqa: BLE001
        logger.warning("rewrite_query failed — returning original query", exc_info=True)
        return user_query, {"note": "rewrite call failed"}
