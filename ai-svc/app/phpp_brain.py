"""Per-conversation brain session cache + query dispatcher for the phpp-graph brain.

The extraction brain (``phpp-graph``) is a slow, optional dependency. Compiling a
PHPP workbook into a formula-dependency DAG is expensive, so it happens lazily on
the *first* query for a given file and the result is cached in a tiny content-keyed
LRU (max 2 sessions, oldest evicted). Every subsequent question about the same
uploaded workbook is then a cheap in-memory lookup.

:func:`query` is the single entry point for the tool layer. It maps a query type to
a ``phpp_bridge`` analysis call and enforces the "aggregate, rank, cap" guardrail —
the LLM never receives a raw multi-hundred-thousand-edge cone; lists are ranked by
graph importance and truncated to ``limit`` (default 25, hard cap 50).

This module imports ONLY from ``phpp_bridge`` (the anti-corruption layer); it never
touches ``phpp.*`` directly, so a missing brain degrades to clean ``{"error": ...}``
dicts instead of import failures.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

from . import phpp_bridge as bridge

logger = logging.getLogger(__name__)

# ── session cache ────────────────────────────────────────────────────────────────

# How many compiled workbooks stay resident. MEASURED (2026-08-24): one compiled
# PHPP graph is 1.38 GB resident — 589,838 nodes and 1,415,930 edges — so the
# default of two is 2.8 GB of graphs alone, before the 1.04 GB reranker and the
# interpreter. That fits a 24 GB laptop and does not fit a 4 GB container, so it
# became a knob rather than a constant; the image sets it to 1.
_MAX_SESSIONS = max(1, int(os.environ.get("PLATFORM_PHPP_MAX_SESSIONS") or 2))
_DEFAULT_LIMIT = 25
_HARD_LIMIT = 50
_IMPACT_CAP = 20

_lock = threading.Lock()
_sessions: "OrderedDict[str, BrainSession]" = OrderedDict()

# Concurrent-compile dedup: map content-key → Event. The first caller for a given
# file compiles and sets the event; later callers block on it instead of starting a
# second ~35s compile of the same workbook.
_inflight: "dict[str, threading.Event]" = {}
_inflight_lock = threading.Lock()

# Content-key → the last compile failure's message. The background warm swallows
# its exception (a failed warm is not fatal), but the user must be able to find
# out WHY the graph never became ready — so the failure is recorded here and
# `graph_status` returns it.
_compile_errors: "dict[str, str]" = {}

#: Which STEP a compile is on, by content key. Read by ``graph_status`` and by
#: nothing else.
#:
#: WHY A STEP AND NOT A PERCENTAGE. A compile is measured at 88 s and can exceed
#: 120 s on a shared VPS, which is well past the 2-10 s an animation is for — so
#: a bare spinner is the wrong control and the client has had nothing else to
#: show. But this module cannot honestly produce a percentage: it does not know
#: how many cells a workbook has until it has parsed them, and the steps below
#: are wildly unequal in cost. Reporting "compiling the dependency graph" is a
#: fact; reporting "43%" would be this platform inventing a number about itself,
#: which its first guardrail forbids.
#:
#: The values are STABLE MACHINE NAMES, not prose. The client owns the wording,
#: in both its languages; a Spanish reader must not be shown an English stage
#: because the server picked the string.
_compile_stage: "dict[str, str]" = {}

#: The steps ``_compile_session`` actually takes, in order. Exported so a
#: consumer can render them all and mark the current one, rather than
#: discovering the vocabulary one compile at a time.
COMPILE_STAGES: "tuple[str, ...]" = (
    "reading",      # opening the workbook and hashing its bytes
    "graph",        # compile_graph — the expensive one
    "knowledge",    # bridge.build_knowledge, the openpyxl vocabulary pass
    "validations",  # _upgrade_validations_in_place
    "saving",       # persisting to the cross-turn store
)


#: ``{key: (stage, monotonic_start)}`` — the step currently being timed.
_stage_open: "dict[str, tuple[str, float]]" = {}

#: ``{key: {stage: seconds}}`` for the most recent compiles.
#:
#: WHY THIS EXISTS. A compile is reported as one number — "88 s" — and every
#: decision about it (is the openpyxl pass worth caching? did the last deploy make
#: the graph slower? is `validations` the 15 s the docstring claims?) needs five.
#: Nobody has ever had them, so every answer about compile cost on this branch
#: has been an estimate about the platform's own behaviour, which is exactly what
#: its first guardrail forbids anywhere else.
_stage_seconds: "dict[str, dict[str, float]]" = {}

#: How many compiles' timings to keep. Bounded because this is a diagnostic
#: register on a long-lived worker, not a metrics store.
_STAGE_HISTORY = 16


def _set_stage(key: str, stage: str) -> None:
    """Record the step and close the previous one's clock.

    A plain dict assignment is atomic under the GIL and this is a
    single-writer-per-key register — the ``_inflight`` gate above guarantees one
    compiling thread per content key. Taking ``_lock`` here would put a
    status write inside the lock the compile itself contends for, to publish
    something no correctness depends on.

    ``time.monotonic`` rather than ``time.time``: a compile takes over a minute
    and an NTP correction inside that window would produce a negative duration,
    which reads as a defect in the compile rather than in the clock.
    """
    _close_stage(key)
    _stage_open[key] = (stage, time.monotonic())
    _compile_stage[key] = stage


def _close_stage(key: str) -> None:
    """Bank the elapsed time of whatever step ``key`` had open."""
    previous = _stage_open.pop(key, None)
    if previous is None:
        return
    stage, started = previous
    timings = _stage_seconds.setdefault(key, {})
    # ``+=`` rather than ``=``: a stage entered twice (a retry, a store miss that
    # falls through to a compile) is time the compile actually spent, and the
    # last visit alone would under-report it.
    timings[stage] = round(timings.get(stage, 0.0) + (time.monotonic() - started), 3)
    while len(_stage_seconds) > _STAGE_HISTORY:
        _stage_seconds.pop(next(iter(_stage_seconds)))


def compile_timings(file_path: str) -> dict:
    """``{stage: seconds}`` for ``file_path``'s most recent compile, or ``{}``.

    Keyed by the same content key the caches use, so a re-upload of identical
    bytes reports the compile that actually happened rather than an empty dict.
    """
    return dict(_stage_seconds.get(_content_key(file_path), {}))

# On-disk graph cache (survives backend restarts). Compiled GraphModels are gzip-JSON
# keyed by the same content hash as the in-memory LRU, so after a restart the graph
# re-loads from disk instead of re-running the expensive openpyxl compile.
_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "graph_cache"

# Upload filenames are ``{file_id}_{name}`` where file_id is a 32-hex uuid4().hex.
_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass
class BrainSession:
    """A compiled brain for one uploaded PHPP workbook."""

    graph: Any = None
    knowledge: Any = None
    path: str = ""
    sha256: str = ""


def _content_sha(file_path: str) -> str:
    """sha256 of the file's bytes, or of ``(path, mtime, size)`` if unreadable."""
    resolved = Path(file_path).resolve()
    try:
        with open(resolved, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        try:
            st = resolved.stat()
            raw = f"{resolved}\0{st.st_mtime_ns}\0{st.st_size}".encode("utf-8")
        except OSError:
            raw = str(resolved).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


def _content_key(file_path: str) -> str:
    """Cache key: the workbook's content AND the compiler that reads it.

    Identical workbooks (the same PHPP file re-uploaded under a new file_id) share
    a key, so they dedupe to a single compile and a single on-disk cache entry
    instead of re-running the ~88 s compile per upload.

    THE SUFFIX IS THE HALF THAT WAS MISSING. Content-addressing answers "is this
    the same file?" and silently mis-answers "was this built by the same
    compiler?". A deploy that changes how a formula is parsed produces a
    different graph from the same bytes, and every cached workbook goes on
    serving the old one -- no crash, no warning, just `explain_number` tracing
    an edge the current parser would not draw. See ``phpp_bridge.COMPILER_TAG``.

    Eight hex characters, not the full forty: this string is a filename, a
    database key and a log line, and 32 bits of compiler identity is a collision
    every four billion deploys.
    """
    return f"{_content_sha(file_path)}-{bridge.COMPILER_TAG[:8]}"


def _graph_store():
    """Lazy-import the cross-turn SQLite graph store, or ``None`` when unavailable.

    The store is an optional cold cache: a missing (or import-broken) store must
    never break ``import app.phpp_brain``, so it is imported on first use and every
    failure degrades to an in-memory-only session.
    """
    try:
        from . import phpp_graph_store as store
        return store
    except Exception:  # noqa: BLE001 — store is optional
        return None


def _resolve_file_id(file_path: str, file_id: Optional[str] = None) -> str:
    """Resolve a stable store key for ``file_path``.

    Prefers an explicit upload ``file_id`` when given; otherwise derives it from the
    upload filename (``{uuid}_{name}`` in ``data/uploads/``); otherwise falls back to
    the content hash so a non-upload workbook still gets a content-addressed key.
    """
    if file_id:
        return str(file_id)
    prefix = Path(file_path).name.split("_", 1)[0]
    if _UPLOAD_ID_RE.match(prefix):
        return prefix
    return _content_key(file_path)


def _rehydrate_graph_names(graph, knowledge) -> None:
    """Give the GraphModel back the defined names the KnowledgeModel kept.

    The names ARE persisted — relationally, in ``phpp_named_ranges``, which is a
    deliberate design choice and why ``KnowledgeModel``'s copy survives a reload
    with all 2,212 entries. What does not survive is ``GraphModel.named_ranges``,
    a second copy populated at compile time and serialized nowhere. Every model
    that came back from the store or the gzip cache therefore had 0 names on the
    graph, so anything resolving a table BY NAME —
    ``INDEX(Komponenten_User_Waermerueckgewinnungsgeraet, ...)`` — was
    unresolvable, silently, from the moment a file was cached.

    Copying is right here rather than persisting a third time: one storage of
    record, rehydrated onto the object that reads it.
    """
    try:
        if getattr(graph, "named_ranges", None):
            return
        names = getattr(knowledge, "named_ranges", None) or {}
        if not names:
            return
        # SHAPE MATTERS. GraphModel stores a defined name as the reference STRING
        # ("Climate!D12"); the KnowledgeModel stores a dict
        # ({"sheet", "cells", "is_range", ...}). Copying the sidecar verbatim gave
        # the graph names in a shape none of its readers parse — formula_eval calls
        # resolve_ref on them and the catalogue resolver runs _CELL_ID over them,
        # so both silently found nothing. Normalise to the graph's own shape.
        out: dict[str, str] = {}
        for name, ref in names.items():
            if isinstance(ref, str):
                out[name] = ref
                continue
            cells = (ref or {}).get("cells") if isinstance(ref, dict) else None
            if not cells:
                continue
            out[name] = cells[0] if len(cells) == 1 else f"{cells[0]}:{cells[-1]}"
        if out:
            graph.named_ranges = out
    except Exception as exc:  # noqa: BLE001 — a missing copy degrades, never blocks
        log.warning("could not rehydrate graph named_ranges: %s", exc)


def get_session(file_path: str, file_id: Optional[str] = None) -> BrainSession:
    """Return (caching) the :class:`BrainSession` for ``file_path``.

    Compilation is lazy and SLOW — ``compile_graph`` + ``build_knowledge`` run only
    on the first query for a given file content. Cache hits are O(1) and return the
    already-compiled ``graph``/``knowledge`` without touching the filesystem.

    Three layers make the slow path rare:
      * the in-memory LRU (``_sessions``) — the hot cache,
      * the cross-turn ``phpp_graph_store`` (SQLite + gzip, keyed by ``file_id``) —
        the cold cache that survives a backend restart, and
      * an in-flight dedup so concurrent callers share one compile.

    ``file_id`` is the stable upload id when known; otherwise it is derived from the
    upload filename (``{uuid}_{name}``) or falls back to the content hash, so the
    store entry outlives the in-memory session.
    """
    key = _content_key(file_path)
    with _lock:
        if key in _sessions:
            _sessions.move_to_end(key)
            return _sessions[key]

    with _inflight_lock:
        ev = _inflight.get(key)
        owner = ev is None
        if owner:
            ev = threading.Event()
            _inflight[key] = ev

    if not owner:
        # Another thread is already compiling this content — wait for it.
        ev.wait()
        with _lock:
            if key in _sessions:
                return _sessions[key]
        # Owner failed to produce a session; retry as a fresh owner.
        return get_session(file_path, file_id)

    try:
        # Evict BEFORE compiling, not after. Measured 2026-08-24: one compiled
        # session is ~1.65 GB resident (the graph is 1.38 GB, the knowledge
        # sidecar another ~0.5), so compiling the new one while the old is still
        # held peaks near 4.95 GB — over the 4 GB plan this deploys on, and
        # reachable with NO user question at all, because `_warm_graph_bg` fires
        # on every upload. Compiling second means the peak is one session plus
        # the compile's own working set instead of two whole sessions.
        #
        # The cost of getting this order wrong is an OOM kill mid-answer; the
        # cost of getting it right is that a workbook swapped away from must be
        # reloaded (~2.5 s from the content-hashed disk cache) instead of being
        # found warm. That is the correct trade at any plan size.
        with _lock:
            while len(_sessions) >= _MAX_SESSIONS:
                _sessions.popitem(last=False)  # evict oldest (LRU)
        try:
            session = _compile_session(key, file_path, file_id)
        except Exception as exc:  # noqa: BLE001 — record so graph_status can report it
            _compile_errors[key] = str(exc)
            # The stage goes with it: a failed compile that left "knowledge"
            # behind would have the client reporting work in progress forever.
            _close_stage(key)
            _compile_stage.pop(key, None)
            raise
        _compile_errors.pop(key, None)
        # The last stage — `saving` — has no successor to close it, so a compile
        # that ended would otherwise report four of its five numbers.
        _close_stage(key)
        _compile_stage.pop(key, None)
        if _stage_seconds.get(key):
            logger.info("phpp_brain: compiled %s in %.1f s — %s", Path(file_path).name,
                        sum(_stage_seconds[key].values()),
                        ", ".join(f"{k} {v:.1f}s"
                                  for k, v in _stage_seconds[key].items()))
        with _lock:
            _sessions[key] = session
            _sessions.move_to_end(key)
            while len(_sessions) > _MAX_SESSIONS:
                _sessions.popitem(last=False)
        return session
    finally:
        ev.set()
        with _inflight_lock:
            _inflight.pop(key, None)


def _upgrade_validations_in_place(knowledge: Any, path: str) -> None:
    """Replace openpyxl's lossy validations with the raw-XML extraction, in place.

    ``bridge.build_knowledge`` uses openpyxl, which drops ``x14:`` extension
    validations and never resolves a dropdown's ``formula1`` to option strings (see
    ``phpp_graph_store._extract_validations_from_xml``). Without this, only a
    *reloaded* session (one that round-tripped through the store) would carry the
    good validations — a fresh compile's very first session would silently serve
    the worse ones for as long as it stays in the in-memory LRU. Best-effort: a
    failure here leaves ``knowledge.validations`` as openpyxl produced it, logged.
    """
    store = _graph_store()
    if store is None:
        return
    try:
        upgraded = store._extract_validations_from_xml(path)
        if upgraded:
            knowledge.validations = upgraded
    except Exception as exc:  # noqa: BLE001 — best-effort upgrade, never fatal
        logger.warning("phpp_brain: raw-XML validation upgrade failed for %s: %s", path, exc)


def _compile_session(key: str, file_path: str, file_id: Optional[str] = None) -> BrainSession:
    """Compile (or disk-load) the graph and build its knowledge layer.

    Checks the cross-turn ``phpp_graph_store`` first: a stored graph for the same
    content hash rehydrates in-memory without re-running ``compile_graph`` or the
    openpyxl ``build_knowledge`` pass. A fresh compile is then saved back so the
    next turn (or a backend restart) is a store hit.
    """
    path = str(Path(file_path).resolve())
    fid = _resolve_file_id(path, file_id)
    _set_stage(key, "reading")
    stored = _load_from_store(fid, key, path)
    if stored is not None:
        return stored
    _set_stage(key, "graph")
    graph = _load_or_compile(key, path)
    _set_stage(key, "knowledge")
    knowledge = bridge.build_knowledge(graph, path)
    _set_stage(key, "validations")
    _upgrade_validations_in_place(knowledge, path)
    _rehydrate_graph_names(graph, knowledge)
    session = BrainSession(graph=graph, knowledge=knowledge, path=path, sha256=key)
    _set_stage(key, "saving")
    _save_to_store(fid, key, graph, knowledge, path)
    return session


def _rehydrate_knowledge(store_knowledge: dict, full_knowledge: Optional[dict] = None) -> Any:
    """Rebuild a query-compatible knowledge object from the store's persisted layers.

    ``phpp_graph_store.load`` returns the named ranges relationally (``store_knowledge``,
    a lightweight ``{name: {sheet, coord, cells, domain, size}}`` dict) and everything
    else — labels, validations, cell_names, domains, sheets — from the gzip knowledge
    sidecar (``full_knowledge``). When ``full_knowledge`` is ``None`` (no sidecar was
    ever persisted, or it's corrupt), the caller is expected to have already treated
    that as a store miss rather than reach this with an empty vocabulary silently.
    """
    named_ranges = {}
    for name, nr in (store_knowledge or {}).items():
        cells = list(nr.get("cells") or [])
        named_ranges[name] = {
            "sheet": nr.get("sheet"),
            "cells": cells,
            "is_range": nr.get("coord") is None,
            "domain": nr.get("domain"),
            "size": nr.get("size", len(cells)),
        }
    fk = full_knowledge or {}
    return SimpleNamespace(
        named_ranges=named_ranges,
        labels=fk.get("labels") or {},
        validations=fk.get("validations") or [],
        cell_names=fk.get("cell_names") or {},
        domains=fk.get("domains") or {},
        sheets=fk.get("sheets") or {},
        # Restored sessions were missing this, so labels fell back to the raw cell
        # text — every transmission row came back as '=' and the answer lost its nouns.
        cell_context=fk.get("cell_context") or {},
    )


def _load_from_store(file_id: str, key: str, path: str) -> Optional[BrainSession]:
    """Rehydrate a session from the cross-turn store, or ``None`` on miss/stale.

    A stored graph whose knowledge sidecar is missing (an artifact written before
    the sidecar existed, or a corrupt/partial write) does NOT silently rehydrate with
    an empty vocabulary: the graph is reused (avoids the expensive recompile) but the
    knowledge layer is rebuilt from the workbook and re-persisted, with a warning.
    """
    store = _graph_store()
    if store is None:
        return None
    try:
        if not store.has(file_id):
            return None
        stored = store.load(file_id)
        if stored is None or stored.get("graph") is None:
            return None
        meta = stored.get("meta") or {}
        if meta.get("content_sha256") and meta.get("content_sha256") != key:
            return None  # file changed under the same id — recompile
        graph = stored["graph"]
        full_knowledge = stored.get("full_knowledge")
        if not full_knowledge:
            logger.warning(
                "phpp_brain: cached graph for file_id=%s has no persisted knowledge "
                "sidecar (labels/validations) — rebuilding the knowledge layer and "
                "re-saving instead of yielding an empty vocabulary", file_id,
            )
            knowledge = bridge.build_knowledge(graph, path)
            _upgrade_validations_in_place(knowledge, path)
            _save_to_store(file_id, key, graph, knowledge, path)
        else:
            knowledge = _rehydrate_knowledge(stored.get("knowledge") or {}, full_knowledge)
        _rehydrate_graph_names(graph, knowledge)
        return BrainSession(graph=graph, knowledge=knowledge, path=path, sha256=key)
    except Exception:  # noqa: BLE001 — store is a best-effort cold cache
        return None


def _template_meta(path: str) -> dict:
    """``{template_type, phpp_version, language}`` for the workbook at ``path``.

    THE DETECTION ALREADY RAN AND NOBODY KEPT IT (W4.9).
    `phpp_importer.detect_template_type` is called on every `extract()`, and
    `phpp_graph_store`'s schema has carried `template_type`, `phpp_version` and
    `language` columns since it was written — reading them out of `meta`. Nothing
    ever put them in `meta`, so all three are NULL for every workbook this
    platform has ever imported.

    That matters because the platform's coordinates are the ENGLISH v10.6 ones.
    A German or a 10.4 layout does not fail loudly; `check_compliance` finds no
    cells and says "this workbook does not expose the KPI cells", which reads as
    "your workbook is incomplete" rather than "this is a layout we do not map".

    Never raises and never blocks a compile: a workbook whose template cannot be
    read is still a workbook, and an unknown template is recorded as unknown.
    """
    try:
        from .phpp_importer import PHPPWorkbook, detect_template_type
    except Exception:  # noqa: BLE001 - the importer is optional to a compile
        return {}
    try:
        wb = PHPPWorkbook(path)
    except Exception as exc:  # noqa: BLE001
        logger.info("phpp_brain: template detection skipped for %s (%s)",
                    Path(path).name, exc)
        return {}
    try:
        info = detect_template_type(wb) or {}
    except Exception as exc:  # noqa: BLE001
        logger.info("phpp_brain: template detection failed for %s (%s)",
                    Path(path).name, exc)
        return {}
    finally:
        close = getattr(wb, "close", None)
        if close is not None:
            close()
    return {k: info.get(k) for k in ("template_type", "phpp_version", "language")
            if info.get(k)}


def _save_to_store(file_id: str, key: str, graph: Any, knowledge: Any, path: str) -> None:
    """Persist a freshly compiled session to the cross-turn store (best-effort).

    ``knowledge.validations`` is expected to already be the raw-XML-upgraded list
    (every caller runs ``_upgrade_validations_in_place`` first) — this does NOT pass
    ``source_path`` through to ``store.save``, so the store persists what it's given
    rather than re-running the (redundant, ~15s) raw-XML extraction a second time.
    """
    store = _graph_store()
    if store is None:
        return
    try:
        meta = {
            "source_file": Path(path).name,
            "content_sha256": key,
            # Recorded separately from the key so a stale row can SAY which
            # compiler built it, rather than only failing to match.
            "compiler": bridge.COMPILER_TAG,
            **_template_meta(path),
        }
        store.save(file_id, graph, knowledge, meta)
    except Exception:  # noqa: BLE001 — cache write is best-effort
        pass


def _load_or_compile(key: str, path: str):
    """Return the compiled graph, preferring the on-disk cache over re-compiling."""
    cache_path = _CACHE_DIR / f"{key}.json.gz"
    try:
        if cache_path.exists():
            return bridge.load_graph(cache_path)
    except Exception:  # noqa: BLE001 — corrupt/stale cache → recompile
        pass
    graph = bridge.compile_graph(path)
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        bridge.save_graph(graph, cache_path)
        _prune_disk_cache()
    except Exception:  # noqa: BLE001 — cache write is best-effort
        pass
    return graph


def _prune_disk_cache() -> None:
    """Keep the newest 8 on-disk graph cache files (bounded growth)."""
    try:
        files = sorted(
            _CACHE_DIR.glob("*.json.gz"), key=lambda p: p.stat().st_mtime, reverse=True
        )
        for stale in files[8:]:
            stale.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def cached_session(file_path: str) -> Optional[BrainSession]:
    """The compiled session for ``file_path`` if it is in memory, else ``None``.

    Never compiles, never touches the on-disk cache. For callers that may use the
    graph only when a tool has already paid for it: `toolkit.formula_coordinates`,
    which the turn loop runs (in a worker thread) right after a tool opened the
    same workbook, and a background landing.
    """
    key = _content_key(file_path)
    with _lock:
        sess = _sessions.get(key)
    return sess if sess is not None and sess.graph is not None else None


def graph_status(file_path: str) -> dict:
    """Non-blocking readiness check for ``file_path``'s compiled graph.

    Returns ``{"ready": bool, "node_count": int | None}`` WITHOUT triggering a
    compile, plus ``"stage"`` (one of ``COMPILE_STAGES``) while one is running
    and ``"error"`` when the last one failed. ``ready`` is True once the graph is in the in-memory session cache or
    the on-disk cache (i.e. the background warm from upload has finished). Used by
    the upload flow to report when the graph is ready to query.
    """
    key = _content_key(file_path)
    with _lock:
        sess = _sessions.get(key)
        if sess is not None and sess.graph is not None:
            return {"ready": True, "node_count": sess.graph.node_count}
    # The graph artifact is written before knowledge/validation compilation
    # finishes. During that interval queries still wait for the session lock.
    if key in _compile_errors:
        return {"ready": False, "node_count": None, "error": _compile_errors[key]}
    stage = _compile_stage.get(key)
    if stage is not None:
        return {"ready": False, "node_count": None, "stage": stage}
    if (_CACHE_DIR / f"{key}.json.gz").exists():
        return {"ready": True, "node_count": None}
    store = _graph_store()
    if store is not None:
        try:
            if store.has(_resolve_file_id(file_path)):
                return {"ready": True, "node_count": None}
        except Exception:  # noqa: BLE001 — status is best-effort
            pass
    return {"ready": False, "node_count": None}


# ── query dispatch ───────────────────────────────────────────────────────────────

def _cap_limit(value: Any) -> int:
    """Normalise ``limit`` to an int in [1, 50] (default 25)."""
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = _DEFAULT_LIMIT
    return max(1, min(limit, _HARD_LIMIT))


def _rank(coord: str, graph: Any, attr: str) -> int:
    """Graph-importance score for a coordinate (missing nodes score 0)."""
    node = (graph.nodes or {}).get(coord) if graph is not None else None
    return (node or {}).get(attr, 0)


def query(session: BrainSession, query_type: str, **params: Any) -> dict:
    """Answer a single graph question, returning a capped, JSON-serialisable dict.

    ``query_type`` is one of ``cell_value``, ``named_range``, ``trace``,
    ``dependents``, ``precedents``, ``impact``, ``minimum_inputs``,
    ``neighbourhood``, ``sheet_meta``, ``integrity``. Every path is guarded — a
    missing brain or an
    unexpected error yields ``{"error": ...}`` and never raises.
    """
    try:
        graph = session.graph if session is not None else None
        knowledge = session.knowledge if session is not None else None
        limit = _cap_limit(params.get("limit", _DEFAULT_LIMIT))
        coordinate = str(params.get("coordinate", "")).strip()
        direction = str(params.get("direction", "both")).strip() or "both"
        depth = int(params.get("depth", 1) or 1)

        if query_type == "cell_value":
            if not coordinate:
                return {"error": "coordinate is required for cell_value"}
            tr = bridge.trace(graph, coordinate, direction="both")
            if not tr.get("found"):
                return {"coordinate": coordinate, "found": False}
            node = (graph.nodes or {}).get(coordinate) or {}
            return {
                "coordinate": coordinate,
                "sheet": tr.get("sheet"),
                "cell": node.get("cell"),
                "value": tr.get("value"),
                "formula": tr.get("formula"),
                "taxonomy": tr.get("taxonomy"),
                "named_range": tr.get("named_range"),
                "label": (knowledge.labels or {}).get(coordinate) if knowledge else None,
            }

        if query_type == "named_range":
            name = str(params.get("named_range", "")).strip()
            if not name:
                return {"error": "named_range is required"}
            nr = (knowledge.named_ranges or {}).get(name) if knowledge else None
            if not nr:
                return {"error": f"named_range '{name}' not found"}
            cells = list(nr.get("cells") or [])[:limit]
            values = {}
            for cell in cells:
                node = (graph.nodes or {}).get(cell)
                if node is not None:
                    values[cell] = node.get("value")
            return {
                "name": name,
                "sheet": nr.get("sheet"),
                "domain": nr.get("domain"),
                "is_range": nr.get("is_range"),
                "size": nr.get("size"),
                "cells": cells,
                "values": values,
            }

        if query_type == "trace":
            if not coordinate:
                return {"error": "coordinate is required for trace"}
            tr = bridge.trace(graph, coordinate, direction=direction)
            out = dict(tr)
            for key, attr in (("upstream", "out_degree"), ("downstream", "in_degree")):
                cone = tr.get(key)
                if isinstance(cone, list):
                    out[f"{key}_count"] = len(cone)
                    out[key] = sorted(
                        cone, key=lambda c: _rank(c, graph, attr), reverse=True
                    )[:limit]
            return out

        if query_type == "dependents":
            if not coordinate:
                return {"error": "coordinate is required for dependents"}
            cone = bridge.forward_cone(graph, [coordinate])
            cells = [
                c for c in cone
                if c != coordinate and ":" not in c  # skip seed + ":" range-nodes
            ]
            ranked = sorted(
                cells, key=lambda c: _rank(c, graph, "in_degree"), reverse=True
            )[:limit]
            return {"coordinate": coordinate, "count": len(cells), "cells": ranked}

        if query_type == "precedents":
            if not coordinate:
                return {"error": "coordinate is required for precedents"}
            cone = bridge.reverse_cone(graph, [coordinate])
            cells = [
                c for c in cone
                if c != coordinate and ":" not in c  # skip seed + ":" range-nodes
            ]
            ranked = sorted(
                cells, key=lambda c: _rank(c, graph, "out_degree"), reverse=True
            )[:limit]
            return {"coordinate": coordinate, "count": len(cells), "cells": ranked}

        if query_type == "impact":
            if not coordinate:
                return {"error": "coordinate is required for impact"}
            cone = bridge.forward_cone(graph, [coordinate])
            targets = set(bridge.kpi_targets() or [])
            names = bridge.kpi_names() or {}
            hits = [c for c in cone & targets if c != coordinate]
            hits.sort(key=lambda c: _rank(c, graph, "in_degree"), reverse=True)
            affected = []
            for c in hits[:_IMPACT_CAP]:
                node = (graph.nodes or {}).get(c) if graph is not None else None
                affected.append({
                    "kpi": names.get(c, c),
                    "coordinate": c,
                    "current_value": (node or {}).get("value"),
                })
            return {
                "coordinate": coordinate,
                "affected_count": len(affected),
                "affected_kpis": affected,
            }

        if query_type == "minimum_inputs":
            inputs = bridge.minimum_inputs(graph) or []
            return {"count": len(inputs), "inputs": inputs[:limit]}

        if query_type == "neighbourhood":
            if not coordinate:
                return {"error": "coordinate is required for neighbourhood"}
            nb = bridge.neighbourhood(graph, coordinate, depth=depth)
            nodes = (nb.get("nodes") or [])[:limit]
            edges = (nb.get("edges") or [])[:limit]
            return {"coord": nb.get("coord", coordinate), "nodes": nodes, "edges": edges}

        if query_type == "sheet_meta":
            return bridge.sheet_meta(graph)

        if query_type == "integrity":
            validation = (graph.validation or {}) if graph is not None else {}
            return {
                "crashed": validation.get("crashed"),
                "unresolved": validation.get("unresolved"),
                "unresolved_names": (validation.get("unresolved_names") or [])[:limit],
                "crashed_cells": (validation.get("crashed_cells") or [])[:limit],
                "cycles": bridge.detect_cycles(graph),
            }

        return {"error": f"unknown query_type '{query_type}'"}

    except bridge.BrainUnavailable as exc:
        return {"error": f"PHPP graph brain unavailable: {exc}"}
    except Exception as exc:  # noqa: BLE001 — never let a brain query raise
        return {"error": str(exc)}
