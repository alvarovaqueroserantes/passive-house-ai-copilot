"""``ToolSpec.timeout_s`` is a promise to STOP, and this module is the gate on it.

WHAT WENT WRONG, AND WHY THE OBVIOUS GATE WOULD HAVE PASSED WHILE LYING
======================================================================
Seven specs declared a ``timeout_s`` — 120.0 on ``list_component_options``,
``get_node_neighbors``, ``search_nodes`` and ``trace_cell``; 300.0 on
``compare_files``; ``settings.BRAIN_EXPENSIVE_TOOL_S`` (10.0) on
``query_passivhaus_metric`` and ``get_thermal_bridge_data``. Six of the seven are
priced ``cheap`` in ``tool_schemas.TOOL_COST_CLASS``, and **every tool the field
exists for declared none**: ``evaluate_change``, ``propose_change``,
``sweep_changes`` and ``audit_file`` are the calls that pay LibreOffice for their
numbers, and they are the four with no ceiling at all.

So the natural gate — *"every tool declaring ``timeout_s`` accepts and reads the
cancel token"* — was writable, would have gone green, and would have been green by
cancelling five two-second graph walks while the 55-second recalculation stayed
uncancellable. Green on the cheap half of the fleet, silent on the expensive half.
That is the ``ventilation_hr_efficiency`` shape CLAUDE.md records: a scalar written
into a named range that holds text, *accepted*, *reported applied*, and wrong by
+25.5 kWh/(m²a).

THE MEASUREMENT THAT DECIDED IT
===============================
Driven through the real ``toolkit.dispatch`` seam against the real 589,838-node /
1,415,930-edge compiled graph (``phpp-graph/build/compiled_graph.json.gz``), each
spec's budget replaced by **1 ms** — already spent before the executor's first
statement — with a read-counting ``CancelToken`` installed (2026-08-31, this
machine)::

    tool                       budget   elapsed   token reads   outcome
    compare_files               300 s    2.326 s        0        ran to COMPLETION
    search_nodes                120 s    0.124 s        0        ran to COMPLETION
    query_passivhaus_metric      10 s    0.000 s        0        ran to COMPLETION
    get_thermal_bridge_data      10 s    0.000 s        0        ran to COMPLETION
    get_node_neighbors          120 s    0.000 s        0        ran to its own error
    trace_cell                  120 s    0.000 s        0        ran to its own error
    list_component_options      120 s    0.000 s        0        ran to its own error

Zero reads. Zero stops. Seven for seven. All seven declarations were therefore
**withdrawn** — the repair for a promise nothing can keep is to stop making it, not
to lower the number — and :data:`DRIVE_CASES` below is empty as a result. The
withdrawal and the ceilings worth reinstating are recorded at the registration
block of ``app/tool_specs/graph_and_compare.py``.

WHY AN EMPTY GATE IS STILL A GATE
=================================
An empty parametrisation is the exact failure this module is about, so nothing here
is parametrised over :data:`DRIVE_CASES` alone. Three assertions hold it up and each
one can fail today:

1. :func:`test_every_declaration_has_a_drive_case` compares two sets. Re-declaring
   a ``timeout_s`` anywhere in the fleet without adding a drive case is RED, and it
   is red *at declaration time*, not at the first overrun in production.
2. :func:`test_the_drive_harness_calls_a_deaf_tool_not_stopped` and
   :func:`test_the_drive_harness_calls_a_polling_tool_stopped` run the drive
   procedure against a control pair with known durations — one that reads
   :func:`tool_spec.check_cancelled` and one that does not. They prove the
   procedure DISTINGUISHES them, i.e. that a passing drive is evidence and not a
   formality. Measured here: the deaf control runs its full 0.400 s; the polling
   control stops at 0.050 s.
3. :func:`test_the_recalculating_tools_declare_no_timeout` is the converse and the
   half that matters. The four tools that pay LibreOffice must keep
   ``timeout_s is None``, so a later wave cannot declare one for them without
   first making them cancellable — which, per (1), means a drive case that passes.

WHAT A DRIVE PROVES, AND WHAT IT DOES NOT
=========================================
:func:`_drive` runs each case twice and requires both:

* **spent at entry** — the budget is gone before the first statement, so a tool
  that polls at all stops immediately;
* **spent in flight** — the budget is a quarter of the tool's own measured natural
  duration, and the call must return in under half of it. This is the half that
  catches a tool polling only *after* the expensive work, which would satisfy the
  first check while still overrunning by the entire cost of the call.

The natural duration is measured by the gate, not declared by the author, so a
drive case cannot go stale. It must be at least :data:`MIN_NATURAL_S`: a tool whose
arguments cannot be made to occupy 50 ms cannot overrun a 10-second budget either,
and has no business declaring one. ``query_passivhaus_metric`` — two float
multiplications, measured at 0.000 s — is exactly that tool, and this rule is why
its 10 s ceiling could never have been anything but decoration.
"""
from __future__ import annotations

import dataclasses
import time
from typing import Callable, NamedTuple

import pytest

from app import evidence, tool_spec, toolkit
import app.tool_specs  # noqa: F401 — importing the package registers every group


# ── the drive procedure ───────────────────────────────────────────────────────

#: A tool whose arguments cannot be made to occupy this long cannot overrun a
#: budget, so it may not declare one. 50 ms sits between the two ends of the
#: withdrawn seven's own spread (0.124 s for `search_nodes`, 0.000 s for four of
#: them) and is ~500x the 100 ns clock tick measured here, so it is comfortably
#: above scheduler noise; the tools it excludes are the ones that do two float
#: multiplications and read a 28-entry JSON.
MIN_NATURAL_S = 0.050

#: A budget small enough to be spent before the executor's first statement.
SPENT_S = 1e-9


class DriveCase(NamedTuple):
    """How to make one tool do enough real work to be driven past a deadline.

    ``args`` and ``ctx`` are what ``toolkit.dispatch`` is called with. ``ctx`` is a
    factory rather than a dict because ``dispatch`` mutates the context it is
    handed (``toolkit._observe``, ``read_result``'s per-turn counter), and two runs
    of the same case must not differ because the first one left something behind.
    """

    args: dict
    ctx: Callable[[], dict]


#: name -> :class:`DriveCase`, for every spec that declares a ``timeout_s``.
#:
#: **EMPTY, and that is a measurement.** No spec in the fleet declares one; see
#: this module's header for the run that withdrew all seven. Adding a declaration
#: without adding a case here fails :func:`test_every_declaration_has_a_drive_case`.
DRIVE_CASES: dict[str, DriveCase] = {}


class DriveResult(NamedTuple):
    natural_s: float
    entry_s: float
    entry_stopped: bool
    flight_s: float
    flight_stopped: bool


def _code(res: dict) -> str | None:
    info = res.get("info")
    return info.get("code") if isinstance(info, dict) else None


def _with_budget(name: str, budget_s: float | None):
    """Swap ``name``'s registered budget, restoring the original spec object.

    The original SPEC is put back, not a rebuilt one: ``tests/test_tool_specs_*``
    assert ``spec.parameters is`` the live input schema, and a
    ``dataclasses.replace`` round trip would leave a different object registered
    for the rest of the session.
    """
    original = tool_spec.REGISTRY.get(name)
    assert original is not None, f"{name} has no registered spec to drive"
    tool_spec.REGISTRY._specs[name] = dataclasses.replace(original, timeout_s=budget_s)
    return original


def _drive(name: str, case: DriveCase) -> DriveResult:
    """Measure the tool's natural duration, then drive it past a deadline twice.

    Returns the timings rather than asserting on them, so the control pair can
    check that this procedure reports NOT-STOPPED for a tool that ignores the
    token — a drive that could only ever say "stopped" would be the empty gate
    wearing a stopwatch.
    """
    original = _with_budget(name, None)
    try:
        t0 = time.perf_counter()
        toolkit.dispatch(name, dict(case.args), case.ctx())
        natural = time.perf_counter() - t0

        tool_spec.REGISTRY._specs[name] = dataclasses.replace(original, timeout_s=SPENT_S)
        t0 = time.perf_counter()
        entry = toolkit.dispatch(name, dict(case.args), case.ctx())
        entry_s = time.perf_counter() - t0

        tool_spec.REGISTRY._specs[name] = dataclasses.replace(
            original, timeout_s=max(natural / 4.0, SPENT_S))
        t0 = time.perf_counter()
        flight = toolkit.dispatch(name, dict(case.args), case.ctx())
        flight_s = time.perf_counter() - t0
    finally:
        tool_spec.REGISTRY._specs[name] = original

    return DriveResult(
        natural_s=natural,
        entry_s=entry_s, entry_stopped=_code(entry) == "TOOL_TIMEOUT",
        flight_s=flight_s, flight_stopped=_code(flight) == "TOOL_TIMEOUT",
    )


# ── the control pair ──────────────────────────────────────────────────────────
#
# Two throwaway tools with identical bodies except for one line. They are the
# proof that `_drive` measures something: without them "every declaration passed"
# and "there are no declarations" are the same green.

CONTROL_SPIN_S = 0.40

_CONTROL_SCHEMA = {
    "type": "object",
    "properties": {"spun_s": {"type": "number"}},
    "required": ["spun_s"],
    "additionalProperties": False,
}


def _spin(poll: bool) -> dict:
    """Burn ``CONTROL_SPIN_S`` of CPU. ``poll`` is the entire difference."""
    started = time.perf_counter()
    while True:
        spun = time.perf_counter() - started
        if spun >= CONTROL_SPIN_S:
            return evidence.result({"spun_s": spun}, [])
        if poll:
            tool_spec.check_cancelled()


@pytest.fixture()
def control_tools():
    """Register ``_probe_polling`` and ``_probe_deaf``, then remove them.

    Removed rather than left behind because ``tests/test_tool_spec.py`` asserts
    ``unexpected_specs()`` is empty and ``tests/test_wiring_invariants.py`` pairs
    every executor with an advertised schema; a leaked probe would fail both, in
    another module, for a reason that module cannot explain.
    """
    names = {"_probe_polling": True, "_probe_deaf": False}
    for name, polls in names.items():
        toolkit.EXECUTORS[name] = (lambda p: lambda _a, _c: _spin(p))(polls)
        tool_spec.REGISTRY._specs[name] = tool_spec.ToolSpec(
            name=name,
            parameters={"type": "object", "properties": {}},
            output_schema=_CONTROL_SCHEMA,
            render=lambda _a, v: f"spun {v['spun_s']}",
        )
    try:
        yield {n: DriveCase(args={}, ctx=dict) for n in names}
    finally:
        for name in names:
            toolkit.EXECUTORS.pop(name, None)
            tool_spec.REGISTRY._specs.pop(name, None)


def test_the_drive_harness_calls_a_polling_tool_stopped(control_tools):
    """A tool that reads the token stops, both at entry and mid-flight.

    Measured on this machine: natural 0.400 s, budget 0.05 s, stopped at 0.050 s.
    """
    r = _drive("_probe_polling", control_tools["_probe_polling"])
    assert r.natural_s >= MIN_NATURAL_S
    assert r.entry_stopped, "a spent budget must stop a polling tool at entry"
    assert r.flight_stopped, "a budget spent in flight must stop a polling tool"
    assert r.flight_s < r.natural_s / 2, (
        f"stopped in name only: returned after {r.flight_s:.3f}s of a "
        f"{r.natural_s:.3f}s call")


def test_the_drive_harness_calls_a_deaf_tool_not_stopped(control_tools):
    """The same drive against the same body WITHOUT the poll: not stopped.

    This is the assertion that makes every other drive in this module mean
    something. If it ever passes as "stopped", `_drive` has started reporting
    success for a tool that ran to completion, and the gate is decoration.
    """
    r = _drive("_probe_deaf", control_tools["_probe_deaf"])
    assert r.natural_s >= MIN_NATURAL_S
    assert not r.entry_stopped
    assert not r.flight_stopped
    assert r.flight_s >= r.natural_s / 2, (
        "a tool that never reads the token cannot return early; if it did, the "
        "control is no longer measuring what it claims to")


# ── the gate ──────────────────────────────────────────────────────────────────

def test_every_declaration_has_a_drive_case():
    """A ``timeout_s`` with no drive case is a promise nobody has tested.

    Both directions fail: a new declaration without a case, and a case left
    behind after its declaration was withdrawn. Today both sides are empty, which
    is the measured state — see the header.
    """
    declared = set(tool_spec.declared_timeouts())
    assert declared == set(DRIVE_CASES), (
        f"declared but not driven: {sorted(declared - set(DRIVE_CASES))}; "
        f"driven but not declared: {sorted(set(DRIVE_CASES) - declared)}")


def test_every_declared_timeout_actually_stops_its_tool():
    """Drive every declaration past its deadline and require it to have stopped.

    A plain loop and not ``@parametrize``: pytest turns an empty parameter set
    into a SKIPPED test, and a skip is how a gate over an empty fleet reports
    "fine". This loop over nothing is a PASS over nothing, and
    :func:`test_every_declaration_has_a_drive_case` is what makes that honest by
    pinning the set to the registry.
    """
    for name, case in sorted(DRIVE_CASES.items()):
        r = _drive(name, case)
        assert r.natural_s >= MIN_NATURAL_S, (
            f"{name}: the drive case runs it for {r.natural_s:.4f}s, under the "
            f"{MIN_NATURAL_S}s floor. Either give it arguments that do real work, "
            f"or drop its timeout_s — a call that cannot occupy 50 ms cannot "
            f"overrun a budget.")
        assert r.entry_stopped, (
            f"{name} declares timeout_s={tool_spec.declared_timeouts()[name]} but "
            f"ran with the budget already spent (returned in {r.entry_s:.3f}s "
            f"without a TOOL_TIMEOUT). It never reads tool_spec.check_cancelled().")
        assert r.flight_stopped and r.flight_s < r.natural_s / 2, (
            f"{name} stops at entry but not in flight: natural {r.natural_s:.3f}s, "
            f"budget {r.natural_s / 4:.3f}s, returned after {r.flight_s:.3f}s. It "
            f"polls only after the work it needs to abandon.")


#: The four calls this field exists for. Each pays LibreOffice for its numbers —
#: ``evaluate_change`` is measured at ~56 s in CLAUDE.md, and a graph compile at
#: 88 s in the container. None may declare a ``timeout_s`` until it can honour one.
RECALCULATING_TOOLS = ("evaluate_change", "propose_change", "sweep_changes",
                       "audit_file")


@pytest.mark.parametrize("name", RECALCULATING_TOOLS)
def test_the_recalculating_tools_declare_no_timeout(name):
    """The converse, and the half that matters.

    The cheap tools' declarations were the visible defect; this is the one that
    keeps the gate from being satisfiable by the cheap half alone. A future wave
    that wants a ceiling on ``sweep_changes`` has to make it cancellable first,
    because :func:`test_every_declaration_has_a_drive_case` will demand a drive
    case and :func:`test_every_declared_timeout_actually_stops_its_tool` will run
    it against a real stopwatch.
    """
    spec = tool_spec.get(name)
    # A spec exists exactly when the tool is dispatchable — `propose_change`
    # registers under PLATFORM_HARNESS_PROPOSE_CHANGE, and asserting `spec is not None`
    # unconditionally would make this module's colour depend on a flag rather than
    # on the contract.
    assert (spec is None) == (name not in toolkit.EXECUTORS), (
        f"{name}: spec and executor must appear and disappear together")
    if spec is None:
        return
    assert spec.timeout_s is None, (
        f"{name} declares timeout_s={spec.timeout_s}. It pays LibreOffice for its "
        f"numbers and nothing in its call path reads tool_spec.check_cancelled().")


# ── the mechanism ─────────────────────────────────────────────────────────────

def test_dispatch_publishes_a_budget_only_for_a_spec_that_declares_one():
    """The token reaches the callee, and only when there is something to say."""
    seen: list[tool_spec.CancelToken | None] = []
    toolkit.EXECUTORS["_probe_peek"] = lambda _a, _c: (
        seen.append(tool_spec.current_cancel_token()) or evidence.result({}, []))
    try:
        toolkit.dispatch("_probe_peek", {}, {})          # no spec at all
        tool_spec.REGISTRY._specs["_probe_peek"] = tool_spec.ToolSpec(
            name="_probe_peek", parameters={"type": "object", "properties": {}},
            output_schema={"type": "object", "properties": {},
                           "additionalProperties": True},
            render=lambda _a, _v: "")
        toolkit.dispatch("_probe_peek", {}, {})          # spec, no timeout_s
        tool_spec.REGISTRY._specs["_probe_peek"] = dataclasses.replace(
            tool_spec.REGISTRY.get("_probe_peek"), timeout_s=30.0)
        toolkit.dispatch("_probe_peek", {}, {})          # spec with a timeout_s
    finally:
        toolkit.EXECUTORS.pop("_probe_peek", None)
        tool_spec.REGISTRY._specs.pop("_probe_peek", None)

    assert seen[0] is None and seen[1] is None
    assert isinstance(seen[2], tool_spec.CancelToken)
    assert seen[2].tool == "_probe_peek" and seen[2].budget_s == 30.0
    assert 29.0 < seen[2].remaining() <= 30.0


def test_a_tool_without_a_budget_does_not_inherit_an_outer_one():
    """The reason ``cancel_scope`` installs ``None`` instead of leaving the outer
    token in place. Without this, a nested call would stop for a deadline that is
    not its own, and the refusal would name the wrong tool."""
    inner: list = []
    with tool_spec.cancel_scope("outer", 30.0) as outer:
        assert outer is not None
        with tool_spec.cancel_scope("inner", None):
            inner.append(tool_spec.current_cancel_token())
            tool_spec.check_cancelled()          # must not raise: no budget here
        assert tool_spec.current_cancel_token() is outer, (
            "the outer budget must be restored exactly, not guessed at as None")
    assert inner == [None]
    assert tool_spec.current_cancel_token() is None


def test_check_cancelled_and_budget_remaining_are_quiet_without_a_budget():
    """``None`` is "no budget", which is not "an infinite budget" and not an error."""
    assert tool_spec.current_cancel_token() is None
    assert tool_spec.budget_remaining() is None
    tool_spec.check_cancelled()


def test_a_spent_budget_raises_and_an_unspent_one_does_not():
    with tool_spec.cancel_scope("t", 30.0):
        tool_spec.check_cancelled()
        assert tool_spec.budget_remaining() > 29.0
    token = tool_spec.CancelToken("t", 0.02)
    assert not token.expired()
    token.check()
    time.sleep(0.03)
    assert token.expired() and token.remaining() < 0
    with pytest.raises(tool_spec.ToolCancelled) as exc:
        token.check()
    assert exc.value.tool == "t" and exc.value.budget_s == 0.02
    assert exc.value.elapsed_s >= 0.02


def test_the_budget_clock_never_goes_backwards_and_can_see_a_short_budget():
    """Both properties, asserted against the interpreter rather than assumed.

    CORRECTED while writing this module, and the correction is the reason it is
    two assertions rather than one. ``CancelToken`` first read ``time.monotonic``.
    The mutation that pre-checks the deadline inside ``dispatch`` — the seam
    faking a stop the tool never made — should have been caught by the deaf
    control and was NOT: on this Windows machine ``time.monotonic`` is
    ``GetTickCount64()`` at a resolution of **0.015625 s** (smallest tick actually
    observed over 2,000 samples: 15 ms), so a token constructed and checked inside
    one tick reports ``elapsed == 0.0`` and a budget of 1e-9 never fires.
    ``perf_counter`` is ``QueryPerformanceCounter()`` at **1e-07 s** (observed
    99.9 ns) and is ``monotonic=True, adjustable=False`` exactly as ``monotonic``
    is, so it keeps the whole property the other was picked for.
    """
    info = time.get_clock_info(tool_spec.CLOCK.__name__)
    assert info.monotonic and not info.adjustable, (
        "a budget measured on an adjustable clock is extended by an NTP step")
    assert info.resolution <= 1e-3, (
        f"{tool_spec.CLOCK.__name__} resolves to {info.resolution}s — too coarse "
        f"to see a short budget expire")
    assert time.get_clock_info("time").adjustable, (
        "the wall clock is what this must not be; if that stops being true the "
        "reasoning above wants re-reading, not this assertion deleting")

    token = tool_spec.CancelToken("t", 0.002)
    assert not token.expired(), "2 ms must not read as already spent"
    time.sleep(0.01)
    assert token.expired()


def test_the_clock_is_read_through_the_named_seam(monkeypatch):
    """``CLOCK`` is the single place time enters, so a budget can be driven exactly."""
    now = 1000.0
    monkeypatch.setattr(tool_spec, "CLOCK", lambda: now)
    token = tool_spec.CancelToken("t", 10.0)
    assert token.remaining() == 10.0
    now = 1009.5
    assert not token.expired()
    now = 1010.0
    assert token.expired()
    with pytest.raises(tool_spec.ToolCancelled) as exc:
        token.check()
    assert exc.value.elapsed_s == 10.0


def test_a_cancellation_is_a_coded_refusal_and_never_a_crash(control_tools):
    """The whole reason ``dispatch`` catches ``ToolCancelled`` before its generic
    handler. Reported as ``"<tool> failed: ..."`` a cancellation reads as a bug the
    model should retry around — the shape that made a failed LibreOffice
    conversion look like a crash (CLAUDE.md, the ``_ABORT_RE`` note)."""
    original = _with_budget("_probe_polling", 0.05)
    try:
        res = toolkit.dispatch("_probe_polling", {}, {})
    finally:
        tool_spec.REGISTRY._specs["_probe_polling"] = original

    assert res["data"] is None and res["evidence"] == []
    assert "failed:" not in res["error"], "a cancellation is not a crash"
    assert res["error"].startswith("_probe_polling stopped after ")
    assert "its budget is 0.05s" in res["error"]
    assert res["info"] == {"name": "_probe_polling", "code": "TOOL_TIMEOUT"}
    # `_classify` appends the shared remedy; the tool's own guidance survives in
    # front of it, which is what makes the sentence actionable rather than generic.
    assert res["guidance"].startswith("Ask for less in one call, then continue.")
    assert res["guidance"].endswith(f"Remedy: {evidence.REMEDIES['TOOL_TIMEOUT']}.")


def test_tool_timeout_has_exactly_one_producer():
    """It was in ``evidence.ERROR_CODES`` with a remedy and NO producer — a code
    nothing could ever emit, which is a grouping key ``/ops/turns`` would never
    see. ``toolkit.dispatch``'s cancellation branch is its first and only one, and
    a second producer somewhere else would mean two definitions of what the code
    means."""
    import pathlib
    import re

    app_dir = pathlib.Path(toolkit.__file__).resolve().parent
    emitters = []
    for path in sorted(app_dir.rglob("*.py")):
        # `cognition/recovery.py` DECLARES a policy for each code — `Recovery(code=…)`
        # — and produces none of them. The regex below cannot tell "I emit this" from
        # "my policy for this", and the same distinction is already made elsewhere:
        # `test_telemetry._span_sites()` excludes `otel.py` because the module that
        # defines spans is not a site that creates one. Excluded by name rather than
        # by loosening the pattern, so a second real producer still turns this red.
        if path.name == "recovery.py" and path.parent.name == "cognition":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r'code\s*=\s*["\']TOOL_TIMEOUT["\']', line):
                emitters.append(f"{path.relative_to(app_dir)}:{n}")
    assert len(emitters) == 1, f"expected exactly one producer, found {emitters}"
    assert emitters[0].startswith("toolkit.py:"), emitters
    assert "TOOL_TIMEOUT" in evidence.ERROR_CODES
    assert evidence.REMEDIES["TOOL_TIMEOUT"]
