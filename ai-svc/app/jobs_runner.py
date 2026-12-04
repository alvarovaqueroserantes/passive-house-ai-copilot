"""The runner for work that outlives the turn that started it.

``app/conversations.py`` (S1) gave that work a REGISTER — a ``jobs`` table, five
statuses, an ``output_path`` fence and a retention sweep.  This module is the
half that runs it, and its content is not the status column.  It is the
**serialisation rule**.

──────────────────────────────────────────────────────────────────────────────
WHY THIS EXISTS: the one-slot LRU, measured
──────────────────────────────────────────────────────────────────────────────
``phpp_brain.get_session`` evicts BEFORE it compiles::

    with _lock:
        while len(_sessions) >= _MAX_SESSIONS:
            _sessions.popitem(last=False)   # evict oldest (LRU)

That ordering is right — it is what keeps the peak at one session plus a
compile's working set instead of two whole sessions, and ``phpp_brain`` records
the OOM kill that warranted it.  But in production ``PLATFORM_PHPP_MAX_SESSIONS=1``,
so the LRU has exactly ONE slot, and it makes a background job that touches a
SECOND workbook into a tax on whatever turn is live.

MEASURED ON THIS MACHINE, on the real 9,730,722-byte
``PHPP_EN_V10.6_Variants_AKTUELL.xlsx`` with ``PLATFORM_PHPP_MAX_SESSIONS=1``
(scratchpad ``m3.py``; ``PLATFORM_DB_PATH`` and ``phpp_graph_store.GRAPHS_DIR``
repointed at a scratch directory first, so nothing was written into
production)::

    1) first get_session in a cold process ............. 70.20 s  (589,838 nodes)
    2) _sessions.popitem(last=False)   <- what a second workbook's get_session does
    3) the live turn's NEXT tool call then pays ........  4.98 s
    4) the same call without the eviction .............   0.0079 s

**4.98 s against 0.0079 s — a 630x penalty on a call the agent loop prices at
2.0 s** (``BRAIN_TOOL_COST_DEFAULT_S``), and sixteen of the twenty-one core
executors reach ``get_session``.  There is no error, no event and no telemetry:
the turn simply becomes slow, and the loop's own deadline arithmetic is wrong
for the rest of it.

So the rule this module enforces is:

    **A compile job and a live turn must not hold two workbooks.**

Generalised to the knob rather than to the production value of the knob: *the
number of DISTINCT workbooks held at any instant may not exceed*
``phpp_brain._MAX_SESSIONS``.  At 1 that is the sentence above; at the laptop
default of 2 a background compile of B may legitimately proceed while a turn
holds A, because two sessions fit.  A rule that hard-codes 1 would be wrong on
every developer machine and would be silently wrong if the knob ever moved.

──────────────────────────────────────────────────────────────────────────────
WHO WAITS, AND THE RESIDUAL — stated, not glossed
──────────────────────────────────────────────────────────────────────────────
The two claimants are asymmetric and the asymmetry is deliberate:

* **A turn never waits.**  It takes its slot unconditionally.  A person is on
  the other end of a stream; making them wait out somebody's 70 s compile to
  protect them from a 5 s recompile is a worse trade in both directions.
* **A job waits.**  It stays ``queued`` — a real, visible, queryable state —
  until taking its workbook would no longer push the distinct-key count over
  capacity.

The residual, because a census already measured that it cannot be closed from
here: a turn that starts *while a job is already compiling* does push the count
over capacity, and the job cannot be revoked (``Future.cancel()`` returns
``False`` while running; ``shutdown(cancel_futures=True)`` blocks 2.16 s and
still returns the value).  This module does not pretend otherwise.  It
**counts** that case — :attr:`SessionSlots.turn_overruns` — and logs it at
WARNING, so an instrument exists for the one shape it cannot prevent.  What it
does remove is the far commoner shape: a job that would have *started* into a
live turn now does not start at all.

``prune_jobs`` and the ``output_path`` fence live in ``conversations``; nothing
in this file constructs a path or deletes a row.

──────────────────────────────────────────────────────────────────────────────
NO ``_connect`` HERE, and that is a hard constraint
──────────────────────────────────────────────────────────────────────────────
``tests/test_sqlite_store.py::test_every_store_is_covered`` does AST discovery
over ``app/*.py`` for a module-level ``def _connect`` and asserts the set
against a seven-row pragma table; ``conftest._isolate_state``'s ``stores``
tuple is six and would leak an eighth store's connection across every test in
the suite.  This module therefore calls into ``conversations`` and opens
nothing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from . import conversations
from .settings import settings

log = logging.getLogger(__name__)


#: Identity of THIS backend process, minted once at import.
#:
#: It is what makes "crashed a previous process" a distinguishable state rather
#: than a guess.  A ``running`` row is either mine (the compile is happening now)
#: or somebody else's (the process that owned it is gone, because there is
#: exactly one backend worker — Qdrant is single-writer and
#: ``PLATFORM_PHPP_MAX_SESSIONS=1`` gives one session slot, both recorded in
#: CLAUDE.md as the reasons the deployment runs one).
#:
#: Deliberately NOT ``os.getpid()``: pids are reused, and a reused pid would make
#: a dead process's abandoned row read as this process's live one — which is
#: precisely the confusion the state exists to end.
RUN_ID = uuid.uuid4().hex

#: Job names this module writes.  ``name`` is what a serialisation rule is stated
#: against (the DDL comment says so), so the strings are constants, not literals
#: sprinkled at call sites.
JOB_GRAPH_COMPILE = "graph_compile"
#: The second job type, and the reason this module's submission half exists.
#: A design search is 30-56 s per exact evaluation against a 600 s turn deadline,
#: so it cannot be a tool call. It runs on the WORKBOOK lane because that lane
#: already serialises on the file's content key — which is exactly the contention
#: a search of the same workbook would otherwise create with a compile.
JOB_DESIGN_SEARCH = "design_search"
JOB_WEB_RESEARCH = "web_research"
JOB_RESEARCH_MISSION = "research_mission"
#: Sleep-time memory consolidation (F7). Deliberately **not** in
#: `job_types.REGISTRY`, on the `agent_turn` precedent: nothing a user asks for
#: by name, so `POST /jobs` must not be able to start one. It is submitted by
#: `cognition.turn_tasks` when a trigger of `DOC 09 §5` fires.
JOB_CONSOLIDATE_MEMORY = "consolidate_memory"
# A full copilot turn can be submitted as a durable job.  Unlike the streaming
# `/ask` request, the HTTP caller only receives this id and may disconnect,
# reconnect and poll it later.
JOB_AGENT_TURN = "agent_turn"
# An observation of a completed durable turn. It is not a user-startable job;
# its envelope is registered before the parent finishes and recovered on boot.
JOB_AGENT_TURN_SHADOW = "agent_turn_shadow"


class JobCancelled(RuntimeError):
    """Raised by a cooperative worker after its owner requested cancellation."""


_CURRENT_JOB = threading.local()
_AFTER_DONE_LOCK = threading.Lock()
_AFTER_DONE: dict[str, dict[str, tuple[Callable[[], Any], str, Optional[str]]]] = {}


def current_job_id() -> Optional[str]:
    """Return the durable job currently executing on this worker thread."""
    return getattr(_CURRENT_JOB, "id", None)


def cancellation_requested(job_id: Optional[str] = None) -> bool:
    """Read cancellation intent from SQLite, not from an in-process flag."""
    jid = job_id or current_job_id()
    if not jid:
        return False
    try:
        row = conversations.get_job(str(jid))
    except Exception as exc:  # noqa: BLE001 — a transient read must not kill work
        log.warning("job %s cancellation check unavailable (%s: %s)",
                    jid, type(exc).__name__, exc)
        return False
    return bool(row and row.get("cancel_requested"))


def checkpoint(job_id: Optional[str] = None, *, progress: Optional[dict] = None,
               detail: Optional[str] = None) -> None:
    """Persist progress and stop a worker at a safe cooperative boundary."""
    jid = job_id or current_job_id()
    if not jid:
        return
    conversations.update_job_progress(jid, progress, detail=detail)
    if cancellation_requested(jid):
        raise JobCancelled("cancel requested by the owner")

#: The two lanes.  Each is ONE worker thread, so the runner's own footprint is
#: bounded and predictable on a 4 vCPU / 8 GB box that already spends ~3.9 GiB on
#: a single session.
#:
#: ``workbook`` is gate-guarded (it is the lane that can evict a live turn);
#: ``housekeeping`` is not, because copying bytes and unlinking blobs do not
#: touch ``phpp_brain._sessions`` at all.  Putting them in ONE lane would make a
#: backup wait behind a 70 s compile for no reason; putting the compile lane at
#: two workers would let two compiles hold two workbooks between themselves and
#: defeat the whole point.
LANE_WORKBOOK = "workbook"
LANE_HOUSEKEEPING = "housekeeping"
LANE_SHADOW = "shadow"
LANES: tuple[str, ...] = (LANE_WORKBOOK, LANE_HOUSEKEEPING, LANE_SHADOW)

#: How long a queued workbook job will wait for its slot before giving up.
#:
#: A cap rather than an unbounded wait: a turn releases its slot in a ``finally``
#: and so should always release, but "should always" is how a queue comes to hold
#: an immortal ``queued`` row that blocks every job behind it.  On expiry the job
#: goes ``failed`` with an ``exit_detail`` naming the slot — ``cancelled`` stays
#: reserved for "the process that ran it is gone", or the four states below stop
#: being four.
JOB_SLOT_WAIT_S = 600.0

#: How long a shutdown waits for work already RUNNING to finish.
#:
#: Sized against the two numbers either side of it: the measured 88 s graph
#: compile it exists to protect, and uvicorn's ``--timeout-graceful-shutdown
#: 100`` in ``infra/ai-svc.Dockerfile``, which is itself inside the compose
#: file's ``stop_grace_period: 120s``.  Each layer must finish before the one
#: outside it loses patience, or the graceful path never runs and the deploy is
#: a SIGKILL wearing a longer timeout.
JOB_SHUTDOWN_DRAIN_S = 90.0

#: ``job_output``'s wait, in milliseconds: the default, and the clamp.
#:
#: 30 s default is the contract's.  The ceiling is 120 s and both bounds are
#: measured rather than picked: a cold ``get_session`` on the real workbook took
#: **70.20 s** on this machine, so a caller that wants to wait for a real compile
#: must be able to ask for more than the default — and 120 s stays well inside
#: the 600 s the proxies in front of this service allow a response to take
#: (``OAUTH2_PROXY_UPSTREAM_TIMEOUT`` in ``infra/docker-compose.prod.yml``,
#: ``read_timeout`` in ``infra/Caddyfile``), which is the outer bound on
#: anything that blocks a response.
WAIT_DEFAULT_MS = 30_000
WAIT_MIN_MS = 0
WAIT_MAX_MS = 120_000

#: How much of a job's output file ``job_output`` will inline.  The rest is
#: named, never silently dropped.
OUTPUT_ECHO_CHARS = 4_000

#: Per job type, where the default is wrong. `OUTPUT_ECHO_CHARS` was sized for
#: `graph_compile`, whose real output on this machine is **282 bytes** — and then
#: a design search inherited it. Measured on a stub whose rows carry only the six
#: fields the search reads (a FLOOR): 7,036 characters against a 4,000 budget,
#: cut mid-object, so the model parsed invalid JSON followed by
#: "… 3036 more characters" and lost `pruned`, `notes` and `method`.
#:
#: THE NUMBER MUST SIT BELOW THE RENDER BUDGET, NOT ABOVE IT. The first value
#: here was 12,000, chosen as "the recalc payload cap (9,000) plus room for the
#: evidence arrays" — which is backwards. `brain` trims the rendered tool message
#: to its own budget afterwards, and anything this function lets through above
#: that is cut there instead, by a trimmer that knows nothing about JSON. Measured
#: end to end: a single-line body of 8,749 characters arrives whole and 8,750
#: arrives as 362. So `_fit_output` never intervened in the 8,750-12,000 band it
#: had created, and the band was exactly where a real search lands.
#:
#: 8,000 leaves headroom under the measured cliff for the "job … done" framing and
#: for the ids block `brain` prepends. Below it, `_fit_output` does the shrinking —
#: which drops whole evidence ARRAYS and says so in `_dropped`, leaving valid JSON
#: — instead of a blind character cut.
OUTPUT_ECHO_BY_JOB: dict[str, int] = {JOB_DESIGN_SEARCH: 8_000}


# ══ the serialisation rule ═════════════════════════════════════════════════════

class SessionSlots:
    """The workbooks currently held, and who may take another.

    One instance, module-global (:data:`slots`).  It mirrors — it does not
    replace — ``phpp_brain._sessions``: the LRU is still the thing that evicts,
    and this object is the thing that stops two claimants from making it.

    Keys are ``phpp_brain._content_key`` values, taken from that function rather
    than re-derived here, so a key in this table and a key in the LRU cannot
    drift apart.  (Cost, measured over 7 runs on the real 9.73 MB workbook:
    median **7.70 ms**, min 7.57, max 7.78 — a sha256 of the file's bytes.  That
    is 0.15% of the 4.98 s recompile it prevents.)
    """

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._held: "dict[str, int]" = {}       # content key -> refcount
        #: Times a TURN took a slot that pushed the distinct-key count over
        #: capacity.  The residual this module cannot prevent; see the header.
        self.turn_overruns = 0
        #: Times a JOB had to wait for a slot, and for how long in total.  The
        #: evidence that the rule is doing something rather than being inert.
        self.job_waits = 0
        self.job_wait_s = 0.0

    # ── capacity is read, never captured ──────────────────────────────────────
    @staticmethod
    def capacity() -> int:
        """``phpp_brain._MAX_SESSIONS``, asked at every decision.

        Read at call time and not at import for the same reason
        ``deps.current_owner`` reads settings per request: the value is an
        environment knob the suite monkeypatches, and a captured copy would
        enforce a rule the LRU is no longer running.  Falls back to 1 — the
        production value, and the strictest — if ``phpp_brain`` cannot be
        imported at all, because a runner that cannot read the capacity must not
        assume the generous answer.
        """
        try:
            from . import phpp_brain
            return max(1, int(getattr(phpp_brain, "_MAX_SESSIONS", 1)))
        except Exception:  # noqa: BLE001 — a runner may not fail on an import
            return 1

    def held_keys(self) -> tuple:
        with self._cv:
            return tuple(sorted(self._held))

    def snapshot(self) -> dict:
        with self._cv:
            return {"capacity": self.capacity(),
                    "held": dict(self._held),
                    "distinct": len(self._held),
                    "turn_overruns": self.turn_overruns,
                    "job_waits": self.job_waits,
                    "job_wait_s": round(self.job_wait_s, 3)}

    # ── the two claimants ─────────────────────────────────────────────────────
    def _release(self, key: str) -> None:
        with self._cv:
            n = self._held.get(key, 0) - 1
            if n > 0:
                self._held[key] = n
            else:
                self._held.pop(key, None)
            self._cv.notify_all()

    def acquire_turn(self, key: str) -> None:
        """Take a slot for a live turn.  NEVER blocks.

        A person is waiting on a stream.  If this pushes the distinct count over
        capacity the turn still proceeds and the overrun is counted and logged —
        an instrument for the residual, not a refusal.
        """
        with self._cv:
            if key not in self._held and len(self._held) >= self.capacity():
                self.turn_overruns += 1
                log.warning(
                    "turn took workbook slot %s over capacity %d (held=%s) — a "
                    "background job is holding another workbook and cannot be "
                    "revoked; this turn or that job will pay a recompile",
                    key[:12], self.capacity(),
                    [k[:12] for k in self._held])
            self._held[key] = self._held.get(key, 0) + 1
            self._cv.notify_all()

    def acquire_job(self, key: str, timeout: float) -> bool:
        """Take a slot for a background job.  Waits; may refuse.

        Granted when the workbook is ALREADY held — a job about the same
        workbook the turn is on cannot evict it, it shares it, and
        ``phpp_brain._inflight`` already makes the two share one compile — or
        when taking it keeps the distinct count within capacity.
        """
        deadline = time.monotonic() + max(0.0, float(timeout))
        waited_from: Optional[float] = None
        with self._cv:
            while True:
                if key in self._held or len(self._held) < self.capacity():
                    self._held[key] = self._held.get(key, 0) + 1
                    if waited_from is not None:
                        self.job_waits += 1
                        self.job_wait_s += time.monotonic() - waited_from
                    return True
                if waited_from is None:
                    waited_from = time.monotonic()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.job_waits += 1
                    self.job_wait_s += time.monotonic() - waited_from
                    return False
                self._cv.wait(min(remaining, 0.5))

    # ── context managers, so a release cannot be forgotten ────────────────────
    class _Held:
        """A lease already taken.  Releasing twice is a no-op, on purpose:
        ``/ask`` releases in a ``finally`` that also runs on a client disconnect,
        and a double release would hand a slot back that was never held."""

        def __init__(self, slots: "SessionSlots", key: Optional[str]) -> None:
            self._slots, self._key = slots, key

        def release(self) -> None:
            key, self._key = self._key, None
            if key is not None:
                self._slots._release(key)

        def __enter__(self) -> "SessionSlots._Held":
            return self

        def __exit__(self, *exc: Any) -> None:
            self.release()

    def turn_slot(self, key: Optional[str]) -> "SessionSlots._Held":
        """Hold ``key`` for the duration of a turn.  ``None`` holds nothing.

        The lease is taken HERE, by this call, not on ``__enter__`` — a caller
        that wants a ``try/finally`` rather than a ``with`` (``/ask``'s streaming
        generator already has one) gets the same guarantee from
        :meth:`_Held.release`.

        ``None`` is the honest value for a turn with no workbook attached, which
        CLAUDE.md records as a supported first-class mode and not a degraded one.
        """
        if key:
            self.acquire_turn(key)
            return SessionSlots._Held(self, key)
        return SessionSlots._Held(self, None)

    def reset(self) -> None:
        """Drop every lease and zero the counters.  Tests only.

        Not called by any production path: a lease is released by the ``finally``
        that took it, and a reset that ran in production would let two claimants
        into one slot — the exact thing this class exists to stop.
        """
        with self._cv:
            self._held.clear()
            self.turn_overruns = 0
            self.job_waits = 0
            self.job_wait_s = 0.0
            self._cv.notify_all()


#: The one instance.  Module-global because the LRU it mirrors is module-global.
slots = SessionSlots()


def content_key(file_path: Any) -> Optional[str]:
    """``phpp_brain``'s own cache key for ``file_path``, or ``None``.

    Delegated, never re-implemented: the whole value of the gate is that its keys
    are the LRU's keys.  ``_content_key`` already degrades to a
    ``(path, mtime, size)`` hash for a file it cannot read and raises nothing;
    this wrapper adds one more net, so a runner is never taken down by a key.
    """
    if not file_path:
        return None
    try:
        from . import phpp_brain
        return phpp_brain._content_key(str(file_path))
    except Exception:  # noqa: BLE001
        try:
            return hashlib.sha256(str(file_path).encode("utf-8")).hexdigest()
        except Exception:  # noqa: BLE001
            return None


# ══ the four states ready:false used to collapse ═══════════════════════════════
#
# ``GET /files/graph-status`` answers ``{"ready": false}`` for four situations
# that are nothing like each other, and the client (``Briefing.tsx``,
# ``MAX_POLLS = 200``, and a second copy of the same loop in ``page.tsx``) polls
# that answer for ten minutes before giving up.  Nothing anywhere told it which
# of the four it was in:
#
#   | the situation                              | reported status |
#   |--------------------------------------------|-----------------|
#   | a compile is running, in this process       | ``running``     |
#   | nothing ever started one (no job row)       | ``absent``      |
#   | it started here and raised                  | ``failed``      |
#   | it was running when the process died        | ``cancelled``   |
#
# A fifth exists now because this unit created it: ``queued`` — registered, and
# deliberately NOT started, because a live turn holds a different workbook.
# Before the gate there was nothing to defer, so nothing could be queued.
# ``done`` is the sixth and is the boring one.
#
# ``failed`` and ``cancelled`` are the pair worth defending.  Neither is "the
# compile did not finish"; they are two different facts about WHOSE process
# stopped it, and ``exit_detail`` carries the sentence in both cases — an
# exception for ``failed``, the abandonment for ``cancelled``.  Collapsing them
# would put us back where we started with one fewer excuse.

STATUS_ABSENT = "absent"

#: A ``running`` row the register no longer believes is running (P6.8).
#:
#: NOT a sixth value in the ``jobs.status`` COLUMN — the column keeps its five,
#: and `conversations.JOB_STATUSES` still checks membership on the way in. This
#: is a READ-SIDE verdict: the row still says ``running``, and this word is what
#: a reader is told about it. Making it a stored status would mean writing to a
#: row whose worker may still be alive, which is the one thing "report, never
#: kill" rules out.
STATUS_STUCK = "stuck"


def stuck_for(job: dict) -> Optional[float]:
    """Seconds this ``running`` row has been past the horizon, or ``None``.

    ``None`` for every other status, for a row with no ``started_at`` (a queued
    row has none, and a running row without one cannot be aged), and for a
    horizon of zero or less — which is how the setting is switched off.

    `conversations.JOB_ACTIVE_STATUSES` has carried the definition since jobs
    existed — "a ``running`` row older than the horizon is a STUCK job, and it is
    the only evidence that it is stuck" — and nothing read it. A hung body holds
    the single workbook lane until the process restarts; the register cannot end
    that, but it can stop reporting it as progress.
    """
    if (job or {}).get("status") != conversations.JOB_RUNNING:
        return None
    horizon = float(getattr(settings, "JOB_MAX_RUN_S", 0) or 0)
    if horizon <= 0:
        return None
    started = job.get("started_at")
    if not isinstance(started, (int, float)) or started <= 0:
        return None
    age = time.time() - float(started)
    return age - horizon if age > horizon else None


def _job_matches(job: dict, name: str, key: str) -> bool:
    args = job.get("args") or {}
    return job.get("name") == name and args.get("content_key") == key


def graph_compile_state(file_path: Any, owner: Optional[str] = None) -> dict:
    """What happened to ``file_path``'s graph compile.  Never raises.

    Returns ``{"status", "job_id", "detail", "started_at", "ended_at"}`` where
    ``status`` is one of the six above.  Owner-scoped: the job of a file that is
    not yours is ``absent``, which is the same answer the routes already give for
    the file itself — "it is not yours" and "there is none" must stay
    indistinguishable from outside.
    """
    blank = {"status": STATUS_ABSENT, "job_id": None, "detail": None,
             "started_at": None, "ended_at": None}
    key = content_key(file_path)
    if not key:
        return blank
    try:
        rows = conversations.list_jobs(owner, limit=200)
    except Exception:  # noqa: BLE001 — a status read may not raise
        return blank
    mine = [r for r in rows if _job_matches(r, JOB_GRAPH_COMPILE, key)]
    if not mine:
        return blank
    # ``list_jobs`` is newest-first, so the head is the most recent attempt.  A
    # retried compile must report the retry, not the failure it replaced.
    job = mine[0]
    over = stuck_for(job)
    state = {"status": job["status"], "job_id": job["id"],
             "detail": job.get("exit_detail"),
             "started_at": job.get("started_at"), "ended_at": job.get("ended_at")}
    if over is not None:
        # The ROW stays ``running``; this is what the reader is told about it.
        # `stuck_for_s` is the age past the horizon rather than the total age,
        # because "twelve minutes over" is the number that decides anything and
        # a client that wants the total already has ``started_at``.
        state["status"] = STATUS_STUCK
        state["stuck_for_s"] = round(over, 1)
        if not state["detail"]:
            state["detail"] = (
                f"still running {int(over)} s past the {int(settings.JOB_MAX_RUN_S)} s "
                "horizon. Nothing has cancelled it — a job body that hangs holds "
                "the single workbook lane until the backend restarts.")
    return state


def _orphan_detail(job: dict) -> str:
    """What to write on an active row a dead process left behind.

    THE SENTENCE USED TO ASSERT SOMETHING THAT HAD NOT HAPPENED. Every abandoned
    row received "the backend process that was RUNNING this job (run None) exited
    before it finished" — including rows still ``queued``, which had therefore
    never run, never been handed to a worker, and never acquired a run id. The
    ``run None`` in the text is the giveaway: a queued row has no run id BECAUSE
    nothing ever picked it up.

    Measured before the fix, on a scratch database::

        a QUEUED orphan (never ran) -> status='cancelled'
          exit_detail: 'abandoned: the backend process that was running this job
                        (run None) exited before it finished; …'

    It matters more here than it would elsewhere, because this module's own
    comment calls ``failed`` and ``cancelled`` "the pair worth defending" and
    makes ``exit_detail`` the thing that keeps them from collapsing. A field that
    exists to preserve a distinction must not be filled with a sentence that
    erases one.
    """
    run = str((job.get("args") or {}).get("run_id") or "")[:12]
    if job.get("status") == conversations.JOB_QUEUED:
        return ("abandoned before it started: still queued when the backend "
                "process holding its lane exited; reconciled at startup by run "
                f"{RUN_ID[:12]}. It never ran.")
    return (f"abandoned: the backend process that was running this job "
            f"(run {run or 'unknown'}) exited before it finished; reconciled at "
            f"startup by run {RUN_ID[:12]}")


def reconcile_orphans() -> int:
    """At startup: an active row this process did not write is abandoned work.

    A ``running`` row whose ``run_id`` is not :data:`RUN_ID` was left by a
    process that is gone — killed, OOM-ed, redeployed.  Nothing will ever move
    it, so without this it stays ``running`` for as long as the database lives
    and ``prune_jobs`` deliberately never touches it (S1: "a ``running`` row
    older than the horizon is a STUCK job, and it is the only evidence that it is
    stuck").  That is the right rule for a stuck job and the wrong outcome for a
    dead one; this is what tells the two apart.

    ``cancelled``, not ``failed``: the job did not fail, it was terminated with
    its process, and the two are exactly the distinction the state table above
    exists to keep.  ``exit_detail`` says so in words.

    Safe **because there is one backend worker** — Qdrant is single-writer and
    ``PLATFORM_PHPP_MAX_SESSIONS=1`` gives one session slot (CLAUDE.md).  Under two
    live workers this would cancel the other's running jobs, so if that
    invariant ever changes this function has to change with it.  Never raises;
    returns how many rows it moved.
    """
    moved = 0
    try:
        for active in _active_job_pages():
            for job in active:
                if (job.get("args") or {}).get("run_id") == RUN_ID:
                    continue
                try:
                    if conversations.set_job_status(
                            job["id"], conversations.JOB_CANCELLED,
                            exit_detail=_orphan_detail(job)):
                        moved += 1
                        _dispatch_after_done(job["id"], conversations.JOB_CANCELLED)
                except Exception:  # noqa: BLE001
                    continue
    except Exception as exc:  # noqa: BLE001 — startup may not be blocked
        log.warning("jobs reconcile skipped (%s: %s)", type(exc).__name__, exc)
    if moved:
        log.info("jobs reconcile: %d abandoned job(s) moved to cancelled", moved)
    return moved


def _active_job_pages():
    """Yield all active rows in fixed-size pages without retaining the full set."""
    after = None
    while True:
        page = conversations.active_jobs_page(after=after)
        if not page:
            return
        last = page[-1]
        after = (float(last["started_at"]), str(last["id"]))
        yield page


# ══ the lanes ══════════════════════════════════════════════════════════════════

class _Lane:
    """One queue, one daemon worker, started on first use."""

    def __init__(self, name: str, gated: bool) -> None:
        self.name = name
        self.gated = gated
        self._q: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()
        self._idle = threading.Condition()
        self._inflight = 0
        #: Set by ``quiesce``: stop STARTING work, let running work finish.
        self._closing = threading.Event()

    def submit(self, item: tuple) -> None:
        self._ensure_worker()
        self._q.put(item)

    def _ensure_worker(self) -> None:
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            # daemon=True, like the ``_warm_graph_bg`` thread this replaces: a
            # 70 s compile must not hold interpreter shutdown open, and a job
            # killed at exit is exactly the "crashed a previous process" state
            # ``reconcile_orphans`` above is written to recognise on the way back
            # up.  That is the trade, taken deliberately, with the other half
            # already built.
            self._thread = threading.Thread(
                target=self._run, name=f"platform-jobs-{self.name}", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if self._closing.is_set():
                # Shutting down.  Drop it without touching the row: it stays
                # ``queued``, and ``reconcile_orphans`` on the next boot is the
                # only place that can tell a job whose process is gone from one
                # that is genuinely stuck.  Starting it here would guarantee it
                # is killed halfway instead.
                self._q.task_done()
                continue
            with self._idle:
                self._inflight += 1
            try:
                _execute(item, gated=self.gated)
            except Exception:  # noqa: BLE001 — a lane worker never dies
                log.exception("job lane %s: unhandled error", self.name)
            finally:
                with self._idle:
                    self._inflight -= 1
                    self._idle.notify_all()
                self._q.task_done()

    def quiesce(self, timeout: float) -> bool:
        """Stop starting work; wait for what is running.  True if it finished.

        NOT ``drain``: drain waits for the QUEUE too, which on a lane with a
        backlog means waiting several whole compiles — far past any shutdown
        budget — and every one of those would be started only to be killed. The
        queue is the part a restart can recover; the job in flight is not.
        """
        self._closing.set()
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            with self._idle:
                if self._inflight == 0:
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._idle.wait(min(remaining, 0.05))

    def resume(self) -> None:
        """Undo ``quiesce``.  For tests: production quiesces once, at exit."""
        self._closing.clear()

    def drain(self, timeout: float) -> bool:
        """Block until the queue is empty and nothing is in flight.  Tests."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            with self._idle:
                if self._q.unfinished_tasks == 0 and self._inflight == 0:
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._idle.wait(min(remaining, 0.05))


_lanes: "dict[str, _Lane]" = {
    LANE_WORKBOOK: _Lane(LANE_WORKBOOK, gated=True),
    LANE_HOUSEKEEPING: _Lane(LANE_HOUSEKEEPING, gated=False),
    LANE_SHADOW: _Lane(LANE_SHADOW, gated=False),
}


def _write_output(job: dict, payload: Any) -> None:
    """Write a job's result to the path ``create_job`` already stored.

    The path is not built here — ``conversations.job_output_path`` is the only
    constructor and ``create_job`` called it before the job ran.  It is still
    re-checked with ``is_job_output`` before anything is written, for the reason
    the fence states about ``prune_jobs``: a row is a thing a restore or a
    hand-run UPDATE can put anything into, and a writer that trusts its own table
    is an arbitrary-file writer waiting for one bad row.
    """
    out = job.get("output_path")
    if not out:
        return
    if not conversations.is_job_output(out):
        log.error("job %s: output_path %r is not inside the job-output root — "
                  "nothing written", job.get("id"), out)
        return
    p = Path(str(out))
    p.parent.mkdir(parents=True, exist_ok=True)
    # COMPACT VALUES, ONE LINE PER TOP-LEVEL KEY — and the second half is not
    # cosmetic. `indent=2` spent roughly a third of the model's character budget
    # on whitespace, which is what pushed a design search's `method`, `pruned` and
    # `notes` over the side; fully compact fixed that and broke something worse.
    #
    # MEASURED: `brain._fit_text_parts` trims an over-budget render at the last
    # NEWLINE before the cut (`text.rfind("\n", 0, head_room + 1)`). A fully
    # compact body has exactly one newline — the "job … done" header at index 29 —
    # so the trim landed at 29 and delivered 362 characters of a 12,000-character
    # result: 1 of 268 leaf values, every number gone. The cliff was sharp: a
    # single-line body of 8,749 chars arrived whole, 8,750 arrived as 362.
    #
    # So each top-level key gets its own line. The body stays compact where the
    # bulk is (inside the arrays), and the trimmer has a boundary to cut on, so an
    # over-budget result degrades key by key instead of all at once.
    if isinstance(payload, dict):
        body = "{\n" + ",\n".join(
            json.dumps(str(k), ensure_ascii=False) + ":" +
            json.dumps(v, ensure_ascii=False, default=str, separators=(",", ":"))
            for k, v in payload.items()) + "\n}"
    else:
        body = json.dumps(payload, ensure_ascii=False, default=str,
                          separators=(",", ":"))
    p.write_text(body, encoding="utf-8")


def _fit_output(text: str, budget: int, name: str) -> str:
    """A job's output inside ``budget`` characters, still parseable.

    THE OLD FORM WAS ``text[:budget]``, WHICH CUTS MID-OBJECT. What reached the
    model was invalid JSON followed by "… 3036 more characters" — so a design
    search's result arrived as something the model had to guess at, and the fields
    it lost were the honest ones: `pruned` (what the search refused to measure and
    why), `notes` (the clamp records) and `method` (the sentence that says every
    number here is an exact recalculation).

    So when the payload is a JSON object, the largest EVIDENCE arrays are dropped
    whole and named, rather than the tail being sliced blind. The result stays
    valid JSON, the small honest fields survive, and `_dropped` says exactly what
    is missing and where to read it — which the model can act on and a blind slice
    could not. A non-JSON output (or one that will not shrink far enough) still
    falls back to the slice, because half a log is better than none.
    """
    if len(text) <= budget:
        return text
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        obj = None
    if isinstance(obj, dict):
        dropped: dict[str, int] = {}
        # Largest list-valued keys first — the evidence arrays. Scalars, dicts
        # (`pruned`, `method`) and the `keep` set below are never candidates.
        # `notes` is a LIST, so the first version made it a candidate and dropped
        # it — while the docstring said "scalars and the short dicts (`pruned`,
        # `notes`, `method`) are never candidates". Measured: a 2,136-char payload
        # fitted to 1,200 came back with `notes: []` and `_dropped: {notes: 12}`.
        # `notes` is where the clamp records and the "closest measured" sentence
        # live; it is honesty, not bulk.
        keep = {"notes"}
        sizes = sorted(
            ((k, len(json.dumps(v, ensure_ascii=False, default=str)))
             for k, v in obj.items() if isinstance(v, list) and k not in keep),
            key=lambda kv: -kv[1])
        for k, n in sizes:
            body = json.dumps(obj, ensure_ascii=False, default=str,
                              separators=(",", ":"))
            if len(body) <= budget:
                break
            dropped[k] = len(obj[k])
            obj[k] = []
        if dropped:
            obj["_dropped"] = {
                "arrays": dropped,
                "why": (f"the full result is {len(text)} characters and this echo "
                        f"holds {budget}"),
                # NOT "read it with read_result". `read_result` validates its
                # locator as `sp_` + 32 hex BEFORE touching the filesystem, and a
                # job's output is named `{job_id}.json` — so that instruction
                # could only ever produce "That is not a result locator." The
                # honest sentence says what IS true: the arrays are gone from
                # this echo and are not retrievable from this surface.
                "where": (f"the full object is on disk as {name}; the arrays above "
                          "are NOT retrievable from this tool — do not claim a "
                          "figure that is only in them"),
            }
        body = json.dumps(obj, ensure_ascii=False, default=str,
                          separators=(",", ":"))
        if len(body) <= budget:
            return body
    return (text[:budget] + f"\n… {len(text) - budget} more characters in {name}. "
            "This slice is CUT MID-VALUE and is not parseable JSON — read the "
            "whole object rather than inferring from it.")


def _execute(item: tuple, *, gated: bool) -> None:
    """Run one job: take the slot if the lane is gated, then move the status."""
    job_id, fn, key = item
    if gated and key:
        got = slots.acquire_job(key, JOB_SLOT_WAIT_S)
        if not got:
            # It never started.  ``failed`` with the reason in words — see
            # JOB_SLOT_WAIT_S for why this is not ``cancelled``.
            conversations.set_job_status(
                job_id, conversations.JOB_FAILED,
                exit_detail=(
                    f"never started: waited {JOB_SLOT_WAIT_S:.0f} s for the "
                    f"workbook slot and a different workbook was held "
                    f"throughout (capacity {slots.capacity()})"))
            return
        held = SessionSlots._Held(slots, key)
    else:
        held = SessionSlots._Held(slots, None)

    with held:
        # THE MOVE TO ``running`` IS THE ADMISSION DECISION, not an announcement.
        #
        # This line used to write ``running`` unconditionally, so a job cancelled
        # while it waited in the queue was quietly resurrected and its body ran
        # to completion, reporting ``done``. ``set_job_status`` refuses to move a
        # terminal row now and says so, and a refusal here means somebody
        # cancelled this job between submission and this instant — the one window
        # in which cancelling a job is possible at all.
        #
        # Nothing is re-read to discover it: the UPDATE that would have started
        # the job is the same statement that decides whether it may.
        if not conversations.set_job_status(job_id, conversations.JOB_RUNNING):
            row = conversations.get_job(job_id) or {}
            log.info("job %s not started: it is %s", job_id, row.get("status"))
            return
        job = conversations.get_job(job_id) or {"id": job_id, "output_path": None}
        t0 = time.perf_counter()
        _CURRENT_JOB.id = job_id
        conversations.update_job_progress(job_id, {"phase": "running", "elapsed_s": 0})
        try:
            result = fn()
        except JobCancelled as exc:
            conversations.set_job_status(
                job_id, conversations.JOB_CANCELLED,
                exit_detail=str(exc) or "cancelled cooperatively by its owner")
            _dispatch_after_done(job_id, conversations.JOB_CANCELLED)
            _CURRENT_JOB.id = None
            return
        except Exception as exc:  # noqa: BLE001 — this is the ``failed`` state
            log.warning("job %s failed: %s: %s", job_id, type(exc).__name__, exc)
            conversations.set_job_status(
                job_id, conversations.JOB_FAILED,
                exit_detail=f"{type(exc).__name__}: {exc}")
            _dispatch_after_done(job_id, conversations.JOB_FAILED)
            _CURRENT_JOB.id = None
            return
        elapsed = time.perf_counter() - t0
        try:
            _write_output(job, {"job_id": job_id, "elapsed_s": round(elapsed, 3),
                                "result": result})
        except Exception as exc:  # noqa: BLE001 — the work succeeded
            log.warning("job %s: could not write its output (%s: %s)",
                        job_id, type(exc).__name__, exc)
        conversations.update_job_progress(
            job_id, {"phase": "finished", "elapsed_s": round(elapsed, 3)})
        conversations.set_job_status(
            job_id, conversations.JOB_DONE,
            exit_detail=f"finished in {elapsed:.2f} s")
        _dispatch_after_done(job_id, conversations.JOB_DONE)
        _CURRENT_JOB.id = None


# ══ submission ═════════════════════════════════════════════════════════════════

def submit(name: str, fn: Callable[[], Any], *, owner: str,
           lane: str = LANE_HOUSEKEEPING, workbook_path: Any = None,
           conversation_id: Optional[str] = None,
           args: Optional[dict] = None,
           output_suffix: Optional[str] = None) -> dict:
    """Register a job and hand it to its lane.  Returns the row.

    The ROW IS WRITTEN FIRST, before the work is queued and long before it runs.
    Same durable-intent ordering ``create_job`` documents for ``output_path``:
    a crash between "queued" and "running" has to leave a row that says so,
    never work nobody can account for.

    ``workbook_path`` is what makes a job subject to the serialisation rule.
    ``None`` means "this job does not touch ``phpp_brain._sessions``" — the
    honest value for a backup or a blob sweep, and a lie that would cost 4.98 s
    of somebody's turn if it were told about a compile.
    """
    if lane not in _lanes:
        raise ValueError(f"not a job lane: {lane!r} (one of {LANES})")
    key = content_key(workbook_path) if workbook_path else None
    payload = dict(args or {})
    payload.update({"run_id": RUN_ID, "lane": lane})
    if workbook_path:
        payload["path"] = str(workbook_path)
    if key:
        payload["content_key"] = key
    job = conversations.create_job(
        name=name, owner=owner, conversation_id=conversation_id,
        args=payload, status=conversations.JOB_QUEUED,
        output_suffix=output_suffix)
    _lanes[lane].submit((job["id"], fn, key))
    return job


def _register_after_done(parent_id: str, child_id: str,
                         fn: Callable[[], Any], lane: str,
                         key: Optional[str]) -> None:
    """Keep a persisted child queued until the parent has reached its final state.

    The same lock covers the parent's status read and the dispatch map. Without it,
    completion between those two operations could strand a queued child until the
    next process restart.
    """
    with _AFTER_DONE_LOCK:
        parent = conversations.get_job(parent_id)
        status = (parent or {}).get("status")
        if status in conversations.JOB_ACTIVE_STATUSES:
            _AFTER_DONE.setdefault(parent_id, {})[child_id] = (fn, lane, key)
            return
    if status == conversations.JOB_DONE:
        _lanes[lane].submit((child_id, fn, key))
    else:
        conversations.set_job_status(
            child_id, conversations.JOB_CANCELLED,
            exit_detail="parent turn did not complete; shadow was not run")


def _dispatch_after_done(parent_id: str, status: str) -> None:
    """Dispatch deferred observations only after the parent is terminal in SQLite."""
    with _AFTER_DONE_LOCK:
        pending = _AFTER_DONE.pop(parent_id, {})
    for child_id, (fn, lane, key) in pending.items():
        try:
            child = conversations.get_job(child_id)
            if not child or child["status"] in conversations.JOB_TERMINAL_STATUSES:
                continue
            if status == conversations.JOB_DONE:
                _lanes[lane].submit((child_id, fn, key))
            else:
                conversations.set_job_status(
                    child_id, conversations.JOB_CANCELLED,
                    exit_detail="parent turn did not complete; shadow was not run")
        except Exception:  # noqa: BLE001 — the parent has already completed
            log.exception("deferred job %s could not be dispatched", child_id)


def submit_after_current_job(name: str, fn: Callable[[], Any], *, owner: str,
                             lane: str, conversation_id: Optional[str],
                             args: dict) -> dict:
    """Persist one idempotently named child, then dispatch it after parent DONE.

    The row is durable before the parent completes. The in-process mapping is only
    an accelerator: recovery reconstructs any queued/running child from its args.
    One parent can register one child of each name. A replay of the same parent
    reuses the child row rather than charging the provider twice in a normal run.
    """
    parent_id = current_job_id()
    if not parent_id:
        raise RuntimeError("a deferred job requires a running parent job")
    if lane not in _lanes:
        raise ValueError(f"not a job lane: {lane!r} (one of {LANES})")
    child_id = uuid.uuid5(uuid.NAMESPACE_URL,
                          f"platform-after-done:{parent_id}:{name}").hex
    payload = dict(args)
    payload.update({"after_job_id": parent_id, "run_id": RUN_ID, "lane": lane})
    child = conversations.get_job(child_id)
    if child is None:
        child = conversations.create_job(
            name=name, owner=owner, conversation_id=conversation_id,
            args=payload, job_id=child_id)
    elif (child["name"] != name or child["owner"] != owner.lower()
          or (child["args"] or {}).get("after_job_id") != parent_id):
        raise RuntimeError("deferred job identity collided with another job")
    if child["status"] not in conversations.JOB_TERMINAL_STATUSES:
        _register_after_done(parent_id, child_id, fn, lane, None)
    return child


def enqueue_existing(job: dict, fn: Callable[[], Any], *, lane: str,
                     workbook_path: Any = None) -> bool:
    """Requeue a durable job without creating a second database row."""
    if lane not in _lanes:
        raise ValueError(f"not a job lane: {lane!r} (one of {LANES})")
    key = content_key(workbook_path) if workbook_path else None
    moved = conversations.requeue_job(
        str(job.get("id") or ""), run_id=RUN_ID, lane=lane,
        detail=f"resumed after backend restart by run {RUN_ID[:12]}")
    if not moved:
        return False
    _lanes[lane].submit((job["id"], fn, key))
    return True


def recover_durable_jobs(resolver: Callable[[dict], Optional[tuple]]) -> dict:
    """Resume registered jobs whose previous process disappeared.

    ``resolver`` returns ``(fn, lane, workbook_path)`` for job kinds that have
    enough serialized arguments to be reconstructed. Unknown or legacy closure
    jobs are deliberately left for ``reconcile_orphans`` to mark cancelled; a
    worker must never guess what a Python closure used to do.
    """
    resumed = 0
    unsupported = 0
    # Two bounded passes are load-bearing: ALL children must be registered
    # before ANY recovered parent can finish. Sorting only one 500-row page is
    # insufficient when the child and parent fall on different pages.
    for deferred in (True, False):
        try:
            for rows in _active_job_pages():
                for job in rows:
                    args = job.get("args") or {}
                    parent_id = str(args.get("after_job_id") or "")
                    if bool(parent_id) != deferred or args.get("run_id") == RUN_ID:
                        continue
                    try:
                        resolved = resolver(job)
                    except Exception:  # noqa: BLE001 — one bad row cannot block boot
                        log.exception("could not reconstruct durable job %s", job.get("id"))
                        resolved = None
                    if not resolved:
                        unsupported += 1
                        continue
                    fn, lane, workbook_path = resolved
                    if parent_id:
                        if conversations.requeue_job(
                                job["id"], run_id=RUN_ID, lane=lane,
                                detail=f"resumed after backend restart by run {RUN_ID[:12]}"):
                            key = content_key(workbook_path) if workbook_path else None
                            _register_after_done(parent_id, job["id"], fn, lane, key)
                            resumed += 1
                    elif enqueue_existing(job, fn, lane=lane,
                                          workbook_path=workbook_path):
                        resumed += 1
        except Exception as exc:  # noqa: BLE001 — startup remains available
            log.warning("durable job recovery skipped remaining rows (%s: %s)",
                        type(exc).__name__, exc)
    return {"resumed": resumed, "unsupported": unsupported}


def submit_graph_compile(file_path: Any, *, owner: Optional[str] = None,
                         conversation_id: Optional[str] = None) -> Optional[dict]:
    """Compile ``file_path``'s formula graph in the background.  Never raises.

    This is the adoption of ``main._warm_graph_bg``, which was a ``daemon=True``
    thread whose result was discarded under ``except Exception: pass``, tracked
    by nothing, fired from both upload paths — and polled by the client for ten
    minutes through an endpoint that could only ever say ``ready: false``.

    The owner is READ, not passed: ``conversations.upload_owner`` already knows
    who the file belongs to, and taking it as an argument would have changed
    ``_warm_graph_bg``'s signature, which ``conftest._isolate_state`` and four
    tests in ``test_chunked_upload.py`` bind by name with exactly one positional
    parameter.  A file with no registry row gets ``owner=""`` — the column
    default, which scopes to nobody rather than to everybody.
    """
    path = Path(str(file_path))
    if owner is None:
        owner = _owner_of_upload(path)

    def _compile() -> dict:
        from . import phpp_brain
        session = phpp_brain.get_session(str(path))
        graph = getattr(session, "graph", None)
        return {"path": str(path),
                "node_count": getattr(graph, "node_count", None),
                # Five numbers instead of one. A compile is quoted as "88 s" and
                # every decision about that cost — which pass to cache, whether a
                # deploy made it slower — needs to know which of `reading`,
                # `graph`, `knowledge`, `validations` and `saving` it went to.
                # An empty dict is honest: this job hit the cross-turn store and
                # never compiled.
                "stage_seconds": phpp_brain.compile_timings(str(path))}

    try:
        return submit(JOB_GRAPH_COMPILE, _compile, owner=owner or "",
                      lane=LANE_WORKBOOK, workbook_path=path,
                      conversation_id=conversation_id, output_suffix=".json")
    except Exception as exc:  # noqa: BLE001 — a warm is opportunistic, always was
        log.warning("could not schedule a graph compile for %s (%s: %s)",
                    path.name, type(exc).__name__, exc)
        return None


class DesignSearchRequest(ValueError):
    """A bad design-search REQUEST, carrying both halves of the refusal.

    A ``ValueError`` so `POST /jobs` keeps turning it into a 400 without knowing
    this class exists. The two attributes are for the tool layer, which speaks to a
    model and has always answered in the shape `evidence.error(title, guidance=...)`
    — a short sentence that names what is wrong, and a longer one that says what to
    pass instead. Collapsing that into one string was the first thing consolidating
    the two validators broke, and the split is a real contract: the title is what
    the reader sees on the card.
    """

    def __init__(self, title: str, detail: str):
        super().__init__(f"{title} {detail}".strip())
        self.title = title
        self.detail = detail


def validate_design_search(*, kpi: Any, limit: Any, max_levers: Any = None,
                          levers: Any = None) -> tuple[str, float, int, Optional[tuple[str, ...]]]:
    """The ONE validator for a design-search request. Raises ``ValueError``.

    THERE WERE TWO, AND EVERY REAL REQUEST WENT THROUGH THE WEAK ONE. `job_types`
    refused a NaN limit, refused a non-integer `max_levers` and clamped it to
    1..5; the tool executor did none of that — and `POST /jobs` is not how a design
    search starts. The frontend's only `startJob` is `graph_compile`, and the agent
    goes `toolkit.search_design -> jobs_runner.submit_design_search`, so the strict
    validator guarded a door nobody uses. Measured through the tool: `limit=NaN`
    accepted and started; `max_levers=99` accepted as 99; `max_levers=-4` accepted,
    which makes tier 2's `range(1, min(max_levers, len(useful)) + 1)` EMPTY — so the
    search paid every probe recalculation (30-56 s each) and returned with zero
    attempts and nothing reported as wrong.

    It is called in three places on purpose. `submit_design_search` calls it so a
    bad request cannot start a search even from a caller nobody has written yet —
    that is the safety property, and it must not depend on being remembered. The
    two entry points call it FIRST so they can turn the message into their own
    idiom: a 400 for the route, an `evidence.error` with guidance for the model.
    Validation is pure and idempotent, so calling it twice costs nothing.
    """
    from . import design_search

    name = str(kpi or "").strip()
    if not name:
        raise DesignSearchRequest(
            "No KPI to search towards.",
            "Pass `kpi` — e.g. \"specific_heating_demand\" — and `limit`, the number "
            "it must come under. `check_compliance` names both for a standard.")
    try:
        lim = float(limit)
    except (TypeError, ValueError):
        raise DesignSearchRequest(
            "No limit to search towards.",
            "Pass `limit` as a number. A search without one has no target and would "
            "report the strongest lever rather than the smallest change that is "
            "enough.") from None
    if lim != lim or abs(lim) == float("inf"):
        raise DesignSearchRequest(
            "No limit to search towards.",
            f"`limit` was {limit!r}, which is not a finite number. NaN equals "
            "nothing, so a finished search could never be matched back to the "
            "request that started it and every turn would start another "
            "multi-minute one. Pass the smallest change's target as a real value.")
    if max_levers is None:
        n = 3
    else:
        try:
            n = int(max_levers)
        except (TypeError, ValueError):
            raise DesignSearchRequest(
            "max_levers must be a whole number.",
            "It is how many levers the search may COMBINE, 1 to 5. Omit it for 3."
            ) from None
        # CLAMPED, not refused: 7 is a reasonable thing to ask for and the answer
        # is "5 is the ceiling", not an error. But -4 and 0 are clamped to 1 rather
        # than passed through, because they silently empty tier 2's range.
        n = max(1, min(5, n))
    chosen: Optional[tuple[str, ...]] = None
    if levers:
        # SHAPE FIRST. `[str(l) for l in levers]` raises `TypeError` for an int, a
        # bool or any other non-iterable, and `TypeError` is not `ValueError` — so
        # it escaped `submit_design_search`'s `except ValueError`, breaking the
        # "never raises" contract stated in its own docstring, and reached
        # `POST /jobs` as a 500 instead of a 400. Measured: `levers=5` ->
        # `TypeError: 'int' object is not iterable` out of `submit_design_search`.
        #
        # A string is refused rather than iterated, because iterating one yields
        # CHARACTERS: `levers="n50"` would have become `["n", "5", "0"]` and then
        # failed as three unknown levers, which is a confusing answer to a
        # reasonable mistake.
        if isinstance(levers, (str, bytes)) or not isinstance(levers, (list, tuple, set, frozenset)):
            raise DesignSearchRequest(
                "`levers` must be a list of lever names.",
                f"Got {type(levers).__name__}. Omit it to measure every lever, or "
                "pass a list such as [\"n50\", \"wall_insulation_thickness_mm\"].")
        asked = [str(l) for l in levers if l]
        bad = {l: design_search.EXCLUDED[l] for l in asked if l in design_search.EXCLUDED}
        if bad:
            raise DesignSearchRequest(
                "Those are not design levers.",
                "; ".join(f"{l}: {why}" for l, why in bad.items()))
        unknown = [l for l in asked if l not in design_search.SEARCH_LEVERS
                   and l not in design_search.EXCLUDED]
        if unknown:
            raise DesignSearchRequest(
                f"Unknown lever(s): {', '.join(unknown)}.",
                "This search measures " + ", ".join(design_search.SEARCH_LEVERS)
                + ". Omit `levers` to measure all of them.")
        if asked:
            chosen = tuple(dict.fromkeys(asked))
    return name, lim, n, chosen


def submit_design_search(file_path: Any, *, kpi: str, limit: float,
                         standard: str = "file", owner: Optional[str] = None,
                         conversation_id: Optional[str] = None,
                         max_levers: int = 3,
                         levers: Optional[Any] = None) -> Optional[dict]:
    """Search for the smallest change set that brings ``kpi`` to ``limit``.

    THE WORKBOOK LANE, and that is the whole reason this is not a thread. The lane
    serialises on the file's content key, which is exactly the contention a search
    creates: it holds the single compiled-session slot for minutes, and a
    concurrent compile of the same book would cost both of them a recompile —
    measured at 4.98 s against 0.0079 s for the same call.

    The evaluator is bound HERE rather than inside ``design_search``: that module
    takes it as an argument so its arithmetic can be tested without LibreOffice,
    and this is the one place that decides the real one is
    ``phpp_graph_eval.evaluate_designs``.

    Never raises — a search that cannot be scheduled must not take down the turn
    that asked for it, the same contract ``submit_graph_compile`` has.
    """
    # The safety property, enforced where it cannot be forgotten. Both entry points
    # validate first for a better message; this call is what makes a bad request
    # unable to start a search from a caller nobody has written yet. `None` and not
    # a raise, because the contract one line above is that a search which cannot be
    # scheduled does not take down the turn that asked for it.
    try:
        kpi, limit, max_levers, chosen_levers = validate_design_search(
            kpi=kpi, limit=limit, max_levers=max_levers, levers=levers)
    except (ValueError, TypeError) as exc:
        # `TypeError` too, and not as a formality: the validator builds a list
        # from `levers`, and a non-iterable there used to raise straight through
        # this function — which promises one line above that it never raises. A
        # contract that holds only for the inputs someone thought of is not one.
        log.warning("design search refused for %s: %s", file_path, exc)
        return None

    path = Path(str(file_path))
    if owner is None:
        owner = _owner_of_upload(path)

    def _run() -> dict:
        from . import design_search, phpp_graph_eval as pge

        progress: list[str] = []

        def _evaluate(variants: list[dict]) -> list[dict]:
            return pge.evaluate_designs(path, variants)

        def _options(lever: str) -> list[Any]:
            """The workbook's OWN certified list for this lever, best first.

            Through `toolkit.list_component_options`, not through a second walk of
            `component_select`. Three reasons, and the third is the one that
            matters: the tool ranks by the attribute that actually drives the
            envelope (lowest Uf/Ug, or highest heat-recovery efficiency — it picks
            per lever); it returns only options this file's own data validation
            OFFERS; and it knows the BREAKING SLOTS.
            
            That last one is not a nicety. CLAUDE.md records `Variants!G614` as a
            write slot that made PER "improve" by -99.06 and left three KPIs
            unreadable, and that artefact reached three real answers. A search that
            proposed a component through a broken slot would produce a design whose
            numbers are not this building — and it would look like a win.

            Imported inside the closure, never at module scope: `toolkit` imports
            the harness and `tool_schemas` at import time, and `job_types` imports
            this module, so a module-scope import here would pull that whole graph
            into the request path for every job type.
            """
            try:
                from . import toolkit
                res = toolkit.list_component_options(
                    {"lever": lever}, {"file_path": str(path), "owner": owner or ""})
                data = (res or {}).get("data") or {}
                ranked = data.get("ranked_by_u") or []
                values = [r.get("value") for r in ranked if isinstance(r, dict)]
                values = [v for v in values if v]
                # `ranked_by_u` is the shown page; `options` is the raw list. Fall
                # back only when the ranking is empty, because an UNRANKED first
                # option is an arbitrary one and this search reports its choice.
                return values or [o for o in (data.get("options") or []) if o]
            except Exception:  # noqa: BLE001 — no options is a prune, not a crash
                return []

        def _current(lever: str) -> design_search.Baseline:
            """This workbook's OWN value for a lever, or the reason it has none.

            THE PROBE IS A DELTA AND THIS IS WHAT IT IS A DELTA FROM. Every one of
            these levers takes an ABSOLUTE — `lever_spec` says "Set the wall
            insulation layer's thickness in mm" — so probing a bare `50.0` would
            have set a 175 mm wall to 50 mm and reported the exact recalculation of
            a building nobody asked about. A true number on a false cause.

            IT READS EVERY CELL THE WRITER WRITES, NOT THE FIRST ONE. This function
            used to `return` inside the loop on the first matching row, and the row
            reports `value` for `cells[0]`. Two measured consequences, and neither
            was visible on the reference workbook because both of its wall
            assemblies happen to be 175 mm:

            * **Several assemblies that disagree.** `wall_insulation_thickness_mm`
              matches `Variants!G373` (EW-2, 175) and `U-values!R78` (EW-1, 175),
              and `_write_insulation_thickness` writes ONE absolute into BOTH. On a
              building whose ground-floor wall is 300 mm and whose upper wall is
              175 — the normal case — a probe advertised as "+50 mm" would read
              175, write 225 to both, and THIN the 300 mm assembly by 75 mm. Then
              report the exact recalculation of it. There is no single absolute
              that means "+50 mm" to two different assemblies, so the honest answer
              is to PRUNE and say which assemblies disagree. That is a limitation
              of the lever, not of the search, and the reader is told so.

            * **A blank first cell that is not a blank lever.** `overhang_depth_m`
              is a `column` lever over `Shading!AF23:AF174`; the catalogue reports
              `AF23`, which is EMPTY, while the writer writes every *populated* row
              below it. The old code read `None` and pruned "could not be read" —
              on the cheapest real Passive House move there is, with a reason that
              was simply false. A blank numeric input means ZERO where zero is
              buildable, and `PROBE_FLOOR[lever] == 0.0` is exactly the table that
              says so.
            """
            try:
                from . import phpp_brain
                session = phpp_brain.get_session(str(path))
                graph = getattr(session, "graph", None)
                nodes = (getattr(graph, "nodes", None) or {}) if graph is not None else {}
                found: list[tuple[str, float]] = []
                kinds: set[str] = set()
                cells_seen = 0
                for row in pge.writable_levers(session) or []:
                    if row.get("lever") != lever:
                        continue
                    kinds.add(str(row.get("kind") or ""))
                    targets = list(row.get("cells") or [])
                    if not targets and row.get("coordinate"):
                        targets = [row["coordinate"]]
                    for c in targets:
                        cells_seen += 1
                        v = (nodes.get(c) or {}).get("value")
                        if isinstance(v, bool) or not isinstance(v, (int, float)):
                            continue   # blank, text, or a formula's label
                        found.append((c, float(v)))
            except Exception as exc:  # noqa: BLE001 — unreadable is a prune, not a crash
                return design_search.Baseline(
                    None, f"this workbook's current value for it could not be read ({exc})")

            if not cells_seen:
                return design_search.Baseline(
                    None, "this workbook has no write target for it")

            distinct = sorted({round(v, 6) for _, v in found})
            if len(distinct) == 1:
                return design_search.Baseline(distinct[0])
            if not distinct:
                # EVERY TARGET IS BLANK, AND THAT IS A PRUNE — not a zero.
                #
                # This returned `Baseline(0.0)` wherever `PROBE_FLOOR[lever]` was
                # 0.0, on the reasoning that a blank overhang means no overhang.
                # The reasoning is right about the VALUE and wrong about what the
                # writer then does with it, which is what matters.
                #
                # Measured on the real EN V10.6 workbook:
                #   `Verschattung_Tiefe_Ueberstand` = Shading!AF23:AF174
                #   populated cells in that range: 0 of 152
                #   windows the file actually has:  23
                #   what the writer applies:        "Shading!AF23:AF174 (1 rows)"
                #
                # So the probe reported `overhang_depth_m = 0.3` and put 300 mm of
                # overhang on ONE window out of twenty-three, then measured the
                # KPI change and attributed it to "add 300 mm of overhang". A true
                # number on a false cause — the `wall_u: 0.022` shape, which is the
                # exact defect the delta rewrite existed to end.
                #
                # A `column` lever writes the rows that are POPULATED; with none
                # populated there is no set of rows to write, so the honest answer
                # is that this workbook does not express the lever. Shading stays
                # unmeasured on files like this one, and that is a real limitation
                # stated plainly rather than a measurement of something else.
                return design_search.Baseline(
                    None, f"every cell it writes ({cells_seen}) is empty on this "
                          "workbook, so there is no row for the change to land in "
                          "— the writer applies a column lever to the POPULATED "
                          "rows, and here there are none")

            where = ", ".join(f"{c}={v:g}" for c, v in found[:4])
            more = "" if len(found) <= 4 else f" and {len(found) - 4} more"
            # THE SENTENCE HAS TO MATCH THE LEVER'S WRITE MODEL. "writes ONE
            # absolute into all of them" is true of `scalar`, `column`,
            # `insulation_thickness` and `insulation_lambda`. It is FALSE of
            # `area_scale`, which scales each cell by sqrt(scale) — and on the
            # real workbook that lever's 48 cells hold 6 slightly different values
            # (1, 0.999996, …), so this branch fired and printed a write model the
            # writer does not use. `window_area_scale` never reaches here in
            # practice (`PROBE_IMPLICIT_CURRENT` gives it 1.0 before the reader is
            # asked), but a reason is either true or it is not.
            kind = str(kinds.pop() if len(kinds) == 1 else "")
            how = ("scales every one of them from its own value, so a single "
                   "reading does not describe the change"
                   if kind == "area_scale" else
                   "writes ONE absolute into all of them, so no single number "
                   "means the same change to each")
            return design_search.Baseline(
                None,
                f"this workbook has {len(distinct)} different values for it "
                f"({where}{more}) and the lever {how}")

        result = design_search.search(
            source_path=path, kpi=kpi, limit=limit, standard=standard,
            evaluate=_evaluate, max_levers=max_levers, levers=chosen_levers,
            on_progress=progress.append, options_for=_options,
            current_for=_current)
        out = result.as_dict()
        out["progress"] = progress
        return out

    try:
        return submit(JOB_DESIGN_SEARCH, _run, owner=owner or "",
                      lane=LANE_WORKBOOK, workbook_path=path,
                      conversation_id=conversation_id,
                      args={"kpi": kpi, "limit": limit, "standard": standard,
                            "max_levers": max_levers,
                            "levers": list(chosen_levers) if chosen_levers else None},
                      output_suffix=".json")
    except Exception:  # noqa: BLE001
        log.exception("design search could not be scheduled for %s", path)
        return None


def _owner_of_upload(path: Path) -> str:
    """The owner of the upload whose visible name is ``path``, or ``""``.

    Visible upload names are ``{file_id}_{filename}`` with a 32-hex ``file_id``
    (``phpp_brain._UPLOAD_ID_RE``, ``uploads_store``).  Anything else — a bare
    path, a test fixture — has no registry row and no owner, and ``""`` is the
    value that says so without saying "everybody".

    The id is validated by ``identity.valid_upload_id``, the same predicate every
    route uses, rather than by a fourth spelling of the pattern.  This repository
    has already paid twice for a path component that was not checked against the
    one rule — a ``file_id`` interpolated into a glob, and an unvalidated
    multipart ``filename`` that created a directory tree outside the store.
    """
    try:
        from . import identity
        head = path.name.split("_", 1)[0]
        if not identity.valid_upload_id(head):
            return ""
        return conversations.upload_owner(head) or ""
    except Exception:  # noqa: BLE001
        return ""


# ══ job_output ═════════════════════════════════════════════════════════════════

def clamp_wait_ms(value: Any) -> int:
    """The wait, clamped into ``[WAIT_MIN_MS, WAIT_MAX_MS]``.

    A value that is not a number at all becomes the default rather than zero:
    ``None``, ``""`` and ``"soon"`` all mean "the caller did not choose", and
    turning "did not choose" into "do not wait" is the ``NAME=`` failure
    CLAUDE.md records — an empty value that is not the same as an absent one.
    """
    if value is None:
        return WAIT_DEFAULT_MS
    try:
        ms = int(float(value))
    except (TypeError, ValueError):
        return WAIT_DEFAULT_MS
    return max(WAIT_MIN_MS, min(WAIT_MAX_MS, ms))


def job_output(job_id: str, *, owner: Optional[str] = None,
               timeout_ms: Any = None) -> str:
    """A job's output as text, ALWAYS ending with ``[status: …]``.

    The marker is appended at ONE return point at the bottom of this function
    and every branch above it produces only a body.  That is the difference
    between a contract and a habit: with six branches and one suffix, "always
    ends with the status" is a property of the code's shape, not something each
    new branch has to remember.

    Owner-scoped through ``conversations.get_job(job_id, owner)``: another
    owner's job is ``no_such_job``, the same answer an id that never existed
    gets.  A distinguishable "yours vs. exists" pair leaks the id space, which is
    the ruling ``tests/test_owner_scoping.py`` already carries for every route.
    """
    wait_ms = clamp_wait_ms(timeout_ms)
    job = conversations.get_job(job_id, owner)
    if job is None:
        return _with_status("no such job (or it is not yours)", "no_such_job")

    if job["status"] in conversations.JOB_ACTIVE_STATUSES and wait_ms > 0:
        job = _wait_for_terminal(job_id, owner, wait_ms / 1000.0) or job

    status = job["status"]
    over = stuck_for(job)
    lines = [f"job {job['id']} — {job['name']}"]
    if status in conversations.JOB_ACTIVE_STATUSES:
        lines.append(
            f"still {status} after waiting {wait_ms} ms."
            + (" It is queued behind another workbook: the serialisation rule "
               "will not start it while a live turn holds a different one."
               if status == conversations.JOB_QUEUED else ""))
    if over is not None:
        # Above `exit_detail` on purpose: a running row has none, so this is the
        # only sentence, and when a later read finds one it is about the end of
        # a job this line already said was overdue.
        lines.append(
            f"STUCK: {int(over)} s past the {int(settings.JOB_MAX_RUN_S)} s horizon. "
            "Nothing has cancelled it — the register reports, it does not kill — "
            "and a hung body holds the single workbook lane until the backend "
            "restarts.")
        # The marker follows the VERDICT, not the column, so a caller that only
        # reads the suffix (which is the contract) learns the same thing.
        status = STATUS_STUCK
    if job.get("exit_detail"):
        lines.append(str(job["exit_detail"]))

    out = job.get("output_path")
    if out and conversations.is_job_output(out) and Path(str(out)).exists():
        try:
            text = Path(str(out)).read_text(encoding="utf-8")
        except OSError as exc:
            lines.append(f"(output file could not be read: {exc})")
        else:
            budget = OUTPUT_ECHO_BY_JOB.get(str(job.get("name") or ""),
                                             OUTPUT_ECHO_CHARS)
            lines.append(_fit_output(text, budget, Path(str(out)).name))
    elif out and status == conversations.JOB_DONE:
        lines.append("(this job's output file is gone — retention may have "
                     "swept it; the row is the record that it existed)")

    return _with_status("\n".join(lines), status)


def _with_status(body: str, status: str) -> str:
    """The one place the contract's suffix is produced."""
    return f"{body}\n[status: {status}]"


def _wait_for_terminal(job_id: str, owner: Optional[str],
                       seconds: float) -> Optional[dict]:
    """Poll until the job is terminal or the budget runs out.

    Polling rather than a condition variable, and that is a decision: the row is
    moved by a lane worker in THIS process today, but the register is a database
    and the whole point of the table is that a job outlives the thing that
    started it.  A waiter that only wakes on an in-process signal would answer
    correctly today and silently stop being correct the first time a job is moved
    by anything else.
    """
    deadline = time.monotonic() + max(0.0, seconds)
    job = None
    while True:
        job = conversations.get_job(job_id, owner)
        if job is None or job["status"] in conversations.JOB_TERMINAL_STATUSES:
            return job
        if time.monotonic() >= deadline:
            return job
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))


# ══ test / ops helpers ═════════════════════════════════════════════════════════

def drain(timeout: float = 30.0, lane: Optional[str] = None) -> bool:
    """Block until the named lane (or every lane) is idle.  True if it got there."""
    names = (lane,) if lane else LANES
    deadline = time.monotonic() + max(0.0, float(timeout))
    for nm in names:
        if not _lanes[nm].drain(max(0.0, deadline - time.monotonic())):
            return False
    return True


def quiesce(timeout: float = JOB_SHUTDOWN_DRAIN_S,
             lane: Optional[str] = None) -> bool:
    """Stop starting jobs and wait for the running ones.  True if they finished.

    Called from the app's shutdown, which is the whole point: without it every
    deploy SIGKILLed whatever was running.  A killed compile reconciles to
    ``cancelled`` at the next boot and the user has to ask again, paying the
    same 88 seconds; a killed turn ends with no ``done`` event, so nothing
    persists its ledger.

    Idempotent, never raises, and safe to call when no lane ever started.
    """
    names = (lane,) if lane else LANES
    deadline = time.monotonic() + max(0.0, float(timeout))
    ok = True
    for nm in names:
        try:
            if not _lanes[nm].quiesce(max(0.0, deadline - time.monotonic())):
                ok = False
                log.warning("jobs quiesce: lane %s still running work at the "
                            "deadline; it will be reconciled on the next boot", nm)
        except Exception:  # noqa: BLE001 — shutdown never fails on this
            log.exception("jobs quiesce: lane %s", nm)
            ok = False
    return ok


def resume() -> None:
    """Undo ``quiesce`` on every lane.  For tests."""
    for nm in LANES:
        _lanes[nm].resume()


def stats() -> dict:
    """What the runner is doing right now — for ``/jobs`` and for tests."""
    return {"run_id": RUN_ID,
            "slots": slots.snapshot(),
            "lanes": {nm: {"queued": _lanes[nm]._q.qsize(),
                           "inflight": _lanes[nm]._inflight,
                           "gated": _lanes[nm].gated}
                      for nm in LANES}}
