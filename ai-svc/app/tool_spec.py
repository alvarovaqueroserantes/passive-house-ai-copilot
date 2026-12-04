"""The tool OUTPUT contract: what a tool promises to return, and how it says it.

**Why this module exists — three recorded failures, all the same failure.**
CLAUDE.md records the same defect three times in different clothing:

* ``citable_evidence`` — 33 refs, 7,044 chars — evicting ``results`` from a
  6,000-char cap;
* ``ranked_by_u`` dropped by compaction because 60 option names filled the keep
  budget;
* a 9,009-char write-details block eating the *raised* 9,000-char recalc cap and
  evicting ``results`` a second time.

Every one is a generic character-budget algorithm shredding a dict it does not
understand. A 55-second recalculation that then loses its after-values to a byte
counter is the most expensive bug this platform can have. Only
``evaluate_change`` knows that the heating, load and PER after-values and the
verdict must survive while the 84-name option list must not — and that knowledge
belongs in the tool, not in a counter.

So a tool declares a :class:`ToolSpec`: the schema its payload conforms to, and a
**pure** ``render(args, value) -> str`` that decides what the model sees. The
budgeter in ``app/brain.py`` (``_fit`` / ``_fit_refs`` / ``_fit_list``) stops
being the primary allocator and stays wired as a hard backstop that fires only
when a render overruns.

**The house rule that governs every render.** Numbers come from the engine, never
from the model and never from a render. A render may re-order and it may omit; it
may never compute, round or reformat a figure the engine produced. Put engine
figures on the page through :func:`number_text`, which is the only sanctioned way
here — it round-trips exactly and cannot silently drop a digit.

**Validation is LOG-ONLY in this wave.** A schema violation is logged and the
payload still goes out (:func:`render_output`). The flip to raising
:class:`ToolOutputError` is a separate change after one release, which is why the
exception is declared here and raised nowhere. Two things *do* raise, and neither
is on that path: constructing a malformed :class:`ToolSpec`, and registering a
spec whose ``output_schema`` uses a construct this validator cannot read. Both
happen at import time, so they are red in the fast suite rather than silent in
production — a validator that passes what it cannot read is the shape of gate
this repository has already paid for three times.

**A cut result says so OUTSIDE the render.** A render is authored before
``brain._fit_text`` runs, so no string a render produces can state both how many
rows the producer had and how many survived the cutter. The pre-build survey
measured both halves of that against the real ``_fit_text``: a tail footer is cut
away (lost in 20 of 20 truncating cases) and a head footer survives and then LIES
— on ``sweep_changes`` the render is 81 lines and 30 are delivered, so a surviving
"Showing 81" is false by 51. The producer knows the total; only the cutter knows
the delivery. So a tool that can return less than it found declares a
:attr:`ToolSpec.continuation` instead — a second PURE callable returning the small
descriptor :data:`CONTINUATION_SCHEMA` describes, which the caller allocates as
its own payload key rather than as render text.

Two of its rules are enforced here rather than trusted, because both have already
shipped as defects in this tree: a tool that early-stopped may not state a total
nobody counted (``basis: "early_stopped"`` forces ``total: None``; compare
``harness/graph_tools.py:323``, which emits ``"total": len(hits)`` while line 320
breaks the loop at ``len(hits) >= limit`` — read at the line, that "total" can
never exceed ``limit``: a shown-count wearing the name "total"), and ``next_arg``
may only name an argument the tool actually advertises — so "use offset=13 to
continue" is refused on every tool that does not take an ``offset``.
``tests/test_continuation_contract.py`` tests that RULE per tool, derived from
each tool's own advertised properties, rather than the fleet-wide census that
held while this was written: 0 of 26 advertised schemas had an ``offset`` then,
1 of 27 has one now (``read_result``, which genuinely pages by offset). A rule
survives that change; a census becomes a stale premise and goes red for the wrong
reason.

**``shown`` is what the RENDER EMITTED, and that definition was bought with a
defect.** This contract's first wording said ``shown`` was "how many items the
producer put into the render", and the graph tools implemented it literally, by
measuring the payload. Reproduced on ``trace_cell`` at its advertised default
``max_nodes=60`` with 60 production-shaped node rows (coordinate, value, a
60-character formula, a label)::

    descriptor: {"shown": 61, "total": 61, "basis": "complete", "next_arg": null}
    node rows the page actually carries: 27
    the page's own trailer:  "… 33 more node rows not shown
                              — use depth=1 and one direction to continue"

Every number in that descriptor is internally consistent and every one is wrong,
because the render sheds whole rows against its own body budget
(``tool_specs/graph_and_compare._BODY_BUDGET_CHARS``) BEFORE ``brain._fit_text``
is ever reached — so any figure computed over the rendered string has already lost
the rows it was meant to count. Two definitions of ``shown`` lived in one
contract: the graph module counts what the producer handed the render,
``tool_specs/file_reading`` counts what the render emitted. Only the second is
checkable against the page the model reads, so ``shown`` is now the second,
everywhere, and the first wording is struck.

The callable's signature does NOT change, and the reason is the property that
makes the new definition implementable at all: **a render is pure**
(:func:`assert_pure_render` enforces it), so "what the render emitted" is a
deterministic function of ``(args, value)``, and a continuation holding those two
arguments can compute it. It computes it by sharing the render's own emission
arithmetic — never by counting the payload, which is the mistake this paragraph
exists to prevent.

**``complete`` is the one word that cannot be walked back.** It asserts that
nothing was left out. ``list_component_options`` was measured asserting it over a
page carrying "… 44 more names not shown", for a list of 84 certified glazings
whose own ``window_warning`` says only the names shown in THAT list are safe to
pass to the workbook. A machine-readable seal of approval on a truncated
catalogue is worse than no descriptor at all — so a descriptor claiming
completeness over a page that states it withheld rows is DROPPED
(:func:`continuation_for`), never repaired into something plausible. The fourth
basis ``render_capped`` exists so the honest label for that page is available:
without it, the correction would have to be spelled ``capped_by_limit``, which
replaces a false statement about the render with a false one about the producer.

**No new dependency.** ``ai-svc/requirements.lock.txt`` pins all 71 packages and
the lock is the reproducibility guarantee; the validator below is therefore a
restricted subset written by hand. What it does not understand it *reports*. The
continuation descriptor is checked by that same validator against a schema written
in that same subset: a second validator would be a second definition of "checked".
"""
from __future__ import annotations

import contextlib
import contextvars
import copy
import json
import logging
import math
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable

log = logging.getLogger("arx.tool_spec")

__all__ = [
    "ToolSpec", "ToolSpecError", "ToolOutputError", "RenderResult",
    "ToolCancelled", "CancelToken", "CLOCK", "cancel_scope", "check_cancelled",
    "current_cancel_token", "budget_remaining", "declared_timeouts",
    "PRIMITIVE_TYPES", "SCHEMA_KEYS", "MAX_VIOLATIONS",
    "check_schema", "validate", "validate_against",
    "SpecRegistry", "REGISTRY", "register", "get", "registered_names", "specs",
    "load_specs", "advertised_tool_names", "missing_specs", "unexpected_specs",
    "number_text", "render_output", "presentation_meta_for",
    "CONTINUATION_BASES", "CONTINUATION_SCHEMA", "CONTINUATION_MAX_VALUE_DEPTH",
    "SHED_COUNT_PATTERNS", "page_shed_count",
    "check_continuation", "continuation_for",
    "assert_pure_render", "assert_conforms", "assert_render_matches",
    "assert_pure_continuation", "assert_complete_page_shows_every_row",
]


class ToolSpecError(Exception):
    """A spec is malformed, or its schema is outside the validator's subset.

    Raised at construction and at registration — i.e. at import time — never on
    the payload-validation path.
    """


class ToolOutputError(Exception):
    """Reserved: what a schema violation will raise once validation stops being
    log-only.

    Declared now so the later change has a name to raise and callers a name to
    catch. **Nothing in this wave raises it**, deliberately: a payload that
    violates its schema is still delivered, because a 55 s recalculation must not
    be destroyed by a contract bug in its own description.
    """


# ── the contract ──────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ToolSpec:
    """What one tool promises about its output, and how that output is shown.

    ``parameters`` is the tool's EXISTING OpenAI-format input schema, carried
    unchanged. Touching it is a prompt change and rides the golden-prompt tests,
    not this contract.

    ``output_schema`` describes ``value``: the tool's own structured payload —
    the ``data`` member of the ``{data, evidence, error, guidance}`` envelope
    ``toolkit.dispatch`` returns. Not the envelope, and not the ``citable_evidence``
    block: that block is minted by ``brain._tool_message`` from the ledger's refs
    and stays budgeted by ``_fit_refs``, which already guarantees that a ref's id,
    value and unit are never dropped.

    ``render`` is **pure**: same ``(args, value)`` gives the same string, byte for
    byte. No clock, no randomness, no I/O, no global state, and no mutation of
    ``value`` — :func:`assert_pure_render` is the harness every golden test uses
    to hold that. Purity is what makes a render replayable and reviewable; a
    render that reads the wall clock makes two identical turns disagree for a
    reason nobody can find.

    ``presentation_meta`` is for top-level calls only and is held to the same
    purity rule.

    ``continuation`` is optional, **pure** in exactly the sense ``render`` is, and
    returns ``None`` when the result is complete. It exists because a render cannot
    honestly describe its own truncation (see the module docstring), so the fact
    "you are seeing 30 of 81" travels as a descriptor beside the render rather than
    as text inside it. It is declared LAST so that the 26 specs written before it
    construct unchanged, positionally or by keyword.

    ``timeout_s`` is a **promise the executor must be able to keep**, and it is the
    one field here that says nothing about the payload. Declaring it claims: *while
    I run I read* :func:`check_cancelled` *often enough that a spent budget stops
    me.* :func:`toolkit.dispatch` publishes the budget as a :class:`CancelToken`
    for exactly the tools that declare one; it cannot enforce it, because a caller
    cannot stop a callee that never looks up — measured on this machine,
    ``Future.cancel()`` on a running call returns ``False`` and
    ``shutdown(cancel_futures=True)`` blocked 1.67 s of a 2.0 s call and still
    returned its value (the four-agent census measured 2.16 s for the same). So
    a declaration nobody honours is not a weak timeout; it is a false one, in the
    ``ventilation_hr_efficiency`` shape CLAUDE.md records — accepted, reported
    applied, and wrong. ``tests/test_timeout_declaration.py`` drives every
    declaration past its deadline and is the gate. **No spec declares one today**
    (measured — see that module's header). It is never sent to the model.

    The dicts are carried by reference and must not be mutated: ``parameters``
    goes verbatim onto the wire to an OpenAI-compatible endpoint, where an
    unrecognised key is a 400, not a feature.
    """

    name: str
    parameters: dict
    output_schema: dict
    render: Callable[[dict, Any], str]
    presentation_meta: Callable[[dict, Any], dict] | None = None
    timeout_s: float | None = None
    continuation: Callable[[dict, Any], dict | None] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise ToolSpecError("ToolSpec.name must be a non-empty string")
        if not isinstance(self.parameters, dict):
            raise ToolSpecError(f"{self.name}: parameters must be a dict "
                                f"(got {type(self.parameters).__name__})")
        if not isinstance(self.output_schema, dict):
            raise ToolSpecError(f"{self.name}: output_schema must be a dict "
                                f"(got {type(self.output_schema).__name__})")
        if not callable(self.render):
            raise ToolSpecError(f"{self.name}: render must be callable")
        if self.presentation_meta is not None and not callable(self.presentation_meta):
            raise ToolSpecError(f"{self.name}: presentation_meta must be callable or None")
        if self.continuation is not None and not callable(self.continuation):
            raise ToolSpecError(f"{self.name}: continuation must be callable or None")
        if self.timeout_s is not None:
            if isinstance(self.timeout_s, bool) or not isinstance(self.timeout_s, (int, float)):
                raise ToolSpecError(f"{self.name}: timeout_s must be a number or None")
            if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
                raise ToolSpecError(
                    f"{self.name}: timeout_s must be finite and positive "
                    "— a zero or negative budget cancels a call before it starts")


# ── cancellation: the token the CALLEE reads ──────────────────────────────────
#
# A budget is only real if the thing spending it can be made to stop, and in
# CPython nothing outside a running call can stop it. Measured on this branch
# (`scratchpad/a6/probe_cancel_primitives.py`, reported with this unit):
# ``Future.cancel()`` on a call already running returns ``False``, and
# ``ThreadPoolExecutor.shutdown(cancel_futures=True)`` blocks for the call's whole
# remaining duration and then hands back its value. Both "cancellations" deliver
# the result they claim to have cancelled.
#
# So cancellation here is COOPERATIVE and the direction is inverted: the caller
# publishes a deadline, and the callee is the only party that can act on it. That
# is the whole mechanism —
#
#   * ``toolkit.dispatch`` opens a :func:`cancel_scope` around the executor,
#     carrying the spec's ``timeout_s`` (and carrying **None** when the spec
#     declares none, so a nested call can never inherit an outer tool's deadline);
#   * the executor calls :func:`check_cancelled` inside whatever loop it spends
#     its time in;
#   * that raises :class:`ToolCancelled`, which ``dispatch`` translates into a
#     ``TOOL_TIMEOUT`` refusal.
#
# Nothing here polls on the caller's behalf and nothing here spawns a thread. A
# watchdog raising into another thread (``PyThreadState_SetAsyncExc``) was
# considered and refused: it lands at an arbitrary bytecode boundary, and the
# calls this would guard hold a one-slot session LRU (``PLATFORM_PHPP_MAX_SESSIONS=1``)
# and LibreOffice subprocesses. An interruption that can leave a half-built
# session in the cache is a worse failure than the overrun it prevents.
#
# The contextvar is the carrier because a tool executor is called through
# ``dispatch`` with no cancellation parameter in its signature — **27 executors**
# and **4 call sites** (``brain.py:4996``, ``main.py:3525``,
# ``mcp_server.py:165``, ``harness/eval_runner.py:124``; counted 2026-08-31) would
# have to change together to add one — and because a contextvar is per-thread and
# per-task. That second half is load-bearing rather than decorative: ``brain``
# dispatches through ``_BG_POOL.submit``, so tools run CONCURRENTLY on a thread
# pool, and a module global would have given every in-flight tool the budget of
# whichever one set it last. Measured: two pool workers dispatched at the same
# instant read ``('_p', 11.0)`` and ``('_q', 22.0)`` respectively, and the
# submitting thread's own context was ``None`` throughout.

#: The exception a tool raises when it observes that its budget is spent. It is
#: NOT an error in the tool: it means the tool did exactly what its declaration
#: promised. ``toolkit.dispatch`` catches it before its generic handler, so a
#: cancellation is never reported to the model as "<tool> failed: ..." — the
#: shape that made a failed LibreOffice conversion look like a crash and trip the
#: circuit breaker (CLAUDE.md, the `_ABORT_RE` note).
class ToolCancelled(Exception):
    """Raised by a tool that read its own deadline and stopped.

    ``tool`` and ``elapsed_s`` are carried so the refusal can name both without
    the handler re-deriving either.
    """

    def __init__(self, tool: str, budget_s: float, elapsed_s: float) -> None:
        super().__init__(
            f"{tool} stopped at its declared budget of {budget_s:g}s "
            f"(elapsed {elapsed_s:.3f}s)")
        self.tool = tool
        self.budget_s = budget_s
        self.elapsed_s = elapsed_s


#: The clock every budget is measured on. Named so a test can substitute it in one
#: place and so ``get_clock_info`` can be asserted against it — the two properties
#: this mechanism needs are that it never goes backwards and that it is fine enough
#: to see a short budget expire, and only one of the three stdlib clocks has both
#: on Windows. See :class:`CancelToken` for the measurement.
CLOCK: Callable[[], float] = time.perf_counter


class CancelToken:
    """One tool call's budget, on :data:`CLOCK`.

    Not a dataclass and not frozen: :meth:`check` is on the hot path of any loop
    that adopts it, so this is a plain object with two floats and one method.

    **The clock is** :data:`CLOCK` **=** ``time.perf_counter``, and the choice was
    measured rather than assumed. ``time.time`` is out for the obvious reason: it
    is ``adjustable=True``, so a wall-clock jump backwards during a 55-second
    recalculation would silently extend the budget and one forwards would cancel a
    call that had barely started. ``time.monotonic`` was the first choice here and
    is WRONG ON WINDOWS, which is where this branch is developed —
    ``time.get_clock_info`` on this machine reports it as ``GetTickCount64()`` with
    a resolution of **0.015625 s**, and the smallest tick actually observed over
    2,000 samples was **15 ms** (median 16 ms). ``perf_counter`` is
    ``QueryPerformanceCounter()`` at a resolution of **100 ns**, observed tick
    **99.9 ns** — 156,000x finer — and it is ``monotonic=True, adjustable=False``
    just as ``monotonic`` is, so it keeps the whole property the other was chosen
    for. The defect this cost, found by mutation-testing the gate rather than by
    reading: with ``monotonic``, a token constructed and checked inside the same
    15.6 ms tick reports ``elapsed == 0.0``, so a budget already spent does not
    fire and a tool polling every millisecond sees a stale reading for up to
    15.6 ms.
    """

    __slots__ = ("tool", "budget_s", "started_at")

    def __init__(self, tool: str, budget_s: float,
                 started_at: float | None = None) -> None:
        self.tool = tool
        self.budget_s = float(budget_s)
        self.started_at = CLOCK() if started_at is None else started_at

    def elapsed(self) -> float:
        return CLOCK() - self.started_at

    def remaining(self) -> float:
        """Seconds left. Negative once the budget is spent — deliberately not
        clamped at zero, because "how far past" is the number a report wants."""
        return self.budget_s - self.elapsed()

    def expired(self) -> bool:
        return self.remaining() <= 0.0

    def check(self) -> None:
        """Raise :class:`ToolCancelled` if the budget is spent, else return."""
        elapsed = self.elapsed()
        if elapsed >= self.budget_s:
            raise ToolCancelled(self.tool, self.budget_s, elapsed)

    def __repr__(self) -> str:  # pragma: no cover - diagnostics
        return (f"CancelToken(tool={self.tool!r}, budget_s={self.budget_s!r}, "
                f"remaining={self.remaining():.3f})")


#: The call currently in flight on this thread/task, or ``None``. ``None`` is the
#: normal state: a tool with no declared ``timeout_s`` has no budget, and no budget
#: is not the same fact as an infinite one — :func:`check_cancelled` returns
#: without raising, and a tool that wants to know can ask for the token itself.
_CANCEL: "contextvars.ContextVar[CancelToken | None]" = contextvars.ContextVar(
    "platform_tool_cancel", default=None)


def current_cancel_token() -> CancelToken | None:
    """The token for the tool call in flight, or ``None`` when there is no budget."""
    return _CANCEL.get()


def check_cancelled() -> None:
    """Stop here if this call's budget is spent. A no-op when there is no budget.

    **This is the whole callee-side API.** A tool that declares ``timeout_s`` calls
    it inside the loop where it spends its time — per scanned node, per variant,
    per polled subprocess wait — and does nothing else. It must NOT be called
    inside a ``try/except Exception`` that swallows what it raises: an executor
    whose broad handler eats :class:`ToolCancelled` declares a budget it silently
    does not keep, and the gate in ``tests/test_timeout_declaration.py`` sees that
    as "did not stop", correctly.
    """
    token = _CANCEL.get()
    if token is not None:
        token.check()


def budget_remaining() -> float | None:
    """Seconds left in this call's budget, or ``None`` when there is no budget.

    For the one thing :func:`check_cancelled` cannot express: sizing a blocking
    wait so it cannot outlive the budget it is being spent from.
    """
    token = _CANCEL.get()
    return None if token is None else token.remaining()


@contextlib.contextmanager
def cancel_scope(tool: str, timeout_s: float | None):
    """Publish ``timeout_s`` as this call's budget; yield the token, or ``None``.

    ``timeout_s=None`` installs **None** rather than leaving what was there. That
    is the load-bearing half: without it a tool that declares no budget, called
    inside the dynamic extent of one that does, would silently inherit the other
    tool's deadline and stop for a reason that is not its own.

    The reset is in a ``finally`` and uses the token object ``ContextVar.set``
    returned, so a nested scope restores the exact outer value rather than
    guessing that it was ``None``.
    """
    token = CancelToken(tool, timeout_s) if timeout_s is not None else None
    reset = _CANCEL.set(token)
    try:
        yield token
    finally:
        _CANCEL.reset(reset)


def declared_timeouts() -> dict[str, float]:
    """``{tool name: budget}`` over the registry — every promise currently made.

    The gate iterates this. It is a function rather than a constant because the
    graph specs register under ``PLATFORM_HARNESS_GRAPH_TOOLS`` and a constant computed
    at import would describe one configuration and be read as describing both.
    """
    return {name: spec.timeout_s for name, spec in REGISTRY.all().items()
            if spec.timeout_s is not None}


# ── the restricted JSON-Schema subset ─────────────────────────────────────────
#
# Only what a tool output contract needs. Everything else is REPORTED as
# unsupported rather than ignored: a schema key this validator skips is a field
# nobody checks, dressed as a field somebody checked.

#: The seven JSON types. ``integer`` also satisfies ``number``; ``boolean`` never
#: satisfies either, because Python's ``bool`` is an ``int`` subclass and a
#: ``True`` sitting where a heating demand belongs must not pass as one.
PRIMITIVE_TYPES: frozenset[str] = frozenset({
    "object", "array", "string", "number", "integer", "boolean", "null"})

#: Every schema key the validator understands. ``description`` and ``title`` are
#: annotations and constrain nothing; the rest constrain.
SCHEMA_KEYS: frozenset[str] = frozenset({
    "type", "properties", "required", "items", "enum", "additionalProperties",
    "description", "title"})

#: What to write instead, for the constructs an author is most likely to reach
#: for. An "unsupported" message that does not say what IS supported costs a
#: round of guessing.
_HINTS: dict[str, str] = {
    "nullable": 'put "null" in the type union instead: "type": ["number", "null"]',
    "oneOf": 'use a type union instead: "type": ["string", "number"]',
    "anyOf": 'use a type union instead: "type": ["string", "number"]',
    "allOf": "flatten it — this subset has no schema composition",
    "$ref": "inline the schema; there is no reference resolution here",
    "definitions": "inline the schema; there is no reference resolution here",
    "$defs": "inline the schema; there is no reference resolution here",
    "pattern": "not enforced here; validate the value in the executor instead",
    "format": "not enforced here; validate the value in the executor instead",
    "minimum": "not enforced here; validate the value in the executor instead",
    "maximum": "not enforced here; validate the value in the executor instead",
    "minItems": "not enforced here; validate the value in the executor instead",
    "maxItems": "not enforced here; validate the value in the executor instead",
    "const": 'use a single-member enum: "enum": [value]',
    "default": "a default is an input concept; an output either carries the key or does not",
}

#: How many violations one call reports before it stops storing them. The list
#: goes into ONE log line in this wave, and twenty named paths locate a bug that
#: two thousand only bury. The count keeps running, so the message still says how
#: many there were. (A choice, not a measurement.)
MAX_VIOLATIONS = 20

_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: "the author did not write this key", which is not the same fact as "the author
#: wrote true". An object that FORGOT its properties and one that meant to be open
#: are indistinguishable afterwards, so the open one has to be typed out loud.
_UNSET = object()


def _key_path(path: str, key: Any) -> str:
    if isinstance(key, str) and _PLAIN_KEY.match(key):
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def _type_name(value: Any) -> str:
    """The JSON type of ``value``, or the Python type name when it has none."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        # A tuple serialises as a JSON array and several executors build rows as
        # tuples, so it is an array here. `json.dumps` agrees.
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _size_note(value: Any) -> str:
    """A size, never a value.

    Violations are logged, and a tool payload can carry client data — the
    2026-08-24 cross-tenant read was proven by reading ``"CLIENT NAME: Jane Doe,
    12 Privet Drive"`` out of a workbook. So a violation names the path, the
    expected type and the size, and never echoes the content. The path plus the
    type is what locates the defect; the value adds nothing a developer cannot
    get from the tool itself.
    """
    if isinstance(value, str):
        return f" (length {len(value)})"
    if isinstance(value, (list, tuple)):
        return f" ({len(value)} items)"
    if isinstance(value, dict):
        return f" ({len(value)} keys)"
    return ""


def _declared_types(node: dict) -> tuple[str, ...]:
    raw = node.get("type")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return ()
    return tuple(dict.fromkeys(x for x in raw if isinstance(x, str)))


def _enum_text(enum: list) -> str:
    shown = ", ".join(repr(x) for x in enum[:6])
    return shown if len(enum) <= 6 else f"{shown}, … (+{len(enum) - 6})"


def _schema_problems(node: Any, path: str) -> list[str]:
    """Everything wrong with THIS schema node — not its children.

    Returned as violations rather than raised, so one call reports every problem
    at once and :func:`check_schema` can walk the whole schema.
    """
    if not isinstance(node, dict):
        return [f"schema {path}: expected a schema object, got {_type_name(node)}"]

    out: list[str] = []
    unknown = sorted(set(node) - SCHEMA_KEYS)
    for key in unknown:
        hint = _HINTS.get(key)
        out.append(f"schema {path}: {key!r} is unsupported by this validator"
                   + (f" — {hint}" if hint else
                      f" (supported: {', '.join(sorted(SCHEMA_KEYS))})"))

    # `_UNSET`, not `None`: `{"type": null}` is a typo, and reading it as "the
    # author wrote no type" would let the node through on the strength of a
    # neighbouring `enum`.
    raw_type = node.get("type", _UNSET)
    types: tuple[str, ...] = ()
    if raw_type is _UNSET:
        if "enum" not in node:
            out.append(
                f"schema {path}: neither 'type' nor 'enum' — this validator does not "
                "accept an unconstrained schema, because a schema that constrains "
                "nothing passes everything")
    elif isinstance(raw_type, str) or (isinstance(raw_type, list) and raw_type
                                       and all(isinstance(x, str) for x in raw_type)):
        types = _declared_types(node)
        bad = [t for t in types if t not in PRIMITIVE_TYPES]
        if bad:
            out.append(f"schema {path}: unsupported type name(s) "
                       f"{', '.join(repr(b) for b in bad)} "
                       f"(supported: {', '.join(sorted(PRIMITIVE_TYPES))})")
            types = ()
    else:
        out.append(f"schema {path}: 'type' must be a name or a non-empty list of names")

    props = node.get("properties")
    if props is not None and not isinstance(props, dict):
        out.append(f"schema {path}: 'properties' must be an object")
        props = None
    if props is not None and any(not isinstance(k, str) for k in props):
        out.append(f"schema {path}: every name in 'properties' must be a string")

    declared_extra = node.get("additionalProperties", _UNSET)
    extra: Any = True if declared_extra is _UNSET else declared_extra
    if declared_extra is not _UNSET and not isinstance(extra, (bool, dict)):
        out.append(f"schema {path}: 'additionalProperties' must be true, false or a schema")
        extra = True

    required = node.get("required")
    if required is not None:
        if not isinstance(required, list) or any(not isinstance(x, str) for x in required):
            out.append(f"schema {path}: 'required' must be a list of names")
        elif props is not None and not isinstance(extra, dict):
            undescribed = [x for x in required if x not in props]
            if undescribed:
                out.append(
                    f"schema {path}: 'required' names "
                    f"{', '.join(repr(x) for x in undescribed)}, which 'properties' does "
                    "not describe — a key that must be present and whose type nobody "
                    "stated is required and unvalidated at once")

    items = node.get("items")
    if items is not None and not isinstance(items, dict):
        out.append(f"schema {path}: 'items' must be a schema object")

    if types:
        if "object" in types and props is None and declared_extra is _UNSET:
            out.append(
                f"schema {path}: an object must declare 'properties' or "
                "'additionalProperties' — say 'additionalProperties': true out loud to "
                "mean 'opaque here, deliberately'")
        if "array" in types and items is None:
            out.append(f"schema {path}: an array must declare 'items'")
        if props is not None and "object" not in types:
            out.append(f"schema {path}: 'properties' with no 'object' in {list(types)} "
                       "would constrain nothing")
        if items is not None and "array" not in types:
            out.append(f"schema {path}: 'items' with no 'array' in {list(types)} "
                       "would constrain nothing")

    enum = node.get("enum")
    if enum is not None:
        if not isinstance(enum, list) or not enum:
            out.append(f"schema {path}: 'enum' must be a non-empty list")
        else:
            unscalar = [x for x in enum
                        if not isinstance(x, (str, int, float, bool)) and x is not None]
            if unscalar:
                out.append(f"schema {path}: 'enum' members must be JSON scalars "
                           f"({len(unscalar)} are not)")
            elif types:
                offenders = [x for x in enum if not _satisfies(_type_name(x), types)]
                if offenders:
                    out.append(f"schema {path}: {len(offenders)} 'enum' member(s) cannot "
                               f"satisfy 'type' {list(types)} — one of the two is wrong")
    return out


def _satisfies(actual: str, types: tuple[str, ...]) -> bool:
    if actual in types:
        return True
    # The one widening in the subset: an integer is a number. Never the reverse —
    # 3.0 is not an integer here, because a spec that meant "either" says so.
    return actual == "integer" and "number" in types


def check_schema(schema: Any, path: str = "$") -> list[str]:
    """Every construct in ``schema`` this validator cannot read, by path.

    Empty means the whole schema is inside the subset, so a value checked against
    it was really checked. :meth:`SpecRegistry.register` refuses a spec for which
    this is non-empty.
    """
    out = _schema_problems(schema, path)
    if not isinstance(schema, dict):
        return out
    props = schema.get("properties")
    if isinstance(props, dict):
        for key, sub in props.items():
            out += check_schema(sub, _key_path(path, key))
    items = schema.get("items")
    if items is not None:
        out += check_schema(items, f"{path}[]")
    extra = schema.get("additionalProperties")
    if isinstance(extra, dict):
        out += check_schema(extra, f"{path}[*]")
    return out


class _Violations:
    """A capped collector that keeps counting after it stops storing."""

    def __init__(self, cap: int = MAX_VIOLATIONS) -> None:
        self._cap = cap
        self._kept: list[str] = []
        self.count = 0

    def add(self, message: str) -> None:
        self.count += 1
        if len(self._kept) < self._cap:
            self._kept.append(message)

    def messages(self) -> list[str]:
        if self.count <= len(self._kept):
            return list(self._kept)
        return [*self._kept, f"… (+{self.count - len(self._kept)} more violations; "
                             f"reporting is capped at {self._cap})"]


def _check(schema: Any, value: Any, path: str, out: _Violations) -> None:
    problems = _schema_problems(schema, path)
    if problems:
        # Cannot judge a value under a schema this validator cannot read, and must
        # not pretend otherwise: the node is reported and the value is left
        # unclaimed rather than silently passed.
        for message in problems:
            out.add(message)
        return

    types = _declared_types(schema)
    actual = _type_name(value)
    if types and not _satisfies(actual, types):
        out.add(f"{path}: expected {' or '.join(types)}, got {actual}{_size_note(value)}")
        return

    if isinstance(value, float) and not math.isfinite(value):
        # json.dumps writes NaN / Infinity, which is not JSON and which a strict
        # parser on the wire rejects — so an engine figure that came back
        # non-finite would take the whole tool message down with it.
        out.add(f"{path}: {'nan' if math.isnan(value) else 'infinity'} is not valid JSON")
        return

    enum = schema.get("enum")
    if enum is not None and not any(type(x) is type(value) and x == value for x in enum):
        # The permitted values are authored here, so naming them is safe; the
        # received one is payload and is not echoed (see `_size_note`).
        out.add(f"{path}: not one of the {len(enum)} permitted values "
                f"[{_enum_text(enum)}], got {actual}{_size_note(value)}")
        return

    if actual == "object":
        props = schema.get("properties") or {}
        extra = schema.get("additionalProperties", True)
        for name in schema.get("required") or []:
            if name not in value:
                out.add(f"{_key_path(path, name)}: required property is missing")
        for key, sub_value in value.items():
            if not isinstance(key, str):
                out.add(f"{path}: object key {_type_name(key)} is not a string — "
                        "it cannot be serialised as JSON")
                continue
            sub_schema = props.get(key)
            if sub_schema is not None:
                _check(sub_schema, sub_value, _key_path(path, key), out)
            elif isinstance(extra, dict):
                _check(extra, sub_value, _key_path(path, key), out)
            elif extra is False:
                out.add(f"{_key_path(path, key)}: property is not permitted "
                        "(additionalProperties is false)")
    elif actual == "array":
        items = schema.get("items")
        if isinstance(items, dict):
            for i, element in enumerate(value):
                _check(items, element, f"{path}[{i}]", out)


def validate(spec: ToolSpec, value: Any) -> list[str]:
    """Violations of ``spec.output_schema`` by ``value``. Empty means conforming.

    **LOG-ONLY this wave**: the caller logs and delivers the payload anyway. See
    :func:`render_output`, which is where that policy lives so five renders and
    one wiring cannot each invent their own.
    """
    return validate_against(spec.output_schema, value)


def validate_against(schema: Any, value: Any) -> list[str]:
    """:func:`validate` for a schema with no spec around it."""
    out = _Violations()
    _check(schema, value, "$", out)
    return out.messages()


# ── the registry ──────────────────────────────────────────────────────────────

class SpecRegistry:
    """name -> :class:`ToolSpec`, with the gap derivable rather than hand-typed.

    R1 landed a gate asserting every registered executor is called by some test
    (``tests/test_toolkit_wrappers.py``), derived from ``toolkit.EXECUTORS``
    precisely so that a hand-typed list could not quietly fail to grow. The same
    discipline applies to specs: :meth:`missing` answers "which tools have no
    output contract" from the two registries themselves, so a tool added without
    one is discoverable as a gap and not silently unvalidated.
    """

    def __init__(self, label: str) -> None:
        self._label = label
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        """Add ``spec``. Returns it, so a module can ``SPEC = register(ToolSpec(...))``.

        Raises :class:`ToolSpecError` for a duplicate name or a schema outside the
        subset. Both are import-time facts about the code, red in the fast suite;
        neither is on the payload-validation path.
        """
        if not isinstance(spec, ToolSpec):
            raise ToolSpecError(f"{self._label}: register() takes a ToolSpec, "
                                f"got {type(spec).__name__}")
        existing = self._specs.get(spec.name)
        if existing is not None and existing is not spec:
            # Re-registering the SAME object is a no-op (a module imported twice
            # under two names). Two different specs for one tool is two contracts,
            # and the loser would be decided by import order.
            raise ToolSpecError(
                f"{self._label}: two different specs registered for {spec.name!r}")
        problems = check_schema(spec.output_schema)
        if problems:
            raise ToolSpecError(
                f"{self._label}: {spec.name}'s output_schema uses constructs this "
                "validator cannot read, so every payload it produces would go "
                "unchecked while appearing checked:\n  " + "\n  ".join(problems))
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._specs)

    def all(self) -> dict[str, ToolSpec]:
        """A copy, so a caller cannot register by mutating what it was handed."""
        return dict(self._specs)

    def missing(self, advertised: Iterable[str]) -> list[str]:
        """Advertised tools with no spec — the gap, sorted."""
        return sorted(set(advertised) - set(self._specs))

    def unexpected(self, advertised: Iterable[str]) -> list[str]:
        """Specs for tools nothing advertises — drift the other way, sorted."""
        return sorted(set(self._specs) - set(advertised))

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def __iter__(self):
        return iter(sorted(self._specs))


#: The one live registry. ``app/tool_specs/`` fills it on import.
REGISTRY = SpecRegistry("app.tool_specs")


def register(spec: ToolSpec) -> ToolSpec:
    """Register ``spec`` in the live registry. See :meth:`SpecRegistry.register`."""
    return REGISTRY.register(spec)


def get(name: str) -> ToolSpec | None:
    """The spec for ``name``, or ``None`` — and ``None`` is the gap, not an error."""
    return REGISTRY.get(name)


def registered_names() -> frozenset[str]:
    return REGISTRY.names()


def specs() -> dict[str, ToolSpec]:
    return REGISTRY.all()


def load_specs() -> int:
    """Import ``app.tool_specs`` so the registry is populated. Returns its size.

    Every gap query goes through this first. A gate that reports twenty-six
    missing specs because nobody had imported the package yet is not a gate; it is
    a false alarm that trains people to ignore it.
    """
    from . import tool_specs  # noqa: F401 — importing the package registers every group

    return len(REGISTRY)


def advertised_tool_names() -> frozenset[str]:
    """Every tool that can actually be dispatched, from ``toolkit.EXECUTORS``.

    The executor registry, not ``tool_schemas.TOOLS``: an executor is the thing
    that produces a payload, and the two sets are already pinned equal by
    ``tests/test_wiring_invariants.py``. Asserting it twice would only mean two
    places to correct.

    Imported inside the function on purpose — ``toolkit`` imports this module.
    """
    from . import toolkit

    return frozenset(toolkit.EXECUTORS)


def missing_specs(advertised: Iterable[str] | None = None) -> list[str]:
    """Dispatchable tools with no output contract, sorted. Empty is the goal."""
    load_specs()
    names = advertised_tool_names() if advertised is None else advertised
    return REGISTRY.missing(names)


def unexpected_specs(advertised: Iterable[str] | None = None) -> list[str]:
    """Specs for tools nothing can dispatch, sorted — a renamed or deleted tool."""
    load_specs()
    names = advertised_tool_names() if advertised is None else advertised
    return REGISTRY.unexpected(names)


# ── putting an engine number on the page ──────────────────────────────────────

def number_text(value: int | float) -> str:
    """An engine figure as text, losslessly. The only sanctioned way in a render.

    ``repr`` of a Python float is the shortest string that round-trips to the same
    double, so ``80.9877408`` stays ``80.9877408`` and ``0.30000000000000004``
    keeps its tail. A render must never compute, round or reformat a figure the
    engine produced: rounding in the presentation layer is how a platform whose
    whole promise is "numbers come from the engine" starts lying, and it is
    invisible in review because the rounded number still looks right.

    A non-finite float is returned as ``nan`` / ``inf`` rather than raised on. The
    payload is already flagged by :func:`validate`; a render that raises inside
    ``dispatch`` would turn a completed 55 s recalculation into an error, which
    trades a visibly broken number for a destroyed measurement.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolSpecError(f"number_text takes a number, got {_type_name(value)}")
    if isinstance(value, int):
        return str(value)
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return repr(value)


def _dump(value: Any) -> str:
    """The same serialisation ``brain._dump`` uses, so the backstop sees one shape."""
    return json.dumps(value, ensure_ascii=False, default=str)


@dataclass(frozen=True)
class RenderResult:
    """What :func:`render_output` produced, and what was wrong with it.

    ``violations`` is for telemetry — a per-turn count of schema violations is the
    evidence that decides when validation can stop being log-only. ``render_failed``
    means the fallback dump is what ``text`` holds.
    """

    text: str
    violations: tuple[str, ...]
    render_failed: bool = False


def render_output(spec: ToolSpec, args: dict, value: Any) -> RenderResult:
    """Validate (log-only), then render. Never raises, never loses the payload.

    Three things this centralises, so they cannot be re-decided per tool:

    1. **A violation is logged and delivered anyway.** This wave validates to find
       out how wrong the specs are, not to refuse payloads.
    2. **A render that raises does not destroy the measurement.** It falls back to
       a plain dump of the value — the pre-contract behaviour — and logs with a
       stack. A bug in 26 new renders must not be able to cost a 55 s recalc.
    3. **A render that returns a non-string** is the same class of bug and takes
       the same path.

    The caller still applies ``brain._fit`` to the returned text: the budgeter is
    no longer the primary allocator, but it stays wired as the hard backstop for
    exactly the case where a render overruns its cap.
    """
    violations = tuple(validate(spec, value))
    if violations:
        log.warning("tool_spec: %s output violates its own schema (%d): %s",
                    spec.name, len(violations), "; ".join(violations))
    try:
        text = spec.render(args, value)
    except Exception:  # noqa: BLE001 — a render bug must not cost the measurement
        log.exception("tool_spec: %s render raised; falling back to a plain dump",
                      spec.name)
        return RenderResult(_dump(value), violations, True)
    if not isinstance(text, str):
        log.error("tool_spec: %s render returned %s, not a string; falling back "
                  "to a plain dump", spec.name, type(text).__name__)
        return RenderResult(_dump(value), violations, True)
    return RenderResult(text, violations, False)


def presentation_meta_for(spec: ToolSpec, args: dict, value: Any) -> dict:
    """``spec.presentation_meta(args, value)``, or ``{}`` — top-level calls only.

    Log-only like the rest of this wave: a meta function that raises or returns a
    non-dict yields ``{}`` and a log line. Presentation metadata is a garnish; it
    never justifies failing a call that produced real numbers.
    """
    if spec.presentation_meta is None:
        return {}
    try:
        meta = spec.presentation_meta(args, value)
    except Exception:  # noqa: BLE001 — see the docstring
        log.exception("tool_spec: %s presentation_meta raised; using {}", spec.name)
        return {}
    if not isinstance(meta, dict):
        log.error("tool_spec: %s presentation_meta returned %s, not a dict; using {}",
                  spec.name, type(meta).__name__)
        return {}
    return meta


# ── the continuation descriptor ───────────────────────────────────────────────
#
# "You are seeing 30 of 81, and here is how to ask for the rest" — as data, beside
# the render, never inside it. See the module docstring for why no string authored
# before the cutter runs can say both halves of that sentence.

#: The four ways a result can be shorter than what exists, and they are not
#: interchangeable. ``complete`` — nothing was left out. ``capped_by_limit`` — the
#: producer built the whole set and then sliced it, so it KNOWS the total.
#: ``early_stopped`` — the producer stopped walking before the end (read at the
#: line: ``harness/graph_tools.py:313`` breaks the scan at ``seen > 20_000``, a
#: fraction of the compiled workbook's 592,804 nodes), so it does NOT know the
#: total and is forbidden below from stating one. ``render_capped`` — the producer
#: had every row and the RENDER dropped some, against a body budget of its own
#: that is spent before ``brain._fit_text`` is ever reached.
#:
#: The fourth is not a shade of the second, and the difference is the remedy.
#: ``capped_by_limit`` is answered by raising the tool's ``limit``; a render that
#: is already shedding answers a raised ``limit`` with MORE rows to shed and the
#: same page. So the two must be distinguishable by a model deciding what to do
#: next, and by an operator deciding whether to raise ``limit`` or the render's
#: own budget. Collapsing them would also make the correction for a ``complete``
#: that was measured over a shed page a second false statement — this time about
#: the producer, which sliced nothing.
CONTINUATION_BASES: tuple[str, ...] = ("complete", "capped_by_limit",
                                       "early_stopped", "render_capped")

#: How deep ``next_arg.value`` may nest. Three levels, measured rather than picked:
#: the deepest argument any of the 26 tools advertises is ``sweep_changes.variants``
#: — an array of ``{lever: value}`` objects of scalars. The subset has no ``$ref``,
#: so an unbounded "any JSON value" is not expressible in it, and a node that says
#: "anything" checks nothing while looking checked. Deeper than this is REPORTED,
#: which costs the model a continuation and never its result.
CONTINUATION_MAX_VALUE_DEPTH = 3

_CONT_SCALAR: dict = {
    "type": ["string", "number", "integer", "boolean", "null"],
    "description": "a JSON scalar",
}


def _cont_value_schema(depth: int) -> dict:
    """``next_arg.value`` to ``depth`` levels: scalar, or a container of the next."""
    if depth <= 1:
        return dict(_CONT_SCALAR)
    inner = _cont_value_schema(depth - 1)
    return {
        "type": ["string", "number", "integer", "boolean", "null", "array", "object"],
        "items": inner,
        "additionalProperties": inner,
        "description": f"a JSON value nested at most {depth} levels deep",
    }


#: What a ``continuation`` callable must return when it returns anything at all.
#: ``additionalProperties: false`` on purpose: a key nobody reads is a promise
#: nobody keeps, and this descriptor is small enough that a typo is the likeliest
#: extra key.
CONTINUATION_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    # `total` is required and NULLABLE, which is the whole point: `None` is the
    # explicit "nobody measured this". Omitting the key and writing 0 are both
    # readable as "there are none", and one of them would be a lie.
    "required": ["shown", "total", "basis"],
    "properties": {
        "shown": {"type": "integer",
                  "description": "how many items the RENDER EMITTED onto the page "
                                 "— never how many the producer handed it. See the "
                                 "module docstring: the two differ whenever a render "
                                 "sheds rows against its own budget, and only the "
                                 "first is checkable against what the model reads"},
        "total": {"type": ["integer", "null"],
                  "description": "how many exist; null means NOT KNOWABLE — never a "
                                 "guess, never 0-for-unknown"},
        "basis": {"type": "string", "enum": list(CONTINUATION_BASES),
                  "description": "why the result is the length it is"},
        "scanned": {"type": ["integer", "null"],
                    "description": "how far the producer got before stopping; "
                                   "required iff basis is early_stopped"},
        "next_arg": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["name", "value"],
            "description": "the argument to change to see more, or null",
            "properties": {
                "name": {"type": "string",
                         "description": "MUST be a key of this tool's advertised "
                                        "parameters.properties"},
                "value": _cont_value_schema(CONTINUATION_MAX_VALUE_DEPTH),
            },
        },
    },
}


def _advertised_properties(spec: ToolSpec) -> dict:
    props = (spec.parameters or {}).get("properties")
    return props if isinstance(props, dict) else {}


# ── reading a page's own admission that it withheld rows ──────────────────────
#
# A render that drops rows says so on the page, and it says so in whichever
# wording its own module authored. Five dialects exist in this tree, measured by
# rendering all 97 harvested golden payloads and reading every matched line:
#
#   "… 44 more names not shown — raise `limit` …"     tool_specs/graph_and_compare
#   "… (+2 more)" / "(+3 more slot(s))"               tool_specs/file_reading, change_eval
#   "(+17 row(s) not shown — call check_compliance …)" tool_specs/change_eval
#   "(1 of 6 corpus passages shown; 5 omitted to …)"   tool_specs/compliance
#   "walk truncated: depth 2 showed 24 of 61 (37 omitted)"  tool_specs/file_reading
#
# Every pattern below therefore requires a COUNT bound to the shed syntax — an
# ellipsis, a "(+", or a "; N omitted". That is not fussiness, it is the result of
# a measurement: matching the bare word "omitted" also matches
# "Verification!I37 = 31.49 (TARGET_KPI) (formula omitted, 328 chars)", which
# sheds a FIELD of a row that is on the page, and it refused `complete` on three
# otherwise honest goldens when tried. Matching a bare "N more" also matches an
# ordinary sentence ("the wall has 3 more layers than the roof"), and a workbook
# label is prose this platform does not control.
#
# **This detector is a LOWER BOUND and is used only in that direction.** It can
# fail to recognise a dialect nobody has taught it — "(centre row omitted)" states
# no count and is deliberately unmatched — so its silence is never evidence that a
# page is whole. It is read as "this page ADMITS it withheld rows", which makes
# `complete` refusable; it is never read as "this page withheld nothing", which
# would make `complete` grantable. The check that runs in the other direction
# needs the payload and lives in `assert_complete_page_shows_every_row`.

SHED_COUNT_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"…\s*\(?\+?\s*(\d+)\s+more\b"),
    re.compile(r"[(,]\s*\+\s*(\d+)\s+more\b"),
    re.compile(r"\(\+\s*(\d+)\b[^\n]{0,60}?\bnot shown\b"),
    re.compile(r"[;(]\s*(\d+)\s+omitted\b"),
)


def page_shed_count(page: Any) -> int:
    """How many items ``page`` states it withheld — 0 when it admits to none.

    Per LINE the largest count any pattern finds, summed over lines. The max
    rather than the sum within a line because two patterns can match the same
    note (measured: ``"(+22 more cone row(s) not shown; …)"`` matches two of the
    four) and one note states one count; the sum across lines because two notes on
    two lines are two different lists (measured: ``list_component_options`` sheds
    44 names on one line and 84 attribute rows on the next).

    Returns 0, never ``None``, for a non-string or an empty page: "this page does
    not admit to withholding anything" is the honest reading of both, and it is
    the reading that grants nothing — see the note above on why this is only ever
    used as a lower bound.
    """
    if not isinstance(page, str) or not page:
        return 0
    total = 0
    for line in page.split("\n"):
        counts = [int(m) for pattern in SHED_COUNT_PATTERNS
                  for m in pattern.findall(line)]
        if counts:
            total += max(counts)
    return total


def check_continuation(spec: ToolSpec, descriptor: Any, *,
                       page: str | None = None) -> list[str]:
    """Everything wrong with ``descriptor`` as ``spec``'s continuation. Empty is good.

    ``page`` is the rendered string the descriptor describes. It is optional
    because not every caller has one, and passing it enables the only rule in this
    contract that reads the artefact the model actually sees rather than the
    payload behind it. **A caller that has the page should always pass it** — see
    the module docstring for the ``trace_cell`` measurement that six mutually
    consistent, mutually wrong numbers came from.

    Three passes, in this order, because each cannot read what the one before
    rejected:

    1. :data:`CONTINUATION_SCHEMA`, through the same :func:`validate_against` every
       tool payload goes through;
    2. the rules a JSON Schema in this subset cannot express — and these are the
       ones that matter:

       * ``basis == "early_stopped"`` forces ``total is None`` and a ``scanned``
         count. A producer that stopped walking never counted the rest, and the
         defect this forbids is already in the tree.
       * ``scanned`` is required **iff** ``early_stopped``. The "only if" half is
         enforced too: a scan count on a result that was sliced from a complete set
         describes a walk that did not happen.
       * ``total``, when stated, is at least ``shown``. A total below the count
         already on the page is a shown-count wearing the name "total".
       * ``basis == "complete"`` forces ``total == shown`` and no ``next_arg``.
         Nothing was left out, so there is nothing to continue to.
       * ``basis == "render_capped"`` forbids a ``total`` EQUAL to ``shown``. The
         basis says the render dropped rows; a total equal to what is on the page
         says it dropped none. ``total: null`` stays legal — a render can know it
         cut without the producer having counted what it cut from.
       * ``next_arg.name`` is a key of the tool's advertised
         ``parameters.properties`` — the single rule that stops a descriptor
         naming an argument the tool does not take.

    3. when ``page`` is given, the rule that reads the page instead of the
       payload: **a descriptor may not claim ``complete`` over a page that states
       it withheld rows** (:func:`page_shed_count`). This is the rule that makes
       the defect in the module docstring unshippable rather than merely
       documented, and it is one-directional on purpose — the detector is a lower
       bound, so a silent page proves nothing and grants nothing.

    Deliberately NOT enforced, so nobody re-adds either as an oversight:

    * ``capped_by_limit`` may carry ``total: None``. A producer can know it cut
      without having counted the remainder, and forcing a number there is how a
      guess gets written down.
    * ``render_capped`` is NOT refused when the page admits no shed. That would be
      the symmetric rule and it would be unsound, because
      :func:`page_shed_count` cannot read a dialect nobody taught it — measured:
      ``"(centre row omitted)"`` states no count and is unmatched. Refusing on the
      detector's silence would drop honest descriptors for a wording it failed to
      parse.

    Messages name paths, counts and ARGUMENT names — all authored by the spec —
    and never the payload-derived ``next_arg.value``, for the reason given at
    :func:`_size_note`. The page rule reports only its own count, never a line of
    the page, for the same reason: a page quotes the workbook, and a workbook
    holds client names and addresses.
    """
    problems = validate_against(CONTINUATION_SCHEMA, descriptor)
    if problems:
        return problems

    out: list[str] = []
    shown = descriptor["shown"]
    total = descriptor["total"]
    basis = descriptor["basis"]
    scanned = descriptor.get("scanned")
    next_arg = descriptor.get("next_arg")

    if shown < 0:
        out.append(f"$.shown: {shown} is negative")
    if total is not None and total < 0:
        out.append(f"$.total: {total} is negative")
    if scanned is not None and scanned < 0:
        out.append(f"$.scanned: {scanned} is negative")
    if total is not None and total < shown:
        out.append(f"$.total: {total} is below $.shown {shown} — a total cannot be "
                   "smaller than what is already on the page")

    if basis == "early_stopped":
        if total is not None:
            out.append(f"$.total: basis is 'early_stopped', so the producer never "
                       f"counted the rest and must write null, not {total}")
        if scanned is None:
            out.append("$.scanned: basis is 'early_stopped' and this is how far the "
                       "producer got — 'I stopped' without 'after how much' is not a "
                       "measurement")
    elif scanned is not None:
        out.append(f"$.scanned: {scanned} was given but basis is {basis!r} — a scan "
                   "count belongs to 'early_stopped' only")

    if basis == "complete":
        if total != shown:
            out.append(f"$.total: basis is 'complete', so nothing was left out and "
                       f"total must equal shown ({shown}), not {total}")
        if next_arg is not None:
            out.append("$.next_arg: basis is 'complete', so there is nothing to "
                       "continue to")
        withheld = page_shed_count(page)
        if withheld:
            out.append(
                f"$.basis: 'complete' asserts nothing was left out, but the page "
                f"states it withheld {withheld} item(s). Either shown is counting "
                "what the producer handed the render instead of what the render "
                "emitted, or the basis is 'render_capped'")

    if basis == "render_capped" and total is not None and total == shown:
        out.append(f"$.total: basis is 'render_capped', so the render dropped rows "
                   f"and total ({total}) cannot equal shown ({shown}) — that is "
                   "'complete' with the wrong label")

    if isinstance(next_arg, dict):
        name = next_arg["name"]
        advertised = _advertised_properties(spec)
        if name not in advertised:
            out.append(
                f"$.next_arg.name: {spec.name} does not advertise an argument named "
                f"{name!r}, so the model cannot send it "
                f"(advertised: {', '.join(sorted(advertised)) or 'none'})")
    return out


def continuation_for(spec: ToolSpec, args: dict, value: Any, *,
                     page: str | None = None) -> dict | None:
    """``spec``'s continuation descriptor for this result, or ``None``.

    ``page`` is the render this descriptor describes, and it is what turns the
    ``complete``-over-a-shed-page rule from a documented intention into a refusal.
    **Omitting it no longer skips the check** — the page is re-rendered here
    instead. It used to be optional-and-silently-skipped, and the one production
    caller omitted it, so the rule ran only in a test while the model was handed a
    machine-readable ``complete`` over a page stating it withheld two items.
    Pass it when you have it; that is cheaper and it is the exact bytes delivered.

    **The descriptor is never repaired, only dropped.** Subtracting the page's
    shed count from ``shown`` here would produce a plausible descriptor and would
    hide the defect that produced the wrong one; and it would be arithmetic over
    two numbers whose scopes this module cannot confirm are the same list. The
    render is pure, so the tool CAN compute what it emitted (see the module
    docstring); a tool that does not is a defect to fix at source. Dropping leaves
    the page's own trailer as the only claim about the page, and that claim is
    true.

    ``None`` means one of five things, and on purpose they are the same thing to
    the caller: the tool declares no continuation, the result is complete, the
    callable raised, the descriptor it produced is malformed, or the descriptor
    contradicts the page. **Every failure is logged and returns ``None``** — the
    same log-only policy :func:`render_output` applies to a schema violation, for
    the same reason. A continuation is a note about the result; a bug in the note
    must never be able to cost a 55-second recalculation the result itself.

    The one call site every consumer uses, so that "what is a valid continuation"
    is answered in this module and not re-decided in ``brain``, in a test, and in
    whatever reads the payload next.

    Returns a deep copy: a callable that returns a module-level constant is a
    reasonable thing to write, and a caller that then annotates the descriptor
    would poison every later call. The descriptor is five keys, so the copy is not
    a cost worth reasoning about.
    """
    if spec.continuation is None:
        return None
    try:
        descriptor = spec.continuation(args, value)
    except Exception:  # noqa: BLE001 — a continuation bug must not cost the result
        log.exception("tool_spec: %s continuation raised; the result is delivered "
                      "without one", spec.name)
        return None
    if descriptor is None:
        return None
    if page is None:
        # DERIVED, not skipped. This argument used to default to "no page" and the
        # docstring asked callers to remember it; the sole production caller
        # (`brain._continuation_or_none`) did not, so the rule that forbids a
        # `complete` over a shed page ran in exactly one test and never once in
        # production. A rule enforced by remembering is the failure mode this
        # repository has paid for four times (six routes that forgot `owner`, a
        # deny-by-enumeration guard list, `_uploaded_path` without an owner, and
        # this). The render is PURE and the T1 gate enforces that, so re-rendering
        # here is byte-identical to what the caller holds; measured cost is 21.7 us
        # median and 258 us worst over the 98 continuation-bearing goldens, against
        # tools advertised at 35-60 SECONDS. Cost is not an argument.
        #
        # A caller that already has the page should still pass it -- that is the
        # cheap path, and it is the exact bytes the model was handed.
        try:
            page = spec.render(args, value)
        except Exception:  # noqa: BLE001 — a render bug must not cost the result
            log.exception("tool_spec: %s render raised while deriving the page for "
                          "its continuation; the page check is skipped", spec.name)
            page = None
    problems = check_continuation(spec, descriptor, page=page)
    if problems:
        log.error("tool_spec: %s continuation is malformed (%d) and was dropped; the "
                  "result is delivered without it: %s",
                  spec.name, len(problems), "; ".join(problems))
        return None
    return copy.deepcopy(descriptor)


# ── the purity harness ────────────────────────────────────────────────────────
#
# Used by every group's golden test. It lives beside the contract, not in one test
# module, because five agents write specs in parallel and a harness reinvented
# five times is five different definitions of "pure".
#
# These raise `AssertionError` explicitly rather than using `assert`, which
# `python -O` strips. An assertion that can be turned off by a flag is not one.


def _first_difference(a: Any, b: Any, path: str) -> str | None:
    """Where ``a`` and ``b`` first differ, or ``None``. Order- and type-sensitive.

    Key ORDER counts: a render that re-orders the dict it was handed has mutated
    it, and the next consumer — compaction, the ledger, the persisted copy — sees
    a different payload than the one the executor built.
    """
    if type(a) is not type(b):
        return f"{path}: type changed {type(a).__name__} -> {type(b).__name__}"
    if isinstance(a, float):
        # repr distinguishes nan from nan and -0.0 from 0.0, which `==` does not.
        return None if repr(a) == repr(b) else f"{path}: {a!r} -> {b!r}"
    if isinstance(a, dict):
        if list(a) != list(b):
            return f"{path}: keys changed {list(a)} -> {list(b)}"
        for key in a:
            found = _first_difference(a[key], b[key], _key_path(path, key))
            if found:
                return found
        return None
    if isinstance(a, (list, tuple)):
        if len(a) != len(b):
            return f"{path}: length changed {len(a)} -> {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            found = _first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
        return None
    try:
        same = bool(a == b)
    except Exception:  # noqa: BLE001 — an exotic __eq__ is a difference we cannot clear
        return f"{path}: values are not comparable"
    return None if same else f"{path}: changed"


def _clip(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else f"{text[:limit]}… (+{len(text) - limit} chars)"


def _diff_note(expected: str, got: str) -> str:
    for i, (x, y) in enumerate(zip(expected, got)):
        if x != y:
            lo = max(0, i - 30)
            return (f"first difference at byte {i}\n"
                    f"  expected: …{expected[lo:i + 30]!r}\n"
                    f"  got:      …{got[lo:i + 30]!r}")
    return (f"one is a prefix of the other: expected {len(expected)} bytes, "
            f"got {len(got)}\n  extra: {_clip((got or expected)[min(len(expected), len(got)):])!r}")


def _assert_unmutated(spec: ToolSpec, before_args: Any, args: Any,
                      before_value: Any, value: Any, what: str) -> None:
    for label, before, after in (("value", before_value, value),
                                 ("args", before_args, args)):
        changed = _first_difference(before, after, label)
        if changed:
            raise AssertionError(f"{spec.name}: {what} MUTATED its input — {changed}")


def assert_pure_render(spec: ToolSpec, args: dict, value: Any) -> str:
    """Render three times and prove the render is a function of its arguments.

    Checks, in order:

    * the render returns a ``str``;
    * two calls on the SAME objects are byte-identical (no clock, no counter, no
      state carried between calls);
    * a call on independently-constructed EQUAL objects gives the same bytes —
      which is what catches a memo keyed on ``id(value)`` and any dependence on
      object identity;
    * neither ``value`` nor ``args`` was mutated, compared against a deep snapshot
      taken before the first call, key order included — and checked immediately
      after that first call, because a render that mutates twice restores its
      input and would report itself clean at the end;
    * the same four properties for ``presentation_meta`` when the spec declares
      one.

    Returns the rendered string, so a golden test can go on to assert its content.

    What it cannot catch, stated so nobody assumes otherwise: a dependence on
    something that does not change within one process — ``PYTHONHASHSEED``-varying
    iteration over a ``set``, a module-level cache warmed before the test, a
    locale. Those stay a review obligation.
    """
    before_args = copy.deepcopy(args)
    before_value = copy.deepcopy(value)

    first = spec.render(args, value)
    if not isinstance(first, str):
        raise AssertionError(f"{spec.name}: render returned {type(first).__name__}, "
                             "not a str")
    # Checked HERE, after exactly one call, and not only at the end: a render that
    # mutates its input an even number of times restores it, so a mutation checked
    # after three calls is a mutation that reports itself clean. Measured while
    # writing this harness — a render reversing a dict's key order passed a
    # check placed at the end and fails at this one.
    _assert_unmutated(spec, before_args, args, before_value, value, "render")

    second = spec.render(args, value)
    if first != second:
        raise AssertionError(
            f"{spec.name}: render is not deterministic — two calls on the same "
            f"objects differed.\n{_diff_note(first, second)}")
    third = spec.render(copy.deepcopy(before_args), copy.deepcopy(before_value))
    if first != third:
        raise AssertionError(
            f"{spec.name}: render depends on object identity or on state it kept — "
            "an equal but distinct value rendered differently.\n"
            f"{_diff_note(first, third)}")

    _assert_unmutated(spec, before_args, args, before_value, value, "render")

    if spec.presentation_meta is not None:
        meta_first = spec.presentation_meta(args, value)
        if not isinstance(meta_first, dict):
            raise AssertionError(f"{spec.name}: presentation_meta returned "
                                 f"{type(meta_first).__name__}, not a dict")
        _assert_unmutated(spec, before_args, args, before_value, value,
                          "presentation_meta")
        meta_second = spec.presentation_meta(args, value)
        if _dump(meta_first) != _dump(meta_second):
            raise AssertionError(f"{spec.name}: presentation_meta is not deterministic")
    return first


def assert_pure_continuation(spec: ToolSpec, args: dict, value: Any, *,
                             page: str | None = None) -> dict | None:
    """:func:`assert_pure_render` for the continuation, plus the descriptor's rules.

    ``page`` is forwarded to :func:`check_continuation`, so a golden that hands one
    over also gets the ``complete``-over-a-shed-page rule. Callers that do not
    have the page get every other rule and lose only that one.

    Three calls — two on the same objects, one on independently-constructed equal
    ones — proving the descriptor is a function of ``(args, value)`` and not of the
    clock, a counter, a memo keyed on ``id(value)``, or anything the process
    accumulated. Neither input may be mutated, checked immediately after the first
    call for the reason given in :func:`assert_pure_render`. Then
    :func:`check_continuation`, because a golden continuation that violates its own
    descriptor contract demonstrates nothing.

    Returns the descriptor (possibly ``None``), so a gate can go on to assert its
    contents. Raises :class:`AssertionError`, never :class:`ToolSpecError`: this is
    the test-time half of the pair whose production half
    (:func:`continuation_for`) logs and drops.

    What it cannot catch is what :func:`assert_pure_render` cannot catch — a
    dependence on something that does not vary within one process, ``set``
    iteration under a fixed ``PYTHONHASHSEED`` above all. That one is checked by
    running this under two seeds and comparing, which is a gate's job, not a
    single call's.
    """
    if spec.continuation is None:
        return None

    before_args = copy.deepcopy(args)
    before_value = copy.deepcopy(value)

    first = spec.continuation(args, value)
    if first is not None and not isinstance(first, dict):
        raise AssertionError(f"{spec.name}: continuation returned "
                             f"{type(first).__name__}, not a dict or None")
    _assert_unmutated(spec, before_args, args, before_value, value, "continuation")

    second = spec.continuation(args, value)
    changed = _first_difference(first, second, "continuation")
    if changed:
        raise AssertionError(
            f"{spec.name}: continuation is not deterministic — two calls on the "
            f"same objects differed at {changed}")
    third = spec.continuation(copy.deepcopy(before_args), copy.deepcopy(before_value))
    changed = _first_difference(first, third, "continuation")
    if changed:
        raise AssertionError(
            f"{spec.name}: continuation depends on object identity or on state it "
            f"kept — an equal but distinct value gave a different descriptor at "
            f"{changed}")
    if _dump(first) != _dump(second) or _dump(first) != _dump(third):
        raise AssertionError(f"{spec.name}: continuation is not byte-identical "
                             "across three calls")

    _assert_unmutated(spec, before_args, args, before_value, value, "continuation")

    if first is not None:
        problems = check_continuation(spec, first, page=page)
        if problems:
            raise AssertionError(f"{spec.name}: continuation descriptor violates its "
                                 "own contract:\n  " + "\n  ".join(problems))
    return first


def _string_leaves(obj: Any, out: list[str]) -> list[str]:
    """Every non-blank string a payload row contains, at any depth.

    Numbers are excluded deliberately. ``number_text`` reformats an engine figure
    for the page (``1e-05`` renders as ``0.00001``), so a numeric leaf may be
    genuinely on the page under a spelling this function would not find, and a
    probe that reports a row absent because it could not recognise the row's own
    number would be a false accusation. Strings go through ``_scalar_text``
    unchanged unless they hold a control character, so they are the leaves that
    can be looked for literally.
    """
    if isinstance(obj, str):
        if obj.strip():
            out.append(obj)
    elif isinstance(obj, dict):
        for item in obj.values():
            _string_leaves(item, out)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _string_leaves(item, out)
    return out


def assert_complete_page_shows_every_row(spec: ToolSpec, args: dict, value: Any,
                                         descriptor: Any) -> int:
    """A ``complete`` descriptor's claim, checked against the page and no prose.

    ``complete`` says nothing was left out. So for every list the payload carries
    at its top level, the LAST element must have put something of itself on the
    page — if the last row is missing, the page is not showing the list, whatever
    the descriptor counted. Returns how many lists were checked, so a caller can
    report coverage instead of assuming it.

    **The last element specifically**, because every render in this tree that
    sheds does so from the end: ``_Lines.rows`` emits whole lines until the budget
    is spent and then stops. The first row surviving proves nothing; the last row
    surviving is the property ``complete`` asserts.

    **Only the text that row does not share with its siblings counts as evidence
    it is on the page**, and that restriction was bought by a measurement too. The
    first version accepted any string leaf, and a mutated ``sweep_changes`` whose
    render silently dropped 15 of 21 lines PASSED: the dropped row's leaves
    included the five-character enum ``"exact"``, which every other row also
    carries and which was therefore still on the page. A value shared by every row
    is evidence about the list, never about one member of it.

    **Why this exists beside** :func:`page_shed_count`. That one reads the page's
    own admission and is a lower bound — it cannot see a shed a render did not
    narrate. This one reads the payload and needs no narration at all, which makes
    it exact in the direction that matters. Measured over the 97 harvested golden
    payloads, 33 of which produce a ``complete`` descriptor: **39 top-level lists
    examined, 1 finding** — ``list_component_options``, ``$.options[83]``
    (``"7ud-Certified glazing variant 83"``), on a page stating "… 44 more names
    not shown" while the descriptor read
    ``{"shown": 84, "total": 84, "basis": "complete"}``. Zero false positives at
    that measurement.

    Its two known blind spots, stated so nobody reads a pass as a proof:

    * a row whose every distinctive leaf also appears elsewhere on the page — a
      coordinate that is also the centre cell, say — passes while shed. The check
      errs towards passing, which is the safe direction for a probe that accuses.
    * a row with no string leaf of its own is skipped, and is not counted in the
      returned coverage. That covers a numeric-only row and a row whose every
      string it shares with an earlier one.

    Raises :class:`AssertionError`, like the rest of the harness; it is a
    test-time check and has no production half, because production has the page
    but not a reason to walk the payload again.
    """
    if not isinstance(descriptor, dict) or descriptor.get("basis") != "complete":
        return 0
    if not isinstance(value, dict):
        return 0
    page = spec.render(args, value)
    checked = 0
    for key, rows in value.items():
        if not isinstance(rows, list) or not rows:
            continue
        shared: set[str] = set()
        for earlier in rows[:-1]:
            shared.update(_string_leaves(earlier, []))
        own = [leaf for leaf in _string_leaves(rows[-1], []) if leaf not in shared]
        if not own:
            continue
        checked += 1
        if not any(leaf[:60] in page for leaf in own):
            raise AssertionError(
                f"{spec.name}: the descriptor claims basis 'complete' — nothing "
                f"left out — but the LAST element of $.{key} (a list of "
                f"{len(rows)}) put none of its {len(own)} distinctive text "
                f"field(s) on the rendered page. Either the render sheds rows, in "
                f"which case the basis is 'render_capped' and 'shown' must be what "
                f"the render emitted, or 'shown' is counting the payload instead "
                f"of the page.")
    return checked


def assert_conforms(spec: ToolSpec, value: Any) -> None:
    """The payload satisfies the tool's own output schema.

    A golden payload that violates the contract it is meant to demonstrate proves
    nothing, so every golden test asserts this before it asserts bytes.
    """
    violations = validate(spec, value)
    if violations:
        raise AssertionError(f"{spec.name}: golden payload violates its own "
                             f"output_schema:\n  " + "\n  ".join(violations))


def assert_render_matches(spec: ToolSpec, args: dict, value: Any, expected: str) -> str:
    """The golden assertion: conforming, pure, and byte-for-byte ``expected``.

    ``expected`` is authored in the test, so it is quoted in full on failure —
    unlike a violation message, which is logged in production and therefore never
    echoes payload content.
    """
    assert_conforms(spec, value)
    text = assert_pure_render(spec, args, value)
    if text != expected:
        raise AssertionError(
            f"{spec.name}: render output changed.\n{_diff_note(expected, text)}\n"
            f"  full output: {_clip(text, 400)!r}")
    return text
