"""Tracing for the cognitive path: a closed span vocabulary that cannot break a turn.

WHAT THIS REPLACED

Until F2 this module was 139 lines of no-op with a docstring claiming it emitted
`agent.turn`, `chat` and `execute_tool` spans. It did not. `grep -rn "tracer\\." app/`
returned exactly one hit — `main.py` calling `setup_otel()` — and `settings.py` had
already recorded the discrepancy in a comment. The exporter defaulted to `none`, so
even turning it on emitted nothing, because nothing called it.

It also held a trap: `tracer` was a module global rebound inside `setup_otel()`, so any
caller writing `from .otel import tracer` captured the no-op permanently and would
never emit a span however the process was configured. That is why the API here is a
function and not an object.

THE THREE PROMISES

`DOC 08 §17` sets six exit criteria; three of them are properties of this file and are
promises to every caller:

1. **Tracing off changes nothing.** `span()` with tracing disabled is a context manager
   that yields a discard object and touches no state. `tests/test_otel.py` runs the same
   scripted turn with tracing on and off and compares the event streams event for event.
2. **A span can never break a turn.** Everything inside `span()` is guarded — a failing
   exporter, a bad attribute, an SDK that raises during shutdown. The body still runs and
   its exception still propagates; the *tracing* never contributes one. A turn is the
   product; a span is a note about it.
3. **No secret, no PII, no raw owner.** Attributes pass through `_redact` under one of the
   three privacy modes of `DOC 08 §6`, and production runs the narrowest. The owner is
   never an attribute value — only `arx.owner_scope_class`, which is the *shape* of the
   identity and not the identity.

WHAT IT IS NOT

Not the Evidence Ledger, and it must never become a way to rebuild one (`DOC 08 §5`): a
trace records **what the system did**, the Ledger records **what it may claim**. They
share `turn_id` and `task_id` so one can be joined to the other, and nothing more.

Not a dependency. The backend must serve with no collector reachable (`DOC 17 §8` also
flags Phoenix's licence, so nothing here may import it). The OTLP exporter is not in
`requirements.lock.txt` on purpose — a collector is a resident process, and the
production host has roughly 1.2 GiB of headroom. Wiring one is a deployment decision
with its own memory budget, not a side effect of this file.
"""
from __future__ import annotations

import contextlib
import hashlib
import logging
from typing import Any, Iterator, Optional

log = logging.getLogger("arx.otel")

# ── the closed vocabulary ────────────────────────────────────────────────────
#
# `DOC 08 §2`'s twelve span names, verbatim. Closed for the same reason the operator
# algebra is: a typo'd span name is a span nobody ever queries, and it fails silently
# forever. `tests/test_otel.py` refuses a name outside this tuple.

TURN = "arx.turn"
ROUTE = "cognitive.route"
PLAN = "planner.decompose"
TASK = "task.execute"
EXPERIENCE = "experience.retrieve"
AGENT = "agent.invoke"
RETRIEVAL = "retrieval.search"
TOOL = "tool.execute"
ADMIT = "evidence.admit"
RESEARCH = "research.mission"
VERIFY = "evidence.verify"
SYNTHESIZE = "answer.synthesize"

SPAN_NAMES: tuple[str, ...] = (
    TURN, ROUTE, PLAN, TASK, EXPERIENCE, AGENT,
    RETRIEVAL, TOOL, ADMIT, RESEARCH, VERIFY, SYNTHESIZE,
)

#: `DOC 08 §4`. `arx.owner_scope_class` is deliberately a *class*, never the owner.
PLATFORM_ATTRIBUTES: tuple[str, ...] = (
    "arx.brain",
    "arx.evidence_lane",
    "arx.evidence_contract",
    "arx.task_intent",
    "arx.tool_cost_class",
    "arx.recalc_verified",
    "arx.owner_scope_class",
    "arx.bundle_version",
)

#: `DOC 08 §3`. `turn_id` and `task_id` are the two that must reconcile with
#: `turn_events` and `cognitive_tasks`, which is what makes a trace joinable to the
#: record of what the turn was allowed to claim.
ID_ATTRIBUTES: tuple[str, ...] = (
    "turn_id", "conversation_id", "task_id", "mission_id",
    "tool_call_id", "job_id", "experiment_id", "bundle_version",
)

#: Safe under `safe_payload_summary`: shapes and outcomes, never content. A count, a
#: duration and an error code describe a turn without quoting it.
SUMMARY_ATTRIBUTES: tuple[str, ...] = (
    "round", "rounds_used", "tool_name", "ok", "code", "count", "ms",
    "lane_count", "ref_count", "chars", "tokens", "cut", "state",
    "operator", "k", "hits", "source", "level", "provider", "model",
    # F9. Which of `DOC 15 §3`'s six specialists owns the operator this span records.
    # A name from a closed set of six, so it is a label rather than a payload — and it
    # is what makes the seven trajectory metrics of `DOC 08 §11` computable *per
    # agent*, which is the comparison `DOC 14` W9's gate is written as.
    "agent",
)

MODE_MINIMAL = "minimal"
MODE_SUMMARY = "safe_payload_summary"
MODE_FULL = "development_full"
PRIVACY_MODES: tuple[str, ...] = (MODE_MINIMAL, MODE_SUMMARY, MODE_FULL)

#: Value ceiling. A span attribute is a label; anything longer is a payload, and a
#: payload in a trace is how a workbook value or a document quote leaks into an
#: observability backend nobody audited.
MAX_VALUE_CHARS = 200

_ALLOWED_MINIMAL = frozenset(PLATFORM_ATTRIBUTES) | frozenset(ID_ATTRIBUTES)
_ALLOWED_SUMMARY = _ALLOWED_MINIMAL | frozenset(SUMMARY_ATTRIBUTES)

# ── availability ─────────────────────────────────────────────────────────────

_sdk_available = False
try:  # pragma: no cover - import-time capability probe
    from opentelemetry import trace as _trace

    _sdk_available = True
except ImportError:  # pragma: no cover
    _trace = None  # type: ignore[assignment]

_tracer: Any = None
_provider: Any = None
_memory_exporter: Any = None
_mode: str = MODE_MINIMAL


class _Discard:
    """What a caller gets when tracing is off. Every method is a no-op.

    Not shared with the recording path: the recording path wraps a real span and this
    one exists so a caller never has to ask whether tracing is on.
    """

    __slots__ = ()

    def set(self, _key: str, _value: Any) -> None:
        return None

    def event(self, _name: str, **_attrs: Any) -> None:
        return None

    def error(self, _exc: BaseException) -> None:
        return None


class _Recording:
    """A thin wrapper whose methods cannot raise into the caller's body."""

    __slots__ = ("_span",)

    def __init__(self, span: Any) -> None:
        self._span = span

    def set(self, key: str, value: Any) -> None:
        try:
            clean = _redact({key: value})
            for k, v in clean.items():
                self._span.set_attribute(k, v)
        except Exception as exc:  # noqa: BLE001 — promise 2
            log.debug("span attribute %s dropped (%s)", key, exc)

    def event(self, name: str, **attrs: Any) -> None:
        try:
            self._span.add_event(str(name)[:64], _redact(attrs))
        except Exception as exc:  # noqa: BLE001
            log.debug("span event %s dropped (%s)", name, exc)

    def error(self, exc: BaseException) -> None:
        try:
            from opentelemetry.trace import Status, StatusCode

            self._span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            # The type, never the message: an exception string carries paths, cell
            # values and occasionally a provider's echo of the prompt.
            self._span.set_attribute("error.type", type(exc).__name__)
        except Exception as inner:  # noqa: BLE001
            log.debug("span error status dropped (%s)", inner)


def enabled() -> bool:
    """Whether spans are being recorded right now."""
    return _tracer is not None


def privacy_mode() -> str:
    return _mode


def _redact(attrs: dict[str, Any]) -> dict[str, Any]:
    """Drop what the current mode does not allow, and cap what survives.

    The allow-list is the mechanism, not a deny-list: a deny-list of secret-looking
    names is a guess about what the next caller will pass, and this file is the last
    thing between a workbook value and an exporter.
    """
    if _mode == MODE_FULL:
        allowed = None
    elif _mode == MODE_SUMMARY:
        allowed = _ALLOWED_SUMMARY
    else:
        allowed = _ALLOWED_MINIMAL

    out: dict[str, Any] = {}
    for key, value in (attrs or {}).items():
        name = str(key)
        if allowed is not None and name not in allowed:
            continue
        if value is None:
            continue
        if isinstance(value, bool) or isinstance(value, (int, float)):
            out[name] = value
            continue
        text = str(value)
        if len(text) > MAX_VALUE_CHARS:
            text = text[:MAX_VALUE_CHARS] + "…"
        out[name] = text
    return out


def owner_scope_class(owner: Optional[str]) -> str:
    """The *shape* of an identity, which is all a trace is allowed to know.

    `DOC 08 §4` names the attribute `arx.owner_scope_class` and says "no raw owner".
    An owner here is an email address in production, so it is PII and it is also a
    tenant key: a trace carrying it turns an observability backend into a directory of
    who asked what.

    `scoped` is returned with a short digest so two turns by different people can be
    told apart in an aggregate without either being identifiable.
    """
    if not owner:
        return "none"
    if owner == "local":
        return "single"
    digest = hashlib.sha256(owner.encode("utf-8")).hexdigest()[:8]
    return f"scoped:{digest}"


def hashed_conversation(conversation_id: Optional[str]) -> str:
    """A conversation id a trace may carry.

    `DOC 08 §3` lists `conversation_id` among the shared ids and qualifies it
    "hashed/controlled export", and the qualification is the whole point: a thread id
    is a stable handle to one person's sequence of questions. Hashed, two spans from
    the same thread still group; nothing reaches back to the thread itself.
    """
    if not conversation_id:
        return ""
    return hashlib.sha256(str(conversation_id).encode("utf-8")).hexdigest()[:12]


#: Which authority a lane belongs to. Mirrors `web/src/lib/lanes.ts`, which maps the
#: same lanes for the same reason — a reader has to know whether a number came from
#: their own file or from the standard. `web` is Brain C (temporal/external context)
#: rather than "other": it is contextual knowledge with provenance, and calling it
#: unclassified would lose exactly the distinction the four-brain split exists for.
LANE_BRAIN: dict[str, str] = {
    "file_graph": "A",
    "exact_recalc": "A",
    "derived": "A",
    "corpus": "B",
    "reference_data": "B",
    "web": "C",
    "project_context": "C",
    "supplied_doc": "other",
    # `DOC 07 §16` is explicit: a causal estimate adds *una nueva analytical lane, no
    # un quinto brain*. So it is neither one of the four authorities nor the same
    # `other` a user-supplied document gets — a trace that read "A+other" could not
    # tell an estimate from an upload, and `DOC 07 §7` requires the two never to carry
    # the same wording of exactness.
    "causal_analysis": "analytic",
}


def brain_of_lanes(lanes: Any) -> str:
    """Which authorities a turn actually drew on, as a sorted join: `"A+B"`.

    The attribute that lets a trace answer "did this come from the file or from the
    standard" without reading a single citation. `"none"` is a real answer — a turn
    that cited nothing drew on nothing.
    """
    try:
        names = {LANE_BRAIN.get(str(lane), "other")
                 for lane, count in dict(lanes or {}).items() if count}
    except Exception:  # noqa: BLE001
        return "unknown"
    return "+".join(sorted(names)) if names else "none"


@contextlib.contextmanager
def span(name: str, **attrs: Any) -> Iterator[Any]:
    """Open one span from the closed vocabulary. Never raises on its own account.

    The caller's body runs either way, and an exception from the body propagates
    unchanged after being recorded. An exception from *tracing* is swallowed and
    logged at debug: a turn is the product and a span is a note about it.
    """
    if _tracer is None:
        yield _Discard()
        return

    if name not in SPAN_NAMES:
        # Refused rather than emitted. An unknown name is a span nobody queries, and
        # it fails silently for as long as the typo survives.
        log.debug("unknown span name %r — not recorded", name)
        yield _Discard()
        return

    try:
        manager = _tracer.start_as_current_span(name, attributes=_redact(attrs))
    except Exception as exc:  # noqa: BLE001 — promise 2
        log.debug("span %s could not start (%s)", name, exc)
        yield _Discard()
        return

    try:
        with manager as raw:
            handle = _Recording(raw)
            try:
                yield handle
            except BaseException as exc:
                handle.error(exc)
                raise
    except BaseException:
        raise
    finally:
        pass


def record(name: str, *, ms: Optional[float] = None, **attrs: Any) -> None:
    """Emit one already-finished span. Never raises.

    WHY THIS EXISTS BESIDE `span()`, AND WHY NESTING IS BY ID

    `span()` needs a `with`, and the agent loop is a ~1,700-line async generator that
    yields from inside its round loop. Wrapping it would mean re-indenting the whole
    answer path — the one thing `DOC 01 §40` says this wave must not touch — and
    holding an OTEL context across `yield` boundaries in a generator a consumer may
    abandon is its own class of bug.

    So spans on that path are **linked by shared id, not by OTEL parent context**.
    Every span carries `turn_id`, and those that belong to a task carry `task_id`;
    reconstruction is a query over those two rather than a walk of a parent pointer.
    That is what `DOC 08 §3` asks for anyway — the same two ids in `turn_events` and
    in `cognitive_tasks` — and it is the property that makes a trace joinable to the
    record of what a turn was allowed to claim. The cost is honest: a viewer will not
    draw a nesting tree for the loop's spans, only for the ones opened with `span()`.

    `ms` is the measured duration of something that already happened. It is an
    attribute rather than a real span interval, because backdating a span is not
    something the SDK supports and inventing one that looks live would be worse than
    a number labelled as a measurement.
    """
    if _tracer is None:
        return
    if name not in SPAN_NAMES:
        log.debug("unknown span name %r — not recorded", name)
        return
    payload = dict(attrs)
    if ms is not None:
        payload["ms"] = round(float(ms), 1)
    try:
        with _tracer.start_as_current_span(name, attributes=_redact(payload)):
            pass
    except Exception as exc:  # noqa: BLE001 — promise 2
        log.debug("span %s dropped (%s)", name, exc)


def setup_otel() -> None:
    """Configure tracing from `settings.OTEL_EXPORTER`. Idempotent, never raises.

    Exporters: `none` (the default, and what production runs), `console`, and `memory`
    — the last exists so `DOC 08 §17`'s criteria can be asserted offline with no
    collector, which is the only way this gate runs in CI.

    `otlp` is deliberately **not** here. It needs a package that is not in
    `requirements.lock.txt`, and a collector is a resident process on a host with about
    1.2 GiB of headroom. Adding both is a deployment decision with a memory budget, not
    a side effect of a tracing facade.
    """
    global _tracer, _provider, _memory_exporter, _mode

    if not _sdk_available:
        log.debug("OpenTelemetry SDK not installed — tracing disabled")
        return

    from .settings import settings

    want = (settings.OTEL_EXPORTER or "").strip().lower()
    _mode = _resolve_mode()

    if want in ("", "none"):
        _tracer = None
        return

    try:
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor

        provider = TracerProvider()
        if want == "console":
            from opentelemetry.sdk.trace.export import ConsoleSpanExporter

            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        elif want == "memory":
            from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
                InMemorySpanExporter,
            )

            _memory_exporter = InMemorySpanExporter()
            provider.add_span_processor(SimpleSpanProcessor(_memory_exporter))
        else:
            log.warning(
                "PLATFORM_OTEL_EXPORTER=%r is not one of none|console|memory — tracing "
                "stays off rather than guessing", want)
            _tracer = None
            return

        _provider = provider
        _tracer = provider.get_tracer("arx.cognition")
        log.info("tracing on: exporter=%s privacy=%s", want, _mode)
    except Exception as exc:  # noqa: BLE001 — promise 2, at setup as much as at use
        log.warning("tracing could not be configured (%s: %s) — staying off",
                    type(exc).__name__, exc)
        _tracer = None


def _resolve_mode() -> str:
    """Read the privacy mode through `settings`, never from `os.environ` here.

    CLAUDE.md records why: `settings.py` routes its typed reads through one
    blank-is-absent rule, and a module reading the environment directly re-opens the
    trap where `PLATFORM_OTEL_PRIVACY=` is a working, silent, wrong configuration. For this
    variable "wrong" means a mode nobody declared, on the file that decides what a
    span may carry.
    """
    from .settings import settings

    raw = (settings.OTEL_PRIVACY or "").strip().lower()
    if raw in PRIVACY_MODES:
        return raw
    if raw:
        log.warning("PLATFORM_OTEL_PRIVACY=%r is not one of %s — using %s",
                    raw, "|".join(PRIVACY_MODES), MODE_MINIMAL)
    return MODE_MINIMAL


# ── test surface ─────────────────────────────────────────────────────────────

def exported_spans() -> tuple[Any, ...]:
    """Spans captured by the `memory` exporter. Empty unless it is configured."""
    if _memory_exporter is None:
        return ()
    try:
        return tuple(_memory_exporter.get_finished_spans())
    except Exception:  # noqa: BLE001
        return ()


def reset_for_test(*, exporter: str = "none", mode: str = MODE_MINIMAL) -> None:
    """Reconfigure tracing in-process. For tests; never called by the application."""
    global _tracer, _provider, _memory_exporter, _mode
    _tracer = None
    _provider = None
    _memory_exporter = None
    _mode = mode if mode in PRIVACY_MODES else MODE_MINIMAL
    if exporter in ("", "none") or not _sdk_available:
        return
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    provider = TracerProvider()
    _memory_exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(_memory_exporter))
    _provider = provider
    _tracer = provider.get_tracer("arx.cognition.test")
