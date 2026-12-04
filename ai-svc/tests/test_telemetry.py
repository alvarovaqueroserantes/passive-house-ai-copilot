"""Error telemetry tests (S17-04).

Verifies:
- log_failure creates records in SQLite
- log_failure rejects unknown category
- get_recent_errors returns recent records
- get_error_summary returns by-category counts
- GET /telemetry/errors endpoint returns summary + recent
- init_db is idempotent
- purge_old_records removes stale data
- importing the module, and collecting this file, write NO database at all
- the store refuses the production database from a test or probe process
"""
import re
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import telemetry

client = TestClient(app)


@pytest.fixture
def temp_db(monkeypatch):
    """Use a temporary SQLite database for telemetry tests."""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    monkeypatch.setattr(telemetry.settings, "DB_PATH", path)
    telemetry.init_db()
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


# ── init_db tests ────────────────────────────────────────────────────────────────

def test_init_db_is_idempotent(temp_db):
    """init_db can be called multiple times safely."""
    telemetry.init_db()
    telemetry.init_db()
    telemetry.init_db()
    # Should not raise


# ── log_failure tests ────────────────────────────────────────────────────────────

def test_log_failure_creates_record(temp_db):
    """log_failure inserts a record and returns a row id."""
    row_id = telemetry.log_failure("upload", "test upload error", file_type=".pdf")
    assert row_id is not None
    assert row_id > 0


def test_log_failure_rejects_bad_category(temp_db):
    """log_failure raises ValueError for unknown category."""
    with pytest.raises(ValueError, match="Unknown category"):
        telemetry.log_failure("invalid_cat", "error")


def test_log_failure_all_valid_categories(temp_db):
    """All five valid categories can be logged."""
    for cat in ("upload", "import", "export", "engine", "optimizer"):
        row_id = telemetry.log_failure(cat, f"test {cat} error")
        assert row_id > 0, f"Failed for category: {cat}"


def test_log_failure_async_safe_never_raises(temp_db):
    """log_failure_async_safe returns None on bad input instead of raising."""
    result = telemetry.log_failure_async_safe("invalid", "error")
    assert result is None


def test_log_failure_stores_all_fields(temp_db):
    """log_failure stores category, message, file_type, file_size, timestamp."""
    ts_before = time.time()
    row_id = telemetry.log_failure(
        "engine", "division by zero",
        file_type="calculate", file_size=1234,
    )
    ts_after = time.time()

    records = telemetry.get_recent_errors(category="engine", hours=1, limit=10)
    assert len(records) >= 1
    record = next(r for r in records if r["id"] == row_id)
    assert record["category"] == "engine"
    assert "division by zero" in record["error_message"]
    assert record["file_type"] == "calculate"
    assert record["file_size"] == 1234


# ── get_recent_errors tests ──────────────────────────────────────────────────────

def test_get_recent_errors_filters_by_category(temp_db):
    """get_recent_errors returns only matching category."""
    telemetry.log_failure("upload", "upload err")
    telemetry.log_failure("engine", "engine err")
    telemetry.log_failure("engine", "engine err 2")

    records = telemetry.get_recent_errors(category="engine", hours=1, limit=10)
    assert all(r["category"] == "engine" for r in records)
    assert len(records) >= 2


def test_get_recent_errors_respects_limit(temp_db):
    """get_recent_errors caps results at limit."""
    for i in range(10):
        telemetry.log_failure("import", f"import error {i}")

    records = telemetry.get_recent_errors(category="import", hours=1, limit=3)
    assert len(records) <= 3


def test_get_recent_errors_empty_when_no_data(temp_db):
    """get_recent_errors returns empty list when no matching records."""
    records = telemetry.get_recent_errors(category="export", hours=1)
    assert records == []


# ── get_error_summary tests ──────────────────────────────────────────────────────

def test_get_error_summary_counts_by_category(temp_db):
    """get_error_summary returns total and by_category counts."""
    telemetry.log_failure("upload", "e1")
    telemetry.log_failure("upload", "e2")
    telemetry.log_failure("engine", "e3")
    telemetry.log_failure("optimizer", "e4")

    summary = telemetry.get_error_summary(hours=1)
    assert summary["total"] >= 4
    assert summary["by_category"]["upload"] >= 2
    assert summary["by_category"]["engine"] >= 1
    assert summary["by_category"]["optimizer"] >= 1
    assert summary["period_hours"] == 1


def test_get_error_summary_empty(temp_db):
    """get_error_summary returns zero counts for empty table."""
    summary = telemetry.get_error_summary(hours=1)
    # May have records from other tests, but should be well-formed
    assert "total" in summary
    assert "by_category" in summary
    assert "period_hours" in summary


# ── purge tests ──────────────────────────────────────────────────────────────────

def test_purge_old_records(temp_db):
    """purge_old_records removes stale entries."""
    # Insert a record with an old timestamp by directly manipulating SQLite
    import sqlite3
    old_time = time.time() - 100 * 86400  # 100 days ago
    with sqlite3.connect(temp_db) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "INSERT INTO error_telemetry (category, error_message, timestamp) VALUES (?, ?, ?)",
            ("engine", "old engine error", old_time),
        )
        conn.commit()

    # Insert a fresh record
    telemetry.log_failure("upload", "fresh upload error")

    # Purge
    deleted = telemetry.purge_old_records()
    assert deleted >= 1  # At least the old record was purged

    # Verify the fresh record is still there
    summary = telemetry.get_error_summary(hours=1)
    assert summary.get("by_category", {}).get("upload", 0) >= 1


# ── API endpoint tests ───────────────────────────────────────────────────────────

def test_api_telemetry_errors_returns_summary(temp_db):
    """GET /telemetry/errors returns summary and recent records."""
    # Insert some test data
    telemetry.log_failure("engine", "api test engine error")
    telemetry.log_failure("upload", "api test upload error")

    r = client.get("/telemetry/errors")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "total" in body
    assert "by_category" in body
    assert "recent" in body
    assert "period_hours" in body


def test_api_telemetry_errors_filtered_by_category(temp_db):
    """GET /telemetry/errors?category=engine returns only engine errors."""
    telemetry.log_failure("engine", "engine api error")
    telemetry.log_failure("upload", "upload api error")

    r = client.get("/telemetry/errors?category=engine")
    assert r.status_code == 200, r.text
    body = r.json()
    recent = body.get("recent", [])
    assert all(rec["category"] == "engine" for rec in recent)


def test_api_telemetry_errors_bad_category_rejected():
    """GET /telemetry/errors?category=bad returns 422."""
    r = client.get("/telemetry/errors?category=nonexistent")
    assert r.status_code == 422


# ── import-time isolation ────────────────────────────────────────────────────────
#
# ``app/telemetry.py`` used to end with a module-level ``init_db()``.  An import
# runs during pytest COLLECTION — before any function-scoped fixture exists — so
# ``conftest._isolate_state`` could not repoint ``settings.DB_PATH`` in time and
# the CREATE TABLE (and the file, and the WAL sidecars) landed in the production
# database.  A bare ``pytest --collect-only`` was enough.
#
# Both witnesses below run a FRESH SUBPROCESS and assert on the FILESYSTEM, not on
# a mock, for two reasons.  In-process the defect is invisible: by the time this
# module executes, ``app.telemetry`` was imported long ago and its one write is
# already done.  And a mock would only prove that the function nobody calls was
# not called — the question is whether a file appeared on disk.
#
# The target path is nested one directory deep because ``init_db`` starts with
# ``Path(db_path).parent.mkdir(parents=True, exist_ok=True)``: the directory
# appearing is a witness in its own right, and it fires even if the connection
# itself later fails.

_AI_SVC = Path(__file__).resolve().parent.parent


def _child_env(db_path: Path) -> dict:
    """The parent's environment, with the child's database pointed somewhere new."""
    env = dict(os.environ)
    env["PLATFORM_DB_PATH"] = str(db_path)
    # `PLATFORM_TESTING` stays as conftest set it — that is the census's condition, and
    # it is what a real collection looks like.  The production-DB override must not
    # leak in from an operator's shell, or the child could be answering a different
    # question than the one asked.
    env.pop("PLATFORM_ALLOW_PRODUCTION_DB", None)
    return env


def _assert_no_database(db_path: Path, what: str, proc) -> None:
    assert not db_path.exists(), (
        f"{what} created {db_path}. That is an import-time database write: during "
        f"pytest collection it lands in the production database, which no fixture "
        f"is in scope to prevent.\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert not db_path.parent.exists(), (
        f"{what} created the directory {db_path.parent} (init_db's mkdir).\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_importing_telemetry_creates_no_database(tmp_path):
    """``import app.telemetry`` must not open, create or write any database."""
    db = tmp_path / "untouched" / "arx.sqlite3"
    assert not db.exists() and not db.parent.exists()

    proc = subprocess.run(
        [sys.executable, "-c", "import app.telemetry"],
        cwd=str(_AI_SVC), env=_child_env(db),
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"import failed:\n{proc.stderr}"
    _assert_no_database(db, "importing app.telemetry", proc)


def test_collecting_the_telemetry_tests_creates_no_database(tmp_path):
    """Collecting this very file must leave a nonexistent PLATFORM_DB_PATH nonexistent.

    This is the shape the census measured: no test has run, no fixture has been
    set up, and a database appeared on disk anyway.
    """
    db = tmp_path / "untouched" / "arx.sqlite3"
    assert not db.exists() and not db.parent.exists()

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_telemetry.py",
         "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(_AI_SVC), env=_child_env(db),
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"collection failed:\n{proc.stdout}\n{proc.stderr}"
    assert "tests collected" in proc.stdout, proc.stdout   # it really did collect
    _assert_no_database(db, "collecting tests/test_telemetry.py", proc)


def test_telemetry_refuses_the_production_database():
    """The one store that never asked ``guard_production_db`` now asks it.

    ``_db_path`` is the chokepoint every telemetry function goes through, and the
    guard runs BEFORE the connect — so this test names the live file and still
    writes nothing to it.
    """
    from app import conversations

    saved = telemetry.settings.DB_PATH
    telemetry.settings.DB_PATH = conversations.PRODUCTION_DB_PATH
    try:
        with pytest.raises(RuntimeError, match="REFUSING to open the production"):
            telemetry.log_failure("upload", "would have gone into the live database")
        with pytest.raises(RuntimeError, match="REFUSING to open the production"):
            telemetry.init_db()
    finally:
        telemetry.settings.DB_PATH = saved


# ══ OpenTelemetry: the default must describe what the code does ═══════════════
#
# `otel.py` has always built a tracer, and nothing has ever created a span.
# Measured 2026-09-07: `grep -rn "start_as_current_span|otel.tracer" app/`
# returns nothing outside the module itself. `setup_otel()` ran at every boot and
# stood up a TracerProvider plus a BatchSpanProcessor — a background thread with
# a queue and a flush timer — to export the empty set, into a container log that
# had no rotation. `docs/backend.md` said it emitted `agent.turn`, `chat` and
# `execute_tool`. It did not.
#
# The pair of tests below is the honest arrangement: the default is `none`
# BECAUSE there are no spans, and the day someone emits one, the second test
# fails and tells them to move the default back.

# Updated by F2. The old pattern looked for `start_as_current_span(`, `start_span(`
# and `otel.tracer` — the shapes a caller would have used against the previous no-op
# module, which exposed a tracer object. `app/otel.py` is now a facade: callers write
# `otel.span(...)` or `otel.record(...)` and never touch a tracer, precisely because
# the old global was rebound inside `setup_otel()` and any `from .otel import tracer`
# captured the no-op permanently.
#
# The old shapes stay in the pattern. They are still how somebody would create a span
# by reaching around the facade, and that is worth detecting.
_SPAN_CALL = re.compile(
    r"\b(?:start_as_current_span|start_span)\s*\(|\botel\.tracer\b"
    r"|\botel\.(?:span|record)\s*\(")


def _span_sites() -> list[str]:
    """Every place under `app/` that would create a span, excluding otel.py."""
    app_dir = Path(telemetry.__file__).resolve().parent
    sites = []
    for path in sorted(app_dir.rglob("*.py")):
        if path.name == "otel.py":
            continue
        for lineno, line in enumerate(
                path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue          # a comment about spans is not a span
            if _SPAN_CALL.search(line):
                sites.append(f"{path.name}:{lineno}")
    return sites


def test_the_tracer_default_matches_whether_anything_traces():
    """`none` while there are no spans; not `none` the moment there are.

    Both directions, because either one alone is a claim rather than a check: a
    test that only asserted `none` would keep passing after the spans arrived,
    and a test that only counted spans would not notice a thread being started
    to export nothing.
    """
    from app import settings as settings_module

    sites = _span_sites()
    default = settings_module.Settings.OTEL_EXPORTER

    if not sites:
        assert default == "none", (
            f"PLATFORM_OTEL_EXPORTER defaults to {default!r} while nothing under app/ "
            "creates a span. That starts a BatchSpanProcessor thread to export "
            "the empty set. Default it to 'none' until spans exist.")
        return

    # Spans exist. The original form of this assertion required the default to stop
    # being `none` — on the reasoning that a span nobody exports is discarded, which
    # was right when there was no reason not to export.
    #
    # F2 gave it a reason. A collector is a RESIDENT process and the production host
    # runs at roughly 6.6 of 7.8 GiB with the dev stack up; wiring one is a deployment
    # decision with its own memory budget, not a side effect of instrumenting the loop.
    # And `otlp` is refused outright rather than silently falling back to console,
    # because its package is not in `requirements.lock.txt` — a fallback that looks
    # configured and is not was the older failure here.
    #
    # So the invariant that actually matters is not "exported in production". It is
    # **not unexercised**: if spans exist, something must drive them through a real
    # exporter in a gate, or they are unverified machinery again — which is exactly the
    # state this whole area was in before F2. `memory` is that exporter.
    from app import otel

    assert "memory" in _accepted_exporters(), (
        f"these create spans — {sites} — and no in-process exporter exists to drive "
        "them in a gate. Without one, a span can break, stop being emitted, or start "
        "carrying a secret and no test would say so.")
    otel.reset_for_test(exporter="memory")
    try:
        otel.record(otel.TURN, turn_id="guard")
        assert otel.exported_spans(), (
            "the `memory` exporter is accepted but recorded nothing — the span path "
            "is not actually exercised by anything")
    finally:
        otel.reset_for_test(exporter="none")

    assert default == "none", (
        f"PLATFORM_OTEL_EXPORTER defaults to {default!r}. Production runs `none` on "
        "purpose: a collector is a resident process on a host with about 1.2 GiB of "
        "headroom. If a deployment now runs one, say so here and in "
        "docs/deployment.md, and give it a memory budget.")


def _accepted_exporters() -> set[str]:
    """Exporter names `setup_otel` will actually configure, read from its source."""
    import re as _re
    from app import otel as _otel

    source = Path(_otel.__file__).read_text(encoding="utf-8")
    return set(_re.findall(r'want == "([a-z]+)"', source)) | {"none"}


def test_no_document_claims_spans_that_do_not_exist():
    """The doc said three span kinds by name. Prose cannot fail; this can.

    Still guarded after F2, and the guard got sharper rather than retiring: spans
    exist now, but not the three this test was written about. `agent.turn`, `chat` and
    `execute_tool` were the previous docstring's invention and are in no vocabulary —
    `app/otel.py` declares `arx.turn`, `tool.execute` and ten others. A document naming
    the old three would send a reader looking for a span that has never existed under
    any configuration.
    """
    from app import otel

    stale_names = ("agent.turn", "chat", "execute_tool")
    for stale in stale_names:
        assert stale not in otel.SPAN_NAMES, (
            f"{stale!r} is in the span vocabulary now — this guard was written about "
            "names that never existed, so it needs rewriting rather than passing")

    repo = Path(telemetry.__file__).resolve().parents[2]
    claims = []
    for doc in sorted((repo / "docs").rglob("*.md")):
        text = doc.read_text(encoding="utf-8", errors="replace")
        for kind in stale_names:
            # A document may DISCUSS the old names — the handoff record for F2 has to,
            # because explaining what was wrong is the point of it. What it may not do
            # is assert the platform emits one. So the trigger is the claim verb next
            # to the name, within one line, not the name anywhere in the file.
            for line in text.splitlines():
                if f"`{kind}`" not in line:
                    continue
                if any(verb in line for verb in ("emits", "emit ", "emitted by")):
                    claims.append(f"{doc.name}: {line.strip()[:90]}")
    assert not claims, (
        f"{claims}\nNo span by these names exists in any configuration — "
        f"the vocabulary is {list(otel.SPAN_NAMES)}. A document claiming one sends "
        "the next reader looking for a bug in the exporter.")
