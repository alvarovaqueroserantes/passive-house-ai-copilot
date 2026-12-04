"""A compile is five numbers, not one (W4.11, 2026-09-08).

WHY
---
The compile is quoted everywhere on this branch as "88 s" — in `CLAUDE.md`, in
`gate.compose.yml`, in three module docstrings. Every decision about that cost
needs to know where it goes: whether the openpyxl `knowledge` pass is worth
caching separately, whether `validations` really is the 15 s its docstring
claims, whether the last deploy made `graph` slower. Nobody has ever had those
numbers, so every answer about the platform's own compile cost has been an
estimate — which is the one thing it forbids itself everywhere else.

WHAT IS ASSERTED
----------------
Not durations. That every stage the compile enters is timed, that the LAST one
is closed (it has no successor to close it, so a naive implementation reports
four of five), that a failed compile still reports what it spent, and that the
register cannot grow without bound on a long-lived worker.
"""
from __future__ import annotations

import pytest

from app import phpp_brain


class _Clock:
    """A monotonic clock the test drives.

    `time.sleep(0.01)` on Windows returns after anything from 1 ms to 16 ms, so a
    test that sleeps and asserts a floor is a test that fails on someone else's
    machine at 3 a.m. and teaches them to rerun it. What is being checked here is
    arithmetic, not the operating system's timer.
    """

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(phpp_brain.time, "monotonic", c.monotonic)
    return c


@pytest.fixture(autouse=True)
def _clean_registers():
    phpp_brain._stage_open.clear()
    phpp_brain._stage_seconds.clear()
    phpp_brain._compile_stage.clear()
    yield
    phpp_brain._stage_open.clear()
    phpp_brain._stage_seconds.clear()
    phpp_brain._compile_stage.clear()


def test_a_stage_is_timed_between_its_open_and_the_next_one(clock):
    phpp_brain._set_stage("k", "reading")
    clock.advance(2.5)
    phpp_brain._set_stage("k", "graph")
    assert phpp_brain._stage_seconds["k"]["reading"] == 2.5
    assert "graph" not in phpp_brain._stage_seconds, (
        "a stage was banked before it finished")


def test_the_last_stage_is_closed_explicitly(clock):
    """THE ONE A NAIVE IMPLEMENTATION GETS WRONG. `saving` has no successor to
    close its clock, so without `_close_stage` at the end a compile reports four
    of its five numbers and the total silently under-reports."""
    phpp_brain._set_stage("k", "saving")
    clock.advance(3.0)
    phpp_brain._close_stage("k")
    assert phpp_brain._stage_seconds["k"]["saving"] == 3.0


def test_closing_twice_does_not_double_count(clock):
    phpp_brain._set_stage("k", "graph")
    clock.advance(5.0)
    phpp_brain._close_stage("k")
    clock.advance(60.0)
    phpp_brain._close_stage("k")
    assert phpp_brain._stage_seconds["k"]["graph"] == 5.0


def test_a_stage_entered_twice_accumulates(clock):
    """A store miss that falls through to a compile enters `reading` twice. That
    is time the compile actually spent; the last visit alone would under-report
    it, and the total is what a reader compares against "88 s"."""
    phpp_brain._set_stage("k", "reading")
    clock.advance(1.0)
    phpp_brain._set_stage("k", "graph")
    clock.advance(10.0)
    phpp_brain._set_stage("k", "reading")
    clock.advance(0.5)
    phpp_brain._close_stage("k")
    assert phpp_brain._stage_seconds["k"]["reading"] == 1.5
    assert phpp_brain._stage_seconds["k"]["graph"] == 10.0


def test_every_declared_stage_can_be_timed():
    for stage in phpp_brain.COMPILE_STAGES:
        phpp_brain._set_stage("k", stage)
    phpp_brain._close_stage("k")
    assert set(phpp_brain._stage_seconds["k"]) == set(phpp_brain.COMPILE_STAGES)


def test_the_stage_register_still_drives_graph_status():
    """The timing must not displace the thing `graph_status` reports. The client
    polls for a STAGE NAME; a refactor that recorded durations and stopped
    setting `_compile_stage` would leave the progress display blank."""
    phpp_brain._set_stage("k", "knowledge")
    assert phpp_brain._compile_stage["k"] == "knowledge"


def test_the_register_does_not_grow_without_bound():
    """A diagnostic register on a worker that lives for weeks."""
    for i in range(phpp_brain._STAGE_HISTORY * 3):
        phpp_brain._set_stage(f"k{i}", "graph")
        phpp_brain._close_stage(f"k{i}")
    assert len(phpp_brain._stage_seconds) <= phpp_brain._STAGE_HISTORY


def test_timings_are_addressable_by_the_path_a_caller_has(tmp_path, clock):
    """`submit_graph_compile` holds a PATH, not the content key. If the lookup
    disagreed with the key the compile used, the job record would carry `{}`
    forever and nobody would notice — an empty dict is also what a store hit
    legitimately reports."""
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")
    key = phpp_brain._content_key(str(book))
    phpp_brain._set_stage(key, "graph")
    clock.advance(88.0)
    phpp_brain._close_stage(key)
    assert phpp_brain.compile_timings(str(book)) == {"graph": 88.0}


def test_an_uncompiled_path_reports_nothing_rather_than_guessing(tmp_path):
    book = tmp_path / "never.xlsx"
    book.write_bytes(b"bytes")
    assert phpp_brain.compile_timings(str(book)) == {}


def test_the_job_record_carries_the_stages(tmp_path, monkeypatch, clock):
    """The plan's gate: the job's own result dict contains them.

    Driven through `submit_graph_compile`'s inner function rather than asserted
    about the module, because the gap between "the timings exist" and "the job
    reports them" is exactly one forgotten key.
    """
    from app import jobs_runner

    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")
    key = phpp_brain._content_key(str(book))

    class _Session:
        graph = type("G", (), {"node_count": 7})()

    def _fake_get_session(path):
        phpp_brain._set_stage(key, "graph")
        clock.advance(88.0)
        phpp_brain._close_stage(key)
        return _Session()

    monkeypatch.setattr(phpp_brain, "get_session", _fake_get_session)
    captured: dict = {}

    def _fake_submit(kind, fn, **kwargs):
        captured["result"] = fn()
        return {"id": "job1"}

    monkeypatch.setattr(jobs_runner, "submit", _fake_submit)
    monkeypatch.setattr(jobs_runner, "_owner_of_upload", lambda p: "someone")
    jobs_runner.submit_graph_compile(book)

    result = captured["result"]
    assert result["node_count"] == 7
    assert result["stage_seconds"] == {"graph": 88.0}, result


def test_get_session_banks_the_final_stage(tmp_path, monkeypatch, clock):
    """THE WIRING, and nothing covered it.

    Every other test here calls `_close_stage` itself, so deleting the call from
    `get_session`'s success path left them all green while a real compile
    reported four stages of five and a total short by however long `saving` took.
    The stub walks the same stages the real `_compile_session` does.
    """
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")
    key = phpp_brain._content_key(str(book))

    class _Session:
        graph = type("G", (), {"node_count": 3})()
        knowledge = None
        path = str(book)
        sha256 = key

    def _fake_compile(k, file_path, file_id=None):
        for stage in phpp_brain.COMPILE_STAGES:
            phpp_brain._set_stage(k, stage)
            clock.advance(10.0)
        return _Session()

    monkeypatch.setattr(phpp_brain, "_compile_session", _fake_compile)
    monkeypatch.setattr(phpp_brain, "_sessions", type(phpp_brain._sessions)())
    phpp_brain.get_session(str(book))

    timings = phpp_brain.compile_timings(str(book))
    assert set(timings) == set(phpp_brain.COMPILE_STAGES), timings
    assert timings["saving"] == 10.0, (
        "the final stage was never closed — a compile reports four of its five "
        f"numbers: {timings}")
    assert sum(timings.values()) == 50.0


def test_a_failed_compile_still_reports_what_it_spent(tmp_path, monkeypatch, clock):
    """The compile that is worth timing most is the one that did not finish."""
    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")
    key = phpp_brain._content_key(str(book))

    def _boom(k, file_path, file_id=None):
        phpp_brain._set_stage(k, "reading")
        clock.advance(2.0)
        phpp_brain._set_stage(k, "graph")
        clock.advance(40.0)
        raise RuntimeError("openpyxl gave up")

    monkeypatch.setattr(phpp_brain, "_compile_session", _boom)
    monkeypatch.setattr(phpp_brain, "_sessions", type(phpp_brain._sessions)())
    with pytest.raises(RuntimeError):
        phpp_brain.get_session(str(book))

    timings = phpp_brain.compile_timings(str(book))
    assert timings == {"reading": 2.0, "graph": 40.0}, timings
    assert key not in phpp_brain._compile_stage, (
        "a failed compile left a stage behind — the client reports work in "
        "progress forever")
