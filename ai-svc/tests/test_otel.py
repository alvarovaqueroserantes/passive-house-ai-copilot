"""The F2 gate: `DOC 08 §17`'s six criteria, each as a test that can fail.

Until this phase `app/otel.py` was 139 lines of no-op whose docstring claimed it
emitted three kinds of span. It emitted none, nothing called it, and the exporter
defaulted to off — so the claim survived for months because no test could contradict
it. These tests are written so that cannot happen again: the vocabulary is closed, the
promises are asserted by breaking them, and the "tracing changes nothing" criterion is
checked by running the same scripted turn twice and comparing.

Offline: the `memory` exporter means no collector, no network and no key.
"""
from __future__ import annotations

import pathlib

import pytest

from app import otel


@pytest.fixture(autouse=True)
def _tracing_off():
    """Every test starts from the production default and leaves it there."""
    otel.reset_for_test(exporter="none")
    yield
    otel.reset_for_test(exporter="none")


@pytest.fixture
def recording():
    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)
    return otel


@pytest.fixture
def ask(monkeypatch):
    """Run one scripted turn. A local copy of `test_brain.py`'s fixture.

    Deliberately copied rather than imported: a fixture is module-scoped in pytest,
    and reaching into another test module's fixtures couples two suites that have no
    reason to move together.
    """
    import asyncio

    from app import brain
    from tests.test_brain import FakeLLM

    def _install(rounds, *, dispatch=None, ctx=None):
        llm = FakeLLM(rounds)
        monkeypatch.setattr(brain, "_client", lambda provider: llm)
        if dispatch is not None:
            monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)

        async def _go():
            return [e async for e in brain.stream_reply(
                [{"role": "user", "content": "what is the heating demand?"}],
                ctx or {"file_path": __file__, "conversation_id": "c1",
                        "owner": "someone@example.com"})]

        return llm, asyncio.run(_go())
    return _install


def _names(spans) -> list[str]:
    return [s.name for s in spans]


def _attrs(spans, name: str) -> dict:
    for s in spans:
        if s.name == name:
            return dict(s.attributes or {})
    raise AssertionError(f"no {name} span in {_names(spans)}")


# ── the closed vocabulary ────────────────────────────────────────────────────

def test_the_twelve_span_names_are_the_twelve_the_corpus_specifies():
    assert otel.SPAN_NAMES == (
        "arx.turn", "cognitive.route", "planner.decompose", "task.execute",
        "experience.retrieve", "agent.invoke", "retrieval.search",
        "tool.execute", "evidence.admit", "research.mission",
        "evidence.verify", "answer.synthesize")
    assert len(set(otel.SPAN_NAMES)) == 12


def test_the_eight_arx_attributes_are_declared_and_carry_no_raw_owner():
    assert otel.PLATFORM_ATTRIBUTES == (
        "arx.brain", "arx.evidence_lane", "arx.evidence_contract",
        "arx.task_intent", "arx.tool_cost_class", "arx.recalc_verified",
        "arx.owner_scope_class", "arx.bundle_version")
    assert not any("owner" == a.split(".")[-1] for a in otel.PLATFORM_ATTRIBUTES), (
        "the owner itself is never an attribute — only its scope class")


def test_an_unknown_span_name_is_refused_rather_than_emitted(recording):
    """A typo'd span name is a span nobody queries, failing silently forever."""
    with recording.span("arx.turnn", turn_id="t1"):
        pass
    recording.record("agent.turn", turn_id="t1")      # the old docstring's name
    assert recording.exported_spans() == ()


def test_a_declared_name_is_emitted(recording):
    with recording.span(otel.TURN, turn_id="t1"):
        pass
    recording.record(otel.TOOL, turn_id="t1", tool_name="read_file", ok=True)
    assert sorted(_names(recording.exported_spans())) == ["arx.turn", "tool.execute"]


# ── criterion 1: tracing off changes nothing ─────────────────────────────────

def test_tracing_off_yields_a_discard_and_touches_nothing():
    assert otel.enabled() is False
    with otel.span(otel.TURN, turn_id="t1") as handle:
        assert isinstance(handle, otel._Discard)
        handle.set("anything", "at all")
        handle.event("noted", count=1)
        handle.error(RuntimeError("boom"))
    otel.record(otel.TOOL, turn_id="t1")
    assert otel.exported_spans() == ()


def test_the_same_turn_produces_the_same_events_traced_or_not(ask, monkeypatch):
    """Criterion 1, on a real turn rather than in the abstract.

    The scripted loop runs twice — tracing off, then on — and the event streams are
    compared. Anything the instrumentation perturbed about the answer path shows up
    here as a diff.
    """
    from tests.test_brain import _chunk

    script = [[_chunk(content="Heating demand is 14.8 kWh/(m2a)."),
               _chunk(finish_reason="stop")]]

    otel.reset_for_test(exporter="none")
    _llm_off, events_off = ask([list(script[0])])

    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)
    _llm_on, events_on = ask([list(script[0])])

    def shape(events):
        # Ids and timings differ between any two runs; the SHAPE is what must not.
        return [(e.get("type"), e.get("name")) for e in events]

    assert shape(events_on) == shape(events_off), (
        "tracing changed the event stream:\n"
        f"  off: {shape(events_off)}\n  on:  {shape(events_on)}")
    assert "".join(e.get("text", "") for e in events_on) == \
           "".join(e.get("text", "") for e in events_off)

    # And it really was recording, or this test proves nothing.
    assert otel.TURN in _names(otel.exported_spans())


# ── criterion 2: a span cannot break a turn ──────────────────────────────────

def test_a_failing_exporter_does_not_break_the_body(recording, monkeypatch):
    class Hostile:
        def start_as_current_span(self, *_a, **_k):
            raise RuntimeError("exporter is on fire")

    monkeypatch.setattr(otel, "_tracer", Hostile())
    ran = []
    with otel.span(otel.TURN, turn_id="t1"):
        ran.append(True)
    assert ran == [True], "the body must run even when tracing cannot start"
    otel.record(otel.TOOL, turn_id="t1")          # must not raise either


def test_a_hostile_attribute_does_not_break_the_body(recording, monkeypatch):
    class HostileSpan:
        def set_attribute(self, *_a, **_k):
            raise RuntimeError("attribute rejected")

        def add_event(self, *_a, **_k):
            raise RuntimeError("event rejected")

        def set_status(self, *_a, **_k):
            raise RuntimeError("status rejected")

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    class Tracer:
        def start_as_current_span(self, *_a, **_k):
            return HostileSpan()

    monkeypatch.setattr(otel, "_tracer", Tracer())
    with otel.span(otel.TURN, turn_id="t1") as handle:
        handle.set("arx.brain", "A")
        handle.event("noted")
        handle.error(ValueError("x"))
    # No exception reached here, which is the assertion.


def test_an_exception_from_the_body_still_propagates(recording):
    """The promise is one-directional: tracing adds no failure and hides none."""
    with pytest.raises(ValueError, match="mine"):
        with otel.span(otel.TURN, turn_id="t1"):
            raise ValueError("mine")
    spans = recording.exported_spans()
    assert _names(spans) == ["arx.turn"]
    assert _attrs(spans, "arx.turn").get("error.type") == "ValueError"


def test_the_error_message_is_not_recorded_only_its_type(recording):
    """An exception string carries paths, cell values and prompt echoes."""
    with pytest.raises(RuntimeError):
        with otel.span(otel.TURN, turn_id="t1"):
            raise RuntimeError("/path/to/Example City.xlsx cell I36 = 14.8")
    attrs = _attrs(recording.exported_spans(), "arx.turn")
    assert attrs.get("error.type") == "RuntimeError"
    assert not any("Example City" in str(v) for v in attrs.values()), attrs


def test_setup_survives_an_unknown_exporter(monkeypatch):
    from app.settings import settings

    monkeypatch.setattr(settings, "OTEL_EXPORTER", "kafka")
    otel.setup_otel()
    assert otel.enabled() is False, "an unknown exporter must leave tracing off"


# ── criterion 3: no secret, no PII, no raw owner ─────────────────────────────

def test_minimal_mode_drops_everything_not_allow_listed():
    otel.reset_for_test(exporter="memory", mode=otel.MODE_MINIMAL)
    otel.record(otel.TOOL, turn_id="t1", tool_name="read_file",
                question="what is the heating demand of 14 Example City Street?",
                api_key="sk-live-secret", **{"arx.brain": "A"})
    attrs = _attrs(otel.exported_spans(), "tool.execute")
    assert attrs["turn_id"] == "t1"
    assert attrs["arx.brain"] == "A"
    for dropped in ("question", "api_key", "tool_name"):
        assert dropped not in attrs, f"{dropped} survived minimal mode: {attrs}"


def test_summary_mode_admits_shapes_and_still_drops_content():
    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)
    otel.record(otel.TOOL, turn_id="t1", tool_name="read_file", ok=True, ms=12.3,
                question="what is the heating demand?", passage="BODYE requires …")
    attrs = _attrs(otel.exported_spans(), "tool.execute")
    assert attrs["tool_name"] == "read_file" and attrs["ok"] is True
    assert "question" not in attrs and "passage" not in attrs


def test_full_mode_is_development_only_and_says_so():
    otel.reset_for_test(exporter="memory", mode=otel.MODE_FULL)
    otel.record(otel.TOOL, turn_id="t1", question="anything")
    assert _attrs(otel.exported_spans(), "tool.execute")["question"] == "anything"
    assert otel.PRIVACY_MODES == ("minimal", "safe_payload_summary",
                                  "development_full")
    # Production's default is the narrowest, and that is the point of the ordering.
    otel.reset_for_test(exporter="none")
    assert otel.privacy_mode() == otel.MODE_MINIMAL


def test_a_long_value_is_capped_rather_than_carried(recording):
    otel.reset_for_test(exporter="memory", mode=otel.MODE_FULL)
    otel.record(otel.TOOL, turn_id="t1", blob="x" * 5000)
    value = _attrs(otel.exported_spans(), "tool.execute")["blob"]
    assert len(value) <= otel.MAX_VALUE_CHARS + 1, len(value)


def test_the_owner_is_never_an_attribute_value_only_its_class():
    assert otel.owner_scope_class(None) == "none"
    assert otel.owner_scope_class("") == "none"
    assert otel.owner_scope_class("local") == "single"
    scoped = otel.owner_scope_class("other@example.com")
    assert scoped.startswith("scoped:") and "client" not in scoped
    assert "example.com" not in scoped
    # Stable, so two turns by the same person group; one-way, so neither is named.
    assert scoped == otel.owner_scope_class("other@example.com")
    assert scoped != otel.owner_scope_class("someone@example.com")


def test_the_conversation_id_is_hashed():
    assert otel.hashed_conversation("") == ""
    hashed = otel.hashed_conversation("conv-abc-123")
    assert hashed and "conv-abc-123" not in hashed
    assert hashed == otel.hashed_conversation("conv-abc-123")


# ── criterion 4: the ids reconcile ───────────────────────────────────────────

def test_a_turn_span_and_its_tool_spans_share_one_turn_id(ask):
    """`DOC 08 §3`: `turn_id` is what joins a trace to `turn_events`."""
    from app import evidence
    from tests.test_brain import _chunk, _tc

    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)
    ref = evidence.cell_ref("Verification!I36", label="Heating demand", value=14.8)

    def dispatch(name, args, ctx, request_id=None):
        return evidence.result({"value": 14.8}, evidence=[ref])

    ask([[_chunk(tool_calls=[_tc(0, "call1", "read_file", "{}")]),
          _chunk(finish_reason="tool_calls")],
         [_chunk(content="Heating demand is 14.8 kWh/(m2a) [%s]." % ref.ref_id),
          _chunk(finish_reason="stop")]],
        dispatch=dispatch)

    spans = otel.exported_spans()
    turn_ids = {dict(s.attributes or {}).get("turn_id") for s in spans}
    assert len(turn_ids) == 1 and next(iter(turn_ids)), (
        f"spans disagree about turn_id: {[dict(s.attributes or {}) for s in spans]}")
    assert otel.TURN in _names(spans) and otel.TOOL in _names(spans)


def test_the_tool_span_carries_the_cost_class_the_gate_prices_it_at(ask):
    from app import evidence, tool_schemas
    from tests.test_brain import _chunk, _tc

    otel.reset_for_test(exporter="memory", mode=otel.MODE_SUMMARY)

    def dispatch(name, args, ctx, request_id=None):
        return evidence.result({"ok": True})

    ask([[_chunk(tool_calls=[_tc(0, "call1", "read_file", "{}")]),
          _chunk(finish_reason="tool_calls")],
         [_chunk(content="done."), _chunk(finish_reason="stop")]],
        dispatch=dispatch)

    attrs = _attrs(otel.exported_spans(), otel.TOOL)
    assert attrs["tool_name"] == "read_file"
    assert attrs["arx.tool_cost_class"] == tool_schemas.cost_class("read_file")


def test_the_turn_span_names_the_authority_the_turn_drew_on():
    assert otel.brain_of_lanes({}) == "none"
    assert otel.brain_of_lanes({"file_graph": 2}) == "A"
    assert otel.brain_of_lanes({"file_graph": 1, "corpus": 3}) == "A+B"
    assert otel.brain_of_lanes({"web": 1}) == "C"
    assert otel.brain_of_lanes({"supplied_doc": 1}) == "other"
    # A lane with a zero count was not drawn on.
    assert otel.brain_of_lanes({"corpus": 0}) == "none"
    assert otel.brain_of_lanes("not a mapping") == "unknown"


def test_every_deployed_lane_has_a_brain():
    """A new lane without a brain would silently report as `other`."""
    import typing

    from app import evidence
    live = set(typing.get_args(evidence.Lane))
    missing = sorted(live - set(otel.LANE_BRAIN))
    assert not missing, (
        f"lanes with no brain mapping: {missing}. A lane is a class of authority; "
        "leaving one unmapped makes a trace call it unclassified.")


# ── criterion 5: bounded overhead, and it is measurable ──────────────────────

def test_a_recorded_span_is_cheap_enough_to_leave_on(recording):
    """Not a benchmark — a floor under the claim that this can run in production."""
    import time

    n = 500
    started = time.perf_counter()
    for i in range(n):
        recording.record(otel.TOOL, turn_id="t1", tool_name="read_file", ok=True)
    per_call_ms = (time.perf_counter() - started) * 1000.0 / n
    assert len(recording.exported_spans()) == n
    assert per_call_ms < 2.0, f"{per_call_ms:.3f} ms per span is too much to leave on"


def test_tracing_off_costs_effectively_nothing():
    import time

    n = 2000
    started = time.perf_counter()
    for _ in range(n):
        otel.record(otel.TOOL, turn_id="t1")
        with otel.span(otel.TOOL, turn_id="t1"):
            pass
    per_call_us = (time.perf_counter() - started) * 1e6 / (n * 2)
    assert per_call_us < 50.0, f"{per_call_us:.1f} µs with tracing off"


# ── criterion 6: the instrumentation exists where it is claimed ──────────────

def test_the_answer_path_is_actually_instrumented():
    """The anti-vacuity check for the whole phase.

    F2's claim is that the loop emits spans. The previous version of this module
    claimed the same thing in a docstring for months. So the claim is a test.
    """
    from pathlib import Path

    app_dir = Path(__file__).resolve().parents[1] / "app"
    brain = (app_dir / "brain.py").read_text(encoding="utf-8")
    assert "otel.record(\n                    otel.TOOL" in brain or \
           "otel.record(" in brain, "brain.py emits no spans"
    assert "otel.TURN" in brain and "otel.TOOL" in brain and "otel.ADMIT" in brain

    rag = (app_dir / "rag.py").read_text(encoding="utf-8")
    assert "otel.span(otel.RETRIEVAL" in rag, "rag.py emits no retrieval span"

    tasks = (app_dir / "cognition" / "turn_tasks.py").read_text(encoding="utf-8")
    assert "otel.TASK" in tasks, "the task recorder emits no task span"


def test_no_span_defers_to_a_phase_that_has_already_shipped():
    """The span table may say a span is unemitted. It may not blame a closed phase.

    Measured when this was written: three rows read *declared, unemitted until F6 / F8
    / F9* while all three phases had shipped — one of them (`agent.invoke`) because F9
    answered the question differently, and two because the phase simply did not do it.
    A reader planning work off that table would have believed all three were coming.

    This is the same defect as `CLOSED_PHASES` freezing at F4, in prose instead of in a
    tuple, and it is caught the same way: the closed list is derived from
    `docs/HANDOFF.md` rather than written down twice.
    """
    import re

    from tests.phases import closed_phases

    doc = (pathlib.Path(__file__).resolve().parents[2]
           / "docs" / "cognitive-contracts.md").read_text(encoding="utf-8")
    closed = set(closed_phases())
    offenders = []
    for row in doc.splitlines():
        if not row.startswith("| `") or "unemitted until" not in row:
            continue
        for phase in re.findall(r"unemitted until (F\d+)", row):
            if phase in closed:
                offenders.append((row.split("|")[1].strip(), phase))
    assert offenders == [], (
        f"{offenders} defer a span to a phase that has shipped. Either it is emitted "
        "now and the row should say by what, or the phase did not do it and the row "
        "should say THAT — a table that promises a closed phase will act is a table a "
        "new session believes.")


def test_the_declared_but_unemitted_spans_are_the_ones_we_think():
    """Pinned by measurement, so a span gaining or losing an emitter is deliberate.

    THERE ARE TWO EMITTERS, AND THE FIRST VERSION OF THIS TEST KNEW ABOUT ONE. It
    scanned for `otel.record(otel.<NAME>, ...)` and reported `retrieval.search`
    unemitted — while `rag.py` emits it through `otel.span(otel.RETRIEVAL, ...)`, the
    context-manager form, which is exactly what the span table says is **built**. The
    test was wrong and the document was right, which is the outcome to hope for from a
    detector: it disagreed with something already measured, and the disagreement was
    the bug.

    Both `span` and `record` call `start_as_current_span`, so both count. Parsed with
    `ast` rather than grepped, because `otel.py` lists every constant in one tuple and
    three other modules mention `RETRIEVAL` in prose about plan mode.
    """
    import ast

    emitters = {"record", "span"}
    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    emitted: set[str] = set()
    for path in sorted(app.rglob("*.py")):
        if path.name == "otel.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if not (isinstance(fn, ast.Attribute) and fn.attr in emitters):
                continue
            for arg in node.args[:1]:
                if isinstance(arg, ast.Attribute):
                    emitted.add(arg.attr)

    declared = {name for name in dir(otel)
                if name.isupper() and isinstance(getattr(otel, name), str)
                and getattr(otel, name) in otel.SPAN_NAMES}
    unemitted = {getattr(otel, name) for name in declared - emitted}
    assert unemitted == {"research.mission", "experience.retrieve", "agent.invoke",
                         "answer.synthesize"}, (
        f"the unemitted spans are now {sorted(unemitted)}. If one gained an emitter, "
        "say so in the span table of docs/cognitive-contracts.md; if one lost its "
        "emitter, that is a regression in the trace.")


def test_the_module_no_longer_claims_spans_it_does_not_emit():
    """The specific rot this phase cleaned up, kept from growing back."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "app" / "otel.py").read_text(
        encoding="utf-8")
    for stale in ("agent.turn", "execute_tool"):
        # Allowed in the historical note; not as a claim about what is emitted.
        assert stale not in otel.SPAN_NAMES
    assert "gen_ai instrumentation" not in source
