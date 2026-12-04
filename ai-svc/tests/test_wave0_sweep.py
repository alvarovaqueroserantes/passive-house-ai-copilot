"""Wave 0 · unit 0.8 — where sweep temp artefacts live, and who reaps them.

A sweep writes one ~10 MB openpyxl copy of the workbook per variant into a temp
directory, and until this unit nothing ever deleted one — not on success, not on
failure, not after a SIGKILL. On the production box (Contabo VPS 4, 4 vCPU /
8 GB) that is a slow leak rather than a crash, which is the kind of thing nobody
notices until it is urgent.

These tests pin the two properties that fix it, and one that must NOT change:

  * the root is configurable (``settings.SWEEP_DIR`` / ``PLATFORM_SWEEP_DIR``) and is
    resolved AT USE, so ``conftest.py``'s per-test isolation and a live ``.env``
    both reach it;
  * a directory whose owning process is gone is reaped however fresh, one whose
    owner is alive is not, and age remains the backstop for both;
  * the reaper never raises into the caller. Tidying up must not cost a
    measurement.

Every test either passes ``configured=`` or monkeypatches ``tempfile.gettempdir``
— deliberately. A bare ``_reap_stale()`` here would scan the developer's REAL
temp directory and delete things out of it.
"""
from __future__ import annotations

import gc
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from app import phpp_graph_eval as ev
from app.settings import settings
from phpp import recalc as r


def _dead_pid() -> int:
    """A PID that is provably not running: start a process, reap it, release it.

    ``del`` + ``gc.collect()`` matter on Windows: while ``Popen`` still holds an
    open handle the PID cannot be recycled and ``OpenProcess`` still succeeds
    (it reports exit code 0, which ``_pid_alive`` already reads as dead — but a
    released handle is the case a real crashed worker leaves behind, so that is
    the one worth testing).
    """
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    pid = p.pid
    del p
    gc.collect()
    return pid


def _plant(root: Path, prefix: str, pid: int | None, *, age_s: float = 0.0,
           tag: str = "abc123") -> Path:
    """Create a temp artefact of ours, owned by `pid`, `age_s` seconds old.

    `tag` stands in for ``mkdtemp``'s random suffix; two plants in one directory
    need two of them.
    """
    name = f"{prefix}{pid}_{tag}" if pid is not None else f"{prefix}{tag}"
    d = root / name
    d.mkdir()
    (d / "Reference_SWEEP0.xlsx").write_bytes(b"a workbook copy would be ~10 MB")
    if age_s:
        stamp = time.time() - age_s
        os.utime(d, (stamp, stamp))
    return d


class TestTempRoot:
    """settings.SWEEP_DIR is honoured, empty falls back, and both resolve at use."""

    def test_sweep_dir_is_honoured_when_set(self, tmp_path):
        root = tmp_path / "scratch" / "sweeps"   # note: does not exist yet
        made = r._mkdtemp(r._SWEEP_PREFIX, str(root))
        assert made.parent == root, f"{made} did not land under the configured root"
        assert made.is_dir()
        assert made.name.startswith(f"{r._SWEEP_PREFIX}{os.getpid()}_"), (
            f"{made.name} carries no owner PID — the reaper reads it from the name")

    def test_an_empty_sweep_dir_falls_back_to_the_platform_temp_dir(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv("PLATFORM_SWEEP_DIR", raising=False)
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        assert r._temp_root("") == tmp_path
        assert r._configured_root("") is None, (
            "unset must mean 'omit dir= entirely', so the unconfigured path stays "
            "byte-for-byte what it was before this unit")
        assert r._mkdtemp(r._SWEEP_PREFIX, "").parent == tmp_path

    def test_the_env_var_is_read_when_no_setting_is_passed(self, tmp_path, monkeypatch):
        """phpp-graph is vendored and cannot import app.settings: two readers, one name."""
        monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(tmp_path / "from_env"))
        assert r._temp_root() == tmp_path / "from_env"

    def test_the_root_is_resolved_at_use_not_at_import(self, tmp_path, monkeypatch):
        """A root frozen at import would not follow conftest's per-test isolation."""
        monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(tmp_path / "first"))
        assert r._temp_root() == tmp_path / "first"
        monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(tmp_path / "second"))
        assert r._temp_root() == tmp_path / "second", (
            "the second read returned the first answer — the root was cached")

    def test_an_unusable_root_falls_back_instead_of_killing_every_recalc(
            self, tmp_path, monkeypatch):
        """One typo in a compose file must not take the numbers lane down."""
        blocker = tmp_path / "not_a_directory"
        blocker.write_text("this is a file")
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        assert r._temp_root(str(blocker / "sweeps")) == tmp_path
        made = r._mkdtemp(r._SWEEP_PREFIX, str(blocker / "sweeps"))
        assert made.parent == tmp_path and made.is_dir()


class TestReaper:
    """Dead owner → gone. Live owner → kept, until age says otherwise."""

    def test_a_dead_owner_is_reaped_even_when_fresh(self, tmp_path):
        """The crashed / OOM-killed run. Age would not have caught this for 6 h."""
        orphan = _plant(tmp_path, r._SWEEP_PREFIX, _dead_pid())
        assert r._reap_stale(configured=str(tmp_path)) == 1
        assert not orphan.exists(), "an abandoned sweep directory survived"

    def test_a_live_owner_is_not_reaped(self, tmp_path):
        """Deleting a directory a running sweep is writing into is data loss."""
        mine = _plant(tmp_path, r._SWEEP_PREFIX, os.getpid())
        profile = _plant(tmp_path, r._PROFILE_PREFIX, os.getpid())
        assert r._reap_stale(configured=str(tmp_path)) == 0
        assert mine.exists(), "the reaper deleted a LIVE process's sweep directory"
        assert profile.exists()

    def test_a_live_owner_is_still_reaped_once_it_is_old(self, tmp_path):
        """The documented divergence from app/rag.py::_reap_stale_copies.

        There a live PID protects its directory absolutely — it IS the store that
        process reads for its whole life. Here the artefact is dead weight the
        moment the recalculation returns, and a recalculation is bounded at 600 s
        by ``recalc_with_libreoffice``'s timeout, so 6 h is 36× the longest
        possible in-use window. Without this rule the single long-lived worker
        would never reap any of its OWN artefacts, which is the leak itself.
        """
        old = _plant(tmp_path, r._SWEEP_PREFIX, os.getpid(), age_s=r._REAP_AGE_S + 60)
        assert r._reap_stale(configured=str(tmp_path)) == 1
        assert not old.exists()

    def test_a_directory_without_a_pid_is_still_judged_by_age(self, tmp_path):
        """Pre-Wave-0 names carry no PID. They must keep being reaped, by age alone."""
        legacy_old = _plant(tmp_path, r._OUTPUT_PREFIX, None, age_s=r._REAP_AGE_S + 60,
                            tag="old")
        legacy_new = _plant(tmp_path, r._OUTPUT_PREFIX, None, tag="new")
        assert r._reap_stale(configured=str(tmp_path)) == 1
        assert not legacy_old.exists()
        assert legacy_new.exists(), "a fresh dir was reaped — that kills a live recalc"

    def test_nothing_that_is_not_ours_is_ever_touched(self, tmp_path):
        theirs = tmp_path / "somebody_elses_dir"
        theirs.mkdir()
        os.utime(theirs, (0, 0))                       # as stale as it gets
        loose = tmp_path / f"{r._SWEEP_PREFIX}{_dead_pid()}_note.txt"
        loose.write_text("our prefix, but a file, not one of our directories")
        assert r._reap_stale(configured=str(tmp_path)) == 0
        assert theirs.exists(), "the reaper deleted a directory that is not ours"
        assert loose.exists()

    def test_the_reaper_never_raises_into_the_caller(self, tmp_path, monkeypatch):
        """A failed tidy-up may cost a directory. It may never cost a measurement."""
        _plant(tmp_path, r._SWEEP_PREFIX, _dead_pid())

        def boom(*a, **kw):
            raise RuntimeError("rmtree exploded")

        monkeypatch.setattr(r.shutil, "rmtree", boom)
        assert r._reap_stale(configured=str(tmp_path)) == 0

        monkeypatch.setattr(r, "_temp_root", boom)
        assert r._reap_stale(configured=str(tmp_path)) == 0

    def test_a_missing_root_is_not_an_error(self, tmp_path):
        assert r._reap_stale(configured=str(tmp_path / "never_created" / "x")) == 0


class TestPidLiveness:
    """The probe the whole owner rule rests on, on this platform."""

    def test_this_process_reads_as_alive(self):
        assert r._pid_alive(os.getpid()) is True

    def test_a_released_pid_reads_as_dead(self):
        assert r._pid_alive(_dead_pid()) is False

    def test_an_unreadable_pid_counts_as_alive(self):
        """Never delete on a guess: 0 and negatives are not answers, they are noise."""
        assert r._pid_alive(0) is True
        assert r._pid_alive(-1) is True

    def test_the_owner_pid_is_read_back_out_of_the_name(self):
        made_name = f"{r._SWEEP_PREFIX}{os.getpid()}_ab3xyz"
        assert r._owner_pid(made_name, r._SWEEP_PREFIX) == os.getpid()
        assert r._owner_pid(f"{r._SWEEP_PREFIX}ab3xyz", r._SWEEP_PREFIX) is None


class TestSweepWiring:
    """The reaper runs where a sweep starts — not on a timer nobody owns."""

    def test_a_sweep_lands_in_sweep_dir_and_reaps_the_abandoned_first(
            self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "SWEEP_DIR", str(tmp_path))
        orphan = _plant(tmp_path, r._SWEEP_PREFIX, _dead_pid())
        out_dir = ev._sweep_out_dir()
        assert out_dir.parent == tmp_path, f"{out_dir} ignored settings.SWEEP_DIR"
        assert out_dir.is_dir()
        assert not orphan.exists(), "a sweep started without reaping what was abandoned"

    def test_evaluate_designs_goes_through_the_helper(self, tmp_path, monkeypatch):
        """Wired at the one place ``evaluate_designs`` chooses its own directory.

        Cheap on purpose: ``_validate_extra_coords`` returns ``()`` for
        ``extra_coords=None`` without opening the workbook, so this reaches the
        out_dir decision with no real file and no LibreOffice run.
        """
        sentinel = RuntimeError("the helper was called")

        def boom():
            raise sentinel

        monkeypatch.setattr(ev, "_sweep_out_dir", boom)
        with pytest.raises(RuntimeError) as caught:
            ev.evaluate_designs(tmp_path / "no_such_workbook.xlsx", [{"wall_u": 0.15}])
        assert caught.value is sentinel

    def test_an_explicit_out_dir_is_still_honoured(self, tmp_path, monkeypatch):
        """No lost behaviour: callers that pass their own directory keep it."""
        chosen = tmp_path / "caller_chose_this"
        called = []
        monkeypatch.setattr(ev, "_sweep_out_dir", lambda: called.append(1))
        monkeypatch.setattr(ev, "_validate_extra_coords", lambda *a, **kw: ())
        # Reaching the write phase needs a real workbook; asserting the branch is
        # not taken is what this test is for, and openpyxl stops it at the first
        # load with FileNotFoundError — AFTER the out_dir decision has been made.
        with pytest.raises(FileNotFoundError):
            ev.evaluate_designs(tmp_path / "no_such_workbook.xlsx",
                                [{"wall_u": 0.15}], chosen)
        assert not called, "an explicit out_dir was overridden by the helper"
        assert chosen.is_dir()
