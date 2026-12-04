"""Isolation applies BEFORE the first module-scoped fixture reads it.

THE INCIDENT THIS PINS, AND THE EVIDENCE THAT NAMED IT
------------------------------------------------------
This worktree's production database ``data/arx.sqlite3`` holds
``error_telemetry`` (0 rows), ``phpp_imports`` (1 row), ``phpp_named_ranges``
(2,212 rows) and ``sqlite_sequence`` — and no ``conversations``, no ``messages``,
no ``uploads``. The asymmetry names the culprit exactly:
``conversations.guard_production_db`` refused every store that calls it, and
``phpp_graph_store`` — the one store that calls nothing — wrote. Beside it
``data/phpp_graphs/`` held 17.5 MB of compiled-graph artifacts and
``ai-svc/data/graph_cache/`` another 13.5 MB, all of it written by a test run.

ROOT CAUSE: FIXTURE SCOPE, NOT INDIRECTION.  ``conftest._isolate_state`` is
autouse and *function*-scoped. pytest sets higher-scoped fixtures up FIRST, so
``tests/test_phpp_graph_levers.py``'s module-scoped ``reference_session`` calls
``phpp_brain.get_session`` at a moment when ``phpp_graph_store.DB_PATH``,
``phpp_graph_store.GRAPHS_DIR`` and ``phpp_brain._CACHE_DIR`` are all still the
production ones. Teaching ``phpp_graph_store._connect()`` to re-read
``settings.DB_PATH`` at call time fixes nothing: at that same moment
``settings.DB_PATH`` is production too. The fix has to be a fixture that is
*itself* session-scoped — ``conftest._isolate_graph_artifacts``.

WHY THE TEST IS SHAPED LIKE THIS
--------------------------------
The defect *was a comment*. Six places in this tree asserted a fixture ordering
in prose — ``ai-svc/conftest.py``, ``app/conversations.py``,
``app/phpp_graph_store.py:124``, ``app/sqlite_store.py:73``,
``app/telemetry.py:35`` and ``CLAUDE.md`` — and not one of them measured it;
all six went on describing a fixture that had already been rewritten. The first
two are corrected in the change that adds this file; the other four are outside
its writer set and are reported instead. So the
spy below is itself a **module-scoped** fixture: it reads the three globals at
precisely the moment ``reference_session`` reads them, and every assertion is
about what it saw *then*. Reading those globals from a test body would prove
nothing — by then the function-scoped ``_isolate_state`` has already run, which
is exactly why the leak was invisible for as long as it was.

``test_spy_observed_the_pre_function_fixture_state`` is the guard on the guard:
it proves the spy is genuinely sampling the ordering-sensitive window rather
than re-measuring a state the function-scoped fixture had already repaired.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from app import conversations, phpp_brain, phpp_graph_store
from app.settings import REPO_DIR

#: The production locations, derived the way the modules themselves derive them
#: — from ``REPO_DIR``, never by reading the (deliberately patched) globals this
#: file is here to check.
PROD_DB = Path(conversations.PRODUCTION_DB_PATH)
PROD_GRAPHS_DIR = REPO_DIR / "data" / "phpp_graphs"
PROD_GRAPH_CACHE_DIR = REPO_DIR / "ai-svc" / "data" / "graph_cache"


def _under(child: Path, parent: Path) -> bool:
    """True when ``child`` is at or below ``parent`` (both fully resolved).

    ``resolve()`` on both sides on purpose: on Windows pytest's basetemp and a
    module global can disagree on 8.3 short names and on drive-letter case, and
    a string comparison would then read a correctly-isolated path as a leak.
    """
    try:
        return child.resolve().is_relative_to(parent.resolve())
    except (OSError, ValueError):
        return False


@pytest.fixture(scope="module")
def module_scope_spy(tmp_path_factory):
    """What the graph-store globals are AT MODULE-FIXTURE SETUP TIME.

    This is the whole test. A module-scoped fixture is set up before any
    function-scoped one, so these are the values ``reference_session`` sees.
    """
    seen = {
        "phpp_graph_store.DB_PATH": Path(phpp_graph_store.DB_PATH),
        "phpp_graph_store.GRAPHS_DIR": Path(phpp_graph_store.GRAPHS_DIR),
        "phpp_brain._CACHE_DIR": Path(phpp_brain._CACHE_DIR),
    }

    # Not just the globals — the file the store's own ``_connect()`` actually
    # opens. A global can be right while the code that consumes it is not (a
    # cached ``_conn``, a value copied at import into a third module), and this
    # store's leak was a *write*, so the connected file is the fact that
    # matters. ``PRAGMA database_list`` reads it back from sqlite itself rather
    # than from the constant we just checked.
    conn = phpp_graph_store._connect()
    row = conn.execute("PRAGMA database_list").fetchone()
    seen["connected_file"] = Path(row[2] if not isinstance(row, sqlite3.Row) else row["file"])

    yield {"seen": seen, "basetemp": Path(tmp_path_factory.getbasetemp())}

    # Leave no open handle and no bound global behind: ``_isolate_state`` resets
    # ``_conn`` per test, but this fixture outlives any single test.
    try:
        conn.close()
    finally:
        phpp_graph_store._conn = None


# ── the three globals, read at the moment the leak happened ────────────────────

def test_graph_store_db_path_is_redirected_before_module_fixtures_run(module_scope_spy):
    """``phpp_graph_store.DB_PATH`` is the session tmpdir, not production.

    This is the global behind the 1 ``phpp_imports`` row and the 2,212
    ``phpp_named_ranges`` rows found in ``data/arx.sqlite3``.
    """
    seen = module_scope_spy["seen"]["phpp_graph_store.DB_PATH"]
    assert os.path.realpath(seen) != os.path.realpath(PROD_DB), (
        f"a module-scoped fixture would write into the production database: {seen}"
    )
    assert _under(seen, module_scope_spy["basetemp"]), (
        f"{seen} is not under pytest's basetemp {module_scope_spy['basetemp']}"
    )


def test_graph_artifact_dir_is_redirected_before_module_fixtures_run(module_scope_spy):
    """``GRAPHS_DIR`` — the 17.5 MB of gzip graph+knowledge artifacts."""
    seen = module_scope_spy["seen"]["phpp_graph_store.GRAPHS_DIR"]
    assert os.path.realpath(seen) != os.path.realpath(PROD_GRAPHS_DIR), (
        f"a module-scoped fixture would write graph artifacts into {seen}"
    )
    assert _under(seen, module_scope_spy["basetemp"])


def test_brain_disk_cache_is_redirected_before_module_fixtures_run(module_scope_spy):
    """``phpp_brain._CACHE_DIR`` — the 13.5 MB compiled-graph cache.

    Both halves or neither: redirecting only the store moves the leak to this
    directory instead of removing it, because ``get_session`` writes the
    compiled graph here on a store miss and *then* offers it to the store.
    """
    seen = module_scope_spy["seen"]["phpp_brain._CACHE_DIR"]
    assert os.path.realpath(seen) != os.path.realpath(PROD_GRAPH_CACHE_DIR), (
        f"a module-scoped fixture would write a compiled graph into {seen}"
    )
    assert _under(seen, module_scope_spy["basetemp"])


def test_store_connect_opens_a_file_outside_production(module_scope_spy):
    """The store's own ``_connect()``, called at module scope, opened tmp.

    Asserted against ``PRAGMA database_list`` rather than against the constant,
    so a cached connection bound to the production file before the redirect
    cannot pass by leaving the constant looking correct.
    """
    opened = module_scope_spy["seen"]["connected_file"]
    assert os.path.realpath(opened) != os.path.realpath(PROD_DB), (
        f"phpp_graph_store._connect() opened the production database: {opened}"
    )
    assert _under(opened, module_scope_spy["basetemp"])


# ── the guard on the guard ─────────────────────────────────────────────────────

def test_spy_observed_the_pre_function_fixture_state(module_scope_spy):
    """The spy sampled the ordering-sensitive window, not a repaired one.

    ``_isolate_state`` is function-scoped and repoints the same globals at a
    *per-test* ``tmp_path``. If what the module fixture recorded were equal to
    what this test body sees, the module fixture would have run after the
    function fixture — and every assertion above would be measuring the wrong
    moment while still passing. They must differ.
    """
    at_module_scope = module_scope_spy["seen"]["phpp_brain._CACHE_DIR"].resolve()
    during_the_test = Path(phpp_brain._CACHE_DIR).resolve()
    assert at_module_scope != during_the_test, (
        "the module-scoped spy saw the same path the function-scoped fixture "
        "sets, so it did not sample the window this file exists to check"
    )
    assert _under(during_the_test, module_scope_spy["basetemp"])
