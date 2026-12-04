"""Where the licensed PHPP test workbooks live — resolved once, never hard-coded.

The repository ships no PHPP workbook: ``.gitignore`` excludes ``*.xlsx`` /
``*.xlsm`` (they are licensed, not redistributable) and ``.dockerignore`` excludes
them from the image too. The slow suite needs three test workbooks. Put all three
in ``testdata/phpp/`` (or point ``PLATFORM_PHPP_WORKBOOK_DIR`` at a directory that holds
them). The canonical Docker gate sets that variable to its mounted
``/repo/testdata/phpp`` so the host ``PLATFORM_WORKBOOK_DIR`` override reaches every
workbook, including the Flora project.

``testdata/phpp/`` — a single, obvious place whose name says what it is. The
previous layout scattered the workbooks across a path that named the client and
the laptop that happened to write it (``…/raw/02-analysis-bodye-margerita/
Result-deliverable Margerita/…``) and a second copy under ``ai-svc/phpp-graph/
data/``. On the machine that path came from, the repository *was* the client's
folder, so the two spellings silently agreed; anywhere else both resolved to
nothing and every test that depended on them ``pytest.skip()``-ed, so the full
gate reported success while asking none of its questions. A gate that cannot
fail is not a gate — ``CLAUDE.md`` says so twice, and the same hole was inside
the suite.

The two files:

``PHPP_EN_V10.6_Variants_AKTUELL.xlsx``
    The filled project workbook (a real Margerita project). The platform analyzes
    ``.xlsx`` only — ``.xlsm`` uploads are flagged and never become a project.

``PHPP_EN_V10.6_Variants_Empty.xlsx``
    The empty template (the same workbook, no project data). Its cached
    ``Verification!I36`` is ``None``; the project's is ``80.9877408`` — the value
    the recalc suites compare against.

An empty value is treated as absent. ``NAME=`` in a ``.env`` is NOT the same as
omitting ``NAME``: python-dotenv inserts the key with ``""``, and every
``os.environ.get(name, default)`` then hands back the empty string instead of the
default. That cost four variables once, one of them ``PLATFORM_DB_PATH=`` — see the
header of ``ai-svc/.env.example``.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

#: Repository root: ``ai-svc/tests/workbooks.py`` -> ``ai-svc/tests`` -> ``ai-svc`` -> root.
REPO_ROOT = Path(__file__).resolve().parents[2]


def _override(var: str) -> Path | None:
    """An env var's directory, or None when unset OR set to the empty string."""
    raw = (os.environ.get(var) or "").strip()
    return Path(raw).expanduser() if raw else None


#: Directory holding the licensed test workbooks. Defaults to the single,
#: self-describing location under the repo root.
TESTDATA_DIR = _override("PLATFORM_PHPP_WORKBOOK_DIR") or (REPO_ROOT / "testdata" / "phpp")

#: The filled project workbook (a real Margerita project), as ``.xlsx``.
PROJECT_WORKBOOK = TESTDATA_DIR / "PHPP_EN_V10.6_Variants_AKTUELL.xlsx"

#: The empty template — the same workbook with no project data.
TEMPLATE_WORKBOOK = TESTDATA_DIR / "PHPP_EN_V10.6_Variants_Empty.xlsx"

#: Where the third workbook is looked for. It has never lived in ``testdata/phpp/``:
#: ``tests/test_floor_roof_extraction.py`` and ``tests/test_phpp_row_sections.py``
#: each resolved it at ``<repo>/data/``, and this constant keeps that default
#: byte-for-byte — moving a workbook is a different decision from naming one.
#: What changes is that ``PLATFORM_PHPP_WORKBOOK_DIR`` now reaches it: an operator who
#: points the variable at one directory holding all three gets all three, where
#: before the override could only ever find two.
FLORA_DIR = _override("PLATFORM_PHPP_WORKBOOK_DIR") or (REPO_ROOT / "data")

#: The pre-correction "FloraWindows" project — the version Louise's certifier
#: flagged, whose cell-by-cell diff against the corrected file is what
#: ``data/rag/ingest_louise_errors.py`` ingests.
#:
#: **Its default has two spellings in this tree and they do not agree.** The two
#: test modules look under ``<repo>/data/``; the ingest script reads
#: ``data/knowledge/raw/04-analysis-louise-errors/`` (``common.RAW``). Measured
#: 2026-08-28 on this checkout: neither path exists, so every test that needs this
#: workbook skips. That is the same shape as the failure the module docstring
#: above records for the Variants pair — two spellings that agreed on one machine
#: by coincidence. It is recorded here rather than resolved here: picking the
#: winner changes which tests run, and this unit's contract is that none do.
FLORA_WORKBOOK = FLORA_DIR / "034_PHPP_EN_V10.6_easyPH_New2.2_FloraWindows.xlsx"


#: The workbook this checkout is SCOPED to. An operator provides the filled project
#: file, and the merge gate ENFORCES its presence: ``ai-svc/conftest.py`` aborts the
#: run under ``PLATFORM_REQUIRE_REAL_WORKBOOKS=1`` if it is absent. Everything keyed only
#: to this workbook still gates normally.
REQUIRED_WORKBOOKS = (PROJECT_WORKBOOK,)

#: Workbooks that WIDEN coverage but are not required here. When any is absent the
#: gate runs in "reduced" mode — only a ``slow`` skip raised by ``require_optional``
#: for one of those absent paths is allowed (see ``ai-svc/conftest.py``). Provide them, or
#: point ``PLATFORM_PHPP_WORKBOOK_DIR`` at a directory that holds them, to restore strict
#: mode where every ``slow`` skip is a failure. The licensed workbooks are gitignored,
#: so a checkout commonly has only the required one.
OPTIONAL_WORKBOOKS = (TEMPLATE_WORKBOOK, FLORA_WORKBOOK)


def require_optional(*paths: Path) -> None:
    """Skip — never fail — when an OPTIONAL workbook is absent.

    The counterpart to :func:`require`: its skip exception carries the exact
    missing optional paths, and ``ai-svc/conftest.py`` leaves it alone in reduced
    mode. The readable ``[optional-workbook]`` token is diagnostic only; it cannot
    authorize a skip by itself. Use this for tests keyed to :data:`OPTIONAL_WORKBOOKS`.
    """
    unknown = [p for p in paths if p not in OPTIONAL_WORKBOOKS]
    if unknown:
        raise ValueError(f"not an OPTIONAL_WORKBOOKS path: {unknown}")
    missing = [p for p in paths if not p.exists()]
    if not missing:
        return
    reason = (
        "[optional-workbook] not present: "
        + ", ".join(str(p) for p in missing)
        + " — optional coverage; provide it or point PLATFORM_PHPP_WORKBOOK_DIR at the "
          "directory that holds it"
    )
    try:
        pytest.skip(reason)
    except pytest.skip.Exception as skipped:
        skipped._arx_missing_optional_workbooks = tuple(str(p) for p in missing)
        raise


def require(*paths: Path) -> None:
    """Skip unless every path is present, naming the override in the message.

    Under ``PLATFORM_REQUIRE_REAL_WORKBOOKS=1`` the skip this raises is converted into
    a FAILURE by the hook in ``ai-svc/conftest.py`` — so the merge gate cannot
    pass by not asking. The conversion lives there, centrally, rather than here,
    so that it also catches the ``skipif`` markers and the bare ``pytest.skip``
    calls this helper does not own.
    """
    missing = [p for p in paths if not p.exists()]
    if not missing:
        return
    pytest.skip(
        "licensed PHPP workbook(s) not present: "
        + ", ".join(str(p) for p in missing)
        + " — copy them there, or point PLATFORM_PHPP_WORKBOOK_DIR at the directory "
          "that holds them"
    )
