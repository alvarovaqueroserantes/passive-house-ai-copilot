"""Anti-corruption layer between the Platform platform and the phpp-graph extraction brain.

This is the ONLY module under ``ai-svc/app`` that imports ``phpp.*``. Every other
module consumes this small, stable surface so the brain's internal API can evolve
without touching the 45-tool platform (see ``docs/phpp-graph.md``).

Two optional runtime dependencies gate the harder parts:
  * LibreOffice (``soffice``) + ``python-calamine`` → exact-value recalculation
    (raises :class:`RecalcUnavailable`; callers fall back to cached values).
  * The ``phpp-graph`` package itself → graph compilation / knowledge / analysis
    (raises :class:`BrainUnavailable` when the copied sub-project can't be imported).
"""
from __future__ import annotations

import hashlib
import logging

import re
import os
import shutil
import tempfile
import threading
import time
import sys
import weakref
from functools import lru_cache
from pathlib import Path
from typing import Any

import networkx as nx

log = logging.getLogger(__name__)

# The brain is a copied sub-project (not pip-installed). Promote it to an
# importable package from this single location.
_PHPP_GRAPH_DIR = Path(__file__).resolve().parent.parent / "phpp-graph"
if str(_PHPP_GRAPH_DIR) not in sys.path:
    sys.path.insert(0, str(_PHPP_GRAPH_DIR))

try:
    from phpp import recalc as _recalc  # noqa: E402
    from phpp import graph_engine as _graph_engine  # noqa: E402
    from phpp import extract as _extract  # noqa: E402
    from phpp import analysis as _analysis  # noqa: E402
    from phpp import validate as _validate  # noqa: E402

    _PHPP_AVAILABLE = True
except Exception:  # pragma: no cover - brain absent or deps missing
    _recalc = _graph_engine = _extract = _analysis = _validate = None
    _PHPP_AVAILABLE = False


#: The identity of the CODE that compiles a workbook into a graph.
#:
#: WHY A CACHE KEYED ON THE WORKBOOK ALONE IS NOT ENOUGH.
#:
#: The on-disk graph cache and the cross-turn store are content-addressed by the
#: workbook's sha256, which is exactly right for "is this the same file?" and
#: silently wrong for "was this built by the same compiler?". A deploy that
#: changes how a formula is parsed, how the taxonomy is assigned, or what a node
#: carries produces a DIFFERENT graph from the same bytes -- and every workbook
#: already in the cache keeps answering with the old one. The failure is not a
#: crash; it is `explain_number` tracing a dependency that the current parser
#: would not draw, for as long as the artifact survives.
#:
#: So the key carries both: the workbook's bytes and this tag.
#:
#: HASHED FROM SOURCE, not maintained by hand. A constant somebody remembers to
#: bump is a constant somebody forgets to bump, and the forgetting is invisible
#: -- the platform serves stale graphs and nothing says so. The cost is one
#: recompile per cached workbook after any deploy that touches these five files
#: (88 s each, and production compiles one at a time); the cost of the
#: alternative is a wrong answer with no symptom.
_COMPILER_SOURCES = (
    _PHPP_GRAPH_DIR / "phpp" / "graph_engine.py",
    _PHPP_GRAPH_DIR / "phpp" / "formula_parse.py",
    _PHPP_GRAPH_DIR / "phpp" / "compact_graph.py",
    _PHPP_GRAPH_DIR / "phpp" / "extract.py",
    Path(__file__).resolve(),
)


def _compiler_tag() -> str:
    """sha1 over the compiler's own source, or ``"unknown"`` if it cannot be read.

    ``"unknown"`` is deliberately a STABLE value rather than a random one. An
    unreadable source file must not make every process disagree about the key and
    recompile every workbook on every request; it degrades to the old behaviour
    (content-addressed only), which is what the platform did before this existed.
    """
    h = hashlib.sha1()
    for source in _COMPILER_SOURCES:
        try:
            h.update(source.read_bytes())
        except OSError:
            return "unknown"
    return h.hexdigest()


#: Computed once at import. The source cannot change under a running worker
#: without a reload, and re-hashing 158 KB per cache lookup would be paid on
#: every turn.
COMPILER_TAG = _compiler_tag()


class RecalcUnavailable(RuntimeError):
    """Raised when exact-value recalculation cannot be performed."""


class BrainUnavailable(RuntimeError):
    """Raised when the phpp-graph extraction brain cannot be imported/used."""


# ---------------------------------------------------------------------------
# Exact values (LibreOffice + python-calamine)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def soffice_available() -> bool:
    """True when the brain is importable and LibreOffice is reachable on PATH."""
    # ASK THE THING THAT RUNS IT, rather than re-deriving what it would answer.
    #
    # This block used to re-implement `_soffice_bin` and carried a comment saying
    # it was "the same binary the recalc actually runs … so 'available' and
    # 'runnable' cannot disagree". They disagreed the moment `_soffice_bin` grew a
    # Windows fallback: the recalc found LibreOffice at its standard install path
    # and ran a real workbook, while this function still asked `shutil.which` and
    # reported `libreoffice_missing` on `/health` — a probe telling an operator
    # the platform's core lane was absent while it worked.
    #
    # A duplicated rule is a rule that will diverge. `_recalc` is already imported
    # at the top of this module, so there is nothing to arrange.
    binary = _recalc._soffice_bin() if _recalc is not None else (
        os.environ.get("PLATFORM_PHPP_SOFFICE_BIN") or "soffice")
    found = shutil.which(binary) or (binary if os.path.isabs(binary) and os.access(binary, os.X_OK) else None)
    return _PHPP_AVAILABLE and found is not None


# ── engine health: circuit breaker + canary ───────────────────────────────────
#
# A three-turn production conversation ran against a dead LibreOffice — exit 134
# on every attempt — and the platform spent ~5 expensive calls rediscovering the
# same corpse while /status said "ok" (it checked soffice was on PATH, not that
# it worked). The pieces here close that class:
#
#   * one abort-class failure OPENS the breaker: further recalcs fail in
#     milliseconds with an honest "engine down, transient" message instead of
#     burning 55 s each rediscovering it;
#   * after ENGINE_COOLDOWN_S the next call is allowed through as a probe
#     (half-open); success closes the breaker, failure re-opens it;
#   * recalc_canary() proves the engine WORKS by recalculating a 2-cell workbook
#     and checking the arithmetic, and /status reports the breaker + canary
#     instead of the binary's existence.
#
# Deliberate tradeoff, documented: the breaker is engine-scoped, not file-scoped.
# A workbook that deterministically crashes soffice will open it for every file
# for one cooldown. That costs at most ENGINE_COOLDOWN_S of refusals; the
# alternative — per-file state — would have let the measured storm burn budget
# on every file it touched.

ENGINE_COOLDOWN_S = 120.0
_ABORT_RE = re.compile(r"Abort trap|exit 134|signal 6|exit -6|wrote nothing", re.I)


class _EngineBreaker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.opened_at: float | None = None
        self.last_error: str | None = None
        self.last_ok_at: float | None = None
        self.failures = 0

    def check(self) -> None:
        """Raise fast when the engine is known-down and the cooldown has not run."""
        with self._lock:
            if self.opened_at is None:
                return
            waited = time.monotonic() - self.opened_at
            if waited >= ENGINE_COOLDOWN_S:
                # Half-open: let exactly this call through as the probe. Clearing
                # opened_at here means a concurrent second call also passes — an
                # accepted race costing one duplicate probe, not a wrong answer.
                self.opened_at = None
                return
            left = ENGINE_COOLDOWN_S - waited
            raise RecalcUnavailable(
                "The recalculation engine is temporarily DOWN: LibreOffice "
                f"crashed {waited:.0f}s ago ({(self.last_error or 'unknown')[:160]}). "
                f"Refusing instantly so this turn's budget survives; the engine is "
                f"re-probed automatically in {left:.0f}s. This is transient — the "
                "workbook is fine, nothing was written, and graph tools all still work.")

    def record_failure(self, error: str) -> None:
        with self._lock:
            self.failures += 1
            self.last_error = error
            self.opened_at = time.monotonic()

    def record_success(self) -> None:
        with self._lock:
            self.opened_at = None
            self.last_ok_at = time.monotonic()

    def snapshot(self) -> dict:
        with self._lock:
            open_ = self.opened_at is not None and                 (time.monotonic() - self.opened_at) < ENGINE_COOLDOWN_S
            return {
                "state": "open" if open_ else "closed",
                "consecutive_window_failures": self.failures,
                "last_error": self.last_error,
                "seconds_since_last_ok": (
                    round(time.monotonic() - self.last_ok_at, 1)
                    if self.last_ok_at else None),
            }


_breaker = _EngineBreaker()
_canary_cache: dict = {"ok": None, "at": None, "error": None, "seconds": None}


# ── temp directories: stamped with our PID, and actually reaped ───────────────
#
# This module made exactly one temp directory — the canary's — with a bare
# ``mkdtemp(prefix="recalc_")``, no PID stamp and no cleanup. Measured on this
# Windows dev box (no LibreOffice, so the canary fails at ``recalc_workbook``):
# one ``recalc_canary(force=True)`` left ``recalc_ru_mzpxr/canary.xlsx``, 4,830
# bytes, behind. It is small, but ``GET /status?canary=1`` reaches it from an
# HTTP route (``app/main.py:579``), so the count is driven by callers and not by
# our own workload — and on the box where soffice is MISSING nothing else on the
# path ever reaps, because ``recalc_workbook`` refuses before it can reach
# ``recalc_with_libreoffice``, which is where wave 0 put the reaper call.
#
# The two fixes below are the wave-0 shape from ``phpp-graph/phpp/recalc.py``
# (itself modelled on ``app/rag.py``'s private-copy reaper), reused rather than
# re-implemented. Reused specifically because the PID stamp is only half of the
# contract: the reaper scans ONE root — ``PLATFORM_SWEEP_DIR`` when set, the platform
# temp dir otherwise — so a directory created in a different root is a directory
# it never sees. ``app/phpp_graph_eval.py:3004`` already calls the same two
# helpers from the app layer for the sweep dirs; this is the same call, one
# module over.
#
# What the stamp buys, measured rather than assumed: ``mkdtemp``'s random suffix
# is drawn from ``[a-z0-9_]``, so an UNSTAMPED ``recalc_<suffix>`` parses as a
# PID under ``recalc._owner_pid`` about **1% of the time** — 1,988 of 200,000
# generated names on CPython 3.11.9, e.g. ``recalc_3_v09fps`` reads as pid 3.
# The pid it invents that way is always small, and a small pid is one Windows
# usually does not have, so ``_pid_alive`` says "gone" and the reaper deletes a
# LIVE canary's directory out from under it. Stamping the real pid removes the
# guess. (On Linux small pids are kernel threads and read as alive, so the same
# name is merely un-reapable there — wrong in the other direction.)

#: Deliberately the SAME string as ``recalc._OUTPUT_PREFIX``. That module owns
#: ``_TEMP_PREFIXES`` and this one may not edit it, so a prefix invented here
#: would name a directory nothing collects. One prefix, one reaper.
_TEMP_PREFIX = "recalc_"


def _temp_dir() -> Path:
    """One fresh temp dir for the canary, in the reaped root, stamped with our PID.

    ``configured=None`` lets ``recalc._mkdtemp`` read ``PLATFORM_SWEEP_DIR`` at call
    time. ``app.settings.SWEEP_DIR`` is that same variable frozen at import, and
    this module reads the environment instead for the reason :func:`soffice_available`
    already states one screen up — plus one more: an env read at call time follows
    ``conftest.py``'s per-test isolation, and an import-time constant does not.

    ``getattr`` rather than a direct attribute so a renamed private helper (or an
    absent brain — the canary still builds its workbook before it discovers there
    is nothing to recalculate with) degrades to a PID-stamped directory in the
    platform temp dir. That fallback loses the configured ROOT, which is honest:
    with no ``recalc`` module there is no reaper to agree with either.
    """
    mk = getattr(_recalc, "_mkdtemp", None)
    if mk is not None:
        return Path(mk(_TEMP_PREFIX))
    return Path(tempfile.mkdtemp(prefix=f"{_TEMP_PREFIX}{os.getpid()}_"))


def reap_temp_dirs() -> int:
    """Delete abandoned recalc temp dirs; return how many. **Never raises.**

    A thin, deliberately total wrapper over ``recalc._reap_stale``, which owns
    both rules (owner pid provably gone → reap now, however fresh; otherwise reap
    once older than 6 h) and the prefix list. Total because every caller here is
    a health check: a tidy-up that can fail a ``/status`` request is worse than
    the litter it collects, so a missing brain, a renamed helper and an
    unreadable temp root all come back as 0 and a log line.
    """
    try:
        reap = getattr(_recalc, "_reap_stale", None)
        if reap is None:
            return 0
        return int(reap())
    except Exception as exc:  # noqa: BLE001 — tidying up must never cost a call
        log.warning("phpp_bridge: temp reap failed (%s) — continuing", exc)
        return 0


#: The LibreOffice the published numbers were measured on.
#:
#: `docs/gates/libreoffice-vs-excel.md` -- 99.8546 % agreement, 116 engine
#: disagreements, 33 roots -- describes THIS binary. The image does not pin the
#: Debian package (see `infra/ai-svc.Dockerfile` for why a hard pin trades a
#: silent drift for a hard outage), so the version is recorded here instead and
#: reported by the canary. A reader comparing a fresh run against the committed
#: table can then see whether they are comparing the same engine.
RECALC_BASELINE_VERSION = "25.2.3.2"

#: Below this, Calc's grid stops at 1,024 columns (AMJ).
#:
#: NOT THEORETICAL, AND NOT URGENT EITHER -- measured on the reference workbook,
#: the widest column PHPP actually uses is 976, `Components!AKN10`. That is 48
#: columns of headroom. A PHPP with a few more variant columns crosses it, and an
#: old Calc does not report the loss: the cells beyond the limit are simply not
#: there, so a KPI that reads one comes back absent and looks like a broken
#: model.
_MIN_SOFFICE_VERSION = (7, 4)

#: A column past AMJ. The canary round-trips a value here because a VERSION
#: STRING IS A CLAIM AND A CELL IS A FACT: a build compiled with the old grid, or
#: a wrapper that shells out to something else entirely, still prints whatever
#: version it likes.
_WIDE_COLUMN_CELL = "AMK1"


#: How long to wait for a version string. Fifteen seconds, not the SDK-ish two
#: minutes the first version used: this is a label, and nothing about the
#: recalculation depends on getting it.
_VERSION_TIMEOUT_S = 15


def _version_binary() -> str:
    """The binary to ask for a version — the ``.com`` sibling on Windows.

    MEASURED 2026-09-08 ON THIS DEV BOX, and the first version of this function
    shipped the bug: `soffice.exe --version` **does not exit on Windows**. It
    took the full 120-second timeout and returned nothing, on a code path
    `GET /status?canary=1` reaches from an HTTP route — a two-minute block per
    canary, introduced by a line whose only job is to print a label.

    `soffice.com`, the console variant beside it, answered in **0.1 s** with
    `LibreOffice 26.2.5.2`. Linux has no `.com` and is unaffected.
    """
    binary = _recalc._soffice_bin()
    if os.name == "nt" and binary.lower().endswith(".exe"):
        console = binary[:-4] + ".com"
        if os.path.exists(console):
            return console
    return binary


#: The last SUCCESSFUL version probe, for the life of the process.
_version_cache: "list[tuple[str, tuple[int, ...]] | None]" = [None]


def _soffice_version() -> tuple[str, tuple[int, ...]]:
    """``(raw, parsed)`` for the running LibreOffice, or ``("", ())``.

    CACHED, BUT ONLY WHEN IT WORKED. The binary cannot change under a running
    worker without a restart, and the canary is reached from a health route, so
    paying a subprocess per call buys nothing.

    A FAILURE IS NOT CACHED, and that is the half `lru_cache` got wrong -- it was
    the first implementation and it cached everything. A probe that fails once
    (a busy box, a soffice mid-upgrade, a 15-second timeout) would then report
    "unknown" for the life of the worker, and the canary would go on saying it
    could not identify an engine that was working perfectly well by the next
    request. It also froze the value across tests, which is how this was found:
    five tests in `test_recalc_canary_shape.py` monkeypatch `subprocess.run` and
    the second one got the first one's answer.
    """
    import subprocess

    if _version_cache[0] is not None:
        return _version_cache[0]
    try:
        out = subprocess.run([_version_binary(), "--version"],
                             capture_output=True, text=True,
                             timeout=_VERSION_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - absent or unrunnable is not this function's call
        return "", ()
    raw = ((out.stdout or "") + (out.stderr or "")).strip().splitlines()
    raw = raw[0].strip() if raw else ""
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", raw)
    if not match:
        return raw, ()
    parsed = raw, tuple(int(g) for g in match.groups() if g is not None)
    _version_cache[0] = parsed
    return parsed


def recalc_canary(force: bool = False, max_age_s: float = 600.0) -> dict:
    """Prove the engine WORKS: recalculate a 2-cell workbook and check the maths.

    "soffice is on PATH" said "ok" through the entire outage. The canary builds
    A1=2, A2=A1*3, recalculates it through the exact same path real what-ifs use,
    and requires A2 == 6. Cached for max_age_s because a soffice start costs
    seconds; ``force`` bypasses the cache. Success and failure both feed the
    breaker, so a passing canary also closes it.
    """
    if not force and _canary_cache["at"] is not None             and time.time() - _canary_cache["at"] < max_age_s:
        return dict(_canary_cache)

    import openpyxl as _px

    t0 = time.monotonic()
    ok, err = False, None
    workdir: Path | None = None
    out_dir: Path | None = None
    # A one-slot box rather than a local, so the version reaches the cache update
    # below even when the body raised before reading it.
    _canary_version_raw = [""]
    try:
        # The only reap that runs when the engine is DOWN. `recalc_with_libreoffice`
        # reaps before every run of its own, but `recalc_workbook` refuses above it
        # when soffice is missing — and a soffice-less box is exactly where
        # `/status?canary=1` accumulated directories with nothing collecting them.
        reap_temp_dirs()
        workdir = _temp_dir()
        src = workdir / "canary.xlsx"
        wb = _px.Workbook()
        ws = wb.active
        ws["A1"] = 2
        ws["A2"] = "=A1*3"
        # Past AMJ (1,024). See `_WIDE_COLUMN_CELL`: this is the half of the
        # canary that cannot be satisfied by a version string.
        ws[_WIDE_COLUMN_CELL] = 41
        ws["A3"] = f"={_WIDE_COLUMN_CELL}+1"
        wb.save(src)
        wb.close()
        recalculated = Path(recalc_workbook(src))
        out_dir = recalculated.parent
        values = read_values(recalculated, ["Sheet!A2", "Sheet!A3"])
        got = values.get("Sheet!A2")
        wide = values.get("Sheet!A3")
        version_raw, version = _soffice_version()
        _canary_version_raw[0] = version_raw
        ok = got == 6
        if not ok:
            err = f"canary arithmetic wrong: A2={got!r}, expected 6"
        elif wide != 42:
            # The grid, not the maths. An old Calc drops everything past column
            # 1,024 SILENTLY, so a workbook that uses one comes back with the
            # cell absent and reads as a broken model rather than a truncated
            # file. PHPP is 48 columns away from that today.
            ok = False
            err = (f"canary grid too narrow: {_WIDE_COLUMN_CELL} did not survive "
                   f"the round trip (A3={wide!r}, expected 42). LibreOffice "
                   f"{version_raw or 'unknown'} appears to cap at 1,024 columns; "
                   f"{_MIN_SOFFICE_VERSION[0]}.{_MIN_SOFFICE_VERSION[1]} or newer "
                   f"is required.")
        elif version and version[:2] < _MIN_SOFFICE_VERSION:
            ok = False
            err = (f"LibreOffice {version_raw} is older than "
                   f"{_MIN_SOFFICE_VERSION[0]}.{_MIN_SOFFICE_VERSION[1]}")
        if not ok:
            _breaker.record_failure(err)
    except Exception as exc:  # noqa: BLE001 — the canary reports, never raises
        err = str(exc)[:300]
    finally:
        # Both halves, on every path including the raise, and only after the
        # values have been read. `ignore_errors` because a canary that cannot
        # tidy up must still report what it learned about the engine.
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)
        # The recalculated copy lands in a directory `recalc_with_libreoffice`
        # created for it and does not delete (it deletes only the LibreOffice
        # profile). Removing it here is what makes a canary leave NOTHING behind
        # instead of one directory per call until the 6 h age rule collects it.
        # The two guards mean an unexpected output location — anything not a
        # temp dir of ours, or the workdir already removed above — is left alone
        # rather than deleted by mistake.
        if (out_dir is not None and out_dir != workdir
                and out_dir.name.startswith(_TEMP_PREFIX)):
            shutil.rmtree(out_dir, ignore_errors=True)
    _canary_cache.update({"ok": ok, "at": time.time(), "error": err,
                          "seconds": round(time.monotonic() - t0, 1),
                          # Reported whether or not it is the baseline: a reader
                          # comparing a run against `docs/gates/` needs to know
                          # which engine produced it, and "same as the docs" is
                          # not something the platform may assume about itself.
                          "soffice_version": _canary_version_raw[0],
                          "baseline_version": RECALC_BASELINE_VERSION})
    return dict(_canary_cache)


def engine_health() -> dict:
    """Breaker state + last canary, for /status. Never runs soffice itself."""
    return {
        "soffice_on_path": soffice_available(),
        "breaker": _breaker.snapshot(),
        "canary": dict(_canary_cache),
    }


def recalc_workbook(path: str | Path) -> Path:
    """Recalculate ``path`` with LibreOffice headless; return the recalc'd ``.xlsx``.

    Raises :class:`RecalcUnavailable` when LibreOffice is missing or the recalc fails.
    """
    if not soffice_available():
        raise RecalcUnavailable("LibreOffice (soffice) not found on PATH")
    _breaker.check()
    last: Exception | None = None
    for attempt in (1, 2):
        try:
            out = _recalc.recalc_with_libreoffice(Path(path))
            _breaker.record_success()
            return out
        except RecalcUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            # Abort-class crashes (SIGABRT / exit 134 / no output) are often
            # transient — each run already gets a fresh profile, so ONE immediate
            # retry converts a hiccup into a 15s delay instead of a failed turn.
            # A second failure is treated as the engine being down.
            if attempt == 1 and _ABORT_RE.search(str(exc)):
                log.warning("soffice abort-class failure, retrying once: %s",
                            str(exc)[:200])
                continue
            break
    _breaker.record_failure(str(last)[:300])
    raise RecalcUnavailable(f"LibreOffice recalc failed: {last}") from last


def read_values(recalc_path: str | Path, coords: list[str] | None = None) -> dict[str, Any]:
    """Read exact cell values from a workbook via python-calamine.

    ``coords`` is an optional list of ``"Sheet!A1"`` ids; ``None`` reads every
    non-empty cell. Returns ``{coord: value}``.
    """
    if not _PHPP_AVAILABLE:
        return {}
    return _recalc.read_values(Path(recalc_path), coords)


def read_recalculated(path: str | Path, coords: dict[str, str],
                      scan_sheets: tuple[str, ...],
                      cells: "tuple[str, ...] | list[str] | None" = None,
                      ) -> tuple[dict[str, float], frozenset[str], dict[str, Any], str]:
    """One recalculation, one full read: KPIs, the numeric scan, and raw cells.

    Returns ``(outputs, numeric, cell_values, recalc_path)``:

    * ``outputs`` — ``{key: float}`` for ``coords``, NUMERIC only, because that is
      the KPI contract (``_breakage`` reads "absent" as "broke").
    * ``numeric`` — every numeric cell on ``scan_sheets``. The scan is what makes a
      broken model diagnosable: LibreOffice writes no readable ``#DIV/0!`` — a cell
      whose formula errors simply comes back non-numeric (measured on the reference
      workbook: 0 error strings across 372,757 cells, the three broken KPIs just
      absent). So "which cells broke" is the difference between the baseline's
      numeric set and the variant's, per sheet, and nothing else can tell you.
    * ``cell_values`` — ``{coord: value}`` for ``cells``, RAW and uncoerced: a
      limit that reads ``"-"`` under the EnerPHit component method must arrive as
      the string ``"-"``, and ``Verification!AA18`` as a bool. A coordinate absent
      from the map was not readable after the recalculation (empty, or a formula
      that errored) — the caller reports the absence, never a substitute.
    * ``recalc_path`` — the recalculated workbook itself, so a caller that later
      wants one more cell out of THIS recalculation reads the file instead of
      paying a second soffice run (test-7 unit B2a: the baseline's ``extra_coords``
      "before" values come from the very recalculation the gate read the KPIs from).

    ``coords`` does not have to be KPIs. The read is a full-sheet read that is then
    filtered by coordinate, so any extra cell costs a dictionary lookup and not a
    second soffice run — which is how ``phpp_graph_eval`` reads the element
    U-values (``element_u::`` keys) alongside the KPIs.
    """
    if not coords and not cells:
        return {}, frozenset(), {}, ""
    normalized = {key: coord.replace("$", "") for key, coord in (coords or {}).items()}
    wanted = [c.replace("$", "") for c in (cells or ())]
    recalc_path = recalc_workbook(path)
    values = read_values(recalc_path, None)
    outputs = {
        key: values[coord]
        for key, coord in normalized.items()
        if coord in values and isinstance(values[coord], (int, float))
        and not isinstance(values[coord], bool)
    }
    numeric = frozenset(
        coord for coord, v in values.items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
        and coord.split("!", 1)[0] in scan_sheets
    )
    cell_values = {coord: values[coord] for coord in wanted if coord in values}
    return outputs, numeric, cell_values, str(recalc_path)


def read_exact_outputs(path: str | Path, coords: dict[str, str]) -> dict[str, float]:
    """Recalculate ``path`` and read exact values for ``{key: "Sheet!A1"}``.

    Returns ``{key: float}`` for every coordinate that resolves to a numeric value.
    Raises :class:`RecalcUnavailable` if recalc cannot run.
    """
    if not coords:
        # Empty coord map → nothing to read. Guard here too: an empty list would make
        # python-calamine's read_values treat it as "read every cell".
        return {}
    normalized = {key: coord.replace("$", "") for key, coord in coords.items()}
    recalc_path = recalc_workbook(path)
    values = read_values(recalc_path, list(normalized.values()))
    return {
        key: values[coord]
        for key, coord in normalized.items()
        if coord in values and isinstance(values[coord], (int, float))
    }


# ---------------------------------------------------------------------------
# Graph + knowledge compilation
# ---------------------------------------------------------------------------


def _require_brain():
    if not _PHPP_AVAILABLE:
        raise BrainUnavailable("phpp-graph extraction brain not importable")


def compile_graph(path: str | Path) -> Any:
    """Compile a PHPP workbook into a ``GraphModel`` (formula dependency DAG).

    Cached cell values are populated (``data_only_path=path``); exact
    LibreOffice-recalculated values are a separate opt-in via :func:`recalc_workbook`.
    """
    _require_brain()
    return _graph_engine.compile_workbook(Path(path), data_only_path=Path(path))


def save_graph(graph: Any, path: str | Path) -> None:
    """Persist a compiled ``GraphModel`` to disk (gzip JSON, atomic write)."""
    _require_brain()
    graph.save(Path(path))


def load_graph(path: str | Path) -> Any:
    """Load a previously persisted ``GraphModel`` from disk."""
    _require_brain()
    return _graph_engine.GraphModel.load(Path(path))


def build_knowledge(model: Any, path: str | Path) -> Any:
    """Build the ``KnowledgeModel`` (named ranges, validations, labels) for a workbook."""
    _require_brain()
    import openpyxl

    wb = openpyxl.load_workbook(Path(path), data_only=False, read_only=False)
    # A second pass on the cached values, because PHPP's own row labels are usually
    # formulas mirroring another sheet — "Windows" reaches the Heating sheet as
    # ``=IF('Annual heating'!C19<>"",...)``. Without the values the label layer sees
    # formula strings and the workbook loses the words a person would use for it.
    vwb = openpyxl.load_workbook(Path(path), data_only=True, read_only=False)
    try:
        return _extract.build_knowledge(model, wb, vwb)
    finally:
        wb.close()
        vwb.close()


# ---------------------------------------------------------------------------
# Graph analysis (thin passthrough to phpp.analysis)
# ---------------------------------------------------------------------------


def kpi_targets() -> list[str]:
    """The KPI target coordinates (Verification!… Output_* cells)."""
    _require_brain()
    return _analysis.kpi_targets()


def kpi_names() -> dict[str, str]:
    """Coordinate → KPI key map for the binding targets (``"Verification!I36" → "specific_heating_demand"``)."""
    _require_brain()
    from phpp.config import KPI_MAP
    return {cfg["coordinate"]: key for key, cfg in KPI_MAP.items() if cfg.get("coordinate")}


def kpi_criteria() -> dict[str, dict]:
    """KPI key → its BODYE acceptance criterion (label, unit, limit, comparison).

    The limits are the certification thresholds, not file data. They live here so
    the copilot's verdict and the UI's KPI table cannot drift apart.
    """
    _require_brain()
    from phpp.config import KPI_MAP
    return {key: dict(cfg) for key, cfg in KPI_MAP.items()}


def trace(graph: Any, coord: str, direction: str = "both") -> dict:
    """Upstream/downstream dependency info for one cell."""
    _require_brain()
    return _analysis.trace(graph, coord, direction)


def reverse_cone(graph: Any, seeds: list[str]) -> set[str]:
    """Transitive predecessors (what feeds the seed cells)."""
    _require_brain()
    return _analysis.reverse_cone(graph, seeds)


def forward_cone(graph: Any, seeds: list[str]) -> set[str]:
    """Transitive successors (what the seed cells feed)."""
    _require_brain()
    return _analysis.forward_cone(graph, seeds)


# ---------------------------------------------------------------------------
# Membership-aware forward reachability
# ---------------------------------------------------------------------------
#
# The compiler collapses any formula reference wider than 40 cells into a single
# "Sheet!A1:Z99" range node, which leaves the individual member cells with no
# edges of their own — 190,282 of the Margerita workbook's 589,670 nodes are
# fully isolated, among them every cell a user would actually edit.  The
# functions below walk the forward cone with those memberships restored *during
# traversal*, so no edge is added to the compiled DAG.
#
# A result that used a membership hop is a weaker claim than a formula edge (for
# ``SUM(R)`` every member moves the result; for ``INDEX(R, k)`` only the selected
# one does), so it is reported as ``precision: "table"`` with ``reached_via``
# naming the ordered chain of ranges it routed through, and — when that chain
# runs through the Variants sweep — ``resolved_under`` recording the variant
# selectors it was resolved under.  See ``phpp/analysis.py`` for the routing rule
# and for why 2-D lookup tables are deliberately NOT hopped through.

MEMBERSHIP_MAX_HOPS = 3

#: Member cells the REVERSE walk may open in total. The forward default of 4,000
#: is far too small going backwards: the heating KPI's cone holds 191 collapsed
#: ranges, and the envelope route needs several of them opened before the
#: value-verified join to the Areas sheet is even reachable. At 4,000 only n50 is
#: found; at 200,000 all nine writable levers are, in 0.3 s, without truncating.
MEMBERSHIP_REVERSE_MAX_MEMBERS = 200_000


def membership_ranges(graph: Any, coord: str) -> list[str]:
    """The collapsed range nodes ``coord`` belongs to (1-D aligned ranges only).

    Works for a coordinate that is not itself a graph node — an empty cell inside
    a collapsed range is still a member of it, and is still a cell a user types into.
    """
    _require_brain()
    return _analysis.membership_ranges(graph, coord)


def variant_selection(graph: Any) -> dict:
    """``{"Variants!E8": value, "Variants!E9": value}`` — the active variant."""
    _require_brain()
    return _analysis.variant_selection(graph)


def membership_forward_cone(graph: Any, seeds: list[str], *,
                            max_hops: int = MEMBERSHIP_MAX_HOPS) -> dict:
    """Forward cone that may route through collapsed range nodes.

    Returns ``{cone, exact, reached_via, hops, ranges_used, variant_dependent,
    resolved_under, max_hops, truncated}`` — see ``phpp.analysis``.  The pure
    formula cone is computed first, so a node reachable by real edges is never
    downgraded to ``table`` precision.
    """
    _require_brain()
    return _analysis.forward_cone_membership(graph, list(seeds), max_hops=max_hops)


def membership_reverse_cone(graph: Any, seeds: list[str], *,
                           max_hops: int = MEMBERSHIP_MAX_HOPS,
                           max_ranges: int = MEMBERSHIP_REVERSE_MAX_MEMBERS) -> dict:
    """What can move these KPIs, routing back through collapsed ranges and joins.

    The mirror of :func:`membership_forward_cone`. Needed because collapsed range
    nodes have **zero predecessors** — they are pure sources — so a plain reverse
    walk stops at every table boundary, and that is where the envelope inputs
    live: ``has_path("U-values!R55", "Verification!I36")`` is ``False`` on the
    reference workbook.

    Ranges larger than ``MEMBERSHIP_MAX_MEMBERS_PER_RANGE`` are reported in
    ``ranges_not_expanded`` rather than opened. That is not a shortcut: opening
    everything returned 489,013 of the graph's 589,670 nodes, which tells an agent
    that almost everything affects heating demand. The big ones are reference
    catalogues (``Components!MJ13:OL512`` is 27,500 cells of certified components),
    and they stay addressable through :func:`reachable_kpis`.
    """
    _require_brain()
    return _analysis.reverse_cone_membership(
        graph, list(seeds), max_hops=max_hops, max_ranges=max_ranges)


def reachable_kpis(graph: Any, seeds: list[str], *,
                   targets: list[str] | None = None,
                   max_hops: int = MEMBERSHIP_MAX_HOPS) -> dict:
    """Which KPIs the seed cells reach, and how exactly the claim is known.

    The membership-aware answer to "what does changing this input affect".  Each
    row carries the ``CELL_FIELDS`` provenance triple:

      ``precision``      ``"exact"`` when every step is a formula edge,
                         ``"table"`` when the route needed a membership hop.
      ``reached_via``    the ordered range nodes the route hopped through
                         (``[]`` for an exact result).
      ``resolved_under`` the variant selectors the hop was resolved under, when
                         the chain runs through the Variants sweep.

    ``targets`` defaults to every KPI coordinate in ``KPI_MAP``.
    """
    _require_brain()
    result = membership_forward_cone(graph, seeds, max_hops=max_hops)
    cone = result["cone"]
    names = kpi_names() or {}
    criteria = kpi_criteria() or {}
    coords = list(targets) if targets else list(names)

    resolved_under = result.get("resolved_under") or {}
    joined_set = result.get("joined") or set()
    join_under = result.get("join_under") or {}
    nodes = getattr(graph, "nodes", {}) or {}
    rows: list[dict] = []
    for coord in coords:
        if coord not in cone:
            continue
        chain = result["reached_via"].get(coord, ())
        is_joined = coord in joined_set
        key = names.get(coord)
        cfg = criteria.get(key, {}) if key else {}
        node = nodes.get(coord) or {}

        # A route through a value-verified string lookup is `joined`; one through
        # only a range-membership hop is `table`; a pure formula edge is `exact`.
        if is_joined:
            precision = "joined"
        elif chain:
            precision = "table"
        else:
            precision = "exact"

        row_resolved: dict = {}
        if is_joined:
            for marker in chain:
                if "→" not in marker:
                    continue
                _, consumer = str(marker).split("→", 1)
                ju = join_under.get(consumer) or {}
                if ju.get("designation") is not None:
                    row_resolved["designation"] = ju["designation"]
                row_resolved.update(ju.get("selectors") or {})
        # Selection-dependence is judged per row, on that row's OWN chain: an
        # exact formula edge holds regardless of the active variant, and so
        # does a hop that never touched the Variants sweep.
        if resolved_under and any(str(r).startswith("Variants!") for r in chain):
            row_resolved.update(resolved_under)

        rows.append({
            "coordinate": coord,
            "sheet": node.get("sheet") or coord.split("!", 1)[0],
            "kpi": key,
            "label": cfg.get("label"),
            "unit": cfg.get("unit"),
            "limit": cfg.get("limit"),
            "value": node.get("value"),
            "precision": precision,
            "reached_via": list(chain),
            "joined_via": [m for m in chain if "→" in m],
            "hops": result["hops"].get(coord, 0),
            "resolved_under": row_resolved,
        })
    rows.sort(key=lambda r: (r["hops"], r["coordinate"]))

    return {
        "seeds": list(seeds),
        "kpis": rows,
        "kpi_count": len(rows),
        "cone_size": len(cone),
        "exact_size": len(result["exact"]),
        "joined_size": len(joined_set),
        "table_size": len(cone) - len(result["exact"]),
        "ranges_used": result["ranges_used"],
        "variant_dependent": result["variant_dependent"],
        "resolved_under": resolved_under,
        "max_hops": result["max_hops"],
        "truncated": result["truncated"],
    }


def minimum_inputs(graph: Any, targets: list[str] | None = None) -> list[dict]:
    """Empty leaf-input cells in the reverse cone of the KPI targets (ranked)."""
    _require_brain()
    return _analysis.minimum_required_inputs(graph, targets)


def neighbourhood(graph: Any, coord: str, depth: int = 1) -> dict:
    """A cell plus its immediate dependency neighbours (a small sub-graph)."""
    _require_brain()
    return _analysis.neighbourhood(graph, coord, depth)


def sheet_meta(graph: Any) -> dict:
    """Sheet-level condensation of the cell DAG (sheet → sheets it feeds)."""
    _require_brain()
    return _analysis.sheet_meta_graph(graph)


# ---------------------------------------------------------------------------
# Integrity / error detection
# ---------------------------------------------------------------------------


def _walk_cycle(g: Any, cluster: set) -> list:
    """An ordered cycle inside one strongly connected component.

    WITHOUT `subgraph`, and that is not a preference. `CompactGraph` REFUSES
    NetworkX's rebuilding generics — `subgraph`, `reverse`, `to_undirected` —
    with an explicit `NotImplementedError` explaining why: it answers from its
    own CSR arrays, and those view-makers construct a bare graph of the class
    whose arrays are empty, so `g.reverse(copy=False)` returned a graph
    reporting zero nodes and raised nothing. Its advice is to `copy()` into a
    real `nx.DiGraph` first, which for a 589,838-node workbook, once per
    cluster, is not an option.

    So the walk is done here. Follow successors that stay inside the component
    until a node repeats; every node in an SCC is on a cycle, so this always
    terminates within `len(cluster)` steps. Returns the ordered ring, or the
    sorted members if the walk cannot close — a set is still true, just less
    useful, and a reader is better served by an unordered list of the cells
    involved than by nothing.
    """
    start = min(cluster)
    seen: dict = {}
    node = start
    for _ in range(len(cluster) + 1):
        if node in seen:
            # Everything from the first sighting onward IS the ring.
            ring = list(seen)[seen[node]:]
            return ring or sorted(cluster)
        seen[node] = len(seen)
        nxt = next((s for s in g.successors(node) if s in cluster), None)
        if nxt is None:  # pragma: no cover - an SCC member always has one
            break
        node = nxt
    return sorted(cluster)


#: Cycle census per compiled graph. Keyed on the graph OBJECT, not on a file id
#: or a content hash, so an entry cannot outlive the graph it describes and there
#: is nothing to evict by hand: when `phpp_brain` drops a session the entry goes
#: with it. Keying on user-supplied input would be an unbounded dict.
_CYCLES_CACHE: "weakref.WeakKeyDictionary[Any, list[dict]]" = weakref.WeakKeyDictionary()


def _cycles_copy(entries: list[dict]) -> list[dict]:
    """A caller-owned copy, so a consumer cannot mutate the cached census.

    `error_scanner` iterates these and `toolkit` renders them; handing out the
    stored list would make the second reader's answer depend on what the first
    one did to it.
    """
    out: list[dict] = []
    for entry in entries:
        copy = dict(entry)
        cells = copy.get("cells")
        if isinstance(cells, list):
            copy["cells"] = list(cells)
        out.append(copy)
    return out


def _cycles_cached(graph: Any) -> list[dict] | None:
    """The stored census for ``graph``, or None if there is not one."""
    try:
        hit = _CYCLES_CACHE.get(graph)
    except TypeError:  # not weak-referenceable (None, a stub, a test double)
        return None
    return None if hit is None else _cycles_copy(hit)


def _cycles_store(graph: Any, found: list[dict]) -> list[dict]:
    """Remember ``found`` for ``graph`` and return a caller-owned copy."""
    try:
        _CYCLES_CACHE[graph] = found
    except TypeError:  # not weak-referenceable — correct, just uncached
        pass
    return _cycles_copy(found)


def detect_cycles(graph: Any) -> list[dict]:
    """Find circular-reference cycles in the formula DAG — ONE ENTRY PER CYCLE.

    Returns ``[]`` when the graph is acyclic; otherwise one
    ``{"cells": [coord, ...], "length": n}`` per INDEPENDENT cycle, ordered
    largest first.

    THIS USED TO RETURN AT MOST ONE, AND ITS DOCSTRING SAID OTHERWISE. The body
    made a single ``nx.find_cycle`` call and wrapped the result in a
    one-element list, while the docstring promised "a list of example cycles
    ... capped at a handful" — a function that was never written. Every consumer
    counting it therefore counted to one.

    That is not a cosmetic defect, because the count is PUBLISHED as a fact
    about somebody's workbook. Measured on the reference file (589,838 cells,
    1,415,930 edges): **19 independent circular-reference clusters** — in
    ``HP``, ``District heating``, ``SolarDHW`` and others — reported to the
    reader as the digit ``1``, in a tile whose whole purpose is to say how
    broken the file is. `toolkit` publishes ``len()`` of this list as
    ``integrity.cycles``; `error_scanner` emits one E02 finding per entry;
    ``read_file``'s render prints it into the MODEL's context, where a false
    number becomes prose. A platform whose first rule is that numbers come from
    tools was inventing one about itself.

    The census is the strongly connected components of size > 1, plus
    self-loops. Both are exactly "a set of cells that can reach each other",
    which is what a circular reference is. Ordering by size puts the worst
    first, so a consumer that shows only a few shows the ones that matter.

    IT IS CACHED BECAUSE IT RUNS ON EVERY TURN. ``read_file`` is the prompted
    first tool for any workbook question, and it calls
    ``phpp_brain.query(session, "integrity")``, which calls this. Measured on the
    reference workbook (589,838 nodes, 1,415,930 edges, Python 3.11, wall clock,
    best of three):

        nx.is_directed_acyclic_graph alone    1.25 s     11 MB alloc peak
        the old first-cycle probe             1.63 s     11 MB alloc peak
        this census, uncached                 5.51 s    238 MB alloc peak
        this census, cached                 100 calls in 0.6 ms

    So correcting the count from 1 to 19 cost 3.9 s and 227 MB at the front of
    every question, on a box that runs ONE uvicorn worker and whose service has
    been OOM-killed before. (Take the timings as wall clock and nothing more: an
    earlier run of the same script reported 16.9 s and 34.6 s because
    ``tracemalloc`` was sampling, which inflates allocation-heavy code several
    fold. The allocation peaks come from that run and are unaffected by it.)

    Caching is legitimate rather than a patch over the cost: the graph is
    immutable for the life of a session, so the census is a pure function of the
    object. In steady state this is now CHEAPER than what it replaced — the old
    probe paid 1.63 s on every turn, where this pays 5.51 s once per session and
    then nothing.

    What it does not fix is that first call, of which 1.25 s is an
    ``is_directed_acyclic_graph`` pre-check that the SCC pass already subsumes:
    an acyclic graph simply yields no component of size > 1, so the guard buys
    nothing but a second traversal. Removing it is a real further saving and a
    separate change, written down here rather than done quietly inside a caching
    fix.

    The RETURN SHAPE is deliberately unchanged — ``list[dict]`` with ``cells``
    and ``length`` — because four things depend on it: ``_AUDIT_FILE_SCHEMA``
    declares an array of exactly these objects with ``additionalProperties:
    False``; ``_READ_FILE_SCHEMA`` declares ``integrity`` with ``required``
    exactly ``[cycles, crashed, unresolved]`` and no room for a sibling;
    ``error_scanner`` iterates it; and ``test_compact_graph`` asserts on
    ``found[0]["length"]``. Only the number of entries changes.
    """
    _require_brain()
    cached = _cycles_cached(graph)
    if cached is not None:
        return cached
    g = graph.graph
    try:
        if nx.is_directed_acyclic_graph(g):
            return _cycles_store(graph, [])
        found: list[dict] = []
        # A self-loop is a cell that refers to itself. It is its own cycle and
        # `strongly_connected_components` reports it as a singleton, which the
        # size filter below would otherwise drop.
        for u, _v in nx.selfloop_edges(g):
            found.append({"cells": [u], "length": 1})
        clusters = [c for c in nx.strongly_connected_components(g) if len(c) > 1]
        for cluster in sorted(clusters, key=len, reverse=True):
            found.append({"cells": _walk_cycle(g, cluster), "length": len(cluster)})
        return _cycles_store(graph, found)
    except nx.NetworkXNoCycle:  # pragma: no cover - already checked above
        return []
    except Exception:  # noqa: BLE001 - never let cycle detection break a query
        return [{"cells": [], "note": "cycle detected but could not be resolved"}]


def validate_completeness(graph: Any, path: str | Path) -> dict:
    """Per-sheet completeness (crashed + unresolved references). Heavy: re-parses formulas."""
    _require_brain()
    return _validate.validate_completeness(graph, Path(path))
