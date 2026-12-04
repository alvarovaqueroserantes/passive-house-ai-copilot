"""Exact-value evaluation: LibreOffice headless recalculation + calamine read-back.

The workbook's cached values are the results Excel last wrote; LibreOffice Calc
recalculates them *outside Excel* (near-complete function parity, no VBA needed
— the PHPP workbook has none). This module:

  recalc_with_libreoffice()  -> run soffice --headless --convert-to (recalculates)
  read_values()              -> read exact values via python-calamine (openpyxl
                                rejects LibreOffice's chart XML)
  verify()                   -> the ~200-cell diff gate: cached vs recalculated

Empirically verified on this machine: a bare `--convert-to xlsx` recalculates
(changing n50 0.6 -> 0.4 correctly moved infiltration 0.042 -> 0.028 and
heating demand 80.99 -> 80.08).

NOTE (2026-08-27): this line used to point at a document named
RESEARCH-01-formula-evaluation.md under docs/. It has never existed in this
repository on any branch - it came across with the phpp-graph sub-project. The
measurement quoted immediately above IS the finding it pointed at, so nothing is
lost by removing the pointer.
"""
from __future__ import annotations

import logging
import re
import os as _os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .formula_parse import idx_to_col

log = logging.getLogger(__name__)


# LibreOffice defaults to "never recalculate" when loading an OOXML file: it trusts
# Excel's cached values and writes them straight back out. That silently turns this
# function into a cache reader — and for any workbook whose cache has been stripped
# (anything openpyxl has re-saved) every formula cell converts to 0. Both recalc
# modes are forced to 0 ("always recalculate") through the throwaway profile.
#   0 = always · 1 = never · 2 = prompt
#
# THE OTHER FOUR KEYS ARE NOT COSMETIC (W4.4, measured 2026-09-08).
#
# `UseThreadedCalculationForFormulaGroups` is off for a MEASURED reason, and it
# is the only one of these keys that changed an answer. With LibreOffice's
# default, sixteen cells of `Areas!AU:AX35:38` come back EMPTY from
# `=IF(Z35<>0,AC35*Z35,"")` while `Z35` is 9.81; turning threading off returns
# all sixteen and introduces nothing. Engine disagreements on the reference
# workbook: 132 -> 116.
#
# THE FOUR CRITERIA KEYS FIXED NOTHING, and that is written here rather than
# left implied. They were added in the same commit as the threading key, and
# attributing the improvement to the group would have been the plausible story
# instead of the measured one; run under `PLATFORM_PHPP_CALC_PROFILE=criteria` they
# leave the residual at 572 cells, byte-identical to `minimal`.
#
# They stay because they pin an answer that is currently right by luck.
# LibreOffice ships different defaults from Excel for the settings that decide
# what a criteria string MEANS: `SUMIF(range,"Wall*",sum)` matches nothing when
# wildcards are off and matches by regular expression when `RegularExpressions`
# is on instead, and `MatchWholeCell` decides whether `"Wall"` matches
# `"Wall type A"`. PHPP's Areas and Components sheets are built on those calls,
# so the day a base image changes a default is the day a customer's KPI changes
# with it. The measurement is `docs/gates/libreoffice-vs-excel.md`.
_RECALC_MODE_SETTINGS = {
    "/org.openoffice.Office.Calc/Formula/Load": {
        "OOXMLRecalcMode": ("int", "0"),
        "ODFRecalcMode": ("int", "0"),
    },
}

_CRITERIA_SETTINGS = {
    "/org.openoffice.Office.Calc/Calculate/Other": {
        # Excel's criteria grammar: wildcards, not regular expressions.
        "Wildcards": ("boolean", "true"),
        "RegularExpressions": ("boolean", "false"),
        # `"Wall"` must not match `"Wall type A"`.
        "MatchWholeCell": ("boolean", "true"),
        # Excel's text comparison is case-insensitive.
        "CaseSensitive": ("boolean", "false"),
    },
}

_THREADING_SETTINGS = {
    "/org.openoffice.Office.Calc/Formula/Calculation": {
        "UseThreadedCalculationForFormulaGroups": ("boolean", "false"),
    },
}

#: The profile production uses. Named so a test can assert its contents without
#: re-deriving them, and so the A/B below has something to differ from.
_CALC_SETTINGS = {**_RECALC_MODE_SETTINGS, **_CRITERIA_SETTINGS,
                  **_THREADING_SETTINGS}


def _xcu(settings: dict) -> str:
    """Render `settings` as a LibreOffice `registrymodifications.xcu`."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
             'xmlns:xs="http://www.w3.org/2001/XMLSchema">']
    for path, props in settings.items():
        for name, (kind, value) in props.items():
            lines.append(
                f'<item oor:path="{path}"><prop oor:name="{name}" '
                f'oor:op="fuse" oor:type="xs:{kind}"><value>{value}</value>'
                f'</prop></item>')
    lines.append("</oor:items>")
    return "\n".join(lines)


#: MEASUREMENT ONLY. Four keys landed in one commit, and attributing what they
#: fixed to whichever one seemed likeliest is how a plausible story replaces a
#: measured one. This selector exists so each group can be turned off on its own
#: and the residual re-counted. Production never sets it; a deployment that does
#: is choosing a different arithmetic from the one that was measured.
_PROFILE_ENV = "PLATFORM_PHPP_CALC_PROFILE"
_PROFILES = {
    "full": _CALC_SETTINGS,
    "minimal": _RECALC_MODE_SETTINGS,
    "criteria": {**_RECALC_MODE_SETTINGS, **_CRITERIA_SETTINGS},
    "threading": {**_RECALC_MODE_SETTINGS, **_THREADING_SETTINGS},
}


def _force_recalc_xcu() -> str:
    """The profile contents for this run: ``full`` unless a measurement asked."""
    choice = _os.environ.get(_PROFILE_ENV, "").strip().lower()
    return _xcu(_PROFILES.get(choice) or _CALC_SETTINGS)


#: Kept as a name because tests and readers reach for it; it is the DEFAULT
#: profile, with every key the platform relies on.
_FORCE_RECALC_XCU = _xcu(_CALC_SETTINGS)


#: Temp artifacts older than this are presumed abandoned and reaped. Every recalc
#: creates a throwaway profile AND an output dir; nothing ever deleted them, and
#: the leak was measured at 615 profiles + 615 output dirs = 12 GB of TMPDIR
#: after one long session. soffice itself works in temp during conversion, and a
#: starved temp volume is the leading suspect for the exit-134 abort storm that
#: killed every recalc in a three-turn production conversation.
_REAP_AGE_S = 6 * 3600

#: The temp-directory prefixes this module reaps. Every name created from here on
#: carries the CREATING process's PID (``recalc_2481_ab3xyz``), which is what lets
#: the reaper tell "abandoned by a killed run" from "being written into right
#: now". Names already on disk from before carry none and are judged by age alone.
#:
#: ``phpp_sweep_`` is created one layer up, by
#: ``app/phpp_graph_eval.py::evaluate_designs`` — one ~10 MB workbook copy per
#: variant, plus a ``_SLOT``/``_RESCUE`` copy per diagnosis, and NOTHING has ever
#: deleted them. It is listed here rather than given its own sweep because it
#: lands in the same root and leaks the same way; a second reaper would be a
#: second thing to keep correct, and the one that rots is always the second.
_PROFILE_PREFIX = "lo_profile_"
_OUTPUT_PREFIX = "recalc_"
_SWEEP_PREFIX = "phpp_sweep_"
#: A component swap copies the workbook the same way a sweep does, from
#: ``app/component_select.py``. It was NOT in this tuple until 2026-08-28, and the
#: consequence was on disk when that was found: two ``phpp_component_*`` directories
#: holding 8.8 MB workbooks, dated two days apart, that nothing collected at any age
#: because no prefix here matched them. A reaper is only as complete as this tuple.
_COMPONENT_PREFIX = "phpp_component_"
#: The pre-bootstrapped profile `_build_profile_template` keeps for the life of a
#: process (X7.2). It is in this tuple for the reason the paragraph above gives:
#: a prefix missing from here is a directory NOTHING collects at any age, and
#: this one is ~30 MB. The reaper's own rules make that safe — a live PID keeps
#: it for 6 h, and a template that IS reaped costs one 5 s rebuild the next time
#: `_build_profile_template` looks for it and finds `user/` gone.
_TEMPLATE_PREFIX = "lo_template_"
_TEMP_PREFIXES = (_PROFILE_PREFIX, _OUTPUT_PREFIX, _SWEEP_PREFIX, _COMPONENT_PREFIX,
                  _TEMPLATE_PREFIX)

#: Read directly rather than through ``app.settings.SWEEP_DIR`` — this package is
#: vendored and used standalone, so it cannot import ``app``. Same "one name, two
#: readers" arrangement ``_soffice_bin`` already uses for PLATFORM_PHPP_SOFFICE_BIN.
#: The app layer passes ``settings.SWEEP_DIR`` explicitly (``configured=``); this
#: env read is the fallback for every caller that cannot.
_SWEEP_DIR_ENV = "PLATFORM_SWEEP_DIR"


def _soffice_bin() -> str:
    """The LibreOffice binary to run.

    ``PLATFORM_PHPP_SOFFICE_BIN`` was declared in ``app/settings.py`` and read by
    nothing (2026-08-23 audit), so a container whose LibreOffice is not on PATH
    had no way to say where it is. This package cannot import ``app.settings``
    (it is vendored and used standalone), so it reads the same env var directly —
    one name, two readers, and the default is unchanged.
    """
    configured = _os.environ.get("PLATFORM_PHPP_SOFFICE_BIN")
    if configured:
        return configured
    if shutil.which("soffice"):
        return "soffice"
    # WINDOWS DOES NOT PUT LIBREOFFICE ON PATH, and the whole exact-recalculation
    # lane is invisible without it. Measured on this machine: LibreOffice 26.2.5.2
    # installed at the standard location, `shutil.which("soffice")` -> None, and
    # `subprocess.run` therefore raised FileNotFoundError before any workbook was
    # touched. The platform's core differentiator was not merely failing, it was
    # unreachable, and the availability check reported it as ABSENT rather than as
    # installed-but-unfindable — which sends a reader looking for the wrong thing.
    #
    # Only ever a FALLBACK. `PLATFORM_PHPP_SOFFICE_BIN` still wins, and a `soffice` on
    # PATH still wins over this, so nothing changes on Linux or macOS.
    for candidate in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                      r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if _os.path.exists(candidate):
            return candidate
    return "soffice"


def _configured_root(configured: str | None = None) -> Path | None:
    """The configured temp root, or ``None`` for "let ``tempfile`` decide".

    Resolved AT USE, never at import. Two reasons, both already on record in this
    repo: a temp path captured at import outlives the directory it names (macOS
    purges the OS temp dir on reboot), and ``conftest.py``'s autouse
    ``_isolate_state`` repoints the runtime's directories PER TEST — an
    import-time constant would not follow it.

    ``None`` back means "unset", and the caller must then omit ``dir=`` entirely
    rather than pass ``gettempdir()``: that keeps the unconfigured path
    byte-for-byte what it was before this change.

    An explicitly passed ``configured`` wins even when it is ``""`` — empty IS the
    documented value of ``settings.SWEEP_DIR`` for "the platform temp dir", so a
    caller that passes it is stating a preference, not declining to. Only
    ``None`` — nobody passed anything — reaches the environment.

    A configured directory that cannot be created falls back to the platform temp
    dir and SAYS SO. Letting it raise would turn one wrong character in a compose
    file into ``FileNotFoundError`` out of ``mkdtemp`` on every recalculation on
    the box — i.e. a placement typo takes the numbers lane down. A warned-about
    fallback loses the placement and nothing else.
    """
    raw = configured if configured is not None else _os.environ.get(_SWEEP_DIR_ENV, "")
    raw = (raw or "").strip()
    if not raw:
        return None
    root = Path(raw)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log.warning("recalc: temp root %s is unusable (%s) — falling back to %s",
                    root, exc, tempfile.gettempdir())
        return None
    return root


def _temp_root(configured: str | None = None) -> Path:
    """The directory our temp artefacts live in — the one ``_reap_stale`` scans."""
    return _configured_root(configured) or Path(tempfile.gettempdir())


def _mkdtemp(prefix: str, configured: str | None = None) -> Path:
    """One fresh temp dir under the configured root, stamped with our PID.

    The PID is what the reaper reads. ``mkdtemp``'s own random suffix stays on the
    end, because PIDs are reused: inheriting a dead namesake's half-written output
    directory would be worse than making a second one.
    """
    stamped = f"{prefix}{_os.getpid()}_"
    root = _configured_root(configured)
    if root is None:
        return Path(tempfile.mkdtemp(prefix=stamped))
    return Path(tempfile.mkdtemp(prefix=stamped, dir=str(root)))


def _pid_alive_windows(pid: int) -> bool:
    """Windows liveness probe. Unknown counts as alive — never delete on a guess."""
    import ctypes

    _QUERY_LIMITED_INFORMATION = 0x1000
    _ERROR_INVALID_PARAMETER = 87   # OpenProcess's answer for "no such process"
    _STILL_ACTIVE = 259
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = k32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, int(pid))
    except Exception:  # noqa: BLE001 — a probe that cannot run reports "alive"
        return True
    if not handle:
        return ctypes.get_last_error() != _ERROR_INVALID_PARAMETER
    try:
        code = ctypes.c_ulong()
        if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            # A process that genuinely exits with code 259 reads as alive here.
            # That is Windows' own STILL_ACTIVE ambiguity and it costs one
            # un-reaped directory, which the age rule below then collects.
            return code.value == _STILL_ACTIVE
        return True
    finally:
        k32.CloseHandle(handle)


def _pid_alive(pid: int) -> bool:
    """Whether `pid` still exists. Unknown counts as alive — never delete on a guess.

    Same rule as ``app/rag.py::_pid_alive``, plus the Windows branch that one does
    not have. Measured here on CPython 3.11.9 / Windows 11 (2026-08-27):
    ``os.kill(pid, 0)`` is not a liveness probe on Windows. For a process that had
    already exited it raised ``OSError [WinError 87]``, and while a handle to the
    exited process was still open it returned normally — both of which read as
    ALIVE under the POSIX rule, so the PID half of the reaper would have silently
    never fired and the age rule would have been carrying it alone.
    ``OpenProcess`` + ``GetExitCodeProcess`` answered all four cases correctly in
    the same run: live → STILL_ACTIVE(259), exited-with-handle-held → exit 0,
    exited-and-released → ERROR_INVALID_PARAMETER(87), never-existed → 87.
    """
    if pid <= 0:
        return True
    if _os.name == "nt":
        return _pid_alive_windows(pid)
    try:
        _os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by another user
        return True
    except OSError:  # noqa: BLE001 — anything unclear is treated as live
        return True
    return True


def _owner_pid(name: str, prefix: str) -> int | None:
    """The PID stamped into a temp dir's name, or ``None`` if it carries none.

    ``None`` is the honest answer for a directory created before the PID was
    stamped in — those are reaped by age alone, exactly as they were.
    """
    head = name[len(prefix):].split("_", 1)[0]
    return int(head) if head.isdigit() else None


def _reap_stale(now: float | None = None,
                prefixes: tuple[str, ...] = _TEMP_PREFIXES,
                configured: str | None = None) -> int:
    """Delete abandoned temp dirs of ours. Returns the count removed. Never raises.

    Cheap (one readdir of the temp root), safe (only our own prefixes), and run
    where work starts — before every recalc, and at the top of every sweep —
    so the platform cleans up after its own history instead of relying on an OS
    purge or on a timer nobody owns.

    Two rules, in this order:

    * the owning process is provably **gone** → reap, however fresh. This is the
      crashed/OOM-killed run: on a 4 vCPU / 8 GB VPS its ~10 MB-per-variant sweep
      directory is a slow leak, not a crash, and nobody notices a slow leak until
      it is urgent.
    * otherwise → reap once older than ``_REAP_AGE_S`` (6 h), which is the rule
      this function has always had and the only rule a pre-PID directory can be
      judged by.

    **This is where it deliberately differs from ``app/rag.py::_reap_stale_copies``,
    whose shape it otherwise copies.** There, a live PID protects its directory
    absolutely, because that directory is the Qdrant store the process reads for
    its whole life and deleting it is a corrupted read. Here the artefact is dead
    weight the moment the recalculation returns, and a recalculation is bounded at
    600 s by ``recalc_with_libreoffice``'s own timeout — so 6 h under a live PID is
    36× the longest possible in-use window. Without the age backstop the single
    long-lived worker this platform runs (one worker: Qdrant is single-writer)
    would never reap ANY of its own artefacts, which is the leak, not the fix.

    A recycled PID therefore costs at most a 6 h delay here; in ``rag.py`` it
    strands the directory until reboot. That is the whole benefit of the difference.
    """
    try:
        now = now or time.time()
        root = _temp_root(configured)
        removed = 0
        try:
            entries = list(root.iterdir())
        except OSError:
            return 0
        for entry in entries:
            prefix = next((p for p in prefixes if entry.name.startswith(p)), None)
            if prefix is None:
                continue
            try:
                if not entry.is_dir():
                    continue
                pid = _owner_pid(entry.name, prefix)
                abandoned = pid is not None and not _pid_alive(pid)
                if not abandoned and now - entry.stat().st_mtime <= _REAP_AGE_S:
                    continue
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
            except OSError:
                continue
        return removed
    except Exception as exc:  # noqa: BLE001 — tidying up must never cost a recalc
        log.warning("recalc: temp reap failed (%s) — continuing", exc)
        return 0


#: The pre-bootstrapped profile this process copies from, and the binary it was
#: built against. Rebuilt when the binary changes, because a profile carries
#: caches keyed to the LibreOffice version that wrote them.
_PROFILE_TEMPLATE: "tuple[Path, str] | None" = None


def _bare_profile() -> Path:
    """A profile directory with the recalculation settings and nothing else."""
    profile = _mkdtemp(_PROFILE_PREFIX)
    user = profile / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(_force_recalc_xcu())
    return profile


def _build_profile_template() -> "Path | None":
    """Bootstrap one profile by USING it, and keep what LibreOffice left behind.

    THE 4.82 SECONDS THIS EXISTS TO REMOVE. LibreOffice bootstraps a fresh
    `-env:UserInstallation` on first use — it writes a registry, discovers
    extensions and builds caches — and `recalc_with_libreoffice` handed it a
    brand-new directory on every call. Measured on this machine, X7.2, median of
    three:

        a 2-cell workbook, FRESH profile        6.70 s
        the same workbook, COPIED template      1.88 s
        the reference PHPP workbook, fresh     25.50 s

    So 4.82 s of every recalculation was bootstrap, and `sweep_changes` pays it
    per variant. A twenty-variant sweep spent 96 s writing profiles.

    BUILT BY RUNNING, not by hand. What bootstrapping writes is LibreOffice's
    business; a hand-made directory would measure a guess about it. The cost is
    one extra conversion of a two-cell workbook, once per process.

    AND IT STILL RECALCULATES, which is the only thing that could have made this
    unsafe: if bootstrap rewrote `registrymodifications.xcu`, a copy would be
    faster and silently stop recalculating — `verified_baseline` would then
    compare a stale cache against itself and pass. Proven with a workbook whose
    CACHED value is a planted lie (`tests/test_recalc_profile_template.py`): the
    copy corrects it, exactly as a fresh profile does.

    Returns ``None`` on any failure. A template is an optimisation; a
    recalculation is the product.
    """
    global _PROFILE_TEMPLATE
    binary = _soffice_bin()
    if not binary:
        return None
    if _PROFILE_TEMPLATE is not None:
        template, built_for = _PROFILE_TEMPLATE
        if built_for == binary and (template / "user").is_dir():
            return template
        _PROFILE_TEMPLATE = None

    template = _mkdtemp(_TEMPLATE_PREFIX)
    user = template / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(_force_recalc_xcu())

    seed_dir = _mkdtemp(_OUTPUT_PREFIX)
    # SOURCE AND DESTINATION MUST DIFFER. `--convert-to xlsx --outdir X` on a
    # file already in X asks LibreOffice to write over what it is reading, and it
    # exits 1 without a message. Measured here: the first version of this
    # function used one directory for both and logged "bootstrap failed (exit 1)"
    # on every call, silently costing the 4.82 s it exists to save.
    out_dir = _mkdtemp(_OUTPUT_PREFIX)
    try:
        seed = seed_dir / "seed.xlsx"
        # The smallest workbook that has to be OPENED, RECALCULATED and WRITTEN:
        # two cells and one formula. openpyxl is already this package's own
        # dependency (`build.py`, `formula_parse.py`), imported here rather than
        # at module scope so a caller that only wants `_soffice_bin` does not pay
        # for it.
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet["A1"] = 2
        sheet["A2"] = "=A1*21"
        book.save(seed)
        proc = subprocess.run(
            [binary, "--headless", "--norestore",
             f"-env:UserInstallation={Path(template).as_uri()}",
             "--convert-to", "xlsx", "--outdir", str(out_dir), str(seed)],
            capture_output=True, text=True, timeout=180)
        if proc.returncode != 0:
            log.warning("profile template bootstrap failed (exit %s); each recalc "
                        "will build its own profile", proc.returncode)
            shutil.rmtree(template, ignore_errors=True)
            return None
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("profile template bootstrap failed (%s: %s); each recalc will "
                    "build its own profile", type(exc).__name__, exc)
        shutil.rmtree(template, ignore_errors=True)
        return None
    finally:
        shutil.rmtree(seed_dir, ignore_errors=True)
        shutil.rmtree(out_dir, ignore_errors=True)

    _PROFILE_TEMPLATE = (template, binary)
    return template


def _recalc_profile() -> Path:
    """A throwaway LibreOffice profile pre-configured to always recalculate.

    Copied from a pre-bootstrapped template when there is one — see
    `_build_profile_template` for the 4.82 s that buys — and built from scratch
    when there is not. THROWAWAY EITHER WAY: the caller deletes it, so a run can
    never leave state behind for the next one, which is the property the
    `-env:UserInstallation` mechanism exists for.
    """
    template = _build_profile_template()
    if template is not None:
        try:
            # `dirs_exist_ok`, so the profile IS the mkdtemp directory rather
            # than a child of it. The first version copied into
            # `<mkdtemp>/profile`, and the caller's `rmtree(profile)` then
            # removed the child and left the parent — one empty `lo_profile_*`
            # directory per recalculation, and `sweep_changes` does one per
            # variant. `test_profile_dirs_do_not_leak_from_a_recalc` caught it,
            # which is the test that exists because this leaked once before.
            profile = _mkdtemp(_PROFILE_PREFIX)
            shutil.copytree(template, profile, dirs_exist_ok=True)
            # THE SETTINGS ARE REWRITTEN OVER THE COPY, and this line is the
            # reason the optimisation is safe rather than merely fast.
            #
            # LibreOffice REWRITES `registrymodifications.xcu` while bootstrapping
            # — it keeps only what differs from its own defaults and adds
            # discoveries of its own. Measured here: the file goes from 1,305
            # bytes to 4,298, gains `OpenCLMinimumDataSize`, and **loses
            # `MatchWholeCell`**, which decides whether a lookup matches a whole
            # cell or a substring. A copy taken as-is would therefore have run
            # every PHPP lookup under settings this repository did not choose, at
            # a speed that made it look like an improvement.
            #
            # The caches that make the copy fast live in `config/`, `extensions/`
            # and `uno_packages/`; this one file does not contribute to them.
            (profile / "user").mkdir(parents=True, exist_ok=True)
            (profile / "user" / "registrymodifications.xcu").write_text(
                _force_recalc_xcu())
            return profile
        except OSError as exc:
            log.warning("could not copy the profile template (%s: %s); building a "
                        "fresh profile", type(exc).__name__, exc)
    return _bare_profile()


def recalc_with_libreoffice(path: Path, out_dir: Path | None = None,
                            timeout: int = 600) -> Path:
    """Recalculate `path` with LibreOffice headless and return the recalc'd file.

    `-env:UserInstallation` points at a throwaway profile so the real LibreOffice
    profile is never touched and headless runs are lock-free.
    """
    path = Path(path)
    out_dir = Path(out_dir) if out_dir else _mkdtemp(_OUTPUT_PREFIX)
    out_dir.mkdir(parents=True, exist_ok=True)
    _reap_stale()
    profile = _recalc_profile()
    cmd = [
        _soffice_bin(), "--headless", "--norestore",
        # `Path.as_uri()`, NOT an f-string. THIS ONE LINE DISABLED THE ENTIRE
        # EXACT-RECALCULATION LANE ON WINDOWS.
        #
        # `f"file://{profile}"` is correct on POSIX by luck: the path already
        # begins with `/`, so `file://` + `/tmp/x` lands on the three-slash form.
        # On Windows it produces `file://C:\Users\...`, where `C:` is parsed as the
        # URL's HOST and the backslashes are not separators at all. LibreOffice
        # cannot create its profile and dies before writing anything. Measured by
        # A/B on this single variable — same workbook, same binary, same machine:
        #
        #     f"file://{profile}"        exit=1   21.0 s   workbooks=0
        #     Path(profile).as_uri()     exit=0   32.5 s   workbooks=1
        #
        # The two spellings are byte-identical on POSIX, asserted rather than
        # assumed: `PurePosixPath("/tmp/x").as_uri() == "file://" + "/tmp/x"`. So
        # this is a no-op on the platforms the gate runs on, and a repair on the
        # one the developer works from.
        f"-env:UserInstallation={Path(profile).as_uri()}",
        "--convert-to", "xlsx", "--outdir", str(out_dir), str(path),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    finally:
        # The profile is only needed WHILE soffice runs. Leaving it behind is the
        # measured 615-profile leak; deleting it here closes that half for good.
        shutil.rmtree(profile, ignore_errors=True)
    # `--convert-to xlsx` names its output after the stem, not the source file, so a
    # macro-enabled `.xlsm` comes back as `.xlsx`. Looking for the source name meant
    # every what-if on an `.xlsm` reported "recalc failed" while the recalculated
    # file sat beside it — and `.xlsm` is an accepted upload type.
    out = out_dir / f"{path.stem}.xlsx"
    if not out.exists():
        legacy = out_dir / path.name
        if legacy.exists():
            out = legacy
        else:
            produced = sorted(p.name for p in out_dir.iterdir()) if out_dir.exists() else []
            raise RuntimeError(
                f"LibreOffice recalc produced no workbook for {path.name} "
                f"(exit {r.returncode}; wrote {produced or 'nothing'}): "
                f"{r.stderr[-600:]}")

    # A FILE IS NOT A RESULT. The exit code decides.
    #
    # Until now `r.returncode` appeared in exactly one place -- inside the error
    # message above -- and the success path asked only `out.exists()`. So a
    # soffice that exited non-zero but had already written something returned that
    # something, and every number read out of it was reported as an exact
    # recalculation. On a platform whose one hard promise is that numbers come
    # from the engine, a partially converted workbook is the worst possible source
    # for a figure a certifier might see.
    #
    # Measured before this check was added, in the gate image on the real 9.7 MB
    # V10.6 workbook: a successful convert returns **exit 0** in 15.4 s. So a
    # non-zero exit is never the normal path and refusing it costs nothing.
    #
    # WHY IT IS LATENT TODAY AND WHY IT IS BEING FIXED NOW. Nothing in this tree
    # kills soffice -- `grep kill()/terminate()/TimeoutExpired` over the recalc
    # path finds nothing -- so the only way to reach a non-zero exit with output
    # was a crash that happened to flush. Wave 4's cooperative-timeout unit exists
    # to start killing it, which turns a latent hole into a routine one. The check
    # lands FIRST, on its own, so the cancellation work cannot be what discovers
    # this.
    #
    # The wording deliberately avoids the tokens `phpp_bridge._ABORT_RE` matches
    # (`Abort trap`, `exit 134`, `signal 6`, `exit -6`, `wrote nothing`): a
    # non-zero exit that DID write is a failed conversion, not the SIGABRT crash
    # that machinery retries and then reports to the circuit breaker. Matching it
    # here would retry a cancellation as if it were a crash and take the
    # exact-numbers lane down platform-wide.
    if r.returncode != 0:
        raise RuntimeError(
            f"LibreOffice recalc of {path.name} exited {r.returncode} but left "
            f"{out.name} behind; refusing to read numbers out of a conversion "
            f"that did not finish cleanly: {r.stderr[-600:]}")
    return out


def _coord_idx(coord: str) -> tuple[int, int]:
    m = re.match(r"([A-Z]+)(\d+)", coord)
    col = 0
    for ch in m.group(1):
        col = col * 26 + (ord(ch) - 64)
    return col - 1, int(m.group(2)) - 1


def read_values(path: Path, coords: list[str] | None = None) -> dict[str, Any]:
    """Read exact cell values via python-calamine.

    Uses `iter_rows()` (streaming) rather than `to_python()` (full 2-D list) so
    it scales to the huge Overview/Components sheets. `coords` is an optional
    list of "Sheet!A1" strings; if None, reads every non-empty cell.
    """
    import python_calamine

    wb = python_calamine.CalamineWorkbook.from_path(str(path))
    names = wb.sheet_names
    want = set(coords) if coords else None
    by_sheet: dict[str, set[str]] = {}
    if want:
        for cc in coords:
            s, c = cc.split("!", 1)
            by_sheet.setdefault(s, set()).add(c)

    values: dict[str, Any] = {}
    for i, name in enumerate(names):
        if want and name not in by_sheet:
            continue
        sheet = wb.get_sheet_by_index(i)
        wanted = by_sheet.get(name)
        for r, row in enumerate(sheet.iter_rows()):
            for c, v in enumerate(row):
                if v is None or v == "":
                    continue
                cell = f"{idx_to_col(c + 1)}{r + 1}"
                if wanted is not None and cell not in wanted:
                    continue
                values[f"{name}!{cell}"] = v
    return values


def build_verification_sample(path: Path, per_function: int = 2,
                              kpi_coords: list[str] | None = None) -> list[str]:
    """Select ~1 cell per distinct function family (plus KPI cells) for the gate."""
    import openpyxl

    from .config import KPI_MAP, KPI_ORDER

    wb = openpyxl.load_workbook(path, data_only=False, read_only=False)
    fn_cells: dict[str, list[str]] = {}
    for ws in wb.worksheets:
        for (r, c), cell in ws._cells.items():
            v = cell.value
            if not (isinstance(v, str) and v.startswith("=")):
                continue
            fns = [f.upper() for f in re.findall(r"([A-Z]+[A-Z0-9]*)\s*\(", v[1:])
                   if f and not f[0].isdigit()]
            if fns:
                fn_cells.setdefault(fns[0], []).append(f"{ws.title}!{cell.coordinate}")
    wb.close()

    sample: list[str] = []
    for fn in sorted(fn_cells):
        sample.extend(fn_cells[fn][:per_function])

    kpi_coords = kpi_coords or [KPI_MAP[k]["coordinate"] for k in KPI_ORDER]
    for coord in kpi_coords:
        if coord not in sample:
            sample.append(coord)
    return sample


def verify(reference_path: Path, sample_coords: list[str],
           recalc_path: Path | None = None) -> dict:
    """Diff cached (reference) vs recalculated values across `sample_coords`.

    Returns {matches, mismatches, diffs, errors} with per-cell detail.
    """
    recalc_path = recalc_path or recalc_with_libreoffice(reference_path)
    cached = read_values(reference_path, sample_coords)
    recalced = read_values(recalc_path, sample_coords)

    matches = mismatches = errors = 0
    diffs: list[dict] = []
    for coord in sample_coords:
        c = cached.get(coord)
        r = recalced.get(coord)
        if c is None and r is None:
            continue
        if _equal(c, r):
            matches += 1
        elif c is None or r is None:
            errors += 1
            diffs.append({"coord": coord, "cached": c, "recalced": r, "kind": "missing"})
        else:
            mismatches += 1
            diffs.append({"coord": coord, "cached": c, "recalced": r,
                          "kind": "value", "delta": _delta(c, r)})
    return {
        "total": len(sample_coords),
        "matches": matches,
        "mismatches": mismatches,
        "errors": errors,
        "diffs": diffs,
    }


def _jsonable(v: Any) -> Any:
    """Coerce calamine values (which may be datetime.time etc.) to JSON-safe types."""
    import datetime
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    return str(v)


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        # relative tolerance (abs 1e-6 for small numbers, scaled for large ones)
        scale = max(1.0, abs(float(a)), abs(float(b)))
        return abs(float(a) - float(b)) <= 1e-6 * scale
    return a == b


def _delta(a: Any, b: Any) -> float | None:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return round(float(a) - float(b), 9)
    return None


def recalc_and_merge(model, path: Path, out_path: Path | None = None) -> dict:
    """Recalculate `path` with LibreOffice and merge the exact values into `model`.

    Updates every graph node's `value` field with the LibreOffice-recalculated
    value (the authoritative exact value), and returns a merge report with any
    cells where cached ≠ recalculated (i.e. where the file's snapshot was stale).
    """
    recalc = recalc_with_libreoffice(path)
    values = read_values(recalc)  # all non-empty cells, exact

    merged = identical = changed = 0
    diffs: list[dict] = []
    for coord, val in values.items():
        node = model.nodes.get(coord)
        if node is None:
            continue  # range node or cell not registered
        val = _jsonable(val)
        old = node.get("value")
        if _equal(old, val):
            identical += 1
        else:
            changed += 1
            if len(diffs) < 50:
                diffs.append({"coord": coord, "cached": old, "recalc": val})
        node["value"] = val
        merged += 1

    if out_path is not None:
        model.save(out_path)

    return {
        "recalc_file": str(recalc),
        "values_read": len(values),
        "merged": merged,
        "identical": identical,
        "changed": changed,
        "diffs": diffs,
    }
