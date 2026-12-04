#!/usr/bin/env python3
"""Prove a backup can be restored. Read-only, and safe to run against production.

A BACKUP NOBODY HAS RESTORED IS NOT A BACKUP. It is a file with a reassuring
name. This platform writes seven SQLite snapshots, verifies each one's integrity
and row counts against the source at the moment it is taken, and — since the
off-site wiring — copies them off the box. None of that answers the only question
that matters on the worst day: *can somebody actually get the data back?*

What this does, in the order the answer depends on:

  1. finds the newest snapshot, locally or by pulling one from the remote;
  2. opens it READ-ONLY and runs SQLite's own `PRAGMA integrity_check`;
  3. asserts the tables the platform cannot re-derive are all present;
  4. compares its row counts against the LIVE database — an empty snapshot of an
     empty instance is correct, an empty snapshot of a populated one is the
     disaster this exists to find;
  5. prints what a restore would give you back, in rows;
  6. with `--uploads`, brings the workbooks back too: resolves EVERY registry row
     to real bytes, and opens the largest of them with openpyxl.

Step 6 is the half this file used to tell you to do by hand, and a hand-run drill
is one nobody runs twice. The database alone is not a restore: the registry rows
would come back and point at blobs that were never copied, and nothing in steps
1–5 can see that. Equally, a blob of the right size is not a workbook — only
opening it distinguishes a spreadsheet from megabytes of plausible damage.

It never writes to the live database, never deletes a snapshot, and never touches
the remote except to download. Run it after any change to the backup path, and
run it once for no reason at all — that is the point of a drill.

    python ai-svc/scripts/restore_drill.py
    python ai-svc/scripts/restore_drill.py --remote gdrive:phcopilot-backups
    python ai-svc/scripts/restore_drill.py --remote gdrive:phcopilot-backups --uploads
    python ai-svc/scripts/restore_drill.py --snapshot data/backups/db/platform-….sqlite3

Exit 0 = a restore from this snapshot would work. Exit 1 = it would not, and the
output says which of the five steps failed.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent

#: The tables a restore exists to bring back. `messages` and `conversations` carry
#: the work; `uploads` is the registry without which the content-addressed blobs
#: are anonymous bytes; `projects_phpp` is what groups a workbook's threads.
#:
#: THERE IS NO ROW FLOOR HERE, AND THE FIRST VERSION OF THIS FILE HAD ONE. It
#: required at least one conversation, and failed on its first run against a
#: perfectly good snapshot of a fresh instance — an empty database backs up
#: correctly and restores correctly, and a drill that calls that a failure is a
#: drill people learn to ignore.
#:
#: The check that actually distinguishes a good snapshot from a bad one is
#: COMPARISON WITH THE SOURCE: empty snapshot of an empty database is a pass,
#: empty snapshot of a populated one is the disaster this script exists to catch.
#: `_backup_sqlite` already compares row counts at the moment it writes; this
#: compares them again later, from outside, against whatever the live database
#: holds now.
ESSENTIAL = ["conversations", "messages", "uploads", "projects_phpp"]


def _fail(step: str, detail: str) -> None:
    print(f"  FAIL  {step}\n        {detail}")
    raise SystemExit(1)


def _newest_local(backup_dir: Path) -> Path | None:
    db_dir = backup_dir / "db"
    if not db_dir.is_dir():
        return None
    snaps = sorted(db_dir.glob("platform-*.sqlite3"))
    return snaps[-1] if snaps else None


def _pull_newest(remote: str, into: Path) -> Path | None:
    """Download the newest snapshot from the remote. Needs rclone on PATH."""
    listing = subprocess.run(
        ["rclone", "lsf", f"{remote}/db", "--include", "platform-*.sqlite3"],
        capture_output=True, text=True, timeout=120)
    if listing.returncode != 0:
        _fail("pull from the remote", (listing.stderr or "").strip()[:300])
    names = sorted(n for n in listing.stdout.split("\n") if n.strip())
    if not names:
        _fail("pull from the remote", f"no snapshot at {remote}/db — "
                                      "the off-site copy has never run, or ran nowhere")
    newest = names[-1]
    print(f"  pulling {newest} from {remote}")
    got = subprocess.run(["rclone", "copyto", f"{remote}/db/{newest}", str(into / newest)],
                         capture_output=True, text=True, timeout=900)
    if got.returncode != 0:
        _fail("pull from the remote", (got.stderr or "").strip()[:300])
    return into / newest


def _pull_uploads(remote: str, into: Path) -> Path:
    """Bring the whole uploads tree back. Blobs are the bytes; names are derived."""
    dest = into / "uploads"
    dest.mkdir(parents=True, exist_ok=True)
    print(f"  pulling uploads from {remote}/uploads")
    got = subprocess.run(["rclone", "copy", f"{remote}/uploads", str(dest)],
                         capture_output=True, text=True, timeout=3600)
    if got.returncode != 0:
        _fail("pull the uploads", (got.stderr or "").strip()[:300])
    return dest


def _drill_uploads(snap: Path, uploads: Path) -> None:
    """The half the database drill cannot reach: are the workbooks actually there?

    THE REGISTRY IS THE INDEX AND THE BLOBS ARE THE BYTES, and a restore needs
    both. `_backup_uploads` stores content-addressed blobs under `blobs/<sha256>`
    rather than one copy per visible `{file_id}_{filename}` hard link, so this
    resolves each registry row to the blob it names — the same way
    `_uploaded_path` re-links a name on demand. A row whose blob is missing is a
    workbook that would not come back, and it is invisible to every check that
    looks only at the database.

    Rows predating content addressing have no `content_sha`; they were copied
    individually, so they are looked for by name instead of being called missing.
    """
    with sqlite3.connect(f"file:{snap}?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT file_id, filename, content_sha FROM uploads").fetchall()

    if not rows:
        print("  uploads   (registry is empty -- nothing to resolve)")
        return

    blobs = uploads / "blobs"
    missing: list[str] = []
    resolved: list[tuple[str, Path]] = []
    for file_id, filename, sha in rows:
        if sha:
            candidate = blobs / str(sha)
        else:  # legacy, copied under its visible name
            candidate = uploads / f"{file_id}_{filename}"
        if candidate.is_file() and candidate.stat().st_size > 0:
            resolved.append((str(filename), candidate))
        else:
            missing.append(f"{filename} ({'blob ' + str(sha)[:12] if sha else 'loose'})")

    if missing:
        _fail("resolve every registry row to bytes",
              f"{len(missing)} of {len(rows)} uploads have no restorable file: "
              + ", ".join(missing[:6])
              + ". The registry would come back and the workbooks would not.")
    print(f"  uploads   {len(resolved)} of {len(rows)} rows resolve to real bytes")

    # ── and now the thing no byte count can tell you ─────────────────────────
    # A blob of the right size is still not a workbook. openpyxl opening it is
    # the cheapest proof that what came back is a spreadsheet rather than 9 MB of
    # plausible-looking damage.
    books = [(n, p) for n, p in resolved if n.lower().endswith((".xlsx", ".xlsm"))]
    if not books:
        print("  workbook  (no .xlsx in the registry -- nothing to open)")
        return
    name, path = max(books, key=lambda pair: pair[1].stat().st_size)
    try:
        import openpyxl
        # A HANDLE, NOT THE PATH. Blobs are stored as `blobs/<sha256>` with no
        # suffix, and openpyxl decides what a file is from its NAME — handed the
        # path it refuses every real blob with "does not support  file format"
        # before reading a byte. Caught by the test that opens one.
        with path.open("rb") as handle:
            wb = openpyxl.load_workbook(handle, read_only=True, data_only=True)
            sheets = len(wb.sheetnames)
            first = wb.sheetnames[0] if wb.sheetnames else "—"
            wb.close()
    except Exception as exc:  # noqa: BLE001 — this IS the failure being tested for
        _fail("open a restored workbook",
              f"{name} came back as {path.stat().st_size / 1e6:.1f} MB that "
              f"openpyxl cannot read: {exc}")
    print(f"  workbook  {name!r} opens -- {sheets} sheets, first {first!r}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", help="a specific snapshot file to drill")
    ap.add_argument("--remote", help="an rclone remote to pull the newest snapshot from")
    ap.add_argument("--backup-dir", default=os.environ.get("PLATFORM_BACKUP_DIR")
                    or str(REPO / "data" / "backups"))
    ap.add_argument("--uploads", action="store_true",
                    help="also restore the uploads tree and open a workbook from it "
                         "— the half the database drill cannot prove")
    args = ap.parse_args()

    print("== restore drill")
    tmp = Path(tempfile.mkdtemp(prefix="platform_restore_drill_"))
    try:
        if args.snapshot:
            snap = Path(args.snapshot)
        elif args.remote:
            snap = _pull_newest(args.remote, tmp)
        else:
            snap = _newest_local(Path(args.backup_dir))
            if snap is None:
                _fail("find a snapshot",
                      f"no platform-*.sqlite3 under {args.backup_dir}/db — nothing has "
                      "been backed up on this machine")
        if not snap or not snap.exists():
            _fail("find a snapshot", f"{snap} does not exist")

        size_mb = snap.stat().st_size / 1e6
        print(f"  snapshot  {snap.name}  ({size_mb:.1f} MB)")

        # ── 1. SQLite's own opinion, before ours ────────────────────────────
        with sqlite3.connect(f"file:{snap}?mode=ro", uri=True) as db:
            verdict = db.execute("PRAGMA integrity_check").fetchone()[0]
            if verdict != "ok":
                _fail("integrity_check", verdict[:300])
            print("  integrity ok")

            # ── 2. the tables a restore exists to bring back ────────────────
            have = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            missing = [t for t in ESSENTIAL if t not in have]
            if missing:
                _fail("essential tables", f"absent from the snapshot: {missing}")

            counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ESSENTIAL}

            # ── 3. a real row, where there is one — because a table that exists
            #       and is empty restores exactly as cleanly as one that is not.
            row = db.execute(
                "SELECT id, title, owner FROM conversations ORDER BY updated_at DESC "
                "LIMIT 1").fetchone()

        # ── 4. against the source, which is the only check that discriminates ──
        live_path = Path(os.environ.get("PLATFORM_DB_PATH") or (REPO / "data" / "arx.sqlite3"))
        live: dict[str, int] | None = None
        if live_path.exists():
            with sqlite3.connect(f"file:{live_path}?mode=ro", uri=True) as src:
                names = {r[0] for r in src.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                live = {t: src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                        for t in ESSENTIAL if t in names}
            lost = {t: (live[t], counts[t]) for t in live
                    if live[t] > 0 and counts.get(t, 0) == 0}
            if lost:
                _fail("snapshot against the live database",
                      "these tables have rows now and NONE in the snapshot: "
                      + ", ".join(f"{t} {a}->{b}" for t, (a, b) in lost.items())
                      + ". The backup is snapshotting a different database, or an "
                        "empty one. This is the failure the drill exists to find.")

        print("  tables    " + " · ".join(f"{t} {n:,}" for t, n in counts.items()))
        if live is not None:
            same = all(live.get(t) == counts.get(t) for t in live)
            print("  live      " + " · ".join(f"{t} {n:,}" for t, n in live.items())
                  + ("   (identical)" if same else "   (differs — expected if work "
                                                   "happened since the snapshot)"))
        else:
            print(f"  live      {live_path} not present -- comparison skipped")
        if row is not None:
            print(f"  newest    {str(row[1])[:48]!r} (owner {row[2] or '--'})")
        else:
            print("  newest    (no conversations -- a fresh instance, correctly backed up)")
        if args.uploads:
            if args.remote:
                uploads = _pull_uploads(args.remote, tmp)
            else:
                uploads = Path(args.backup_dir) / "uploads"
                if not uploads.is_dir():
                    _fail("find the uploads backup",
                          f"{uploads} does not exist — pass --remote, or point "
                          "--backup-dir at a directory that has one")
            _drill_uploads(snap, uploads)

        print()
        print("  A RESTORE FROM THIS SNAPSHOT WOULD WORK.")
        if args.uploads:
            print("  Both halves: the database restores, every registry row resolves to")
            print("  real bytes, and a workbook out of those bytes opens.")
        else:
            print("  What it does NOT prove: that the uploads directory is complete. The")
            print("  database is the half that matters -- blobs without the registry are")
            print("  anonymous bytes -- but `--uploads` copies both back and opens a")
            print("  workbook. Run that one before you need it.")
        return 0
    finally:
        # rmtree, not a glob of unlink: `--uploads` leaves a nested tree, and the
        # previous cleanup raised on the first subdirectory it met.
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
