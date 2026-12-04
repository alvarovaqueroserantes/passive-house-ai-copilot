"""A running job that is not running any more says so (P6.8).

`conversations.JOB_ACTIVE_STATUSES` has carried the definition since jobs
existed — "a ``running`` row older than the horizon is a STUCK job, and it is the
only evidence that it is stuck" — and nothing read it. So a job body that hung
reported ``running`` for ever, the client polled it to its ten-minute ceiling and
then blamed the workbook for being large, and the one fact that mattered — that
the single workbook lane was held by something nothing would end — was in the
row the whole time.

REPORT, NEVER KILL, and the tests below are written around that. Nothing here
cancels anything: `stuck` is a READ-SIDE verdict and the row keeps saying
``running``, because writing to a row whose worker may still be alive is exactly
what "the register reports, it does not kill" rules out. A horizon that reaped a
merely-slow job would be worse than the hang it was meant to catch.

The horizon is driven by MOVING `started_at` into the past rather than by
sleeping. A test that proves a 1,800 s horizon by waiting 1,800 s is one nobody
runs, and the behaviour under test is the comparison, not the clock.
"""
from __future__ import annotations

import threading
import time

import pytest

from app import conversations, jobs_runner
from app.settings import settings


ALICE = "alice@example.com"
BOB = "bob@example.com"


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setattr(jobs_runner, "JOB_SLOT_WAIT_S", 5.0)
    jobs_runner.slots.reset()
    yield jobs_runner
    jobs_runner.slots.reset()
    assert jobs_runner.drain(30.0)


class _Gate:
    """A job body that blocks until released — a hang, on demand."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self):
        self.started.set()
        self.release.wait(20.0)
        return {"ok": True}


def _age(job_id: str, seconds: float) -> None:
    """Move this row's ``started_at`` into the past. The row is not otherwise
    touched — its ``status`` stays whatever the runner set."""
    with conversations._lock:
        conn = conversations._connect()
        conn.execute("UPDATE jobs SET started_at = ? WHERE id = ?",
                     (time.time() - seconds, job_id))
        conn.commit()


# ── stuck_for: the comparison, on its own ────────────────────────────────────

def test_a_fresh_running_row_is_not_stuck():
    assert jobs_runner.stuck_for(
        {"status": "running", "started_at": time.time()}) is None


def test_an_old_running_row_reports_how_far_past_the_horizon_it_is():
    over = jobs_runner.stuck_for(
        {"status": "running", "started_at": time.time() - (settings.JOB_MAX_RUN_S + 200)})
    assert over is not None
    # The age PAST the horizon, not the total age — that is the number that
    # decides anything, and the total is `started_at`.
    assert 195 < over < 205


@pytest.mark.parametrize("status", ["queued", "done", "failed", "cancelled"])
def test_only_a_running_row_can_be_stuck(status):
    """A queued row has not started; a terminal row has finished. Neither is a
    hang, and calling one stuck would report a lane that is not held."""
    assert jobs_runner.stuck_for(
        {"status": status, "started_at": time.time() - 99_999}) is None


def test_a_row_with_no_start_time_is_not_aged_into_a_verdict():
    # A queued row has no `started_at`; a running row without one cannot be
    # aged. Reading a missing value as 0 would make every such row infinitely
    # old, which is a fabricated verdict about a job nobody has measured.
    assert jobs_runner.stuck_for({"status": "running", "started_at": None}) is None
    assert jobs_runner.stuck_for({"status": "running", "started_at": 0}) is None


def test_a_horizon_of_zero_switches_it_off(monkeypatch):
    monkeypatch.setattr(settings, "JOB_MAX_RUN_S", 0.0)
    assert jobs_runner.stuck_for(
        {"status": "running", "started_at": time.time() - 99_999}) is None


# ── the gate the plan asks for: a body past the horizon, through the readers ──

def test_a_body_past_the_horizon_reads_stuck_while_the_row_stays_running(
        runner, monkeypatch):
    """THE GATE. Both halves matter: the verdict changes and the column does not."""
    monkeypatch.setattr(settings, "JOB_MAX_RUN_S", 60.0)
    body = _Gate()
    job = jobs_runner.submit("unit_test", body, owner=ALICE)
    assert body.started.wait(10.0)
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_RUNNING

    # Not stuck yet — the control, without which the assertion below could pass
    # against a function that returns `stuck` for anything running.
    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
    assert text.rstrip().endswith("[status: running]")
    assert "STUCK" not in text

    _age(job["id"], 60 + 300)

    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
    assert text.rstrip().endswith("[status: stuck]")
    assert "STUCK: 300 s past the 60 s horizon" in text
    assert "holds the single workbook lane" in text

    # THE ROW IS UNTOUCHED. Nothing cancelled it, nothing rewrote its status,
    # and the body is still running — which is the true state of the world and
    # the reason the verdict exists at all.
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_RUNNING
    assert body.started.is_set() and not body.release.is_set()

    body.release.set()
    assert jobs_runner.drain(15.0)
    # And once it finishes it is done, not stuck: the verdict was never a state.
    assert conversations.get_job(job["id"])["status"] == conversations.JOB_DONE
    assert jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0
                                  ).rstrip().endswith("[status: done]")


def test_graph_compile_state_reports_it_with_the_age_and_a_sentence(
        runner, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "JOB_MAX_RUN_S", 60.0)
    book = tmp_path / "A.xlsx"
    book.write_bytes(b"not a real workbook, but a real path")

    body = _Gate()
    job = jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, body, owner=ALICE,
                             lane=jobs_runner.LANE_WORKBOOK, workbook_path=book)
    assert body.started.wait(10.0)

    state = jobs_runner.graph_compile_state(str(book), ALICE)
    assert state["status"] == conversations.JOB_RUNNING

    _age(job["id"], 60 + 420)
    state = jobs_runner.graph_compile_state(str(book), ALICE)
    assert state["status"] == jobs_runner.STATUS_STUCK
    assert 415 < state["stuck_for_s"] < 425
    # A running row has no `exit_detail`, so this is the only sentence the
    # reader gets — it has to say what is true and what to do about it.
    assert "past the 60 s horizon" in state["detail"]
    assert "restarts" in state["detail"]

    body.release.set()
    assert jobs_runner.drain(15.0)


def test_a_stuck_job_is_still_owner_scoped(runner, monkeypatch, tmp_path):
    """A hang is a fact about somebody's workbook. "It is not yours" and "there
    is none" stay indistinguishable, which is the ruling every other job read
    already carries."""
    monkeypatch.setattr(settings, "JOB_MAX_RUN_S", 60.0)
    book = tmp_path / "B.xlsx"
    book.write_bytes(b"bytes")

    body = _Gate()
    job = jobs_runner.submit(jobs_runner.JOB_GRAPH_COMPILE, body, owner=ALICE,
                             lane=jobs_runner.LANE_WORKBOOK, workbook_path=book)
    assert body.started.wait(10.0)
    _age(job["id"], 60 + 100)

    assert jobs_runner.graph_compile_state(str(book), ALICE)["status"] == "stuck"
    assert jobs_runner.graph_compile_state(str(book), BOB)["status"] == "absent"
    assert "no such job" in jobs_runner.job_output(job["id"], owner=BOB, timeout_ms=0)

    body.release.set()
    assert jobs_runner.drain(15.0)


def test_the_status_marker_is_the_verdict_and_not_the_column(runner, monkeypatch):
    """`job_output`'s contract is that the text ALWAYS ends with `[status: …]`.

    A caller that reads only the suffix — which is what the contract promises —
    has to learn the same thing as one that reads the body. Asserted separately
    because the two are produced in different places and could drift.
    """
    monkeypatch.setattr(settings, "JOB_MAX_RUN_S", 30.0)
    body = _Gate()
    job = jobs_runner.submit("unit_test", body, owner=ALICE)
    assert body.started.wait(10.0)
    _age(job["id"], 30 + 5)

    text = jobs_runner.job_output(job["id"], owner=ALICE, timeout_ms=0)
    assert text.rstrip().endswith(f"[status: {jobs_runner.STATUS_STUCK}]")

    body.release.set()
    assert jobs_runner.drain(15.0)


def test_stuck_is_not_a_stored_status(runner):
    """The column keeps its five. `conversations.JOB_STATUSES` is checked on the
    way in, and a sixth value there would make `prune_jobs` either immortalise
    the row or delete one that is still running — the exact pair that constant's
    own comment warns about."""
    assert jobs_runner.STATUS_STUCK not in conversations.JOB_STATUSES
    assert set(conversations.JOB_STATUSES) == {
        "queued", "running", "done", "failed", "cancelled"}
