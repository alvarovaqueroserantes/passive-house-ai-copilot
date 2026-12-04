"""W1a — the job runner, and the serialisation rule that is its real content.

What this module has to prove, in the order the brief asks for it:

1. the defect the rule exists to close is REAL, reproduced here rather than
   quoted (``test_the_defect_*``);
2. a job row is written, before the work runs;
3. the four states ``ready: false`` used to collapse are four distinguishable
   ``status`` values;
4. the serialisation holds — a compile job and a live turn do not hold two
   workbooks;
5. a job started by owner A is invisible to owner B;
6. every ``job_output`` response ends with ``[status: …]``.

Nothing here compiles a real workbook: ``phpp_brain._compile_session`` is
replaced by a function that returns a stub session, so the LRU, the eviction and
the gate are exercised at full fidelity in milliseconds.  The real numbers this
unit was designed against were measured separately, on the real 9.73 MB
``PHPP_EN_V10.6_Variants_AKTUELL.xlsx`` with ``PLATFORM_PHPP_MAX_SESSIONS=1``, and are
recorded at the top of ``app/jobs_runner.py``: 70.20 s for the first
``get_session`` in a cold process, **4.98 s** for the next call after an
eviction, **0.0079 s** for the same call without one.
"""
from __future__ import annotations

import ast
import inspect
import re
import json
import textwrap
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import conversations, events, jobs_runner, main, phpp_brain
from app.settings import settings


ALICE = "alice@example.com"
BOB = "bob@example.com"


# ── fixtures ─────────────────────────────────────────────────────────────────
#
# ``conftest._isolate_state`` already repoints ``settings.DB_PATH``, the uploads
# directory and the graph cache for every test, and ``conversations.jobs_root``
# is DERIVED from ``settings.DB_PATH``, so job outputs follow that isolation with
# nothing to remember.  What is NOT isolated by it is this module's own process
# state: ``jobs_runner.slots`` is a module global (it mirrors a module-global
# LRU) and the two lane workers are long-lived daemon threads.  A test that left
# a lease held, or a job queued, would corrupt the NEXT test — and would do it
# across a DB_PATH change, so the job would write into somebody else's database.
# That is what this fixture exists to make impossible.


@pytest.fixture
def runner(monkeypatch):
    """A clean gate, a drained queue, and a short slot wait."""
    # 5 s rather than the production 600 s: a test that wedges the gate must fail
    # in seconds, not ten minutes.  Read at call time by ``_execute``, so this is
    # honest for jobs submitted after it.
    monkeypatch.setattr(jobs_runner, "JOB_SLOT_WAIT_S", 5.0)
    jobs_runner.slots.reset()
    yield jobs_runner
    # Release anything a failing test left behind, THEN drain — a lane worker
    # blocked on a lease nobody will release would otherwise hold this teardown
    # for the whole slot wait.
    jobs_runner.slots.reset()
    assert jobs_runner.drain(30.0), (
        "a job was still running at teardown; it would have written into the "
        "next test's database")
    jobs_runner.slots.reset()


@pytest.fixture
def one_slot(monkeypatch):
    """Production's LRU: exactly one compiled workbook resident."""
    monkeypatch.setattr(phpp_brain, "_MAX_SESSIONS", 1)
    return 1


@pytest.fixture
def stub_compile(monkeypatch):
    """``phpp_brain`` with its 70 s compile replaced by a stub session."""
    monkeypatch.setattr(phpp_brain, "_sessions", type(phpp_brain._sessions)())
    monkeypatch.setattr(phpp_brain, "_inflight", {})

    def _fake(key, file_path, file_id=None):
        return phpp_brain.BrainSession(graph=object(), knowledge=None,
                                       path=str(file_path), sha256=key)

    monkeypatch.setattr(phpp_brain, "_compile_session", _fake)
    return _fake


def _workbook(tmp_path: Path, name: str) -> Path:
    """A file with distinct bytes, so its content key is distinct."""
    p = tmp_path / name
    p.write_bytes(name.encode("utf-8") * 32)
    return p


def _registered_upload(tmp_path: Path, owner: str, name: str = "book.xlsx") -> tuple:
    """An upload as the platform stores one: visible name plus a registry row."""
    fid = uuid.uuid4().hex
    main._UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = main._UPLOAD_DIR / f"{fid}_{name}"
    dest.write_bytes(f"{fid}-{name}".encode("utf-8") * 64)
    conversations.register_upload(fid, owner, name, size_bytes=dest.stat().st_size)
    return fid, dest


class _Gate:
    """A job body that blocks until released, and records what it saw."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.seen: list = []

    def __call__(self):
        self.seen.append(jobs_runner.slots.snapshot())
        self.started.set()
        self.release.wait(20.0)
        return {"ok": True}


# ══ 1. the defect, reproduced ═════════════════════════════════════════════════

def test_the_defect_a_second_workbook_evicts_the_live_turns_session(
        tmp_path, one_slot, stub_compile):
    """``get_session`` evicts BEFORE it compiles, and production has one slot.

    This is the whole warrant for the rule.  ``phpp_brain.get_session`` runs::

        while len(_sessions) >= _MAX_SESSIONS:
            _sessions.popitem(last=False)

    so a background compile of a SECOND workbook removes whatever the live turn
    is grounded on, with no error, no event and no telemetry.  Measured on the
    real workbook (scratchpad ``m3.py``): the turn's next tool call then costs
    **4.98 s** against **0.0079 s** — a 630x penalty on a call the agent loop
    budgets 2.0 s for, and sixteen of the twenty-one core executors reach
    ``get_session``.
    """
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    key_a = phpp_brain._content_key(str(a))

    phpp_brain.get_session(str(a))                 # the live turn's workbook
    assert key_a in phpp_brain._sessions

    phpp_brain.get_session(str(b))                 # what a background warm does

    assert key_a not in phpp_brain._sessions, (
        "the live turn's session survived — if this ever passes, re-measure the "
        "eviction order in phpp_brain.get_session before relaxing the gate")
    assert len(phpp_brain._sessions) == 1


# ══ 2. the register ═══════════════════════════════════════════════════════════

def test_a_job_row_is_written_before_the_work_runs(runner, tmp_path):
    """The row is durable intent: it exists while the job is still ``queued``."""
    body = _Gate()
    job = jobs_runner.submit("unit_test", body, owner=ALICE)

    assert job["status"] == conversations.JOB_QUEUED
    assert job["owner"] == ALICE
    row = conversations.get_job(job["id"])
    assert row is not None and row["name"] == "unit_test"

    assert body.started.wait(10.0)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_RUNNING
    body.release.set()
    assert jobs_runner.drain(15.0)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE


def test_the_row_carries_this_runs_id_its_lane_and_its_content_key(
        runner, tmp_path):
    a = _workbook(tmp_path, "A.xlsx")
    job = jobs_runner.submit("unit_test", lambda: {"n": 1}, owner=ALICE,
                             lane=jobs_runner.LANE_WORKBOOK, workbook_path=a)
    assert jobs_runner.drain(15.0)

    args = conversations.get_job(job["id"])["args"]
    assert args["run_id"] == jobs_runner.RUN_ID
    assert args["lane"] == jobs_runner.LANE_WORKBOOK
    assert args["content_key"] == phpp_brain._content_key(str(a)), (
        "the gate's key must be the LRU's key — a second derivation is a second "
        "answer, and the two would drift")


def test_deferred_job_is_one_row_and_starts_after_parent_done(runner):
    child_starts = []
    child_ids = []

    def child():
        child_starts.append(conversations.get_job(parent["id"])["status"])

    def body():
        for _ in range(2):
            row = jobs_runner.submit_after_current_job(
                "unit_shadow", child, owner=ALICE,
                lane=jobs_runner.LANE_SHADOW, conversation_id=None,
                args={"task_root": "same-turn"})
            child_ids.append(row["id"])
        return {"ok": True}

    parent = jobs_runner.submit("unit_parent", body, owner=ALICE)
    assert jobs_runner.drain(15)
    assert child_ids[0] == child_ids[1]
    assert child_starts == [conversations.JOB_DONE]
    assert conversations.get_job(parent["id"])["status"] == conversations.JOB_DONE
    assert conversations.get_job(child_ids[0])["status"] == conversations.JOB_DONE


def test_recovery_defers_child_even_if_parent_is_listed_first(runner):
    parent_id = uuid.uuid4().hex
    observed = []
    # Create the child first. list_jobs returns newest first, so recovery would
    # see the parent first without ordering its deferred rows explicitly.
    child = conversations.create_job(
        name="unit_child", owner=ALICE,
        args={"run_id": "previous-process", "after_job_id": parent_id})
    parent = conversations.create_job(
        name="unit_parent", owner=ALICE, job_id=parent_id,
        args={"run_id": "previous-process"})

    def resolver(row):
        if row["id"] == child["id"]:
            return (lambda: observed.append(
                conversations.get_job(parent_id)["status"]),
                jobs_runner.LANE_SHADOW, None)
        if row["id"] == parent_id:
            return (lambda: {"ok": True}, jobs_runner.LANE_HOUSEKEEPING, None)
        return None

    assert jobs_runner.recover_durable_jobs(resolver)["resumed"] == 2
    assert jobs_runner.drain(15)
    assert parent["id"] == parent_id
    assert observed == [conversations.JOB_DONE]
    assert conversations.get_job(child["id"])["status"] == conversations.JOB_DONE


def test_recovery_and_reconcile_scan_past_500_active_rows(runner):
    """An older shadow child and orphan rows must survive the page boundary."""
    parent_id = uuid.uuid4().hex
    observed = []
    child = conversations.create_job(
        name="unit_child", owner=ALICE,
        args={"run_id": "previous-process", "after_job_id": parent_id})
    orphans = [conversations.create_job(
        name="unit_orphan", owner=ALICE,
        args={"run_id": "previous-process"}) for _ in range(500)]
    parent = conversations.create_job(
        name="unit_parent", owner=ALICE, job_id=parent_id,
        args={"run_id": "previous-process"})

    def resolver(row):
        if row["id"] == child["id"]:
            return (lambda: observed.append(
                conversations.get_job(parent_id)["status"]),
                jobs_runner.LANE_SHADOW, None)
        if row["id"] == parent_id:
            return (lambda: {"ok": True}, jobs_runner.LANE_HOUSEKEEPING, None)
        return None

    result = jobs_runner.recover_durable_jobs(resolver)
    assert result == {"resumed": 2, "unsupported": len(orphans)}
    assert jobs_runner.drain(15)
    assert observed == [conversations.JOB_DONE]
    assert conversations.get_job(child["id"])["status"] == conversations.JOB_DONE
    assert conversations.get_job(parent["id"])["status"] == conversations.JOB_DONE
    assert jobs_runner.reconcile_orphans() == len(orphans)
    assert conversations.get_job(orphans[0]["id"])["status"] == conversations.JOB_CANCELLED
    assert conversations.get_job(orphans[-1]["id"])["status"] == conversations.JOB_CANCELLED


def test_a_failing_job_lands_failed_with_the_exception_in_words(runner):
    def _boom():
        raise ValueError("the workbook is not a workbook")

    job = jobs_runner.submit("unit_test", _boom, owner=ALICE)
    assert jobs_runner.drain(15.0)

    row = conversations.get_job(job["id"])
    assert row["status"] == conversations.JOB_FAILED
    assert "ValueError" in row["exit_detail"]
    assert "not a workbook" in row["exit_detail"]
    assert row["ended_at"] is not None


def test_an_unknown_lane_is_refused_rather_than_silently_queued(runner):
    with pytest.raises(ValueError, match="not a job lane"):
        jobs_runner.submit("unit_test", lambda: None, owner=ALICE, lane="nowhere")


def test_the_output_lands_inside_the_fence_and_job_output_reads_it(runner):
    job = jobs_runner.submit("unit_test", lambda: {"node_count": 7}, owner=ALICE,
                             output_suffix=".json")
    assert jobs_runner.drain(15.0)

    out = conversations.get_job(job["id"])["output_path"]
    assert conversations.is_job_output(out) is True
    assert Path(out).parent == conversations.jobs_root()
    assert json.loads(Path(out).read_text(encoding="utf-8"))["result"] == {
        "node_count": 7}
    assert "node_count" in jobs_runner.job_output(job["id"], owner=ALICE)


def test_a_row_naming_a_path_outside_the_fence_is_not_written_to(runner, tmp_path):
    """The pruner re-validates a path it read out of a row; so does the writer.

    ``output_path`` is unwritable through the register's public surface — S1
    made it settable only by ``create_job``, from the job's own id.  A restore, a
    hand-run UPDATE or a future writer is what the re-check is for, and this test
    supplies exactly that: a row-shaped dict naming a file outside the root.
    """
    evil = tmp_path / "not-a-job-output.txt"
    jobs_runner._write_output({"id": "x" * 32, "output_path": str(evil)},
                              {"result": "should not land"})
    assert not evil.exists()


# ══ 3. the four states ═════════════════════════════════════════════════════════

def test_the_four_states_ready_false_collapsed_are_four_distinct_statuses(
        runner, tmp_path):
    """compiling / never started / crashed here / crashed in a dead process.

    ``GET /files/graph-status`` answered ``ready: false`` to all four, and the
    client polls that for ten minutes (``Briefing.tsx``, ``MAX_POLLS = 200``).
    Four situations, four values, asserted as a set so a future collapse fails
    here rather than in a support thread.
    """
    seen: dict = {}

    # (a) nothing ever started one
    never = _workbook(tmp_path, "never.xlsx")
    seen["never started"] = jobs_runner.graph_compile_state(never, ALICE)["status"]

    # (b) compiling, in this process
    running_wb = _workbook(tmp_path, "running.xlsx")
    body = _Gate()
    jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, body, owner=ALICE,
                       lane=jobs_runner.LANE_WORKBOOK, workbook_path=running_wb)
    assert body.started.wait(10.0)
    seen["compiling"] = jobs_runner.graph_compile_state(running_wb, ALICE)["status"]
    body.release.set()
    assert jobs_runner.drain(15.0)

    # (c) it started here and raised
    crashed = _workbook(tmp_path, "crashed.xlsx")

    def _boom():
        raise RuntimeError("openpyxl could not read the sheet")

    jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, _boom, owner=ALICE,
                       lane=jobs_runner.LANE_WORKBOOK, workbook_path=crashed)
    assert jobs_runner.drain(15.0)
    state_c = jobs_runner.graph_compile_state(crashed, ALICE)
    seen["crashed this process"] = state_c["status"]

    # (d) it was running when the process died: an active row from another run
    orphaned = _workbook(tmp_path, "orphaned.xlsx")
    conversations.create_job(
        name=jobs_runner.JOB_GRAPH_COMPILE, owner=ALICE,
        status=conversations.JOB_RUNNING,
        args={"run_id": uuid.uuid4().hex, "lane": jobs_runner.LANE_WORKBOOK,
              "content_key": phpp_brain._content_key(str(orphaned))})
    assert jobs_runner.reconcile_orphans() == 1
    state_d = jobs_runner.graph_compile_state(orphaned, ALICE)
    seen["crashed a previous process"] = state_d["status"]

    assert seen == {"never started": jobs_runner.STATUS_ABSENT,
                    "compiling": conversations.JOB_RUNNING,
                    "crashed this process": conversations.JOB_FAILED,
                    "crashed a previous process": conversations.JOB_CANCELLED}
    assert len(set(seen.values())) == 4, "four states must be four values"
    # …and the detail says WHICH failure it was, in words.
    assert "openpyxl" in (state_c["detail"] or "")
    assert "exited before it finished" in (state_d["detail"] or "")


def test_queued_is_a_fifth_state_the_rule_created(runner, tmp_path, one_slot):
    """Before the gate nothing deferred anything, so nothing could be queued."""
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, lambda: {"n": 1},
                           owner=ALICE, lane=jobs_runner.LANE_WORKBOOK,
                           workbook_path=b)
        time.sleep(0.3)
        assert jobs_runner.graph_compile_state(b, ALICE)["status"] == \
            conversations.JOB_QUEUED
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)
    assert jobs_runner.graph_compile_state(b, ALICE)["status"] == \
        conversations.JOB_DONE


def test_reconcile_leaves_this_processs_own_active_rows_alone(runner):
    """A stuck job of MINE is evidence; cancelling it would destroy the evidence."""
    mine = conversations.create_job(
        name="unit_test", owner=ALICE, status=conversations.JOB_RUNNING,
        args={"run_id": jobs_runner.RUN_ID})
    theirs = conversations.create_job(
        name="unit_test", owner=ALICE, status=conversations.JOB_RUNNING,
        args={"run_id": uuid.uuid4().hex})

    assert jobs_runner.reconcile_orphans() == 1
    assert conversations.get_job(mine["id"])["status"] == conversations.JOB_RUNNING
    assert conversations.get_job(theirs["id"])["status"] == \
        conversations.JOB_CANCELLED


def test_reconcile_is_identified_by_a_run_id_not_a_pid(runner):
    """A pid is reused; a reused pid would make a dead run read as this one.

    CORRECTED, with the measured reason. This was
    ``assert "os.getpid()" not in inspect.getsource(jobs_runner)`` and it FAILED
    against code that does exactly what it asks — the module's own comment says
    "Deliberately NOT ``os.getpid()``", and a substring search cannot tell a
    prohibition from its violation. Asked of the parsed tree instead, so it reads
    executable code and the comment that explains the decision is free to name
    the thing it rejected. (Same shape as the ``ON DELETE SET NULL`` substring
    that passed a CASCADE mutation in S1.)
    """
    tree = ast.parse(Path(jobs_runner.__file__).read_text(encoding="utf-8"))
    calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert "os.getpid" not in calls
    assert not any(c.endswith("getpid") for c in calls), sorted(calls)
    assert len(jobs_runner.RUN_ID) == 32 and int(jobs_runner.RUN_ID, 16) >= 0


def test_reconcile_touches_only_active_rows(runner):
    done = conversations.create_job(name="unit_test", owner=ALICE,
                                    args={"run_id": uuid.uuid4().hex})
    conversations.set_job_status(done["id"], conversations.JOB_DONE)
    assert jobs_runner.reconcile_orphans() == 0
    assert conversations.get_job(done["id"])["status"] == conversations.JOB_DONE


# ══ 4. the serialisation rule ═════════════════════════════════════════════════

def test_a_job_on_a_second_workbook_does_not_start_while_a_turn_holds_one(
        runner, tmp_path, one_slot):
    """THE unit.  A compile job and a live turn must not hold two workbooks."""
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    key_a = phpp_brain._content_key(str(a))
    body = _Gate()

    hold = jobs_runner.slots.turn_slot(key_a)               # the live turn
    try:
        job = jobs_runner.submit("graph_compile", body, owner=ALICE,
                                 lane=jobs_runner.LANE_WORKBOOK, workbook_path=b)
        assert not body.started.wait(1.0), "the job started into a live turn"
        assert conversations.get_job(job["id"])["status"] == \
            conversations.JOB_QUEUED
        assert jobs_runner.slots.held_keys() == (key_a,)
    finally:
        hold.release()

    assert body.started.wait(10.0), "the job never started after the turn ended"
    body.release.set()
    assert jobs_runner.drain(15.0)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE
    assert jobs_runner.slots.job_waits == 1


def test_a_job_on_the_same_workbook_runs_beside_the_turn(runner, tmp_path,
                                                         one_slot):
    """Sharing a workbook cannot evict it — ``_inflight`` already shares the compile."""
    a = _workbook(tmp_path, "A.xlsx")
    body = _Gate()
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        jobs_runner.submit("graph_compile", body, owner=ALICE,
                           lane=jobs_runner.LANE_WORKBOOK, workbook_path=a)
        assert body.started.wait(10.0), "a same-workbook job was needlessly deferred"
        assert body.seen[0]["distinct"] == 1
        body.release.set()
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)
    assert jobs_runner.slots.job_waits == 0


def test_the_rule_is_the_capacity_knob_not_the_number_one(runner, tmp_path,
                                                          monkeypatch):
    """At ``PLATFORM_PHPP_MAX_SESSIONS=2`` two workbooks fit, so the job may proceed.

    A rule hard-coded to 1 would be wrong on every developer machine (the
    ``phpp_brain`` default is 2) and silently wrong if the knob ever moved.
    """
    monkeypatch.setattr(phpp_brain, "_MAX_SESSIONS", 2)
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    body = _Gate()
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        jobs_runner.submit("graph_compile", body, owner=ALICE,
                           lane=jobs_runner.LANE_WORKBOOK, workbook_path=b)
        assert body.started.wait(10.0)
        assert body.seen[0]["distinct"] == 2
        body.release.set()
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)


def test_capacity_is_read_at_the_decision_not_captured_at_import(runner,
                                                                 monkeypatch):
    monkeypatch.setattr(phpp_brain, "_MAX_SESSIONS", 3)
    assert jobs_runner.slots.capacity() == 3
    monkeypatch.setattr(phpp_brain, "_MAX_SESSIONS", 1)
    assert jobs_runner.slots.capacity() == 1


def test_the_distinct_workbooks_held_never_exceed_capacity_while_jobs_run(
        runner, tmp_path, one_slot):
    """The invariant, sampled by the jobs themselves as they run.

    Three jobs, three different workbooks, one slot.  Each records the gate's
    state from inside its own body; none may ever see two.
    """
    bodies = []
    for i in range(3):
        body = _Gate()
        body.release.set()          # do not block; just record and return
        bodies.append(body)
        jobs_runner.submit("graph_compile", body, owner=ALICE,
                           lane=jobs_runner.LANE_WORKBOOK,
                           workbook_path=_workbook(tmp_path, f"W{i}.xlsx"))
    assert jobs_runner.drain(20.0)

    samples = [s for body in bodies for s in body.seen]
    assert len(samples) == 3
    assert max(s["distinct"] for s in samples) <= 1
    assert jobs_runner.slots.turn_overruns == 0


def test_a_turn_never_waits_and_the_overrun_it_causes_is_counted(
        runner, tmp_path, one_slot):
    """The residual, stated: a turn that arrives mid-compile is not blocked.

    A running job cannot be revoked — ``Future.cancel()`` returns False while
    running — so this is the one shape the rule cannot prevent.  What it must not
    do is make the person on the stream wait it out, and what it must do is
    leave an instrument behind.
    """
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    body = _Gate()
    jobs_runner.submit("graph_compile", body, owner=ALICE,
                       lane=jobs_runner.LANE_WORKBOOK, workbook_path=b)
    assert body.started.wait(10.0)

    # CORRECTED, and SHARPENED rather than relaxed. This timed
    # ``turn_slot(phpp_brain._content_key(str(a)))`` as one expression and it
    # failed once in a batch of sixteen module runs with ``waited = 20.007 s``.
    # Measured afterwards over 300 iterations of exactly this scenario in one
    # process (scratchpad ``m5.py``, a job holding the other workbook every
    # time, 300/300 overruns recorded): ``acquire_turn`` max **0.288 ms**,
    # median 0.084; ``_content_key`` max 1.065 ms, median 0.321. The gate is not
    # what waited. So the two halves are timed apart — the property is "the GATE
    # does not make a turn wait", and hashing the file is not the gate — and both
    # numbers go into the message, so a recurrence says which half.
    key = phpp_brain._content_key(str(a))
    t0 = time.perf_counter()
    hold = jobs_runner.slots.turn_slot(key)
    gate_s = time.perf_counter() - t0

    assert gate_s < 0.5, (
        f"the gate made a turn wait {gate_s:.3f} s for a background job "
        f"(measured ceiling over 300 runs: 0.000288 s)")
    assert jobs_runner.slots.turn_overruns == 1
    assert jobs_runner.slots.snapshot()["distinct"] == 2

    hold.release()
    body.release.set()
    assert jobs_runner.drain(15.0)


def test_the_housekeeping_lane_is_not_gated(runner, tmp_path, one_slot):
    """A backup does not touch ``_sessions``, so it must not wait for a workbook."""
    a = _workbook(tmp_path, "A.xlsx")
    body = _Gate()
    body.release.set()
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        jobs_runner.submit("run_backup", body, owner=ALICE,
                           lane=jobs_runner.LANE_HOUSEKEEPING)
        assert body.started.wait(10.0), "an ungated job waited on the workbook slot"
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)
    assert jobs_runner.slots.job_waits == 0


def test_slot_starvation_fails_the_job_rather_than_queueing_it_forever(
        runner, tmp_path, one_slot, monkeypatch):
    """A ``queued`` row nobody will ever start blocks every job behind it."""
    monkeypatch.setattr(jobs_runner, "JOB_SLOT_WAIT_S", 0.4)
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        job = jobs_runner.submit("graph_compile", lambda: {"n": 1}, owner=ALICE,
                                 lane=jobs_runner.LANE_WORKBOOK, workbook_path=b)
        assert jobs_runner.drain(15.0)
        row = conversations.get_job(job["id"])
        assert row["status"] == conversations.JOB_FAILED
        assert "never started" in row["exit_detail"]
        assert "workbook slot" in row["exit_detail"]
    finally:
        hold.release()


def test_a_turn_with_no_workbook_holds_nothing(runner, tmp_path, one_slot):
    """Answering with no workbook attached is a first-class mode, not a lease."""
    body = _Gate()
    body.release.set()
    hold = jobs_runner.slots.turn_slot(None)
    try:
        assert jobs_runner.slots.held_keys() == ()
        jobs_runner.submit("graph_compile", body, owner=ALICE,
                           lane=jobs_runner.LANE_WORKBOOK,
                           workbook_path=_workbook(tmp_path, "B.xlsx"))
        assert body.started.wait(10.0)
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)


def test_releasing_a_lease_twice_does_not_hand_back_a_slot_that_is_not_held(
        runner, tmp_path, one_slot):
    """``/ask`` releases in a ``finally`` that also runs on a client disconnect."""
    a = _workbook(tmp_path, "A.xlsx")
    key = phpp_brain._content_key(str(a))
    outer = jobs_runner.slots.turn_slot(key)
    inner = jobs_runner.slots.turn_slot(key)      # a second turn, same workbook
    inner.release()
    inner.release()                               # the double release
    assert jobs_runner.slots.held_keys() == (key,), (
        "a double release freed the other holder's lease")
    outer.release()
    assert jobs_runner.slots.held_keys() == ()


# ══ 5. owner scoping ══════════════════════════════════════════════════════════

def test_a_job_started_by_owner_a_is_invisible_to_owner_b(runner):
    job = jobs_runner.submit("unit_test", lambda: {"n": 1}, owner=ALICE)
    assert jobs_runner.drain(15.0)

    assert conversations.get_job(job["id"], ALICE) is not None
    assert conversations.get_job(job["id"], BOB) is None
    assert [j["id"] for j in conversations.list_jobs(BOB)] == []
    assert job["id"] in [j["id"] for j in conversations.list_jobs(ALICE)]
    assert "no such job" in jobs_runner.job_output(job["id"], owner=BOB)


def test_another_owners_compile_reads_absent_not_a_different_answer(
        runner, tmp_path):
    """"It is not yours" and "there is none" must be indistinguishable."""
    b = _workbook(tmp_path, "B.xlsx")
    jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, lambda: {"n": 1},
                       owner=ALICE, lane=jobs_runner.LANE_WORKBOOK,
                       workbook_path=b)
    assert jobs_runner.drain(15.0)

    assert jobs_runner.graph_compile_state(b, ALICE)["status"] == \
        conversations.JOB_DONE
    assert jobs_runner.graph_compile_state(b, BOB)["status"] == \
        jobs_runner.STATUS_ABSENT
    assert jobs_runner.graph_compile_state(tmp_path / "nothing.xlsx",
                                           BOB)["status"] == \
        jobs_runner.STATUS_ABSENT


def test_a_warm_of_an_unregistered_file_is_owned_by_nobody_not_everybody(
        runner, tmp_path, stub_compile):
    """``owner=""`` scopes to the empty string — it does not mean "unscoped"."""
    loose = _workbook(tmp_path, "loose.xlsx")
    job = jobs_runner.submit_graph_compile(loose)
    assert jobs_runner.drain(20.0)
    assert job["owner"] == ""
    assert conversations.get_job(job["id"], ALICE) is None
    assert conversations.get_job(job["id"], "") is not None


def test_submit_graph_compile_reads_the_owner_from_the_upload_registry(
        runner, tmp_path, stub_compile):
    fid, dest = _registered_upload(tmp_path, ALICE)
    job = jobs_runner.submit_graph_compile(dest)
    assert jobs_runner.drain(20.0)
    assert job["owner"] == ALICE
    assert conversations.get_job(job["id"], BOB) is None
    assert conversations.get_job(job["id"], ALICE)["status"] == \
        conversations.JOB_DONE


# ══ 6. the job_output contract ════════════════════════════════════════════════

@pytest.mark.parametrize("status", list(conversations.JOB_STATUSES))
def test_job_output_always_ends_with_the_status_marker(runner, status):
    job = conversations.create_job(name="unit_test", owner=ALICE, status=status,
                                   output_suffix=".json")
    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
    assert text.endswith(f"[status: {status}]"), text


def test_job_output_ends_with_the_marker_even_when_there_is_no_job(runner):
    text = jobs_runner.job_output("nope", owner=ALICE)
    assert text.endswith("[status: no_such_job]")


def test_job_output_ends_with_the_marker_when_the_output_file_is_gone(runner):
    job = jobs_runner.submit("unit_test", lambda: {"n": 1}, owner=ALICE,
                             output_suffix=".json")
    assert jobs_runner.drain(15.0)
    Path(conversations.get_job(job["id"])["output_path"]).unlink()

    text = jobs_runner.job_output(job["id"], owner=ALICE)
    assert text.endswith(f"[status: {conversations.JOB_DONE}]")
    assert "output file is gone" in text


def test_the_status_marker_is_produced_at_exactly_one_place(runner):
    """Six branches, one suffix: the contract is the code's shape, not a habit.

    Asserted structurally rather than by reading: every ``return`` in
    ``job_output`` must be a call to ``_with_status``, so a seventh branch cannot
    forget the marker.
    """
    tree = ast.parse(inspect.getsource(jobs_runner.job_output))
    returns = [n for n in ast.walk(tree) if isinstance(n, ast.Return)]
    assert returns, "job_output has no return at all — the walk is broken"
    for node in returns:
        assert isinstance(node.value, ast.Call), ast.dump(node)
        assert getattr(node.value.func, "id", None) == "_with_status", (
            f"a return in job_output bypasses _with_status: {ast.dump(node)}")
    assert inspect.getsource(jobs_runner._with_status).count("[status:") == 1


@pytest.mark.parametrize("given,expected", [
    (None, jobs_runner.WAIT_DEFAULT_MS),      # omitted -> the contract's 30 s
    ("", jobs_runner.WAIT_DEFAULT_MS),        # not a number -> not zero
    ("soon", jobs_runner.WAIT_DEFAULT_MS),
    (0, 0),
    (-5000, jobs_runner.WAIT_MIN_MS),
    (1500, 1500),
    (999_999, jobs_runner.WAIT_MAX_MS),
    (30_000.7, 30_000),
])
def test_the_wait_defaults_to_30_s_and_is_clamped(given, expected):
    assert jobs_runner.clamp_wait_ms(given) == expected


def test_the_wait_default_is_thirty_seconds_and_the_ceiling_is_two_minutes():
    """Both bounds are measured, not picked — see the constants' comment."""
    assert jobs_runner.WAIT_DEFAULT_MS == 30_000
    assert jobs_runner.WAIT_MAX_MS == 120_000


def test_job_output_waits_for_a_running_job_and_then_reports_it(runner):
    body = _Gate()
    job = jobs_runner.submit("unit_test", body, owner=ALICE, output_suffix=".json")
    assert body.started.wait(10.0)

    def _finish():
        time.sleep(0.3)
        body.release.set()

    threading.Thread(target=_finish, daemon=True).start()
    t0 = time.perf_counter()
    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=10_000)
    waited = time.perf_counter() - t0

    assert text.endswith(f"[status: {conversations.JOB_DONE}]")
    assert waited < 9.0, "it waited out the whole budget instead of the job"
    assert jobs_runner.drain(15.0)


def test_a_zero_wait_reports_the_job_as_it_stands(runner):
    body = _Gate()
    job = jobs_runner.submit("unit_test", body, owner=ALICE)
    assert body.started.wait(10.0)

    t0 = time.perf_counter()
    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
    assert time.perf_counter() - t0 < 1.0
    assert text.endswith(f"[status: {conversations.JOB_RUNNING}]")

    body.release.set()
    assert jobs_runner.drain(15.0)


def test_a_queued_job_says_why_it_is_queued(runner, tmp_path, one_slot):
    a, b = _workbook(tmp_path, "A.xlsx"), _workbook(tmp_path, "B.xlsx")
    hold = jobs_runner.slots.turn_slot(phpp_brain._content_key(str(a)))
    try:
        job = jobs_runner.submit("graph_compile", lambda: {"n": 1}, owner=ALICE,
                                 lane=jobs_runner.LANE_WORKBOOK, workbook_path=b)
        time.sleep(0.3)
        text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
        assert text.endswith(f"[status: {conversations.JOB_QUEUED}]")
        assert "serialisation rule" in text
    finally:
        hold.release()
    assert jobs_runner.drain(15.0)


# ══ 7. the wiring in app/main.py ══════════════════════════════════════════════

@pytest.fixture
def client(tmp_path, monkeypatch):
    """The platform with an identity header configured, as it runs in production.

    The same shape ``test_owner_scoping.tailnet`` uses: a header names the
    caller, and a request carrying none is refused by ``OwnerGate``. Owner
    scoping is half of what this unit has to prove, so testing it with the gate
    off would prove nothing.
    """
    monkeypatch.setattr(settings, "OWNER_HEADER", "X-Owner")
    monkeypatch.setattr(settings, "OWNER_REQUIRED", True, raising=False)
    monkeypatch.setattr(settings, "ADMIN_OWNERS", (), raising=False)
    conversations.init_db()
    return TestClient(main.app)


def _as(owner: str) -> dict:
    return {"X-Owner": owner}


def test_warm_graph_bg_submits_a_job_instead_of_starting_a_bare_thread(runner):
    """The adoption, asserted on the code — because it cannot be asserted on the
    object.

    CORRECTED, with the measured reason. This read
    ``inspect.getsource(main._warm_graph_bg)`` and failed with
    ``assert 'jobs_runner.submit_graph_compile' in '    monkeypatch.setattr(main,
    "_warm_graph_bg", lambda dest: None)'`` — because ``conftest._isolate_state``
    is autouse and replaces that attribute with a no-op lambda for **every test
    in the suite** (it is "a daemon thread that compiles a ~1.65 GB session and
    outlives tmp_path"). So inside pytest the name never refers to the function;
    the source has to be read off disk.

    That is also why the behaviour is proved one test down against
    ``jobs_runner.submit_graph_compile`` directly: the wrapper is unreachable
    from a test, and pretending otherwise would have been a green assertion about
    a lambda.
    """
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_warm_graph_bg")
    body = [n for n in fn.body if not isinstance(n, ast.Expr)
            or not isinstance(n.value, ast.Constant)]     # drop the docstring
    assert len(body) == 1, ast.unparse(fn)
    assert ast.unparse(body[0]) == "jobs_runner.submit_graph_compile(dest)"
    assert [a.arg for a in fn.args.args] == ["dest"], (
        "conftest._isolate_state patches this name with a one-argument lambda "
        "for every test in the suite, and four tests in test_chunked_upload.py "
        "bind it the same way")
    # The daemon thread it replaced is gone, and the two assertions above already
    # say so more strongly than a substring could: the function's body is exactly
    # ONE statement and that statement is the submit. A thread started BESIDE the
    # runner — which would reintroduce the eviction while the register looked
    # healthy — is a second statement and fails `len(body) == 1`.
    #
    # CORRECTED: this line was `assert "threading.Thread" not in ast.unparse(fn)`
    # and it failed on the DOCSTRING, which names the thread it removed. Twice in
    # this file now, a substring search has matched the prose explaining a
    # decision rather than the code taking it.


def test_both_upload_paths_schedule_the_warm_off_the_event_loop(runner):
    """Registering a job is 200x the cost of starting the thread it replaced.

    Measured on the real 9,730,722-byte workbook, median of 7:
    ``submit_graph_compile`` **21.93 ms** (min 21.62, max 134.67 cold) against
    **0.110 ms** to start a bare ``threading.Thread`` — because the gate's key is
    a sha256 of the file's bytes and there is an INSERT behind it. Left on the
    event loop that is 22 ms of stall per upload for every other request,
    including the next chunk of a live ``/ask`` stream. Both call sites therefore
    await it in a worker thread, and both are asserted, because there are two of
    them and only one is the path a real (>8 MB) PHPP workbook takes.
    """
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
    calls = [ast.unparse(n) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and "_warm_graph_bg" in ast.unparse(n)]
    scheduling = [c for c in calls if "run_sync" in c]
    assert len(scheduling) == 2, calls
    assert all(c.startswith("anyio.to_thread.run_sync(_warm_graph_bg,")
               for c in scheduling), scheduling
    # …and nothing calls it directly on the loop any more.
    assert not [c for c in calls if c.startswith("_warm_graph_bg(")], calls


def test_the_upload_path_registers_a_compile_job(runner, tmp_path, stub_compile):
    """End to end: a warm now leaves a row, where it used to leave nothing.

    Called through ``jobs_runner.submit_graph_compile`` rather than through
    ``main._warm_graph_bg``, and NOT because that is more convenient: conftest
    replaces ``main._warm_graph_bg`` with ``lambda dest: None`` for every test in
    the suite, so calling it here would assert on a no-op. The test above pins
    that the wrapper is exactly a call to this function; this one pins what the
    call does.
    """
    fid, dest = _registered_upload(tmp_path, ALICE, "warm.xlsx")

    jobs_runner.submit_graph_compile(dest)
    assert jobs_runner.drain(20.0)

    rows = [j for j in conversations.list_jobs(ALICE)
            if j["name"] == jobs_runner.JOB_GRAPH_COMPILE]
    assert len(rows) == 1
    assert rows[0]["args"]["path"] == str(dest)
    assert rows[0]["status"] == conversations.JOB_DONE
    assert phpp_brain._content_key(str(dest)) in phpp_brain._sessions, (
        "the warm did not actually warm anything")


def test_graph_status_reports_the_compile_state_next_to_ready(runner, client,
                                                              tmp_path):
    fid, dest = _registered_upload(tmp_path, ALICE, "status.xlsx")

    res = client.get(f"/files/graph-status?file_id={fid}", headers=_as(ALICE))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ready"] is False
    assert body["compile"]["status"] == jobs_runner.STATUS_ABSENT, (
        "ready:false with no job is 'nobody ever started one', and it must say so")

    jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, lambda: {"n": 1},
                       owner=ALICE, lane=jobs_runner.LANE_WORKBOOK,
                       workbook_path=dest)
    assert jobs_runner.drain(20.0)

    body = client.get(f"/files/graph-status?file_id={fid}",
                      headers=_as(ALICE)).json()
    assert body["compile"]["status"] == conversations.JOB_DONE
    assert body["compile"]["job_id"]


def test_the_jobs_routes_are_owner_scoped(runner, client, tmp_path):
    job = jobs_runner.submit("unit_test", lambda: {"n": 1}, owner=ALICE,
                             output_suffix=".json")
    assert jobs_runner.drain(15.0)

    assert client.get("/jobs", headers=_as(BOB)).json()["jobs"] == []
    assert [j["id"] for j in client.get("/jobs", headers=_as(ALICE)).json()["jobs"]] \
        == [job["id"]]
    assert client.get(f"/jobs/{job['id']}", headers=_as(BOB)).status_code == 404
    assert client.get(f"/jobs/{job['id']}", headers=_as(ALICE)).status_code == 200

    out = client.get(f"/jobs/{job['id']}/output?timeout_ms=0", headers=_as(BOB))
    assert out.status_code == 200
    assert out.json()["output"].endswith("[status: no_such_job]")


@pytest.mark.parametrize("path", ["/jobs", "/jobs/deadbeef", "/jobs/deadbeef/output"])
def test_an_anonymous_caller_is_refused_on_every_new_route(runner, client, path):
    """`OwnerGate` is deny-by-default middleware, not a list — but a new route is
    exactly the thing a list would have missed, so it is asked rather than
    assumed. Nineteen routes were unguarded once because ``_GUARDED`` was
    deny-by-enumeration.

    Asserted here rather than added to ``test_owner_scoping``'s
    ``ANONYMOUS_MUST_BE_REFUSED`` table because that file has another writer this
    wave; the sweep there should adopt these three when it next moves.
    """
    res = client.get(path)                      # no X-Owner header at all
    assert res.status_code == 401, (path, res.status_code, res.text[:200])
    assert "no authenticated identity" in res.text


def test_the_jobs_route_never_returns_the_content_key(runner, tmp_path, client):
    """It is the sha256 of somebody's workbook — a known-plaintext oracle."""
    a = _workbook(tmp_path, "A.xlsx")
    jobs_runner.submit("unit_test", lambda: {"n": 1}, owner=ALICE,
                       lane=jobs_runner.LANE_WORKBOOK, workbook_path=a)
    assert jobs_runner.drain(15.0)

    key = phpp_brain._content_key(str(a))
    body = client.get("/jobs", headers=_as(ALICE)).json()
    assert set(body["jobs"][0]) == {"id", "name", "status", "conversation_id",
                                    "started_at", "ended_at", "exit_detail"}
    assert "args" not in body["jobs"][0]
    assert key not in json.dumps(body)
    assert a.name not in json.dumps(body)
    # …while the operational counts, which are nobody's building, are there.
    assert body["runner"]["capacity"] >= 1
    assert "workbooks_held" in body["runner"]


def test_the_job_output_route_returns_the_contract_string(runner, client):
    job = jobs_runner.submit("unit_test", lambda: {"node_count": 7}, owner=ALICE,
                             output_suffix=".json")
    assert jobs_runner.drain(15.0)

    res = client.get(f"/jobs/{job['id']}/output", headers=_as(ALICE))
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == conversations.JOB_DONE
    assert body["waited_ms"] == jobs_runner.WAIT_DEFAULT_MS
    assert body["output"].endswith(f"[status: {conversations.JOB_DONE}]")
    assert "node_count" in body["output"]


def test_the_job_output_route_clamps_the_wait(runner, client):
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_DONE)
    res = client.get(f"/jobs/{job['id']}/output?timeout_ms=999999",
                     headers=_as(ALICE))
    assert res.json()["waited_ms"] == jobs_runner.WAIT_MAX_MS


def test_there_is_no_kill_route_and_cancel_does_not_pretend_to_be_one(runner):
    """A kill that cannot kill would be believed — so there is none, and the
    route that exists refuses the case it cannot serve instead of accepting it.

    The assertion changed shape deliberately. It used to be an ABSENCE ("no path
    contains 'kill'"), which is satisfied by having no job control at all, and it
    was carrying a reason that described the wrong mechanism: `Future.cancel()`
    belongs to `brain._BG_POOL`, while the lane is a `queue.Queue` and a direct
    `fn()` call. Generalising "a running job cannot be interrupted" (true) to "a
    queued job cannot be stopped" (false) cost a real capability. The absence is
    still asserted; what is asserted with it is the SEMANTICS of what replaced
    it, which an absence can never check.
    """
    paths = {getattr(r, "path", "") for r in main.app.routes}
    assert not any("kill" in p for p in paths)
    assert "job_kill" not in inspect.getsource(jobs_runner)
    assert "/jobs/{job_id}/cancel" in paths


def test_ask_holds_the_turn_slot_for_its_workbook_and_releases_it(
        runner, client, tmp_path, monkeypatch, one_slot):
    """The other half of the rule: a turn declares the workbook it is on."""
    from app import brain

    fid, dest = _registered_upload(tmp_path, ALICE, "turn.xlsx")
    key = phpp_brain._content_key(str(dest))
    during: list = []

    async def fake(history, ctx=None, *, request_id=None):
        during.append(jobs_runner.slots.held_keys())
        yield events.text("15.2")
        yield events.done()

    monkeypatch.setattr(brain, "stream_reply", fake)

    res = client.post("/ask", json={"message": "heating?", "file_id": fid},
                      headers=_as(ALICE))
    assert res.status_code == 200, res.text
    assert during == [(key,)], (
        "the turn did not hold its workbook, so a background compile could have "
        "evicted it mid-answer")
    assert jobs_runner.slots.held_keys() == (), "the turn leaked its lease"


def test_ask_with_no_workbook_holds_nothing(runner, client, monkeypatch):
    from app import brain

    during: list = []

    async def fake(history, ctx=None, *, request_id=None):
        during.append(jobs_runner.slots.held_keys())
        yield events.text("no file needed")
        yield events.done()

    monkeypatch.setattr(brain, "stream_reply", fake)
    res = client.post("/ask", json={"message": "what is EnerPHit?"},
                      headers=_as(ALICE))
    assert res.status_code == 200
    assert during == [()]
    assert jobs_runner.slots.held_keys() == ()


def test_ask_releases_the_slot_even_when_the_loop_raises(
        runner, client, tmp_path, monkeypatch, one_slot):
    from app import brain

    fid, dest = _registered_upload(tmp_path, ALICE, "boom.xlsx")

    async def fake(history, ctx=None, *, request_id=None):
        yield events.text("partial")
        raise RuntimeError("the loop died mid-turn")

    monkeypatch.setattr(brain, "stream_reply", fake)
    try:
        client.post("/ask", json={"message": "heating?", "file_id": fid},
                    headers=_as(ALICE))
    except RuntimeError:
        pass
    assert jobs_runner.slots.held_keys() == (), (
        "a crashed turn kept its lease, and every background compile behind it "
        "would now wait out JOB_SLOT_WAIT_S")


# ══ 8. the constraints this module was built under ════════════════════════════

def test_jobs_runner_defines_no_module_level_connect():
    """An eighth store fails ``test_sqlite_store::test_every_store_is_covered``
    and leaks a connection through ``conftest``'s six-store tuple."""
    tree = ast.parse(Path(jobs_runner.__file__).read_text(encoding="utf-8"))
    names = {n.name for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert "_connect" not in names
    assert "sqlite3" not in {a.name for n in ast.walk(tree)
                             if isinstance(n, ast.Import) for a in n.names}


def test_nobody_writes_a_usage_json_key_this_wave():
    """The wave's own rule: ``/ops/turns``' key domain is not this unit's to
    extend, and CLAUDE.md records that endpoint going silently blind once."""
    assert "usage_json" not in inspect.getsource(jobs_runner)


# ── cancellation: the half that is implementable, and no more ────────────────

def test_a_job_cancelled_while_queued_never_runs(runner):
    """THE REPRODUCTION, kept as a test.

    Measured before the fix, on a scratch database, with the precondition
    asserted rather than assumed::

        precondition        A=running  B=queued
        set B cancelled ->  True    readback: cancelled
        after the lane picked it up -> status='done'  detail='finished in 0.00 s'
        B's body actually ran: 1

    `set_job_status` had no precondition on the UPDATE, so `_execute` moved the
    row straight out of `cancelled` back into `running`. A `job_kill` built on
    that would have returned success while the job ran to completion — accepted,
    reported applied, and wrong.
    """
    gate = threading.Event()
    ran = {"b": 0}

    def body_a():
        gate.wait(20)
        return {"a": 1}

    def body_b():
        ran["b"] += 1
        return {"b": 1}

    a = jobs_runner.submit("unit_a", body_a, owner=ALICE,
                           lane=jobs_runner.LANE_HOUSEKEEPING)
    b = jobs_runner.submit("unit_b", body_b, owner=ALICE,
                           lane=jobs_runner.LANE_HOUSEKEEPING)
    deadline = time.time() + 5
    while time.time() < deadline:
        if (conversations.get_job(a["id"]) or {}).get("status") == conversations.JOB_RUNNING:
            break
        time.sleep(0.02)
    # The precondition IS the test's own falsification: if B were already running
    # there would be no queue window and the assertions below would be vacuous.
    assert conversations.get_job(a["id"])["status"] == conversations.JOB_RUNNING
    assert conversations.get_job(b["id"])["status"] == conversations.JOB_QUEUED

    assert conversations.set_job_status(b["id"], conversations.JOB_CANCELLED,
                                        exit_detail="operator asked to stop")
    gate.set()
    assert jobs_runner.drain(10)

    row = conversations.get_job(b["id"])
    assert row["status"] == conversations.JOB_CANCELLED
    assert row["exit_detail"] == "operator asked to stop"
    assert ran["b"] == 0, "a cancelled job ran its body"


def test_a_terminal_status_cannot_be_overwritten(runner):
    """The invariant underneath it, asserted directly so the fix is not only
    observable through the lane."""
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_QUEUED)
    assert conversations.set_job_status(job["id"], conversations.JOB_CANCELLED)
    for onward in (conversations.JOB_RUNNING, conversations.JOB_DONE,
                   conversations.JOB_QUEUED, conversations.JOB_FAILED):
        assert not conversations.set_job_status(job["id"], onward), onward
        assert conversations.get_job(job["id"])["status"] == conversations.JOB_CANCELLED
    # …and the return value still discriminates a missing row from a refused move.
    assert not conversations.set_job_status("no-such-job", conversations.JOB_DONE)


def test_a_queued_orphan_is_not_said_to_have_been_running(runner):
    """`exit_detail` is what keeps `failed` and `cancelled` from collapsing, per
    this module's own comment. It used to tell every abandoned row that "the
    backend process that was RUNNING this job (run None) exited" — including rows
    that had never been handed to a worker. The `run None` was the giveaway."""
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_QUEUED)
    assert jobs_runner.reconcile_orphans() >= 1
    row = conversations.get_job(job["id"])
    assert row["status"] == conversations.JOB_CANCELLED
    assert "It never ran." in row["exit_detail"]
    assert "was running this job" not in row["exit_detail"]
    assert "run None" not in row["exit_detail"]


# ── the route ────────────────────────────────────────────────────────────────

def test_cancel_stops_a_queued_job(runner, client):
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_QUEUED)
    res = client.post(f"/jobs/{job['id']}/cancel", headers=_as(ALICE))
    assert res.status_code == 200
    assert res.json()["status"] == conversations.JOB_CANCELLED
    assert conversations.get_job(job["id"])["exit_detail"] == \
        "cancelled by its owner before it started"


def test_cancel_refuses_a_running_job_out_loud(runner, client):
    """Not accepted-and-ignored. The 409 body says why, because a cancel that
    silently does nothing is the shape this platform names after
    `ventilation_hr_efficiency`."""
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_RUNNING)
    res = client.post(f"/jobs/{job['id']}/cancel", headers=_as(ALICE))
    assert res.status_code == 409
    assert "cannot be stopped" in res.json()["detail"]
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_RUNNING


@pytest.mark.parametrize("status", [conversations.JOB_DONE, conversations.JOB_FAILED,
                                    conversations.JOB_CANCELLED])
def test_cancel_on_a_finished_job_reports_the_misunderstanding(runner, client, status):
    job = conversations.create_job(name="unit_test", owner=ALICE, status=status)
    res = client.post(f"/jobs/{job['id']}/cancel", headers=_as(ALICE))
    assert res.status_code == 409
    assert "already finished" in res.json()["detail"]


def test_another_owners_job_cannot_be_cancelled_and_reads_as_absent(runner, client):
    """The ruling this repository paid for: not a filtered row, a 404."""
    job = conversations.create_job(name="unit_test", owner=ALICE,
                                   status=conversations.JOB_QUEUED)
    res = client.post(f"/jobs/{job['id']}/cancel", headers=_as(BOB))
    assert res.status_code == 404
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_QUEUED
    assert client.post("/jobs/does-not-exist/cancel",
                       headers=_as(ALICE)).status_code == 404


# ── POST /jobs: the half of the surface that was missing ─────────────────────

def test_a_job_can_be_asked_for_by_name(runner, client, tmp_path, monkeypatch):
    """Before this, the ONLY way to create a job was to upload a workbook.

    `submit` takes `fn: Callable[[], Any]`; a request cannot carry a closure, and
    there was no name-to-factory table — so the runner had two lanes, a session
    gate, six states, startup reconciliation and sixty tests, and nothing outside
    the process could ask it for anything.
    """
    from app import job_types

    seen: list = []
    monkeypatch.setattr(jobs_runner, "submit_graph_compile",
                        lambda p, **kw: seen.append((str(p), kw)) or
                        conversations.create_job(name=jobs_runner.JOB_GRAPH_COMPILE,
                                                 owner=kw.get("owner") or "",
                                                 status=conversations.JOB_QUEUED))
    fid, dest = _registered_upload(tmp_path, ALICE, "ask.xlsx")
    res = client.post("/jobs", headers=_as(ALICE),
                      json={"name": jobs_runner.JOB_GRAPH_COMPILE,
                            "args": {"file_id": fid}})
    assert res.status_code == 200, res.text
    assert res.json()["name"] == jobs_runner.JOB_GRAPH_COMPILE
    assert seen and seen[0][0] == str(dest)
    assert seen[0][1]["owner"] == ALICE
    # THREE now, and the registry's own docstring predicted the shape of this:
    # "when a second job type exists it adds a line". `design_search` was that
    # second type — a search is 30-56 s per exact evaluation against a 600 s turn
    # deadline, so it cannot be a tool call and has to be a job.
    #
    # Pinned as the exact tuple rather than a membership check, deliberately: this
    # registry is the only thing standing between a request body and
    # `jobs_runner.submit`, and a type appearing in it without anyone typing this
    # line is precisely what it exists to prevent.
    assert job_types.known() == (jobs_runner.JOB_DESIGN_SEARCH,
                                 jobs_runner.JOB_GRAPH_COMPILE,
                                 jobs_runner.JOB_RESEARCH_MISSION,
                                 jobs_runner.JOB_WEB_RESEARCH)


def test_an_unknown_job_type_is_refused_before_anything_is_scheduled(runner, client):
    """400 and not 404: the caller sent something wrong, they did not fail to
    find something. And the table's contents are named, so the answer is usable."""
    before = len(conversations.list_jobs(ALICE, limit=200))
    res = client.post("/jobs", headers=_as(ALICE),
                      json={"name": "iterate_design", "args": {}})
    assert res.status_code == 400
    assert "not a job type" in res.json()["detail"]
    assert jobs_runner.JOB_GRAPH_COMPILE in res.json()["detail"]
    assert len(conversations.list_jobs(ALICE, limit=200)) == before


def test_a_job_needing_a_file_says_so_and_scopes_it(runner, client, tmp_path):
    """Another owner's workbook reads exactly like one that never existed."""
    assert client.post("/jobs", headers=_as(ALICE),
                       json={"name": jobs_runner.JOB_GRAPH_COMPILE, "args": {}}
                       ).status_code == 400
    fid, _ = _registered_upload(tmp_path, ALICE, "mine.xlsx")
    res = client.post("/jobs", headers=_as(BOB),
                      json={"name": jobs_runner.JOB_GRAPH_COMPILE,
                            "args": {"file_id": fid}})
    assert res.status_code == 404


def test_a_second_job_for_the_same_workbook_is_refused(runner, client, tmp_path,
                                                       monkeypatch):
    """THE LANE IS ONE FIFO WORKER HOLDING THE ONE SESSION SLOT.

    Two compiles of one workbook are ~140 s (70.20 s measured cold, on the real
    9.73 MB book) during which every other upload sits `queued` and the client
    gives up at 600 s with a hard error. `submit` does not deduplicate; the
    admission check does, on the workbook's CONTENT key — which is what the lane
    actually serialises on, so two uploads of one workbook are one compile.
    """
    fid, dest = _registered_upload(tmp_path, ALICE, "twice.xlsx")
    key = jobs_runner.content_key(dest)
    assert key, "the fixture must have a content key or this test proves nothing"

    def _fake(p, **kw):
        return conversations.create_job(
            name=jobs_runner.JOB_GRAPH_COMPILE, owner=kw.get("owner") or "",
            status=conversations.JOB_QUEUED,
            args={"content_key": jobs_runner.content_key(p)})

    monkeypatch.setattr(jobs_runner, "submit_graph_compile", _fake)
    body = {"name": jobs_runner.JOB_GRAPH_COMPILE, "args": {"file_id": fid}}
    assert client.post("/jobs", headers=_as(ALICE), json=body).status_code == 200
    second = client.post("/jobs", headers=_as(ALICE), json=body)
    assert second.status_code == 409
    assert "already queued" in second.json()["detail"]

    # …and once the first has finished, the workbook can be recompiled.
    for job in conversations.list_jobs(ALICE, limit=10):
        conversations.set_job_status(job["id"], conversations.JOB_DONE)
    assert client.post("/jobs", headers=_as(ALICE), json=body).status_code == 200


def test_a_queued_job_asked_for_by_name_can_then_be_cancelled(runner, client,
                                                              tmp_path, monkeypatch):
    """The two halves of this wave, end to end: something can be asked for, and
    the thing that was asked for can be stopped before it starts."""
    monkeypatch.setattr(jobs_runner, "submit_graph_compile",
                        lambda p, **kw: conversations.create_job(
                            name=jobs_runner.JOB_GRAPH_COMPILE,
                            owner=kw.get("owner") or "",
                            status=conversations.JOB_QUEUED))
    fid, _ = _registered_upload(tmp_path, ALICE, "roundtrip.xlsx")
    started = client.post("/jobs", headers=_as(ALICE),
                          json={"name": jobs_runner.JOB_GRAPH_COMPILE,
                                "args": {"file_id": fid}}).json()
    res = client.post(f"/jobs/{started['id']}/cancel", headers=_as(ALICE))
    assert res.status_code == 200
    assert res.json()["status"] == conversations.JOB_CANCELLED


# ══ the shutdown half, which did not exist ═════════════════════════════════════
#
# `drain()` has been in this module since W1, with a docstring that says
# "Tests." — and that was the whole truth: `grep -rn "jobs_runner.drain"` over
# `app/` returned nothing. The lifespan in `main.py` had a `yield` and no
# shutdown, so every `docker compose up -d` was a SIGKILL 10 seconds in.
#
# What that cost, per deploy: a graph compile killed mid-`soffice`, reconciled
# to `cancelled` at the next boot, and the user pays the measured 88 seconds
# again; a streaming turn ended with no `done` event, so `main.py` never
# persisted its ledger and the turn's evidence was gone.

@pytest.fixture
def quiesced(runner):
    """A runner whose lanes are guaranteed reopened, whatever the test did.

    Without this the `runner` fixture's own teardown — `drain(30.0)` — would
    hang for thirty seconds on a lane still closed, and report it as "a job was
    still running", which is the wrong diagnosis for the right symptom.
    """
    yield runner
    jobs_runner.resume()


def test_work_already_running_survives_a_shutdown(quiesced):
    """The one thing a shutdown must not interrupt is the job in flight."""
    body = _Gate()
    job = jobs_runner.submit("unit_test_shutdown", body, owner=ALICE)
    assert body.started.wait(10.0), "the job never started; nothing to protect"
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_RUNNING

    # A shutdown arrives. Release the body from another thread so `quiesce` is
    # genuinely waiting on in-flight work rather than on an already-idle lane.
    threading.Timer(0.2, body.release.set).start()
    assert jobs_runner.quiesce(15.0), (
        "quiesce returned False with a job that finishes in 0.2 s — it is not "
        "waiting for in-flight work")
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE


def test_a_shutdown_does_not_start_queued_work(quiesced):
    """Starting a queued job inside a shutdown budget only guarantees killing it.

    This is why the shutdown calls `quiesce` and not `drain`. `drain` waits for
    the QUEUE, so on a lane with two compiles behind it a shutdown would start
    both — 176 seconds against a 90 second budget — and kill whichever it was
    holding when the budget ran out. The row stays `queued`, and
    `reconcile_orphans` on the next boot is the only place that can tell a job
    whose process is gone from one that is genuinely stuck.
    """
    assert jobs_runner.quiesce(5.0), "the lanes were not idle before the test"

    ran = threading.Event()
    job = jobs_runner.submit("unit_test_after_close", ran.set, owner=ALICE)

    assert not ran.wait(1.0), (
        "a job submitted after quiesce was started anyway; a shutdown would "
        "kill it halfway instead of leaving it recoverable")
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_QUEUED

    # And the lane comes back: `resume` is what makes this fixture-safe, and it
    # is also the assertion that quiesce is a state, not a one-way door.
    jobs_runner.resume()
    jobs_runner.submit("unit_test_after_resume", lambda: None, owner=ALICE)
    assert jobs_runner.drain(15.0)


def test_the_shutdown_is_actually_wired_into_the_lifespan():
    """`drain` existed for a year and nothing called it. That is the defect.

    A mechanism with no caller is indistinguishable from one that does not
    exist, and this repository has four of them on record. So the guard is not
    "quiesce works" — the two tests above prove that — but "the application
    calls it, on the way down, after the yield".
    """
    # PARSED, NOT GREPPED. The first version asserted `"quiesce" in src` and
    # passed with the call replaced by `pass`, because the comment explaining
    # the shutdown says the word three times. That is the fourth guard in this
    # round to match its own prose; an AST cannot.
    src = textwrap.dedent(inspect.getsource(main.lifespan))
    tree = ast.parse(src)

    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)
             and n.func.attr == "quiesce"]
    assert calls, (
        "app.main.lifespan contains no call to quiesce, so a deploy still "
        "SIGKILLs whatever the backend is doing. (`drain` existed for a year "
        "with no caller; that is the defect this guard is about.)")

    yields = [n for n in ast.walk(tree) if isinstance(n, ast.Yield)]
    assert len(yields) == 1, (
        f"lifespan has {len(yields)} yields; this guard assumes the one that "
        "separates startup from shutdown.")
    assert min(c.lineno for c in calls) > yields[0].lineno, (
        "quiesce is called BEFORE the yield, i.e. during startup. It belongs "
        "after it, where the shutdown half runs.")

    close_calls = [n for n in ast.walk(tree)
                   if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Name)
                   and n.func.id == "close_stores"]
    assert len(close_calls) == 1, (
        "lifespan must close cognitive stores after quiesce, not merely define "
        "a cleanup helper")
    assert min(c.lineno for c in close_calls) > max(c.lineno for c in calls), (
        "store connections could be closed while a quiesced job is still using them")
    assert any(keyword.arg == "jobs_quiesced"
               for keyword in close_calls[0].keywords), (
        "store cleanup must leave connections open when quiesce times out")


def test_the_shutdown_budget_fits_inside_the_process_it_runs_in():
    """Three budgets nest, and each must finish before the one outside it.

    jobs 90 s < uvicorn --timeout-graceful-shutdown 100 < compose
    stop_grace_period 120 s. Invert any pair and the graceful path never
    completes: the outer layer kills the inner one mid-way and the whole
    mechanism is a SIGKILL wearing a longer timeout.
    """
    repo = Path(__file__).resolve().parents[2]
    dockerfile = (repo / "infra" / "ai-svc.Dockerfile").read_text(encoding="utf-8")
    m = re.search(r"--timeout-graceful-shutdown\s+(\d+)", dockerfile)
    assert m, "the image no longer sets --timeout-graceful-shutdown"
    uvicorn_s = int(m.group(1))
    assert jobs_runner.JOB_SHUTDOWN_DRAIN_S < uvicorn_s, (
        f"the job drain budget ({jobs_runner.JOB_SHUTDOWN_DRAIN_S} s) is not "
        f"inside uvicorn's graceful shutdown ({uvicorn_s} s), so uvicorn kills "
        "the drain half-way through.")
