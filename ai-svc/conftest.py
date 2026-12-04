"""Root conftest — production isolation for EVERY test pytest collects here.

This file exists at the **rootdir** on purpose. ``pytest.ini`` sets
``testpaths = tests phpp-graph/tests``, and the isolation fixture used to live in
``tests/conftest.py`` — which pytest loads only for tests under ``tests/``. So
half of ``testpaths`` ran with the production database and the production data
directories wired straight in, as did every ad-hoc ``pytest <path>`` a reviewer
or a bisect points at something outside ``tests/``. That the 19 tests in
``phpp-graph/tests`` happen to touch neither ``app`` nor sqlite made the gap
harmless on 2026-08-24: a directory coincidence, not a property.

It is a property now. A conftest at the rootdir is loaded for anything collected
anywhere beneath it, so ``_isolate_state`` covers both entries of ``testpaths``
and any file either of them may grow.

What it does NOT cover — and cannot — is a test module living outside this tree
entirely (a scratch file in /tmp is its own rootdir). That is the hole
``conversations.guard_production_db`` closes from the other side: the store
itself refuses to open the live database once ``PLATFORM_TESTING`` — set below, at
import, before any ``app`` module can be imported — says this is a test process.
Two independent defences, because on 2026-08-24 exactly that scratch-file case
put four rows into the live database.
"""
import os
import sys
from pathlib import Path

import pytest

# `app` importable regardless of pytest's CWD. `pytest.ini` also sets
# `pythonpath = . phpp-graph`; this is the belt to that pair of braces, and it
# runs earlier — at conftest import, before any test module is imported.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Only an explicit paid-evaluation opt-in may load the local provider credentials
# before the offline default. Otherwise this fake key shadows .env and a live
# test reaches the provider with sk-test-mock-key rather than testing the app.
if os.environ.get("PLATFORM_EVAL_LIVE", "").strip() == "1":
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")

# Offline tests mock _client(); they do not need a real key.
if not os.environ.get("DEEPSEEK_API_KEY"):
    os.environ["DEEPSEEK_API_KEY"] = "sk-test-mock-key"

# The tripwire flag. `conversations.guard_production_db` refuses to open the
# repository's `data/arx.sqlite3` while this is set, so if `_isolate_state` ever
# fails to apply — a new testpath, a fixture-ordering change, `-p no:randomly`,
# anything — the suite fails LOUDLY instead of quietly writing into live state.
# It is set here rather than inside the fixture so that it is also inherited by
# any subprocess a test spawns.
os.environ.setdefault("PLATFORM_TESTING", "1")


# ── production isolation ────────────────────────────────────────────────────────
#
# On a development machine the suite and the running instance share ONE
# `data/arx.sqlite3`, so "the suite writes into data/arx.sqlite3" is not
# untidiness, it is a test run mutating the state a live server is serving.
# Measured on 2026-08-24: one fast run added
# 17 rows to the production ``uploads`` table (526 -> 543), and of the 543 rows only
# 7 name a real workbook — the other 536 are fixture names (note.txt x63,
# data.xlsx x63, warm_simple.xlsx x33, prog_test.txt x33, ...).  Most point at files
# that were unlinked at the end of the test that made them, so they are orphans too.
#
# Two things make this easy to get wrong, and both are handled below:
#
#   1. ``settings`` is a module-level singleton built at import time, and each
#      store module caches ONE sqlite3 connection in a module global.  Repointing
#      ``settings.DB_PATH`` without also resetting that ``_conn`` does NOTHING,
#      silently — the cached handle is still bound to the production file.
#   2. Several paths are module-level constants derived from ``settings`` (or from
#      ``__file__``) AT IMPORT TIME.  Patching the settings attribute they came
#      from redirects nothing; the constant itself has to be patched.
#
# ── the half that has to be in place BEFORE the first module-scoped fixture ────
#
# ``_isolate_state`` below is FUNCTION-scoped, and pytest sets higher-scoped
# fixtures up FIRST.  So every module-scoped and session-scoped fixture in the
# suite runs inside a window where ``_isolate_state`` has not applied yet, and
# anything it touches that does not refuse from its own side writes into
# production.
#
# THAT ALREADY HAPPENED IN THIS WORKTREE, and the evidence is an asymmetry.
# ``data/arx.sqlite3`` here held ``error_telemetry`` (0 rows), ``phpp_imports``
# (1 row), ``phpp_named_ranges`` (2,212 rows) and ``sqlite_sequence`` — and no
# ``conversations``, no ``messages``, no ``uploads``.  Every store that calls
# ``conversations.guard_production_db`` was refused; ``phpp_graph_store``, the one
# that calls nothing, wrote.  The single ``phpp_imports`` row names its own
# author: its ``file_id``, its ``content_sha256`` and both artifact paths are
# ``01c4e29cc88b6e647a243141965463429f01911f444c04aaf6f5260a28fc39e3``, which is
# the sha256 of ``testdata/phpp/PHPP_EN_V10.6_Variants_AKTUELL.xlsx`` — the
# workbook ``tests/test_phpp_graph_levers.py``'s module-scoped
# ``reference_session`` compiles.  ``data/phpp_graphs/`` held that graph and its
# knowledge sidecar under the same key (13.5 + 4.0 MB) and
# ``ai-svc/data/graph_cache/`` a third copy (13.5 MB).
#
# ROOT CAUSE IS FIXTURE SCOPE, NOT INDIRECTION.  Teaching
# ``phpp_graph_store._connect()`` to re-read ``settings.DB_PATH`` at call time
# would fix nothing: at the moment a module-scoped fixture runs,
# ``settings.DB_PATH`` is production too.  Only a fixture that is ITSELF
# session-scoped is set up early enough, which is what this is.
#
# BOTH HALVES OR NEITHER.  Redirecting only the store moves the leak into
# ``phpp_brain._CACHE_DIR`` rather than removing it: on a store miss
# ``get_session`` writes the compiled graph to that directory FIRST and only then
# offers it to the store, so a redirected store with a production cache directory
# still deposits 13.5 MB in the repository.
#
# THE COST, measured rather than assumed.  The session tmpdir is fresh every run,
# so ``reference_session`` pays one cold compile of the real 9.7 MB workbook per
# session instead of reading the copy this leak had left in the repository:
# ``pytest -q tests/test_phpp_graph_levers.py`` goes from ``7 passed in 13.84s``
# to ``7 passed, 3 warnings in 145.13s``, and the fast loop as a whole from
# 243.92 s to 376.14 s — +132.2 s, which is that one compile.  It is charged once
# per session rather than per test (the in-memory ``phpp_brain._sessions`` cache
# carries the compiled session across modules), and the 13.84 s it replaces was
# only ever that fast because the leak had left a warm copy in the repository for
# it to read.  Paying it is the point.
#
# ``tests/test_isolation_order.py`` pins this by MEASUREMENT: a module-scoped spy
# that reads these three globals, and the file that opens, at the moment
# ``reference_session`` reads them.  A comment claiming an ordering is what this
# whole defect was made of.


@pytest.fixture(autouse=True, scope="session")
def _isolate_graph_artifacts(tmp_path_factory):
    """No module- or session-scoped fixture writes compiled graphs into the repo."""
    from app import phpp_brain, phpp_graph_store

    root = tmp_path_factory.mktemp("platform_session_isolation")

    # ``monkeypatch`` is function-scoped and cannot be requested here; this is the
    # documented session-scoped equivalent, undone symmetrically below.
    mp = pytest.MonkeyPatch()
    mp.setattr(phpp_graph_store, "DB_PATH", str(root / "arx.sqlite3"))
    mp.setattr(phpp_graph_store, "GRAPHS_DIR", root / "phpp_graphs")
    mp.setattr(phpp_brain, "_CACHE_DIR", root / "graph_cache")
    # The store caches ONE connection in a module global.  Repointing ``DB_PATH``
    # without clearing it would be a silent no-op if anything had already
    # connected during collection or conftest import.
    mp.setattr(phpp_graph_store, "_conn", None, raising=False)

    yield

    conn = getattr(phpp_graph_store, "_conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001 — teardown must not mask a test failure
            pass
    phpp_graph_store._conn = None
    mp.undo()


# ``_isolate_state`` is function-scoped so that per-test state — a scratch DB, a
# tmp uploads directory, a cached sqlite connection — cannot leak from one test
# into the next.  That is the whole of its rationale, and it is NOT a claim about
# ordering.
#
# CORRECTED.  The paragraph that stood here said function scope was chosen *in
# order to keep production visible*: "a session-scoped variant is ~22 s faster
# and silently turns 5 tests in ``test_phpp_graph_levers.py`` into skips: its
# module-scoped ``reference_session`` reads a ``phpp_imports`` row from the real
# database".  Every clause of that is false, and the last one describes a fixture
# this branch had already rewritten:
#
#   * ``reference_session`` does not read a ``phpp_imports`` row.  It calls
#     ``phpp_brain.get_session(PROJECT_WORKBOOK)`` and compiles the workbook.
#     The upload id it used to look up named one machine's database row, so on
#     2026-08-28 those tests were skipping on every other checkout and the gate
#     reported that as a smaller total; that is what the rewrite fixed.
#   * It is 4 tests, not 5.  Measured: that module defines 7 tests
#     (``grep -c "def test_" tests/test_phpp_graph_levers.py`` -> 7) and 4 of
#     them take ``reference_session``.
#   * Redirecting the store turns nothing into a skip, because
#     ``phpp_brain._load_from_store`` and ``_save_to_store`` both swallow every
#     failure into ``return None`` / ``pass`` — ``phpp_brain`` documents the
#     store as an optional, best-effort cold cache — so a redirect degrades to a
#     recompile, never to a refusal.  Measured with the redirect wired in:
#     ``pytest -q tests/test_phpp_graph_levers.py`` ->
#     ``7 passed, 3 warnings in 145.13s`` — 0 skipped, and the same 7 that
#     passed before it.
#
# The reading it encouraged is what the defect was made of: it invited each new
# store to reason about the ordering from prose instead of measuring it, and the
# claim was then copied into five other places.  Two of the six are corrected in
# this change — here and ``app/conversations.py``.  The other four,
# ``app/phpp_graph_store.py:124``, ``app/sqlite_store.py:73``,
# ``app/telemetry.py:35`` and ``CLAUDE.md``, are outside this change's writer
# set and still carry it.
#
# The ordering that paragraph asserted is real, and it is a HAZARD, not a
# feature.  It is handled above, in ``_isolate_graph_artifacts``, and pinned by
# measurement in ``tests/test_isolation_order.py``.


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    """No test writes into data/arx.sqlite3 or any production data directory."""
    from app import (backup, chunked_upload, conversations, db, main, memory,
                     phpp_brain, phpp_export, phpp_graph_store, phpp_projects,
                     projects, web_knowledge)
    from app.cognition import bindings as cognition_bindings
    from app.cognition import temporal as cognition_temporal
    from app.cognition import research as cognition_research
    from app.cognition import consolidation as cognition_consolidation
    from app.cognition import experience as cognition_experience
    from app.cognition import supervisor as cognition_supervisor
    from app.cognition import event_memory as cognition_events
    from app.cognition import optimization as cognition_lab
    from app.cognition import meta_graph as cognition_meta
    from app.cognition import causal as cognition_causal
    from app.cognition import context_shadow as cognition_context
    from app.cognition import semantic_graph as cognition_semantic_graph
    from app.decision_models import shadow as decision_shadow
    from app.decision_models import promotion as decision_promotion
    from app.cognition import task_graph
    from app.settings import settings

    root = tmp_path / "_arx"
    db_path = str(root / "arx.sqlite3")

    # The database.  ``telemetry`` re-reads settings.DB_PATH per call, so it is
    # covered by the first line; ``phpp_graph_store`` copied it at import, so it
    # needs its own.
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    monkeypatch.setattr(phpp_graph_store, "DB_PATH", db_path)
    monkeypatch.setattr(phpp_graph_store, "GRAPHS_DIR", root / "phpp_graphs")

    # Directories.  ``_UPLOAD_DIR`` and ``_CHUNK_DIR`` must move TOGETHER:
    # chunked_upload.complete_session() reassembles into ``_CHUNK_DIR.parent``
    # while test_chunked_upload asserts on ``main._UPLOAD_DIR``.
    monkeypatch.setattr(main, "_UPLOAD_DIR", root / "uploads")
    monkeypatch.setattr(chunked_upload, "_CHUNK_DIR", root / "uploads" / "chunks")
    monkeypatch.setattr(phpp_export, "_EXPORT_DIR", root / "exports")
    monkeypatch.setattr(phpp_brain, "_CACHE_DIR", root / "graph_cache")
    monkeypatch.setattr(backup, "BACKUP_DIR", root / "backups")

    # The lazily-built async SQLAlchemy engine pins whatever DB_PATH was current
    # when it was first asked for, and caches it for the rest of the session.
    monkeypatch.setattr(db, "_async_engine", None, raising=False)
    monkeypatch.setattr(db, "_async_session_factory", None, raising=False)

    # A daemon thread that compiles a ~1.65 GB session and outlives tmp_path.
    monkeypatch.setattr(main, "_warm_graph_bg", lambda dest: None)

    # The in-memory rate limiter (90/min per client) is one process-wide dict, and
    # every TestClient request comes from the same address. Without this, whichever
    # tests an xdist worker happened to run first spent the minute's budget and the
    # next HTTP-heavy file got 429s: 26 failures at `-n 2` on 2026-09-30 that
    # appeared or vanished with the test-to-worker shuffle, and passed serially.
    main._rl_hits.clear()

    # ``task_graph`` caches its connection exactly like its six siblings, so it has to
    # be in this tuple or the first test to touch it pins tmp_path for the session and
    # every later test reads a database that has been deleted. Adding a store here is
    # not optional bookkeeping: it is the whole isolation.
    stores = (conversations, memory, projects, phpp_projects,
              phpp_graph_store, web_knowledge, task_graph,
              cognition_bindings, cognition_temporal, cognition_research,
              cognition_consolidation, cognition_experience,
              cognition_supervisor, cognition_events, cognition_lab,
              cognition_meta, cognition_causal, cognition_context,
              cognition_semantic_graph, decision_shadow,
              decision_promotion)
    for mod in stores:
        # via monkeypatch so the restore is symmetric — a bare assignment would
        # leave the next test looking at a connection this test closed.
        monkeypatch.setattr(mod, "_conn", None, raising=False)
    monkeypatch.setattr(conversations, "_message_cols", None, raising=False)

    # The job lanes' `quiesce` flag is process-wide, and closing a `TestClient`
    # context runs the app's shutdown, which sets it. `test_async_turn_jobs`'s
    # `client` fixture does exactly that and never reopens the lanes, so the next
    # test on the same xdist worker that submitted a job had it silently dropped
    # by `_Lane._run` and saw it sit in `queued` — `test_jobs_runner`'s
    # cancelled-while-queued test failed that way on CI (2026-09-30), and only when
    # the impact selection put the two on one worker. A real process starts with
    # the flag clear; so does every test.
    from app import jobs_runner
    jobs_runner.resume()

    yield

    # Close BEFORE monkeypatch restores, or every test leaks an open handle.
    cognition_semantic_graph.close()
    for mod in stores:
        conn = getattr(mod, "_conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        mod._conn = None


# ── the full gate must be able to fail ──────────────────────────────────────
#
# Every test that needs a real PHPP workbook calls ``pytest.skip()`` when the file
# is absent. That is right for the fast inner loop and wrong for the merge gate:
# on a machine without the licensed workbooks, ``pytest -q -m ""`` runs the whole
# suite, skips every slow test, and exits GREEN. The number it prints is smaller,
# and nothing reads the number.
#
# This was not hypothetical. Six modules resolved the workbook through an absolute
# path into the machine that wrote them (see ``tests/workbooks.py``), so on any
# other machine the "required before merge" gate reported success while asking
# none of its ~221 questions. ``CLAUDE.md`` already condemns exactly this shape
# twice — a RAG job carrying ``continue-on-error: true``, and a full gate that
# inherited ``-m "not slow"`` — under the heading "a gate that cannot fail is not
# a gate". Both of those were in CI. This one was inside the suite.
#
# So: ``PLATFORM_REQUIRE_REAL_WORKBOOKS=1`` turns a skipped ``slow`` test into a
# failure, except when a specifically named OPTIONAL workbook is genuinely absent.
# Set it wherever the run is claimed as the full gate; leave it unset for the fast
# loop, where the slow tests are deselected rather than skipped. A missing
# ``soffice`` must still fail even when an optional workbook is missing.
_REQUIRE_REAL_WORKBOOKS = (
    (os.environ.get("PLATFORM_REQUIRE_REAL_WORKBOOKS") or "").strip().lower()
    not in ("", "0", "false", "no", "off")
)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield

    if not _REQUIRE_REAL_WORKBOOKS or not report.skipped:
        return report
    if item.get_closest_marker("slow") is None:
        return report
    reason = getattr(report, "longrepr", None)
    if isinstance(reason, tuple) and len(reason) == 3:
        reason = reason[2]

    # Reduced mode permits only a skip raised by require_optional for an absent
    # optional file. The exception carries its paths; a message alone can be
    # copied by an unrelated skip and is not evidence of provenance. A blanket
    # exemption also hides missing LibreOffice and fixture failures.
    missing_optional = getattr(item.config, "_arx_missing_optional_workbooks", frozenset())
    excinfo = getattr(call, "excinfo", None)
    named = getattr(excinfo.value, "_arx_missing_optional_workbooks", ()) if excinfo else ()
    if named and all(path in missing_optional and not Path(path).exists()
                     for path in named):
        return report

    report.outcome = "failed"
    report.longrepr = (
        f"PLATFORM_REQUIRE_REAL_WORKBOOKS=1: a `slow` test may not skip in the full "
        f"gate.\n\n    {reason}\n\n"
        "Only a skip raised by tests.workbooks.require_optional for a genuinely "
        "absent OPTIONAL workbook is allowed in reduced mode. Provide the "
        "REQUIRED licensed workbook (PLATFORM_PHPP_WORKBOOK_DIR) and LibreOffice "
        "(`soffice`, or PLATFORM_PHPP_SOFFICE_BIN), or drop the variable and do not "
        "call the result a full gate."
    )
    return report


def pytest_configure(config):
    """Two things the reduced-gate rule above depends on.

    1. Record the absent OPTIONAL workbook paths. The report hook only allows a
       ``slow`` skip raised by ``require_optional`` for one of these paths.
    2. Guarantee the REQUIRED workbook under the merge gate. Reduced mode must never be
       able to hide a missing AKTUELL: if ``PLATFORM_REQUIRE_REAL_WORKBOOKS=1`` and a
       required workbook is absent, abort the whole run here with a clear message,
       before a single test is collected.
    """
    try:
        from tests.workbooks import OPTIONAL_WORKBOOKS, REQUIRED_WORKBOOKS
    except Exception:
        # A phpp-graph-only invocation may not import tests.workbooks; default to
        # strict so nothing is silently relaxed.
        config._arx_missing_optional_workbooks = frozenset()
        return

    config._arx_missing_optional_workbooks = frozenset(
        str(p) for p in OPTIONAL_WORKBOOKS if not p.exists()
    )

    if _REQUIRE_REAL_WORKBOOKS:
        missing = [str(p) for p in REQUIRED_WORKBOOKS if not p.exists()]
        if missing:
            raise pytest.UsageError(
                "PLATFORM_REQUIRE_REAL_WORKBOOKS=1 (the merge gate) but the REQUIRED "
                "workbook(s) are absent: " + ", ".join(missing) + ". Place them under "
                "testdata/phpp/ (or point PLATFORM_PHPP_WORKBOOK_DIR at a directory that "
                "holds them), or unset the variable and do not call the result a full gate."
            )
