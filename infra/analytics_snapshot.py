"""A consistent, read-only copy of the database for Metabase (P6.5).

METABASE NEVER TOUCHES THE LIVE FILE, and that is the whole design. The platform
is one process holding one SQLite database in WAL mode behind a single connection
and a lock; the answer path shares that file with a graph compile and a
LibreOffice recalculation. A BI tool running whatever query somebody typed
against it is contention on the one resource that is already the bottleneck —
and a reader that needs the `-shm` cannot even be given a read-only mount.

`VACUUM INTO` is the right primitive: it writes a fresh, consistent, fully
vacuumed database from a read-only connection without stopping the writer.
Measured on the real 25.6 MB database: **172 ms, 25.5 MB out**. At one copy every
five minutes that is 0.06 % of a core.

WHAT THE SNAPSHOT COSTS, said out loud: the dashboard is up to `--interval`
seconds stale. For cost per turn, tool failure rates and round counts — the
questions this exists to answer — that is not a limitation, it is a rounding
error. Nothing here is a live monitor; `/health` is.

WHY NOT OTEL AND GRAFANA, which is what the plan named. Metabase cannot ingest
traces, so this is not a smaller version of that — it is a different answer, and
it fits because THE TRACE IS ALREADY IN THE DATABASE. `turn_events` carries
`turn_id`, `seq`, `round`, `type`, `name`, `t_start`, `t_end`, `ok`, `code` and
`meta_json`: one row per span, with its duration and its outcome. What a span
exporter would add over rows is distributed tracing across processes, and this
platform is one process by construction (the on-disk vector store is
single-writer). What it would cost is an exporter, an account and a second place
for numbers to disagree.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

#: Tables the dashboard reads. Everything else is copied too — `VACUUM INTO`
#: copies the database, not a selection — but these are the ones the questions in
#: `docs/deployment.md` are built on, and naming them is how a reader knows what
#: this is for.
INTERESTING = ("conversations", "messages", "turn_events", "jobs", "uploads")


#: Byte 18 of the SQLite header is the write format version; 2 means WAL. The
#: format is documented and fixed, which is why this reads it rather than opening
#: a connection to ask — opening is the thing that fails.
_WAL_FORMAT = 2


def wal_without_shm(src: Path) -> bool:
    """A WAL database whose `-shm` is absent — the one state a read-only mount
    cannot recover from on its own.

    MEASURED, in the production arrangement, not reasoned about. With
    `app_data:/srv/data:ro` and the `-shm` PRESENT, `VACUUM INTO` succeeds and
    the copy contains the rows that were still only in the `-wal` — SQLite opens
    a read-only WAL database fine when it does not have to CREATE the shared
    memory file. With the `-shm` ABSENT, the same call fails with `unable to open
    database file`, because creating it needs a writable directory.

    That happens whenever the backend has closed the database cleanly and not yet
    reopened it — `depends_on: backend` waits for the container to start, not for
    the app to open SQLite. It resolves itself on the next tick after the backend
    opens the file, so it is a transient, NOT a misconfiguration, and the mount
    stays read-only because that is the property worth having.

    What it must not be is silent. `unable to open database file` tells an
    operator nothing, and the error path here is deliberately non-fatal, so
    without this the container sits healthy and produces no dashboard forever.
    """
    try:
        with open(src, "rb") as fh:
            header = fh.read(20)
    except OSError:
        return False
    if len(header) < 20 or not header.startswith(b"SQLite format 3\x00"):
        return False
    return header[18] == _WAL_FORMAT and not src.with_name(src.name + "-shm").exists()


def snapshot(src: Path, dst: Path) -> tuple[float, int]:
    """One consistent copy. Returns (seconds, bytes)."""
    tmp = dst.with_suffix(dst.suffix + ".partial")
    for stale in (tmp,):
        if stale.exists():
            stale.unlink()
    # READ-ONLY on the source. `VACUUM INTO` does not write to it, and opening
    # `mode=ro` is what makes that a property of the connection rather than a
    # promise in a comment.
    conn = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    try:
        started = time.perf_counter()
        conn.execute("VACUUM INTO ?", (str(tmp),))
        elapsed = time.perf_counter() - started
    finally:
        conn.close()
    # Replaced atomically, so Metabase never opens a half-written file. On POSIX
    # `replace` is atomic within a filesystem; the snapshot and its destination
    # are in the same directory for exactly that reason.
    os.replace(tmp, dst)
    return elapsed, dst.stat().st_size


def counts(db: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        out = {}
        for table in INTERESTING:
            try:
                out[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                out[table] = -1
        return out
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--src", default="/srv/data/arx.sqlite3",
                    help="the live database (read-only; never written)")
    ap.add_argument("--dst", default="/srv/analytics/platform-analytics.sqlite3",
                    help="where Metabase reads from")
    ap.add_argument("--interval", type=float, default=300.0,
                    help="seconds between copies; 0 means copy once and exit")
    args = ap.parse_args()

    src, dst = Path(args.src), Path(args.dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    while True:
        if not src.exists():
            # NOT an error. The backend creates the database on first boot, and a
            # sidecar that crash-looped before that would be noise in the log of
            # a platform that is working.
            print(f"analytics: {src} does not exist yet; waiting", flush=True)
        else:
            try:
                elapsed, size = snapshot(src, dst)
                print(f"analytics: {size/1e6:.1f} MB in {elapsed*1000:.0f} ms "
                      f"-> {dst} {counts(dst)}", flush=True)
            except sqlite3.Error as exc:
                # Reported and retried, never fatal: a snapshot that fails is a
                # stale dashboard, and taking the sidecar down for that would
                # turn a stale dashboard into a restart loop beside a live
                # platform.
                print(f"analytics: snapshot failed ({type(exc).__name__}: {exc})",
                      file=sys.stderr, flush=True)
                if wal_without_shm(src):
                    print(f"analytics: {src} is in WAL mode and {src.name}-shm "
                          f"does not exist. SQLite cannot create it on a "
                          f"read-only mount, and /srv/data is mounted :ro on "
                          f"purpose. This clears itself on the next copy once "
                          f"the backend opens the database — if it does not, the "
                          f"backend is not running.",
                          file=sys.stderr, flush=True)
        if args.interval <= 0:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
