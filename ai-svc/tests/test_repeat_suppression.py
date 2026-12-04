"""Cross-turn repeat suppression: a call this conversation already paid for.

WHAT THIS COVERS, and what it deliberately does not. `MAX_IDENTICAL_CALLS` has
always capped a repeat WITHIN a turn (`identical_calls` is minted at the top of
`stream_reply` and dies with it), and `_dead_end_refusal` has always covered a
call that FAILED or broke the model. A call that SUCCEEDED had nothing at all
stopping the next turn from re-dispatching it verbatim — which is the waste
CLAUDE.md records for test 7: "the next turn re-measured the package (55 s) and
reasoned 'the previous turn may have FABRICATED'". `brain.settled` is the other
half of the dead-end record, on the same durable substrate, and these tests are
what pin it.

THE ONE THAT MATTERS is `test_a_settled_call_is_refused_after_a_process_restart`:
`forget_conversation()` empties the process carry and leaves the store alone,
which is exactly what the `--reload-dir app` reload at 13:36 did. Suppression
that only worked inside one process would be the test-7 defect again, wearing a
new mechanism.

No network, no workbook, no recalculation: the model is scripted and `dispatch`
is a lambda that counts its calls.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import brain, evidence


# ── scripted fake LLM (same shape as tests/test_brain.py) ─────────────────────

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
        self.calls.append({**kwargs,
                           "messages": [{**m} for m in kwargs.get("messages") or []]})
        chunks = self.rounds[min(len(self.calls) - 1, len(self.rounds) - 1)]

        async def _stream():
            for c in chunks:
                yield c
        return _stream()


# ── fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def store():
    """A private conversation store. The rootdir `conftest._isolate_state` has
    already repointed `settings.DB_PATH` and reset `conversations._conn`; this
    only has to create the schema in it."""
    from app import conversations as cv
    cv.init_db()
    return cv


@pytest.fixture(autouse=True)
def _clean_carry():
    """The carry is process-global; no test may inherit another's."""
    brain.forget_conversation()
    yield
    brain.forget_conversation()


FILE_A = "a" * 32
FILE_B = "b" * 32


def _ctx(cid: str, file_id: str = FILE_A) -> dict:
    return {"conversation_id": cid, "file_id": file_id,
            "file_path": f"/uploads/{file_id}_book.xlsx"}


def _turn(cid: str, rounds: list[list], dispatch, *, file_id: str = FILE_A,
          monkeypatch=None, question: str = "what does that change give?"):
    """One real `stream_reply` turn against a scripted model. Returns (llm, events)."""
    llm = FakeLLM(rounds)
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    monkeypatch.setattr(brain.toolkit, "dispatch", dispatch)

    async def _go():
        return [e async for e in brain.stream_reply(
            [{"role": "user", "content": question}], _ctx(cid, file_id))]

    return llm, asyncio.run(_go())


def _persist_turn(store, cid: str, events_: list[dict]) -> None:
    """What `main.py` does after the `done` event, and nothing else.

    The ledger is written with the assistant message — `brain` never writes it —
    and `conversation_refs` rebuilds the carry's refs from exactly these rows. A
    restart test that skipped this would be testing a carry that was never saved.
    """
    done = events_[-1]
    assert done["type"] == "done", done
    store.append(cid, "assistant", "answer",
                 tokens={"prompt": 1, "completion": 1}, ledger=done["ledger"])


PACKAGE = {"changes": {"roof_insulation_thickness_mm": 500,
                       "window_frame_component": "09ud-Enersign"}}
PACKAGE_JSON = json.dumps(PACKAGE)


def _after():
    """The one piece of evidence turn 1 buys: the after-value of the package."""
    return evidence.cell_ref("Verification!I36",
                             label="specific heating demand after the package",
                             value=25.51, unit="kWh/(m²a)", exact=True)


def _after_ref():
    return _after().to_dict()


def _counting_dispatch():
    """A dispatch that records every call it is actually asked to run."""
    seen: list[tuple] = []

    def _d(name, args, ctx, request_id=None):
        # A minimal payload: `tool_spec` logs "output violates its own schema" for
        # it and DELIVERS IT ANYWAY by design ("this wave validates to find out how
        # wrong the specs are, not to refuse payloads"). It shapes the model's
        # rendered text and nothing this module tests, which is the evidence and
        # the dispatch decision.
        seen.append((name, json.dumps(args, sort_keys=True)))
        return evidence.result({"heating_demand": 25.51}, [_after()])

    return seen, _d


def _tool_results(events_: list[dict]) -> list[dict]:
    return [e for e in events_ if e["type"] == "tool_result"]


# ── the headline: it survives a process restart ──────────────────────────────

def test_a_settled_call_is_refused_after_a_process_restart(store, monkeypatch):
    """Turn 1 pays for the measurement, the worker is reloaded, turn 2 does not
    pay again — and is handed the id and the number instead of a bare refusal.

    `forget_conversation()` IS the reload: it empties `_CARRY` and leaves the
    database alone, which is what `--reload-dir app` did at 13:36 on 2026-08-21.
    """
    cid = store.create("T")["id"]

    seen1, d1 = _counting_dispatch()
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="Heating falls to 25.51 kWh/(m²a).")]],
                   d1, monkeypatch=monkeypatch)
    assert seen1 == [("evaluate_change", json.dumps(PACKAGE, sort_keys=True))]
    _persist_turn(store, cid, ev1)

    brain.forget_conversation()                      # ← the reload
    assert brain._CARRY == {}

    seen2, d2 = _counting_dispatch()
    _, ev2 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="Still 25.51 kWh/(m²a).")]],
                   d2, monkeypatch=monkeypatch)

    # The 55-second call was NOT run.
    assert seen2 == []
    result = _tool_results(ev2)[0]
    assert result["ok"] is False
    # …and the refusal hands the evidence back, which is the whole point: the
    # measured turn re-ran the package because it did not trust that it had the
    # number, so "you already ran that" on its own is the message it disbelieved.
    # The wire key is `error` (events.tool_result), not `error_message` — that is
    # the KEYWORD it is passed under. Checked against the built event rather than
    # assumed: events.tool_result(..., error_message="E") emits {"error": "E"}.
    assert "already ran to completion" in result["error"]
    assert _after_ref()["ref_id"] in result["error"]
    assert "25.51" in result["error"]
    assert "55s" in result["error"]
    # …and the loop still classifies it as its own kind, not as a dead end.
    assert "dead end" not in result["error"].lower()


def test_the_refusal_costs_no_tool_time(store, monkeypatch):
    """A refused call reports ~0 ms — that is what separates a call that RAN and
    failed from one refused before dispatch, once the stream is gone."""
    cid = store.create("T")["id"]
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev1)
    brain.forget_conversation()

    _, ev2 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)

    assert _tool_results(ev2)[0]["ms"] < 200.0


def test_the_next_turn_is_told_before_it_ever_emits_the_call(store, monkeypatch):
    """The notice is the cheap half. A refusal still burns a round against the
    round ceiling; a turn that never emits the repeat spends nothing."""
    cid = store.create("T")["id"]
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev1)
    brain.forget_conversation()

    llm, _ = _turn(cid, [[_chunk(content="It is 25.51 kWh/(m²a).")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)

    systems = "\n".join(m["content"] for m in llm.calls[0]["messages"]
                        if m["role"] == "system")
    assert "ALREADY MEASURED IN THIS CONVERSATION" in systems
    assert "evaluate_change" in systems
    assert _after_ref()["ref_id"] in systems
    assert "25.51" in systems


# ── the guard rails, each of which is a way this could be wrong ──────────────

def test_a_different_workbook_is_not_suppressed(store, monkeypatch):
    """`file_path` is an OPTIONAL argument on every file tool and `ctx["file_id"]`
    is resolved per REQUEST in `main.ask`, so the arguments alone do not identify
    the workbook. Suppressing on arguments alone would hand workbook A's number
    back as the answer for workbook B — accepted, reported applied, and wrong."""
    cid = store.create("T")["id"]
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch, file_id=FILE_A)
    _persist_turn(store, cid, ev1)
    brain.forget_conversation()

    seen2, d2 = _counting_dispatch()
    _turn(cid, [[_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", PACKAGE_JSON)])],
                [_chunk(content="ok")]],
          d2, monkeypatch=monkeypatch, file_id=FILE_B)

    assert seen2 == [("evaluate_change", json.dumps(PACKAGE, sort_keys=True))]


def test_a_cheap_tool_is_never_settled_and_never_suppressed(store, monkeypatch):
    """The A6 lesson, applied here. A gate that fired on 2-second graph walks
    would be green while the 55-second recalc it exists for stayed unsuppressed.
    Measured through this module's own scheduler: read_file 2.0 s against
    evaluate_change 55.0 s, and EXPENSIVE_TOOL_S is 10.0."""
    assert brain.tool_cost_s("read_file") < brain.EXPENSIVE_TOOL_S
    assert brain.tool_cost_s("evaluate_change") >= brain.EXPENSIVE_TOOL_S

    cid = store.create("T")["id"]
    args = '{"target": "Verification!I36"}'
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "read_file", args)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev1)
    assert brain.known_settled(cid) == []

    brain.forget_conversation()
    seen2, d2 = _counting_dispatch()
    _turn(cid, [[_chunk(tool_calls=[_tc(0, "t2", "read_file", args)])],
                [_chunk(content="ok")]],
          d2, monkeypatch=monkeypatch)

    assert seen2 == [("read_file", json.dumps({"target": "Verification!I36"},
                                              sort_keys=True))]


@pytest.mark.parametrize("name", ["evaluate_change", "sweep_changes", "propose_change",
                                  "audit_file", "compare_files",
                                  "review_certification_submission"])
def test_every_tool_the_unit_exists_for_is_in_scope(name):
    """The six the suppression must cover, priced by the scheduler rather than by
    a second list somebody has to remember to edit."""
    assert brain.tool_cost_s(name) >= brain.EXPENSIVE_TOOL_S


def test_a_call_whose_evidence_no_longer_resolves_runs_again(store, monkeypatch):
    """Suppression is only honest while the number is still citable. If the refs
    have aged out of the carry, paying for the measurement again is correct —
    the alternative is an answer with a hole where a number should be."""
    cid = store.create("T")["id"]
    brain.remember_settled(cid, [{"tool": "evaluate_change", "file": FILE_A,
                                  "key": brain._canon(PACKAGE),
                                  "refs": ["cdeadbeef01"]}])   # never in any ledger
    brain.forget_conversation()

    seen, d = _counting_dispatch()
    _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                [_chunk(content="ok")]],
          d, monkeypatch=monkeypatch)

    assert seen == [("evaluate_change", json.dumps(PACKAGE, sort_keys=True))]


def test_a_partly_resolvable_measurement_is_not_suppressed(store):
    """All the refs, not any of them. Half a measurement cited is how a number
    goes missing from an answer, which is worse than paying for the re-run."""
    ref = _after_ref()
    record = {"tool": "evaluate_change", "file": FILE_A, "key": brain._canon(PACKAGE),
              "refs": [ref["ref_id"], "cdeadbeef01"], "count": 1}
    carried = {ref["ref_id"]: ref}

    assert brain._settled_resolvable(record, carried) == []
    assert brain._settled_repeat_refusal([record], "evaluate_change", FILE_A,
                                         PACKAGE, carried) is None
    assert brain._settled_notice([record], FILE_A, carried) == ""


def test_different_arguments_are_not_suppressed(store):
    ref = _after_ref()
    record = {"tool": "evaluate_change", "file": FILE_A, "key": brain._canon(PACKAGE),
              "refs": [ref["ref_id"]], "count": 1}
    carried = {ref["ref_id"]: ref}

    other = {"changes": {"roof_insulation_thickness_mm": 400}}
    assert brain._settled_repeat_refusal([record], "evaluate_change", FILE_A,
                                         other, carried) is None
    # …and argument ORDER must not make a repeat look new: `_canon` sorts keys.
    reordered = {"changes": {"window_frame_component": "09ud-Enersign",
                             "roof_insulation_thickness_mm": 500}}
    assert brain._settled_repeat_refusal([record], "evaluate_change", FILE_A,
                                         reordered, carried) is not None


def test_a_different_tool_with_the_same_arguments_is_not_suppressed(store):
    ref = _after_ref()
    record = {"tool": "evaluate_change", "file": FILE_A, "key": brain._canon(PACKAGE),
              "refs": [ref["ref_id"]], "count": 1}
    assert brain._settled_repeat_refusal([record], "propose_change", FILE_A,
                                         PACKAGE, {ref["ref_id"]: ref}) is None


def test_a_turn_with_no_workbook_matches_nothing(store):
    """Knowledge mode. `settled` is only ever written with a real file id, so an
    empty one must match nothing rather than matching every record with one."""
    ref = _after_ref()
    record = {"tool": "evaluate_change", "file": FILE_A, "key": brain._canon(PACKAGE),
              "refs": [ref["ref_id"]], "count": 1}
    assert brain._settled_for_file([record], None) == []
    assert brain._settled_for_file([record], "") == []
    assert brain._settled_repeat_refusal([record], "evaluate_change", None,
                                         PACKAGE, {ref["ref_id"]: ref}) is None


# ── what is recorded, and what is not ────────────────────────────────────────

def test_a_failed_expensive_call_is_a_dead_end_and_not_a_settled_one(store, monkeypatch):
    cid = store.create("T")["id"]
    fail = lambda *a, **k: evidence.error("Variants!G614 breaks the model")  # noqa: E731
    _, ev = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                        [_chunk(content="ok")]],
                  fail, monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev)

    assert brain.known_settled(cid) == []
    assert [d["kind"] for d in brain.known_dead_ends(cid)] == ["failed_call"]


def test_an_expensive_call_that_minted_no_evidence_is_not_settled(store, monkeypatch):
    """Suppressing it would refuse the re-run while handing nothing back to cite —
    strictly worse than paying for the re-run."""
    cid = store.create("T")["id"]
    empty = lambda *a, **k: evidence.result({"note": "nothing to cite"}, [])  # noqa: E731
    _, ev = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                        [_chunk(content="ok")]],
                  empty, monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev)

    assert brain.known_settled(cid) == []


def test_arguments_too_large_to_key_on_are_not_recorded():
    """Clipping the key would let two different large sweeps collide on one
    truncated string — a false suppression of a 60-second measurement. Not
    recording is the safe direction: never suppressed, never mis-suppressed."""
    big = {"variants": [{"note": "x" * 200} for _ in range(40)]}
    assert len(brain._canon(big)) > brain.SETTLED_KEY_MAX_CHARS
    res = evidence.result({"ok": 1}, [_after()])
    assert brain._settled_from_result("sweep_changes", FILE_A, big, res) == []

    small = {"variants": [{"roof_insulation_thickness_mm": t}
                          for t in (150, 200, 250, 300)]}
    assert len(brain._canon(small)) <= brain.SETTLED_KEY_MAX_CHARS
    assert brain._settled_from_result("sweep_changes", FILE_A, small, res)


def test_a_result_with_no_file_id_is_not_recorded():
    res = evidence.result({"ok": 1}, [_after()])
    assert brain._settled_from_result("evaluate_change", None, PACKAGE, res) == []
    assert brain._settled_from_result("evaluate_change", "", PACKAGE, res) == []


def test_the_newest_settled_calls_are_the_ones_kept(store):
    cid = store.create("T")["id"]
    for i in range(brain.SETTLED_MAX + 5):
        brain.remember_settled(cid, [{"tool": "evaluate_change", "file": FILE_A,
                                      "key": brain._canon({"n": i}),
                                      "refs": [f"c{i:010d}"]}])
    kept = brain.known_settled(cid)
    assert len(kept) == brain.SETTLED_MAX
    assert kept[-1]["key"] == brain._canon({"n": brain.SETTLED_MAX + 4})
    assert kept[0]["key"] == brain._canon({"n": 5})


def test_a_record_that_cannot_be_keyed_is_never_stored(store):
    cid = store.create("T")["id"]
    brain.remember_settled(cid, [
        {"file": FILE_A, "key": "{}", "refs": ["c1"]},                 # no tool
        {"tool": "evaluate_change", "key": "{}", "refs": ["c1"]},      # no file
        {"tool": "evaluate_change", "file": FILE_A, "refs": ["c1"]},   # no key
        {"tool": "evaluate_change", "file": FILE_A, "key": "{}"},      # no refs
    ])
    assert brain.known_settled(cid) == []


# ── the durable record ───────────────────────────────────────────────────────

def test_what_reaches_the_store_is_json_with_a_wall_clock_time(store):
    """Same rules as the dead ends: `_key` is a tuple and `at` is monotonic, so
    neither survives a process and neither is written."""
    cid = store.create("T")["id"]
    brain.remember_settled(cid, [{"tool": "evaluate_change", "file": FILE_A,
                                  "key": brain._canon(PACKAGE), "refs": ["c00000000a1"]}])

    item = store.get_carry(cid)["settled"][0]
    assert "_key" not in item
    assert isinstance(item["at"], str) and item["at"].startswith("20")
    assert item["tool"] == "evaluate_change" and item["file"] == FILE_A
    json.dumps(store.get_carry(cid))            # the column holds JSON, not repr()

    brain.forget_conversation()
    rebuilt = brain.known_settled(cid)[0]
    assert rebuilt["_key"] == ("evaluate_change", FILE_A, brain._canon(PACKAGE))
    assert isinstance(rebuilt["at"], float)     # monotonic again, and this process's
    assert rebuilt["at_iso"] == item["at"]


def test_a_stored_record_missing_part_of_its_key_is_dropped_on_load(store):
    """A partial key is how a suppression fires on the wrong call. Dropping the
    record costs one re-run; keeping it could cost a wrong number."""
    assert brain._settled_from_db({"file": FILE_A, "key": "{}", "refs": ["c1"]}) is None
    assert brain._settled_from_db({"tool": "x", "key": "{}", "refs": ["c1"]}) is None
    assert brain._settled_from_db({"tool": "x", "file": FILE_A, "refs": ["c1"]}) is None
    assert brain._settled_from_db({"tool": "x", "file": FILE_A, "key": "{}",
                                   "refs": []}) is None
    assert brain._settled_from_db({"tool": "x", "file": FILE_A, "key": "{}",
                                   "refs": ["c1"]})["_key"] == ("x", FILE_A, "{}")


def test_the_carry_write_keeps_the_plan_and_the_dead_ends(store):
    """`set_carry` is a WHOLE-VALUE replace and `_persist_carry` rebuilds the dict
    from scratch every time. A field added to that dict must not evict the two
    that were already in it."""
    cid = store.create("T")["id"]
    brain.remember_pending(cid, [{"name": "sweep_changes", "args": {}, "reason": "r"}])
    brain.remember_dead_ends(cid, [{"kind": "breaks_model", "tool": "evaluate_change",
                                    "changes": {"window_frame_component": "09ud-Enersign"},
                                    "error": "Variants!G614 breaks the model"}])
    brain.remember_settled(cid, [{"tool": "evaluate_change", "file": FILE_A,
                                  "key": brain._canon(PACKAGE), "refs": ["c00000000a1"]}])

    stored = store.get_carry(cid)
    assert stored["pending"]["calls"][0]["name"] == "sweep_changes"
    assert len(stored["dead_ends"]) == 1
    assert len(stored["settled"]) == 1

    brain.forget_conversation()
    assert brain.known_dead_ends(cid)[0]["kind"] == "breaks_model"
    assert brain.known_settled(cid)[0]["tool"] == "evaluate_change"
    assert brain.take_pending(cid)["calls"][0]["name"] == "sweep_changes"


def test_a_conversation_whose_only_durable_record_is_settled_still_rebuilds(store):
    """The guard in `_merge_carry_from_db` takes an early return when the store
    held nothing. A settled-only conversation must not look like nothing, or the
    record would sit in the database and be unreachable."""
    cid = store.create("T")["id"]
    brain.remember_settled(cid, [{"tool": "audit_file", "file": FILE_A,
                                  "key": "{}", "refs": ["c00000000a1"]}])
    brain.forget_conversation()

    assert brain.known_settled(cid)[0]["tool"] == "audit_file"


def test_an_unknown_conversation_reports_nothing_and_leaves_nothing_behind(store):
    assert brain.known_settled("never-seen") == []
    assert brain.known_settled("") == []
    assert brain._CARRY == {}


def test_a_repeat_that_got_through_re_stamps_rather_than_duplicating(store):
    cid = store.create("T")["id"]
    item = {"tool": "evaluate_change", "file": FILE_A,
            "key": brain._canon(PACKAGE), "refs": ["c00000000a1"]}
    brain.remember_settled(cid, [dict(item)])
    brain.forget_conversation()                      # ← the reload
    brain.remember_settled(cid, [dict(item)])

    settled = brain.known_settled(cid)
    assert len(settled) == 1 and settled[0]["count"] == 2


# ── what this unit deliberately did NOT change ───────────────────────────────

def test_the_within_turn_repeat_is_still_owned_by_max_identical_calls(store, monkeypatch):
    """Cross-turn only: the WITHIN-turn repeat belongs to `max_identical_calls`,
    not to this unit's `settled` record. Untouched by this unit.

    UPDATED 2026-09-17, and the update is the point. This used to assert
    `len(seen) == 2` and `brain.MAX_IDENTICAL_CALLS == 4` — i.e. it PINNED the
    defect: a second identical `evaluate_change` inside one turn ran, and four of
    them were structurally permitted at ~220 s of a 540 s tool budget. The bound
    is now cost-class-aware (`brain.max_identical_calls`), so a workbook-writing
    tool gets one and the second identical call is refused before dispatch, in
    0 s, with the numbers already in the ledger.

    The OWNERSHIP claim this test exists for is unchanged and is asserted below:
    the refusal comes from the identical-call cap, not from `settled`.

    MEASURED CAVEAT, stated because a mutation found it. Feeding this turn's own
    `learned_settled` into the refusal alongside the turn-start `settled` changes
    NOTHING — the whole battery still passes. The reason is the last assertion
    below: `carried` is snapshotted before the first round, so a ref this turn
    mints is not in it, `_settled_resolvable` finds nothing and no refusal is
    issued. The cross-turn-only property is therefore enforced twice over, and
    only the second enforcement is observable from outside.
    """
    cid = store.create("T")["id"]
    seen, d = _counting_dispatch()
    _, ev = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                        [_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", PACKAGE_JSON)])],
                        [_chunk(content="ok")]],
                  d, monkeypatch=monkeypatch)

    assert len(seen) == 1, "the identical recalculation must not be paid for twice"
    assert brain.max_identical_calls("evaluate_change") == 1
    assert brain.max_identical_calls("explain_number") == brain.MAX_IDENTICAL_CALLS == 4
    # The refusal is the identical-call cap's, NOT `settled`'s — which is what
    # "untouched by this unit" means, and the only thing this test is here for.
    refusal = next(e for e in ev if e["type"] == "tool_result" and e["ok"] is False)
    assert "has already run 1 time(s) this turn" in refusal["error"]
    assert "already measured" not in refusal["error"]
    # The second enforcement, measured: nothing this turn minted is carried yet.
    assert ev[-1]["usage"]["carried_available"] == 0


def test_a_record_whose_tool_is_no_longer_expensive_is_not_honoured(store):
    """The reader applies TODAY's price, not the price the record was written
    under. The cost classes are settings-driven — `BRAIN_RECALC_COST_S`,
    `BRAIN_SWEEP_COST_S` and friends are read from the environment — so a tool
    re-priced between releases leaves records behind that must stop suppressing.
    Without this the guard is only ever exercised through the recorder, which is
    why a mutation removing it survived the rest of this file.
    """
    ref = _after_ref()
    record = {"tool": "read_file", "file": FILE_A, "key": brain._canon({"target": "x"}),
              "refs": [ref["ref_id"]], "count": 1}
    assert brain.tool_cost_s("read_file") < brain.EXPENSIVE_TOOL_S
    assert brain._settled_repeat_refusal([record], "read_file", FILE_A,
                                         {"target": "x"}, {ref["ref_id"]: ref}) is None


def test_a_result_with_no_evidence_is_not_even_offered_for_recording():
    """`remember_settled` refuses a record with no refs, and `_settled_from_result`
    refuses to build one — two guards, and this pins the first. A record that
    suppresses a re-run while handing nothing back to cite is strictly worse than
    paying for the re-run.
    """
    empty = evidence.result({"note": "nothing to cite"}, [])
    assert brain._settled_from_result("evaluate_change", FILE_A, PACKAGE, empty) == []
    assert brain._settled_from_result("evaluate_change", FILE_A, PACKAGE,
                                      evidence.error("boom")) == []


def test_settled_is_not_a_redirect_and_therefore_ends_the_turn(store):
    """A3's classifier pin, CORRECTED for A4 (2026-08-31) — the claim is kept and
    the brittle half of how it was written is not.

    It used to assert the whole literal line
    ``redirect = failures.last_refusal_kind in ("unseen", "dead_end")``. A4 added a
    third member, ``"plan_mode"``: a call refused because plan mode is on is not
    wrong, it is EARLY, and the very next thing the model is told to do is present
    the plan that makes it callable — so counting it towards ``MAX_REFUSED_CALLS``
    (2) would let one round reaching for two writing tools force the answer before
    the plan the mode exists to produce could be written.

    That addition is a different unit's business and does not touch what THIS test
    is for, which is the single word `settled`: a settled repeat is the model
    ignoring evidence it has just been handed, and after two of those, forcing the
    answer is the correct terminal state — it already has the numbers. So the
    assertion now reads the tuple's MEMBERS instead of the line's bytes. That is
    strictly stronger here: it survives a reformat, and it still fails the moment
    `settled` is added or `unseen`/`dead_end` is removed, which is the whole of what
    it was ever guarding. The behaviour it decides is measured next door, in
    `test_a_settled_refusal_counts_towards_the_refusal_budget`.
    """
    src = Path(brain.__file__).read_text(encoding="utf-8")
    line = re.search(r"redirect = failures\.last_refusal_kind in \(([^)]*)\)", src)
    assert line, "the force-answer classifier is no longer one `in (...)` expression"
    members = set(re.findall(r'"([a-z_]+)"', line.group(1)))
    assert "settled" not in members
    assert {"unseen", "dead_end"} <= members


def test_a_settled_refusal_counts_towards_the_refusal_budget(store, monkeypatch):
    """The behaviour the line above decides, measured rather than read."""
    cid = store.create("T")["id"]
    _, ev1 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t1", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)
    _persist_turn(store, cid, ev1)
    brain.forget_conversation()

    seen2, d2 = _counting_dispatch()
    _, ev2 = _turn(cid, [[_chunk(tool_calls=[_tc(0, "t2", "evaluate_change", PACKAGE_JSON)])],
                         [_chunk(content="ok")]],
                   d2, monkeypatch=monkeypatch)

    assert ev2[-1]["usage"]["refused_calls"] == 1
    assert seen2 == []


def test_a_conversation_with_nothing_settled_gets_no_extra_prompt(store, monkeypatch):
    """The notice is emitted only when there IS something settled whose evidence
    resolves, so every existing conversation's prompt is byte-identical."""
    cid = store.create("T")["id"]
    llm, _ = _turn(cid, [[_chunk(content="The limit is n50 <= 0.6 h-1.")]],
                   _counting_dispatch()[1], monkeypatch=monkeypatch)

    systems = [m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system"]
    assert not any("ALREADY MEASURED" in s for s in systems)


def test_the_notice_is_bounded_but_the_refusal_is_not(store):
    """The notice rides on every turn's prompt, so only IT is capped. Measured
    unbounded on twelve twelve-variant sweeps with six refs each: 12,772
    characters over 85 lines. Bounded: 3,724 over 25 — the same range as
    `_dead_ends_notice` (12 lines) and `_carry_notice` (20 refs).

    The record the notice drops must still be REFUSED, or capping the advice
    would have quietly uncapped the spend.
    """
    carried, records = {}, []
    for i in range(brain.SETTLED_MAX):
        ids = []
        for j in range(6):
            r = evidence.cell_ref("Verification!I36", label=f"kpi {i}.{j}",
                                  value=25.0 + j, unit="kWh/(m²a)").to_dict()
            carried[r["ref_id"]] = r
            ids.append(r["ref_id"])
        records.append({"tool": "sweep_changes", "file": FILE_A,
                        "key": brain._canon({"n": i}), "refs": ids, "count": 1})

    notice = brain._settled_notice(records, FILE_A, carried)
    heads = [ln for ln in notice.splitlines() if ln.startswith("- ")]
    assert len(heads) == brain.SETTLED_NOTICE_RECORDS
    assert len(notice.splitlines()) <= 1 + brain.SETTLED_NOTICE_RECORDS * (
        1 + brain.SETTLED_NOTICE_REFS)
    # The oldest record is not in the notice…
    assert records[0]["refs"][0] not in notice
    # …and is refused all the same.
    assert brain._settled_repeat_refusal(records, "sweep_changes", FILE_A,
                                         {"n": 0}, carried) is not None


def test_the_notice_names_no_id_that_does_not_resolve(store):
    """A notice naming an unresolvable id would be teaching the model to write a
    citation this platform then counts in `unresolved_citations`."""
    ref = _after_ref()
    good = {"tool": "evaluate_change", "file": FILE_A, "key": brain._canon(PACKAGE),
            "refs": [ref["ref_id"]], "count": 2}
    gone = {"tool": "audit_file", "file": FILE_A, "key": "{}",
            "refs": ["cdeadbeef01"], "count": 1}

    notice = brain._settled_notice([good, gone], FILE_A, {ref["ref_id"]: ref})
    assert ref["ref_id"] in notice
    assert "cdeadbeef01" not in notice
    assert "audit_file" not in notice
    assert "(2x)" in notice


# ── the refusal that raised on the argument shape it exists to refuse ─────────

def _log_that_has_seen_a_miss():
    """A ledger primed exactly as a real turn primes it: one tool, one argument
    name, two lever names the tool has already said do not exist."""
    log = brain._FailureLog()
    log.missing["evaluate_change"] = {"changes": ["wall_uu", "roof_uu"]}
    return log


def test_a_dict_valued_argument_is_refused_and_not_raised_over():
    """`changes` IS a dict — CLAUDE.md's own worked example is
    `evaluate_change {"glazing_component": "95ud-Quadruple low-E glazing …"}` — so
    its repr routinely contains braces.

    The refusal text was an f-string that had ALREADY spliced `{value!r}` in, and
    then ran `.format(key_name)` over the result, which re-scans. Measured on this
    class before the fix::

        changes="plain_string"    -> the refusal text
        changes={'lever': 0.15}   -> KeyError: "'lever'"
        changes="{lever: value}"  -> KeyError: 'lever'

    The raise unwound to the turn-level `except Exception` and the user was told
    "the model provider is likely rejecting the request — check the backend log".
    the platform's own formatter, and the platform blamed DeepSeek for it.
    """
    log = _log_that_has_seen_a_miss()
    for value in ({"lever": 0.15}, "{lever: value}", "{0}", "{}", "{'a': '{b}'}",
                  ["{x}"], {"nested": {"deep": "{y}"}}):
        text = log.refusal("evaluate_change", {"changes": value})
        assert text and text.startswith("Refused before running: evaluate_change")


def test_the_refusal_still_names_the_argument_it_is_about():
    """`{0}` was only ever `key_name`. Dropping the second stage must not drop the
    substitution — a refusal that says "`{0}` is NOT banned" teaches nothing."""
    text = _log_that_has_seen_a_miss().refusal("evaluate_change", {"changes": "guess"})
    assert "`changes` is NOT banned" in text
    assert "{0}" not in text
    assert "wall_uu" in text and "roof_uu" in text


def test_the_probe_would_have_caught_the_old_bug():
    """Anti-vacuity: prove the fixture actually reaches the refusal branch, so a
    future change that stops it firing shows up as a failure here rather than as
    seven quiet passes above."""
    log = _log_that_has_seen_a_miss()
    assert log.refusal("evaluate_change", {"changes": "never_seen"}) is not None
    assert log.last_refusal_kind == "unseen"
    # …and that a value a payload DID put in front of the model runs instead, so
    # the branch is proven to discriminate rather than merely to fire. A refusal
    # that triggers on everything would pass every assertion above.
    log.saw("levers: wall_u, roof_u, window_uw")
    assert log.refusal("evaluate_change", {"changes": "wall_u"}) is None
    assert log.refusal("evaluate_change", {"changes": "wall_uuu"}) is not None
