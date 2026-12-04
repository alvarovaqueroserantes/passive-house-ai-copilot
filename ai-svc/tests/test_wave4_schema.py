"""Wave 4 / S1 — the ``jobs`` table, the plan columns, and the fence around a
file path that lives in a database.

Everything here is pinned by MEASUREMENT rather than by prose, because every one
of the three decisions this unit makes has a plausible-looking alternative that
fails silently:

  * ``ON DELETE CASCADE`` on ``jobs.conversation_id`` reads like the obvious
    choice and destroys exactly the property the table exists for. Both rejected
    clauses are executed here, side by side with the one that shipped, so the
    choice is defended by its own evidence and not by a comment.
  * folding the plan into ``carry_json`` reads like one fewer column and is
    erased by the next turn — ``brain._persist_carry`` is a wholesale replace.
    The counterfactual is executed too.
  * ``output_path`` is a FILE PATH IN A DATABASE, which is the shape
    ``app/fs_policy.py`` was built to answer. The fence is asserted from both
    sides: what cannot be CONSTRUCTED, and what the pruner refuses to UNLINK when
    it reads a row it did not write.
"""
from __future__ import annotations

import inspect
import os
import re
import sqlite3
import time

import pytest

from app import brain, conversations as cv, fs_policy, phpp_graph_store
from app.settings import settings

OWNER = "alvaro@example.com"
OTHER = "other@example.com"


@pytest.fixture()
def store():
    """The store, initialised. ``conftest._isolate_state`` has already repointed
    ``settings.DB_PATH`` into this test's ``tmp_path`` and reset ``_conn``."""
    cv.init_db()
    return cv


def _job(store, **kw) -> dict:
    kw.setdefault("name", "warm_graph")
    kw.setdefault("owner", OWNER)
    return store.create_job(**kw)


def _age(store, job_id: str, *, started_days: float, ended_days=None) -> None:
    """Backdate a job. The clock is not touched — the rows are."""
    now = time.time()
    ended = None if ended_days is None else now - ended_days * 86400.0
    store._connect().execute(
        "UPDATE jobs SET started_at = ?, ended_at = ? WHERE id = ?",
        (now - started_days * 86400.0, ended, job_id))
    store._connect().commit()


# ══ A. the table is created by _SCHEMA, and by nothing else ════════════════════

def test_jobs_is_declared_in_the_schema_script_and_named_by_no_migration():
    """The brief's first requirement, checked against the source rather than
    believed. A migration would be the wrong home for three measured reasons —
    the 8th-store AST test, ``conftest``'s 6-entry ``stores`` tuple, and sqlite
    resolving foreign keys at DML time — all recorded at the DDL."""
    assert "CREATE TABLE IF NOT EXISTS jobs" in cv._SCHEMA
    assert "CREATE INDEX IF NOT EXISTS idx_jobs_age ON jobs(started_at)" in cv._SCHEMA
    # CORRECTED to a STATEMENT rather than a substring of the whole script. A bare
    # ``"ON DELETE SET NULL" in cv._SCHEMA`` passed a mutation that flipped the
    # real clause to CASCADE, because the four-line measurement table in the
    # comment above the DDL contains those words too. Measured: the phrase occurs
    # 4 times in this module and exactly ONE of them is executable SQL.
    assert re.search(
        r"^\s*conversation_id\s+TEXT\s+REFERENCES\s+conversations\(id\)\s+"
        r"ON DELETE SET NULL,\s*$", cv._SCHEMA, re.M), cv._SCHEMA
    assert "ON DELETE CASCADE" not in cv._SCHEMA.split("CREATE TABLE IF NOT EXISTS jobs")[1]

    migrations = [(n, f) for n, f in vars(cv).items()
                  if n.startswith("_migrate_") and inspect.isfunction(f)]
    assert len(migrations) >= 5, migrations       # the ones that already existed
    for name, fn in migrations:
        if name == "_migrate_job_columns":
            # Durable jobs add heartbeat/cancellation columns to databases
            # created before this wave. The migration is intentionally additive
            # and is covered by the job-store tests below; it is the one schema
            # migration allowed to mention the jobs table.
            continue
        body = "\n".join(line for line in inspect.getsource(fn).splitlines()
                         if not line.lstrip().startswith("#"))
        # `jobs` may appear in a docstring saying it needs no migration; it may
        # never appear in a statement.
        assert not re.search(r"(TABLE|INTO|FROM|UPDATE)\s+jobs\b", body, re.I), name


def test_the_schema_script_alone_produces_the_table_and_its_only_index(tmp_path):
    """No ``init_db``, no migration, no ``app`` connection helper: the raw script."""
    conn = sqlite3.connect(str(tmp_path / "bare.sqlite3"))
    try:
        conn.executescript(cv._SCHEMA)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(jobs)")]
        assert cols == ["id", "owner", "conversation_id", "name", "args_json",
                        "status", "started_at", "ended_at", "output_path",
                        "exit_detail", "updated_at", "progress_json",
                        "cancel_requested"]
        # CORRECTED against the measurement: ``PRAGMA index_list(jobs)`` returns
        # ``['idx_jobs_age', 'sqlite_autoindex_jobs_1']``. The second is sqlite's
        # implicit index for the ``TEXT PRIMARY KEY`` — not a declaration of ours
        # and not something this unit could remove — so the assertion is over the
        # DECLARED indexes (``origin == 'c'``), which is what the claim is about.
        idx = [r[1] for r in conn.execute("PRAGMA index_list(jobs)")
               if r[3] == "c"]
        # ONE index. The ``(owner, started_at)`` index was measured and rejected:
        # 0.0996 ms against 0.0984 ms on the owner listing at 10,000 rows — inside
        # the noise, because ``idx_jobs_age`` alone removes the ORDER BY's temp
        # b-tree — for +618,496 B. See the comment above the CREATE INDEX.
        assert idx == ["idx_jobs_age"]
        assert [r[2] for r in conn.execute("PRAGMA index_info(idx_jobs_age)")] \
            == ["started_at"]
    finally:
        conn.close()


def test_a_legacy_database_gains_jobs_on_connect_but_the_plan_columns_on_migrate(
        tmp_path, monkeypatch):
    """The split this unit rests on, in one test.

    ``_connect`` runs the whole of ``_SCHEMA`` on every fresh connection, so
    ``CREATE TABLE IF NOT EXISTS jobs`` reaches a legacy database unaided. What a
    script CANNOT do is add a column to a table that already exists — which is
    exactly and only what ``plan_json``/``plan_mode_json`` are, and why they need
    ``_migrate_plan_columns`` while ``jobs`` needs nothing.
    """
    path = tmp_path / "legacy.sqlite3"
    raw = sqlite3.connect(str(path))
    raw.executescript("""
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, design_context TEXT);
        INSERT INTO conversations VALUES ('old1', 'Vieja', 1.0, 2.0, '{}');
    """)
    raw.commit()
    raw.close()

    monkeypatch.setattr(settings, "DB_PATH", str(path))
    monkeypatch.setattr(cv, "_conn", None, raising=False)

    conn = cv._connect()                       # the script only — no init_db
    assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name='jobs'").fetchone() is not None
    conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
    assert "plan_json" not in conv_cols and "plan_mode_json" not in conv_cols

    cv.init_db()
    conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
    assert {"plan_json", "plan_mode_json"} <= conv_cols
    assert cv.get("old1")["title"] == "Vieja"   # and the legacy row is untouched
    cv.init_db()                                # idempotent on the new shape


def test_phpp_graph_store_migrations_are_unchanged():
    """Wave 4 adds nothing to ``phpp_graph_store``. Asserted against a LITERAL so
    the next wave cannot walk in — a length alone would pass a swap."""
    assert phpp_graph_store._MIGRATIONS == (
        ("phpp_imports", "ALTER TABLE phpp_imports ADD COLUMN knowledge_path TEXT"),
    )
    assert len(phpp_graph_store._MIGRATIONS) == 1


# ══ B. the foreign key — the clause the whole table depends on ═════════════════

def test_deleting_the_conversation_leaves_the_job_with_a_null_parent_and_its_owner(
        store):
    """The contract in one sentence: a job OUTLIVES the turn that started it."""
    cid = store.create("T", owner=OWNER)["id"]
    job = _job(store, conversation_id=cid, status=cv.JOB_RUNNING,
               output_suffix=".json")
    assert job["conversation_id"] == cid and job["owner"] == OWNER

    assert store.delete(cid) is True

    after = store.get_job(job["id"])
    assert after is not None, "the job died with its conversation — CASCADE crept in"
    assert after["conversation_id"] is None
    assert after["owner"] == OWNER
    assert after["status"] == cv.JOB_RUNNING
    assert after["output_path"] == job["output_path"]
    # …and it is still findable BY ITS OWNER, which is the whole reason the owner
    # is a column here and not a join: there is nothing left to join to.
    assert [j["id"] for j in store.list_jobs(OWNER)] == [job["id"]]
    assert store.list_jobs(OTHER) == []


@pytest.mark.parametrize("clause,expect", [
    ("ON DELETE CASCADE", "gone"),
    ("ON DELETE SET NULL", "kept"),
    ("", "raises"),
])
def test_the_two_rejected_fk_clauses_are_rejected_by_measurement(tmp_path, clause,
                                                                 expect):
    """Why the DDL says SET NULL, executed rather than asserted in prose.

    Measured on this machine, ``PRAGMA foreign_keys = 1`` (which is what
    ``conversations._connect`` runs — pinned in ``tests/test_sqlite_store.py``):

        CASCADE   -> jobs is []                    the row is GONE
        SET NULL  -> ('j1', None, 'alvaro@example.com', 'running', '/out/j1.json')
        no clause -> IntegrityError: FOREIGN KEY constraint failed

    The third is why the clause may not simply be omitted: ``conversations.delete``
    is a bare ``DELETE FROM conversations``, so a live job would turn
    ``DELETE /conversations/{id}`` into a 500 for every thread that has one.
    """
    conn = sqlite3.connect(str(tmp_path / f"fk.sqlite3"))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.executescript(f"""
        CREATE TABLE conversations(id TEXT PRIMARY KEY);
        CREATE TABLE jobs(
            id TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT '',
            conversation_id TEXT REFERENCES conversations(id) {clause},
            status TEXT NOT NULL);
    """)
    conn.execute("INSERT INTO conversations VALUES ('c1')")
    conn.execute("INSERT INTO jobs VALUES ('j1', ?, 'c1', 'running')", (OWNER,))
    conn.commit()
    try:
        if expect == "raises":
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM conversations WHERE id='c1'")
                conn.commit()
            conn.rollback()
            assert conn.execute("SELECT conversation_id FROM jobs").fetchone()[0] == "c1"
            return
        conn.execute("DELETE FROM conversations WHERE id='c1'")
        conn.commit()
        rows = conn.execute("SELECT id, conversation_id, owner FROM jobs").fetchall()
        if expect == "gone":
            assert rows == []
        else:
            assert [tuple(r) for r in rows] == [("j1", None, OWNER)]
    finally:
        conn.close()


def test_the_store_connection_enforces_foreign_keys_so_set_null_actually_fires(store):
    """SET NULL is inert without ``foreign_keys = 1``. Read back off the live
    connection, not out of the source — the drift ``tests/test_sqlite_store.py``
    exists to catch went undetected in both directions for exactly that reason."""
    assert store._connect().execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        _job(store, conversation_id="no-such-conversation")


def test_a_job_may_have_no_conversation_at_all(store):
    """A loose job is a first-class state, not a missing value — the same ruling
    ``conversations.project_id`` carries."""
    job = _job(store, name="run_backup", conversation_id=None)
    assert job["conversation_id"] is None
    assert store.get_job(job["id"])["conversation_id"] is None


# ══ C. the plan columns — and the fold that would have destroyed them ══════════

def _persisted_plan(store, cid: str) -> None:
    store.set_plan(cid, {"steps": ["evaluate_change", "check_compliance"], "at": 1})
    store.set_plan_mode(cid, {"mode": "long_work", "serialised": True})


def test_a_plan_survives_the_persist_carry_that_would_have_destroyed_it(store):
    """The measured reason ``plan_json`` is a COLUMN.

    ``brain._persist_carry`` builds ``{"pending", "dead_ends", "saved_at"}`` from
    scratch and hands the whole dict to ``set_carry``, which replaces the value.
    ``remember_pending`` runs on EVERY turn, so a plan folded into the carry has a
    lifetime of one turn. Driven through the real ``brain`` call, not a stub.
    """
    brain.forget_conversation()
    cid = store.create("T", owner=OWNER)["id"]
    _persisted_plan(store, cid)

    brain.remember_pending(cid, [{"name": "evaluate_change", "args": {}, "reason": "r"}],
                           cause=brain.CUT_ROUNDS)
    brain.remember_pending(cid, [], "")           # every turn ends with this

    assert store.get_carry(cid)["pending"] is None          # the carry WAS replaced
    assert store.get_plan(cid) == {"steps": ["evaluate_change", "check_compliance"],
                                   "at": 1}                 # …and the plan was not
    assert store.get_plan_mode(cid) == {"mode": "long_work", "serialised": True}


def test_folding_the_plan_into_the_carry_would_have_destroyed_it(store):
    """The counterfactual, executed. This is the alternative design failing."""
    brain.forget_conversation()
    cid = store.create("T", owner=OWNER)["id"]

    carry = dict(store.get_carry(cid))
    carry["plan"] = {"steps": ["evaluate_change"]}           # the fold
    store.set_carry(cid, carry)
    assert store.get_carry(cid)["plan"] == {"steps": ["evaluate_change"]}

    brain.remember_pending(cid, [], "")                      # one ordinary turn
    assert "plan" not in store.get_carry(cid), (
        "set_carry stopped being a wholesale replace — if that is deliberate, this "
        "unit's reason for two extra columns has changed and must be re-argued")


def test_the_plan_and_the_plan_mode_do_not_overwrite_each_other(store):
    """Two columns, split on lifetime: a new plan is not a statement about how
    plans are executed, and must not silently reset it."""
    cid = store.create("T", owner=OWNER)["id"]
    _persisted_plan(store, cid)
    assert store.set_plan(cid, {"steps": ["audit_file"]}) is True
    assert store.get_plan(cid) == {"steps": ["audit_file"]}
    assert store.get_plan_mode(cid) == {"mode": "long_work", "serialised": True}
    assert store.set_plan_mode(cid, {"mode": "interactive"}) is True
    assert store.get_plan(cid) == {"steps": ["audit_file"]}


def test_setting_a_plan_on_a_conversation_that_does_not_exist_says_so(store):
    assert store.set_plan("no-such-conversation", {"a": 1}) is False
    assert store.get_plan("no-such-conversation") == {}


def test_the_plan_accessors_fail_open_on_a_database_without_the_columns(
        tmp_path, monkeypatch, caplog):
    """Same contract as ``get_carry``/``set_carry``: a store that cannot hold a
    plan costs the plan, never the turn."""
    path = tmp_path / "nocols.sqlite3"
    raw = sqlite3.connect(str(path))
    raw.executescript("""
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, design_context TEXT);
        INSERT INTO conversations VALUES ('old1', 'Vieja', 1.0, 2.0, '{}');
    """)
    raw.commit()
    raw.close()
    monkeypatch.setattr(settings, "DB_PATH", str(path))
    monkeypatch.setattr(cv, "_conn", None, raising=False)
    cv._connect()                                  # the script, never the migration

    with caplog.at_level("WARNING"):
        assert cv.get_plan("old1") == {}
        assert cv.set_plan("old1", {"a": 1}) is False
    assert not cv._connect().in_transaction        # the rollback happened


def test_a_plan_column_name_can_never_come_from_a_caller():
    """The column is interpolated into the SQL — a column cannot be bound — so the
    accepted set is closed rather than escaped, the same ruling
    ``sqlite_store.connect`` makes about ``journal_mode``."""
    assert cv._PLAN_COLUMNS == ("plan_json", "plan_mode_json")
    for evil in ("plan_json = 1, title", "carry_json", "plan_json; DROP TABLE jobs"):
        with pytest.raises(ValueError):
            cv._get_plan_column("x", evil)
        with pytest.raises(ValueError):
            cv._set_plan_column("x", evil, {})


# ══ D. output_path — a file path in a database ════════════════════════════════

def test_the_output_path_is_constructed_by_the_store_and_never_supplied():
    """The strongest form of the fence: there is no parameter to attack.

    ``create_job`` takes ``output_suffix``, not a path, and no UPDATE in the module
    touches the column — so a traversal is not rejected, it is inexpressible.
    """
    params = inspect.signature(cv.create_job).parameters
    assert "output_suffix" in params
    assert not any("path" in p for p in params), sorted(params)
    src = inspect.getsource(cv)
    assert re.search(r"UPDATE jobs SET status", src)
    assert not re.search(r"UPDATE jobs SET[^\"']*output_path", src)


@pytest.mark.parametrize("job_id", [
    "", "not-hex", "A" * 32, "0" * 31, "0" * 33, "../" + "0" * 29,
    "0" * 32 + "/../../etc/passwd",
])
def test_a_job_id_that_is_not_32_lowercase_hex_never_reaches_the_filesystem(job_id):
    with pytest.raises(ValueError):
        cv.job_output_path(job_id)


@pytest.mark.parametrize("suffix", [
    "", ".", "..", "/etc/passwd", ".json/../..", ".j" * 9, ".a.b.c",
    ".json\x00.txt",
])
def test_a_suffix_outside_the_closed_set_never_reaches_the_filesystem(suffix):
    with pytest.raises(ValueError):
        cv.job_output_path("0" * 32, suffix=suffix)


@pytest.mark.parametrize("suffix", [".json", ".xlsx", ".json.gz", ".GZ"])
def test_an_accepted_suffix_lands_directly_in_the_root(suffix):
    p = cv.job_output_path("a" * 32, suffix=suffix)
    assert p.parent == cv.jobs_root()
    assert p.name == "a" * 32 + suffix
    assert cv.is_job_output(p) is True


def test_is_job_output_needs_both_halves(tmp_path):
    """The name check constrains only the last component; the path check would
    admit any depth. Either alone is a hole, so both are asserted here."""
    root = cv.jobs_root()
    good = root / ("b" * 32 + ".json")
    assert cv.is_job_output(good) is True
    # right shape, wrong place
    assert cv.is_job_output(tmp_path / ("b" * 32 + ".json")) is False
    assert cv.is_job_output(root / "sub" / ("b" * 32 + ".json")) is False
    assert cv.is_job_output(root / ".." / ("b" * 32 + ".json")) is False
    # right place, wrong shape
    assert cv.is_job_output(root / "anything.json") is False
    assert cv.is_job_output(root / ("b" * 32)) is False
    assert cv.is_job_output(root) is False
    assert cv.is_job_output(None) is False
    assert cv.is_job_output("") is False


def test_is_job_output_goes_through_fs_policy_rather_than_a_fourth_comparison():
    """Windows is case-insensitive and ``C:\\Users`` and ``c:\\users`` are one
    path. ``fs_policy.is_path_under`` already realpaths and normcases; a
    hand-rolled comparison here would be the fourth in this codebase and the third
    pair free to drift."""
    assert "is_path_under" in inspect.getsource(cv.is_job_output)
    root = cv.jobs_root()
    same = root / ("c" * 32 + ".json")
    assert fs_policy.is_path_under(str(same), root) is True
    # CORRECTED. The first version upper-cased the WHOLE path and expected True,
    # which is wrong in a way worth recording: the FILENAME is 32 lowercase hex by
    # construction and ``_JOB_OUTPUT_NAME_RE`` is right to refuse ``C…C.JSON``.
    # Case-insensitivity is a property of the DIRECTORY on Windows, so that is the
    # half re-spelled here — and on a case-sensitive filesystem the two spellings
    # really are different directories, which is why the expectation is
    # platform-dependent rather than the assertion being weakened to `in (True,
    # False)`.
    shouty_dir = os.path.join(str(root).upper(), same.name)
    assert cv.is_job_output(shouty_dir) is (os.name == "nt")


def test_jobs_root_follows_the_database_it_is_named_from(monkeypatch, tmp_path):
    """Derived, not a module constant. That is what makes it honest under test:
    ``conftest._isolate_state`` repoints ``settings.DB_PATH`` for every test, and a
    constant would only move because conftest named it — and conftest is a file
    this unit may not write."""
    # CORRECTED: the first version ended this line in ``or True``, which is an
    # assertion that cannot fail — the exact shape this repository condemns twice
    # in CLAUDE.md. It holds as written: ``_isolate_state`` and this test share one
    # function-scoped ``tmp_path``, and conftest points DB_PATH at
    # ``tmp_path/_arx/arx.sqlite3``. So the outputs are already isolated, and that
    # is the property being asserted rather than a hope.
    assert cv.jobs_root() == tmp_path / "_arx" / cv.JOBS_DIR_NAME
    assert fs_policy.is_path_under(cv.jobs_root(), tmp_path) is True
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "moved" / "x.sqlite3"))
    assert cv.jobs_root() == tmp_path / "moved" / cv.JOBS_DIR_NAME


def test_jobs_root_refuses_a_blank_db_path(monkeypatch):
    """``PLATFORM_DB_PATH=`` in a .env sets the key to ``""`` rather than leaving the
    default — CLAUDE.md records that producing a working connection to an ANONYMOUS
    TEMPORARY DATABASE. ``Path("").parent`` is the cwd, so a fallback would scatter
    outputs into whatever directory the server was started from."""
    monkeypatch.setattr(settings, "DB_PATH", "")
    with pytest.raises(RuntimeError) as exc:
        cv.jobs_root()
    assert "PLATFORM_DB_PATH" in str(exc.value)
    assert cv.is_job_output("anything") is False       # and it still never raises


# ══ E. retention, which ships with the table ══════════════════════════════════

def test_the_sweep_unlinks_the_file_before_it_deletes_the_row(store, monkeypatch):
    """THE ORDER IS THE CONTRACT. The row is the only thing that names the file —
    32 hex characters in a flat directory — so a row deleted first turns its
    output into garbage nobody can attribute. Proven by observing the database
    from inside the unlink, not by reading the source."""
    cid = store.create("T", owner=OWNER)["id"]
    job = _job(store, conversation_id=cid, output_suffix=".json")
    store.jobs_root().mkdir(parents=True, exist_ok=True)
    open(job["output_path"], "w").write("{}")
    store.set_job_status(job["id"], cv.JOB_DONE)
    _age(store, job["id"], started_days=99, ended_days=98)

    seen: list[int] = []
    real_unlink = os.unlink

    def _spy(path):
        seen.append(store._connect().execute(
            "SELECT COUNT(*) FROM jobs WHERE id = ?", (job["id"],)).fetchone()[0])
        return real_unlink(path)

    monkeypatch.setattr(cv.os, "unlink", _spy)
    report = store.prune_jobs()

    assert seen == [1], "the row was already gone when the file was unlinked"
    assert report["jobs"] == 1 and report["files"] == 1
    assert store.get_job(job["id"]) is None
    assert not os.path.exists(job["output_path"])


def test_a_running_job_is_never_pruned_however_old_and_is_counted(store):
    """A ``running`` row past the horizon is not stale, it is a STUCK JOB, and it
    is the only evidence that it is stuck. Counted rather than passed over: a
    register refusing to shrink and a register with nothing to shrink look
    identical from outside."""
    old_running = _job(store, status=cv.JOB_RUNNING)
    old_queued = _job(store, status=cv.JOB_QUEUED, name="run_backup")
    old_done = _job(store, status=cv.JOB_DONE, name="blob_gc")
    for j in (old_running, old_queued, old_done):
        _age(store, j["id"], started_days=400, ended_days=399)

    report = store.prune_jobs()
    assert report["jobs"] == 1
    assert report["skipped_active"] == 2
    assert store.get_job(old_running["id"])["status"] == cv.JOB_RUNNING
    assert store.get_job(old_queued["id"])["status"] == cv.JOB_QUEUED
    assert store.get_job(old_done["id"]) is None


def test_a_failed_unlink_keeps_the_row(store, monkeypatch):
    """MEASURED on this machine: unlinking a file another handle holds open raises
    ``PermissionError [WinError 32]`` and the file survives — the ordinary state of
    a job output something is still reading. Drop the row anyway and that live file
    becomes exactly the orphan the ordering exists to prevent."""
    job = _job(store, output_suffix=".json")
    store.jobs_root().mkdir(parents=True, exist_ok=True)
    open(job["output_path"], "w").write("{}")
    store.set_job_status(job["id"], cv.JOB_FAILED)
    _age(store, job["id"], started_days=99, ended_days=98)

    held = [True]                       # the handle another process is holding
    real_unlink = os.unlink

    def _maybe_locked(path):
        if held[0]:
            raise PermissionError(13, "in use by another process")
        return real_unlink(path)

    monkeypatch.setattr(cv.os, "unlink", _maybe_locked)
    report = store.prune_jobs()

    assert report == {**report, "jobs": 0, "files": 0, "unlink_failed": 1}
    assert store.get_job(job["id"]) is not None, "the file's only name was deleted"
    assert os.path.exists(job["output_path"])

    # …and the next sweep, ONCE THE HANDLE IS GONE, finishes the job.
    #
    # The lock is released with a FLAG and not with ``monkeypatch.undo()``, and
    # the difference is worth recording because the first version used undo and
    # this test caught it: ``monkeypatch`` is one function-scoped instance shared
    # with ``conftest._isolate_state``, so ``undo()`` also restored the production
    # ``settings.DB_PATH`` mid-test. It did not corrupt anything — the store's own
    # ``guard_production_db`` refused, loudly, which is the second defence doing
    # exactly its job — but the sweep it was meant to measure never ran.
    held[0] = False
    assert store.prune_jobs()["jobs"] == 1
    assert not os.path.exists(job["output_path"])


def test_an_output_path_the_store_could_not_have_written_is_neither_unlinked_nor_dropped(
        store, tmp_path):
    """The pruner does not trust its own table. Construction already guarantees the
    path, but a row is a thing a restore or a hand-run UPDATE can put anything in,
    and a pruner that trusts one bad row is an arbitrary-file deleter."""
    victim = tmp_path / "client-workbook.xlsx"
    victim.write_text("PHPP")
    job = _job(store, output_suffix=".json")
    store._connect().execute("UPDATE jobs SET output_path = ?, status = ? WHERE id = ?",
                             (str(victim), cv.JOB_DONE, job["id"]))
    store._connect().commit()
    _age(store, job["id"], started_days=99, ended_days=98)

    report = store.prune_jobs()

    assert victim.exists(), "the sweep unlinked a path outside the job root"
    assert report["jobs"] == 0 and report["files"] == 0
    assert report["unlink_failed"] == 1
    assert store.get_job(job["id"]) is not None, (
        "the row was dropped, destroying the only record of where the bad value "
        "came from")


def test_a_job_that_started_before_the_horizon_but_ended_after_it_is_kept(store):
    """A row being old does not make the JOB old — it is the ENDING retention is
    about. Same whole-unit rule ``_turns_over_age`` applies one table up."""
    long_runner = _job(store, status=cv.JOB_DONE)
    _age(store, long_runner["id"], started_days=99, ended_days=1)
    assert store.prune_jobs()["jobs"] == 0
    assert store.get_job(long_runner["id"]) is not None


def test_a_missing_output_file_is_not_an_error(store):
    """A row pointing at a file that is already gone is the state the unlink-first
    ordering is allowed to leave behind, so the sweep tolerates it by design."""
    job = _job(store, status=cv.JOB_DONE, output_suffix=".json")
    _age(store, job["id"], started_days=99, ended_days=98)
    report = store.prune_jobs()
    assert report["missing"] == 1 and report["files"] == 0 and report["jobs"] == 1
    assert "error" not in report


def test_the_sweep_is_bounded_and_says_when_it_ran_out(store):
    """The worst case has to be a number, not a function of how long the platform
    has been running — the same ruling ``TURN_EVENTS_PRUNE_MAX_TURNS`` carries."""
    ids = []
    for _ in range(5):
        j = _job(store, status=cv.JOB_DONE)
        _age(store, j["id"], started_days=99, ended_days=98)
        ids.append(j["id"])

    first = store.prune_jobs(budget=2)
    assert first["jobs"] == 2 and first["capped"] is True
    second = store.prune_jobs(budget=2)
    assert second["jobs"] == 2 and second["capped"] is True
    third = store.prune_jobs(budget=2)
    assert third["jobs"] == 1 and third["capped"] is False
    assert store.list_jobs() == []


@pytest.mark.parametrize("kwargs", [{"budget": 0}, {"budget": -1},
                                    {"max_age_days": 0}, {"max_age_days": -1}])
def test_the_rules_can_be_turned_off_but_only_out_loud(store, kwargs):
    job = _job(store, status=cv.JOB_DONE)
    _age(store, job["id"], started_days=9999, ended_days=9998)
    assert store.prune_jobs(**kwargs)["jobs"] == 0
    assert store.get_job(job["id"]) is not None


def test_the_sweep_never_raises_and_reports_what_went_wrong(store, monkeypatch):
    """An instrument may not break its subject. ``prune_jobs`` runs from
    ``init_db``, i.e. at boot, so a store that cannot be swept must not be a store
    that cannot be opened.

    The failure is injected at ``_connect`` and not on the connection: measured,
    ``monkeypatch.setattr(conn, "execute", ...)`` raises ``AttributeError:
    'sqlite3.Connection' object attribute 'execute' is read-only``. The stand-in
    also records that ``rollback`` was called — the shared connection is the one
    ``append`` writes a TURN through and may never be handed back mid-transaction.
    """
    rolled: list[bool] = []

    class _Broken:
        def execute(self, *a, **k):
            raise sqlite3.DatabaseError("disk I/O error")

        def rollback(self):
            rolled.append(True)

    monkeypatch.setattr(cv, "_connect", lambda: _Broken())
    report = store.prune_jobs()
    assert report["jobs"] == 0
    assert "DatabaseError" in report["error"]
    assert rolled == [True]


def test_init_db_actually_runs_the_sweep(monkeypatch):
    """A sweep nobody calls is not retention.

    ``turn_events`` shipped its retention with a HANDOFF note asking someone to add
    the startup call, and that note is still unactioned in this same file. So this
    one is wired to a function ``main.py`` already runs at boot — and it is wired
    OUTSIDE ``_lock``, because ``_lock`` is a plain ``threading.Lock`` and
    ``prune_jobs`` takes it. A test that merely returns proves the second half.
    """
    calls: list[dict] = []
    monkeypatch.setattr(cv, "prune_jobs", lambda **kw: calls.append(kw) or {})
    cv.init_db()
    assert calls == [{}]


def test_init_db_does_not_deadlock_on_the_real_sweep():
    """The same thing without the stub: if ``prune_jobs`` were called inside
    ``_lock`` this call would never return."""
    cv.init_db()
    assert cv.list_jobs() == []


# ══ F. the register's own contract ═════════════════════════════════════════════

def test_owner_is_required_and_keyword_only(store):
    """The 2026-08-25 ruling, applied on the way in: a security argument nobody is
    forced to pass is a security argument nineteen routes forgot."""
    sig = inspect.signature(cv.create_job)
    for name in ("name", "owner", "conversation_id", "args", "status",
                 "output_suffix", "job_id"):
        assert sig.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY, name
    assert sig.parameters["owner"].default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        cv.create_job(name="x")


def test_owner_is_normalised_the_same_way_a_conversation_owner_is(store):
    """One person is one owner however they typed their address — the rule
    ``_owner_clause`` already applies on the read side."""
    job = _job(store, owner="  user-a9953a@example.com ")
    assert job["owner"] == OWNER
    assert [j["id"] for j in store.list_jobs(" ALVARO@example.com ")] == [job["id"]]


@pytest.mark.parametrize("status", ["", "Running", "finished", "done ", None])
def test_an_unknown_status_is_refused_on_the_two_paths_that_write_it(store, status):
    """``status`` decides whether ``prune_jobs`` may delete a row, so an unknown
    value would make that row immortal — or, with the membership test written the
    other way round, mortal while it is still running."""
    with pytest.raises(ValueError):
        _job(store, status=status)
    job = _job(store)
    with pytest.raises(ValueError):
        store.set_job_status(job["id"], status)


@pytest.mark.parametrize("status", ["", "Running", "finished", "done "])
def test_an_unknown_status_is_refused_on_the_read_path_too(store, status):
    """``None`` is deliberately NOT in this list, and that is the correction: on
    the read path ``status=None`` is the DEFAULT and means "do not filter", the
    same shape ``owner=None`` carries throughout this module. Refusing it would
    make the documented default raise."""
    _job(store, status=cv.JOB_DONE)
    with pytest.raises(ValueError):
        store.list_jobs(status=status)
    assert len(store.list_jobs(status=None)) == 1


def test_the_status_groups_partition_the_closed_set():
    assert set(cv.JOB_ACTIVE_STATUSES) | set(cv.JOB_TERMINAL_STATUSES) \
        == set(cv.JOB_STATUSES)
    assert not set(cv.JOB_ACTIVE_STATUSES) & set(cv.JOB_TERMINAL_STATUSES)
    assert cv.JOB_STATUSES == ("queued", "running", "done", "failed", "cancelled")


def test_ended_at_is_stamped_by_the_transition_and_not_by_a_caller(store):
    """A field a caller has to remember to set is a field that is only sometimes
    set — the lesson ``usage_json`` taught this file twice. ``ended_at IS NULL`` is
    what the sweep and any operator view read as 'still going'."""
    job = _job(store, status=cv.JOB_RUNNING)
    assert job["ended_at"] is None

    assert store.set_job_status(job["id"], cv.JOB_DONE, exit_detail="ok") is True
    done = store.get_job(job["id"])
    assert done["ended_at"] is not None and done["ended_at"] >= done["started_at"]
    assert done["exit_detail"] == "ok"

    # …and clearing works the same way, on a transition that is ALLOWED: a job
    # that goes queued -> running must not carry a finished timestamp.
    fresh = _job(store, status=cv.JOB_QUEUED)
    store.set_job_status(fresh["id"], cv.JOB_RUNNING)
    assert store.get_job(fresh["id"])["ended_at"] is None

    # THIS HALF CHANGED, DELIBERATELY, AND THE OLD ASSERTION WAS THE HOLE.
    #
    # It used to move the finished job back to `running` and check that
    # `ended_at` was cleared — which passed only because the UPDATE had no
    # precondition, i.e. because a terminal status was not terminal. That is
    # exactly what let `jobs_runner._execute` overwrite a `cancelled` row with
    # `running` and run the body anyway, reporting `done`; reproduced, and now
    # covered by `test_a_job_cancelled_while_queued_never_runs`.
    #
    # The property this test is named for — that `ended_at` is stamped by the
    # transition and never by a caller — is asserted by the two blocks above and
    # does not need a job to be resurrectable to hold.
    assert store.set_job_status(job["id"], cv.JOB_RUNNING) is False
    still = store.get_job(job["id"])
    assert still["status"] == cv.JOB_DONE
    assert still["ended_at"] is not None
    assert store.set_job_status("no-such-job", cv.JOB_DONE) is False


def test_a_job_is_readable_only_by_its_owner_when_an_owner_is_asked_for(store):
    """``owner=None`` does not scope — the internal call, the shape every
    pre-2026-08-23 caller relies on. A string scopes."""
    mine = _job(store, owner=OWNER)
    theirs = _job(store, owner=OTHER, name="run_backup")
    assert store.get_job(mine["id"], OWNER)["id"] == mine["id"]
    assert store.get_job(mine["id"], OTHER) is None
    assert store.get_job(mine["id"]) is not None
    assert {j["id"] for j in store.list_jobs()} == {mine["id"], theirs["id"]}
    assert [j["id"] for j in store.list_jobs(OTHER)] == [theirs["id"]]


def test_list_jobs_answers_the_question_a_serialisation_rule_has_to_ask(store):
    """``get_session`` evicts BEFORE compiling under a one-slot LRU, so a
    background job touching a second workbook makes the live turn silently pay a
    recompile (37.4 s cold, 3.80 s from the disk cache). Enforcing one-at-a-time is
    the runner's job; being able to ASK is this table's."""
    running = _job(store, status=cv.JOB_RUNNING, name="warm_graph")
    _job(store, status=cv.JOB_DONE, name="warm_graph")
    queued = _job(store, status=cv.JOB_QUEUED, name="warm_graph")
    active = store.list_jobs(status=cv.JOB_ACTIVE_STATUSES)
    assert {j["id"] for j in active} == {running["id"], queued["id"]}
    assert [j["id"] for j in store.list_jobs(status=cv.JOB_RUNNING)] == [running["id"]]


def test_jobs_come_back_newest_first_and_bounded(store):
    made = []
    for i in range(4):
        j = _job(store, name=f"j{i}")
        _age(store, j["id"], started_days=10 - i)
        made.append(j["id"])
    assert [j["id"] for j in store.list_jobs()] == list(reversed(made))
    assert len(store.list_jobs(limit=2)) == 2
    assert len(store.list_jobs(limit=0)) == 1        # a limit is never "no limit"


def test_the_stored_row_round_trips(store):
    cid = store.create("T", owner=OWNER)["id"]
    job = _job(store, conversation_id=cid, name="audit_file",
               args={"file_id": "a" * 32, "deep": True}, status=cv.JOB_QUEUED,
               output_suffix=".json.gz")
    again = store.get_job(job["id"])
    assert again == job
    assert again["args"] == {"file_id": "a" * 32, "deep": True}
    assert again["output_path"].endswith(job["id"] + ".json.gz")
    assert store.is_job_output(again["output_path"]) is True


def test_a_job_without_an_output_suffix_names_no_file(store):
    """The honest value for ``run_backup``, whose bytes land in
    ``backup.BACKUP_DIR`` under that module's own retention. A second retention
    policy pointed at somebody else's directory is how one file comes to be deleted
    twice by two owners."""
    job = _job(store, name="run_backup")
    assert job["output_path"] is None
    _age(store, job["id"], started_days=99, ended_days=98)
    store.set_job_status(job["id"], cv.JOB_DONE)
    _age(store, job["id"], started_days=99, ended_days=98)
    report = store.prune_jobs()
    assert report["jobs"] == 1 and report["files"] == 0 and report["missing"] == 0


def test_a_job_needs_a_name(store):
    for bad in ("", "   ", None):
        with pytest.raises(ValueError):
            _job(store, name=bad)


def test_a_supplied_job_id_is_validated_like_a_file_id(store):
    """The same ``^[0-9a-f]{32}$`` the upload registry applies, and for the same
    reason: it becomes part of a filename."""
    good = "f" * 32
    assert _job(store, job_id=good)["id"] == good
    with pytest.raises(ValueError):
        _job(store, job_id="../../etc/passwd")
    with pytest.raises(ValueError):
        _job(store, job_id="F" * 32)
