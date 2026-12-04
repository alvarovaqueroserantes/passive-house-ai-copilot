"""A file is not a result: the exit code decides.

``recalc_with_libreoffice`` asked only ``out.exists()``. ``r.returncode`` appeared
in exactly one place -- inside the error message for the no-file case -- so a
soffice that exited non-zero having already written something returned that
something, and every number read out of it was reported as an exact
recalculation. On a platform whose one hard promise is that numbers come from the
engine, a half-converted workbook is the worst possible source for a figure.

Latent until now: nothing in this tree kills soffice. Wave 4's cooperative-timeout
unit exists to start killing it, which is why this landed first and alone.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phpp import recalc  # noqa: E402


class _Result:
    """What `subprocess.run` returns, with only the fields this path reads."""

    def __init__(self, returncode: int) -> None:
        self.returncode = returncode
        self.stdout = ""
        self.stderr = "Fatal exception: Signal 11" if returncode else ""


def _drive(monkeypatch, tmp_path: Path, *, returncode: int, write: bool,
           tag: str = "a"):
    """Run the real function with soffice replaced, and nothing else."""
    # A FRESH out dir per call: two calls sharing one would let the first
    # call's file satisfy the second's `out.exists()`, and the no-file case
    # would silently stop being tested.
    work = tmp_path / tag
    work.mkdir()
    src = work / "book.xlsx"
    src.write_bytes(b"not a real workbook; nothing here parses it")
    out_dir = work / "out"
    out_dir.mkdir()

    def fake_run(cmd, **kw):
        # Mimic soffice: `--convert-to xlsx --outdir <dir> <src>` names its output
        # after the stem. `write=False` is the crash-before-flush case.
        if write:
            (out_dir / f"{src.stem}.xlsx").write_bytes(b"partially converted")
        return _Result(returncode)

    monkeypatch.setattr(recalc.subprocess, "run", fake_run)
    monkeypatch.setattr(recalc, "_soffice_bin", lambda: "soffice")
    return recalc.recalc_with_libreoffice(src, out_dir)


def test_a_clean_exit_that_produced_a_workbook_is_returned(monkeypatch, tmp_path):
    """The measured normal path. Exit 0 on the real 9.7 MB V10.6 workbook takes
    15.4 s in the gate image, so refusing non-zero costs nothing."""
    out = _drive(monkeypatch, tmp_path, returncode=0, write=True)
    assert out.exists() and out.name == "book.xlsx"


def test_a_nonzero_exit_that_left_a_file_behind_is_REFUSED(monkeypatch, tmp_path):
    """The defect. The file exists; the conversion did not finish."""
    with pytest.raises(RuntimeError) as e:
        _drive(monkeypatch, tmp_path, returncode=1, write=True)
    msg = str(e.value)
    assert "exited 1" in msg
    assert "refusing to read numbers" in msg


def test_the_refusal_does_not_read_as_a_CRASH_to_the_bridge(monkeypatch, tmp_path):
    """It must not trip the abort-retry machinery, and that is not cosmetic.

    ``phpp_bridge._ABORT_RE`` matches ``Abort trap|exit 134|signal 6|exit -6|
    wrote nothing`` and ``recalc_workbook`` RETRIES a match once, then calls
    ``record_failure`` -- which trips the circuit breaker and takes the
    exact-numbers lane down platform-wide. A cancelled or failed conversion is not
    a SIGABRT crash, so its message must not look like one.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from app.phpp_bridge import _ABORT_RE

    with pytest.raises(RuntimeError) as e:
        _drive(monkeypatch, tmp_path, returncode=134, write=True, tag="wrote")
    assert not _ABORT_RE.search(str(e.value)), (
        "the refusal reads as an abort, so the bridge will retry a failed "
        "conversion and then trip the breaker on it")

    # …while the genuine no-output case still does, which is what that machinery
    # was built for.
    with pytest.raises(RuntimeError) as e2:
        _drive(monkeypatch, tmp_path, returncode=134, write=False, tag="empty")
    assert _ABORT_RE.search(str(e2.value))
