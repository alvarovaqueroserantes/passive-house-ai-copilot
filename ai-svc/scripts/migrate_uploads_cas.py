#!/usr/bin/env python3
"""Move an existing upload directory onto content-addressed storage.

    ai-svc/.venv/bin/python ai-svc/scripts/migrate_uploads_cas.py \
        --root ai-svc/data/uploads --db data/arx.sqlite3 \
        --adopt-owner local [--dry-run] [--reclaim]

**What it is migrating away from.**  Measured on this machine, 2026-08-24:
``ai-svc/data/uploads`` held 89 files totalling 541.3 MiB over 24 distinct
sha256 — 34 byte-identical copies of one 9.63 MiB PHPP workbook and 20 of
another.  526 rows in ``uploads``, of which 128 carried a ``content_sha`` and
398 did not; 505 pointed at files that are gone and 68 files had no row at all.

**Why it is safe to run against those files, which are irreplaceable.**  Some of
them are Alvaro's licensed PHPP workbooks and the only copy outside the backup.
So:

* **Nothing is copied and nothing is read twice to make a blob.**  A blob is
  created by ``os.link`` from an original: the same inode under a second name.
  Zero bytes written, zero bytes freed, and at that instant the blob and the
  original are provably the same data because they *are* the same data.
* **Phase 1 never modifies an original.**  It creates blobs and fills in
  registry columns.  Both are additive; a run that stops here has changed
  nothing a rollback would have to undo.
* **Phase 2 re-hashes every blob in full and then resolves every file_id the
  way the application does**, and compares against the sha computed from the
  source in this same run — never against a value read back out of the database,
  which would only prove the database agrees with itself.
* **Phase 3 (``--reclaim``) is the only step that frees anything**, it runs only
  when every Phase-2 check passed, and its unit of work is: link the verified
  blob to a temporary name, **re-hash that link**, then ``os.replace`` it over
  the original.  ``os.replace`` is atomic, so the original's name never refers to
  nothing.  Its old inode loses its last link and the bytes are reclaimed.
* **A blob that fails verification is quarantined, never deleted**, and a run in
  which any blob had to be quarantined refuses to reclaim at all — a store that
  produced one bad blob is not a store to start replacing originals with in the
  same breath.  Fix it, re-run, reclaim then.
* **No row is ever deleted.**  The 505 orphan rows are history and stay; they
  resolve to 404 exactly as they do today.  Deleting them is a separate decision
  for someone to take deliberately, after the test suite stops manufacturing
  more of them.

Idempotent throughout: Phase 1 skips a blob that verifies, registry writes are
INSERT OR IGNORE plus conditional UPDATEs of blank columns only, and Phase 3
skips an original that is already the blob's inode.  Running it twice is a
no-op that re-verifies everything.

**What this script does NOT do: change who owns anything.**  ``--adopt-owner``
names the owner for files that have *no* registry row; it never rewrites a row
that already has one.  Re-owning existing rows at the identity cutover — the
step that stops 611 uploads, 371 conversations and 5 projects from disappearing
the moment ``PLATFORM_OWNER_HEADER`` is set — is ``scripts/remap_owner.py``, a
separate script because it touches no file and its whole risk is a unique
constraint rather than an irreplaceable workbook.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
AI_SVC = HERE.parent.parent
REPO = AI_SVC.parent
sys.path.insert(0, str(AI_SVC))

from app import uploads_store  # noqa: E402

import sqlite3  # noqa: E402

LEGACY_NAME = re.compile(r"^([0-9a-f]{32})_(.+)$")

SKIP_DIRS = {uploads_store.BLOBS_DIRNAME, uploads_store.INCOMING_DIRNAME,
             uploads_store.QUARANTINE_DIRNAME, "chunks", ".migration", ".retired"}


def human(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MiB"


# ── phase 0: survey ──────────────────────────────────────────────────────────

def survey(root: Path) -> list[dict]:
    """Every legacy ``{file_id}_{filename}`` at the top level, hashed.

    A name that does not match is reported and skipped, never guessed at.  A
    name that IS a sha is a blob that has escaped its directory and is likewise
    left alone rather than re-ingested under a fabricated file_id.
    """
    out: list[dict] = []
    unmatched: list[str] = []
    for p in sorted(root.iterdir()):
        if p.is_dir() or p.name in SKIP_DIRS:
            continue
        if not p.is_file():
            continue
        if uploads_store.is_sha(p.name):
            continue
        m = LEGACY_NAME.match(p.name)
        if not m:
            unmatched.append(p.name)
            continue
        st = p.stat()
        out.append({
            "name": p.name,
            "path": str(p),
            "file_id": m.group(1),
            "filename": m.group(2),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "ino": st.st_ino,
            "sha": uploads_store.sha256_path(p),
        })
    if unmatched:
        print(f"  ! {len(unmatched)} name(s) do not look like an upload and are "
              f"skipped: {unmatched[:5]}")
    return sorted(out, key=lambda e: e["size"])


# ── the registry ─────────────────────────────────────────────────────────────

def connect(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def ensure_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(uploads)")}
    if not cols:
        raise SystemExit("this database has no `uploads` table — run the app once first")
    if "content_sha" not in cols:
        conn.execute("ALTER TABLE uploads ADD COLUMN content_sha TEXT NOT NULL DEFAULT ''")
    if "size_bytes" not in cols:
        conn.execute("ALTER TABLE uploads ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")
    conn.commit()


def registry(conn: sqlite3.Connection) -> dict[str, dict]:
    return {r["file_id"]: dict(r) for r in conn.execute("SELECT * FROM uploads")}


# ── phase 1: ingest ──────────────────────────────────────────────────────────

def ingest(root: Path, entries: list[dict], conn: sqlite3.Connection,
           owner: str, dry_run: bool) -> dict:
    made, skipped, quarantined, conflicts = 0, 0, 0, []
    rows = registry(conn)
    now = time.time()
    # Under --dry-run no blob is ever created, so `blob.is_file()` would answer
    # False for all 34 copies of one workbook and the report would claim 89 writes
    # where 24 will happen.  A dry run that misstates the work is worse than none.
    pretend: set[str] = set()
    for e in entries:
        sha, src = e["sha"], Path(e["path"])
        blob = uploads_store.blob_path(root, sha)
        if dry_run:
            if sha in pretend:
                skipped += 1
            else:
                pretend.add(sha)
                made += 1
            continue
        if blob.is_file():
            if uploads_store.verify(root, sha, expect_size=e["size"]):
                skipped += 1
            else:
                print(f"  ! blob {sha[:12]} FAILED verification -- quarantining it "
                      f"and re-ingesting from {e['name']}")
                if not dry_run:
                    uploads_store.quarantine(root, sha)
                    uploads_store.put_file(root, src, sha)
                quarantined += 1
                made += 1
        else:
            if not dry_run:
                uploads_store.put_file(root, src, sha)
                if not uploads_store.verify(root, sha, expect_size=e["size"]):
                    raise SystemExit(
                        f"FATAL: blob {sha[:12]} does not verify immediately after "
                        f"being written from {e['name']} — stopping before anything "
                        f"else is touched")
            made += 1

        if dry_run:
            continue
        row = rows.get(e["file_id"])
        if row is None:
            conn.execute(
                "INSERT OR IGNORE INTO uploads(file_id, owner, filename, created_at, "
                "content_sha, size_bytes) VALUES (?,?,?,?,?,?)",
                (e["file_id"], owner, e["filename"], e["mtime"] or now, sha, e["size"]))
        else:
            have = str(row.get("content_sha") or "").strip().lower()
            if have and have != sha:
                # The row says these bytes are something else.  Do not touch it;
                # let Phase 2 fail loudly.  Measured on this machine: 0 rows.
                conflicts.append({"file_id": e["file_id"], "row_sha": have, "disk_sha": sha})
                continue
            conn.execute(
                "UPDATE uploads SET content_sha = ? WHERE file_id = ? "
                "AND (content_sha IS NULL OR content_sha = '')", (sha, e["file_id"]))
            conn.execute(
                "UPDATE uploads SET size_bytes = ? WHERE file_id = ? "
                "AND (size_bytes IS NULL OR size_bytes = 0)", (e["size"], e["file_id"]))
    if not dry_run:
        conn.commit()
    return {"blobs_written": made, "blobs_already_present": skipped,
            "quarantined": quarantined, "sha_conflicts": conflicts}


# ── phase 2: verify ──────────────────────────────────────────────────────────

def resolve_like_the_app(root: Path, file_id: str, row: dict | None) -> Path | None:
    """``main._uploaded_path`` without the identity layer.

    Deliberately a re-implementation of the *resolution* and not a call into it:
    the route needs a FastAPI request to name an owner, and this script must be
    runnable against a copy of the tree with no app running.  It is the same two
    steps in the same order — the visible name first, the registry's sha second.
    """
    match = next(iter(root.glob(f"{file_id}_*")), None)
    if match is not None:
        return match
    if row and row.get("content_sha") and row.get("filename"):
        return uploads_store.materialise(root, file_id, str(row["filename"]),
                                         str(row["content_sha"]))
    return None


def verify_all(root: Path, entries: list[dict], conn: sqlite3.Connection) -> list[str]:
    """Four checks per source file.  Returns the failures, empty when clean.

    Check 4 is the one that matters.  Checks 1-3 prove a file was copied; check 4
    proves the system can still FIND it.  A migration that passes 1-3 and fails 4
    has lost the data as surely as if it had deleted it.
    """
    failures: list[str] = []
    rows = registry(conn)
    for e in entries:
        sha, fid = e["sha"], e["file_id"]
        blob = uploads_store.blob_path(root, sha)
        try:
            if blob.stat().st_size != e["size"]:
                failures.append(f"{e['name']}: blob size {blob.stat().st_size} != {e['size']}")
                continue
        except OSError:
            failures.append(f"{e['name']}: blob {sha[:12]} is missing")
            continue
        if uploads_store.sha256_path(blob) != sha:
            failures.append(f"{e['name']}: blob {sha[:12]} does not re-hash to its own name")
            continue
        row = rows.get(fid)
        if row is None:
            failures.append(f"{e['name']}: no registry row")
            continue
        if str(row.get("content_sha") or "") != sha:
            failures.append(f"{e['name']}: row sha {str(row.get('content_sha'))[:12]} != {sha[:12]}")
            continue
        if int(row.get("size_bytes") or 0) != e["size"]:
            failures.append(f"{e['name']}: row size {row.get('size_bytes')} != {e['size']}")
            continue
        resolved = resolve_like_the_app(root, fid, row)
        if resolved is None:
            failures.append(f"{e['name']}: the read path resolves to nothing")
            continue
        if uploads_store.sha256_path(resolved) != sha:
            failures.append(f"{e['name']}: the read path returns the WRONG BYTES")
    return failures


# ── phase 3: reclaim ─────────────────────────────────────────────────────────

def reclaim(root: Path, entries: list[dict], dry_run: bool) -> dict:
    """Point each original at its verified blob, freeing its own copy.

    link → re-hash the link → atomic replace.  The original's name is never
    absent, not for an instant, and the bytes it names are re-verified after the
    link is made rather than trusted from three steps ago.
    """
    relinked, already, freed = 0, 0, 0
    for e in entries:
        src = Path(e["path"])
        blob = uploads_store.blob_path(root, e["sha"])
        if not src.exists():
            continue
        if src.stat().st_ino == blob.stat().st_ino:
            already += 1
            continue
        if dry_run:
            relinked += 1
            freed += e["size"]
            continue
        tmp = uploads_store.incoming(root, suffix=".relink")
        tmp.unlink(missing_ok=True)
        os.link(blob, tmp)
        if uploads_store.sha256_path(tmp) != e["sha"]:
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"FATAL: the link for {e['name']} does not hash to "
                             f"{e['sha'][:12]} — the original is untouched")
        os.replace(tmp, src)
        relinked += 1
        freed += e["size"]
    return {"relinked": relinked, "already_shared": already, "bytes_freed": freed}


# ── driver ───────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(AI_SVC / "data" / "uploads"),
                    help="the upload directory (default: ai-svc/data/uploads)")
    ap.add_argument("--db", default=str(REPO / "data" / "arx.sqlite3"),
                    help="the SQLite database holding `uploads`")
    ap.add_argument("--adopt-owner", default="",
                    help="owner for files that have no registry row")
    ap.add_argument("--dry-run", action="store_true",
                    help="survey and report; write nothing at all")
    ap.add_argument("--reclaim", action="store_true",
                    help="phase 3: replace each original with a link to its verified blob")
    ap.add_argument("--manifest", default="",
                    help="write the survey to this JSONL path")
    # Present only to catch an operator following the review text verbatim: the
    # reviews asked for `--remap-owner OLD NEW` and named this file. Answering
    # "unrecognized argument" would send them looking for a script they would
    # not find, so the flag exists and points at the right one.
    ap.add_argument("--remap-owner", nargs=2, metavar=("OLD", "NEW"), default=None,
                    help="not here — see scripts/remap_owner.py")
    args = ap.parse_args(argv)

    if args.remap_owner:
        print("re-owning rows is `scripts/remap_owner.py`, not this script:\n"
              f"    {Path(__file__).resolve().parent / 'remap_owner.py'} "
              f"{args.remap_owner[0]} {args.remap_owner[1]}\n"
              "It is separate because it touches no file at all, and this one "
              "re-hashes half a gigabyte of irreplaceable workbooks.", file=sys.stderr)
        return 2

    root = Path(args.root).resolve()
    db = Path(args.db).resolve()
    if not root.is_dir():
        print(f"no such upload directory: {root}", file=sys.stderr)
        return 1
    if not db.is_file():
        print(f"no such database: {db}", file=sys.stderr)
        return 1

    owner = str(args.adopt_owner or "").strip().lower()
    header = os.environ.get("PLATFORM_OWNER_HEADER", "").strip()
    if header and not owner:
        print(f"refusing to run: PLATFORM_OWNER_HEADER is set to {header!r}, so `owner` is "
              f"an email address and the default 'local' would match nobody — the "
              f"files with no registry row would become readable by no one.\n"
              f"Pass --adopt-owner <the address that uploaded them>.", file=sys.stderr)
        return 2
    owner = owner or "local"

    print(f"root : {root}")
    print(f"db   : {db}")
    print(f"owner: {owner}{'   [DRY RUN -- nothing will be written]' if args.dry_run else ''}")

    # ── phase 0 ──
    print("\n[0] survey")
    before = uploads_store.disk_usage(root)
    entries = survey(root)
    shas = {e["sha"] for e in entries}
    unique_bytes = sum(next(e["size"] for e in entries if e["sha"] == s) for s in shas)
    print(f"  {len(entries)} file(s) · {len(shas)} distinct sha256")
    print(f"  {human(before['apparent_bytes'])} apparent · "
          f"{human(before['actual_bytes'])} on disk now · "
          f"{human(unique_bytes)} once deduplicated")
    conn = connect(db)
    ensure_columns(conn)
    rows = registry(conn)
    have_row = sum(1 for e in entries if e["file_id"] in rows)
    blank = sum(1 for e in entries
                if e["file_id"] in rows and not (rows[e["file_id"]].get("content_sha") or ""))
    on_disk = {e["file_id"] for e in entries}
    print(f"  registry: {len(rows)} row(s) · {have_row} match a file on disk · "
          f"{len(entries) - have_row} file(s) have no row · "
          f"{blank} row(s) carry no sha · "
          f"{sum(1 for f in rows if f not in on_disk)} orphan row(s) (left alone)")
    if args.manifest:
        mp = Path(args.manifest)
        mp.parent.mkdir(parents=True, exist_ok=True)
        with open(mp, "w", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        print(f"  manifest -> {mp}")
    if not entries:
        print("\nnothing to migrate.")
        return 0

    # ── phase 1 ──
    print("\n[1] ingest")
    res1 = ingest(root, entries, conn, owner, args.dry_run)
    print(f"  blobs written {res1['blobs_written']} · already present "
          f"{res1['blobs_already_present']} · quarantined {res1['quarantined']}")
    if res1["sha_conflicts"]:
        for c in res1["sha_conflicts"]:
            print(f"  !! {c['file_id']}: row says {c['row_sha'][:12]}, disk says "
                  f"{c['disk_sha'][:12]} — NOT re-pointed")

    if args.dry_run:
        print("\n[2] verify -- skipped under --dry-run (there is nothing to verify)")
        if args.reclaim:
            print("[3] reclaim -- skipped under --dry-run; would relink "
                  f"{sum(1 for e in entries)} original(s) and free about "
                  f"{human(before['actual_bytes'] - unique_bytes)}")
        return 0

    # ── phase 2 ──
    print("\n[2] verify")
    failures = verify_all(root, entries, conn)
    if failures:
        print(f"  {len(failures)} FAILURE(S):")
        for f in failures[:20]:
            print(f"    - {f}")
        print("\nverification failed -- nothing was reclaimed and every original "
              "is exactly where it was.")
        conn.close()
        return 3
    print(f"  {len(entries)} file(s): blob size, blob re-hash, registry row, and the "
          f"read path all agree.")

    # ── phase 3 ──
    if args.reclaim:
        print("\n[3] reclaim")
        if res1["quarantined"]:
            print("  refusing: a blob had to be quarantined for failing verification "
                  "in this run. Re-run to confirm the store is clean, then reclaim.")
            conn.close()
            return 4
        if res1["sha_conflicts"]:
            print("  refusing: a registry row disagrees with the bytes on disk.")
            conn.close()
            return 4
        res3 = reclaim(root, entries, args.dry_run)
        print(f"  relinked {res3['relinked']} · already shared {res3['already_shared']}")
    else:
        print("\n[3] reclaim -- not requested (pass --reclaim to free the duplicate bytes)")

    after = uploads_store.disk_usage(root)
    print(f"\nbefore : {before['visible_files']} file(s) · "
          f"{human(before['actual_bytes'])} on disk")
    print(f"after  : {after['visible_files']} file(s) · "
          f"{human(after['actual_bytes'])} on disk · {after['blobs']} blob(s)")
    if before["actual_bytes"]:
        print(f"ratio  : {after['actual_bytes'] / before['actual_bytes']:.3f} "
              f"({human(before['actual_bytes'] - after['actual_bytes'])} freed)")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
