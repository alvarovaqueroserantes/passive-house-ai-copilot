"""
Passive House Copilot backend (MVP) — FastAPI.

Serves the BODYE reference data (components / climate / certified-building benchmark),
runs the monthly-method engine, and streams `POST /ask` — the single agent loop
(`app/brain.py`) that answers questions about an uploaded PHPP workbook — as
newline-delimited JSON events (`app/events.py`). Reads the extract into memory at
startup (no DB needed to run); the Postgres/PostGIS + Rust/Axum paths are the
production targets in the plan.

Run:  uvicorn app.main:app --reload --port 8010   (from ai-svc/)
Docs: http://localhost:8010/docs
"""
from __future__ import annotations
import functools
import hmac
import inspect
import ipaddress
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, List, Literal, Optional

import anyio
from fastapi import (Depends, FastAPI, File, Header, HTTPException, Query, Request,
                     Response, UploadFile)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import (backup, brain, chunked_upload, conversations, cost, data, phpp_bridge,
               data_quality, energy_balance, engine, error_scanner, events, evidence,
               file_processing,
               async_turns, job_types, jobs_runner, mcp_server, memory,
               phpp_export, phpp_graph_store, phpp_projects, projects, rag,
               report, spill, sqlite_store, telemetry, toolkit, uncertainty,
               web_knowledge, web_search,
               uploads_store)
from .numeric_text import DECIMAL_COMMA_LANGS
from .settings import settings
from . import deps, identity, number_proof, numeric_text


def _configure_logging() -> None:
    """Make the application's own logs exist.

    The 2026-08-23 audit found there was no ``basicConfig`` anywhere, so every
    ``log.info`` in this codebase was discarded by the root logger's default
    WARNING level, and the warnings that did print carried no timestamp, level or
    logger name. On a laptop that is invisible; behind a log aggregator it is the
    difference between an incident you can read and a wall of bare sentences.

    ``force=True`` because uvicorn installs its own handlers first and would
    otherwise win. Only this package's level is raised — third-party loggers stay
    where they are, or a single request drags in pages of urllib3 chatter.
    """
    import logging as _logging
    level = getattr(_logging, str(settings.LOG_LEVEL or "INFO").upper(), _logging.INFO)
    fmt = ('{"t":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s",'
           '"msg":"%(message)s"}' if settings.LOG_JSON
           else "%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    _logging.basicConfig(level=_logging.WARNING, format=fmt, force=True)
    _logging.getLogger("app").setLevel(level)


_configure_logging()

#: This module's own logger. `_configure_logging` raises the `app` package to
#: INFO, so "app.main" is heard; before 2026-08-23 there was no basicConfig at
#: all and every log.info in this codebase was discarded by the root logger.
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    data.get_store()         # warm the in-memory BODYE extract once at startup
    conversations.init_db()  # ensure the SQLite conversation store exists
    projects.init_db()       # ensure the SQLite project store exists
    # `projects` (above) is the pre-rebuild studio's saved designs; `phpp_projects`
    # is the workbook a conversation is about. Two different concepts, two tables
    # (`projects` / `projects_phpp`) — the names are close, nothing else is.
    phpp_projects.init_db()  # also re-runs conversations.init_db() for its columns
    memory.init_db()         # ensure the copilot memory-block + task-ledger store exists
    # `workspace.init_db()` was here until 2026-09-08 (A3.6). It created a table
    # that nothing ever read: the module had exactly one caller in the whole
    # repository, and it was this line.
    telemetry.init_db()      # ensure the error telemetry table exists
    _log_identity_posture()
    # OBS-T3: OpenTelemetry gen_ai tracing for the copilot (console / OTLP / none).
    try:
        from . import otel
        otel.setup_otel()
    except Exception:
        pass  # never block startup on telemetry init failure
    rag.check_health()       # probe RAG subsystem; logs warning if sparse retrieval degraded
    # Which SQLite is actually in this image, said once, at startup.
    #
    # The library is the OS package's, not a Python dependency, so `requirements.
    # lock.txt` pins nothing about it and a base-image bump moves it silently. That
    # matters here because behaviour this service relies on is version-gated:
    # `PRAGMA optimize` needs 3.18, the `0x10002` open-time mask is documented from
    # 3.32, and WAL's durability under `synchronous=NORMAL` is a version-specific
    # story. Logged rather than served: `/health` is unauthenticated, and a version
    # banner is a gift to a scanner and of no use to a monitor.
    log.info("sqlite %s (python %s)", sqlite3.sqlite_version, platform.python_version())
    backup.start_scheduler() # self-contained daily backups of the un-rederivable state
    _housekeeping_scheduler()  # periodic sweeps on the lane that had no work
    # Postgres/PostGIS/pgvector activation — run Alembic migrations when DATABASE_URL is set.
    # Still never blocks startup: a database that will not migrate is a reason to
    # degrade, not to refuse traffic. What changed is that the reason is KEPT.
    # `except Exception: pass` meant an operator could set PLATFORM_DATABASE_URL on an
    # image carrying neither alembic nor a Postgres driver, watch it start
    # cleanly, and be running on SQLite with nothing anywhere saying so.
    try:
        from . import db as _db
        _db.init_db()
    except Exception as exc:  # noqa: BLE001
        try:
            from . import db as _db_fail
            _db_fail._record_parked_db_failure(f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 — the module itself may be what failed
            pass
    # Run data-quality checks at startup; logs warnings for out-of-range values
    try:
        data_quality.validate_all()
    except Exception:
        pass  # never block startup on quality checks
    # Log freshness status at startup
    try:
        from . import data as _d
        fresh = _d.get_freshness()
        stale = [k for k, v in fresh.items() if v.get("stale")]
        if stale:
            import logging
            _log = logging.getLogger("arx.main")
            _log.warning("Stale data sources detected: %s", ", ".join(stale))
    except Exception:
        pass
    # AG2-T7: cleanup old agent checkpoints (>24 h) on startup
    try:
        deleted = conversations.cleanup_old_checkpoints()
        if deleted:
            import logging
            _log = logging.getLogger("arx.main")
            _log.info("Cleaned up %d expired agent checkpoints", deleted)
    except Exception:
        pass
    _drain_blob_gc()
    # Work that was running when the last process stopped. Its row still says
    # ``running`` and ``prune_jobs`` deliberately never deletes an active row —
    # correct for a job that is genuinely stuck, wrong for one whose process is
    # gone. This is the only moment the two can be told apart, and it is a
    # startup step for that reason. It never raises.
    # Rebuild durable agent turns from their serialized request envelope before
    # applying the legacy orphan policy to closure-only jobs.  A deploy therefore
    # resumes queued work instead of silently discarding it.
    # ``quiesce`` is process-global and is also used by the test harness when a
    # lifespan closes.  A fresh lifespan in the same interpreter must reopen the
    # lanes before recovery can enqueue work; a real deployment starts with the
    # flag clear, so this is harmless there and makes restart semantics explicit.
    jobs_runner.resume()
    jobs_runner.recover_durable_jobs(async_turns.resume)
    jobs_runner.reconcile_orphans()
    yield
    # ── shutdown ───────────────────────────────────────────────────────────
    # Everything above this line ran once, at boot, and for the whole life of
    # the deployment there was nothing below it. So every `docker compose up
    # -d` was a SIGKILL 10 seconds in: a graph compile died mid-`soffice` and
    # came back `cancelled` at the next boot — the user asks again and pays the
    # same 88 seconds — and a streaming turn ended with no `done` event, so
    # `main.py` never persisted its ledger.
    #
    # `quiesce` stops STARTING work and waits for what is running. Not `drain`:
    # drain waits for the queue as well, which means starting whole compiles
    # inside a shutdown budget purely to kill them. A queued job is the part a
    # restart recovers; the one in flight is not.
    #
    # Three budgets nest, outermost last: 90 s here, uvicorn's
    # `--timeout-graceful-shutdown 100`, compose's `stop_grace_period: 120s`.
    # Never raises — a shutdown that fails is a shutdown that hangs.
    quiesced = False
    try:
        quiesced = jobs_runner.quiesce()
    except Exception:  # noqa: BLE001 — do not close stores used by live jobs
        log.exception("could not quiesce jobs before shutdown")
    # Do not close shared SQLite connections while a timed-out job may still use
    # them. Each store is closed independently after all lanes are idle.
    try:
        from .cognition.lifecycle import close_stores
        close_stores(jobs_quiesced=quiesced)
    except Exception:  # noqa: BLE001 — shutdown must not hang on cleanup
        log.warning("could not close cognitive stores", exc_info=True)


def _log_identity_posture() -> None:
    """Say out loud, once per start, which identity model this process is running.

    A deployment can be wrong in exactly two silent ways, and both used to leave
    no trace: a header named but not enforced (the state identity.py calls worse
    than no identity at all), and an operations allowlist nobody set — which under
    the new default means the platform-wide views are simply dark. Neither shows
    up in a request log. Both show up here.

    The *socket* the header depends on cannot be asserted here — at import time
    it does not exist, and a claim made before the evidence is a guess — so
    ``OwnerGate`` asks it per request. What CAN be asserted here is the address
    this process was TOLD to bind, and that is the one the container path gets
    wrong: a health probe curled on 127.0.0.1 stays green while every real
    request 500s. See :func:`identity.bind_host_violation`.

    Raises ``RuntimeError`` on that combination, deliberately. A deployment that
    cannot justify the identity it reads must not come up half-working: crashing
    with one line in the log is the loudest, earliest and cheapest way to say so.
    """
    if not identity.header_configured():
        log.info("identity: single-owner mode (no PLATFORM_OWNER_HEADER) — every "
                 "request belongs to %r", settings.DEFAULT_OWNER)
        return
    log.info("identity: header %r, required=%s, admins=%s, hosts=%s",
             settings.OWNER_HEADER, settings.OWNER_REQUIRED,
             list(getattr(settings, "ADMIN_OWNERS", ())) or "none",
             list(getattr(settings, "ALLOWED_HOSTS", ())) or "any")
    if not settings.OWNER_REQUIRED:
        log.warning("PLATFORM_OWNER_HEADER is set but PLATFORM_OWNER_REQUIRED is off: an "
                    "unauthenticated caller is not refused, it becomes the SHARED "
                    "'anonymous' tenant. Anything that reaches this service without "
                    "traversing the authenticating proxy carries no header at all, "
                    "so that state is reachable by topology, not only by mistake.")
    if not (getattr(settings, "ADMIN_OWNERS", ()) or ()):
        log.warning("PLATFORM_OWNER_HEADER is set and PLATFORM_ADMIN_OWNERS is empty: "
                    "/ops/turns is owner-scoped for everyone and /ops/backup and "
                    "/telemetry/errors answer 403 to EVERYONE, including you. "
                    "That is the safe default, not a fault — but set "
                    "PLATFORM_ADMIN_OWNERS to your identity-header address if you "
                    "expect to read them.")
    breach = identity.bind_host_violation()
    if breach is not None:
        log.critical("REFUSING TO START — identity precondition broken: %s", breach)
        raise RuntimeError(breach)


app = FastAPI(title="Passive House Copilot API", version="0.4.0",
              description="Platform in-house Passive House energy-modelling backend.",
              lifespan=lifespan)

#: The only paths that must answer WITHOUT an identity, because they are probed
#: without traversing the proxy that stamps one: the container HEALTHCHECK curls
#: http://127.0.0.1:8011/ready directly (infra/ai-svc.Dockerfile) and
#: infra/Caddyfile routes /api/health and /api/ready straight to the backend,
#: past the login, so a monitor outside the box can tell whether the platform is
#: alive. Nothing else.
#:
#: Every other candidate was checked and rejected, and the reasons are worth
#: keeping because "surely this one is harmless" is how the hole reopens:
#:   /status                — called by the browser (web/src/lib/api.ts), so it
#:                            always carries the header; no prober uses it.
#:   /docs /redoc /openapi  — browser-loaded, therefore stamped. They also
#:                            publish the entire route map.
#:   /components /climate   — BODYE reference data, but every caller behind the
#:   /buildings /data/*       login is an authenticated member anyway.
#:                            This used to end "and requiring identity buys
#:                            per-user rate limiting on the data moat for free",
#:                            which was false: identity says WHO, it does not
#:                            COUNT. Measured 2026-09-09, `GET /components` x120
#:                            returned 120 x 200. They carry `_REFERENCE_DATA`
#:                            now, which is `rate_limit` and nothing else.
#:   /mcp/sse               — tool and resource discovery is not public.
#: The shorter this set, the fewer the holes. Two is the floor and it is enough.
_OWNER_EXEMPT = frozenset({"/health", "/ready"})

#: The first loopback breach this process observed, kept forever once seen.
#:
#: ``OwnerGate`` refuses the offending request, which is right — but the probes
#: are curled on 127.0.0.1 and would keep answering 200 while every user request
#: 500s. A green checkmark over a dead service is the worst shape a failure can
#: take, so the breach is remembered and ``/ready`` reports 503 from then on, on
#: loopback too. ``/health`` stays 200 with the breach in its degradation list:
#: it is a LIVENESS probe and must not flap (2026-08-23 decision, Qdrant
#: contention).
_loopback_breach: Optional[str] = None


class OwnerGate:
    """Deny by default: no identity, no service — once an identity is configured.

    ``PLATFORM_OWNER_REQUIRED`` used to be honoured at exactly ONE call site, the
    inline ``if`` inside ``POST /ask``. Every other owner-scoped route computed an
    owner and carried on with ``ANONYMOUS``, which is not a refusal — it is a
    *shared tenant*: two unauthenticated callers become one person, and either can
    list, rename and delete the other's conversations and projects, upload a
    workbook onto the disk holding the only copy of everything, and kick off a
    ~1.65 GB graph compile.

    This is middleware rather than another entry in ``_GUARDED`` on purpose. A
    list is deny-by-*enumeration*, and enumeration is how 19 routes ended up
    unguarded in the first place — the next route added is covered here without
    anyone remembering to cover it. It also reaches the routes ``_GUARDED``
    misses entirely, including ``POST /files/chunked-upload/{sid}/complete`` (the
    path every real PHPP workbook takes) and the three ``/memory/{scope}`` routes,
    all of which write.

    It is **raw ASGI, not** ``BaseHTTPMiddleware``, and that is load-bearing:
    ``BaseHTTPMiddleware`` re-plumbs a streaming response through an internal
    task group, and ``POST /ask`` is a long NDJSON stream whose ``finally`` block
    is what persists a turn when the client disconnects mid-answer. A gate must
    not change the behaviour of the thing it guards.

    Added BEFORE the CORS middleware so CORS stays outermost: Starlette's
    ``add_middleware`` inserts at position 0, so the last call wins the outside,
    and a 401 emitted outside CORS would reach the browser stripped of its
    headers.

    On a laptop this is a no-op — with no ``OWNER_HEADER`` configured every
    request is ``DEFAULT_OWNER`` and never anonymous. It switches on exactly once:
    the day a header is named.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)

        if request.method != "OPTIONS":     # CORS answers preflight; belt and braces
            # The precondition the whole identity model rests on, checked against
            # the socket rather than against a comment. See
            # ``identity.loopback_violation``.
            breach = identity.loopback_violation(request)
            if breach is not None:
                global _loopback_breach
                if _loopback_breach is None:
                    _loopback_breach = breach
                log.critical("REFUSING REQUEST — identity precondition broken: %s",
                             breach)
                return await JSONResponse({"detail": breach}, status_code=500)(
                    scope, receive, send)

            # `redirect_slashes` means "/health/" arrives here before the 307.
            path = request.url.path.rstrip("/") or "/"
            # Settings are read at REQUEST time, never captured at import: the
            # suite monkeypatches OWNER_HEADER per test and a captured value
            # would ignore it.
            if (path not in _OWNER_EXEMPT and settings.OWNER_REQUIRED
                    and identity.is_anonymous(identity.owner_of(request))):
                return await JSONResponse(
                    {"detail": "this request carries no authenticated identity"},
                    status_code=401)(scope, receive, send)

        return await self.app(scope, receive, send)


class HostGate:
    """Refuse a request whose ``Host`` is a name this deployment is not reached by.

    The actor this defends against is named in ``identity.py`` and is the ONE
    local actor that can reach this port but cannot read the filesystem: a
    **browser page**. DNS rebinding is how it gets here — a page on ``evil.com``
    whose DNS answers ``127.0.0.1``, so the browser sends ``Host: evil.com`` to
    ``127.0.0.1:8011`` and the page can then talk to this API from a foreign
    origin. CORS does not stop it: a ``multipart/form-data`` POST is a
    CORS-*simple* request, sent with no preflight, and on 2026-08-24 that exact
    shape was measured writing a file to ``/tmp/platform_pwned_dir/PWNED.xlsx``.

    The rule, and why it is not Starlette's ``TrustedHostMiddleware``:

    * **An IP-literal Host is always allowed.** Rebinding needs a *name* — the
      browser sends the name the user visited. A page served from an IP literal
      is already same-origin with this port. Refusing IPs would break every
      connect-by-address (a LAN dev server, a container probe, the suite's own
      ``TestClient(base_url="http://10.0.0.5:8011")``) to defend against nothing.
    * **A name must be in ``PLATFORM_ALLOWED_HOSTS``**, with one leading ``*.``
      wildcard supported so a whole subdomain can be covered without naming every
      host. ``*`` alone disables the check, which is a decision somebody types.
    * **No Host at all is allowed.** A browser always sends one; "cannot judge"
      must not be spelled "unsafe" — the same rule ``identity.is_loopback``
      follows.

    Raw ASGI, and installed OUTSIDE ``OwnerGate``: a request from a host this
    service is not reachable at should be refused before anything else reads it.
    """

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _allowed(host: str, patterns: list[str]) -> bool:
        if not host:
            return True                      # no Host: not judgeable, not refused
        if any(p == "*" for p in patterns):
            return True
        raw = host.strip()
        if raw.startswith("["):              # [::1]:8011 — an IPv6 literal
            name = raw[1:raw.index("]")] if "]" in raw else raw[1:]
        elif raw.count(":") == 1:            # host:port
            name = raw.rsplit(":", 1)[0]
        else:                                # a bare IPv6 address, or no port
            name = raw
        name = name.strip().lower()
        if not name:
            return True
        try:
            ipaddress.ip_address(name)
            return True                      # an address, not a name — see above
        except ValueError:
            pass
        for p in patterns:
            p = p.strip().lower().strip("[]")
            if p == name:
                return True
            if p.startswith("*.") and (name == p[2:] or name.endswith(p[1:])):
                return True
        return False

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        patterns = list(getattr(settings, "ALLOWED_HOSTS", ()) or ["*"])
        host = Request(scope).headers.get("host") or ""
        if not self._allowed(host, patterns):
            log.warning("refused Host %r — not in PLATFORM_ALLOWED_HOSTS %s", host[:120],
                        patterns)
            return await JSONResponse(
                {"detail": "this service is not reachable at that host name"},
                status_code=400)(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(OwnerGate)
app.add_middleware(HostGate)


# CORS — origins pinned; methods/headers scoped to what the app actually uses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
    # X-Project-Id tells the client which project grounded the turn without it
    # having to parse the NDJSON stream; a browser cannot read a response header
    # it is not explicitly allowed to.
    expose_headers=["X-Conversation-Id", "X-Project-Id"],
)


# ── security: optional API key + always-on rate limiting ───────────────────────
def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    """Enforce X-API-Key only when PLATFORM_API_KEY is configured; open otherwise."""
    if settings.API_KEY and not (x_api_key and hmac.compare_digest(x_api_key, settings.API_KEY)):
        raise HTTPException(401, "missing or invalid X-API-Key")


_RL_WINDOW_S = 60.0
_RL_MAX = settings.RATE_LIMIT_PER_MIN  # per client IP / minute
_rl_hits: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request) -> None:
    """Sliding-window rate limiter per client IP.

    Primary: Redis INCR+EXPIRE (cluster-safe, multi-worker).
    Fallback: in-memory dict (single-worker, best-effort).
    """
    # Behind a proxy `request.client.host` is the proxy, so a per-IP limit became
    # one global 90/min bucket shared by every user on the internet (2026-08-23
    # audit). `identity.client_ip` prefers the left-most X-Forwarded-For entry —
    # trustworthy only because nothing but the proxy can reach this port.
    client = identity.client_ip(request)
    now = time.monotonic()

    # Try Redis first
    try:
        from . import db as _db
        if _db.redis_available():
            if not _db.rate_limit_check(client, _RL_MAX):
                raise HTTPException(429, "rate limit exceeded — slow down")
            return
    except HTTPException:
        raise
    except Exception:
        pass  # Redis error → fall through to in-memory

    # In-memory fallback (single-worker, not cluster-safe)
    hits = _rl_hits[client]
    while hits and now - hits[0] > _RL_WINDOW_S:
        hits.popleft()
    if len(hits) >= _RL_MAX:
        raise HTTPException(429, "rate limit exceeded — slow down")
    hits.append(now)


# dependency bundle for the expensive / abusable endpoints
_GUARDED = [Depends(rate_limit), Depends(require_api_key)]

#: The reference-data reads: rate-limited, and NOT behind ``PLATFORM_API_KEY`` (P6.7).
#:
#: THE COMMENT ABOVE ``_OWNER_EXEMPT`` CLAIMED THIS WAS ALREADY TRUE — "requiring
#: identity buys per-user rate limiting on the data moat for free" — and it was
#: not. Measured 2026-09-09 with `TestClient`, `RATE_LIMIT_PER_MIN=90`:
#:
#:     GET /components x120  ->  {200: 120}
#:     GET /status     x120  ->  {200: 90, 429: 30}
#:
#: Identity says WHO is calling. It does not count. Twenty routes served the BODYE
#: component, climate and certified-building datasets — the data moat — with no
#: ceiling at all.
#:
#: `rate_limit` ALONE, deliberately, and not ``_GUARDED``: that bundle also
#: carries ``require_api_key``, and adding it here would change what these routes
#: refuse rather than how often they answer. Their auth contract is unchanged.
#:
#: ``/health`` and ``/ready`` stay unlimited and are not in this list. They are
#: the two ``_OWNER_EXEMPT`` probes, curled by a monitor outside the box on a
#: fixed schedule; a limiter there turns a flapping monitor into the alert.
_REFERENCE_DATA = [Depends(rate_limit)]


# ── result cache (config-hash → result), bounded LRU ───────────────────────────
import hashlib
from collections import OrderedDict

_CACHE_MAX = settings.RESULT_CACHE_SIZE
_result_cache: "OrderedDict[str, dict]" = OrderedDict()


def _cache_key(*parts) -> str:
    blob = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


def _cache_get(key: str) -> Optional[dict]:
    # Primary: Redis (cluster-safe, shared across workers)
    try:
        from . import db as _db
        if _db.redis_available():
            raw = _db.redis_cache_get(key)
            if raw is not None:
                return json.loads(raw)
    except Exception:
        pass  # Redis error → fall through to in-memory
    # In-memory fallback
    if key in _result_cache:
        _result_cache.move_to_end(key)
        return _result_cache[key]
    return None


def _cache_put(key: str, value: dict) -> None:
    # Primary: Redis with TTL
    try:
        from . import db as _db
        if _db.redis_available():
            _db.redis_cache_set(key, json.dumps(value, default=str, ensure_ascii=False))
            return
    except Exception:
        pass  # Redis error → fall through to in-memory
    # In-memory fallback (LRU, single-worker)
    _result_cache[key] = value
    _result_cache.move_to_end(key)
    while len(_result_cache) > _CACHE_MAX:
        _result_cache.popitem(last=False)


#: Degradations that mean the platform cannot do its job, as opposed to doing it
#: worse. Without LibreOffice there is no exact recalculation — the whole
#: exact_recalc lane refuses — and without the corpus there is no citable
#: standard. A missing reranker or a stale dataset is a worse answer, not no
#: answer, so it never fails a probe.
BLOCKING_DEGRADATIONS = ("rag_store_unavailable", "libreoffice_missing", "recalc",
                         "identity_precondition_broken")


@app.get("/health")
def health() -> dict:
    """Liveness: the process is up and can answer. Always 200 unless it cannot.

    It used to return the literal ``"ok"`` and nothing else, so an operator
    reading it learned only that a socket was open (2026-08-23 audit). It now
    carries the same degradation list ``/status`` reports, which is the part that
    was missing. It deliberately does NOT go 503 on a degradation: Qdrant is
    single-writer, so a second process holding the store would flap this probe
    and take a live service out of rotation for a contention that harms nothing.
    Readiness has its own route below.
    """
    s = data.get_store()
    return {"status": "ok", "model": settings.MODEL_LABEL,
            "degradations": _safe_degradations(s),
            "inflight_turns": _inflight_turns,
            "components": len(s.components),
            "climate_datasets": len(s.climate), "buildings": len(s.buildings),
            "manufacturers": len(s.manufacturers),
            "workbook_measurements": brain.expensive_measurement_status(),
            "web_search": {
                "enabled": settings.WEB_SEARCH_PROVIDER.lower() == "brave",
                "provider": settings.WEB_SEARCH_PROVIDER.lower() or None,
                "configured": web_search.configured_provider() is not None,
            }}


def _safe_degradations(store: Any) -> list[str]:
    """``_degradations`` for a probe: never raises, whatever the subsystem does."""
    try:
        out = _degradations(store, rag.check_health())
    except Exception as exc:  # noqa: BLE001 — a probe that 500s is worse than one that reports
        # THE TYPE, NOT THE MESSAGE. Every other degradation is a fixed slug
        # (`rag_store_unavailable`, `libreoffice_missing`, …) and this was the
        # one free-text field in a body that is now reachable UNAUTHENTICATED —
        # `/api/health` and `/api/ready` bypass the login in `infra/Caddyfile`,
        # because a probe nobody can reach is not a probe. An exception message
        # routinely carries a filesystem path, so the class name is what goes
        # out and the message goes to the log, where it is already read.
        log.exception("health probe failed")
        out = [f"health_probe_failed: {type(exc).__name__}"]
    if _loopback_breach is not None:
        # Loudly, on the probe the load balancer reads — because the probe is
        # curled on loopback and would otherwise stay green over a service that
        # is answering 500 to every real request. `BLOCKING_DEGRADATIONS`
        # includes this prefix, so /ready turns 503.
        out.insert(0, f"identity_precondition_broken: {_loopback_breach}")
    return out


@app.get("/ready")
def ready(response: Response) -> dict:
    """Readiness: whether this instance should receive traffic.

    This is the probe to point a load balancer at. It answers **503** when a
    BLOCKING degradation is present, so a container that came up without
    LibreOffice or without its corpus is never handed a user question it can only
    answer badly — the failure mode a container build makes easy and a laptop
    never showed.
    """
    store = data.get_store()
    degraded = _safe_degradations(store)
    blocking = [d for d in degraded if d.startswith(BLOCKING_DEGRADATIONS)]
    if blocking:
        response.status_code = 503
    return {"ready": not blocking, "blocking": blocking, "degradations": degraded}


def _degradations(store: Any, rag_health: dict) -> list[str]:
    """Everything currently answering worse than it should, named.

    ``/status`` used to return the literal string "ok" on every code path, which
    made it a liveness probe wearing a health probe's name: the corpus could be
    unreadable and LibreOffice absent — no exact recalc, no citations — and it
    still said ok. A check that cannot fail reports nothing.
    """
    out: list[str] = []
    if not rag_health.get("store_available"):
        out.append("rag_store_unavailable: no corpus lane, so no citable BODYE source")
    if not rag_health.get("hybrid_sparse_available"):
        out.append("sparse_index_unavailable: retrieval is dense-only")
    if not rag_health.get("reranker_available"):
        out.append("reranker_unavailable: top-k ordering is first-stage only")
    if rag_health.get("model_matches_index") is False:
        out.append("encoder_index_mismatch: queries are embedded in a different "
                   "vector space than the index was built in")
    # A portable index was shipped and refused. The service is still answering —
    # it fell back to the on-disk Qdrant directory, which is a real index — but on
    # the single-writer path, and a digest mismatch means the vectors and the
    # passages in the image disagree. Neither fact is visible from a working reply.
    # The provider is refusing us, and it is not a transient refusal. A revoked key
    # or an empty balance stops every turn, and until now the only trace was a log
    # line — so "the copilot stopped answering" arrived with no answer attached.
    # NON-BLOCKING on purpose: the workbook lanes (read_file, evaluate_change,
    # check_compliance) do not need the LLM, so a worker in this state still has
    # real work it can do and should keep taking traffic.
    try:
        from . import brain as _brain_health
        rejection = _brain_health.llm_rejection()
    except Exception:  # noqa: BLE001 — a probe never fails on its own imports
        rejection = None
    if rejection:
        out.append(f"llm_provider_rejecting:{rejection['code']}: {rejection['guidance']}")
    # THE COST FIGURE, which is shown to a customer and was fiction until
    # 2026-09-10. `cost.rates_are_verified()` existed with NO CALLER and a
    # docstring claiming it "reports that to /health" — the same read/write
    # asymmetry this codebase keeps finding. It reports here now.
    #
    # NON-BLOCKING, both of them: a wrong price does not make an answer wrong,
    # and taking a worker out of rotation over a rate card would trade a
    # cosmetic defect for an outage.
    if not cost.rates_are_verified():
        out.append("cost_rates_unverified: no one has checked the price table "
                   "against the provider, so every cost shown is a guess")
    # AND NOT `cost.OFF_PEAK_MEASURED`, deliberately. A first version reported
    # `cost_rates_peak_only` whenever the discount window was untested — which is
    # ALWAYS, until somebody measures inside it. A degradation that is on
    # permanently is not a degradation; it is a line that teaches an operator to
    # skim the list, which is the opposite of what this list is for.
    # `test_wiring_invariants` caught it by asserting a healthy system reports
    # nothing. Peak-only pricing is a known limitation of a VERIFIED table, and
    # it lives in `cost.OFF_PEAK_MEASURED` and that module's docstring.
    if rag_health.get("portable_index_rejected"):
        out.append("portable_index_rejected: running on the single-writer on-disk "
                   f"store instead — {rag_health['portable_index_rejected']}")
    engine = phpp_bridge.engine_health()
    if not engine.get("soffice_on_path"):
        out.append("libreoffice_missing: exact_recalc lane unavailable, "
                   "what-if answers fall back to the cached graph")
    elif (engine.get("breaker") or {}).get("state") == "open":
        out.append("recalc_engine_down: LibreOffice crashed recently and the "
                   "circuit breaker is open — what-ifs fail fast with an honest "
                   "message until the automatic re-probe passes. Last error: "
                   f"{str((engine['breaker'].get('last_error') or ''))[:140]}")
    elif (engine.get("canary") or {}).get("ok") is False:
        out.append("recalc_canary_failing: soffice is on PATH but the last "
                   "canary recalc did not reproduce 2*3=6 — exact numbers "
                   f"cannot be trusted. Error: {str(engine['canary'].get('error') or '')[:140]}")
    if not store.components:
        out.append("component_catalogue_empty: certified-component resolution will miss")
    # A configuration that reads as applied and is not. `PLATFORM_DATABASE_URL` on an
    # image with no alembic and no Postgres driver used to start cleanly and run
    # on SQLite, because the lifespan swallowed the ImportError.
    try:
        from . import db as _db_health
        parked = _db_health.parked_db_failure()
    except Exception:  # noqa: BLE001
        parked = None
    if parked:
        out.append(f"database_url_ignored: {parked}")
    # BACKUPS WERE NOT IN THIS LIST AT ALL, which is how an instance could write
    # seven snapshots a week to the same disk it was protecting, copy them
    # nowhere, and have no surface anywhere say so. `push_offsite` has always
    # distinguished "nobody asked" from "it failed" — into a report nothing read.
    #
    # NOT blocking, deliberately: a missing off-site copy is not a reason to stop
    # sending this instance traffic, so `/ready` stays 200 and this shows on
    # `/health`, which a monitor can now reach.
    try:
        out.extend(backup.health())
    except Exception as exc:  # noqa: BLE001 — a probe never fails on its own check
        out.append(f"backup_probe_failed: {type(exc).__name__}")
    return out


@app.get("/status")
def status(canary: int = 0, _rl: None = Depends(rate_limit)) -> dict:
    """Extended health, including RAG subsystem degradation flags."""
    from . import web_search

    s = data.get_store()
    rag_health = rag.check_health()
    if canary:
        phpp_bridge.recalc_canary(force=True)
    degraded = _degradations(s, rag_health)
    return {
        # "down" is not reachable from inside the process — if this handler runs,
        # the service is up. It exists so a caller can branch on three states
        # without special-casing a connection error.
        "status": "degraded" if degraded else "ok",
        "degradations": degraded,
        "model": settings.MODEL_LABEL,
        "components": len(s.components),
        "climate_datasets": len(s.climate),
        "buildings": len(s.buildings),
        "manufacturers": len(s.manufacturers),
        "rag": rag_health,
        # Breaker + last canary. "soffice on PATH" said ok through an entire
        # engine outage; this reports whether recalculation actually WORKS.
        # GET /status?canary=1 runs a real 2-cell recalc inline (~5-15s).
        "recalc_engine": phpp_bridge.engine_health(),
        "web_search": {
            "enabled": settings.WEB_SEARCH_PROVIDER.lower() == "brave",
            "provider": settings.WEB_SEARCH_PROVIDER.lower() or None,
            "configured": web_search.configured_provider() is not None,
        },
    }


# The four authorisation helpers live in ``app/deps.py`` now — one place, one
# import, and testable without standing up a route. These names stay because
# they are how this module refers to them and how the docstrings above name
# them; the fifth, ``_require_own_chunk_session``, is still defined below
# because its state (``_CHUNK_SESSION_OWNER``) is a monkeypatch target in two
# test modules and moving the state would silently stop the reset working.
#
# They are CALLED, not ``Depends``-ed, and ``deps.py`` records the measurement
# that decides it: a dependency solves BEFORE FastAPI validates the body, so
# wiring these up would turn eight measured 422s into 403/404s.
_require_admin = deps.require_admin
_require_own_conversation = deps.require_own_conversation
_require_own_memory_scope = deps.require_own_memory_scope
_require_single_owner_mode = deps.require_single_owner_mode


@app.get("/ops/web-knowledge/candidates", dependencies=_GUARDED)
def ops_web_knowledge_candidates(request: Request, owner: str | None = None) -> dict:
    """Admin review queue for candidate external knowledge."""
    _require_admin(request)
    return {"candidates": web_knowledge.candidates(owner=owner)}


@app.post("/ops/web-knowledge/{source_id}/approve", dependencies=_GUARDED)
def ops_web_knowledge_approve(source_id: str, request: Request) -> dict:
    """Promote a reviewed candidate into the global agent knowledge scope."""
    _require_admin(request)
    if not web_knowledge.approve_source(source_id):
        raise HTTPException(404, "candidate knowledge source not found")
    return {"source_id": source_id, "status": "approved", "scope": "global"}


@app.get("/ops/backup", dependencies=_GUARDED)
def ops_backup(request: Request, run: int = 0) -> dict:
    """Backup status. Read-only — see ``POST /ops/backup/run`` to spend the I/O.

    Admin-only: this reports the state of every owner's data at once.

    ``?run=1`` is still READ, and is refused rather than ignored. Silently
    answering with a status would leave an operator — or a cron line, or a
    bookmark — believing a backup ran when none did, which is worse than the
    CSRF hole that moved it.
    """
    _require_admin(request)
    if run:
        raise HTTPException(
            400, "running a backup is a POST: use POST /ops/backup/run. A GET "
                 "that spends an off-site push is triggerable by an <img> tag on "
                 "any page you visit.")
    return backup.status()


class BackupRunRequest(BaseModel):
    """The body that makes ``POST /ops/backup/run`` un-forgeable. See the route."""
    confirm: bool = Field(description="must be true; the field exists to force a "
                                      "JSON content type, which forces a preflight")


@app.post("/ops/backup/run", dependencies=_GUARDED)
def ops_backup_run(req: BackupRunRequest, request: Request) -> dict:
    """Run a full backup pass inline and return its report.

    This used to be ``GET /ops/backup?run=1``, and a side-effecting GET is
    CSRF-able from any website the operator visits: a browser sends a simple
    cross-origin GET regardless of CORS — CORS only stops the page *reading* the
    reply — so ``<img src="https://the-public-host/api/ops/backup?run=1">`` on any
    page would have had the authenticating proxy stamp Alvaro's identity, pass
    ``_require_admin``, and run a full backup pass plus an off-site rclone push
    to Google Drive.

    **The verb alone would not have closed it, and the review that asked for the
    change said it would.** A ``POST`` is only preflighted when it is not a
    CORS-*simple* request, and an auto-submitted cross-site
    ``<form method="POST">`` is simple: it sends
    ``application/x-www-form-urlencoded`` with no preflight, to any URL, carrying
    the identity the proxy stamps. A bodyless POST route would have run exactly
    as the GET did.

    What closes it is requiring a **JSON body**. ``application/json`` is not a
    simple content type, so a browser must preflight it, and the preflight fails
    against ``ALLOWED_ORIGINS``. A form posting ``text/plain`` (which is simple)
    does not parse as JSON either — FastAPI hands the raw bytes to the model and
    validation refuses — so the pass never starts. The verb is the honest
    signature; the body is the lock.
    """
    _require_admin(request)
    if not req.confirm:
        raise HTTPException(400, "send {\"confirm\": true} to run a backup pass")
    return backup.run_backup()


def _messages_columns(conn) -> set:
    """What ``messages`` actually has, asked of the database on every call.

    Deliberately not cached. ``header_json`` arrives by migration, and this
    endpoint has to name it in a SELECT to read it — a stale answer here means
    ``no such column``, i.e. the telemetry endpoint 500s while reporting on the
    health of everything else. Tests repoint ``settings.DB_PATH`` between cases
    too, so "the file under us cannot change" is not true here. One PRAGMA on an
    operator route is not a cost worth optimising against that.
    """
    return {r[1] for r in conn.execute("PRAGMA table_info(messages)")}


def _event_ms(event: dict) -> Optional[float]:
    """How long one ``tool/result`` event took, in milliseconds — or ``None``.

    ``None``, never ``0.0``, when the row cannot say: an event whose tool is
    still running has no ``t_end``, and a zero there would read as a tool that
    returned instantly rather than one that has not returned. That distinction is
    the entire reason this wave exists, so it is not flattened here.

    ``meta["ms"]`` wins over the timestamps when the writer recorded one, because
    the writer measured the call and this reader is subtracting two clock reads
    around it.
    """
    meta = event.get("meta")
    if not isinstance(meta, dict):
        try:
            meta = json.loads(event.get("meta_json") or "null")
        except Exception:  # noqa: BLE001 — an unparseable meta is not a reason to lose the row
            meta = None
    if isinstance(meta, dict):
        v = meta.get("ms")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            return float(v)
    t0, t1 = event.get("t_start"), event.get("t_end")
    if (isinstance(t0, (int, float)) and isinstance(t1, (int, float))
            and not isinstance(t0, bool) and not isinstance(t1, bool) and t1 >= t0):
        return (float(t1) - float(t0)) * 1000.0
    return None


def _tool_ms_by_message(conn, rows, *, who: str, platform_wide: bool) -> dict:
    """Per-tool wall-clock milliseconds for each stored turn, from ``turn_events``.

    Keyed by ``message_id`` as a **string**: ``messages.id`` is an INTEGER
    PRIMARY KEY and ``turn_events.message_id`` is TEXT, so the two only compare
    after one of them is coerced.

    A turn with no rows gets no entry, and the caller then omits ``tool_ms``
    entirely rather than reporting ``{}``. An empty breakdown and "no tools ran"
    are different claims and the endpoint must not conflate them — the same rule
    that made ``_event_ms`` return ``None``.

    Reading is owner-scoped by ``conversations.turn_events_for``, which resolves
    the owner by INNER JOIN ``messages`` → ``conversations``, the ruling this
    endpoint already applies to its own SELECT. The platform-wide (admin) view
    therefore cannot pass the admin's own address: it would match nobody else's
    conversations and return an empty breakdown that reads as "no tools ran". It
    asks each conversation who owns it instead.
    """
    reader = getattr(conversations, "turn_events_for", None)
    if not (getattr(settings, "TURN_EVENTS", False) and callable(reader)):
        return {}
    cids: list = []
    seen: set = set()
    for r in rows:
        cid = r["conversation_id"]
        if cid and cid not in seen:
            seen.add(cid)
            cids.append(cid)
    if not cids:
        return {}

    owners: dict = {}
    if platform_wide:
        qs = ",".join("?" * len(cids))
        for row in conn.execute(
                f"SELECT id, owner FROM conversations WHERE id IN ({qs})", cids):
            owners[row["id"]] = row["owner"]

    out: dict = {}
    for cid in cids:
        if platform_wide:
            owner = owners.get(cid)
            if owner is None:
                # An orphan message: the conversation row is gone, so there is
                # nobody to scope the event read to. The turn stays in the list
                # — it always has — and simply carries no breakdown.
                continue
        else:
            owner = identity.normalise(who)
        try:
            evs = reader(cid, owner=owner)
        except Exception as exc:  # noqa: BLE001 — telemetry never takes the route down
            log.warning("turn_events unreadable for conversation %s (%s: %s) — the "
                        "turn list is served without a tool breakdown", cid,
                        type(exc).__name__, exc)
            continue
        for e in evs or []:
            if not isinstance(e, dict) or (e.get("type") or "") != "tool/result":
                continue
            mid, name = e.get("message_id"), e.get("name")
            if mid in (None, "") or not name:
                # Unbound (the turn's `bind_turn_events_to_message` has not run
                # yet) or unnamed. Both are real states; neither can be attributed
                # to a turn, so neither is guessed at.
                continue
            ms = _event_ms(e)
            if ms is None:
                continue
            bucket = out.setdefault(str(mid), {})
            bucket[name] = round(bucket.get(name, 0.0) + ms, 1)
    return out


@app.get("/ops/turns", dependencies=_GUARDED)
def ops_turns(limit: int = 50, owner: str = Depends(deps.current_owner)) -> dict:
    """Per-turn telemetry, and the platform's own honesty record.

    Every turn records what it cost AND how well it behaved:
    ``citation_value_mismatches`` (a figure that contradicts the ref cited for
    it), ``unresolved_citations``, ``tool_failures``, ``refused_calls``,
    ``unaffordable_calls``, ``deadline_hit``. That was being written into a column
    declared INTEGER and read by nobody — measured on the live database, 16 turns
    carry a citation/value mismatch and 5 an unresolved citation, and nothing
    surfaced either.

    A promise nobody can check is not a promise, so this is the endpoint that
    checks it. It reads ``usage_json``, which ``conversations.append`` now writes
    at INSERT time — test 7 (conversation 787d964f7cff) found the column filled
    only by the startup migration, so this endpoint listed the one turn written
    before a reload and was blind to the three after it.

    **Scoped to the caller.** This used to be a bare ``SELECT ... FROM messages``
    with no owner clause and no join, so it handed every ``conversation_id`` on
    the platform — with its timestamps, token counts and integrity flags — to
    anyone who could reach the port. Message *bodies* were correctly scoped
    elsewhere, which made this pure metadata enumeration, and made this
    repository's own claim ("another owner's thread is a 404, not a filtered
    row") false as written. It now joins ``messages`` to ``conversations`` on
    ``owner``.

    An operator who genuinely needs the platform-wide view gets it by being named
    in ``PLATFORM_ADMIN_OWNERS`` — never by merely being authenticated. Note that
    "owner-scoped for everyone" is this route's DESIGN, not a fallback: a
    non-admin gets 200 and their own turns, which is why ``scope`` is reported.
    ``/ops/backup`` and ``/telemetry/errors`` are the admin-only pair and answer
    403 to everyone while ``PLATFORM_ADMIN_OWNERS`` is empty.

    **What Wave 0 added, and the one thing it must not be read as saying.** Three
    keys, all of them ABSENT rather than zero when there is nothing to report:

    * ``header_json`` — the system header the loop actually put in front of the
      model that turn, parsed. Written at append time beside ``usage_json``; a
      turn stored before the column existed, or whose loop published no header,
      simply has no key here rather than a plausible reconstruction.
    * ``tool_ms`` — ``{tool_name: milliseconds}``, summed from that turn's
      ``turn_events`` rows. Absent when the turn has no rows: an empty
      breakdown and "no tools ran" are different claims.
    * ``pressure_tokens`` / ``projected_tokens`` / ``context_window`` /
      ``malformed_tool_args``, which ride in from ``usage_json`` as every other
      usage key does.

    ``pressure_tokens`` and ``projected_tokens`` are **composition, not cost.**
    They describe what the window was made of — what the loop was about to send —
    and NOTHING WAS BILLED FOR THEM. Cost is ``prompt``/``completion``/``cached``
    and ``total_tokens``, and only those feed ``all_time``. Summing pressure into
    a spend figure would overstate it by whatever the loop was carrying, which on
    a long thread is most of the number. ``composition_not_cost`` in the response
    says so to any consumer that reads the body rather than this docstring.
    """
    limit = max(1, min(int(limit), 500))
    who = owner
    platform_wide = identity.is_admin(who)
    conn = conversations._connect()
    has_header = "header_json" in _messages_columns(conn)

    if platform_wide:
        rows = conn.execute(
            "SELECT id, conversation_id, created_at, total_tokens, usage_json"
            + (", header_json " if has_header else " ") +
            "FROM messages WHERE usage_json IS NOT NULL "
            "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    else:
        # INNER JOIN on purpose: a message whose conversation row is gone has no
        # owner, and "no owner" must never read as "yours".
        rows = conn.execute(
            "SELECT m.id AS id, m.conversation_id AS conversation_id, "
            "       m.created_at AS created_at, m.total_tokens AS total_tokens, "
            "       m.usage_json AS usage_json"
            + (", m.header_json AS header_json " if has_header else " ") +
            "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.usage_json IS NOT NULL AND c.owner = ? "
            "ORDER BY m.created_at DESC LIMIT ?",
            (identity.normalise(who), limit)).fetchall()

    tool_ms = _tool_ms_by_message(conn, rows, who=who, platform_wide=platform_wide)

    # `malformed_tool_args` joins the integrity counters rather than the cost
    # ones: a tool call the model emitted that would not parse is a defect in the
    # turn, in the same family as a citation that resolves to the wrong value.
    # `boundary_computed_input_gaps` is the ONE integrity dimension with no
    # counter of the loop's own: `brain._value_mismatches` and `_CitationScrub`
    # check that a citation resolves and that a figure matches it, and neither
    # asks whether a `computed` ref's own inputs can be opened. Left out of this
    # aggregate it was written to every turn's `usage_json` and summed by nobody
    # — the shape CLAUDE.md records twice ("an instrument that is written on
    # every turn and lights up on none"). It keeps its `boundary_` prefix here
    # for the same reason it keeps it on the turn: it is a second opinion,
    # measured at the storage boundary rather than inside the turn, and a reader
    # has to be able to tell the two apart.
    # `computed_input_refusals` is the loop's own half of that dimension, added
    # the day `brain._admit_refs` started enforcing O3 live: a ref a tool tried
    # to publish and the loop refused to make citable, because the derived
    # number named an input nothing in the turn or its carry can open. It is
    # NOT the same population as the `boundary_` counter beside it — that one
    # reads the refs the ANSWER CITED in the ledger that was STORED, and after
    # enforcement a refused ref never reaches that ledger at all. Both are
    # summed here so the two can be read against each other.
    turns, totals = [], {"citation_value_mismatches": 0, "unresolved_citations": 0,
                         "answer_publication_blocked": 0,
                         "answer_publication_unresolved_markers": 0,
                         "published_citation_value_mismatches": 0,
                         "published_unresolved_citations": 0,
                         "tool_failures": 0, "refused_calls": 0,
                         "unaffordable_calls": 0, "deadline_hit": 0,
                         "malformed_tool_args": 0,
                         "computed_input_refusals": 0,
                         "boundary_computed_input_gaps": 0,
                         # Proof-carrying numbers (telemetry) and the deterministic
                         # citation swap: summed here so the false-flag rate can be
                         # read off real traffic before anything is enforced.
                         "unbacked_numbers": 0,
                         "published_unbacked_numbers": 0,
                         "citation_swaps": 0}
    publication_checked_turns = 0
    meter = {"turns_with_meter": 0, "max_pressure_tokens": 0,
             "max_projected_tokens": 0, "context_window": None}
    for r in rows:
        try:
            usage = json.loads(r["usage_json"])
        except Exception:  # noqa: BLE001 — one unparseable row must not hide the rest
            continue
        if not isinstance(usage, dict):
            # `usage_json` has held a bare integer on legacy rows (the migration
            # copied the `tokens` column verbatim). It parses; it is not a usage
            # dict, and `**usage` would raise on it.
            continue
        if isinstance(usage.get("answer_publication_blocked"), bool):
            publication_checked_turns += 1
        for k in totals:
            v = usage.get(k)
            totals[k] += int(bool(v)) if k == "deadline_hit" else int(v or 0)
        turn = {"message_id": r["id"], "conversation_id": r["conversation_id"],
                "created_at": r["created_at"],
                "total_tokens": r["total_tokens"], **usage}
        if has_header:
            try:
                hdr = json.loads(r["header_json"] or "null")
            except Exception:  # noqa: BLE001
                hdr = None
            if hdr is not None:
                turn["header_json"] = hdr
        ms = tool_ms.get(str(r["id"]))
        if ms:
            turn["tool_ms"] = ms
        turns.append(turn)

        pressure = usage.get("pressure_tokens")
        projected = usage.get("projected_tokens")
        if isinstance(pressure, (int, float)) or isinstance(projected, (int, float)):
            meter["turns_with_meter"] += 1
            meter["max_pressure_tokens"] = max(meter["max_pressure_tokens"],
                                               int(pressure or 0))
            meter["max_projected_tokens"] = max(meter["max_projected_tokens"],
                                                int(projected or 0))
            if isinstance(usage.get("context_window"), (int, float)):
                meter["context_window"] = int(usage["context_window"])

    if platform_wide:
        agg = conn.execute(
            "SELECT COUNT(*) AS turns, SUM(total_tokens) AS tokens FROM messages "
            "WHERE total_tokens IS NOT NULL").fetchone()
    else:
        agg = conn.execute(
            "SELECT COUNT(*) AS turns, SUM(m.total_tokens) AS tokens FROM messages m "
            "JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.total_tokens IS NOT NULL AND c.owner = ?",
            (identity.normalise(who),)).fetchone()
    body = {
        "returned": len(turns),
        "scope": "platform" if platform_wide else "owner",
        "owner": who,
        "all_time": {"turns_with_tokens": agg["turns"], "total_tokens": agg["tokens"]},
        "integrity_totals_in_window": totals,
        "publication_checked_turns_in_window": publication_checked_turns,
        "note": "citation_value_mismatches counts candidate figures that contradict "
                "their cited evidence (legacy rows may already have emitted them); "
                "answer_publication_blocked counts withheld candidates, not successful tasks; "
                "published_* counters describe delivered text only for turns with a "
                "publication check, whose count is publication_checked_turns_in_window. "
                "Legacy rows without that check are not verified passes; "
                "unbacked_numbers counts figures in the candidate answer that no "
                "ledger ref backs under the typed rules of app.number_proof "
                "(telemetry: nothing is withheld for it), published_unbacked_numbers "
                "the same in delivered text; citation_swaps counts mis-cited figures "
                "re-pointed at the one ref that holds them; "
                "computed_input_refusals counts refs the agent loop refused to "
                "make citable because a derived number named an input nothing "
                "in the turn or its carry can open; "
                "boundary_computed_input_gaps counts answers citing a derived "
                "number whose own inputs do not resolve in the record stored "
                "beside it. Any value above zero is a defect, not a statistic.",
        # Stated in the payload, not only in the docstring, because the consumer
        # that would sum these into a bill is the one that never reads the
        # docstring.
        "composition_not_cost": {
            "keys": ["pressure_tokens", "projected_tokens"],
            "note": "pressure_tokens and projected_tokens describe what the "
                    "context window was MADE OF — what the loop was about to "
                    "send — not what was billed. Nothing was charged for them. "
                    "Cost is prompt/completion/cached and total_tokens, and "
                    "only those feed all_time.",
        },
        "turns": turns,
    }
    if meter["turns_with_meter"]:
        # Absent, not zeroed, when no turn in the window carries the meter: a
        # window of turns written before PLATFORM_TOKEN_METER existed has nothing to
        # say about context pressure, and "0" would be an answer rather than a
        # silence.
        body["context_meter_in_window"] = meter
    return body


# ── data freshness & quality ────────────────────────────────────────────────
@app.get("/data/freshness", dependencies=_REFERENCE_DATA)
def data_freshness() -> dict:
    """Per-source data freshness: count, last-updated timestamp, and stale flag."""
    return data.get_freshness()


@app.get("/data/quality", dependencies=_REFERENCE_DATA)
def data_quality_check() -> dict:
    """Run data-quality checks on-demand and return validated vs. failed counts."""
    return data_quality.validate_all()


# ── reference data ───────────────────────────────────────────────────────────
@app.get("/components/categories", dependencies=_REFERENCE_DATA)
def component_categories() -> list:
    return data.get_store().component_categories()


@app.get("/components", dependencies=_REFERENCE_DATA)
def components(type: Optional[str] = None, q: Optional[str] = None,
               manufacturer: Optional[str] = None, limit: int = Query(50, le=500)) -> list:
    return data.get_store().search_components(type, q, manufacturer, limit)


@app.get("/components/{pk}", dependencies=_REFERENCE_DATA)
def component(pk: str) -> dict:
    c = data.get_store().get_component(pk)
    if not c:
        raise HTTPException(404, "component not found")
    return c


@app.get("/climate", dependencies=_REFERENCE_DATA)
def climate_search(q: Optional[str] = None, country: Optional[str] = None,
                   limit: int = Query(50, le=500)) -> list:
    return data.get_store().search_climate(q, country, limit)


@app.get("/climate/nearest", dependencies=_REFERENCE_DATA)
def climate_nearest(lat: float, lon: float) -> dict:
    r = data.get_store().nearest_climate(lat, lon)
    if not r:
        raise HTTPException(404, "no climate data")
    return r


# NOTE: must be declared BEFORE /climate/{uid} or it is shadowed (uid="points").
@app.get("/climate/points", dependencies=_REFERENCE_DATA)
def climate_points() -> list:
    return data.get_store().climate_points()


@app.get("/climate/coverage", dependencies=_REFERENCE_DATA)
def climate_coverage() -> dict:
    """Station density stats: coverage by source (bodye / epw / era5), per-country
    counts, and the effective radius for nearest-station resolution."""
    store = data.get_store()
    bodye_count = len(store.climate)
    epw_count = len(store._epw_index)
    era5_note = "global 0.25 deg grid (always available)"
    # Per-country breakdown
    from collections import Counter
    bodye_by_country = Counter(c.get("country", "??") for c in store.climate)
    epw_by_country = Counter(e.get("country", "??") for e in store._epw_index)
    all_countries = sorted(set(bodye_by_country) | set(epw_by_country))
    by_country = []
    for cc in all_countries:
        by_country.append({
            "country": cc,
            "bodye_stations": bodye_by_country.get(cc, 0),
            "epw_stations": epw_by_country.get(cc, 0),
        })
    # Effective coverage: for each BODYE station, compute distance to nearest neighbour
    # (gives a rough measure of station density / gap size)
    avg_gap_km = None
    if store._geo:
        geo_bodye = [(lat, lon) for _, lat, lon, src in store._geo if src == "bodye"]
        if len(geo_bodye) > 1:
            gaps = []
            for i, (lat1, lon1) in enumerate(geo_bodye):
                min_d = float("inf")
                for j, (lat2, lon2) in enumerate(geo_bodye):
                    if i == j:
                        continue
                    d = data._haversine(lat1, lon1, lat2, lon2)
                    if d < min_d:
                        min_d = d
                gaps.append(min_d)
            if gaps:
                avg_gap_km = round(sum(gaps) / len(gaps), 1)
    return {
        "bodye_stations": bodye_count,
        "epw_stations": epw_count,
        "era5_coverage": era5_note,
        "by_country": by_country,
        "total_countries_with_stations": len(all_countries),
        "avg_nearest_bodye_gap_km": avg_gap_km,
    }


@app.get("/climate/{uid}", dependencies=_REFERENCE_DATA)
def climate(uid: str) -> dict:
    # uid = "country:id", e.g. "ES:0001c" (id alone is not unique across countries)
    c = data.get_store().get_climate(uid)
    if not c:
        raise HTTPException(404, "climate dataset not found")
    return c


@app.get("/buildings/stats", dependencies=_REFERENCE_DATA)
def building_stats(country: Optional[str] = None, build_type: Optional[str] = None) -> dict:
    return data.get_store().building_stats(country, build_type)


@app.get("/buildings/by_country", dependencies=_REFERENCE_DATA)
def buildings_by_country() -> list:
    return data.get_store().buildings_by_country()


@app.get("/buildings/histogram", dependencies=_REFERENCE_DATA)
def buildings_histogram(field: str = "heating_demand_kwh_m2a", bins: int = Query(24, le=60),
                        lo: float = 0.0, hi: float = 60.0, country: Optional[str] = None) -> dict:
    return data.get_store().histogram(field, bins, lo, hi, country=country)


@app.get("/buildings/benchmark", dependencies=_REFERENCE_DATA)
def benchmark(heating: Optional[float] = None, country: Optional[str] = None,
              construction_type: Optional[str] = None) -> dict:
    return data.get_store().benchmark(heating, country, construction_type)


@app.get("/buildings/by_construction", dependencies=_REFERENCE_DATA)
def buildings_by_construction() -> list:
    return data.get_store().buildings_by_construction()


@app.get("/buildings/search", dependencies=_REFERENCE_DATA)
def buildings_search(q: Optional[str] = None, country: Optional[str] = None,
                     construction_type: Optional[str] = None, sort: Optional[str] = None,
                     order: str = "asc", limit: int = Query(60, le=200), offset: int = Query(0, ge=0)) -> dict:
    return data.get_store().search_buildings(q, country, construction_type, sort, order, limit, offset)


# NOTE: declared AFTER the literal /buildings/* routes so "{id}" doesn't shadow them.
@app.get("/buildings/{bid}", dependencies=_REFERENCE_DATA)
def building_detail(bid: str) -> dict:
    b = data.get_store().get_building(bid)
    if not b:
        raise HTTPException(404, "building not found")
    return b


# ── similarity recommender ────────────────────────────────────────────────────





# ── engine ───────────────────────────────────────────────────────────────────
OrientationT = Literal["north", "east", "south", "west", "horizontal"]
BoundaryT = Literal["exterior", "ground", "unconditioned"]


class OpaqueIn(BaseModel):
    name: str
    area: float = Field(ge=0, le=100_000)
    u_value: float = Field(gt=0, le=10)
    boundary: BoundaryT = "exterior"
    # None → engine auto-resolves (ISO 13370 slab factor for ground; 1.0 for exterior)
    reduction_factor: Optional[float] = Field(default=None, ge=0, le=1)
    orientation: Optional[OrientationT] = None       # sun-exposed opaque face (e.g. roof "horizontal")
    absorptivity: float = Field(default=0.6, ge=0, le=1)


class BridgeIn(BaseModel):
    name: str
    psi: float = Field(ge=-1, le=5)
    length: float = Field(ge=0, le=100_000)
    reduction_factor: float = Field(default=1.0, ge=0, le=1)


class WindowIn(BaseModel):
    name: str
    area: float = Field(ge=0, le=100_000)
    u_installed: float = Field(default=0.8, gt=0, le=10)     # typical PH triple-glazed
    g_value: float = Field(default=0.55, ge=0, le=1)          # typical PH triple-glazed
    frame_fraction: float = Field(default=0.3, ge=0, lt=1)    # typical PH window
    orientation: OrientationT
    shading_factor: float = Field(default=1.0, ge=0, le=1)
    shading_horizon: float = Field(default=1.0, ge=0, le=1)
    shading_overhang: float = Field(default=1.0, ge=0, le=1)
    shading_reveal: float = Field(default=1.0, ge=0, le=1)
    boundary: BoundaryT = "exterior"
    reduction_factor: float = Field(default=1.0, ge=0, le=1)


class BuildingIn(BaseModel):
    treated_floor_area: float = Field(gt=0, le=1_000_000)
    n50: float = Field(default=0.6, ge=0, le=50)
    net_volume: float = Field(default=0.0, ge=0, le=10_000_000)
    clear_height: float = Field(default=2.5, gt=0, le=50)
    indoor_temp_heating: float = Field(default=20.0, ge=10, le=30)
    indoor_temp_cooling: float = Field(default=25.0, ge=15, le=35)
    internal_gains: float = Field(default=2.1, ge=0, le=50)
    spec_heat_capacity: float = Field(default=84.0, gt=0, le=1000)
    infiltration_e: float = Field(default=0.07, ge=0, le=1)
    vent_design_ach: float = Field(default=0.4, ge=0, le=10)
    hrv_effective: float = Field(default=0.0, ge=0, le=1)
    # simplified systems model (PER / primary energy)
    dhw_demand: float = Field(default=15.0, ge=0, le=100)
    household_electricity: float = Field(default=15.0, ge=0, le=100)
    heating_spf: float = Field(default=2.5, gt=0, le=10)
    dhw_spf: float = Field(default=2.3, gt=0, le=10)
    pv_generation: float = Field(default=0.0, ge=0, le=500)
    # floor geometry for real ISO 13370 perimeter (m).  When unset, the
    # engine falls back to the square-footprint estimate P = 4·√(TFA).
    floor_width: Optional[float] = Field(default=None, ge=0, le=10_000)
    floor_depth: Optional[float] = Field(default=None, ge=0, le=10_000)
    opaque_components: List[OpaqueIn] = Field(default_factory=list)
    windows: List[WindowIn] = Field(default_factory=list)
    thermal_bridges: List[BridgeIn] = Field(default_factory=list)


class CalculateRequest(BaseModel):
    building: BuildingIn
    climate_uid: str  # "country:id", from /climate/nearest or /climate search
    method: str = Field(default="monthly", pattern="^(monthly|hourly)$")


@app.post("/calculate", dependencies=_GUARDED)
def calculate(req: CalculateRequest,
              uncertainty_flag: bool = Query(default=False, alias="uncertainty")) -> dict:
    store = data.get_store()
    clim_rec = store.get_climate(req.climate_uid)
    if not clim_rec:
        raise HTTPException(404, f"climate '{req.climate_uid}' not found")
    bd = req.building.model_dump()
    key = _cache_key("calc", bd, req.climate_uid, str(uncertainty_flag))
    # Don't serve cached results when uncertainty is requested (cache stores only deterministic).
    if not uncertainty_flag:
        cached = _cache_get(key)
        if cached is not None:
            return cached
    clim = data.climate_to_engine(clim_rec)
    try:
        building = engine.building_from_dict(bd)  # single shared builder — no drift
        if uncertainty_flag:
            result = uncertainty.calculate_with_uncertainty(building, clim)
        else:
            result = engine.calculate(building, clim, method=req.method)
    except (ValueError, KeyError, AttributeError) as e:
        raise HTTPException(400, f"invalid design: {e}")
    except Exception as e:  # noqa: BLE001
        telemetry.log_failure_async_safe("engine", str(e), file_type="calculate")
        raise HTTPException(500, f"engine error: {type(e).__name__}")
    result["climate"] = {"id": clim.id, "name": clim.name, "country": clim.country}
    if not uncertainty_flag:
        _cache_put(key, result)
    return result


# ── client report ────────────────────────────────────────────────────────────────
class ReportRequest(BaseModel):
    building: BuildingIn
    climate_uid: str
    project: str = "Platform modular home"


#: The two engine routes behind `PLATFORM_ENGINE_ROUTES`.
#:
#: A CONDITIONAL DECORATOR RATHER THAN A 404 INSIDE THE HANDLER, because the
#: difference is visible: with the flag off the path is not in the OpenAPI
#: schema and `/docs` does not offer it, so nobody builds against a route that
#: is not there. A handler that raises 404 still advertises itself.
_engine_route = (app.post if settings.ENGINE_ROUTES
                 else (lambda *a, **k: (lambda fn: fn)))


@_engine_route("/report", dependencies=_GUARDED)
def client_report(req: ReportRequest) -> dict:
    store = data.get_store()
    clim_rec = store.get_climate(req.climate_uid)
    if not clim_rec:
        raise HTTPException(404, f"climate '{req.climate_uid}' not found")
    clim = data.climate_to_engine(clim_rec)
    try:
        result = engine.calculate(engine.building_from_dict(req.building.model_dump()), clim)
    except (ValueError, KeyError, AttributeError) as e:
        raise HTTPException(400, f"invalid design: {e}")
    result["climate"] = {"id": clim.id, "name": clim.name, "country": clim.country}
    result["_n50"] = f"{req.building.n50:.2f} /h"
    roof_area = sum(o.area for o in req.building.opaque_components
                    if o.name.lower() == "roof" or o.orientation == "horizontal")
    rw = _rainwater_calc(roof_area) if roof_area > 0 else None
    markdown = report.generate(result, project=req.project, location=clim.name, rainwater=rw)
    return {"markdown": markdown}



# ── Certification pack ───────────────────────────────────────────────────────────
class CertPackRequest(BaseModel):
    building: BuildingIn
    climate_uid: str
    construction_type: str = Field(default="", description="e.g. timber_frame, clt, lgs, hybrid")
    module_count: Optional[int] = Field(default=None, ge=0, le=1000)
    project: str = Field(default="Platform modular home")


@_engine_route("/certification/generate-pack", dependencies=_GUARDED)
def generate_certification_pack(req: CertPackRequest) -> dict:
    """Generate a certification submission pack as a .zip bundle.

    Produces a .zip with 9 Markdown documents + a component certificate JSON.
    Each document carries the design-stage-estimate disclaimer.
    The pack is raw material for a BODYE-approved certifier review — it is NOT a
    certification and must not be presented as one.
    """
    store = data.get_store()
    clim_rec = store.get_climate(req.climate_uid)
    if not clim_rec:
        raise HTTPException(404, f"climate '{req.climate_uid}' not found")
    clim = data.climate_to_engine(clim_rec)
    try:
        eb = engine.building_from_dict(req.building.model_dump())
        result = engine.calculate(eb, clim)
    except (ValueError, KeyError, AttributeError) as e:
        raise HTTPException(400, f"invalid design: {e}")
    result["climate"] = {"id": clim.id, "name": clim.name, "country": clim.country}
    result["_n50"] = f"{req.building.n50:.2f} /h"

    from . import certification_pack as cp
    pack_bytes, filepath = cp.generate_and_save(
        eb, result, clim_rec,
        construction_type=req.construction_type,
        module_count=req.module_count,
        project_name=req.project,
    )
    validation = cp.validate_pack(pack_bytes)

    import base64
    return {
        "download_url": filepath,
        "file_size_bytes": len(pack_bytes),
        "document_count": len(validation.get("documents", [])),
        "documents": validation.get("documents", []),
        "pack_valid": validation.get("valid", False),
        "validation_issues": validation.get("missing", []) + validation.get("disclaimer_issues", []),
        "base64_pack": base64.b64encode(pack_bytes).decode("ascii"),
        "note": "Design-stage estimate — NOT a Passive House certification. All documents are raw material for a BODYE-approved certifier review.",
    }

# ── rainwater / stormwater (out-of-ISO bolt-on) ────────────────────────────────────
def _rainwater_calc(roof_area: float, annual_rainfall_mm: float = 800.0,
                    runoff_coeff: float = 0.8) -> dict:
    """Harvestable volume = roof area × rainfall × runoff coefficient (1 mm over 1 m² = 1 L)."""
    harvest_l = roof_area * annual_rainfall_mm * runoff_coeff
    return {
        "roof_area_m2": roof_area,
        "annual_rainfall_mm": annual_rainfall_mm,
        "runoff_coeff": runoff_coeff,
        "harvestable_litres_per_year": round(harvest_l),
        "harvestable_m3_per_year": round(harvest_l / 1000, 1),
        "suggested_tank_m3": round(harvest_l / 1000 * 0.05, 1),  # ~5% of annual as buffer
        "note": "Indicative estimate; rainfall is user-supplied (not from the BODYE climate set).",
    }


@app.get("/rainwater", dependencies=_REFERENCE_DATA)
def rainwater(roof_area: float = Query(gt=0, le=100_000),
              annual_rainfall_mm: float = Query(default=800, ge=0, le=10_000),
              runoff_coeff: float = Query(default=0.8, ge=0, le=1)) -> dict:
    """Simple rainwater-harvesting / stormwater estimate (out of ISO 52016 scope)."""
    return _rainwater_calc(roof_area, annual_rainfall_mm, runoff_coeff)


# ── guided configurator ─────────────────────────────────────────────────────────
# ── climate-aware baseline design ──────────────────────────────────────────────
@app.get("/defaults/design", dependencies=_REFERENCE_DATA)
def defaults_design(lat: float, lon: float):
    """Return a sensible starting Building dict for the given lat/lon, based on the
    nearest climate station's heating/cooling degree-days."""
    store = data.get_store()
    clim = store.nearest_climate(lat, lon)
    if not clim:
        raise HTTPException(404, "no climate data for this location")
    full = store.get_climate(clim["uid"])
    if not full:
        raise HTTPException(404, "climate dataset not found")
    from .defaults import design_for_climate
    return design_for_climate(full)


# ── projects (server-side persistence for a saved design) ───────────────────────
class ProjectCreate(BaseModel):
    name: str = "Untitled project"
    building: dict = Field(default_factory=dict)
    climate_uid: Optional[str] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    building: Optional[dict] = None
    climate_uid: Optional[str] = None


_LEGACY_PROJECT_GUARD = _GUARDED + [Depends(_require_single_owner_mode)]


@app.get("/projects", dependencies=_LEGACY_PROJECT_GUARD)
async def list_projects() -> list:
    return await anyio.to_thread.run_sync(projects.list_all)


@app.post("/projects", dependencies=_LEGACY_PROJECT_GUARD)
async def create_project(req: ProjectCreate) -> dict:
    return await anyio.to_thread.run_sync(projects.create, req.name, req.building, req.climate_uid)


@app.get("/projects/{pid}", dependencies=_LEGACY_PROJECT_GUARD)
async def get_project(pid: str) -> dict:
    p = await anyio.to_thread.run_sync(projects.get, pid)
    if not p:
        raise deps.no_such_project()
    return p


@app.patch("/projects/{pid}", dependencies=_LEGACY_PROJECT_GUARD)
async def update_project(pid: str, req: ProjectUpdate) -> dict:
    ok = await anyio.to_thread.run_sync(
        lambda: projects.update(pid, name=req.name, building=req.building, climate_uid=req.climate_uid)
    )
    if not ok:
        raise HTTPException(404, "project not found or nothing to update")
    return {"id": pid}


@app.delete("/projects/{pid}", dependencies=_LEGACY_PROJECT_GUARD)
async def delete_project(pid: str) -> dict:
    ok = await anyio.to_thread.run_sync(projects.delete, pid)
    if not ok:
        raise deps.no_such_project()
    return {"deleted": pid}


@app.get("/projects/{pid}/versions", dependencies=_LEGACY_PROJECT_GUARD)
async def list_versions(pid: str) -> list:
    return await anyio.to_thread.run_sync(projects.list_versions, pid)


@app.post("/projects/{pid}/versions/{version}/restore", dependencies=_LEGACY_PROJECT_GUARD)
async def restore_version(pid: str, version: int) -> dict:
    building = await anyio.to_thread.run_sync(projects.restore_version, pid, version)
    if not building:
        raise HTTPException(404, "version not found")
    return {"building": building}


@app.get("/projects/{pid}/decision_graph", dependencies=_LEGACY_PROJECT_GUARD)
async def decision_graph(pid: str) -> dict:
    """Return a DAG of design decisions with rationale."""
    return await anyio.to_thread.run_sync(projects.decision_graph, pid)




















# ── conversations (server-side persistence for the copilot) ─────────────────────
class ConversationCreate(BaseModel):
    title: str = "New conversation"
    design_context: dict = Field(default_factory=dict)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


def _parse_time_param(value: Optional[str]) -> Optional[float]:
    """Parse an ISO-8601 date string or epoch-timestamp string into a float (seconds).

    Returns None when *value* is None or unparseable.
    """
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        from datetime import datetime
        try:
            return datetime.fromisoformat(value.strip()).timestamp()
        except (ValueError, TypeError):
            return None


@app.get("/conversations", dependencies=_GUARDED)
async def list_conversations(
    q: str = Query(default=None, description="Search conversations by title (LIKE match)"),
    before: str = Query(default=None, description="ISO date or epoch timestamp — return conversations created before this time"),
    after: str = Query(default=None, description="ISO date or epoch timestamp — return conversations created after this time"),
    sort: str = Query(default="updated", pattern="^(updated|created|tokens|cost)$",
                      description="Sort order: updated, created, tokens, or cost"),
    limit: int = Query(default=50, ge=1, le=500, description="Maximum conversations to return"),
    owner: str = Depends(deps.current_owner),
) -> list:
    """List conversations with optional search, date filtering, and sorting.

    When called with no parameters this behaves like the previous list-all
    endpoint (newest first, limited to 50).
    """
    before_ts = _parse_time_param(before)
    after_ts = _parse_time_param(after)
    return await anyio.to_thread.run_sync(
        lambda: conversations.search_conversations(
            query=q, before=before_ts, after=after_ts, sort=sort, limit=limit,
            owner=owner,
        )
    )


@app.post("/conversations", dependencies=_GUARDED)
async def create_conversation(req: ConversationCreate,
                              owner: str = Depends(deps.current_owner)) -> dict:
    return await anyio.to_thread.run_sync(
        lambda: conversations.create(req.title, req.design_context, owner=owner))


@app.get("/conversations/{cid}", dependencies=_GUARDED)
async def get_conversation(cid: str, owner: str = Depends(deps.current_owner)) -> dict:
    conv = await anyio.to_thread.run_sync(lambda: conversations.get(cid, owner=owner))
    if not conv:
        raise deps.no_such_conversation()
    msgs = await anyio.to_thread.run_sync(conversations.messages, cid)
    # Attach per-message cost computed from stored token counts
    for m in msgs:
        m["cost"] = conversations.message_cost(m)
    conv["messages"] = msgs
    # The plan switch renders from these, and it renders DISABLED until it has
    # them. `plan_mode` is the durable per-conversation record
    # (`{active, since, source}`), `plan_status` the standing plan's own state —
    # a reader returning to a thread must be able to see that a plan is waiting
    # on them, not just that the mode is on.
    #
    # Read here rather than added to `conversations.get`: that function is the
    # ROW, and these two live in their own columns behind a fold that treats a
    # missing/failed store as "off" (`brain._read_plan_column`). Keeping the
    # degrade in one place is what stops a broken store reading as a lit switch.
    conv["plan_mode"] = await anyio.to_thread.run_sync(brain.known_plan_mode, cid)
    conv["plan_status"] = (await anyio.to_thread.run_sync(
        brain.known_plan, cid)).get("status") or ""
    return conv


@app.patch("/conversations/{cid}", dependencies=_GUARDED)
async def rename_conversation(cid: str, req: ConversationRename,
                              owner: str = Depends(deps.current_owner)) -> dict:
    ok = await anyio.to_thread.run_sync(
        lambda: conversations.rename(cid, req.title, owner=owner))
    if not ok:
        raise deps.no_such_conversation()
    return {"id": cid, "title": req.title}


@app.delete("/conversations/{cid}", dependencies=_GUARDED)
async def delete_conversation(cid: str, owner: str = Depends(deps.current_owner)) -> dict:
    ok = await anyio.to_thread.run_sync(lambda: conversations.delete(cid, owner=owner))
    if not ok:
        raise deps.no_such_conversation()
    return {"deleted": cid}


class KnowledgeSaveDecision(BaseModel):
    """Only the immutable intent version is accepted, never replacement content."""
    model_config = {"extra": "forbid"}
    intent_version: str = Field(min_length=1, max_length=128)


def _knowledge_context(cid: str, owner: str) -> dict:
    conversation = conversations.get(cid, owner=owner)
    if conversation is None:
        raise deps.no_such_conversation()
    context = {"owner": owner, "conversation_id": cid,
               "project_id": conversation.get("project_id") or None}
    web_knowledge.validate_context(**context)
    return context


def _knowledge_not_available(exc: web_knowledge.KnowledgeValidationError) -> HTTPException:
    # No distinction between unknown, foreign, expired or stale-version ids.
    return HTTPException(404, "knowledge save is unavailable; refresh or open the source again")


def _require_knowledge_json(request: Request) -> None:
    # A browser's simple cross-site form POST is not an affirmative decision.
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "knowledge decisions require application/json")


@app.get("/conversations/{cid}/knowledge-saves", dependencies=_GUARDED)
def list_knowledge_saves(cid: str, owner: str = Depends(deps.current_owner)) -> dict:
    """Restore this conversation's bounded confirmation queue and current receipts."""
    try:
        return {"intents": web_knowledge.list_intents(**_knowledge_context(cid, owner))}
    except web_knowledge.KnowledgeValidationError as exc:
        raise _knowledge_not_available(exc) from exc


@app.post("/conversations/{cid}/knowledge-saves/{intent_id}/confirm", dependencies=_GUARDED)
def confirm_knowledge_save(cid: str, intent_id: str, req: KnowledgeSaveDecision,
                           request: Request, owner: str = Depends(deps.current_owner)) -> dict:
    """Human-only commit boundary; model tools can prepare but cannot confirm."""
    _require_knowledge_json(request)
    try:
        return {"intent": web_knowledge.confirm_save(
            **_knowledge_context(cid, owner), intent_id=intent_id,
            intent_version=req.intent_version, validate_current_context=True)}
    except web_knowledge.KnowledgeValidationError as exc:
        raise _knowledge_not_available(exc) from exc


@app.post("/conversations/{cid}/knowledge-saves/{intent_id}/cancel", dependencies=_GUARDED)
def cancel_knowledge_save(cid: str, intent_id: str, req: KnowledgeSaveDecision,
                          request: Request, owner: str = Depends(deps.current_owner)) -> dict:
    _require_knowledge_json(request)
    try:
        return {"intent": web_knowledge.cancel_intent(
            **_knowledge_context(cid, owner), intent_id=intent_id,
            intent_version=req.intent_version, validate_current_context=True)}
    except web_knowledge.KnowledgeValidationError as exc:
        raise _knowledge_not_available(exc) from exc


@app.delete("/web-knowledge/{source_id}", dependencies=_GUARDED)
def delete_web_knowledge(source_id: str, owner: str = Depends(deps.current_owner)) -> dict:
    """Delete the owner's source and revoke receipts before any vector cleanup."""
    if not web_knowledge.delete_source(source_id, owner=owner):
        raise HTTPException(404, "knowledge source not found")
    return {"deleted": source_id}


@app.post("/ops/web-knowledge/{source_id}/reject", dependencies=_GUARDED)
def reject_web_knowledge(source_id: str, request: Request) -> dict:
    """Operator rejection is terminal for the existing confirmation receipt."""
    _require_admin(request)
    _require_knowledge_json(request)
    if not web_knowledge.reject_source(source_id):
        raise HTTPException(404, "knowledge source not found")
    return {"source_id": source_id, "status": "rejected"}


# ── design snapshots (undo/redo, S14-D2) ─────────────────────────────────────
class SnapshotRequest(BaseModel):
    description: str = Field(min_length=1, max_length=300)


class RestoreSnapshotRequest(BaseModel):
    snapshot_id: int = Field(ge=1)


@app.get("/conversations/{cid}/snapshots", dependencies=_GUARDED)
async def list_snapshots(cid: str, request: Request) -> list:
    """List all design snapshots for a conversation, newest first."""
    await anyio.to_thread.run_sync(_require_own_conversation, cid, request)
    return await anyio.to_thread.run_sync(conversations.list_snapshots, cid)


@app.post("/conversations/{cid}/snapshots", dependencies=_GUARDED)
async def create_snapshot(cid: str, req: SnapshotRequest, request: Request,
                          design_context: dict = {}) -> dict:
    """Save the current design state as a named snapshot."""
    await anyio.to_thread.run_sync(_require_own_conversation, cid, request)
    sid = await anyio.to_thread.run_sync(
        conversations.snapshot_design, cid, req.description, design_context,
    )
    return {"id": sid, "description": req.description}


@app.post("/conversations/{cid}/snapshots/restore", dependencies=_GUARDED)
async def restore_snapshot(cid: str, req: RestoreSnapshotRequest,
                           request: Request) -> dict:
    """Restore the design to a previous snapshot."""
    await anyio.to_thread.run_sync(_require_own_conversation, cid, request)
    restored = await anyio.to_thread.run_sync(
        conversations.restore_snapshot, cid, req.snapshot_id,
    )
    if not restored:
        raise HTTPException(404, f"snapshot {req.snapshot_id} not found")
    return {"conversation_id": cid, "snapshot_id": req.snapshot_id,
            "design_context": restored}


# ── copilot memory (durable blocks) + task ledger ───────────────────────────────
class MemoryBlockUpdate(BaseModel):
    label: str = Field(min_length=1, max_length=64)
    value: str = Field(default="", max_length=4000)


# These three carried no `dependencies=_GUARDED` and no owner check of any kind:
# no rate limit, no API key, and a 200 for anybody who could name a scope. The
# read was bad enough (`{'scope': '20a9e37e7435', 'blocks': {'budget': 'EUR 1.2M
# secret'}}`, measured as the wrong owner). The WRITE is worse than a data leak:
# `brain.py:1191` reads these blocks straight into the turn's context, so a block
# written on somebody else's scope is text injected into their agent.

@app.get("/memory/{scope}", dependencies=_GUARDED)
async def get_memory(scope: str, request: Request) -> dict:
    """Durable memory blocks the copilot keeps about a project (scope = project id, or the
    conversation id when no project is set)."""
    await anyio.to_thread.run_sync(_require_own_memory_scope, scope, request)
    blocks = await anyio.to_thread.run_sync(memory.get_blocks, scope)
    return {"scope": scope, "blocks": blocks}


@app.put("/memory/{scope}", dependencies=_GUARDED)
async def put_memory(scope: str, req: MemoryBlockUpdate, request: Request) -> dict:
    # The guard already resolves the caller — it returns "the caller, once this memory
    # scope is established as theirs" — and this route used to discard it. F5 keeps it:
    # a history row with no owner cannot be scoped, so `cognition.temporal` refuses it,
    # and the write would silently keep no history.
    who = await anyio.to_thread.run_sync(_require_own_memory_scope, scope, request)
    return await anyio.to_thread.run_sync(
        functools.partial(memory.upsert_block, scope, req.label, req.value,
                          owner=who))


@app.get("/memory/{scope}/{label}/history", dependencies=_GUARDED)
async def get_memory_history(scope: str, label: str, request: Request) -> dict:
    """Every value this block has held, oldest first, with the dates it changed.

    The block itself is one value; this is what the overwrite used to destroy. Empty
    until something writes with an owner, and empty for a scope written before F5 —
    a history that starts when the recording starts, rather than one back-filled from
    a timeline nobody kept.
    """
    who = await anyio.to_thread.run_sync(_require_own_memory_scope, scope, request)
    from .cognition import project_history as _history
    rows = await anyio.to_thread.run_sync(
        functools.partial(_history.block_history, scope=scope, label=label, owner=who))
    return {"scope": scope, "label": label, "history": list(rows)}


@app.delete("/memory/{scope}/{label}", dependencies=_GUARDED)
async def delete_memory(scope: str, label: str, request: Request) -> dict:
    await anyio.to_thread.run_sync(_require_own_memory_scope, scope, request)
    ok = await anyio.to_thread.run_sync(memory.delete_block, scope, label)
    if not ok:
        raise HTTPException(404, "memory block not found")
    return {"deleted": label}


# `GET /conversations/{cid}/ledger` was deleted on 2026-09-08 (A3.6), with the
# owner's explicit approval, because deleting a reachable route is not a gate
# exception this session may take on its own.
#
# MEASURED FIRST: `task_ledger` held 0 rows, and no code anywhere in the
# repository ever called `memory.create_ledger`. The route read
# `get_active_ledger` and could therefore only ever return `{}` — it did so for
# its whole life. `web/src` never called it either.
#
# The store half went with it: the `task_ledger` table, `create_ledger`,
# `get_active_ledger`, `get_ledger`, `update_step`, `set_status` and their
# helpers. A plan panel that wants a ledger should build one it actually writes.

# ── the turn trace: what the loop actually did, read back off disk ────────────
#
# ``turn_events`` has been WRITTEN since Wave 0 (``brain.py:4476, 4593, 4707``)
# and read by exactly one thing: ``/ops/turns``' per-tool millisecond breakdown,
# which sums the rows and throws the trajectory away. This route is the read.
#
# It is the third instrument this repository has bolted to the answer path, and
# CLAUDE.md records what happened to the first: ``usage_json`` was written on
# every turn into a column declared INTEGER and read by nothing, and then — once
# it WAS read — was found to be filled only by a startup migration, so the
# endpoint was blind to every turn since the last restart. A promise nobody can
# check is not a promise. Twice. This is the check for this one.

#: The most events one ``whole=true`` read returns, applied at a TURN boundary:
#: whole turns from the newest backwards until the budget is spent, never a half
#: turn. A trace cut mid-turn reads exactly like a turn that stopped there, which
#: is the same lie ``conversations._truncated_list`` refuses to tell about refs.
#:
#: 5,000 is the measured retention ceiling, not a guess. ``TURN_EVENTS_MAX_TURNS``
#: keeps 100 turns per conversation, and a real turn is ~52 events; seeded at that
#: shape on this machine (100 turns x 52 events = 5,200 rows, venv python, warm,
#: best of 5) the whole-conversation read measures **2,333,572 B / 54.36 ms**
#: against **23,384 B / 0.47 ms** for one turn — 100x the payload and 116x the
#: wall clock, on the event-loop thread if nobody moves it off. Which is why the
#: default below is one turn and this form has to be asked for.
#:
#: Through the whole ASGI stack on the same seed (``TestClient``, best of 5) the
#: two forms measure **21,365 B / 6.28 ms** and **2,036,982 B / 78.20 ms** — 95x
#: the payload but only 12x the clock, because ~5.8 ms of fixed per-request
#: overhead swamps the one-turn read. The payload ratio is the honest one to
#: quote at a browser; the 116x is what the event loop would have paid. That run
#: also exercised this bound: 96 of 100 turns returned (96 x 52 = 4,992 events;
#: a 97th would be 5,044) with ``truncated: true``.
TRACE_MAX_EVENTS = 5000


def _latest_turn_id(cid: str, owner: str) -> Optional[str]:
    """The most recently STARTED turn of this conversation, or ``None``.

    "Latest" is defined here exactly as ``turn_events_for`` orders its output —
    by ``MIN(t_start)`` per turn, never by ``turn_id``, which is a uuid and sorts
    lexicographically rather than chronologically. So the default this resolves
    is precisely the last turn a whole-conversation read would have ended with,
    and the two forms of this route cannot disagree about which turn is newest.

    **Why this SQL is here and not a second reader in ``conversations``.** It is
    not a reader of events — it returns one id, never a row — and no helper
    anywhere answers "which turn is latest": the only candidate,
    ``turn_events.message_id``, is NULL until ``bind_turn_events_to_message``
    runs at the END of a turn, so it cannot name a turn still in flight, which is
    the window this log exists for. ``/ops/turns`` already queries
    ``conversations._connect()`` directly at the same boundary.

    Owner-scoped even though the caller has already cleared
    ``_require_own_conversation``. Six routes once called a path helper with the
    owner argument omitted and a reviewer read a stranger's client name and
    address out of the result; a scope that is only correct while some caller
    upstream remembers to check is not a scope.

    ``EXPLAIN QUERY PLAN`` on this tree: ``SEARCH c USING INDEX
    sqlite_autoindex_conversations_1 (id=?)`` / ``SEARCH e USING INDEX
    idx_turn_events_conv (conversation_id=?)`` / ``USE TEMP B-TREE FOR ORDER
    BY`` — the group runs in index order and the temp b-tree sorts the turns, not
    the rows. Measured on the 5,200-row conversation above: **0.606 ms**.

    ``_lock`` is taken for this statement and released before the caller reads
    events: ``conversations._lock`` is a plain ``threading.Lock``, so holding it
    across ``turn_events_for``, which takes it again, would deadlock.
    """
    sql = ("SELECT e.turn_id AS turn_id FROM turn_events e "
           "JOIN conversations c ON c.id = e.conversation_id "
           "WHERE e.conversation_id = ? AND c.owner = ? "
           "GROUP BY e.turn_id ORDER BY MIN(e.t_start) DESC, MAX(e.rowid) DESC "
           "LIMIT 1")
    params = (str(cid), identity.normalise(owner))
    with conversations._lock:
        conn = conversations._connect()
        try:
            row = conn.execute(sql, params).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
            return None          # a database that never ran init_db has no events
    return None if row is None else row["turn_id"]


def _last_whole_turns(events: list, budget: int) -> tuple[list, int, int]:
    """``(events, turns_kept, turns_total)`` — the newest whole turns that fit.

    ``events`` arrives oldest-turn-first (``turn_events_for``'s order) and leaves
    in that same order, so a caller renders it without re-sorting.

    The newest turn is kept WHOLE even when it alone exceeds ``budget``: a turn
    is the unit this log is about, and returning 4,999 of its 6,000 events would
    describe a turn that never happened. ``turns_kept < turns_total`` is what the
    route reports as ``truncated``.
    """
    order: list = []
    counts: dict = {}
    for e in events:
        t = e.get("turn_id")
        if t not in counts:
            counts[t] = 0
            order.append(t)
        counts[t] += 1

    keep: set = set()
    total = 0
    for t in reversed(order):
        if keep and total + counts[t] > budget:
            break
        keep.add(t)
        total += counts[t]
        if total >= budget:
            break
    if len(keep) == len(order):
        return events, len(order), len(order)
    return ([e for e in events if e.get("turn_id") in keep], len(keep), len(order))


@app.get("/conversations/{cid}/trace", dependencies=_GUARDED)
async def conversation_trace(
    cid: str,
    request: Request,
    turn_id: str = Query(default=None,
                         description="Read this turn instead of the latest one."),
    whole: bool = Query(default=False,
                        description="Read every retained turn of the conversation "
                                    "instead of one. Bounded; ignored when "
                                    "turn_id is given."),
) -> dict:
    """One turn's boundaries — rounds, tool calls, results, compactions — off disk.

    **The default is ONE TURN**, the latest, for the measurement recorded on
    ``TRACE_MAX_EVENTS``: 116x the wall clock and 100x the payload separate the
    two forms, and this handler's database work runs in a worker thread precisely
    so neither number lands on the event loop. ``whole=true`` is the opt-in.

    Returns ``{"events": [...]}`` inside an envelope rather than a bare list, so
    that ``truncated`` — and a ``next`` cursor, when one is needed — have
    somewhere to live that does not break every existing client.

    Two belts, and the second is not redundant:

    * ``_require_own_conversation`` answers **404, never 403**, for a
      conversation that is not the caller's. "It is not yours" and "it does not
      exist" must be indistinguishable from outside, or the id space leaks.
    * ``owner=`` is passed into ``turn_events_for`` and ``_latest_turn_id``
      anyway. A future refactor that drops the check above then raises
      ``TypeError`` instead of serving a stranger's turns. Two belts exist so
      that dropping one is not a leak.

    No ``OwnerGate`` exemption is asked for or wanted: the gate is deny-by-default
    over everything but ``/health`` and ``/ready``, so this route is covered
    without anyone remembering to cover it.

    **A turn with no rows is 200 and an empty list, not a 404.** Retention
    (``prune_turn_events``) deletes old turns by design, and ``PLATFORM_TURN_EVENTS``
    off means none were ever written — an instrument being off, or having
    forgotten, is not an error. 404 on a named ``turn_id`` would also hand a
    prober a membership oracle for the turn-id space, which is the thing the
    404-not-403 rule above exists to deny.

    ``enabled`` distinguishes the two zeroes for a client that cares: no rows
    because the log is switched off, versus no rows because this conversation has
    none. That is the same distinction ``/ops/turns`` draws by omitting
    ``tool_ms`` rather than reporting ``{}``.
    """
    who = await anyio.to_thread.run_sync(_require_own_conversation, cid, request)

    envelope: dict = {"conversation_id": cid, "scope": "turn", "turn_id": turn_id,
                      "turns": 0, "truncated": False,
                      "enabled": bool(getattr(settings, "TURN_EVENTS", False)),
                      "events": []}
    if not envelope["enabled"]:
        return envelope

    # An explicitly named turn wins over `whole`, which is the more specific of
    # the two asks; `scope` in the response says which one was served, so the
    # precedence is reported rather than assumed.
    if turn_id is None and whole:
        envelope["scope"] = "conversation"
    elif turn_id is None:
        turn_id = await anyio.to_thread.run_sync(_latest_turn_id, cid, who)
        envelope["turn_id"] = turn_id
        if turn_id is None:
            return envelope          # this conversation has no turns yet

    events = await anyio.to_thread.run_sync(
        lambda: conversations.turn_events_for(cid, owner=who, turn_id=turn_id))

    if envelope["scope"] == "conversation":
        events, kept, total = _last_whole_turns(events, TRACE_MAX_EVENTS)
        envelope["turns"] = kept
        envelope["truncated"] = kept < total
    else:
        envelope["turns"] = 1 if events else 0
    envelope["events"] = events
    return envelope


# ── PHPP projects (the workbook a conversation is about) ───────────────────────
# Alvaro, 2026-08-24: "when they attach a PHPP workbook the system recognises it
# and a PROJECT appears… re-attaching a workbook that ALREADY has a project must
# NOT create a second one." The evidence that this was missing is in this
# machine's own ``data/uploads``: 26 copies of one workbook and 20 of another —
# 46 files describing two buildings, none of them connected to each other.
#
# These routes are ``/phpp-projects`` and not ``/projects`` because ``/projects``
# is already taken by the pre-rebuild studio's saved designs (``app/projects.py``,
# table ``projects``). Different concept, different table (``projects_phpp``),
# deliberately un-confusable path.
#
# Every route here is owner-scoped through ``identity.owner_of``. Somebody else's
# project is a 404, never a filtered row: "it is not yours" and "it does not
# exist" must look identical from outside, or the id space itself leaks.

#: The extensions a project can be built on — the ONLY format this platform
#: analyzes is .xlsx. A .xlsm (macro-enabled) or .xls (legacy) upload is accepted
#: as a reference attachment and flagged, but it gets no project: its cached
#: values may be macro-tainted and differ from a clean LibreOffice recalc, so the
#: exact numbers this platform quotes are only trustworthy for .xlsx. A note.txt,
#: a PDF or a photo of a façade is likewise a perfectly good upload and gets no
#: project — the sidebar lists buildings you can ask a question about, not
#: everything you ever attached.
_WORKBOOK_EXTS = (".xlsx",)


class PhppProjectRename(BaseModel):
    name: str = Field(min_length=1, max_length=phpp_projects.NAME_MAX)


class PhppProjectResolve(BaseModel):
    """Make (or find) the project these already-uploaded workbooks form.

    Two or three ``file_ids`` is a *set* project — one that reasons across them —
    and it is the only way to create one, because a single upload can only ever
    describe itself.
    """

    file_ids: List[str] = Field(min_length=1, max_length=8)
    name_hint: str = Field(default="", max_length=phpp_projects.NAME_MAX)


def _project_public(p: dict) -> dict:
    """The shape a client sees: identity, name, its workbooks, how many threads.

    The ``fingerprint`` and the per-file ``content_sha`` stay server-side. They
    are the dedup key, not information a UI has any use for, and a hash of a
    user's file is still a fact about that file.
    """
    return {
        "id": p["id"],
        "name": p["name"],
        "files": [{"file_id": f.get("file_id", ""), "filename": f.get("filename", "")}
                  for f in (p.get("files") or [])],
        "conversation_count": p.get("conversation_count", 0),
        "created_at": p.get("created_at"),
        "updated_at": p.get("updated_at"),
    }


def _original_name(path: str, file_id: str) -> str:
    """The name the user uploaded, recovered from ``{file_id}_{filename}`` on disk.

    Not ``split("_")``: PHPP workbooks are called things like
    ``034_PHPP_EN_V10.6_easyPH_New2.2.xlsx`` and splitting on the first underscore
    would name the project "PHPP_EN_V10.6_easyPH_New2.2".
    """
    name = Path(path).name
    prefix = f"{file_id}_"
    return name[len(prefix):] if name.startswith(prefix) else name


def _is_phpp_workbook(filename: str, preview: Optional[dict]) -> bool:
    """Whether this upload is a workbook a project can stand on.

    Two conditions, and both are needed. The extension alone is a claim the
    uploader makes; the preview is what actually happened when openpyxl opened
    the bytes (``_preview_xlsx`` returns ``type: "spreadsheet"`` with a
    ``warning`` and no ``sheets`` when it could not). A file that never opened
    has no graph to compile either, so a project over it would be a name with
    nothing behind it.
    """
    if Path(filename or "").suffix.lower() not in _WORKBOOK_EXTS:
        return False
    if not isinstance(preview, dict) or preview.get("type") != "spreadsheet":
        return False
    return bool(preview.get("sheets"))


def _register_upload_project(file_id: str, filename: str, path: str,
                             preview: Optional[dict], owner: str,
                             content_sha: str = "") -> dict:
    """Record the upload's content sha and resolve the project it belongs to.

    Returns ``{"project_id": str | None, "project_created": bool}`` — the two keys
    both upload routes add to their response.

    The sha comes from ``phpp_brain._content_key``, which is *the same function*
    the graph cache keys on. That is the whole reason dedup is possible rather
    than guessed: "have I seen this workbook before?" and "have I compiled this
    workbook before?" must not be able to disagree.

    Blocking (a sha256 over up to 10 MB plus SQLite), so callers run it in a
    worker thread. Nothing here may fail an upload: the file is already on disk
    and already owned, and losing a project is a lesser harm than losing the file.
    """
    if not _is_phpp_workbook(filename, preview):
        return {"project_id": None, "project_created": False}
    try:
        if content_sha:
            # Already computed from the bytes in memory at ingest.  Re-reading up
            # to 10 MB off disk to derive a value the caller is holding was the
            # second full read of every upload, for nothing.
            sha = content_sha
        else:
            from . import phpp_brain
            sha = phpp_brain._content_key(path)
    except Exception as exc:  # noqa: BLE001
        log.error("could not hash %s (%s: %s) — it is uploaded and owned, but it "
                  "gets no project and a re-upload will not be recognised",
                  filename, type(exc).__name__, exc)
        return {"project_id": None, "project_created": False}
    try:
        conversations.register_upload(file_id, owner, filename, content_sha=sha)
        res = phpp_projects.resolve(
            owner, [{"file_id": file_id, "content_sha": sha, "filename": filename}])
    except Exception as exc:  # noqa: BLE001
        log.error("could not resolve a project for %s (%s: %s) — the upload stands",
                  filename, type(exc).__name__, exc)
        return {"project_id": None, "project_created": False}
    return {"project_id": res["project"]["id"], "project_created": bool(res["created"])}


@app.get("/phpp-projects", dependencies=_GUARDED)
async def list_phpp_projects(limit: int = Query(default=100, ge=1, le=500),
                             owner: str = Depends(deps.current_owner)) -> list:
    """This caller's projects, most recently touched first. Only ever their own."""
    rows = await anyio.to_thread.run_sync(lambda: phpp_projects.list_for(owner, limit=limit))
    return [_project_public(p) for p in rows]


@app.get("/phpp-projects/{pid}", dependencies=_GUARDED)
async def get_phpp_project(pid: str, owner: str = Depends(deps.current_owner)) -> dict:
    """One project: its workbooks, and every conversation that is about them."""
    proj = await anyio.to_thread.run_sync(lambda: phpp_projects.get(pid, owner=owner))
    if not proj:
        raise deps.no_such_project()
    convs = await anyio.to_thread.run_sync(
        lambda: conversations.search_conversations(project_id=pid, owner=owner, limit=500))
    out = _project_public(proj)
    out["conversations"] = convs
    return out


@app.patch("/phpp-projects/{pid}", dependencies=_GUARDED)
async def rename_phpp_project(pid: str, req: PhppProjectRename,
                              owner: str = Depends(deps.current_owner)) -> dict:
    ok = await anyio.to_thread.run_sync(
        lambda: phpp_projects.rename(pid, req.name, owner=owner))
    if not ok:
        raise deps.no_such_project()
    return {"id": pid, "name": req.name.strip()[:phpp_projects.NAME_MAX]}


@app.delete("/phpp-projects/{pid}", dependencies=_GUARDED)
async def delete_phpp_project(pid: str, owner: str = Depends(deps.current_owner)) -> dict:
    """Delete a project. Its conversations are DETACHED, never deleted.

    The threads are the user's own work; the project is only what they were
    about. The count is taken *before* the delete because afterwards there is
    nothing left to count — ``phpp_projects.delete`` has already NULLed the
    column it would have been counted on.
    """
    attached = await anyio.to_thread.run_sync(
        lambda: conversations.search_conversations(project_id=pid, owner=owner, limit=500))
    ok = await anyio.to_thread.run_sync(lambda: phpp_projects.delete(pid, owner=owner))
    if not ok:
        raise deps.no_such_project()
    return {"deleted": pid, "detached_conversations": len(attached)}


@app.post("/phpp-projects/resolve", dependencies=_GUARDED)
async def resolve_phpp_project(req: PhppProjectResolve,
                               owner: str = Depends(deps.current_owner)) -> dict:
    """The project these workbooks form — found if it exists, created if it does not.

    Every id goes through ``_uploaded_path`` first, so a file this caller does not
    own can never be pulled into their project (the 2026-08-23 cross-tenant read,
    which would have become a cross-tenant *project* here).

    Only workbook extensions are accepted. The deeper "did openpyxl actually open
    it" verdict was made at upload time and is not re-derived here: it would mean
    a second full read of every file on every call, and the ids reaching this
    route are ones the caller has already uploaded and seen a preview of.
    """

    def _work() -> dict:
        entries: list[dict] = []
        seen: set[str] = set()
        for raw in req.file_ids:
            fid = str(raw or "").strip()
            if not fid or fid in seen:
                continue
            seen.add(fid)
            path = _uploaded_path(fid, owner)
            if not path:
                raise HTTPException(404, f"uploaded file {fid} is not available to you")
            if Path(path).suffix.lower() not in _WORKBOOK_EXTS:
                ext = Path(path).suffix.lower()
                if ext == ".xlsm":
                    raise HTTPException(
                        400, f"{Path(path).name} is a macro-enabled .xlsm — this "
                             f"platform analyzes .xlsx only. Save it as .xlsx and "
                             f"re-upload.")
                raise HTTPException(
                    400, f"{Path(path).name} is not a PHPP workbook — a project is "
                         f"a building, not an attachment")
            sha = conversations.upload_content_sha(fid) or ""
            if not sha:
                # An upload that predates the registry, or one whose hash never
                # landed. Hashing it now is what lets those 46 legacy files still
                # find each other instead of being permanently unrecognisable.
                from . import phpp_brain
                sha = phpp_brain._content_key(path)
                conversations.register_upload(fid, owner, _original_name(path, fid),
                                              content_sha=sha)
            entries.append({"file_id": fid, "content_sha": sha,
                            "filename": _original_name(path, fid)})
        if not entries:
            raise HTTPException(400, "file_ids must name at least one uploaded workbook")
        try:
            return phpp_projects.resolve(owner, entries, name_hint=req.name_hint)
        except ValueError as exc:      # no entry carried a sha — "no project", not a 500
            raise HTTPException(400, str(exc))

    res = await anyio.to_thread.run_sync(_work)
    return {"project": _project_public(res["project"]), "created": bool(res["created"])}


# ── ask (the rebuilt agent loop) ────────────────────────────────────────────────
class AskRequest(BaseModel):
    """One question, grounded on this caller's own workbooks.

    The client never sends a path and the model is never trusted to repeat one
    back: ids in, paths resolved server-side, tools read from disk.

    Three ways to say which workbooks, in strict precedence order:

    1. ``file_ids`` — an explicit set, for a project that spans two or three;
    2. ``file_id`` — the single-file form, kept exactly as it was so every
       existing client keeps working;
    3. nothing — the conversation's project supplies its files, which is the
       point of a project: you attach a workbook once, not once per thread.

    All three may also be absent with no project attached, and that is a
    supported first-class mode — the knowledge brain answers on its own.
    """

    message: str = Field(min_length=1)
    conversation_id: Optional[str] = None       # None → a new conversation is created
    file_id: Optional[str] = None               # the uploaded PHPP workbook
    file_ids: Optional[List[str]] = None        # an explicit set, highest precedence
    title: Optional[str] = None
    # Per-turn reasoning effort (Harness vocabulary off|low|high|max). None =
    # the server knob PLATFORM_COPILOT_REASONING_EFFORT. Validated in brain._extra_body.
    reasoning_effort: Optional[Literal["off", "low", "high", "max"]] = None
    # The state of the reader's "show me the change first" switch, as a LEVEL.
    #
    # A FIELD AND NOT A MESSAGE, deliberately. The mode has been reachable only by
    # typing `/plan`, which nothing on screen mentions — and the obvious fix, a
    # button that sends the literal text `/plan` the way the "Continue" chip sends
    # its sentence, was rejected by the operator for a reason worth keeping: a
    # control whose behaviour depends on the words it types is a control that
    # behaves differently in another language. This travels beside the message
    # instead of inside it.
    #
    # `None` means "the client said nothing", which is what every existing client
    # says and what a `/plan` user gets — the stored value stands. `False` is a
    # real instruction and is sent. The client omits the field until it has read
    # the server's value, so a turn racing the replay fetch cannot switch a
    # thread's mode off on its own.
    plan_mode: Optional[bool] = None
    web_mode: Optional[Literal["off", "search", "research"]] = None


def _effective_web_mode(message: str, requested: Optional[str]) -> str:
    """Enable search for explicit supplier/web requests when configured."""
    if requested in {"search", "research"}:
        return requested
    intent = brain.classify_turn_intent(message, {"web_mode": requested or "off"})
    if intent.get("web_requested") and web_search.configured_provider() is not None:
        return "search"
    return requested or "off"


def _uploaded_path(file_id: str | None, owner: str) -> Optional[str]:
    """Resolve an upload id to its path on disk, or ``None`` if it is not yours.

    ``owner`` is REQUIRED, and that is the whole point of the signature. It used
    to default to ``None`` meaning "do not scope", and on 2026-08-24 six routes
    were found calling it that way — ``/files/{id}/cell``, ``/files/{id}/briefing``,
    ``/files/{id}/energy-balance``, ``/files/graph-status``, ``/scan-errors``,
    ``/diff-workbooks``, four of which the UI itself is built on. A second
    authenticated owner read ``"CLIENT NAME: Jane Doe, 12 Privet Drive"`` out of
    another owner's workbook through the first of them. Every one of those call
    sites was a *forgotten argument*, not a decision — so the argument can no
    longer be forgotten. A caller that genuinely has no request says so by name:
    :func:`_uploaded_path_unscoped`.

    The id is validated as an id BEFORE it reaches the filesystem. It used to be
    interpolated straight into a glob, and the 2026-08-23 audit reproduced the
    consequence on 51 real uploads: ``file_id="*"`` returned somebody else's
    workbook, which the agent then read, recalculated and cited as the caller's
    own. A true number about the wrong building is the worst answer this platform
    can produce, so this is a hard refusal and not a warning.

    ``owner`` scopes the lookup. A file with no row in the upload registry
    predates it. On a laptop it is adopted by the caller rather than orphaned,
    because there was only ever one person there; once a header names people it
    is simply **not theirs** — see :func:`identity.may_adopt_unregistered_upload`
    for why a read must never assign ownership.

    Two ways an id resolves, in this order:

    1. the visible ``{file_id}_{filename}`` entry — a hard link to the blob for
       anything uploaded since 2026-08-24, an ordinary file for anything older,
       and indistinguishable either way;
    2. failing that, the registry's ``content_sha`` plus a blob that still holds
       those bytes, re-linked on the spot.  This is what makes the visible name
       *derived* state: it can be swept, or lost to a stray ``rm``, and the file
       comes back — the bytes and the row are what matter.

    Nothing in this function returns a bare blob path.  It must not: the name it
    hands out carries the file_id, and ``phpp_brain._resolve_file_id`` reads that
    prefix to key the compiled-graph store.  Give it a path without one and it
    falls through to the *content* hash instead — silently re-keying the 33
    existing ``phpp_imports`` rows and recompiling every workbook, at 88 s each,
    with nothing in the log to explain it.
    """
    if not identity.valid_upload_id(file_id) or not _UPLOAD_DIR.exists():
        return None
    adopt = False
    if owner is not None:
        registered = conversations.upload_owner(str(file_id))
        if registered is None:
            if not identity.may_adopt_unregistered_upload():
                return None
            adopt = True
        elif identity.normalise(registered) != identity.normalise(owner):
            return None
    match = next(iter(_UPLOAD_DIR.glob(f"{file_id}_*")), None)
    if match is not None:
        if adopt:
            # Adopt only what EXISTS, and record the name while we have it.
            # Registering before this check meant a GET for any well-formed id
            # minted a row for a file that was never there: measured 2026-08-25,
            # one `curl /files/{32 zeros}/briefing` left a row with an empty
            # filename and 0 bytes behind a correct 404. Any caller could grow
            # the registry without uploading anything, and it is a plausible
            # source of some of the 522 orphan rows already in it.
            conversations.register_upload(
                str(file_id), owner, Path(match).name.split("_", 1)[-1])
        return str(match)
    row = conversations.upload_row(str(file_id))
    if row and row.get("content_sha") and row.get("filename"):
        relinked = uploads_store.materialise(
            _UPLOAD_DIR, str(file_id), str(row["filename"]), str(row["content_sha"]))
        if relinked is not None:
            return str(relinked)
    return None


def _uploaded_path_unscoped(file_id: str | None) -> Optional[str]:
    """:func:`_uploaded_path` for a caller that genuinely has no request.

    A maintenance script, a migration, a background sweep — code that is not
    acting on anybody's behalf and therefore cannot be scoped to anybody. The id
    is still validated as an id, so ``file_id="*"`` still never reaches the
    filesystem; what is skipped is the ownership question, and skipping it has to
    be *spelled out*, in a name that shows up in a grep, rather than expressed by
    leaving an argument off.

    Nothing in the request path calls this. If a route ever does, that is the
    2026-08-24 cross-tenant read coming back, and the name is what makes it
    visible in review.
    """
    return _uploaded_path(file_id, None)      # type: ignore[arg-type]


def _project_of_files(owner: str, file_ids: list[str]) -> Optional[str]:
    """The existing project these workbooks form, or ``None``. Never creates one.

    Creation belongs to the upload path (one workbook) and to
    ``POST /phpp-projects/resolve`` (a set) — both places where the user did
    something that *means* "this is a building I am working on". Asking a
    question is not that: a question about a file must never silently mint a
    project, or the sidebar fills up with things nobody chose to make.

    The match is on ``phpp_projects.fingerprint_of``, i.e. the sha256 of the
    sorted content shas, so it is the same rule the UNIQUE index enforces rather
    than a second, drifting definition of "the same set of workbooks". Scanning
    this owner's projects to find it is a handful of SQLite reads next to a turn
    that costs tens of seconds; if that ever stops being true the fix is an index
    on ``(owner, fingerprint)`` — which already exists — plus a lookup in
    ``phpp_projects``, not a cache here.
    """
    shas = [conversations.upload_content_sha(f) or "" for f in file_ids]
    if not all(shas):
        return None          # an upload we never hashed cannot be recognised
    want = phpp_projects.fingerprint_of(shas)
    if not want:
        return None
    for p in phpp_projects.list_for(owner, limit=500):
        if p.get("fingerprint") == want:
            return p["id"]
    return None


def _grounding(file_ids: Optional[list[str]], file_id: Optional[str],
               cid: str, owner: str) -> dict:
    """Which workbooks this turn reads, in the contract's precedence order.

    explicit ``file_ids`` > explicit ``file_id`` > the files of the conversation's
    project. Returns ``{"files": [...], "project_id": str | None, "missing": [...]}``;
    ``missing`` names ids the caller asked for and does not own, which the route
    turns into a 404 rather than quietly answering about a different building.

    Blocking (filesystem + SQLite) — the caller runs it in a worker thread.
    """
    requested: list[str] = []
    for raw in (file_ids or []):
        fid = str(raw or "").strip()
        if fid and fid not in requested:
            requested.append(fid)
    if not requested and file_id:
        requested = [str(file_id)]

    if requested:
        files, missing = [], []
        for fid in requested:
            path = _uploaded_path(fid, owner)
            if path:
                files.append({"file_id": fid, "file_path": path,
                              "filename": _original_name(path, fid)})
            else:
                missing.append(fid)
        if missing:
            return {"files": [], "project_id": None, "missing": missing}
        pid = _project_of_files(owner, [f["file_id"] for f in files])
        if pid:
            # The thread joins the project the named workbook already belongs to,
            # so the NEXT question needs no file_id at all. Only when it has no
            # project yet: re-pointing an existing thread at another project on
            # the strength of one attachment would move work the user filed
            # somewhere, without saying so.
            conv = conversations.get(cid, owner=owner)
            if conv is not None and not conv.get("project_id"):
                phpp_projects.attach_conversation(cid, pid, owner=owner)
        return {"files": files, "project_id": pid, "missing": []}

    # No file named: the conversation's project IS the grounding. That is the
    # whole point of a project — attach the workbook once, not once per thread.
    proj = phpp_projects.project_of_conversation(cid)
    if not proj:
        return {"files": [], "project_id": None, "missing": []}
    files = []
    for f in proj.get("files") or []:
        path = _uploaded_path(f.get("file_id"), owner)
        if path:
            files.append({"file_id": f.get("file_id"), "file_path": path,
                          "filename": f.get("filename") or _original_name(path, f.get("file_id", ""))})
        else:
            # The row points at an upload that is gone from disk. Say so once —
            # the project is still real, this member of it just cannot be read.
            log.warning("project %s lists file %s, which is not on disk for %s",
                        proj["id"], f.get("file_id"), owner)
    return {"files": files, "project_id": proj["id"], "missing": []}


def _material_context(ground: dict, owner: str) -> dict:
    """Snapshot only authorized grounding bytes, never a cache key/stat fallback.

    Tools independently recheck these hashes before/after execution. This detects
    mutation; it does not claim a transactional filesystem snapshot.
    """
    workbooks = {}
    for entry in ground["files"]:
        try:
            workbooks[entry["file_id"]] = uploads_store.sha256_path(entry["file_path"])
        except (OSError, ValueError):
            log.warning("material grounding unavailable for an authorized workbook")
    return {"owner": owner, "project_id": ground["project_id"], "workbooks": workbooks}


@app.post("/ask/jobs", dependencies=_GUARDED)
async def ask_job(req: AskRequest, owner: str = Depends(deps.current_owner)) -> dict:
    """Start a copilot turn without holding the browser connection open.

    The route performs the cheap ownership/grounding checks, appends the user
    message exactly once, and returns a durable job id.  The worker then runs the
    same ``brain.stream_reply`` loop as ``POST /ask`` and persists the assistant
    message; clients use ``GET /jobs/{id}`` and ``GET /jobs/{id}/output`` to poll.
    """
    if settings.OWNER_REQUIRED and identity.is_anonymous(owner):
        raise HTTPException(401, "this request carries no authenticated identity")

    cid = req.conversation_id
    if cid and not await anyio.to_thread.run_sync(
            lambda: conversations.get(cid, owner=owner) is not None):
        cid = None
    if not cid:
        first = (req.title or req.message).strip()
        title = first if len(first) <= 60 else first[:59].rstrip() + "…"
        conv = await anyio.to_thread.run_sync(
            lambda: conversations.create(title or "New conversation", {}, owner=owner))
        cid = conv["id"]

    active = await anyio.to_thread.run_sync(
        lambda: conversations.list_jobs(
            owner, conversation_id=cid, status=conversations.JOB_ACTIVE_STATUSES,
            limit=50))
    if any(j.get("name") == jobs_runner.JOB_AGENT_TURN for j in active):
        raise HTTPException(409, "this conversation already has an asynchronous turn running")

    ground = await anyio.to_thread.run_sync(
        lambda: _grounding(req.file_ids, req.file_id, cid, owner))
    if ground["missing"]:
        raise HTTPException(
            404, f"uploaded file {ground['missing'][0]} is not available to you")

    await anyio.to_thread.run_sync(conversations.append, cid, "user", req.message)
    args = {
        "message": req.message,
        "conversation_id": cid,
        "file_id": req.file_id,
        "file_ids": req.file_ids,
        "reasoning_effort": req.reasoning_effort,
        "plan_mode": req.plan_mode,
        "web_mode": req.web_mode,
    }
    try:
        row = await anyio.to_thread.run_sync(
            lambda: async_turns.submit(args, owner))
    except async_turns.AsyncTurnInputError as exc:
        raise HTTPException(409, str(exc)) from None
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"conversation_id": cid, "job": _job_view(row, detail=True)}


@app.post("/ask", dependencies=_GUARDED)
async def ask(req: AskRequest, owner: str = Depends(deps.current_owner)) -> StreamingResponse:
    """Answer a question about the uploaded workbook, streaming NDJSON events.

    The event vocabulary is ``app/events.py`` — eight types, no more. Every number
    in the answer traces to a ref in the ``done`` event's ledger.

    Both the conversation and the workbook are scoped to the caller
    (``identity.owner_of``): a thread someone else owns is not resumed, it is
    replaced by a new one, and a workbook someone else uploaded is a 404 rather
    than a recalculation cited as the caller's own.

    Grounding is resolved by ``_grounding`` in the order ``file_ids`` >
    ``file_id`` > the conversation's project. A thread that belongs to a project
    therefore answers about its workbook with no file named at all — attach once,
    ask forever.
    """
    if settings.OWNER_REQUIRED and identity.is_anonymous(owner):
        raise HTTPException(401, "this request carries no authenticated identity")

    cid = req.conversation_id
    if cid and not await anyio.to_thread.run_sync(
            lambda: conversations.get(cid, owner=owner) is not None):
        cid = None
    if not cid:
        # A thread's name is the first thing it says, and it was being cut
        # badly. `[:60].strip()` cut FIRST and stripped AFTER, so leading
        # whitespace was paid for out of the 60-char budget (measured: a
        # 100-char question behind "  \n  " kept 54 characters, not 60); and the
        # knife landed mid-word on 66 of the 101 gold queries long enough to be
        # cut at all — 60.0% of all 110. Strip first, then cut on a word
        # boundary and mark the cut with an ellipsis. Total stays <= 60 chars.
        #
        # LEGIBILITY IS THE WHOLE GAIN, and that is the honest claim: over the
        # 110 gold queries all 110 prefixes are already distinct at 60 chars
        # AND at 24, so a prefix DISAMBIGUATES perfectly on its own. Caveat the
        # number has: the gold set is 110 deliberately diverse questions, an
        # upper bound — real threads about one workbook would collide far more,
        # and that is not measurable from here.
        #
        # TRAP, for whoever next proposes an LLM-generated title: a title pass
        # shaped like `_closing_pass` re-sends SYSTEM plus the full tool block
        # and costs 8,449 prompt tokens instead of 43 — 128x. If an LLM title
        # is ever built it must NOT ride that shape.
        first = (req.title or req.message).strip()
        if len(first) <= 60:
            title = first or "New conversation"
        else:
            head = first[:59]                     # 59 + the ellipsis = 60
            if not first[59].isspace():           # the knife is mid-word
                head = re.sub(r"\S+\Z", "", head)
            head = head.rstrip()
            # ...but never back off past half the budget: one 55-char word must
            # not leave a 3-char title. Measured: this never fires on the gold
            # set, where the earliest word boundary is at 42 chars. It is the
            # floor under a pathological message, not a behaviour change.
            title = (head if len(head) >= 30 else first[:59].rstrip()) + "…"
        conv = await anyio.to_thread.run_sync(
            lambda: conversations.create(title, {}, owner=owner))
        cid = conv["id"]
    await anyio.to_thread.run_sync(conversations.append, cid, "user", req.message)

    ground = await anyio.to_thread.run_sync(
        lambda: _grounding(req.file_ids, req.file_id, cid, owner))
    if ground["missing"]:
        raise HTTPException(
            404, f"uploaded file {ground['missing'][0]} is not available to you")

    # SCOPE LIMIT, deliberate: the agent loop grounds on ONE primary workbook per
    # turn (`ctx["file_path"]`) — every file tool below it opens that one. A
    # project with several workbooks passes the first as primary and lists them
    # all in `ctx["project_files"]` (primary first, so `ctx["file_id"]` says
    # which), so a tool that genuinely needs two sides — compare_files — can
    # reach the others. Full multi-graph reasoning inside a single turn is a
    # LATER unit and is NOT implemented here; nothing in this file should be read
    # as claiming it is.
    primary = ground["files"][0] if ground["files"] else None
    ctx = {"conversation_id": cid,
           # The caller, carried INTO the tool layer — the one line the owner
           # fence rests on. Until it existed the tool surface had no concept of
           # who was asking (`grep -c owner app/toolkit.py` → 1, and that hit is
           # an unrelated data-quality comment), while `toolkit._file_path`
           # documents "Explicit arg wins over session context" — so a
           # `file_path` the MODEL supplied outranked the owner-scoped path
           # `_grounding` had just resolved through `_uploaded_path(fid, owner)`
           # one line above. `fs_policy.checked_workbook_path` takes `owner` as a
           # REQUIRED keyword for the same reason `_uploaded_path` has since
           # 2026-08-25 — a caller that forgets it raises TypeError rather than
           # leaking — and this is where that argument comes from.
           "owner": owner,
           "file_id": primary["file_id"] if primary else None,
           "file_path": primary["file_path"] if primary else None,
           "project_id": ground["project_id"],
           "project_files": ground["files"],
           "reasoning_effort": req.reasoning_effort,
           "plan_mode": req.plan_mode,
           "web_mode": _effective_web_mode(req.message, req.web_mode)}
    ctx["material_context"] = await anyio.to_thread.run_sync(
        lambda: _material_context(ground, owner))

    # ── the turn's claim on the one session slot ──────────────────────────────
    # `phpp_brain._sessions` holds `PLATFORM_PHPP_MAX_SESSIONS` compiled workbooks and
    # evicts before it compiles, so in production there is exactly ONE slot and a
    # background compile of a different workbook silently costs this turn a
    # recompile — measured on this machine on the real workbook: 4.98 s against
    # 0.0079 s for the same call, on a tool the loop budgets 2.0 s for. Declaring
    # the workbook here is what lets `jobs_runner` refuse to start such a job.
    #
    # Computed off the event loop: it is a sha256 of the file's bytes (median
    # 7.70 ms on the 9.73 MB reference workbook, n=7) and this handler is async.
    # `None` when the turn has no workbook attached, which is a supported
    # first-class mode and holds nothing.
    turn_key = await anyio.to_thread.run_sync(
        lambda: jobs_runner.content_key(ctx["file_path"]))

    async def gen():
        _inflight_delta(1)
        # Taken here and released in the same `finally` that persists the turn,
        # so the lease can outlive neither the stream nor a client disconnect.
        # A turn NEVER waits for this — `turn_slot` is unconditional; it is the
        # background job that yields.
        # ACQUIRED INSIDE THE `try` THAT RELEASES IT. The nine lines that used to
        # sit between the two included `await …run_sync(conversations.messages)`,
        # so two reachable paths leaked the lease: the prologue raising (SQLite
        # "database is locked") and a client disconnecting inside that await.
        # Both were reproduced; both left `held = 1`.
        #
        # `SessionSlots.reset()` is tests-only, so a leaked key is held for the
        # LIFE OF THE WORKER — and production runs one worker at capacity 1. The
        # measured consequence at that capacity: every later workbook upload
        # blocked the lane's single worker for the full `JOB_SLOT_WAIT_S` (600 s)
        # and then failed, `Briefing.tsx` polling `ready:false` for ten minutes
        # while the graph never compiled. Before this wave `_warm_graph_bg` was a
        # daemon thread that always compiled, so it was a regression — and on the
        # client-disconnect path this very file says it cares about: "Persisted in
        # `finally` so a client that disconnects mid-stream still keeps the turn
        # it paid for."
        turn_hold = None
        request_id = uuid.uuid4().hex[:8]
        answer: list[str] = []
        thinking: list[str] = []
        tool_log: list[dict] = []
        usage: dict = {}
        ledger: list[dict] = []
        header: Optional[dict] = None
        publication: Optional[dict] = None
        answer_emitted = False
        try:
            turn_hold = jobs_runner.slots.turn_slot(turn_key)
            history = await anyio.to_thread.run_sync(conversations.messages, cid)
            async for event in brain.stream_reply(history, ctx, request_id=request_id):
                kind = event.get("type")
                if kind == "text":
                    answer.append(event.get("text", ""))
                    # The brain normally emits one final text. Hold it until its
                    # publication arrives so even a broken producer cannot send
                    # one answer live and persist a different validated record.
                    continue
                elif kind == "reasoning":
                    thinking.append(event.get("text", ""))
                elif kind == "tool_call":
                    tool_log.append({"name": event.get("name"), "args": event.get("args")})
                elif kind == "done":
                    usage = event.get("usage") or {}
                    # The refs this answer was allowed to cite. Until test 7 they
                    # went to the client and nowhere else, so a stored turn's
                    # citation_value_mismatches could never be audited against
                    # the refs it was counted over.
                    ledger = event.get("ledger") or []
                    # The system header the loop actually built for this turn.
                    # Read, never invented: a turn whose loop published none is
                    # stored with header_json NULL, because a reconstructed
                    # header would be a description of what the code does today
                    # rather than a record of what the model was shown then —
                    # and the whole point of storing it is to be able to tell
                    # those two apart afterwards.
                    hdr = event.get("header")
                    header = hdr if isinstance(hdr, dict) and hdr else None
                    publication = event.get("publication")
                    if publication is not None:
                        from .material_claims import finalize_answer, validate_stored_publication
                        if validate_stored_publication(
                                publication, "".join(answer), ledger) is None:
                            publication = finalize_answer(
                                "", [], {}, req.message, "en", control_kind="integrity_blocked")
                            answer[:] = [publication["rendered_text"]]
                            usage["answer_publication_blocked"] = True
                            usage["material_wire_integrity_failure"] = True
                            event = {**event, "publication": publication, "usage": usage}
                    if answer:
                        yield events.dumps(events.text("".join(answer)))
                        answer_emitted = True
                yield events.dumps(event)
        except Exception:  # noqa: BLE001 - every request failure needs a wire event
            log.exception("ask stream failed [request=%s conversation=%s]", request_id, cid)
            if answer and not answer_emitted:
                # Legacy/interrupted streams have no publication claim. Preserve
                # their partial output, which replay explicitly marks unverified.
                yield events.dumps(events.text("".join(answer)))
                answer_emitted = True
            yield events.dumps(events.error(
                "The conversation could not be completed.",
                guidance="Retry the question. If the problem persists, contact support.",
            ))
            yield events.dumps(events.done(ledger=ledger, lanes={}, usage=usage,
                                           header=header))
        finally:
            _inflight_delta(-1)
            # Released FIRST, before the persistence below: a job deferred by
            # this turn must not also wait out an INSERT it has nothing to do
            # with. `release()` is idempotent and holds nothing when the turn had
            # no workbook.
            # None when the acquire itself raised — releasing then would mask
            # the real error with an AttributeError inside a finally.
            if turn_hold is not None:
                turn_hold.release()
            # Persisted in `finally` so a client that disconnects mid-stream still
            # keeps the turn it paid for.
            text = (publication["rendered_text"] if publication is not None
                    else "".join(answer).strip())
            if text or tool_log or usage:
                # Fixed BEFORE the boundary check, because the check may add keys
                # to `usage` and `_persisted_assistant_text` branches on whether
                # `usage` is empty. A turn that recorded nothing must keep reading
                # as a turn that recorded nothing.
                persisted_text = _persisted_assistant_text(text, tool_log, usage)

                def _persist_turn() -> int:
                    # O2 — the citation invariant, on the value about to leave, in
                    # this thread and immediately before the INSERT so it sees the
                    # database as the INSERT will. It counts, it logs, it cannot
                    # raise and it cannot stop the write: `_check_citation_invariant`
                    # swallows its own failures and the append below is reached
                    # whatever it returns.
                    report = _check_citation_invariant(
                        cid, persisted_text, ledger,
                        **({"publication": publication} if publication is not None else {}))
                    if usage:
                        # Merged only into a usage dict that already exists, so no
                        # turn gains a `usage_json` it would not otherwise have had
                        # — this must record turns, never create them. The keys keep
                        # their `boundary_` prefix all the way to `/ops/turns`: they
                        # are a SECOND opinion on brain's own counters, and a reader
                        # has to be able to see the two disagree.
                        usage.update(report)
                    return conversations.append(
                        cid, "assistant", persisted_text,
                        tool_calls=tool_log or None,
                        reasoning="".join(thinking).strip(), tokens=usage or 0,
                        ledger=ledger or None, **_append_turn_kwargs(header, publication))

                mid = await anyio.to_thread.run_sync(_persist_turn)
                # The turn's events were written under `header["turn_id"]` while
                # the loop ran, when no assistant message existed yet — so their
                # `message_id` is NULL until here, and this is the ONLY place both
                # ids are in scope: the id comes from the INSERT one line above,
                # the turn id from the `done` event. Without this call the whole
                # event log stays unattached and `/ops/turns` can never report a
                # `tool_ms` for a real turn: an instrument that is written on
                # every turn and lights up on none, which is precisely the
                # `usage_json` failure CLAUDE.md records twice. It swallows and
                # logs its own exceptions and returns 0 — an instrument may not
                # break its subject, and the answer is already on the wire.
                turn_id = (header or {}).get("turn_id")
                if turn_id:
                    await anyio.to_thread.run_sync(
                        lambda: conversations.bind_turn_events_to_message(
                            cid, str(turn_id), mid))

    headers = {"X-Conversation-Id": cid,
               "Cache-Control": "no-cache",
               "X-Accel-Buffering": "no"}
    if ground["project_id"]:
        headers["X-Project-Id"] = ground["project_id"]
    return StreamingResponse(gen(), media_type="application/x-ndjson", headers=headers)


# ── conversation feedback ───────────────────────────────────────────────────────
class FeedbackRequest(BaseModel):
    value: Literal["up", "down"]


# ── MCP (Model Context Protocol) — SSE transport ─────────────────────────────
@app.get("/mcp/sse", dependencies=_GUARDED)
async def mcp_sse():
    """MCP SSE endpoint. A full SSE implementation would use Server-Sent Events for
    bidirectional JSON-RPC; for now this returns the server metadata and tool list
    as a discovery endpoint that MCP clients can poll.

    ``dependencies=_GUARDED`` was missing here while ``POST /mcp/message`` one
    line below carried it — the only route on the platform where "who may ask"
    and "how often" had come apart. ``OwnerGate`` still 401s an anonymous
    caller, so this was never a leak; it was an unthrottled, un-keyed
    enumeration of the whole tool and resource surface to any authenticated
    caller, on an endpoint whose own docstring says clients POLL it.
    """
    return {
        "jsonrpc": "2.0",
        "protocolVersion": mcp_server.PROTOCOL_VERSION,
        "serverInfo": {"name": mcp_server.SERVER_NAME, "version": mcp_server.SERVER_VERSION},
        "tools": mcp_server._mcp_tools(),
        "resources": mcp_server._mcp_resources(),
    }


@app.post("/mcp/message", dependencies=_GUARDED)
async def mcp_message(body: dict):
    """Single-turn MCP JSON-RPC message (for SSE/web clients without persistent stdio).

    ``_dispatch_mcp`` is SYNCHRONOUS and a ``tools/call`` reaches
    ``toolkit.dispatch`` and all 28 tools — a graph compile measured at 88 s in
    this repo, a LibreOffice recalc at ~56 s. Called straight from this ``async
    def`` it held the event loop for that whole time, and there is exactly ONE
    worker (Qdrant is single-writer). So a single MCP call could stall ``/ready``
    — polled by the container HEALTHCHECK every 30 s — and the ``/ask`` NDJSON
    heartbeat that ``BRAIN_TOOL_HEARTBEAT_S`` exists to protect, because the
    proxies in front of this service cut a connection that stops producing bytes
    for longer than their timeout.
    """
    method = body.get("method", "")
    params = body.get("params")
    rid = body.get("id")
    result = await anyio.to_thread.run_sync(mcp_server._dispatch_mcp, method, params)
    resp: dict = {"jsonrpc": "2.0", "id": rid}
    if isinstance(result, dict) and "error" in result:
        resp["error"] = result["error"]
    else:
        resp["result"] = result
    return resp


# ── silent-turn persistence (audit fix C) ───────────────────────────────────────

_SILENT_TURN_MARKER = (
    "_(This turn produced no visible answer — the work was cut short. "
    'Reply "continue" to resume it.)_'
)


def _persisted_assistant_text(text: str, tool_log: list, usage: dict) -> str:
    """What to persist as the assistant turn.

    The audit measured four "continue" messages in a row producing no assistant
    row at all (this route only persisted when text or tool_log), so the
    conversation read as if the platform had ignored the user. A turn that DID
    run — usage was recorded — but produced neither text nor tools is persisted
    with a minimal marker instead of vanishing; the marker also tells the model
    on the next turn that the previous one died silent.
    """
    if text or tool_log:
        return text
    if usage:
        return _SILENT_TURN_MARKER
    return ""


# ── O2: the citation/value invariant, reconstructed at the boundary ────────────
#
# The platform's whole claim is that a number is traceable to what it was read
# from. `brain._value_mismatches` and `brain._CitationScrub` already count the
# two ways that claim fails — but they count them on the SAME in-memory dict the
# turn built, at the moment the `done` event is emitted. CLAUDE.md records the
# result: 16 of 583 stored turns carry a citation/value mismatch, counted by the
# object under suspicion.
#
# So this is the same question asked at the boundary, on the value about to
# leave, from what is being PERSISTED:
#
#   * everything already written for this conversation comes from the database
#     (`conversations.conversation_refs` — the union of the assistant messages'
#     `ledger_json`, which is exactly the durable source `brain._merge_carry_from_db`
#     rebuilds a cold process's carry from), plus the durable carry blob;
#   * the ledger about to be written for THIS message is read back through the
#     same `json.dumps(..., default=str)` round trip `conversations.append`
#     performs, so a ref the serialiser mangles is seen mangled here rather than
#     discovered later.
#
# Why reconstruct rather than assert on what the loop handed us: this repository
# has already been caught once at exactly this layer — `usage_json` was filled
# only by a startup migration, so `/ops/turns` was blind to every turn since the
# last restart, and the instrument read healthy the whole time. An independent
# re-derivation is the only kind of check that can disagree with the thing it is
# checking.
#
# SHIPPING RULE, and it is not a matter of taste: this COUNTS. It does not raise,
# it does not alter the answer, and it cannot stop an append. The wave's gate
# requires a measured false-positive rate over a stored turn corpus before any
# commit turns it into a gate, and that flip is a separate PR. Every finding here
# is written to `usage_json` under a `boundary_` prefix — never merged into
# brain's own counters, because the entire point is that the two can disagree and
# a reader must be able to see which one said what.

#: A citation bracket as the ledger mints them: a lane letter and hex. Deliberately
#: NOT imported from `brain` — a check that shares its subject's parser inherits
#: its subject's blind spots, and this one exists to have different ones.
# Deliberately re-derived rather than imported -- "a check that shares its
# subject's parser inherits its subject's blind spots". It tracks `brain`'s BAND
# (8-15; the measurement is there) because a boundary check reading a WIDER
# window than the scrub would count `[m2]` as an unresolved citation and make the
# integrity figure disagree with the page the reader saw.
_BOUNDARY_CITE_RE = re.compile(r"\[([a-z][0-9a-f]{8,15})\]")

#: What `brain._CitationScrub` leaves behind where an id did not resolve against
#: the LIVE ledger. Counted separately from this check's own unresolved ids: they
#: are different failures — a `[?]` means the loop caught it, an unresolved id here
#: means the loop did not.
_BOUNDARY_SCRUB_MARKER = "[?]"

#: A figure and the citation it leans on, e.g. ``57.5 kWh/(m²a) [cd1f23a9a9d]``.
#:
#: Written from scratch, and four measured defects in the incumbent
#: `brain._FIGURE_THEN_CITE` are the reason it is not reused (probed on this
#: machine, 2026-08-28, against real ref ids):
#:
#:   "**50.00 1/h** [cd1f23a9a9d]"   -> incumbent captures '00 1' (= 1.0)
#:   "**0.6 1/h** [cd1f23a9a9d]"     -> incumbent captures '6 1'  (= 61.0)
#:   "−9.08 kWh/(m²a) [cd1f23a9a9d]" -> incumbent captures '9.08' (sign dropped)
#:   "n50 of 0.60 h⁻¹ [cd1f23a9a9d]" -> incumbent matches nothing at all
#:
#: The first two are the n50 case its own docstring names as the failure it was
#: built for: its number token admits whitespace (`[\d\s,]*`) while its unit gap
#: forbids digits, so a unit containing a digit — `1/h`, the airtightness unit —
#: is parsed as part of the number and the number as part of the unit. The third
#: matters because this platform prints deltas with U+2212 MINUS SIGN (CLAUDE.md's
#: own text writes "−9.08 kWh/(m²a)"), and a dropped sign turns a correct figure
#: into a mismatch.
#:
#: Here the number token contains NO whitespace and the gap admits anything that is
#: not whitespace or a bracket, bounded to one space on either side of a single
#: unit token. That bound is what keeps the pair adjacent: a number three clauses
#: away from a bracket is not the thing the ref is being offered for.
#: Written as escapes, never as the characters themselves: these are invisible or
#: near-invisible in a source file and a reviewer has to be able to see exactly
#: what a character class holds. U+2212 MINUS SIGN and U+2013 EN DASH are what
#: this platform prints where ASCII would use "-" (CLAUDE.md's own "−9.08");
#: U+202F NARROW NO-BREAK SPACE and U+00A0 NO-BREAK SPACE are what a thousands
#: separator becomes once it has been through a markdown renderer.
_BOUNDARY_MINUSES = "\u2212\u2013"          # MINUS SIGN, EN DASH
_BOUNDARY_SEPS = ",\u202f\u00a0"             # comma, NARROW NBSP, NBSP

_BOUNDARY_FIGURE_CITE = re.compile(
    # Not preceded by a digit or a separator (the token must be the WHOLE number)
    # and not preceded by a letter either. The letter half was measured on the 335
    # real citations of tests 5, 6 and 7: without it, "n50 -0.2
    # [ref]" attaches the "50" OF THE METRIC'S NAME, and so do "IV78 T&T",
    # "V5001C" and "09ud-Enersign". An identifier that ends in digits is not a
    # quantity, and this platform's vocabulary is full of them.
    rf"(?<![A-Za-z\d._/\-−–{_BOUNDARY_SEPS}])"
    rf"([-{_BOUNDARY_MINUSES}]?\d+(?:[{_BOUNDARY_SEPS}]\d{{3}})*(?:\.\d+)?)"
    # and not continued by one either. "0,6" (a decimal comma) fails BOTH sides and
    # is skipped rather than guessed at — see `_boundary_number`.
    r"(?!\d|[.,]\d)"
    # ...and it is not the numerator of a unit. Measured while building this: on
    # "the value is 0,6 1/h [ref]" the ambiguous decimal comma is correctly
    # skipped, and the scan then took the "1" of "1/h" as the figure — the
    # incumbent's own disease in a milder form. A digit followed immediately by
    # "/" is part of a unit (1/h, 1/a, m/s), never the quantity being cited.
    r"(?!/)"
    # The gap: at most one unit token, one space either side.
    #
    # No comma and no semicolon, because those END the clause the figure belonged
    # to — measured on the same transcripts, "overheating 1.50%, [c218e38dec2] n50
    # 0.6" was attaching 1.50 to the n50 ref. A unit never contains a comma; a list
    # of results always does.
    #
    # No quote or backtick either: every number those transcripts got wrong this
    # way was inside a quoted component NAME — `"09ud-Enersign" [ref]`,
    # `"...Kr 90%)" [ref]`, `"(Arbeitspunkt 172 m³/h)" [ref]`. A quantity the answer
    # is asserting is never inside the quotes of a catalogue name.
    r"([ ]?[^\[\]\s,;:\"`]{0,20}[ ]?)"
    r"\[([a-z][0-9a-f]+)\]"
)

#: One comma followed by exactly three digits. The regex above reads it as
#: grouping, and in English it is. In a Spanish or German answer it is a decimal
#: comma — "9,726 %" is 9.726 there (agent eval v2, C2-es/C2-de) — and a decimal
#: comma is what this check declines to read, so there it is skipped like "0,6".
_BOUNDARY_LONE_COMMA = re.compile(rf"[-{_BOUNDARY_MINUSES}]?\d+,\d{{3}}")

#: A gap that is itself a bare number: the figure is part of a sequence, not a
#: quantity with a unit. Measured on test 7: "certified since Jan 14 2022.
#: [rc21b52d734]" attached the day of the month to a certification record.
_BOUNDARY_BARE_NUMBER_GAP = re.compile(r"^[\d.]+$")

#: Tokens in the gap (or in the ref's own unit/label) that license comparing a
#: figure against the ref's value SCALED BY 100. The scale change has to be
#: licensed by something written down — the unit — rather than tried
#: unconditionally: PHPP stores an overheating frequency as a fraction (0.0027)
#: that reads naturally as "0.27 %", and that is a real conversion. Tried
#: unconditionally it is a hole instead: the incumbent's blanket ×100 is exactly
#: what lets its mis-parsed "0.6 1/h" -> 61.0 land within 2 % of 0.6×100 and pass
#: as correct.
#:
#: Matched on TOKEN boundaries, not as substrings. "pp" (percentage points, which
#: is how this platform reports an overheating delta) is two letters that occur
#: inside "appliances" and "supply" — and a licence granted by accident is a
#: licence to skip a real mismatch, because it widens what counts as agreement.
_BOUNDARY_PERCENTISH = re.compile(r"%|\bpercent|\bprozent|\bpp\b", re.IGNORECASE)

_BOUNDARY_UNITS = frozenset({
    "%", "pp", "m", "mm", "cm", "m2", "m3", "w", "w/k", "w/(mk)", "w/(m2k)",
    "w/m2", "k", "°c", "kwh/a", "kwh/(m2a)", "wh/(m2k)", "kg/m3",
    "persons", "m2k/w", "1/h", "h-1",
    # The units `brain._UNIT_ALIASES` gained on 2026-09-30, kept in step so a
    # citation the publication boundary compares is not logged as a defect here.
    # `tests/test_citation_swap.py` pins brain's canonical units as a subset.
    "kw", "kwh", "mwh", "m3/h", "kkh/a", "wh/m3",
})

#: How many offending pairs are reported in full. A cap on the DETAIL, never on
#: the count — the same rule `brain.MAX_MISMATCH_DETAILS` follows, and the same
#: number, spelled out here so a change to one does not silently move the other.
_BOUNDARY_MAX_DETAILS = 8


def _boundary_number(text: str) -> Optional[float]:
    """A figure as written in the answer, or None when it cannot be read honestly.

    Normalises the two dashes this platform actually prints (U+2212 MINUS SIGN and
    U+2013 EN DASH) to a real minus and strips thousands separators. A decimal
    comma is NOT guessed at: ``0,6`` is 0.6 in German and 0-then-6 in English, and
    the regex above declines to match it at all rather than pick one. Skipping a
    figure costs a check; guessing it wrong costs a false accusation.
    """
    if not text:
        return None
    cleaned = text
    for ch in _BOUNDARY_MINUSES:
        cleaned = cleaned.replace(ch, "-")
    for ch in _BOUNDARY_SEPS:
        cleaned = cleaned.replace(ch, "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _boundary_resolution(text: str) -> float:
    """The last place the figure was written to — the precision the ANSWER states.

    This is the half of the tolerance rule that comes from the text, and it is the
    only tolerance in this check: no percentage, no epsilon anybody chose. ``57.5``
    states tenths; ``50.00`` states hundredths; ``81`` states units.

    Trailing zeros before the decimal point are read as a coarser resolution,
    because that is what they mean when a person writes them: ``roughly 10,500
    kWh/a`` is a statement about hundreds, and demanding it match 10,533.9 to the
    unit would be the checker inventing a precision the writer never claimed. An
    all-zero figure is the exception — ``0`` states units, not tens.
    """
    cleaned = text.replace("-", "")
    for ch in _BOUNDARY_MINUSES + _BOUNDARY_SEPS:
        cleaned = cleaned.replace(ch, "")
    if "." in cleaned:
        return 10.0 ** -len(cleaned.split(".", 1)[1])
    digits = cleaned.strip()
    if not digits or set(digits) == {"0"}:
        return 1.0
    return 10.0 ** (len(digits) - len(digits.rstrip("0")))


# The agreement window lives in `numeric_text` since 2026-09-30, because a second
# boundary asks the same question of a figure — "could this be that value, written
# to this precision?" — about an answer quoting a withdrawn cached value
# (`unverified_workbook.quoted_values`). One window, two callers; the name is kept
# so this module reads exactly as it did.
_boundary_agrees = numeric_text.agrees_at_resolution


def _boundary_ref_value(ref: dict) -> Optional[float]:
    """The ref's own number, or None. A ref carrying no number is never blamed."""
    v = ref.get("value")
    if v is None or isinstance(v, bool):
        return None                      # True is not 1.0 for this purpose
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        # A ref value reaches the column as a string whenever the serialiser had
        # to fall back to `default=str`. The same refusal applies as for the
        # answer's own figures: a comma with no decimal point is ambiguous
        # ("0,6"), and this check does not get to guess on one side of a
        # comparison what it declines to guess on the other.
        s = v.strip()
        if "," in s and "." not in s:
            return None
        return _boundary_number(s)
    return None


def _boundary_percentish(gap: str, ref: dict) -> bool:
    """Does either side name a percentage? Then a ×100 relationship is licensed."""
    hay = f"{gap} {ref.get('unit') or ''} {ref.get('label') or ''}"
    return bool(_BOUNDARY_PERCENTISH.search(hay))


def _boundary_unit_key(gap: str) -> Optional[str]:
    """Return a known unit token from the bounded citation gap, if present."""
    token = (gap or "").strip().lower()
    token = token.strip("*_.;:").replace("²", "2").replace("³", "3")
    token = token.replace("⁻¹", "-1").replace("−", "-")
    token = token.replace("·", "").replace(" ", "")
    while token.endswith(")") and token.count(")") > token.count("("):
        token = token[:-1]
    # The SPELLINGS are brain's canonical table, not a second copy of it: "h-1" and
    # "1/h" are one unit at both boundaries or the persistence check logs a
    # correct citation as a `unit_mismatch` the publication check passed.
    token = brain._UNIT_ALIASES.get(token, token)
    return token if token in _BOUNDARY_UNITS else None


def _refs_in_carry(carry: Any) -> dict:
    """Refs held in the conversation's durable carry blob, by ref_id.

    Measured, and stated because the plan predates it: in this tree ``carry_json``
    holds ``{"pending", "dead_ends", "saved_at"}`` and NO refs — ``brain._persist_carry``
    writes exactly those three keys, and brain's own comment gives the reason
    ("that ledger IS the record, and writing it twice would only give two things to
    disagree"). The durable refs are the assistant messages' ``ledger_json``, which
    is what ``conversations.conversation_refs`` reads. So this returns ``{}`` today.
    It exists because the plan named ``carry_json`` as a source, and a reader that
    silently ignores a named source is how a source goes missing: if a later shape
    puts refs there they are counted, and until then this measures zero and says so.
    """
    if not isinstance(carry, dict):
        return {}
    refs = carry.get("refs")
    out: dict[str, dict] = {}
    if isinstance(refs, dict):
        for rid, ref in refs.items():
            if rid and isinstance(ref, dict):
                out[str(rid)] = ref
    elif isinstance(refs, list):
        for ref in refs:
            if isinstance(ref, dict) and ref.get("ref_id"):
                out[str(ref["ref_id"])] = ref
    return out


def _reconstruct_citable_set(cid: str, ledger: Optional[list]) -> dict:
    """What the answer is allowed to cite, re-derived from what is being STORED.

    Three sources, in the order a later one may overwrite an earlier:

      1. ``conversations.conversation_refs(cid)`` — every ref the conversation's
         already-persisted answers carried. This is a DATABASE read, not the live
         ``brain._CARRY``: a ref that exists only in process memory (one landed by
         a background call after its turn's ``done``, or one from a turn whose
         ``ledger_json`` was NULL) does not resolve here, and that is the point.
      2. the durable carry blob — see ``_refs_in_carry``; empty in this tree.
      3. this message's own ledger, put through the SAME serialisation
         ``conversations.append`` will apply to it (``json.dumps(..., default=str)``
         and back). Not a copy of the live list — the value that will be in the
         column.
    """
    citable: dict[str, dict] = {}
    for rid, ref in (conversations.conversation_refs(cid) or {}).items():
        if isinstance(ref, dict):
            citable[str(rid)] = ref
    for rid, ref in _refs_in_carry(conversations.get_carry(cid)).items():
        citable.setdefault(rid, ref)
    round_tripped = json.loads(json.dumps(list(ledger or []), ensure_ascii=False,
                                          default=str))
    for ref in round_tripped:
        if isinstance(ref, dict) and ref.get("ref_id"):
            citable[str(ref["ref_id"])] = ref
    return citable


def _computed_input_gaps(cited: list[str], citable: dict) -> list[dict]:
    """O2(c), delegated to the ONE implementation of it — `app/evidence.py`.

    THE DEFECT THIS REPLACES. `docs/ai-agent.md` §6 names
    `evidence.unresolved_computed_inputs` as the check for a `computed` ref whose
    inputs resolve to nothing, and `evidence.py`'s own module docstring says the
    live check and the durable check "share ``_input_faults`` deliberately — a
    live check and a durable check that disagree are worse than either alone,
    because the disagreement is invisible". Measured on this branch,
    2026-09-17: `unresolved_computed_inputs` had **no importer anywhere under
    `app/`**, and neither did `evidence.Ledger`. The check that actually ran at
    the persistence boundary was a private re-derivation here — a THIRD
    implementation of the rule, sitting behind documentation that pointed at a
    function nothing called. Two implementations of one invariant is exactly the
    split that docstring forbids, and this one had already diverged.

    What the re-derivation could not see, and now does: an input that RESOLVES
    but is an unconfirmed `document` ref. `evidence._input_faults` treats that as
    a fault of the same family — a derived number resting on an OCR guess a human
    has not agreed to looks exactly as traceable as one resting on a recalculated
    cell — and `computed_ref` cannot catch it, because by the time a caller holds
    bare ids the object-level guard is behind it.

    Scope is unchanged on purpose: only the refs the ANSWER cites are examined. A
    ref carried in the ledger and never cited makes no claim to the reader
    (`tests/test_invariants_citation.py`).

    The wire shape is unchanged too — `{"ref": …, "missing": [...]}`, with
    `unconfirmed` added only when it is non-empty, so no consumer sees a new key
    on a turn that has nothing new to report. The fault rows' `label` is dropped
    here rather than forwarded: a cell label is workbook content, this detail
    list is written into `log.critical`, and a log aggregator is not
    owner-scoped.
    """
    rows = [ref for ref in (citable.get(rid) for rid in cited)
            if isinstance(ref, dict) and ref.get("kind") == "computed"]
    gaps: list[dict] = []
    for fault in evidence.unresolved_computed_inputs(
            rows, also_resolvable=list(citable.values())):
        gap = {"ref": fault.get("ref_id"),
               "missing": list(fault.get("missing") or [])[:_BOUNDARY_MAX_DETAILS]}
        if fault.get("unconfirmed"):
            gap["unconfirmed"] = list(fault["unconfirmed"])[:_BOUNDARY_MAX_DETAILS]
        gaps.append(gap)
    return gaps


def _citation_invariant(answer: str, citable: dict) -> dict:
    """The three assertions of O2, counted. Pure — no I/O, no state, never raises.

    (a) every bracketed id in the answer resolves in ``citable``;
    (b) every figure adjacent to a resolved id is that ref's value written to the
        precision the figure itself states;
    (c) every ``computed`` ref the answer cites names inputs that resolve too,
        and rests on no unconfirmed reading — a derived number whose provenance
        is not published beside it is traceable only in principle. Delegated
        whole to ``evidence.unresolved_computed_inputs`` through
        ``_computed_input_gaps``; see there for why it is not re-derived here.

    None of this is a gate. A figure that cannot be parsed, a ref carrying no
    number, an ambiguous decimal comma: all skipped, never blamed. The count is
    only worth having if it is believable, and a metric that guesses is not.

    (c) IS NOT A GATE EITHER, AND THAT IS A DECISION RATHER THAN AN OMISSION.
    This function is called from ``gen()``'s ``finally``, after the client has
    consumed the whole stream: the answer is already on the reader's screen, so
    there is nothing left here to refuse. The only "enforcement" available at
    this point is refusing to STORE the turn — which deletes the evidence that
    the fault happened and loses the reader the answer they already have, the
    exact outcome this file measured once and wrote up above
    ``_check_citation_invariant`` ("the turn was lost by the instrument watching
    it"). Enforcement for this fault belongs where a ledger exists *before* the
    stream: ``evidence.computed_ref`` and ``evidence.Ledger.add`` both RAISE
    today, and wiring the live loop onto ``Ledger`` instead of a plain ``dict``
    is the change that makes them bite. Until then this counts, and
    ``tests/test_toolkit.py`` holds the tool layer to the rule at gate time.
    """
    text = str(answer or "")
    cited = list(dict.fromkeys(_BOUNDARY_CITE_RE.findall(text)))
    unresolved = [rid for rid in cited if rid not in citable]

    mismatches: list[dict] = []
    checked = 0
    decimal_comma = brain._detect_lang(text) in DECIMAL_COMMA_LANGS
    for figure_txt, gap, rid in _BOUNDARY_FIGURE_CITE.findall(text):
        ref = citable.get(rid)
        if not isinstance(ref, dict):
            continue                     # unresolved: counted above, not twice
        if _BOUNDARY_BARE_NUMBER_GAP.match(gap.strip()):
            continue                     # "Jan 14 2022. [ref]" — a sequence, not a quantity
        if decimal_comma and _BOUNDARY_LONE_COMMA.fullmatch(figure_txt):
            continue                     # "9,726 %" in es/de — a decimal comma, never read
        true = _boundary_ref_value(ref)
        stated = _boundary_number(figure_txt)
        if true is None or stated is None:
            continue
        checked += 1
        resolution = _boundary_resolution(figure_txt)
        raw_unit = gap.strip().strip("*_.;:)")
        # A direction word is no more a unit than "limit" is (`brain._not_a_unit`).
        if raw_unit.lower() in {"limit", "baseline"} or number_proof.is_direction_word(raw_unit):
            raw_unit = ""
        if raw_unit and _boundary_unit_key(gap) is None:
            mismatches.append({"figure": stated, "ref": rid, "value": true,
                               "resolution": resolution,
                               "label": str(ref.get("label") or ""),
                               "reason": "unit_unknown",
                               "unit": ref.get("unit"),
                               "stated_unit": raw_unit})
            continue
        stated_unit = _boundary_unit_key(gap) if raw_unit else None
        ref_unit = _boundary_unit_key(str(ref.get("unit") or ""))
        if stated_unit and ref_unit and stated_unit != ref_unit:
            mismatches.append({"figure": stated, "ref": rid, "value": true,
                               "resolution": resolution,
                               "label": str(ref.get("label") or ""),
                               "reason": "unit_mismatch",
                               "unit": ref.get("unit"),
                               "stated_unit": raw_unit})
            continue
        candidates = [true]
        if _boundary_percentish(gap, ref) and (not ref_unit or ref_unit == "%"):
            candidates += [true * 100.0, true / 100.0]
        if not any(_boundary_agrees(stated, resolution, c) for c in candidates):
            mismatches.append({"figure": stated, "ref": rid, "value": true,
                               "resolution": resolution,
                               "label": str(ref.get("label") or "")})

    gaps = _computed_input_gaps(cited, citable)

    return {
        "boundary_citable_refs": len(citable),
        "boundary_figures_checked": checked,
        "boundary_scrubbed_markers": text.count(_BOUNDARY_SCRUB_MARKER),
        "boundary_unresolved_citations": len(unresolved),
        "boundary_unresolved_citation_ids": unresolved[:_BOUNDARY_MAX_DETAILS],
        "boundary_value_mismatches": len(mismatches),
        "boundary_value_mismatch_details": mismatches[:_BOUNDARY_MAX_DETAILS],
        "boundary_computed_input_gaps": len(gaps),
        "boundary_computed_input_gap_details": gaps[:_BOUNDARY_MAX_DETAILS],
    }


#: Bumped whenever the boundary check itself fails. An instrument that breaks must
#: say so out loud rather than read healthy: without this counter, a zero would
#: mean both "checked and clean" and "never ran".
_boundary_check_errors = 0


def _check_citation_invariant(cid: str, answer: str,
                              ledger: Optional[list], *, publication: Optional[dict] = None) -> dict:
    """Run O2 against the value about to be persisted. NEVER raises, NEVER blocks.

    Called immediately before ``conversations.append`` writes the assistant
    message and in the same worker thread, so the reconstruction sees the database
    exactly as the INSERT is about to find it.

    Findings go out as ``log.critical`` and come back as ``boundary_*`` keys for
    ``usage_json``. The log line carries ids and numbers ONLY — no answer text, no
    ref labels. That is not fussiness: a cell label is workbook content, and this
    repository has read ``"CLIENT NAME: Jane Doe, 12 Privet Drive"`` out of a real
    file. ``/ops/turns`` is owner-scoped and may carry the label; a log aggregator
    is not, and may not.

    On any internal failure it returns ``{"boundary_check": "error"}``, bumps
    ``_boundary_check_errors`` and the append proceeds untouched. An instrument may
    not break its subject — the same ruling ``conversations.append`` applies to its
    own telemetry one level down ("a turn is worth more than its telemetry").
    """
    global _boundary_check_errors
    # THE WHOLE BODY IS INSIDE THE TRY, and that is the correction rather than the
    # style. It first wrapped only the two calls above the report, and review
    # MEASURED what that cost: patching `_citation_invariant` to return a dict one
    # key short raised `KeyError` out of the tail below, `/ask` propagated it, and
    # the assistant message was never persisted — `messages in db: ['user']`. The
    # turn was lost by the instrument watching it.
    #
    # Not reachable from user input today: `_citation_invariant` returns a nine-key
    # dict literal and every mismatch detail carries all five fields. That is
    # exactly why it had to be fixed now — the guarantee rested on one function's
    # implementation staying in step with a dozen unguarded subscripts, and the test
    # written to protect it patched `_reconstruct_citable_set`, which is INSIDE the
    # old try. It passed while the guarantee was half true.
    #
    # A `grep raise` returning nothing cannot see an implicit KeyError. An
    # instrument may not break its subject, and the guard has to be what makes that
    # so — not the good behaviour of the thing being guarded.
    try:
        citable = _reconstruct_citable_set(cid, ledger)
        report = _citation_invariant(answer, citable)
        if publication is not None and publication.get("claims"):
            from .material_claims import validate_stored_publication
            if validate_stored_publication(publication, answer, ledger or []) is None:
                raise ValueError("material publication disagrees with stored evidence")
            # A derived result cites its inputs, not an identical-valued source.
            # Preserve the old heuristic as diagnostics; recomputing the typed
            # contract (including arithmetic) is the applicable value check here.
            report["boundary_legacy_value_mismatches"] = report["boundary_value_mismatches"]
            report["boundary_legacy_value_mismatch_details"] = report["boundary_value_mismatch_details"]
            report["boundary_value_mismatches"] = 0
            report["boundary_value_mismatch_details"] = []
            report["boundary_figures_checked"] = sum("value" in c for c in publication["claims"])
            report["boundary_value_checker"] = "material_contract_v1"

        report["boundary_check"] = "ok"
        bad = (report["boundary_unresolved_citations"]
               + report["boundary_value_mismatches"]
               + report["boundary_computed_input_gaps"])
        if bad:
        # CRITICAL, and the level is the argument: each of these means an answer on
        # its way to a user carries a number whose stated provenance does not hold
        # up against the record being written beside it. Counting only, this
        # release — see the shipping rule at the top of this section.
            log.critical(
                "CITATION INVARIANT (counting only, not enforced) conversation=%s "
                "citable=%d unresolved=%d %s value_mismatches=%d %s computed_gaps=%d %s "
                "scrub_markers=%d",
                cid, report["boundary_citable_refs"],
                report["boundary_unresolved_citations"],
                report["boundary_unresolved_citation_ids"],
                report["boundary_value_mismatches"],
                # `.get`, not `[...]`: a detail one field short must not turn a
                # counting-only observation into a lost turn, and the try above is
                # the floor rather than the only defence.
                [{k: d.get(k) for k in ("figure", "ref", "value", "resolution")}
                 for d in report["boundary_value_mismatch_details"]],
                report["boundary_computed_input_gaps"],
                report["boundary_computed_input_gap_details"],
                report["boundary_scrubbed_markers"])
    except Exception as exc:  # noqa: BLE001 — see the docstring: never break the append
        _boundary_check_errors += 1
        log.exception("citation boundary check failed for conversation %s (%s) — "
                      "the turn is stored regardless", cid, exc)
        return {"boundary_check": "error"}
    return report


def _append_turn_kwargs(header: Optional[dict], publication: Optional[dict] = None) -> dict:
    """The optional keyword arguments ``conversations.append`` will accept.

    ``header`` is the turn's system-header record — what the loop actually put in
    front of the model — and it is written at APPEND time, beside ``usage_json``
    and ``ledger_json``, never by a startup migration. That is not a preference:
    ``usage_json`` was filled only by the migration in ``init_db`` and
    ``GET /ops/turns`` was consequently blind to every turn written since the last
    restart (test 7 — three of four turns invisible until they were recovered from
    the legacy ``tokens`` column). The same mistake made twice is a design rule.

    Why the signature is probed rather than the argument simply passed. This call
    happens inside ``gen()``'s ``finally``, AFTER the client has consumed the
    whole stream: a ``TypeError`` there loses the entire turn — content, ledger,
    usage — with the user already looking at an answer that will not be in their
    history and nothing on screen to say so. ``conversations.append`` applies
    exactly this ruling one level down for a COLUMN its database may not have
    ("a turn is worth more than its telemetry"); this is the same ruling one
    level up, for a PARAMETER a ``conversations.py`` from before this wave does
    not have — a restored file, a reverted module, a half-applied merge.

    It is a guard, not a workaround: in this tree ``append`` DOES take ``header``
    and ``_APPEND_ACCEPTS_HEADER`` is True, which ``tests/test_wave0_ops.py``
    asserts outright so the guard can never quietly become the reason header
    telemetry stopped being written.
    """
    kwargs = {"header": header} if (header is not None and _APPEND_ACCEPTS_HEADER) else {}
    if publication is not None and _APPEND_ACCEPTS_PUBLICATION:
        kwargs["publication"] = publication
    return kwargs


#: Probed once, at import: does this tree's ``conversations.append`` take
#: ``header``? See ``_append_turn_kwargs`` for why the answer is not assumed.
_APPEND_ACCEPTS_HEADER = "header" in inspect.signature(conversations.append).parameters
_APPEND_ACCEPTS_PUBLICATION = "publication" in inspect.signature(conversations.append).parameters


# ── file upload ─────────────────────────────────────────────────────────────────
#: Turns currently streaming. The platform is ONE process by construction (the
#: on-disk Qdrant store is single-writer), so this is the single most useful
#: number for "is the box saturated": each in-flight turn holds a slice of the
#: thread pool, may hold a 1.65 GB compiled session and may be driving
#: LibreOffice. It also lets a test — or an operator before a deploy — wait for
#: the box to be quiet, which nothing could do before: a turn abandoned by its
#: client deliberately keeps running (the honest-cut contract), so "no clients
#: connected" never meant "no work in progress".
_inflight_turns = 0
_inflight_lock = threading.Lock()


def _inflight_delta(n: int) -> int:
    global _inflight_turns
    with _inflight_lock:
        _inflight_turns += n
        return _inflight_turns


_UPLOAD_DIR = Path(__file__).resolve().parent.parent / "data" / "uploads"
#: Uploads are content-addressed as of 2026-08-24 — see ``app/uploads_store.py``.
#: The visible ``{file_id}_{filename}`` path in this directory is unchanged and
#: is still what every route and every tool resolves to; it is now a HARD LINK
#: to ``uploads/blobs/{sha256}``, so N uploads of one workbook cost one copy of
#: the bytes.  Measured before the change: 89 files, 541.3 MiB, 24 distinct
#: sha256 — 34 copies of one 9.63 MiB PHPP file and 20 of another.


def _housekeeping_scheduler() -> "threading.Thread | None":
    """Run `_drain_blob_gc` and `prune_jobs` on the housekeeping lane, forever.

    THE SWEEPS WERE STARTUP-ONLY, AND THE LANE THEY BELONG ON HAD NO WORK.

    `_drain_blob_gc` ran once in the lifespan and never again, so a worker that
    stays up — which is the whole point of a worker — never collected another
    expired spill, orphaned blob or crashed upload staging. Frequent deploys hid
    it: every deploy was also the garbage collection. `jobs_runner`'s
    `LANE_HOUSEKEEPING` existed for exactly this and had no submitter at all;
    `grep -rn housekeeping app/*.py` outside the runner found one word in a
    docstring.

    Both halves fixed at once, because they are the same hole. The work goes
    through `jobs_runner.submit`, not a bare thread, and that buys three things
    a thread does not: it is SERIALISED against other housekeeping, it is
    VISIBLE as a row in `GET /jobs` with a status and a duration, and it cannot
    run beside a workbook compile competing for the same disk — the lane is
    ungated, so it never waits on the session slot either.

    Skipped under pytest for the reason `backup.start_scheduler` is: a TestClient
    must not start a thread that outlives the test and writes into the next one's
    database.
    """
    if os.environ.get("PYTEST_CURRENT_TEST") or             os.environ.get("PLATFORM_HOUSEKEEPING_AUTO", "1") in ("0", "false", "no"):
        return None

    def _sweep() -> dict:
        _drain_blob_gc()
        pruned = conversations.prune_jobs()
        # `data/phpp_graphs/` had no bound of any kind: artifacts are removed
        # only by `phpp_graph_store.delete`, reached only from DELETE
        # /files/{id}, which has no caller in web/src. Every distinct workbook
        # anybody ever uploaded is still on the disk the database and the
        # backups share.
        graphs = phpp_graph_store.sweep_artifacts()
        # SQLite asks for `PRAGMA optimize` "periodically, perhaps once per day"
        # on a long-lived connection, and every store here holds one for the life
        # of the process. This sweep is the only recurring off-request boundary
        # the service has, so it is where a periodic maintenance call belongs —
        # `optimize` may run ANALYZE, and ANALYZE on a request path is a latency
        # spike nobody asked for. `sqlite_store.optimize` declines inside a
        # transaction rather than joining one.
        optimized = sqlite_store.optimize(conversations._connect())
        return {"jobs_pruned": pruned,
                "graph_orphans": graphs.get("orphans", 0),
                "graph_over_cap": graphs.get("lru", 0),
                "graph_bytes_freed": graphs.get("bytes", 0),
                "sqlite_optimized": optimized}

    def _loop() -> None:
        # Offset from the backup scheduler's own 60 s so two daemon threads do
        # not start work in the same second on a one-worker box.
        time.sleep(_HOUSEKEEPING_FIRST_DELAY_S)
        while True:
            try:
                jobs_runner.submit(
                    "housekeeping", _sweep, owner="",
                    lane=jobs_runner.LANE_HOUSEKEEPING)
            except Exception:  # noqa: BLE001 — a sweep is opportunistic
                log.exception("could not schedule housekeeping")
            time.sleep(max(_HOUSEKEEPING_INTERVAL_H, 0.01) * 3600)

    t = threading.Thread(target=_loop, name="platform-housekeeping", daemon=True)
    t.start()
    return t


#: First sweep this long after boot, then every `_HOUSEKEEPING_INTERVAL_H`.
#: 300 s rather than 60: the startup sweep in the lifespan has just run, so the
#: first scheduled one is not urgent, and a cold process has a graph to compile.
_HOUSEKEEPING_FIRST_DELAY_S = 300.0
_HOUSEKEEPING_INTERVAL_H = 6.0


def _drain_blob_gc() -> None:
    """Housekeeping for the bytes no request will ever come back for.

    Three collectors, three disjoint trees, each in its own ``try`` so that one
    failing store cannot silence another:

    1. **Expired tool-result spills** (``data/spills``).  ``spill.sweep`` is
       age-based; the TTL and, more importantly, the fact that the write RATE is
       unmeasured are documented at length in ``app/spill.py``.
    2. **Orphaned blobs** (``data/uploads/blobs``).  ``delete_upload`` commits the
       row removal and queues the sha, then unlinks.  A process that dies in
       between leaks a blob — the safe direction, and this is what makes the leak
       recoverable rather than permanent.  Every sha is re-checked against the
       refcount by ``gc_claim`` before anything is removed, so a blob that was
       re-uploaded in the meantime survives.
    3. **Crashed upload staging** (``data/uploads/.incoming``).

    The spill sweep runs FIRST, and that ordering is load-bearing rather than
    aesthetic: the ``gc_pending()`` failure below ``return``s out of this
    function, so anything placed after it is silently skipped whenever the
    conversation store cannot be opened.  ``sweep_incoming`` already sits behind
    that early return and inherits the problem; it is left as it is here because
    changing when the upload staging is reaped is not this unit's decision to
    make, and it is reported instead.
    """
    try:
        report = spill.sweep()
        if report.get("removed"):
            log.info("swept %d expired tool-result spill(s), %d bytes, from %s",
                     report["removed"], report.get("bytes", 0), report.get("root"))
    except Exception:  # noqa: BLE001 — never block startup
        pass
    try:
        pending = conversations.gc_pending()
    except Exception:  # noqa: BLE001 — never block startup
        return
    for sha in pending:
        try:
            if conversations.gc_claim(sha):
                _forget_blob(sha)
                log.info("swept orphaned blob %s left by an earlier process", sha[:12])
        except Exception:  # noqa: BLE001
            continue
    try:
        uploads_store.sweep_incoming(_UPLOAD_DIR)
    except Exception:  # noqa: BLE001
        pass


def _forget_blob(sha: str) -> None:
    """Unlink a blob whose reference count ``gc_claim`` has just proved is zero.

    The compiled graph artifacts under ``data/phpp_graphs/{sha}.json.gz`` are
    deliberately NOT removed here.  ``phpp_graph_store.delete`` already keeps a
    refcount over them, path-based and its own, and a second rule over the same
    files is how you end up with a live ``phpp_imports`` row pointing at nothing.
    A stale graph is derived state that costs ~88 s to rebuild; a graph deleted
    out from under a row that still cites it is a read that fails forever.

    So: one owner per artifact class.  The bytes are ours, the graph is theirs.
    """
    uploads_store.forget(_UPLOAD_DIR, sha)


def _warm_graph_bg(dest: Path) -> None:
    """Best-effort background compile of the PHPP formula-dependency graph for ``dest``.

    The graph compile is far too slow to run lazily on the agent's first
    ``query_phpp_graph`` — that stalls the turn. Doing it in the background lets
    the upload return immediately while the graph warms, so the agent's first
    query is a cache hit.

    **ADOPTED by ``app/jobs_runner.py``.** This was a bare
    ``threading.Thread(daemon=True)`` whose exception was discarded under
    ``except Exception: pass``, tracked by nothing, fired from both upload paths
    — and polled by the client for ten minutes (``Briefing.tsx``,
    ``MAX_POLLS = 200``, plus a second copy of the loop in ``page.tsx``) through
    an endpoint that could only ever answer ``ready: false``. Two things were
    wrong with that and only one of them was visibility:

    * It **evicted the live turn's session.** ``phpp_brain.get_session`` evicts
      before it compiles and production runs one slot, so a warm of a SECOND
      workbook cost whatever turn was running a silent recompile — measured on
      this machine on the real workbook: **4.98 s against 0.0079 s**, a 630x
      penalty on a call the loop prices at 2.0 s. The runner's serialisation rule
      is what closes that; it is not a status column.
    * A failure left no trace at all, so "compiling", "never started", "crashed
      here" and "crashed in a process that is gone" were one answer.

    The signature is unchanged, and deliberately: ``conftest._isolate_state``
    patches this name with a one-positional-argument lambda for **every test in
    the suite**, and four tests in ``test_chunked_upload.py`` bind it the same
    way. The owner is therefore read from the upload registry rather than passed
    in. Failures are still swallowed — a warm is opportunistic, and
    ``test_chunked_upload_warm_failure_does_not_fail_upload`` pins that.
    """
    jobs_runner.submit_graph_compile(dest)


def _mime_types_compatible(ext_mime: str, content_mime: str) -> bool:
    """Return True when *ext_mime* and *content_mime* plausibly refer to the
    same file type.  Handles known aliases and grouped families:

    * ``text/csv`` and ``text/plain`` are treated as compatible because CSV
      is plain-text and detection may not distinguish them.
    * ``application/vnd.ms-excel`` (OLE2 .xls) and
      ``application/vnd.openxmlformats-officedocument.spreadsheetml.sheet``
      (.xlsx) are NOT compatible — different formats.
    * ``application/vnd.ms-excel.sheet.macroEnabled.12`` (.xlsm) and
      ``application/vnd.openxmlformats-officedocument.spreadsheetml.sheet``
      (.xlsx detection) ARE compatible — both are ZIP-based OOXML spreadsheets.
    """
    if ext_mime == content_mime:
        return True

    # CSV is plain text; detection may return text/plain for simple CSV
    text_family = {"text/csv", "text/plain"}
    if ext_mime in text_family and content_mime in text_family:
        return True

    # Both image subtypes
    if ext_mime.startswith("image/") and content_mime.startswith("image/"):
        return ext_mime == content_mime  # must be exact match (png != jpeg)

    # .xlsm is ZIP-based OOXML like .xlsx — content detection cannot distinguish them
    ooxml_spreadsheet = {
        "application/vnd.ms-excel.sheet.macroEnabled.12",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
    if ext_mime in ooxml_spreadsheet and content_mime in ooxml_spreadsheet:
        return True

    # PDF is unambiguous
    # Office Open XML subtypes (DOCX) — content detection may return generic zip
    office_ooxml = {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if ext_mime in office_ooxml and content_mime in ("application/zip",):
        return True

    # Office formats must match exactly
    return False


@app.post("/files/upload", dependencies=_GUARDED)
async def upload_file(file: UploadFile = File(...),
                      owner: str = Depends(deps.current_owner)):
    """Upload a file for copilot analysis. Returns file_id + preview.

    Constraints: max 10 MB, supported types: PDF, XLSX, XLS, XLSM, IFC, PNG, JPG,
    CSV, TXT, DOCX.  Files are stored temporarily on disk under data/uploads/.

    Security: .xlsm/.xls files are scanned for macros (never executed).
    PII (emails, phones, addresses, credit cards) is automatically redacted
    from extracted text before it enters the LLM context.
    """
    if not file.filename:
        raise HTTPException(400, "filename is required")

    # ── the filename is a NAME, not a path ──
    # Never validated until 2026-08-24, when a filename of
    # "../../../../../../../../../../tmp/platform_pwned_dir/PWNED.xlsx" returned 200
    # and created the directory tree — an arbitrary-path write reachable from any
    # page the operator visits, because multipart/form-data is CORS-simple and
    # takes no preflight. Refused, not sanitised: the registry name and the disk
    # name must never be able to diverge (see uploads_store.is_safe_filename).
    if not uploads_store.is_safe_filename(file.filename):
        raise HTTPException(400, "filename must be a filename, not a path")

    # ── validate extension ──
    if not file_processing.allowed_extension(file.filename):
        ext = Path(file.filename).suffix.lower()
        raise HTTPException(
            415,
            f"unsupported file type '{ext}'. Allowed: .pdf, .xlsx, .xls, .xlsm, "
            f".ifc, .png, .jpg, .jpeg, .csv, .txt, .docx",
        )

    # ── read content and check size ──
    content = await file.read()
    size_bytes = len(content)
    if size_bytes > file_processing.MAX_FILE_SIZE:
        telemetry.log_failure_async_safe(
            "upload", f"File too large: {size_bytes} bytes",
            file_type=Path(file.filename).suffix, file_size=size_bytes,
        )
        raise HTTPException(
            413,
            f"file too large ({size_bytes / 1024 / 1024:.1f} MB). "
            f"Maximum is {file_processing.MAX_FILE_SIZE / 1024 / 1024:.0f} MB. "
            f"For larger files, use the chunked upload endpoint: POST /files/chunked-upload/init",
        )

    ext_mime = file_processing.get_mime_type(file.filename)

    # ── stage privately, validate, THEN store ───────────────────────────────
    # Order matters now in a way it did not before.  This route used to write
    # the file into the upload directory and unlink it when content-vs-extension
    # detection disagreed.  That is safe only while every file is unique; with
    # content-addressed storage those bytes may be someone else's workbook, and
    # "upload their exact bytes under a .png name" would have been a two-line
    # recipe for deleting it.  Nothing shared is touched until the file has
    # passed.  See `tests/test_upload_dedup.py::
    # test_a_mime_mismatch_never_touches_an_existing_blob`.
    file_id = uuid.uuid4().hex
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    staged = uploads_store.incoming(_UPLOAD_DIR)
    staged.write_bytes(content)

    content_mime = await anyio.to_thread.run_sync(
        file_processing.detect_mime, str(staged)
    )

    mime_type = ext_mime  # default — content detection may upgrade or validate

    if content_mime not in ("application/octet-stream", "application/zip"):
        # Content detection returned a specific type — validate against extension
        if not _mime_types_compatible(ext_mime, content_mime):
            staged.unlink(missing_ok=True)
            raise HTTPException(
                415,
                f"File content does not match its extension. "
                f"Extension claims '{ext_mime}' but content appears to be "
                f"'{content_mime}'.",
            )

    # ── persist: one blob per distinct content, one link per upload ─────────
    # The sha is computed once, here, from bytes already in memory.  It used to
    # be derived a second time inside `_register_upload_project`, which re-read
    # the whole file off disk to compute the value this line already has.
    content_sha = uploads_store.sha256_bytes(content)
    uploads_store.put_file(_UPLOAD_DIR, staged, content_sha, move=True)
    dest = uploads_store.materialise(_UPLOAD_DIR, file_id, file.filename, content_sha)
    if dest is None:      # storage refused — nothing was written, say so plainly
        raise HTTPException(500, "could not store the uploaded file")

    # Whose workbook this is, recorded at the moment it lands. Every later read
    # goes through `_uploaded_path`, which refuses an id that is not this
    # caller's — the file is not private because of where it sits on disk, it is
    # private because this row says so.  The row is also the reference count:
    # the bytes survive exactly as long as some row names them.
    await anyio.to_thread.run_sync(
        lambda: conversations.register_upload(
            file_id, owner, file.filename,
            content_sha=content_sha, size_bytes=size_bytes))

    # ── macro detection (S17-02): scan .xlsm/.xls for VBA — never execute ──
    macros_warning = None
    ext_lower = Path(file.filename).suffix.lower()
    if ext_lower in (".xlsm", ".xls"):
        try:
            macro_info = await anyio.to_thread.run_sync(
                file_processing.detect_macros, str(dest), file.filename
            )
            if macro_info.get("has_macros"):
                macros_warning = macro_info.get("warning")
        except Exception:
            pass  # never fail upload because of macro scanning

    # ── PII redaction (S17-03): scan and redact before text enters LLM context ──
    pii_redactions = 0
    pii_redactions_detail: list[dict] = []
    try:
        pii_result = await anyio.to_thread.run_sync(
            file_processing.redact_pii_from_extracted_text, str(dest), file.filename
        )
        pii_redactions = pii_result.get("redacted_count", 0)
        pii_redactions_detail = pii_result.get("redactions", [])
    except Exception:
        pass  # never fail upload because of PII scanning

    # ── generate preview ──
    try:
        preview = await anyio.to_thread.run_sync(
            file_processing.generate_preview, str(dest), file.filename
        )
    except Exception:
        preview = {"type": "unknown", "warning": "preview generation failed"}

    # ── Pre-warm the PHPP formula-dependency graph (background) ──────────────
    # Building the graph cache at upload time means the agent's first
    # query_phpp_graph is an O(1) hit instead of a ~35s blocking compile.
    phpp_graph_status = None
    if ext_lower in _WORKBOOK_EXTS:
        phpp_graph_status = "building"
        # Off the loop, and that is new. Starting a bare daemon thread cost
        # 0.110 ms; registering the job sha256s the workbook (for the gate's key,
        # which must be the LRU's key) and INSERTs a row — measured on the real
        # 9,730,722-byte workbook, median of 7: **21.93 ms** (min 21.62, max
        # 134.67 on a cold database). That is 200x the old cost and it would have
        # been spent stalling every other request, including the next chunk of a
        # live `/ask` stream. The handler already runs its other blocking work
        # this way.
        await anyio.to_thread.run_sync(_warm_graph_bg, dest)

    # ── the project this workbook belongs to ────────────────────────────────
    # Re-uploading the same bytes lands in the SAME project (`project_created:
    # false`), because the sha the registry stores is the sha the graph cache
    # keys on. This is what the 26-copies-of-one-workbook directory was missing.
    # It runs after the preview because the preview is the evidence the file
    # really is a workbook — see `_is_phpp_workbook`.
    proj = await anyio.to_thread.run_sync(
        lambda: _register_upload_project(file_id, file.filename, str(dest), preview,
                                         owner,
                                         content_sha=content_sha))

    return {
        "file_id": file_id,
        "original_name": file.filename,
        "size_bytes": size_bytes,
        "mime_type": mime_type,
        "preview": preview,
        "preview_text": _summarize_preview(preview, file.filename),
        "macros_warning": macros_warning,
        "pii_redactions": pii_redactions,
        "pii_redactions_detail": pii_redactions_detail[:20] if pii_redactions_detail else [],
        "phpp_graph_status": phpp_graph_status,
        "project_id": proj["project_id"],
        "project_created": proj["project_created"],
    }


@app.get("/files/graph-status", dependencies=_GUARDED)
async def file_graph_status(file_id: str = Query(...),
                            owner: str = Depends(deps.current_owner)):
    """Report whether the formula-dependency graph for an uploaded PHPP workbook has
    finished compiling (see the background warm kicked off in POST /files/upload).

    Returns ``{"ready": bool, "node_count": int | null, "compile": {...}}``
    without triggering a compile.

    ``compile`` is ADDITIVE and is the point of this change. ``ready: false`` was
    one answer to four different questions, and the client polls it for ten
    minutes (``Briefing.tsx``, ``MAX_POLLS = 200``): *compiling* /
    *nothing ever started one* / *it crashed here* / *it crashed in a process
    that no longer exists*. ``compile.status`` is now ``running`` / ``absent`` /
    ``failed`` / ``cancelled`` for those four, plus ``queued`` — a state that did
    not exist before the serialisation rule created it — and ``done``.
    ``compile.detail`` carries the exception or the abandonment in words.

    Owner-scoped like the rest of the answer: another owner's job reads
    ``absent``, the same thing an id with no job at all reads, so the pair cannot
    be used to probe the id space.
    """
    if not identity.valid_upload_id(file_id):
        raise HTTPException(400, "file_id must be a 32-character upload id")
    # `_uploaded_path`, not a raw glob: it is the one place that can also
    # re-link a file whose visible name is missing but whose bytes are still in
    # the blob store.  Owner-scoped, because it did not used to be: a node count
    # is small but it is still a fact about somebody else's building, and this
    # route shares its resolution with the ones that return the workbook itself.
    dest = _uploaded_path(file_id, owner)
    if dest is None:
        raise deps.no_such_upload(file_id)
    try:
        from . import phpp_brain
        # Off the loop: this reads the graph cache off disk. It is the endpoint
        # the client POLLS while a workbook compiles, so it is called repeatedly
        # during exactly the window the worker is busiest.
        status = await anyio.to_thread.run_sync(phpp_brain.graph_status, str(dest))
    except Exception:  # noqa: BLE001 — status is best-effort, never block upload UX
        status = {"ready": False, "node_count": None}
    try:
        status["compile"] = await anyio.to_thread.run_sync(
            lambda: jobs_runner.graph_compile_state(str(dest), owner))
    except Exception:  # noqa: BLE001 — the job view may not break the graph view
        pass
    return status


# ── long work, after the turn that started it is gone ─────────────────────────
#
# Three things already ran past the end of their turn — the graph warm, the
# backup, the blob GC — and NONE of them was visible anywhere once the stream
# closed. "What is running", "did it fail", "whose was it" and "where did the
# output go" had no answer at all. These three routes are that answer.
#
# Owner-scoped, all of them, through `conversations`' own clause: a job started
# by somebody else is a 404, not a filtered row — the ruling this repository
# already carries for conversations, uploads and projects, and the one it paid
# for learning.
#
# What is NOT here, and why: there is still no `POST /jobs/{id}/kill`, and there
# will not be one. A kill route that cannot kill is worse than none, because it
# would be believed.
#
# THE RECORDED REASON WAS RIGHT ABOUT THE CONCLUSION AND WRONG ABOUT THE
# MECHANISM, and the wrong half was doing damage. It said `Future.cancel()`
# returns False while the job is running and `shutdown(cancel_futures=True)`
# blocks 2.16 s — true of `brain._BG_POOL`, which is a different subsystem. The
# lane has no Future and no executor: `_Lane._run` pulls a tuple off a
# `queue.Queue` and `_execute` calls `fn()` directly. So "cannot be interrupted"
# holds for a RUNNING job, for a simpler reason — nothing is listening — and does
# not hold at all for a QUEUED one, which is merely a row and an entry in a FIFO.
#
# Generalising from the running case to the queued one cost a real capability on
# a box whose workbook lane is ONE worker: a queued job could sit behind a
# 70-second compile with nothing in it but a mistake, and the platform's answer
# was that stopping it was impossible. It was not. `POST /jobs/{id}/cancel` below
# does exactly the implementable half and refuses the rest out loud.

def _job_view(job: dict, *, detail: bool = False) -> dict:
    """One job as the API shows it.

    `args` is dropped: it carries this runner's bookkeeping (`run_id`, `lane`,
    `content_key`, and the absolute `path` of somebody's workbook on the server's
    disk) and none of that is the caller's business. `content_key` in particular
    is the sha256 of the file's bytes, which is a known-plaintext oracle over a
    building's PHPP workbook.
    """
    view = {k: job.get(k) for k in
            ("id", "name", "status", "conversation_id", "started_at",
             "ended_at", "exit_detail")}
    if detail:
        view.update({"updated_at": job.get("updated_at"),
                     "progress": job.get("progress") or {},
                     "cancel_requested": bool(job.get("cancel_requested"))})
    return view


@app.get("/jobs", dependencies=_GUARDED)
async def list_jobs(status: Optional[str] = Query(None),
                    conversation_id: Optional[str] = Query(None),
                    limit: int = Query(50, ge=1, le=200),
                    owner: str = Depends(deps.current_owner)):
    """The caller's long-running work, newest first, plus what the runner is doing.

    `runner` reports counts only — never the held content keys. How many
    workbooks are resident is an operational fact; WHICH ones is a fact about
    other people's buildings.
    """
    wanted: Any = None
    if status:
        wanted = tuple(s.strip() for s in status.split(",") if s.strip())
        bad = [s for s in wanted if s not in conversations.JOB_STATUSES]
        if bad:
            raise HTTPException(
                400, f"not a job status: {bad} (one of {list(conversations.JOB_STATUSES)})")
    rows = await anyio.to_thread.run_sync(
        lambda: conversations.list_jobs(owner, conversation_id=conversation_id,
                                        status=wanted, limit=limit))
    st = jobs_runner.stats()
    return {"jobs": [_job_view(j) for j in rows],
            "runner": {"run_id": st["run_id"],
                       "capacity": st["slots"]["capacity"],
                       "workbooks_held": st["slots"]["distinct"],
                       "turn_overruns": st["slots"]["turn_overruns"],
                       "job_waits": st["slots"]["job_waits"],
                       "lanes": st["lanes"]}}


@app.get("/jobs/{job_id}", dependencies=_GUARDED)
async def get_job(job_id: str, owner: str = Depends(deps.current_owner)):
    job = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    if job is None:
        raise HTTPException(404, f"job '{job_id}' not found")
    return _job_view(job, detail=True)


class StartJobRequest(BaseModel):
    name: str
    args: dict = Field(default_factory=dict)


@app.post("/jobs", dependencies=_GUARDED)
async def start_job(req: StartJobRequest, owner: str = Depends(deps.current_owner)):
    """Ask for one long-running job by name. **The half of this surface that was
    missing.**

    The runner has existed since Wave 4 — two lanes, a session gate, a six-state
    model, startup reconciliation, sixty-odd tests. Nothing could start a job
    through it: `submit` takes a Python closure, a request cannot carry one, and
    there was no name-to-factory table, so every job row in production was a side
    effect of uploading a workbook and exactly one job type had ever been minted.
    A runner nobody can ask for work is the read/write asymmetry this repository
    keeps finding — the fourth of them.

    `app/job_types.py` holds that table, and it holds ONE entry. This route is
    deliberately not a general execution surface: an unknown name is a 400 before
    anything is scheduled, and only the names in the table can ever be run.

    A duplicate is a 409 rather than a second job, because the workbook lane is
    one FIFO worker holding the one session slot: two compiles of the same
    workbook are 140 seconds during which every other upload sits queued, and a
    retry button pressed twice must not buy that.
    """
    name = (req.name or "").strip()
    if name not in job_types.REGISTRY:
        raise HTTPException(
            400, f"not a job type: {name!r} (one of {list(job_types.known())})")

    path: Optional[Path] = None
    if job_types.needs_file(name):
        file_id = str((req.args or {}).get("file_id") or "").strip()
        if not file_id:
            raise HTTPException(400, f"the {name} job needs args.file_id")
        resolved = await anyio.to_thread.run_sync(
            lambda: _uploaded_path(file_id, owner))
        if not resolved:
            raise HTTPException(404, f"file '{file_id}' not found")
        path = Path(resolved)

    existing = await anyio.to_thread.run_sync(
        lambda: job_types.active_duplicate(name, path, owner))
    if existing is not None:
        raise HTTPException(
            409, f"a {name} job for this workbook is already "
                 f"{existing.get('status')} (job {existing.get('id')})")

    try:
        row = await anyio.to_thread.run_sync(
            lambda: job_types.start(name, req.args or {}, owner=owner, path=path))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from None
    return _job_view(row)


@app.post("/jobs/{job_id}/cancel", dependencies=_GUARDED)
async def cancel_job(job_id: str, owner: str = Depends(deps.current_owner)):
    """Stop a job that has not started. **It is not a kill, and it does not pretend.**

    The note above still holds for a RUNNING job: nothing here can interrupt a
    body mid-flight — `_execute` calls `fn()` directly on a lane thread — and a
    route that claimed otherwise would be believed. So a running job is refused
    OUT LOUD with 409, rather than accepted and ignored, which is the failure this
    platform names after `ventilation_hr_efficiency`: applied, reported, and false.

    What IS implementable is the window before the lane picks the job up, and on
    this box that window matters: the workbook lane is one FIFO worker, so a
    queued job can sit behind a 70-second compile with nothing in it but a
    mistake. The window was unusable for a second reason until today — marking
    the row `cancelled` succeeded, and then `_execute` overwrote it with `running`
    and ran the body anyway, reporting `done`. Both halves are fixed; this route
    is the half a caller can reach.

    A terminal job answers 409 as well: "cancel" on something already finished is
    a misunderstanding worth reporting, not a no-op worth hiding.
    """
    job = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    if job is None:
        raise HTTPException(404, f"job '{job_id}' not found")
    status = job.get("status")
    if status == conversations.JOB_RUNNING:
        raise HTTPException(
            409, f"job '{job_id}' is already running and cannot be stopped: this "
                 "platform has no way to interrupt a job body, and a cancel that "
                 "cannot cancel would be believed.")
    if status in conversations.JOB_TERMINAL_STATUSES:
        raise HTTPException(409, f"job '{job_id}' already finished ({status})")
    moved = await anyio.to_thread.run_sync(
        lambda: conversations.set_job_status(
            job_id, conversations.JOB_CANCELLED,
            exit_detail="cancelled by its owner before it started"))
    if not moved:
        # It started between the read and the write. Report what is true.
        fresh = await anyio.to_thread.run_sync(
            lambda: conversations.get_job(job_id, owner)) or {}
        raise HTTPException(
            409, f"job '{job_id}' moved to {fresh.get('status')} while the "
                 "cancellation was being applied; it was not cancelled")
    fresh = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    return _job_view(fresh or job, detail=True)


@app.post("/jobs/{job_id}/cancel-request", dependencies=_GUARDED)
async def request_cancel_job(job_id: str, owner: str = Depends(deps.current_owner)):
    """Ask a running durable job to stop at its next safe checkpoint.

    The existing ``/cancel`` route remains strict for queued work and returns a
    conflict for a body that cannot be interrupted.  Durable agent turns can
    additionally observe this persisted intent between model/tool events, so a
    caller gets a truthful 202-style acknowledgement without pretending that an
    in-flight provider call was killed mid-request.
    """
    job = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    if job is None:
        raise HTTPException(404, f"job '{job_id}' not found")
    if job.get("status") in conversations.JOB_TERMINAL_STATUSES:
        raise HTTPException(409, f"job '{job_id}' already finished ({job.get('status')})")
    accepted = await anyio.to_thread.run_sync(
        lambda: conversations.request_job_cancel(job_id, owner))
    if not accepted:
        raise HTTPException(409, f"job '{job_id}' is no longer active")
    fresh = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    return _job_view(fresh or job, detail=True)


@app.get("/jobs/{job_id}/output", dependencies=_GUARDED)
async def get_job_output(job_id: str,
                         timeout_ms: Optional[int] = Query(None),
                         owner: str = Depends(deps.current_owner)):
    """A job's output as text. The text ALWAYS ends with ``[status: …]``.

    That is the contract, and it is why this route returns the string
    `jobs_runner.job_output` builds rather than assembling its own: one function
    produces the marker, at one return point, so a new branch cannot forget it.

    `timeout_ms` is clamped into [0, 120000] — 30 s when omitted. The ceiling is
    measured, not picked: a cold `get_session` on the real workbook took 70.20 s
    on the development machine, so 30 s cannot cover a real compile and a caller
    must be able to ask for more; 120 s stays well inside the 600 s the proxies
    in front of this service allow a response to take
    (``OAUTH2_PROXY_UPSTREAM_TIMEOUT`` in ``infra/docker-compose.prod.yml``,
    ``read_timeout`` in ``infra/Caddyfile``), which is the outer bound on
    anything that blocks a response.

    A job that is not yours reads exactly like a job that never existed.
    """
    text = await anyio.to_thread.run_sync(
        lambda: jobs_runner.job_output(job_id, owner=owner, timeout_ms=timeout_ms))
    job = await anyio.to_thread.run_sync(
        lambda: conversations.get_job(job_id, owner))
    return {"job_id": job_id,
            "status": (job or {}).get("status"),
            "waited_ms": jobs_runner.clamp_wait_ms(timeout_ms),
            "output": text}


# ── read-only graph inspection ────────────────────────────────────────────────
# The briefing and the cell inspector are the UI's own reads of the workbook, so
# they go through the same toolkit functions the model calls rather than a
# parallel implementation. No LLM sits in this path: a panel and a tool call
# cannot disagree about what the file says, and both return the same
# ``{"data", "evidence"}`` envelope, so the client renders provenance identically
# whether a number arrived over the stream or from a direct fetch.

def _inspect(tool: str, file_id: str, owner: str, args: dict) -> dict:
    """One workbook read, scoped to the caller.

    ``owner`` is threaded rather than defaulted for the reason
    :func:`_uploaded_path` states: this helper backs three of the four routes the
    UI is built on, and it was the one that served
    ``"CLIENT NAME: Jane Doe, 12 Privet Drive"`` to a different authenticated
    owner. 404 and not 403 — "it is not yours" and "it does not exist" must look
    identical from outside, or the id space itself leaks.
    """
    path = _uploaded_path(file_id, owner)
    if not path:
        raise deps.no_such_upload(file_id)
    out = toolkit.dispatch(tool, args, {"file_id": file_id, "file_path": path})
    if out.get("error"):
        raise HTTPException(422, out["error"])
    return out



class ArtefactRequest(BaseModel):
    """The change set to apply, in the lever vocabulary `evaluate_change` takes."""
    changes: dict
    #: Write slots the MEASUREMENT excluded, so the deliverable cannot diverge
    #: from it.
    #:
    #: `_write_component` already skips slots proven to break this workbook — but
    #: it learns them from `_BREAKING_SLOTS`, a PROCESS-GLOBAL cache. So an
    #: artefact built in a cold process (after a `--reload`, a restart, or simply
    #: in another worker) would write the very slot the measurement left alone,
    #: and hand the customer a file that recalculates into the state the platform
    #: refused to measure — `Variants!G614` being the recorded case, where a write
    #: made PER "improve" by -99.06 and left three KPIs unreadable.
    #:
    #: The client sends what its own recalc card is already showing
    #: (`slot_diagnosis.breaking`), so the file matches the number beside the
    #: button by construction rather than by cache warmth.
    skip_targets: Optional[List[str]] = None


@app.post("/files/{file_id}/artefact", dependencies=_GUARDED)
async def build_artefact(file_id: str, req: ArtefactRequest,
                         owner: str = Depends(deps.current_owner)) -> dict:
    """The customer's workbook, with the change applied, as a file they can open.

    THE ONE THING THIS ROUTE HANDS BACK IS THEIR OWN FILE. All but a handful of
    the reference workbook's 551 zip parts come across byte-for-byte — every
    chart, every drawing, the print layouts — because the deliverable is written
    surgically into the original bytes rather than round-tripped through
    openpyxl, which drops 321 of them. The exact count is CONDITIONAL and is
    returned per build as `parts_copied`/`parts_total`: it is 551 minus
    calcChain, minus two, minus one worksheet part per SHEET TOUCHED — measured
    547 for a one-sheet change and 546 for a two-sheet one. Stating either as a
    property of the writer was a conditional measurement dressed as a fact.

    Three steps, and the middle one is what stops the deliverable drifting from
    the measurement:

    1. the REAL write path (`_write_variant_worker`) applies the levers to a
       throwaway copy. Not a second implementation of lever resolution: that is
       ~600 lines across nine helpers, it is the most safety-critical code here,
       and a copy would agree on the easy levers and disagree on exactly the ones
       that have already needed fixing;
    2. the copy is DIFFED against the original for material input changes, which
       yields the cells the write path actually wrote;
    3. those cells are written into the original bytes.

    **No recalculation happens here, and the artefact makes no numerical claim.**
    Only input cells are written and the workbook is marked `fullCalcOnLoad`, so
    the numbers in it are computed by the reader's own Excel from their own
    formulas. That is why `verification_status="verified"` below is honest rather
    than a rubber stamp: the guard exists for a future caller that embeds OUR
    numbers in a file, and this one does not. The client offers the button only on
    a card whose recalculation was verified.

    Registered as a normal upload under the same owner, so the existing
    owner-scoped `GET /files/{id}/download` serves it and nothing new has to learn
    about authorisation.
    """
    if not req.changes:
        raise HTTPException(400, "changes must name at least one lever")
    source = _uploaded_path(file_id, owner)
    if source is None:
        raise deps.no_such_upload(file_id)

    def _build() -> dict:
        import tempfile
        from pathlib import Path as _P
        from . import artefact as art
        from . import phpp_graph_eval as pge

        tmp = _P(tempfile.mkdtemp(prefix="platform_artefact_src_"))
        try:
            evaluated = tmp / f"{_P(source).stem}_EVAL.xlsx"
            skip = [str(t) for t in (req.skip_targets or []) if str(t).strip()]

            # ── THE SLOT MEMORY TRAVELS; ITS ABSENCE DOES NOT REFUSE ────────
            #
            # `_BREAKING_SLOTS` is a module global, empty at import, and a worker
            # is a different process — so a verdict has to be handed over
            # explicitly or the writer has none. That much is real, and
            # `known_breaking` is why this call passes it.
            #
            # WHAT IS NOT REAL, AND WAS SHIPPED HERE FOR A DAY: refusing when that
            # memory is EMPTY. `_remember_breaking` is called from exactly one
            # place — the slot-by-slot diagnosis — and it returns early when
            # nothing broke, so a workbook on which every slot writes cleanly
            # leaves the memory empty too. "Nothing has broken" and "this process
            # never looked" are the same value. Measured against the real EN V10.6
            # workbook through `POST /files/{id}/artefact`: the refusal fired on
            # CLAUDE.md's own flagship case, the quadruple-glazing swap, in a
            # fresh process — i.e. on the healthy path, every time, in production.
            #
            # And it bought nothing, because the verdict already arrives by a
            # STRONGER route. `SaveWorkbook` sends `skip_targets` taken from the
            # measurement's own `slot_diagnosis.breaking`
            # (`ToolResultView.tsx:434`), which is per-REQUEST rather than
            # per-process: if the recalculation behind this button found a
            # breaking slot, the id of that slot is in the request; if it found
            # none, there is nothing to skip. Process memory is a bonus on top of
            # that, not the thing the guarantee rests on.
            known = pge.breaking_snapshot(source)

            applied, not_writable, _coords, writes = pge._write_variant_worker(
                str(source), dict(req.changes), str(evaluated),
                skip_targets=skip or None, known_breaking=known)
            if not applied:
                raise art.ArtefactError(
                    "none of those levers could be written to this workbook, so "
                    "there is no improved file to hand back: "
                    + "; ".join(str(n.get("action") or n.get("lever"))
                                for n in (not_writable or []))[:400])
            out = art.build_workbook_artefact(
                original=source, modified=evaluated, owner=owner,
                uploads_root=_UPLOAD_DIR, verification_status="verified",
                filename_hint=_original_name(str(source), file_id),
                provenance={"source_file_id": file_id, "changes": dict(req.changes),
                            "applied": applied, "not_writable": not_writable,
                            "skipped_slots": skip})
            out["download_url"] = f"/files/{out['file_id']}/download"
            # `writes` used to be assigned to `_writes` and dropped on the floor —
            # which is where `skipped` and the partial-write note live. A customer
            # whose card said "one slot left unchanged" had no way to tell whether
            # the file they downloaded has three slots written or four. It does
            # now, on the file itself and in the response.
            out["partial_write"] = pge._partial_write(writes)
            return out
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    try:
        return await anyio.to_thread.run_sync(_build)
    except Exception as exc:  # noqa: BLE001
        from . import artefact as art
        from . import workbook_writer as ww
        # BOTH classes, and the second was missing. `WorkbookWriteError` is what
        # the surgical writer raises — "no such workbook", "these references name
        # sheets this workbook does not have", "nothing to write" — every one of
        # them a statement about the REQUEST, and every one of them reaching the
        # client as a bare 500 with no text. `SaveWorkbook` renders a refusal's
        # message verbatim precisely so the reader learns what to do instead; a
        # 500 gave them "failed" and nothing else.
        if isinstance(exc, (art.ArtefactError, ww.WorkbookWriteError)):
            # A refusal with a reason, not a 500: every one of these refusals
            # names what is wrong and what the caller can do instead.
            raise HTTPException(422, str(exc)) from exc
        raise

@app.get("/files/{file_id}/briefing", dependencies=_GUARDED)
async def file_briefing(file_id: str, owner: str = Depends(deps.current_owner)):
    """What this workbook is: its KPIs, its sheets, and its structural integrity.

    Compiles the graph on first call, which takes tens of seconds on a full PHPP
    workbook; poll ``/files/graph-status`` first if the client wants to show
    progress rather than block.
    """
    return await anyio.to_thread.run_sync(_inspect, "read_file", file_id, owner, {})


@app.get("/files/{file_id}/cell", dependencies=_GUARDED)
async def file_cell(file_id: str,
                    coordinate: str = Query(..., description="e.g. 'Verification!I36'"),
                    depth: int = Query(6, ge=1, le=12),
                    owner: str = Depends(deps.current_owner)):
    """Why one cell holds the number it holds — the backward derivation chain.

    The payload's ``graph_view`` carries the nodes and edges of that chain for the
    client's graph surface.
    """
    return await anyio.to_thread.run_sync(
        _inspect, "explain_number", file_id, owner,
        {"coordinate": coordinate, "depth": depth})


def _energy_balance(file_id: str, owner: str) -> dict:
    path = _uploaded_path(file_id, owner)
    if not path:
        raise deps.no_such_upload(file_id)
    from . import phpp_brain
    out = energy_balance.build(phpp_brain.get_session(path, file_id))
    if out.get("error"):
        raise HTTPException(422, out["error"])
    return out


@app.get("/files/{file_id}/energy-balance", dependencies=_GUARDED)
async def file_energy_balance(file_id: str, owner: str = Depends(deps.current_owner)):
    """The annual heating balance — gains, losses and demand — as Sankey flows.

    Every flow is a cell in the user's workbook; the one quantity PHPP does not
    store is returned as a derived ref naming its inputs.
    """
    return await anyio.to_thread.run_sync(
        _energy_balance, file_id, owner)


def _summarize_preview(preview: dict, filename: str) -> str:
    """Turn a preview dict into a one-line human-readable summary string."""
    ptype = preview.get("type", "unknown")
    warning = preview.get("warning")

    if warning and ptype == "unknown":
        return f"(preview unavailable: {warning})"

    if ptype == "pdf":
        pages = preview.get("page_count")
        pages_str = f"{pages} page{'s' if pages != 1 else ''}" if pages else "?"
        return f"PDF · {pages_str}"

    if ptype == "spreadsheet":
        sheets = preview.get("sheets", [])
        # THE WORKBOOK'S COUNT, NOT THE SAMPLE'S. `_preview_xlsx` caps `sheets`
        # at 20 and sends the true total beside it; `len(sheets)` printed the
        # size of the slice as the count — "20 sheets" for a 42-sheet workbook.
        # Same defect as the UI's, on a second code path, and this one is the
        # string the MODEL reads.
        total = preview.get("sheet_count")
        sheet_count = total if isinstance(total, int) and total >= len(sheets) else len(sheets)
        sheets_str = f"{sheet_count} sheet{'s' if sheet_count != 1 else ''}"
        if sheets:
            sheets_str += f" ({', '.join(sheets[:3])}{', …' if sheet_count > 3 else ''})"
        return f"Spreadsheet · {sheets_str}"

    if ptype == "ifc":
        spaces = preview.get("spaces", 0)
        walls = preview.get("walls", 0)
        windows = preview.get("windows", 0)
        count = preview.get("element_count", 0)
        return f"IFC · {count} elements ({spaces} spaces, {walls} walls, {windows} windows)"

    if ptype == "image":
        w = preview.get("width", "?")
        h = preview.get("height", "?")
        fmt = preview.get("format", "?")
        return f"Image · {w}×{h} {fmt}"

    if ptype == "text":
        lines = preview.get("line_count", 0)
        return f"Text · {lines} line{'s' if lines != 1 else ''}"

    if ptype == "docx":
        paras = preview.get("paragraph_count", 0)
        return f"DOCX · {paras} paragraph{'s' if paras != 1 else ''}"

    return filename


@app.get("/files/{file_id}/preview", dependencies=_GUARDED)
async def file_preview(file_id: str, owner: str = Depends(deps.current_owner)):
    """Return a preview for a previously uploaded file.

    Looks up the file in data/uploads/ by file_id prefix and returns the
    same preview dict the upload endpoint would have returned.
    """
    if not _UPLOAD_DIR.exists():
        raise HTTPException(404, "no uploaded files found")

    # Find the file whose name starts with file_id_
    path = _uploaded_path(file_id, owner)
    if path is None:
        raise deps.no_such_upload(file_id, wording="bare")
    candidates = [Path(path)]

    file_path = candidates[0]
    original_name = file_path.name[len(file_id) + 1:]  # strip {file_id}_

    try:
        preview = await anyio.to_thread.run_sync(
            file_processing.generate_preview, str(file_path), original_name
        )
    except Exception:
        preview = {"type": "unknown", "warning": "preview generation failed"}

    return {
        "file_id": file_id,
        "name": original_name,
        "mime_type": file_processing.get_mime_type(original_name),
        "preview_url": f"/files/{file_id}/preview",
        "preview": preview,
    }


@app.get("/files/{file_id}/download", dependencies=_GUARDED)
async def file_download(file_id: str, owner: str = Depends(deps.current_owner)):
    """Download a generated or uploaded file by its file_id.

    Looks up the file in data/uploads/ or data/exports/ by file_id prefix
    and returns it as a binary download with the appropriate Content-Type.
    """
    # An id, never a pattern: `file_id="*"` used to return the first file the
    # filesystem listed — someone else's workbook (2026-08-23 audit).
    if not identity.valid_upload_id(file_id):
        raise HTTPException(400, "file_id must be a 32-character id")

    # The upload directory is resolved ONLY through `_uploaded_path`, which is
    # owner-scoped.  Globbing it directly is what made this route serve a whole
    # workbook to the wrong person: an UNREGISTERED file made
    # `conversations.upload_owner` return None, which made the old guard's
    # second clause False, and the raw glob below then handed the bytes to any
    # authenticated caller — while every other route, including the file's real
    # owner, correctly got a 404.  Closing adoption-on-read is what made that
    # state reachable, so the fix belongs here rather than there, and it is the
    # narrowest one: this route no longer has its own way into the directory.
    resolved = _uploaded_path(file_id, owner)
    if resolved is not None:
        file_path = Path(resolved)
    else:
        # Exports are a separate namespace: generated FOR a caller, named by a
        # random id, and carrying no owner column of their own.
        candidates = (sorted(phpp_export._EXPORT_DIR.glob(f"{file_id}*"))
                      if phpp_export._EXPORT_DIR.exists() else [])
        if not candidates:
            raise deps.no_such_upload(file_id, wording="bare")
        file_path = candidates[0]

    import mimetypes
    # The name the USER uploaded, not the name on disk.  This route used to hand
    # the browser `{file_id}_{filename}`, and the evidence that somebody then
    # re-uploaded the result is on this machine: an upload called
    # `3a8cd29d…_9c52a23b…_034_PHPP_EN_V10.6_…FloraWindows.xlsx`, two id
    # prefixes deep.
    download_name = _original_name(str(file_path), file_id)
    mime_type, _ = mimetypes.guess_type(download_name)
    content_type = mime_type or "application/octet-stream"
    from fastapi.responses import FileResponse
    return FileResponse(
        path=str(file_path),
        media_type=content_type,
        filename=download_name,
    )


@app.get("/uploads", dependencies=_GUARDED)
async def list_uploads(limit: int = Query(default=100, ge=1, le=500),
                       owner: str = Depends(deps.current_owner)) -> list:
    """This caller's uploads, newest first.  Only ever their own.

    ``conversations.uploads_for`` has existed since the owner registry landed and
    had no caller: there was no way to ask the platform what it was holding for
    you, and therefore no way to ask it to stop.  This is the read half of that;
    ``DELETE /files/{file_id}`` is the other.

    ``/uploads`` and not ``/files``, which is where this belongs by symmetry:
    Starlette's ``redirect_slashes`` maps ``/files/`` onto ``/files``, and a
    malformed per-file URL — ``/files/{32 question marks}/download``, which the
    query-string split turns into a bare ``/files/`` — would then be answered
    with a listing instead of the refusal ``test_identity.py::
    test_a_wildcard_file_id_is_refused_over_http`` demands.  A collection route
    that swallows malformed member URLs is worth less than a slightly less tidy
    noun.

    ``content_sha`` is not in the response, and that is deliberate.  A hash of a
    user's file is still a fact about that file — publishing it would let anyone
    holding a candidate workbook confirm, byte for byte, that this platform holds
    it too.
    """
    rows = await anyio.to_thread.run_sync(lambda: conversations.uploads_for(owner, limit=limit))
    return [{"file_id": r.get("file_id"),
             "filename": r.get("filename") or "",
             "size_bytes": int(r.get("size_bytes") or 0),
             "created_at": r.get("created_at")} for r in rows]


def _projects_holding(owner: str, file_id: str) -> list[dict]:
    """This owner's projects that count ``file_id`` as a member."""
    try:
        out = []
        for p in phpp_projects.list_for(owner, limit=500):
            for f in (p.get("files") or []):
                if f.get("file_id") == file_id:
                    out.append(p)
                    break
        return out
    except Exception:  # noqa: BLE001
        return []


def _delete_upload_blocking(file_id: str, owner: str) -> dict:
    """The whole delete, off the event loop.  See ``conversations.delete_upload``.

    Order, and why:

    1. **Refuse if a project is standing on this file.**  A project's identity is
       the fingerprint of its members' shas; removing a member changes it, and
       recomputing that fingerprint means writing ``phpp_projects``, which is not
       this unit's file.  Refusing names the project and loses nothing.  Silently
       leaving a project with a missing member — or worse, an empty project —
       would be a name with nothing behind it, the exact condition
       ``_is_phpp_workbook`` exists to prevent.
    2. **The registry row, in one transaction**, which is also where the
       reference count is read.  On this machine 34 upload rows share one
       workbook's sha; deleting one of them must leave the other 33 readable,
       and that is the whole point of doing the count inside the transaction that
       removed the row rather than after it.
    3. **The visible link.**  Removing a directory entry, not bytes.
    4. **The compiled graph**, via its own store, which keeps its own refcount.
    5. **The blob — only if step 2 said nothing else names it**, and only after
       ``gc_claim`` re-checks under the write lock.  Between the COMMIT and here,
       a concurrent upload of the same bytes can have inserted a row; that upload
       must not find its file gone.
    """
    holders = _projects_holding(owner, file_id)
    if holders:
        names = ", ".join(str(p.get("name") or p.get("id")) for p in holders[:3])
        raise HTTPException(
            409,
            f"'{file_id}' belongs to the project {names} — delete the project "
            f"first, or remove the workbook from it.")

    res = conversations.delete_upload(file_id, owner)
    if res is None:
        raise deps.no_such_upload(file_id, wording="bare")

    # The visible name: a directory entry over shared bytes, so unlinking it is
    # not a deletion of anything but this upload's claim on them.
    for p in list(_UPLOAD_DIR.glob(f"{file_id}_*")):
        # `uploads_store.unlink_name`, not `p.unlink()`: the visible name is a hard
        # link to a 0444 blob, and Windows refuses to unlink a read-only file even
        # with write permission on the directory. The old line logged the error
        # below and left the name on disk with its row already deleted — measured
        # on the developer machine 2026-08-27. Unchanged on Linux, where the first
        # attempt inside that helper is the only line that runs.
        if not uploads_store.unlink_name(p):
            log.error("could not unlink %s — the row is gone, the name is not",
                      p.name)

    try:
        from . import phpp_graph_store
        phpp_graph_store.delete(file_id)
    except Exception as exc:  # noqa: BLE001 — a stale graph is rebuildable
        log.error("could not drop the compiled graph for %s (%s: %s)",
                  file_id, type(exc).__name__, exc)

    freed = 0
    if res["orphaned"] and conversations.gc_claim(res["content_sha"]):
        try:
            _forget_blob(res["content_sha"])
            freed = int(res.get("size_bytes") or 0)
        except Exception as exc:  # noqa: BLE001
            # The delete SUCCEEDED — the row is gone and the file is unreachable.
            # What failed is reclaiming the space, so the bytes leak. Reporting
            # 500 here would tell the user their delete did not happen when it
            # did, and would invite them to retry a thing that is already done.
            # The queue row still names the sha, so the next start sweeps it.
            log.error("deleted %s but could not unlink its blob (%s: %s) — %s bytes "
                      "leak until the next sweep", file_id, type(exc).__name__, exc,
                      res.get("size_bytes"))
            conversations.gc_queue(res["content_sha"])
    log.info("deleted upload %s (%s); %d other upload(s) still name those bytes",
             file_id, res["filename"] or "unnamed", res["remaining"])
    return {"deleted": file_id, "bytes_freed": freed}


@app.delete("/files/{file_id}", dependencies=_GUARDED)
async def delete_file(file_id: str, owner: str = Depends(deps.current_owner)) -> dict:
    """Delete one of your uploads.

    404 for a file that is not yours — never 403.  A 403 would confirm that the
    id names something, which is precisely the fact an id-space probe is after;
    a wrong id and someone else's id must be the same answer.

    The response says what was deleted and nothing else.  In particular it does
    not report whether the underlying bytes survived because another upload
    still references them: that would turn every delete into an oracle for
    "does this platform hold a copy of this exact file", which is the one thing
    sharing storage between owners must not leak.  The reference count is
    logged, server-side, where it belongs.
    """
    if not identity.valid_upload_id(file_id):
        raise HTTPException(400, "file_id must be a 32-character upload id")
    return await anyio.to_thread.run_sync(lambda: _delete_upload_blocking(file_id, owner))


# ── chunked upload (S17-01): 100 MB+ streaming with progress + resume ────────────

class ChunkedUploadInit(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    total_size: int = Field(gt=0, le=1_000_000_000)  # upstream cap (handler enforces 500 MB)


#: ``session_id -> (owner, created_at)``. A chunked-upload session had no owner
#: at all: whoever called ``complete`` got the file registered to THEM, whoever
#: initialised it and uploaded the bytes. ``chunked_upload.ChunkSession`` is
#: another unit's dataclass, so the binding lives here rather than on it — one
#: dict, swept on the same TTL the session store uses, with the same in-process
#: lifetime as the sessions it describes.
_CHUNK_SESSION_OWNER: dict[str, tuple[str, float]] = {}
_chunk_owner_lock = threading.Lock()


def _bind_chunk_session(session_id: str, owner: str) -> None:
    now = time.time()
    with _chunk_owner_lock:
        ttl = float(getattr(chunked_upload, "SESSION_TTL_S", 3600) or 3600)
        for sid in [s for s, (_, t) in _CHUNK_SESSION_OWNER.items() if now - t > ttl]:
            _CHUNK_SESSION_OWNER.pop(sid, None)
        _CHUNK_SESSION_OWNER[str(session_id)] = (identity.normalise(owner), now)


def _require_own_chunk_session(session_id: str, request: Request) -> str:
    """The caller, once this session is established as theirs. 404 otherwise.

    A session whose owner this process never recorded — one that predates a
    restart — is refused in multi-user mode and allowed on a laptop, the same
    rule an unregistered upload follows (:func:`identity.may_adopt_unregistered_upload`).
    A resumable upload that a reload interrupts is a lost hour; a stranger
    finishing somebody's upload into their own account is worse.
    """
    who = identity.owner_of(request)
    with _chunk_owner_lock:
        bound = _CHUNK_SESSION_OWNER.get(str(session_id))
    if bound is None:
        if identity.may_adopt_unregistered_upload():
            return who
        raise HTTPException(404, f"Session '{session_id}' not found or expired")
    if bound[0] != identity.normalise(who):
        raise HTTPException(404, f"Session '{session_id}' not found or expired")
    return who


@app.post("/files/chunked-upload/init", dependencies=_GUARDED)
def chunked_upload_init(req: ChunkedUploadInit, owner: str = Depends(deps.current_owner)):
    """Initialize a chunked upload session for a large file.

    Returns ``session_id``, ``total_chunks``, and ``chunk_size``.
    The client then POSTs each chunk to ``/files/chunked-upload/{session_id}/chunk``
    and finalizes with ``/files/chunked-upload/{session_id}/complete``.
    """
    if not uploads_store.is_safe_filename(req.file_name):
        # `complete_session` writes `{upload_dir}/{file_id}_{file_name}`, so this
        # is the same arbitrary-path write as POST /files/upload, on the path
        # every real PHPP workbook actually takes.
        raise HTTPException(400, "file_name must be a filename, not a path")
    if not file_processing.allowed_extension(req.file_name):
        ext = Path(req.file_name).suffix.lower()
        raise HTTPException(
            415,
            f"unsupported file type '{ext}'. Allowed: .pdf, .xlsx, .xls, .xlsm, "
            f".ifc, .png, .jpg, .jpeg, .csv, .txt, .docx",
        )
    try:
        result = chunked_upload.init_session(req.file_name, req.total_size)
    except ValueError as e:
        raise HTTPException(413, str(e))
    _bind_chunk_session(result["session_id"], owner)
    return result


@app.post("/files/chunked-upload/{session_id}/chunk", dependencies=_GUARDED)
async def chunked_upload_chunk(session_id: str, request: Request,
                               chunk_index: int = Query(ge=0),
                               file: UploadFile = File(...)):
    """Upload one chunk (up to 5 MB) for a chunked upload session.

    The chunk data is read from the upload body (multipart/form-data, field ``file``).
    ``chunk_index`` is 0-based.
    """
    _require_own_chunk_session(session_id, request)
    if not file.filename:
        raise HTTPException(400, "chunk data is required (multipart field 'file')")

    # Read the chunk data
    chunk_data = await file.read()
    if len(chunk_data) > chunked_upload.CHUNK_SIZE + 1024:  # allow slight overhead
        raise HTTPException(413, f"Chunk too large ({len(chunk_data)} bytes). Max {chunked_upload.CHUNK_SIZE}.")

    try:
        # Off the loop: this writes up to 5 MB to disk, and the same worker is
        # answering /ready and streaming /ask.
        result = await anyio.to_thread.run_sync(
            chunked_upload.receive_chunk, session_id, chunk_index, chunk_data)
    except LookupError:
        raise HTTPException(404, f"Session '{session_id}' not found or expired")
    except ValueError as e:
        raise HTTPException(400, str(e))

    return result


@app.post("/files/chunked-upload/{session_id}/complete", dependencies=_GUARDED)
async def chunked_upload_complete(session_id: str, request: Request,
                                  owner: str = Depends(deps.current_owner)):
    """Finalize a chunked upload: reassemble chunks into the final file.

    On success returns the same shape as ``POST /files/upload`` (file_id, preview, etc.).
    All chunk files are cleaned up after reassembly.

    ``_GUARDED`` was missing here and nowhere else under ``/files`` — so the most
    expensive endpoint on the platform (a reassembly up to 500 MB, then a graph
    warm measured at ~1.65 GB RSS on a machine this repo records as OOM-killed at
    2 GB) had no rate limit, and ``PLATFORM_API_KEY`` did not protect it.
    """
    _require_own_chunk_session(session_id, request)
    try:
        # Off the loop: a reassembly of up to 500 MB, read and rewritten chunk by
        # chunk. This is the single most expensive synchronous call on the
        # platform and it was holding the only worker for its whole duration.
        result = await anyio.to_thread.run_sync(
            chunked_upload.complete_session, session_id)
    except LookupError:
        raise HTTPException(404, f"Session '{session_id}' not found or expired")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError as e:
        telemetry.log_failure_async_safe("upload", str(e), file_type="chunked")
        raise HTTPException(500, f"Reassembly failed: {e}")

    file_id = result["file_id"]
    file_path = result["file_path"]
    file_name = result["file_name"]

    # ── take the reassembled file into content-addressed storage ────────────
    # `chunked_upload.complete_session` writes `{upload_dir}/{file_id}_{name}`
    # and knows nothing about blobs.  Every real PHPP workbook is over the 10 MB
    # single-shot limit and therefore arrives HERE, so leaving this path alone
    # would have deduplicated only the files nobody uploads — the same mistake
    # the owner registration made before 2026-08-23.
    #
    # The path string does not change: `put_file(move=True)` moves the bytes
    # into the blob (an `os.replace` on one filesystem, so a 500 MB reassembly
    # is not copied) and `materialise` puts the same name straight back as a
    # hard link.  Everything downstream — the warm, the preview, the macro and
    # PII scans — reads the identical path it read before.
    content_sha = ""
    try:
        content_sha = await anyio.to_thread.run_sync(uploads_store.sha256_path, file_path)
        await anyio.to_thread.run_sync(
            lambda: uploads_store.put_file(_UPLOAD_DIR, file_path, content_sha, move=True))
        relinked = uploads_store.materialise(_UPLOAD_DIR, file_id, file_name, content_sha)
        if relinked is None:
            raise RuntimeError("blob stored but could not be given its visible name")
        file_path = str(relinked)
    except Exception as exc:  # noqa: BLE001
        # A file that is on disk and readable is worth more than a file that is
        # deduplicated.  If storage refused, the reassembly stands as-is.
        log.error("could not content-address chunked upload %s (%s: %s) — the file "
                  "stands where it was reassembled, undeduplicated",
                  file_id, type(exc).__name__, exc)
        content_sha = ""
        if not Path(file_path).exists():
            # The move succeeded and the relink did not, so the bytes are in the
            # blob store under a name nothing points at.  Say so rather than
            # return 200 with a file_id that resolves to nothing.
            telemetry.log_failure_async_safe("upload", f"reassembled file lost: {exc}",
                                             file_type="chunked")
            raise HTTPException(500, "the upload was stored but could not be named")

    # Macro detection
    macros_warning = None
    ext_lower = Path(file_name).suffix.lower()
    if ext_lower in (".xlsm", ".xls"):
        try:
            macro_info = await anyio.to_thread.run_sync(
                file_processing.detect_macros, file_path, file_name
            )
            if macro_info.get("has_macros"):
                macros_warning = macro_info.get("warning")
        except Exception:
            pass

    # PII redaction
    pii_redactions = 0
    try:
        pii_result = await anyio.to_thread.run_sync(
            file_processing.redact_pii_from_extracted_text, file_path, file_name
        )
        pii_redactions = pii_result.get("redacted_count", 0)
    except Exception:
        pass

    # Generate preview
    try:
        preview = await anyio.to_thread.run_sync(
            file_processing.generate_preview, file_path, file_name
        )
    except Exception:
        preview = {"type": "unknown", "warning": "preview generation failed"}

    # ── Pre-warm the PHPP formula-dependency graph (background) ──────────────
    # Identical to POST /files/upload. Every real PHPP workbook is >8 MB and so
    # arrives through *this* path, not the simple one — without this warm no
    # fresh upload ever compiles its graph and the client sits on
    # "Compiling formula graph…" forever with the backend idle.
    # complete_session() has already reassembled and size-verified the file (it
    # raises on missing chunks / partial writes), so file_path is final here.
    # The warm is best-effort: it must never fail the upload.
    phpp_graph_status = None
    if ext_lower in _WORKBOOK_EXTS:
        try:
            # Off the loop, for the same measured reason as the simple path:
            # registering the job is 21.93 ms on the real workbook where starting
            # a daemon thread was 0.110 ms.
            await anyio.to_thread.run_sync(_warm_graph_bg, Path(file_path))
            phpp_graph_status = "building"
        except Exception:  # noqa: BLE001 — warm is opportunistic
            phpp_graph_status = None

    # Same registration as the plain upload path: every real PHPP workbook comes
    # in through HERE (10 MB is over the single-shot limit), so leaving it out
    # would have made the owner check apply to exactly the files nobody uploads.
    await anyio.to_thread.run_sync(
        lambda: conversations.register_upload(
            file_id, owner, file_name, content_sha=content_sha,
            size_bytes=int(result["size_bytes"] or 0)))
    # …and for the same reason the project has to be resolved here too: the
    # single-shot path above would otherwise be the only one that ever recognises
    # a re-uploaded workbook, and no real PHPP file fits through it.
    proj = await anyio.to_thread.run_sync(
        lambda: _register_upload_project(file_id, file_name, file_path, preview, owner,
                                         content_sha=content_sha))

    return {
        "file_id": file_id,
        "original_name": file_name,
        "size_bytes": result["size_bytes"],
        "mime_type": result["mime_type"],
        "preview": preview,
        "preview_text": _summarize_preview(preview, file_name),
        "macros_warning": macros_warning,
        "pii_redactions": pii_redactions,
        "phpp_graph_status": phpp_graph_status,
        "project_id": proj["project_id"],
        "project_created": proj["project_created"],
    }


@app.get("/files/chunked-upload/{session_id}/missing", dependencies=_GUARDED)
def chunked_upload_missing(session_id: str, request: Request):
    """Return the list of chunk indices not yet received.

    Use this to resume an interrupted upload: query which chunks are missing,
    then re-send only those chunks.
    """
    _require_own_chunk_session(session_id, request)
    try:
        return chunked_upload.get_missing_chunks(session_id)
    except LookupError:
        raise HTTPException(404, f"Session '{session_id}' not found or expired")


@app.get("/files/{file_id}/upload-progress", dependencies=_GUARDED)
def file_upload_progress(file_id: str, owner: str = Depends(deps.current_owner)):
    """Return upload progress for a file_id.

    For chunked uploads resolved by full file_id, shows completion status.
    For in-progress chunked sessions, use ``/files/chunked-upload/{session_id}/missing``.

    Owner-scoped: it reports the size of the file on disk, which is a fact about
    somebody's workbook, and it globbed ``{file_id}_*`` with no check at all.
    """
    if _uploaded_path(file_id, owner) is None:
        raise deps.no_such_upload(file_id, wording="capitalised")
    try:
        return chunked_upload.get_file_upload_progress(file_id)
    except LookupError:
        raise deps.no_such_upload(file_id, wording="capitalised")


# ── PHPP export ────────────────────────────────────────────────────────────────

class ExportRequest(BaseModel):
    building: dict = Field(default_factory=dict)
    template_id: Optional[str] = None
    conversation_id: Optional[str] = None
    source_label: str = "Platform Platform"


class ExportVariantsRequest(BaseModel):
    pareto_front: List[dict] = Field(default_factory=list)
    building: Optional[dict] = None
    template_id: Optional[str] = None
    source_label: str = "Platform Optimizer"


@app.get("/export/templates", dependencies=_REFERENCE_DATA)
def export_templates() -> list:
    """List available PHPP templates for export."""
    return phpp_export.available_templates()


@app.post("/export/phpp", dependencies=_GUARDED)
async def export_phpp(req: ExportRequest) -> dict:
    """Export an Platform Building design to a filled PHPP workbook.

    Accepts a Building dict (the same format used by /calculate and /optimize),
    writes INPUT values to a PHPP template workbook's named ranges, and returns
    a downloadable file reference.

    The exported workbook MUST be recalculated in PHPP (Ctrl+Alt+F9) to populate
    formula output cells.
    """
    template_path = None
    if req.template_id:
        # Resolve template_id to a file path
        template_info = phpp_export.select_template()
        for tpl in phpp_export.available_templates():
            if tpl["template_id"] == req.template_id and tpl.get("available"):
                template_path = str(
                    phpp_export._TEMPLATE_DIR / tpl["file"]
                )
                break
        if template_path is None:
            raise HTTPException(400, f"template '{req.template_id}' not found or unavailable")

    result = await anyio.to_thread.run_sync(
        lambda: phpp_export.export_building(
            building=req.building,
            template_path=template_path,
            conversation_id=req.conversation_id,
            source_label=req.source_label,
        )
    )

    if "error" in result:
        telemetry.log_failure_async_safe("export", result["error"], file_type="phpp")
        raise HTTPException(500, result["error"])

    return {
        **result,
        "download_url": f"/files/{result['file_id']}/download",
    }


@app.post("/export/variants", dependencies=_GUARDED)
async def export_variants(req: ExportVariantsRequest) -> dict:
    """Export NSGA-II Pareto front results to a PHPP Variants workbook.

    Accepts a Pareto front from /optimize (method='nsga2') and writes each
    design point as a variant in the PHPP Variants sheet with KPI summaries.
    """
    if not req.pareto_front:
        raise HTTPException(400, "pareto_front is required and must not be empty")

    template_path = None
    if req.template_id:
        for tpl in phpp_export.available_templates():
            if tpl["template_id"] == req.template_id and tpl.get("available"):
                template_path = str(
                    phpp_export._TEMPLATE_DIR / tpl["file"]
                )
                break
        if template_path is None:
            raise HTTPException(400, f"template '{req.template_id}' not found or unavailable")

    result = await anyio.to_thread.run_sync(
        lambda: phpp_export.export_variants(
            pareto_front=req.pareto_front,
            building=req.building,
            template_path=template_path,
            source_label=req.source_label,
        )
    )

    if "error" in result:
        telemetry.log_failure_async_safe("export", result["error"], file_type="variants")
        raise HTTPException(500, result["error"])

    return {
        **result,
        "download_url": f"/files/{result['file_id']}/download",
    }


# ── error scanner ───────────────────────────────────────────────────────────────

class ScanErrorsRequest(BaseModel):
    """Request body for the PHPP error scanner.

    Accepts either a ``file_id`` (uploaded PHPP workbook) or a ``building`` dict
    (from the frontend design_context).  When both are provided, ``file_id`` takes
    precedence.
    """
    file_id: Optional[str] = None
    building: Optional[dict] = None
    climate_uid: Optional[str] = None


class DiffWorkbooksRequest(BaseModel):
    """Request body for diffing two PHPP workbooks.

    Both ``before_file_id`` and ``after_file_id`` must reference uploaded PHPP
    workbooks in data/uploads/.
    """
    before_file_id: str = Field(min_length=1)
    after_file_id: str = Field(min_length=1)


@app.post("/scan-errors", dependencies=_GUARDED)
async def scan_errors(req: ScanErrorsRequest, owner: str = Depends(deps.current_owner)) -> dict:
    """Scan a PHPP workbook or Building design for 30+ common error patterns.

    Accepts either an uploaded ``file_id`` (PHPP .xlsx/.xlsm workbook) or a
    ``building`` dict (from the frontend design_context).  When ``climate_uid``
    is provided, the energy model is run and certification rules (Category C)
    are checked in addition to data-quality rules (Categories A, B, D).

    Returns detected findings with severity, fix suggestions, and summary counts
    by category and severity.
    """
    # ── Resolve file_id if provided ────────────────────────────────────────
    if req.file_id:
        # Was a bare `glob(f"{file_id}_*")` against a path recomputed from
        # __file__: no id validation, and blind to the test suite's repointed
        # upload directory.  `_uploaded_path` validates the id, honours the
        # directory in force, and re-links from the blob store when the visible
        # name is gone.  It is now owner-scoped too: the response carries
        # `source_file` — the workbook's real filename — and the findings quote
        # its contents, so an unscoped read here handed over both.
        file_path = _uploaded_path(req.file_id, owner)
        if not file_path:
            raise deps.no_such_upload(req.file_id)
        try:
            result = await anyio.to_thread.run_sync(
                error_scanner.scan_file, file_path, req.climate_uid,
            )
        except Exception as exc:  # noqa: BLE001
            # openpyxl raises InvalidFileException for a .txt or a .csv, and it
            # escaped as a 500 — "the server broke" for a request that was simply
            # about the wrong kind of file. Reproduced on both extensions.
            if type(exc).__name__ != "InvalidFileException":
                raise
            raise HTTPException(
                415, f"'{Path(file_path).suffix or 'that file'}' is not a PHPP "
                     f"workbook — the error scanner reads .xlsx/.xlsm only")
        return result

    # ── Scan a building dict directly ───────────────────────────────────────
    if not req.building:
        raise HTTPException(400, "Either file_id or building is required.")

    bd = req.building
    kpi = None
    if req.climate_uid:
        try:
            clim = data.climate_to_engine(data.get_store().get_climate(req.climate_uid))
            if clim:
                eng_result = engine.calculate(engine.building_from_dict(bd), clim)
                kpi = eng_result
        except Exception:
            pass

    findings = error_scanner.scan_building(bd, kpi_result=kpi)
    summary = error_scanner._building_summary(bd)

    response = {
        "source_file": None,
        "findings": [asdict(f) for f in findings],
        "finding_count": len(findings),
        "by_category": {
            "A": sum(1 for f in findings if f.category == "A"),
            "B": sum(1 for f in findings if f.category == "B"),
            "C": sum(1 for f in findings if f.category == "C"),
            "D": sum(1 for f in findings if f.category == "D"),
        },
        "by_severity": {
            error_scanner.SEVERITY_HIGH: sum(1 for f in findings if f.severity == error_scanner.SEVERITY_HIGH),
            error_scanner.SEVERITY_MEDIUM: sum(1 for f in findings if f.severity == error_scanner.SEVERITY_MEDIUM),
            error_scanner.SEVERITY_LOW: sum(1 for f in findings if f.severity == error_scanner.SEVERITY_LOW),
        },
        "building_summary": summary,
    }
    if kpi:
        response["engine_kpis"] = {
            "heating_demand_kwh_m2a": kpi.get("specific_heating_demand_kwh_m2"),
            "cooling_demand_kwh_m2a": kpi.get("specific_cooling_demand_kwh_m2"),
            "heating_load_w_m2": kpi.get("heating_load_w_m2"),
            "overheating_frequency_pct": kpi.get("overheating_frequency_pct"),
            "primary_energy": kpi.get("primary_energy"),
            "certification": kpi.get("certification"),
        }
    return response


@app.post("/diff-workbooks", dependencies=_GUARDED)
async def diff_workbooks(req: DiffWorkbooksRequest,
                         owner: str = Depends(deps.current_owner)) -> dict:
    """Diff two uploaded PHPP workbooks to extract correction patterns.

    Compares a "before" workbook (with errors that a certifier found) to an
    "after" workbook (with corrections applied).  Returns a list of field-level
    changes that can be used to improve the error detection rule engine.

    Both workbooks must already be uploaded via /files/upload.
    """
    # Same change as /scan-errors: two raw globs against a directory recomputed
    # from __file__ become two validated, re-linkable, OWNER-SCOPED lookups. The
    # response named both files; unscoped, this route diffed anybody's workbook
    # against anybody else's.
    before_path = _uploaded_path(req.before_file_id, owner)
    if not before_path:
        raise deps.no_such_upload(req.before_file_id, wording="before")

    after_path = _uploaded_path(req.after_file_id, owner)
    if not after_path:
        raise deps.no_such_upload(req.after_file_id, wording="after")

    result = await anyio.to_thread.run_sync(
        error_scanner.extract_error_patterns,
        before_path,
        after_path,
    )
    return result


# ── error telemetry (S17-04) ─────────────────────────────────────────────────────

@app.get("/telemetry/errors", dependencies=_GUARDED)
def telemetry_errors(
    request: Request,
    category: Optional[str] = Query(default=None, pattern="^(upload|import|export|engine|optimizer)$"),
    hours: int = Query(default=24, ge=1, le=720),
    limit: int = Query(default=50, ge=1, le=500),
):
    """Return a summary of recent failures by category.

    - ``category``: filter to one error category (upload, import, export, engine, optimizer)
    - ``hours``: lookback window in hours (default 24, max 720)
    - ``limit``: max records to return

    Returns ``{total, by_category, period_hours, recent}``.

    Admin-only: the failure log is platform-wide and carries other owners' file
    ids and filenames in its messages. There is no owner column to filter on, so
    the honest choice is a role, not a partial scope that would look like one.
    """
    _require_admin(request)
    summary = telemetry.get_error_summary(hours=hours)
    recent = telemetry.get_recent_errors(category=category, limit=limit, hours=hours)
    summary["recent"] = recent
    return summary


@app.post("/conversations/{cid}/feedback", dependencies=_GUARDED)
async def copilot_feedback(cid: str, req: FeedbackRequest, request: Request):
    """Record thumbs up/down against the latest assistant turn (for future eval).

    Owner-scoped: this is a WRITE onto somebody's own thread, and the ratings are
    the corpus a future eval would be trained or judged on. A stranger's thumb is
    not data, it is noise with a plan.
    """
    await anyio.to_thread.run_sync(_require_own_conversation, cid, request)
    ok = await anyio.to_thread.run_sync(conversations.set_feedback, cid, req.value)
    if not ok:
        raise HTTPException(404, "no assistant message to rate")
    return {"ok": True, "value": req.value}


# ── performance profiling / telemetry ───────────────────────────────────────────
