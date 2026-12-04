#!/usr/bin/env python3
"""Re-own every row from OLD to NEW.  The one step the identity cutover needs.

    ai-svc/.venv/bin/python ai-svc/scripts/remap_owner.py local alvaro@example.com
    ai-svc/.venv/bin/python ai-svc/scripts/remap_owner.py local alvaro@example.com --apply

**The defect this exists to prevent, measured on the live database 2026-08-24:**

    uploads        local 611 · user-3a417b@example.com 2
    conversations  local 371 · user-3a417b@example.com 2
    projects_phpp  local 5

Today ``settings.OWNER_HEADER`` is empty, so ``identity.owner_of`` returns
``settings.DEFAULT_OWNER`` — ``"local"`` — for every request, and those rows are
Alvaro's.  The moment ``PLATFORM_OWNER_HEADER`` names the header the authenticating
proxy injects — ``X-Forwarded-Email`` in ``infra/docker-compose.prod.yml`` —
``owner_of`` returns the Google-verified address instead.  ``conversations._owner_clause``
appends ``AND owner = ?`` to every listing and ``main._uploaded_path`` returns
``None`` when the registered owner differs — so all 371 conversations vanish from
the sidebar, all 5 projects disappear and every workbook 404s.  Nothing is
deleted and nothing logs an error: it is indistinguishable from total data loss,
on the day the platform is first shown to a second person.

**Why this is a separate script and not a flag on ``migrate_uploads_cas.py``.**
That script's entire subject is irreplaceable *bytes*: it hashes 541 MiB of
licensed PHPP workbooks, hard-links blobs and can replace originals, and every
one of its refusals is about not destroying a file.  This one touches no file at
all — it is three ``UPDATE``s inside one transaction — and its risk is a unique
constraint, not a lost workbook.  They also run at different times: the CAS
migration has already been run against production, while this runs once, later,
in the minutes between stopping the service and setting the header.  Folding it
in would mean re-hashing half a gigabyte of irreplaceable files on cutover
morning for no reason, and it would put two different meanings of ``--dry-run``
and two different exit-code vocabularies in one file.  ``migrate_uploads_cas.py``
carries a ``--remap-owner`` argument that does nothing but point here, so an
operator following the review text verbatim lands in the right place.

**What it changes, and how that set was established.**  Every table in the
schema was enumerated with ``PRAGMA table_info``; exactly three of the 20 carry
an ``owner`` column — ``uploads``, ``conversations`` and ``projects_phpp``.  The
script does not hard-code that list: it rediscovers it at runtime from the
database in front of it, prints what it found, and refuses if ``uploads`` or
``conversations`` are missing (that is not this platform's database).  A table
that grows an ``owner`` column later is therefore migrated by the same run
rather than silently skipped.

**Safety, in the order the script applies it:**

* **Dry run is the default.**  Writing requires ``--apply``, and on a terminal
  ``--apply`` additionally requires the operator to type the new owner back.
* **It refuses to run against a database it cannot back up.**  ``--apply`` takes
  a full ``sqlite3.Connection.backup()`` first — which captures the WAL, where a
  plain ``cp`` of the ``.sqlite3`` file would not — verifies the copy with
  ``PRAGMA quick_check`` and by counting its rows, and only then opens a write
  transaction.
* **It refuses while anything else is writing.**  Row counts are read before and
  after the backup; if they moved, another process is live and the run stops.
  Stop the service first.
* **One transaction.**  ``BEGIN IMMEDIATE``, every table, post-verify, then
  ``COMMIT`` — or ``ROLLBACK`` and a non-zero exit if any count disagrees.
* **Unique keys are checked before anything is written.**  ``projects_phpp`` has
  ``UNIQUE(owner, fingerprint)``: if NEW already owns a project with the same
  fingerprint, the ``UPDATE`` would abort the whole transaction.  Every unique
  index covering ``owner`` is discovered the same way the tables are, collisions
  are listed row by row, and the run refuses unless ``--merge-projects`` says
  what to do about them.
* **Idempotent.**  A second run finds no rows under OLD and exits 0 having
  written nothing — including no backup.

Exit codes: 0 success or nothing to do · 1 bad arguments · 2 a precondition
failed (no backup, concurrent writer, corrupt database) · 3 unique-key
collisions and no ``--merge-projects`` · 4 post-verification failed and the
transaction was rolled back · 5 ``--assert-empty`` found rows that should be
gone.
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parent.parent.parent

DEFAULT_DB = REPO / "data" / "arx.sqlite3"

#: The tables this platform is known to scope by owner.  Not the list the script
#: acts on — that is rediscovered from the database — but the list it expects, so
#: a *new* owner-scoped table shows up in the output as something to look at
#: rather than passing unremarked.
KNOWN_OWNER_TABLES = {"uploads", "conversations", "projects_phpp"}

#: Two tables must exist or this is not the Platform database and the run is a typo.
REQUIRED_TABLES = {"uploads", "conversations"}


def normalise(owner: object) -> str:
    """One canonical spelling per person.

    A deliberate two-line copy of ``app.identity.normalise`` rather than an
    import: this script must run against a copy of the database with no venv, no
    ``.env`` and no application on the path.  ``tests/test_upload_dedup.py::
    test_the_remap_normalises_an_owner_exactly_as_identity_does`` asserts the two
    agree, so the copy cannot drift unnoticed.
    """
    return str(owner or "").strip().lower()[:320]


# ── reading the schema ───────────────────────────────────────────────────────

def owner_tables(conn: sqlite3.Connection) -> list[str]:
    """Every table carrying an ``owner`` column, discovered, never assumed."""
    out: list[str] = []
    for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')]
        if any(str(c).lower() == "owner" for c in cols):
            out.append(name)
    return out


def unique_owner_keys(conn: sqlite3.Connection, table: str) -> list[tuple[str, list[str]]]:
    """``(index_name, columns)`` for every UNIQUE index that covers ``owner``.

    These are the constraints an ``UPDATE ... SET owner`` can violate.  Partial
    and expression indexes are skipped rather than guessed at — a column name of
    ``None`` from ``PRAGMA index_info`` means the index is over an expression,
    and this script will not pretend to reason about one.
    """
    keys: list[tuple[str, list[str]]] = []
    for row in conn.execute(f'PRAGMA index_list("{table}")'):
        name, unique, partial = row[1], row[2], (row[4] if len(row) > 4 else 0)
        if not unique or partial:
            continue
        cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{name}")')]
        if any(c is None for c in cols):
            continue
        if any(str(c).lower() == "owner" for c in cols):
            keys.append((str(name), [str(c) for c in cols]))
    return keys


def collisions(conn: sqlite3.Connection, table: str, cols: list[str],
               old: str, new: str) -> list[dict]:
    """Rows under OLD whose key already exists under NEW.

    Only that direction can collide.  Two rows both under OLD that share the
    remaining key columns would already violate the index today, so the database
    guarantees they do not exist.
    """
    others = [c for c in cols if str(c).lower() != "owner"]
    on = " AND ".join(f'a."{c}" IS b."{c}"' for c in others) or "1=1"
    select = ", ".join(f'a."{c}"' for c in others) or "a.rowid"
    sql = (f'SELECT a.rowid AS a_rowid, b.rowid AS b_rowid, {select} FROM "{table}" a '
           f'JOIN "{table}" b ON {on} '
           f'WHERE lower(trim(a."owner")) = ? AND lower(trim(b."owner")) = ?')
    out = []
    for r in conn.execute(sql, (old, new)):
        d = dict(r)
        d["_key"] = {c: d.get(c) for c in others}
        out.append(d)
    return out


def counts(conn: sqlite3.Connection, tables: list[str], old: str, new: str) -> dict:
    """Per-table totals plus the OLD/NEW split, for planning and post-verify."""
    out: dict[str, dict[str, int]] = {}
    for t in tables:
        total = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        n_old = conn.execute(
            f'SELECT COUNT(*) FROM "{t}" WHERE lower(trim("owner")) = ?', (old,)).fetchone()[0]
        n_new = conn.execute(
            f'SELECT COUNT(*) FROM "{t}" WHERE lower(trim("owner")) = ?', (new,)).fetchone()[0]
        out[t] = {"total": total, "old": n_old, "new": n_new}
    return out


def spellings(conn: sqlite3.Connection, table: str, old: str) -> list[str]:
    """The raw ``owner`` strings that normalise to OLD, so a run that catches
    ``"Local "`` as well as ``"local"`` says so instead of quietly widening."""
    return [r[0] for r in conn.execute(
        f'SELECT DISTINCT "owner" FROM "{table}" WHERE lower(trim("owner")) = ?', (old,))]


# ── connecting ───────────────────────────────────────────────────────────────

def connect_ro(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def connect_rw(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def make_backup(db: Path, dest: Path) -> None:
    """A real backup, WAL included.

    ``cp arx.sqlite3 arx.bak`` is the wrong instrument here: the live database
    runs in WAL mode and 230 KB of committed rows were sitting in the ``-wal``
    file when this was written.  ``Connection.backup`` produces a single
    consistent file with those pages applied.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = connect_ro(db)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def check_backup(dest: Path, expect: dict, tables: list[str], old: str, new: str) -> list[str]:
    """Open the backup and prove it is a database holding the same rows."""
    problems: list[str] = []
    conn = connect_ro(dest)
    try:
        qc = conn.execute("PRAGMA quick_check(50)").fetchone()[0]
        if str(qc).lower() != "ok":
            problems.append(f"quick_check said {qc!r}")
        got = counts(conn, tables, old, new)
        for t in tables:
            if got.get(t) != expect.get(t):
                problems.append(f"{t}: backup {got.get(t)} != source {expect.get(t)}")
    except sqlite3.DatabaseError as exc:
        problems.append(f"the backup does not open as a database: {exc}")
    finally:
        conn.close()
    return problems


# ── merging a project collision ──────────────────────────────────────────────

def merge_projects(conn: sqlite3.Connection, pairs: list[tuple[str, str]]) -> dict:
    """Fold each loser project into its winner, then delete the loser row.

    A collision on ``UNIQUE(owner, fingerprint)`` means NEW already has a project
    standing on exactly the same set of workbooks — the fingerprint is the sha256
    of the members' content hashes (``phpp_projects.fingerprint_of``), so it is
    the same building, reached twice.  Merging is therefore the meaning-preserving
    answer and deleting either side is not.

    Foreign keys are deliberately left OFF for this connection: ``project_files``
    declares ``ON DELETE CASCADE`` and the point of the first two statements is
    to move those rows rather than lose them, so the cleanup is written out
    explicitly instead of riding a cascade whose order is implicit.
    """
    moved_files = moved_convs = dropped_files = 0
    for loser, winner in pairs:
        cur = conn.execute(
            "UPDATE OR IGNORE project_files SET project_id = ? WHERE project_id = ?",
            (winner, loser))
        moved_files += cur.rowcount or 0
        # Whatever OR IGNORE refused is a (project, file) the winner already has.
        cur = conn.execute("DELETE FROM project_files WHERE project_id = ?", (loser,))
        dropped_files += cur.rowcount or 0
        cur = conn.execute(
            "UPDATE conversations SET project_id = ? WHERE project_id = ?", (winner, loser))
        moved_convs += cur.rowcount or 0
        conn.execute(
            "UPDATE projects_phpp SET updated_at = max(updated_at, "
            "COALESCE((SELECT updated_at FROM projects_phpp WHERE id = ?), 0)) "
            "WHERE id = ?", (loser, winner))
        conn.execute("DELETE FROM projects_phpp WHERE id = ?", (loser,))
    return {"projects_merged": len(pairs), "files_moved": moved_files,
            "files_already_present": dropped_files, "conversations_repointed": moved_convs}


# ── the driver ───────────────────────────────────────────────────────────────

def _report(conn: sqlite3.Connection, tables: list[str]) -> None:
    print("\ncurrent ownership")
    for t in tables:
        rows = list(conn.execute(
            f'SELECT "owner", COUNT(*) AS n FROM "{t}" GROUP BY "owner" ORDER BY n DESC'))
        detail = " · ".join(f"{r['owner']!r} {r['n']}" for r in rows) or "(empty)"
        print(f"  {t:16s} {detail}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Re-own every row from OLD to NEW at the identity cutover.")
    ap.add_argument("old", nargs="?", default=None,
                    help="the owner rows carry today (on this machine: local)")
    ap.add_argument("new", nargs="?", default=None,
                    help="the owner they must carry once PLATFORM_OWNER_HEADER is set")
    ap.add_argument("--db", default=str(DEFAULT_DB), help=f"default: {DEFAULT_DB}")
    ap.add_argument("--apply", action="store_true",
                    help="actually write; without it this is a dry run")
    ap.add_argument("--yes", action="store_true",
                    help="skip the typed confirmation (for scripted cutovers)")
    ap.add_argument("--backup", default="",
                    help="where to write the pre-change backup "
                         "(default: <db>.pre-remap-<timestamp>.bak)")
    ap.add_argument("--merge-projects", action="store_true",
                    help="on a UNIQUE(owner, fingerprint) collision, fold the OLD "
                         "project into the NEW one instead of refusing")
    ap.add_argument("--report", action="store_true",
                    help="print the ownership of every owner-scoped table and exit")
    ap.add_argument("--assert-empty", default=None, metavar="OWNER",
                    help="exit 5 if any row still carries OWNER; writes nothing")
    args = ap.parse_args(argv)

    db = Path(args.db).resolve()
    if not db.is_file():
        print(f"no such database: {db}", file=sys.stderr)
        return 1

    ro = connect_ro(db)
    try:
        tables = owner_tables(ro)
        missing = REQUIRED_TABLES - set(tables)
        if missing:
            print(f"{db} has no owner-scoped {', '.join(sorted(missing))} -- this is not "
                  f"the Platform database, or the app has never run against it.", file=sys.stderr)
            return 1

        if args.report:
            print(f"db: {db}")
            print(f"owner-scoped tables: {', '.join(tables)}")
            _report(ro, tables)
            return 0

        if args.assert_empty is not None:
            who = normalise(args.assert_empty)
            left = {t: ro.execute(
                f'SELECT COUNT(*) FROM "{t}" WHERE lower(trim("owner")) = ?',
                (who,)).fetchone()[0] for t in tables}
            total = sum(left.values())
            if total:
                print(f"{total} row(s) still owned by {who!r}: "
                      + " · ".join(f"{t} {n}" for t, n in left.items() if n), file=sys.stderr)
                return 5
            print(f"no row is owned by {who!r} -- the remap is complete.")
            return 0

        if args.old is None or args.new is None:
            ap.error("OLD and NEW are required (or use --report / --assert-empty)")

        old, new = normalise(args.old), normalise(args.new)
        if not new:
            print("NEW is empty after normalisation; refusing to un-own every row.",
                  file=sys.stderr)
            return 1
        if new == old:
            print(f"OLD and NEW are the same owner ({new!r}) -- nothing to do.")
            return 0
        if new == "anonymous":
            print("refusing: 'anonymous' is the bucket for a request the platform could "
                  "not attribute (identity.ANONYMOUS). Moving real data into it makes it "
                  "readable by every unattributed caller at once.", file=sys.stderr)
            return 1
        if any(ch.isspace() for ch in new):
            print(f"refusing: {new!r} contains whitespace, so no header value will ever "
                  f"normalise to it and the rows would be reachable by nobody.",
                  file=sys.stderr)
            return 1
        if str(args.new) != new:
            print(f"note: NEW normalises to {new!r} (identity.normalise lower-cases and "
                  f"trims, so one person is one owner however they typed it)")

        print(f"db     : {db}")
        print(f"tables : {', '.join(tables)}"
              + ("" if set(tables) <= KNOWN_OWNER_TABLES
                 else f"   [NEW since this script was written: "
                      f"{', '.join(sorted(set(tables) - KNOWN_OWNER_TABLES))}]"))
        print(f"remap  : {old!r} -> {new!r}"
              + ("" if args.apply else "   [DRY RUN — nothing will be written]"))

        before = counts(ro, tables, old, new)
        moving = sum(before[t]["old"] for t in tables)
        print("\nrows that would change")
        for t in tables:
            raw = spellings(ro, t, old)
            extra = ("" if raw in ([old], []) else f"   (spellings on disk: {raw})")
            print(f"  {t:16s} {before[t]['old']:6d} of {before[t]['total']:6d}"
                  f"   ({before[t]['new']} already {new!r}){extra}")
        if not moving:
            print(f"\nno row carries {old!r}. Nothing to do -- this run wrote nothing, "
                  f"not even a backup.")
            return 0

        # ── unique keys ──
        pairs: list[tuple[str, str]] = []
        blocking = 0
        for t in tables:
            for iname, cols in unique_owner_keys(ro, t):
                hits = collisions(ro, t, cols, old, new)
                if not hits:
                    continue
                print(f"\n!! {len(hits)} collision(s) on {t}.{iname} ({', '.join(cols)})")
                for h in hits[:20]:
                    print(f"     {h['_key']}")
                if t == "projects_phpp" and args.merge_projects:
                    ids = {r["rowid"]: r["id"] for r in ro.execute(
                        'SELECT rowid, id FROM projects_phpp')}
                    for h in hits:
                        pairs.append((ids[h["a_rowid"]], ids[h["b_rowid"]]))
                else:
                    blocking += len(hits)
        if blocking:
            print(f"\nrefusing: {blocking} row(s) would violate a unique key. "
                  f"For projects_phpp this means {new!r} already has a project built on "
                  f"the same workbooks; pass --merge-projects to fold the old one into "
                  f"it. For any other table, decide deliberately — this script will not "
                  f"guess which row survives.", file=sys.stderr)
            return 3
        if pairs:
            print(f"\n--merge-projects: {len(pairs)} project(s) will be folded into the "
                  f"existing {new!r} project of the same fingerprint.")

        if not args.apply:
            print(f"\nDRY RUN. {moving} row(s) would be re-owned. Re-run with --apply "
                  f"(after stopping the service) to make the change.")
            return 0
    finally:
        ro.close()

    # ── confirmation ──
    if not args.yes and sys.stdin.isatty():
        print(f"\nType the new owner to confirm ({new}), or anything else to abort:")
        try:
            typed = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            typed = ""
        if normalise(typed) != new:
            print("aborted; nothing was written.")
            return 1

    # ── backup, and the refusal to proceed without one ──
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = Path(args.backup) if args.backup else db.with_name(f"{db.name}.pre-remap-{stamp}.bak")
    need = db.stat().st_size
    free = shutil.disk_usage(str(backup.parent if backup.parent.exists() else db.parent)).free
    if free < need * 6 // 5:
        print(f"refusing: the backup needs about {need / 1e6:.0f} MB and only "
              f"{free / 1e6:.0f} MB is free.", file=sys.stderr)
        return 2
    print(f"\nbackup -> {backup}")
    try:
        make_backup(db, backup)
    except (sqlite3.Error, OSError) as exc:
        print(f"refusing: could not back up the database ({type(exc).__name__}: {exc}). "
              f"Nothing was changed.", file=sys.stderr)
        return 2

    ro = connect_ro(db)
    try:
        after_backup = counts(ro, tables, old, new)
    finally:
        ro.close()
    if after_backup != before:
        print("refusing: the row counts moved while the backup was being taken, so "
              "another process is writing to this database. Stop the backend and "
              "run this again — on the VPS that is `docker compose -f "
              "infra/docker-compose.prod.yml --env-file infra/.env.prod stop "
              "backend` (see docs/deployment.md); locally, stop the uvicorn "
              "process serving this database.\n"
              f"  before: {before}\n  after : {after_backup}", file=sys.stderr)
        return 2
    problems = check_backup(backup, before, tables, old, new)
    if problems:
        print("refusing: the backup did not verify -- " + "; ".join(problems)
              + "\nNothing was changed.", file=sys.stderr)
        return 2
    print(f"  verified: {backup.stat().st_size / 1e6:.1f} MB, quick_check ok, "
          f"row counts match")

    # ── the transaction ──
    conn = connect_rw(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        print(f"refusing: could not take the write lock ({exc}) -- something else is "
              f"using the database. Stop the service and run this again.", file=sys.stderr)
        conn.close()
        return 2
    try:
        merged = merge_projects(conn, pairs) if pairs else {}
        changed: dict[str, int] = {}
        for t in tables:
            cur = conn.execute(
                f'UPDATE "{t}" SET "owner" = ? WHERE lower(trim("owner")) = ?', (new, old))
            changed[t] = cur.rowcount or 0

        # ── post-verify, still inside the transaction ──
        after = counts(conn, tables, old, new)
        failures: list[str] = []
        lost_projects = len(pairs)
        for t in tables:
            exp_total = before[t]["total"] - (lost_projects if t == "projects_phpp" else 0)
            exp_new = before[t]["new"] + before[t]["old"] - (
                lost_projects if t == "projects_phpp" else 0)
            if after[t]["old"] != 0:
                failures.append(f"{t}: {after[t]['old']} row(s) still owned by {old!r}")
            if after[t]["total"] != exp_total:
                failures.append(f"{t}: {after[t]['total']} rows, expected {exp_total}")
            if after[t]["new"] != exp_new:
                failures.append(f"{t}: {after[t]['new']} owned by {new!r}, expected {exp_new}")
        if failures:
            conn.execute("ROLLBACK")
            print("\npost-verification FAILED -- the transaction was rolled back and the "
                  "database is exactly as it was:", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            print(f"The backup at {backup} is still there.", file=sys.stderr)
            return 4
        conn.execute("COMMIT")
    except Exception as exc:  # noqa: BLE001 — any failure must leave the rows alone
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        print(f"\n{type(exc).__name__}: {exc}\nRolled back; nothing changed. "
              f"Backup: {backup}", file=sys.stderr)
        return 4
    finally:
        conn.close()

    print("\nre-owned")
    for t in tables:
        print(f"  {t:16s} {changed[t]:6d} row(s)")
    if merged:
        print(f"  merged: {merged}")

    ro = connect_ro(db)
    try:
        _report(ro, tables)
    finally:
        ro.close()
    print(f"\nDone. Backup kept at {backup} -- delete it once the platform has been "
          f"opened under {new!r} and the sidebar shows the conversations.")
    return 0


if __name__ == "__main__":
    # THE SCRIPT MUST NOT DIE ON ITS OWN PROGRESS LINE.
    #
    # This file prints U+2192 (the remap arrow, twice) and its prose carries em
    # dashes and box-drawing characters throughout. Python picks the stream encoding
    # from the locale, so on a Windows console or through a subprocess pipe that is
    # cp1252 — and `print(f"remap  : {old!r} → {new!r}")` raises UnicodeEncodeError
    # and exits non-zero. Measured on the developer machine 2026-08-27: seven tests
    # that shell out to this script failed on the return code alone.
    #
    # That is not a cosmetic defect. CLAUDE.md requires this script to be run BEFORE
    # an identity header is switched on during a restore, and a cutover tool that
    # aborts halfway through printing what it did — after the transaction, before the
    # operator can read it — is worse than one that never ran. It is also the exact
    # failure mode where an operator cannot tell "it crashed" from "it did nothing".
    #
    # stderr is reconfigured too, deliberately: a traceback quotes source lines, and
    # this file's source is full of em dashes, so an unrelated error would ALSO die on
    # cp1252 and take its own diagnosis with it. Neither touches the SQLite path —
    # `errors="replace"` applies to the two text streams and nothing else.
    import sys as _sys

    for _stream in (_sys.stdout, _sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            # Not a reconfigurable TextIOWrapper (a redirect, a captured buffer).
            # Printing is not this script's job; refusing to run because it could not
            # tune its own console would be.
            pass

    raise SystemExit(main())
