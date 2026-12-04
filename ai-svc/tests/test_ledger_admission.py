"""O3 in the LIVE LOOP: a ref only becomes citable if its inputs can be opened.

``evidence.computed_ref`` refuses two fabrications at construction time, and
``evidence.Ledger.add`` refuses the third — an input ``ref_id`` naming nothing —
before it stores anything. ``tests/test_invariants_computed_ref.py`` owns the
unit proof of all three and pins every production ``computed_ref`` call site.

None of that ran in production. Measured on this branch on 2026-09-17:
``evidence.Ledger`` had **zero importers under `app/`** — the loop kept its
ledger as a plain ``dict[str, dict]`` — so the only place the rule executed on a
real turn was ``main._computed_input_gaps``, at the storage boundary, after the
answer had already reached the reader.

So these tests are about the LOOP, not the arithmetic. Every one of them drives
a real ``brain.stream_reply`` turn against a scripted model and a fake dispatch,
and asserts on what the turn PUBLISHED: the ``evidence`` event, the answer text
the reader sees, the ``done`` ledger, the carry the next turn inherits and the
counter ``/ops/turns`` sums. A unit test of ``_admit_refs`` would pass whether or
not anything called it, which is exactly the defect this closes.

The unbacked ref used throughout is not invented. It is the shape
``query_passivhaus_metric`` actually minted until W6.2, recorded in
``tests/test_invariants_computed_ref.py``::

    inputs=['surface_area=500.0', 'u_value=0.15']   -> missing: both

No network, no workbook, no recalculation.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import wait as wait_futures
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import brain, evidence, main


# ── scripted fake LLM (the shape tests/test_repeat_suppression.py uses) ───────

def _chunk(*, content: str = "", tool_calls=None, finish_reason=None):
    delta = SimpleNamespace(content=content or None, tool_calls=tool_calls,
                            reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta,
                                                    finish_reason=finish_reason)],
                           usage=None)


def _tc(index: int, call_id: str, name: str, args: str):
    return SimpleNamespace(index=index, id=call_id,
                           function=SimpleNamespace(name=name, arguments=args))


class FakeLLM:
    def __init__(self, rounds: list[list]):
        self.rounds = rounds
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.calls.append({**kwargs})
        chunks = self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]

        async def _stream():
            for c in chunks:
                yield c
        return _stream()


# ── fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def store():
    """A private conversation store; the rootdir fixture already moved DB_PATH."""
    from app import conversations as cv
    cv.init_db()
    return cv


@pytest.fixture(autouse=True)
def _clean_carry():
    """The carry is process-global; no test may inherit another's."""
    brain.forget_conversation()
    yield
    brain.forget_conversation()


@pytest.fixture()
def client():
    return TestClient(main.app)


FILE_ID = "a" * 32


def _ctx(cid: str) -> dict:
    return {"conversation_id": cid, "file_id": FILE_ID,
            "file_path": f"/uploads/{FILE_ID}_book.xlsx"}


# ── the refs ─────────────────────────────────────────────────────────────────

def _demand():
    """A measured cell: the honest half of every result below."""
    return evidence.cell_ref("Verification!I36",
                             label="specific heating demand",
                             value=25.51, unit="kWh/(m²a)", exact=True)


def _unbacked():
    """The fabrication: a derived number naming inputs nothing can open."""
    return evidence.computed_ref("transmission_coefficient",
                                 label="H_T of the wall",
                                 inputs=["surface_area=500.0", "u_value=0.15"],
                                 value=75.0, unit="W/K")


def _margin():
    """A SOUND derivation: it names the measured cell above."""
    return evidence.computed_ref("margin", label="Margin to the 15 kWh limit",
                                 inputs=[_demand().ref_id], value=10.51,
                                 unit="kWh/(m²a)")


def _dispatch_returning(*refs):
    """A dispatch that returns one fixed result, through ``evidence.result``."""
    def _d(name, args, ctx, request_id=None):
        return evidence.result({"heating_demand": 25.51}, list(refs))
    return _d


def _turn(cid: str, rounds: list[list], dispatch, *, monkeypatch,
          question: str = "what is the transmission coefficient?", llm_out=None):
    """One real ``stream_reply`` turn. Returns its events.

    ``llm_out`` collects the ``FakeLLM``, for the tests that need to read what
    the model was actually shown rather than what the client was.
    """
    llm = FakeLLM(rounds)
    if llm_out is not None:
        llm_out.append(llm)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)

    async def _go():
        return [e async for e in brain.stream_reply(
            [{"role": "user", "content": question}], _ctx(cid))]

    return asyncio.run(_go())


def _of(events_: list[dict], kind: str) -> list[dict]:
    return [e for e in events_ if e["type"] == kind]


def _answer(events_: list[dict]) -> str:
    return "".join(e["text"] for e in _of(events_, "text"))


def _published(events_: list[dict]) -> set[str]:
    """Every ref id the turn told the client it could cite."""
    ids = {r["ref_id"] for e in _of(events_, "evidence") for r in e["refs"]}
    return ids | {r["ref_id"] for r in _of(events_, "done")[-1]["ledger"]}


CALL_ONE = [_chunk(tool_calls=[_tc(0, "t1", "read_file", "{}")])]


# ══ the decisive one ══════════════════════════════════════════════════════════

def test_a_derived_ref_whose_inputs_open_onto_nothing_never_becomes_citable(
        monkeypatch, store):
    """One turn, one tool, two refs: a measured cell and a fabrication.

    This is the test that fails if the loop goes back to admitting whatever a
    tool hands it. It asserts the whole chain a refusal has to complete —
    uncitable on the wire, uncitable on screen, uncited in the record, gone from
    the carry, and counted.
    """
    cid = store.create("T")["id"]
    demand, orphan = _demand(), _unbacked()

    events_ = _turn(
        cid,
        [CALL_ONE,
         [_chunk(content=f"Demand is 25.51 kWh/(m²a) [{demand.ref_id}] and H_T "
                         f"is 75.0 W/K [{orphan.ref_id}].")]],
        _dispatch_returning(demand, orphan), monkeypatch=monkeypatch)

    done = _of(events_, "done")[-1]

    # 1. THE GOOD REF SURVIVED. Enforcement that costs the reader a measured
    #    cell because another ref in the same result was unsound is worse than
    #    no enforcement — and `Ledger.add` refuses the batch, so this is the
    #    property a naive try/except would lose.
    assert demand.ref_id in _published(events_)
    assert [r["ref_id"] for r in _of(events_, "evidence")[0]["refs"]] == [demand.ref_id]

    # 2. THE FABRICATION NEVER BECAME CITABLE, anywhere on the wire.
    assert orphan.ref_id not in _published(events_)

    # 3. WHAT THE READER SEES. The unknown citation blocks the final candidate,
    #    not the valid evidence ledger. Neither the fabricated claim nor its
    #    unresolved marker may leak through publication or into replay.
    answer = _answer(events_)
    assert answer
    assert "25.51" not in answer and "75.0" not in answer
    assert orphan.ref_id not in answer
    assert "[?]" not in answer
    assert done["usage"]["answer_publication_blocked"] is True

    # 4. COUNTED, with enough detail to find the tool that minted it.
    usage = done["usage"]
    assert usage["computed_input_refusals"] == 1
    assert usage["computed_input_refusal_details"] == [
        {"tool": "read_file", "ref": orphan.ref_id,
         "missing": ["surface_area=500.0", "u_value=0.15"]}]
    # …and the citation of it is counted as the fabrication it is, by the
    # counter that already existed for exactly this.
    assert usage["unresolved_citations"] == 1

    # 5. AND IT IS NOT INHERITED. The carry is written from the ledger, so a
    #    refused ref cannot come back as citable evidence next turn.
    assert orphan.ref_id not in brain.carried_refs(cid)
    assert demand.ref_id in brain.carried_refs(cid)

    # 6. The tool's own result is still whole in the trajectory: a defect that
    #    left no trace anywhere a person looks would be its own problem.
    assert [r["ref_id"] for r in _of(events_, "tool_result")[0]["evidence"]] == [
        demand.ref_id, orphan.ref_id]


def test_the_model_is_not_offered_an_id_it_would_be_punished_for_citing(
        monkeypatch, store):
    """The other side of the refusal, and the one a reader never sees.

    ``_tool_message`` hands the model a block named ``citable_evidence`` and the
    system prompt tells it to cite from that block. Leaving a refused id in it
    would be the platform naming a source, inviting a citation, and then
    rewriting the citation to ``[?]`` — a trap of our own making. The tool's
    payload still carries whatever number the tool computed, so the model can
    still see it; what it cannot do is take an id for it.
    """
    cid = store.create("T")["id"]
    demand, orphan = _demand(), _unbacked()
    llm: list[FakeLLM] = []

    _turn(cid, [CALL_ONE, [_chunk(content="done.")]],
          _dispatch_returning(demand, orphan), monkeypatch=monkeypatch,
          llm_out=llm)

    # The second model call carries the tool message the first round produced.
    tool_messages = [m for m in llm[0].calls[1]["messages"] if m["role"] == "tool"]
    shown = "\n".join(str(m["content"]) for m in tool_messages)
    assert demand.ref_id in shown
    assert orphan.ref_id not in shown, (
        "a refused ref was offered to the model as citable evidence")


def test_the_refusal_does_not_depend_on_the_order_the_tool_listed_its_refs(
        monkeypatch, store):
    """The derived ref FIRST, and the sound one after it.

    A rule that read the list in order would refuse the sound derivation too
    (its input had not been seen yet) and admit nothing. The batch resolves
    against itself, which is the property ``Ledger.add`` also holds.
    """
    cid = store.create("T")["id"]
    demand, orphan, margin = _demand(), _unbacked(), _margin()

    events_ = _turn(cid, [CALL_ONE, [_chunk(content="done.")]],
                    _dispatch_returning(margin, orphan, demand),
                    monkeypatch=monkeypatch)

    published = _published(events_)
    assert margin.ref_id in published and demand.ref_id in published
    assert orphan.ref_id not in published
    assert _of(events_, "done")[-1]["usage"]["computed_input_refusals"] == 1


def test_a_derivation_resting_on_a_refused_derivation_is_refused_too(
        monkeypatch, store):
    """The fault is transitive, so the check runs to a fixed point.

    One pass admits this: ``downstream`` names an id that WAS in the batch. But
    that id is being refused, so after the first pass nothing can open it, and a
    derived number resting on an unopenable derived number is the same
    fabrication one level down. Caught here rather than at the storage boundary,
    where `main._computed_input_gaps` would have reported it after the reader
    had the answer.
    """
    cid = store.create("T")["id"]
    orphan = _unbacked()
    downstream = evidence.computed_ref("h_t_per_area", label="H_T per m²",
                                       inputs=[orphan.ref_id], value=0.36)

    events_ = _turn(cid, [CALL_ONE, [_chunk(content="done.")]],
                    _dispatch_returning(_demand(), orphan, downstream),
                    monkeypatch=monkeypatch)

    published = _published(events_)
    assert orphan.ref_id not in published
    assert downstream.ref_id not in published, (
        "a derivation whose only input was refused rests on nothing a reader "
        "can open")
    usage = _of(events_, "done")[-1]["usage"]
    assert usage["computed_input_refusals"] == 2
    assert {d["ref"] for d in usage["computed_input_refusal_details"]} == {
        orphan.ref_id, downstream.ref_id}


# ══ enforcement that refuses correct behaviour is worse than none ═════════════

def test_a_turn_whose_refs_are_all_clean_is_untouched(monkeypatch, store):
    """ANTI-VACUITY. A sound derivation and the cell it rests on, in one result.

    Every published byte has to be what it was before the guard existed: the
    same ``evidence`` delta, the same ``done`` ledger, the same citations in the
    answer. A guard that is merely quiet on the happy path is not enough — this
    asserts the happy path is IDENTICAL.
    """
    cid = store.create("T")["id"]
    demand, margin = _demand(), _margin()
    rows = [demand.to_dict(), margin.to_dict()]

    events_ = _turn(
        cid,
        [CALL_ONE,
         [_chunk(content=f"Demand is 25.51 kWh/(m²a) [{demand.ref_id}], a margin "
                         f"of 10.51 kWh/(m²a) [{margin.ref_id}].")]],
        _dispatch_returning(demand, margin), monkeypatch=monkeypatch)

    done = _of(events_, "done")[-1]
    assert [e["refs"] for e in _of(events_, "evidence")] == [rows]
    assert done["ledger"] == rows
    assert done["lanes"] == {"exact_recalc": 1, "derived": 1}
    answer = _answer(events_)
    assert f"[{demand.ref_id}]" in answer and f"[{margin.ref_id}]" in answer
    assert "[?]" not in answer
    assert done["usage"]["computed_input_refusals"] == 0
    assert done["usage"]["computed_input_refusal_details"] == []
    assert done["usage"]["unresolved_citations"] == 0
    assert set(brain.carried_refs(cid)) == {demand.ref_id, margin.ref_id}


def test_a_derivation_on_a_ref_AN_EARLIER_TURN_published_survives(
        monkeypatch, store):
    """THE CARRY IS PART OF WHAT RESOLVES, and this is the false positive that
    would otherwise switch the guard off.

    Turn 1 measures the cell. Turn 2 derives from it and publishes only the
    derivation — which is legitimate, is what the carry exists for, and reads as
    a fabrication to any check that looks at this turn alone. ``Ledger.carried``
    is the same idea in the same module (`test_a_ref_carried_from_an_earlier_
    turn_resolves_and_is_not_a_fabrication`); here it is the live loop's carry.
    """
    cid = store.create("T")["id"]
    demand, margin = _demand(), _margin()

    _turn(cid, [CALL_ONE, [_chunk(content="measured.")]],
          _dispatch_returning(demand), monkeypatch=monkeypatch)
    assert demand.ref_id in brain.carried_refs(cid)

    events_ = _turn(
        cid,
        [[_chunk(tool_calls=[_tc(0, "t2", "kpi_breakdown", "{}")])],
         [_chunk(content=f"That leaves 10.51 kWh/(m²a) [{margin.ref_id}].")]],
        _dispatch_returning(margin), monkeypatch=monkeypatch,
        question="how much margin is there?")

    done = _of(events_, "done")[-1]
    assert margin.ref_id in _published(events_)
    assert done["usage"]["computed_input_refusals"] == 0
    assert f"[{margin.ref_id}]" in _answer(events_)
    assert "[?]" not in _answer(events_)


# ══ the asynchronous door: a result that lands after its turn ════════════════
#
# `_admit_refs` is called on the synchronous path. `_land_background` used to put
# a background result's refs into the carry with NO check at all — so the same
# tool, publishing the same fabrication, was refused when it answered in time and
# admitted when it did not. A recalculation is exactly the kind of call that
# overruns, which made the open door the likely one.


def _await_landing(cid: str) -> None:
    """Block until this conversation has no background call left running.

    The landing runs on the pool thread that finished the call, through the
    ``Future``'s own done-callback, so there is nothing to await directly.
    """
    deadline = time.monotonic() + 10
    while brain.background_tasks(cid) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not brain.background_tasks(cid), "the background call never landed"


def _land_in_background(cid: str, *refs, name: str = "kpi_breakdown",
                        resolvable=()) -> dict:
    """One background call, registered and landed the way production does.

    The platform's own pool, ``start_background``, and the ``Future``'s own
    done-callback doing the landing — no call to ``_land_background``, and none
    to ``_admit_refs``. The call is genuinely still running when it is
    registered, which is the only state the loop ever registers one in.

    Returns the landed record, popped as the next turn pops it.
    """
    payload = evidence.result({"heating_demand": 25.51}, list(refs))
    gate = threading.Event()

    def _slow_tool():
        gate.wait(10)      # released below; bounded so a failure cannot hang
        return payload

    fut = brain._BG_POOL.submit(_slow_tool)
    brain.start_background(cid, name, {}, fut, resolvable=list(resolvable))
    assert brain.background_tasks(cid), "the call was not registered as running"
    gate.set()
    wait_futures([fut], timeout=10)
    _await_landing(cid)
    landed = brain.take_landed(cid)
    assert len(landed) == 1, landed
    return landed[0]


def test_a_fabrication_that_lands_after_its_turn_is_refused_like_any_other(
        monkeypatch, store, client):
    """THE DECISIVE ONE for the asynchronous path, driven end to end.

    A real turn dispatches a tool it cannot wait for; the turn ends; the tool
    finishes on its own and lands. The fabrication in its result has to be as
    uncitable as one that arrives in time. Before this, it went straight into the
    carry through ``remember_refs`` and ``_landed_notice`` announced it to the
    next turn as "citable now" — the same ref, from the same tool, admitted or
    refused according to nothing but how long the call took.
    """
    cid = store.create("T")["id"]
    demand, orphan, margin = _demand(), _unbacked(), _margin()

    # A 2 s tool window against a call that does not return: the loop waits its
    # 1 s floor, registers the call as background and answers without it. The
    # same two constants `tests/test_brain.py` uses for level 3.
    monkeypatch.setattr(brain, "DEFAULT_TOOL_COST_S", 0.0)
    monkeypatch.setattr(brain, "ANSWER_RESERVE_S",
                        brain.settings.COPILOT_DEADLINE_S - 2.0)
    gate = threading.Event()

    def _dispatch(name, args, ctx, request_id=None):
        if name == "read_file":                    # in time, and sound
            return evidence.result({"demand": 25.51}, [demand])
        gate.wait(10)                              # …and this one overruns
        return evidence.result({"kpi": 25.51}, [margin, orphan])

    events_ = _turn(
        cid,
        [CALL_ONE,
         [_chunk(tool_calls=[_tc(0, "t2", "kpi_breakdown", "{}")])],
         [_chunk(content="One measurement is still running.")]],
        _dispatch, monkeypatch=monkeypatch)
    assert _of(events_, "done")[-1]["usage"]["background_tasks"] == 1, (
        "nothing was left running — the test never reached the background path")

    # 1. THE CALL SITE HANDS THE LANDER WHAT THE TURN COULD OPEN. Read while the
    #    call is still blocked, because this is what makes the check out there
    #    exact rather than generous: a tool's inputs were fixed when it was
    #    dispatched, so this is everything its refs may legitimately name.
    record = brain._background_records(cid)[0]
    assert demand.ref_id in {r.get("ref_id") for r in record["resolvable"]}, (
        "the loop did not pass the refs its turn had already published"
    )

    gate.set()
    _await_landing(cid)

    # 2. THE HOLE. The fabrication never reaches the carry, which is the only way
    #    a landed ref becomes citable at all.
    carried = brain.carried_refs(cid)
    assert orphan.ref_id not in carried, (
        "a derived ref naming inputs nothing can open became citable by landing "
        "in the background")
    # 3. …AND NOTHING SOUND WAS LOST WITH IT. The sibling derivation in the same
    #    result rests on the cell the same turn measured, so it lands exactly as
    #    it did before the guard existed.
    assert margin.ref_id in carried and demand.ref_id in carried

    # 4. The notice the next turn is given says "their ids resolve and are
    #    citable now" — so a refused id in it would be a trap of our own making.
    llm: list[FakeLLM] = []
    ev2 = _turn(cid, [[_chunk(content="Here it is.")]],
                _dispatch_returning(), monkeypatch=monkeypatch,
                question="and now?", llm_out=llm)
    notice = "\n".join(m["content"] for m in llm[0].calls[0]["messages"]
                       if m["role"] == "system"
                       and "MEASURED SINCE YOUR LAST TURN" in m["content"])
    assert notice, "the landed result was never restated to the next turn"
    assert margin.ref_id in notice and orphan.ref_id not in notice

    # 5. COUNTED, where a person reads it. A refusal out of a turn has no `usage`
    #    of its own, so the turn that collects the landed result reports it — the
    #    same convention `landed_results` uses, into the same key `/ops/turns`
    #    already sums.
    done2 = _of(ev2, "done")[-1]
    assert done2["usage"]["landed_results"] == 1
    assert done2["usage"]["computed_input_refusals"] == 1
    assert done2["usage"]["computed_input_refusal_details"] == [
        {"tool": "kpi_breakdown", "ref": orphan.ref_id,
         "missing": ["surface_area=500.0", "u_value=0.15"],
         # Marked, because the turn it is attributed to is NOT the turn it
         # happened in and a reader must be able to tell.
         "background": True}]

    store.append(cid, "assistant", "Here it is.", tokens=done2["usage"],
                 ledger=done2["ledger"])
    body = client.get("/ops/turns").json()
    assert body["integrity_totals_in_window"]["computed_input_refusals"] == 1

    # 6. And it is popped exactly once: a third turn does not re-report it.
    ev3 = _turn(cid, [[_chunk(content="ok")]], _dispatch_returning(),
                monkeypatch=monkeypatch, question="anything else?")
    assert _of(ev3, "done")[-1]["usage"]["computed_input_refusals"] == 0


def test_a_sound_background_result_lands_exactly_as_it_did_before(store):
    """ANTI-VACUITY for the asynchronous path.

    Enforcement that refuses correct behaviour is worse than no enforcement, and
    the landed record is read by ``_landed_notice`` and by ``remember_refs``. So
    a clean result must land byte for byte as it did: the tool's own rows, in the
    tool's own order, and nothing counted.
    """
    cid = store.create("T")["id"]
    demand, margin = _demand(), _margin()

    landed = _land_in_background(cid, demand, margin)

    assert landed["refs"] == [demand.to_dict(), margin.to_dict()]
    assert landed["ok"] is True and landed["name"] == "kpi_breakdown"
    assert set(brain.carried_refs(cid)) == {demand.ref_id, margin.ref_id}
    assert brain.take_ref_refusals(cid) == []
    assert margin.ref_id in brain._landed_notice([landed])


def test_a_landing_may_rest_on_what_an_EARLIER_TURN_established(
        monkeypatch, store):
    """The live carry is part of what resolves out there.

    The false positive this avoids is the one that gets an invariant switched
    off: turn 1 measures the cell, a background call started later derives from
    it and publishes only the derivation. Legitimate, and a fabrication to any
    check that cannot see the carry.
    """
    cid = store.create("T")["id"]
    demand, margin = _demand(), _margin()

    _turn(cid, [CALL_ONE, [_chunk(content="measured.")]],
          _dispatch_returning(demand), monkeypatch=monkeypatch)
    assert demand.ref_id in brain.carried_refs(cid)

    landed = _land_in_background(cid, margin)      # …carrying no snapshot at all

    assert landed["refs"] == [margin.to_dict()]
    assert margin.ref_id in brain.carried_refs(cid)
    assert brain.take_ref_refusals(cid) == []


def test_a_landing_may_rest_on_a_ref_its_own_turn_had_not_yet_carried(
        store):
    """The dispatch-time snapshot, which is the hard half of this.

    A turn's ledger reaches the carry only at the very end of the turn
    (``remember_refs``), and a background future can complete before that. The
    input here is in NEITHER the batch nor the carry — only in what the turn
    could already open when it dispatched the call — and refusing it would
    refuse a correct derivation for the timing of a thread.
    """
    cid = store.create("T")["id"]
    demand, margin = _demand(), _margin()
    assert brain.carried_refs(cid) == {}, "the carry must be empty for this one"

    landed = _land_in_background(cid, margin, resolvable=[demand.to_dict()])

    assert landed["refs"] == [margin.to_dict()]
    assert margin.ref_id in brain.carried_refs(cid)
    assert brain.take_ref_refusals(cid) == []


def test_and_without_that_snapshot_the_same_ref_is_refused(store):
    """…which is what makes the test above non-vacuous.

    Identical landing, empty snapshot: the derivation names an input nothing in
    this conversation can open, and is refused. If this went green too, the
    snapshot would be admitting nothing and the test above would be measuring
    the sun.
    """
    cid = store.create("T")["id"]
    margin = _margin()

    landed = _land_in_background(cid, margin, resolvable=[])

    assert landed["refs"] == []
    assert margin.ref_id not in brain.carried_refs(cid)
    assert brain.take_ref_refusals(cid) == [
        {"tool": "kpi_breakdown", "ref": margin.ref_id,
         "missing": [_demand().ref_id], "background": True}]


def test_a_landing_is_checked_to_a_fixed_point_out_there_too(store):
    """The same rule, so the same transitivity: a derivation resting on a
    refused derivation is refused with it, and both are counted."""
    cid = store.create("T")["id"]
    orphan = _unbacked()
    downstream = evidence.computed_ref("h_t_per_area", label="H_T per m²",
                                       inputs=[orphan.ref_id], value=0.36)

    landed = _land_in_background(cid, _demand(), orphan, downstream)

    assert [r["ref_id"] for r in landed["refs"]] == [_demand().ref_id]
    assert {r["ref"] for r in brain.take_ref_refusals(cid)} == {
        orphan.ref_id, downstream.ref_id}


def test_the_refusals_one_landing_can_leave_behind_are_bounded(store):
    """Process memory on a conversation nobody resumes. The cap is on the
    ROWS, and a landing this broken has already said so in the log."""
    cid = store.create("T")["id"]
    orphans = [evidence.computed_ref(f"method_{i}", label=f"o{i}",
                                     inputs=[f"nothing_{i}"], value=i)
               for i in range(brain.BACKGROUND_REFUSALS_MAX + 6)]

    _land_in_background(cid, *orphans)

    assert brain.carried_refs(cid) == {}
    assert len(brain.take_ref_refusals(cid)) == brain.BACKGROUND_REFUSALS_MAX


# ══ one rule, two doors ═══════════════════════════════════════════════════════

def test_the_loop_refuses_exactly_what_ledger_add_would_raise_on():
    """The loop does not re-implement the rule; it opens the other door onto it.

    ``evidence.unresolved_computed_inputs`` and ``Ledger.add`` share
    ``evidence._input_faults`` — that module's docstring says a live check and a
    durable check that disagree are worse than either alone. This pins the
    agreement on the one input that matters (WHICH ref is at fault) and the one
    deliberate difference (the batch door refuses the good ref with the bad one;
    the loop's does not).
    """
    demand, orphan = _demand(), _unbacked()

    admitted, refused = brain._admit_refs(
        [demand.to_dict(), orphan.to_dict()], resolvable=[])

    assert [r["ref_id"] for r in admitted] == [demand.ref_id]
    assert [f["ref_id"] for f in refused] == [orphan.ref_id]

    # The raising door, same batch, same (empty) context.
    with pytest.raises(ValueError) as exc:
        evidence.Ledger().add(demand, orphan)
    assert orphan.ref_id in str(exc.value)
    assert demand.ref_id not in str(exc.value)

    # …and what the loop admitted is exactly what that door accepts.
    kept = evidence.Ledger()
    kept.add(demand)
    assert len(kept) == 1


# ── the agreement, as a table rather than an example ─────────────────────────
#
# ``evidence.Ledger`` has no production caller for its CONTAINER half and keeps
# one deliberately (its own docstring says why): it is the executable
# specification of O3, and the raising door is the stricter statement of the rule
# the loop enforces through the reporting door. An architecture like that is only
# defensible if drift is impossible, so the agreement is pinned as a PROPERTY
# over a table of the cases where the two could plausibly diverge, not as one
# example:
#
#   for any batch and any resolvable set X,
#       Ledger(carried=X).add(*batch)   raises
#   exactly when
#       unresolved_computed_inputs(batch, also_resolvable=X)   is non-empty
#
# …and two more, which are what the loop adds on top of the rule rather than
# changes about it:
#
#   * `_admit_refs` refuses something exactly when the rule finds a fault; and
#   * whatever `_admit_refs` ADMITS, both doors then accept — the fixed point.
#     This is the clause that goes red if the iteration is removed from the loop,
#     because a chained fault survives a single pass.

_DOC_UNCONFIRMED = evidence.document_ref(
    "glazing-datasheet.pdf", label="Ug", text="Ug = 0.52 W/(m²K)", page=3,
    value=0.52, confirmed=False)
_DOC_CONFIRMED = evidence.document_ref(
    "glazing-datasheet.pdf", label="Ug", text="Ug = 0.52 W/(m²K)", page=3,
    value=0.52, confirmed=True)


def _on_doc(doc) -> evidence.EvidenceRef:
    """A derivation naming a document reading BY ID.

    Built from the id, not the object, because that is the only form that
    reaches either door: ``computed_ref`` rejects an unconfirmed document
    *object* at construction time, and ``Ledger.add`` hands its callers ids.
    """
    return evidence.computed_ref("u_w", label="Window U-value",
                                 inputs=[doc.ref_id], value=0.85)


def _chain(of) -> evidence.EvidenceRef:
    return evidence.computed_ref("h_t_per_area", label="H_T per m²",
                                 inputs=[of.ref_id], value=0.36)


#: ``(id, batch, resolvable, a fault is expected)``. The last column is the
#: table's own anti-vacuity check: a case that silently stopped being a fault
#: would otherwise keep proving the doors agree about nothing.
_AGREEMENT_CASES: list[tuple] = [
    ("the empty batch", [], [], False),
    ("no derived ref at all",
     [_demand(), evidence.passage_ref("PHPP manual", label="criteria")], [], False),
    ("a derivation naming nothing", [_unbacked()], [], True),
    ("…with a sound sibling in the same batch", [_demand(), _unbacked()], [], True),
    ("its input in the same batch", [_demand(), _margin()], [], False),
    ("…listed after it", [_margin(), _demand()], [], False),
    ("its input only in the carry, as a row", [_margin()], [_demand().to_dict()], False),
    ("its input only in the carry, as a bare id", [_margin()], [_demand().ref_id], False),
    ("the same batch with no carry at all", [_margin()], [], True),
    ("a chain resting on a fault", [_unbacked(), _chain(_unbacked())], [], True),
    ("a chain resting on the carry", [_margin(), _chain(_margin())],
     [_demand().to_dict()], False),
    ("a chain fully grounded in its own batch",
     [_demand(), _margin(), _chain(_margin())], [], False),
    ("an unconfirmed document reading in the batch",
     [_DOC_UNCONFIRMED, _on_doc(_DOC_UNCONFIRMED)], [], True),
    ("a confirmed one", [_DOC_CONFIRMED, _on_doc(_DOC_CONFIRMED)], [], False),
    ("an unconfirmed document reading in the carry", [_on_doc(_DOC_UNCONFIRMED)],
     [_DOC_UNCONFIRMED.to_dict()], True),
    # Deliberate, and pinned in tests/test_invariants_computed_ref.py: a bare id
    # resolves but its contents are unknown, so the confirmation half cannot run
    # and does not guess. Here only to prove BOTH doors do the same thing with it.
    ("…and as a bare id, which cannot be judged", [_on_doc(_DOC_UNCONFIRMED)],
     [_DOC_UNCONFIRMED.ref_id], False),
]


@pytest.mark.parametrize("batch,resolvable,expect_fault",
                         [c[1:] for c in _AGREEMENT_CASES],
                         ids=[c[0] for c in _AGREEMENT_CASES])
def test_the_two_doors_cannot_drift(batch, resolvable, expect_fault):
    """One rule, three entry points, one verdict about WHICH ref is at fault."""
    rows = [r.to_dict() for r in batch]
    by_id = {r.ref_id: r for r in batch}

    # Door 1 — the reporting one, which is what the loop and the storage
    # boundary both go through.
    faults = evidence.unresolved_computed_inputs(rows, also_resolvable=resolvable)
    assert bool(faults) == expect_fault, (
        "the table itself has drifted: this case no longer is what it says")

    # Door 2 — the raising one, batch-atomic, the executable specification.
    raised: Exception | None = None
    try:
        evidence.Ledger(carried=tuple(resolvable)).add(*batch)
    except ValueError as exc:
        raised = exc
    assert (raised is not None) == bool(faults), (
        f"the two doors disagree: raised={raised!r}, faults={faults!r}")
    if raised is not None:
        # …and they name the same refs, which is the part a count cannot show.
        for fault in faults:
            assert str(fault["ref_id"]) in str(raised)

    # Door 3 — the loop, whose only difference is the SHAPE of the verdict.
    admitted, refused = brain._admit_refs(rows, resolvable=list(resolvable))
    assert bool(refused) == bool(faults)
    assert {str(f["ref_id"]) for f in faults} <= {str(f["ref_id"]) for f in refused}, (
        "the loop admitted a ref the rule faulted")

    # THE FIXED POINT. What the loop admits must be clean by BOTH doors — not
    # merely have had its faulted rows removed once. A chained fault survives a
    # single pass, because the id it names was in the batch.
    assert evidence.unresolved_computed_inputs(admitted, also_resolvable=resolvable) == []
    evidence.Ledger(carried=tuple(resolvable)).add(
        *[by_id[r["ref_id"]] for r in admitted])          # must not raise


def test_a_row_with_no_ref_id_is_the_one_case_the_doors_cannot_share():
    """Named rather than left to be rediscovered as a divergence.

    ``Ledger.add`` takes ``EvidenceRef`` objects, and every one of those has a
    ``ref_id``; only the wire side can hold a row without one, and
    ``evidence.result`` cannot produce it (``to_dict`` always writes the id). So
    the doors cannot be compared on such a row — and they do not need to be: the
    loop DROPS it before checking, so it is never published, never carried and
    never citable, which is the same outcome as a refusal. The only difference is
    that it is not counted, and a row nothing can name is a row nothing can cite.
    """
    nameless = {"kind": "computed", "method": "mystery", "label": "?",
                "inputs": ["nothing_at_all"]}
    demand = _demand().to_dict()

    admitted, refused = brain._admit_refs([demand, nameless], resolvable=[])

    assert admitted == [demand] and refused == []
    # The reporting door, which indexes rows rather than objects, does fault it —
    # with `ref_id: None`, because that is all there is to report.
    assert [f["ref_id"] for f in
            evidence.unresolved_computed_inputs([demand, nameless])] == [None]
    # And nothing in production can mint one:
    assert "ref_id" in evidence.result(None, [_demand()])["evidence"][0]


def test_a_result_with_no_derived_ref_is_returned_untouched():
    """The ordinary case: nothing to resolve, no index built, same list back."""
    rows = [_demand().to_dict(),
            evidence.passage_ref("PHPP manual", label="criteria").to_dict()]

    assert brain._admit_refs(rows, resolvable=[]) == (rows, [])


# ══ and the count reaches a person ════════════════════════════════════════════

def test_the_refusal_count_is_summed_where_an_operator_reads_it(
        monkeypatch, store, client):
    """A count nobody sums is the instrument failure this repository has paid
    for twice, so the path is walked end to end: the loop writes the counter,
    the turn is stored the way ``main`` stores it, and ``GET /ops/turns``
    aggregates it into ``integrity_totals_in_window`` — not merely onto the
    per-turn row, which nothing totals.
    """
    cid = store.create("T")["id"]
    events_ = _turn(cid, [CALL_ONE, [_chunk(content="done.")]],
                    _dispatch_returning(_demand(), _unbacked()),
                    monkeypatch=monkeypatch)
    done = _of(events_, "done")[-1]
    store.append(cid, "assistant", "done.", tokens=done["usage"],
                 ledger=done["ledger"])

    body = client.get("/ops/turns").json()

    assert body["integrity_totals_in_window"]["computed_input_refusals"] == 1
    assert body["turns"][0]["computed_input_refusal_details"][0]["tool"] == "read_file"
    # The boundary counter is NOT the same population and must not be read as a
    # duplicate: the refused ref never reached the stored ledger, so the second
    # opinion sees nothing to report. That is the reason this counter exists
    # rather than reusing `boundary_computed_input_gaps`.
    assert "boundary_computed_input_gaps" in body["integrity_totals_in_window"]
    assert json.loads(json.dumps(done["usage"]))["computed_input_refusals"] == 1
