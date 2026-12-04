"""The canary proves the engine's SHAPE, not only its arithmetic (W4.5).

"soffice is on PATH" said ok through an entire outage, which is why the canary
recalculates `A1=2, A2=A1*3` and requires 6. That checks the maths. It does not
check the GRID.

MEASURED 2026-09-08 on the reference workbook: the widest column PHPP uses is
**976** — `Components!AKN10`. LibreOffice before 7.4 caps the sheet at 1,024
columns (AMJ), which leaves **48 columns of headroom**. That is not urgent and it
is not theoretical: a PHPP with a few more variant columns crosses it, and an old
Calc does not report the loss. The cells beyond the cap are simply absent, so a
KPI that reads one comes back missing and is diagnosed as a broken model.

So the canary now round-trips a value at `AMK1`. A version string is a claim; a
cell that survives is a fact — a build compiled with the old grid, or a wrapper
shelling out to something else, still prints whatever version it likes.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import phpp_bridge

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "infra" / "ai-svc.Dockerfile"


@pytest.fixture(autouse=True)
def _forget_the_version():
    """The version probe caches a SUCCESSFUL answer for the process.

    Which is right in production -- the binary does not change under a running
    worker -- and poison here: every test below scripts a different
    `subprocess.run`, and without this the second one reads the first one's
    answer. The cache is cleared rather than disabled so what runs in the tests
    is the production function.
    """
    phpp_bridge._version_cache[0] = None
    yield
    phpp_bridge._version_cache[0] = None


# -- version parsing ---------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("LibreOffice 25.2.3.2 520(Build:2)", (25, 2, 3)),
    ("LibreOffice 7.4.7.2 40(Build:2)", (7, 4, 7)),
    ("LibreOffice 6.1", (6, 1)),
])
def test_a_version_line_is_parsed(raw, expected, monkeypatch):
    monkeypatch.setattr(phpp_bridge, "_recalc", phpp_bridge._recalc)

    class _Done:
        stdout, stderr = raw, ""

    monkeypatch.setattr("subprocess.run", lambda *a, **k: _Done())
    got_raw, got = phpp_bridge._soffice_version()
    assert got_raw == raw
    assert got == expected


def test_an_unparseable_line_is_reported_rather_than_guessed(monkeypatch):
    class _Done:
        stdout, stderr = "something went wrong", ""

    monkeypatch.setattr("subprocess.run", lambda *a, **k: _Done())
    raw, parsed = phpp_bridge._soffice_version()
    assert raw == "something went wrong"
    assert parsed == ()


def test_an_absent_binary_is_not_an_exception(monkeypatch):
    """The canary reports, never raises — including about itself."""
    def _boom(*a, **k):
        raise FileNotFoundError("soffice")

    monkeypatch.setattr("subprocess.run", _boom)
    assert phpp_bridge._soffice_version() == ("", ())


def test_a_successful_probe_is_cached(monkeypatch):
    """The binary cannot change under a running worker, and the canary is reached
    from a health route. A subprocess per call buys nothing."""
    calls = []

    class _Done:
        stdout, stderr = "LibreOffice 25.2.3.2", ""

    def _run(*a, **k):
        calls.append(a)
        return _Done()

    monkeypatch.setattr("subprocess.run", _run)
    assert phpp_bridge._soffice_version()[1] == (25, 2, 3)
    assert phpp_bridge._soffice_version()[1] == (25, 2, 3)
    assert len(calls) == 1, f"the probe ran {len(calls)} times"


def test_a_FAILED_probe_is_not_cached(monkeypatch):
    """THE HALF `lru_cache` GOT WRONG, and it was the first implementation.

    A probe that fails once — a busy box, a soffice mid-upgrade, the 15-second
    timeout — would report "unknown" for the life of the worker, and the canary
    would go on saying it could not identify an engine that was answering
    perfectly well by the next request.
    """
    state = {"fail": True}

    class _Done:
        stdout, stderr = "LibreOffice 25.2.3.2", ""

    def _run(*a, **k):
        if state["fail"]:
            raise OSError("busy")
        return _Done()

    monkeypatch.setattr("subprocess.run", _run)
    assert phpp_bridge._soffice_version() == ("", ())
    state["fail"] = False
    assert phpp_bridge._soffice_version()[1] == (25, 2, 3), (
        "a transient failure was cached, so the worker reports 'unknown' forever")


def test_the_probe_prefers_the_console_binary_on_windows(monkeypatch):
    """THE ACTUAL FIX FOR THE TWO-MINUTE BLOCK, and nothing covered it.

    `soffice.exe --version` does not exit on Windows — measured at the full
    120-second timeout, returning nothing, on a path `GET /status?canary=1`
    reaches from an HTTP route. `soffice.com`, the console variant beside it,
    answered in 0.17 s.
    """
    monkeypatch.setattr(phpp_bridge.os, "name", "nt")
    monkeypatch.setattr(phpp_bridge._recalc, "_soffice_bin",
                        lambda: r"C:\LibreOffice\program\soffice.exe")
    monkeypatch.setattr(phpp_bridge.os.path, "exists", lambda p: True)
    assert phpp_bridge._version_binary().endswith("soffice.com")


def test_the_exe_is_kept_when_there_is_no_console_sibling(monkeypatch):
    """An install without the `.com` must not be handed a path that is not there."""
    monkeypatch.setattr(phpp_bridge.os, "name", "nt")
    monkeypatch.setattr(phpp_bridge._recalc, "_soffice_bin",
                        lambda: r"C:\LibreOffice\program\soffice.exe")
    monkeypatch.setattr(phpp_bridge.os.path, "exists", lambda p: False)
    assert phpp_bridge._version_binary().endswith("soffice.exe")


def test_linux_is_untouched(monkeypatch):
    """There is no `.com` on Linux, and the container is where the published
    numbers were measured."""
    monkeypatch.setattr(phpp_bridge.os, "name", "posix")
    monkeypatch.setattr(phpp_bridge._recalc, "_soffice_bin", lambda: "soffice")
    assert phpp_bridge._version_binary() == "soffice"


def test_the_probe_does_not_wait_two_minutes(monkeypatch):
    """A label that costs two minutes is not a label. Fifteen seconds is the
    budget, and it is the value actually passed — not a constant beside a call
    that ignores it."""
    seen: dict = {}

    class _Done:
        stdout, stderr = "LibreOffice 25.2.3.2", ""

    def _run(*a, **k):
        seen["timeout"] = k.get("timeout")
        return _Done()

    monkeypatch.setattr("subprocess.run", _run)
    phpp_bridge._soffice_version()
    assert phpp_bridge._VERSION_TIMEOUT_S <= 30
    assert seen["timeout"] == phpp_bridge._VERSION_TIMEOUT_S


# -- the constants -----------------------------------------------------------

def test_the_wide_column_is_actually_past_the_old_limit():
    """`AMJ` is column 1,024. The probe must land past it or it proves nothing."""
    letters = re.match(r"([A-Z]+)", phpp_bridge._WIDE_COLUMN_CELL).group(1)
    index = 0
    for ch in letters:
        index = index * 26 + (ord(ch) - 64)
    assert index > 1024, f"{phpp_bridge._WIDE_COLUMN_CELL} is column {index}"


def test_the_minimum_version_is_the_one_that_widened_the_grid():
    assert phpp_bridge._MIN_SOFFICE_VERSION == (7, 4)


def test_the_baseline_version_matches_the_committed_measurement():
    """`docs/gates/libreoffice-vs-excel.md` describes one specific binary. A
    constant that drifted from it would let a reader compare a fresh run against
    a table produced by a different engine and call the difference a regression.
    """
    gate = (REPO / "docs" / "gates" / "libreoffice-vs-excel.md").read_text(
        encoding="utf-8")
    assert phpp_bridge.RECALC_BASELINE_VERSION in gate, (
        f"{phpp_bridge.RECALC_BASELINE_VERSION} is not the version the committed "
        "baseline was measured on")


# -- the canary's new refusals ------------------------------------------------

def _canary_with(monkeypatch, values, version=("LibreOffice 25.2.3.2", (25, 2, 3))):
    """Run the canary against scripted recalculated values.

    A PRIVATE BREAKER, and that is not tidiness. A failing canary calls
    `_breaker.record_failure`, and `phpp_bridge._breaker` is a module-level
    singleton shared by every test in the process. The first version of these
    tests recorded three real failures into it, which OPENED it — and every
    recalculation afterwards was refused, so four tests in
    `test_phpp_graph_eval.py` failed in a combined run and passed on their own.
    A test that breaks other tests is worse than the defect it guards.
    """
    monkeypatch.setattr(phpp_bridge, "_breaker", phpp_bridge._EngineBreaker())
    monkeypatch.setattr(phpp_bridge, "_canary_cache",
                        {"ok": None, "at": None, "error": None, "seconds": None})
    monkeypatch.setattr(phpp_bridge, "read_values", lambda p, coords: values)
    monkeypatch.setattr(phpp_bridge, "recalc_workbook",
                        lambda p: Path(p).parent / "recalc_x" / "canary.xlsx")
    monkeypatch.setattr(phpp_bridge, "_soffice_version", lambda: version)
    return phpp_bridge.recalc_canary(force=True)


def test_the_canary_passes_when_both_halves_hold(monkeypatch):
    out = _canary_with(monkeypatch, {"Sheet!A2": 6, "Sheet!A3": 42})
    assert out["ok"] is True, out
    assert out["error"] is None


def test_wrong_arithmetic_still_fails(monkeypatch):
    out = _canary_with(monkeypatch, {"Sheet!A2": 5, "Sheet!A3": 42})
    assert out["ok"] is False
    assert "arithmetic" in out["error"]


def test_a_narrow_grid_fails_even_when_the_arithmetic_is_right(monkeypatch):
    """THE NEW HALF. An old Calc computes `A1*3` perfectly and drops column
    1,025 without a word."""
    out = _canary_with(monkeypatch, {"Sheet!A2": 6})
    assert out["ok"] is False
    assert "1,024 columns" in out["error"], out["error"]


def test_an_old_version_fails_even_when_both_cells_are_right(monkeypatch):
    """Belt and braces: a build that somehow round-trips the cell but reports a
    version below the one the platform was measured on is still a surprise, and a
    surprise in the recalculation engine is not something to discover from a
    customer."""
    out = _canary_with(monkeypatch, {"Sheet!A2": 6, "Sheet!A3": 42},
                       version=("LibreOffice 7.0.4.2", (7, 0, 4)))
    assert out["ok"] is False
    assert "7.0.4.2" in out["error"]


def test_the_canary_reports_which_engine_ran(monkeypatch):
    out = _canary_with(monkeypatch, {"Sheet!A2": 6, "Sheet!A3": 42})
    assert out["soffice_version"] == "LibreOffice 25.2.3.2"
    assert out["baseline_version"] == phpp_bridge.RECALC_BASELINE_VERSION


@pytest.mark.slow
def test_the_real_canary_passes_against_the_real_engine():
    """THE END-TO-END HALF, and nothing else here covers it.

    Every test above scripts `read_values`, so the workbook the canary WRITES
    never matters to them: deleting the line that puts a value in `AMK1` left
    them all green while the real canary would fail on a correct engine.
    """
    if not phpp_bridge.soffice_available():
        pytest.skip("LibreOffice is not on PATH")
    out = phpp_bridge.recalc_canary(force=True)
    assert out["ok"] is True, out
    assert out["soffice_version"], "the canary did not report an engine version"


# -- the image ---------------------------------------------------------------

def test_the_image_names_its_debian_release():
    """`python:3.11-slim` follows whatever Debian is current. The day it rolls,
    a cache miss rebuilds the recalculation engine on a different Calc and every
    number in `docs/gates/` describes a binary that is no longer shipped."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    base = re.search(r"^FROM (python:[^\s]+) AS base", text, re.M)
    assert base, "the base stage is no longer a python image — update this test"
    assert base.group(1) != "python:3.11-slim", (
        "the base image floats across Debian releases again")
    assert "trixie" in base.group(1), base.group(1)


def test_the_image_installs_no_java():
    """Calc's formula engine does not use it — Java is Base's scripting and JDBC
    runtime, and macro-enabled workbooks are refused at upload. Removing it was
    MEASURED: the recalculation baseline's 116 engine disagreements came back as
    the identical cell set, with and without the JRE.
    """
    install = DOCKERFILE.read_text(encoding="utf-8")
    # Only the RUN lines: the explanation above them names the package on purpose.
    lines = [line for line in install.splitlines()
             if not line.lstrip().startswith("#")]
    body = "\n".join(lines)
    for package in ("default-jre", "openjdk", "default-jdk"):
        assert package not in body, (
            f"{package} is back in the image. If that is deliberate, say why "
            "here: it was removed after measuring that the recalculation "
            "baseline is byte-identical without it.")
