"""Backups for the state that only exists on this machine.

Three stores hold everything the platform cannot re-derive, and all three are
gitignored: ``data/arx.sqlite3`` (583+ messages of conversations, the evidence
ledger, per-turn telemetry — 96 MB), ``data/knowledge/chunks.jsonl`` + its
manifests (the corpus, 17 MB), and ``ai-svc/data/uploads`` (the user's own PHPP
workbooks, 360 MB). Until this module existed, a disk failure or an errant
``rm`` lost all of it silently.

Deliberately EXCLUDED, because they are re-derivable and large: the vector
index (``vectors.npz``, rebuilt from chunks.jsonl by ``embed_index``), the graph
cache (recompiled from uploads), and the fastembed model cache (re-downloaded).
The restore instructions written into the backup directory say exactly that.

Verification is by comparison, never by literals: the SQLite backup is taken
with the online backup API (WAL-safe while the backend runs) and then checked —
``integrity_check`` must pass and the row counts of ``conversations`` and
``messages`` must equal the source's at snapshot time.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import shlex
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from . import notify
from .settings import env_float, env_int, env_str, settings

log = logging.getLogger(__name__)

REPO = Path(__file__).resolve().parents[2]

#: Where backups land. Same disk by default — that protects against corruption
#: and deletion, not against disk failure; point PLATFORM_BACKUP_DIR at an external
#: or cloud-synced folder for real durability. The limitation is stated in the
#: README the backup writes, not hidden.
# `env_*` AND NOT `os.environ.get`, for the reason settings.py records in full.
# These three were the shape that file exists to prevent, and two of them were
# worse than wrong — they RAISED. `PLATFORM_BACKUP_KEEP=` in a `.env` is `int("")`,
# evaluated at import, and `app.main` imports this module at module scope: the
# process died before uvicorn bound a socket, so there was no `/health` to say
# why, and `restart: unless-stopped` turned it into a loop behind a 502. The
# third, `PLATFORM_BACKUP_DIR=`, is the quiet one: `Path("")` is the process's
# working directory, so backups would have been written wherever it happened to
# be started from — and settings.py has listed it as a known casualty since
# 2026-08-28 without anything fixing it here.
BACKUP_DIR = Path(env_str("PLATFORM_BACKUP_DIR", str(REPO / "data" / "backups")))
KEEP_DB_SNAPSHOTS = env_int("PLATFORM_BACKUP_KEEP", 7)
INTERVAL_H = env_float("PLATFORM_BACKUP_INTERVAL_H", 24.0)

_STATE: dict[str, Any] = {"last_run": None, "last_ok": None, "last_error": None,
                          "runs": 0}
_LOCK = threading.Lock()

#: When this process came up. `health()` needs it to tell "no backup yet because we
#: booted a minute ago" from "no backup in two days", and those must not read alike.
_BOOTED_AT = time.time()

_README = """Passive House Copilot backups
================

db/       Timestamped SQLite snapshots of data/arx.sqlite3 (online backup API,
          integrity-checked and row-count-verified against the source at
          snapshot time). Newest wins; the last {keep} are kept.
corpus/   chunks.jsonl, manifest.json, retrieval_env.json, retrieval_hits.json
          — the knowledge corpus and the measurements published with it.
uploads/  The user's PHPP workbooks, as BLOBS keyed by sha256 (uploads/blobs/),
          plus any file that is not content-addressed yet. The visible
          {{file_id}}_{{filename}} names are NOT copied: they are hard links to
          those blobs, so copying them stored the same bytes many times over —
          on this machine 112 names over 24 blobs. Nothing here is ever
          deleted by the backup.

NOT backed up, on purpose (re-derivable):
  data/knowledge/vectors.npz  -> rebuild:  python -m data.rag.embed_index
  data/graph_cache            -> rebuilt lazily from uploads on first use
  data/knowledge/.fastembed_cache -> re-downloaded on first retrieval

Restore: stop the backend; copy db/<newest>.sqlite3 to data/arx.sqlite3; copy
corpus/* to data/knowledge/; copy uploads/* to ai-svc/data/uploads/ (blobs and
all); rebuild the vector index; start the backend and check GET /ready. The
rebuild is not optional: chunks.jsonl carries the passages and vectors.npz
carries their vectors, and the loader refuses a pair whose digests disagree.

The visible names come back on their own: `_uploaded_path` re-links a file from
its registry row's content_sha whenever the name is missing but the blob is
there, which is exactly this case. That is why the DATABASE is the half that
matters — blobs without the registry are anonymous bytes.

NOTE: backups on the same disk protect against corruption and deletion, not
disk failure. Point PLATFORM_BACKUP_DIR at an external or synced folder for that.
"""


def _backup_sqlite(src: Path, dest_dir: Path) -> dict:
    """Online, WAL-safe snapshot with verification against the live source."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"platform-{stamp}.sqlite3"

    # `closing`, not a bare `with`: ``sqlite3.Connection.__exit__`` COMMITS, it
    # does not CLOSE. All three connections below therefore used to survive the
    # function in a reference cycle until the collector happened to run, holding
    # an open handle on the snapshot they had just written. Proven during the R0
    # review, not inferred: `Path.rename` of the fresh snapshot raised
    # ``PermissionError: [WinError 32] the file is in use`` and succeeded after a
    # bare ``gc.collect()`` — so on Windows the retention prune below fails from
    # the second pass onward, `_backup_sqlite` reports ok: False, the off-site
    # push is skipped and a failure email goes out. On Linux (production) the
    # handles are reclaimed only at process exit and nothing visibly breaks, but
    # a one-worker service that snapshots on a schedule leaks three descriptors
    # per pass for as long as it lives.
    #
    # Losing the `__exit__` commit costs nothing: none of these three runs DML,
    # and Python's legacy transaction handling opens an implicit transaction only
    # for INSERT/UPDATE/DELETE/REPLACE — never for SELECT or PRAGMA — so the
    # commit was always a no-op. `source.backup(target)` commits the destination
    # itself, at the page level, inside the C backup API.
    with closing(sqlite3.connect(f"file:{src}?mode=ro", uri=True,
                                 timeout=30)) as source:
        with closing(sqlite3.connect(dest)) as target:
            source.backup(target)
        src_counts = {t: source.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("conversations", "messages")}

    with closing(sqlite3.connect(dest)) as check:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        dst_counts = {t: check.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("conversations", "messages")}

    if integrity != "ok":
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"backup failed integrity_check: {integrity}")
    if dst_counts != src_counts:
        dest.unlink(missing_ok=True)
        raise RuntimeError(
            f"backup row counts {dst_counts} != source {src_counts} at snapshot")

    snapshots = sorted(dest_dir.glob("platform-*.sqlite3"))
    for old in snapshots[:-KEEP_DB_SNAPSHOTS]:
        old.unlink(missing_ok=True)
    return {"file": dest.name, "bytes": dest.stat().st_size,
            "verified_counts": dst_counts,
            "snapshots_kept": min(len(snapshots), KEEP_DB_SNAPSHOTS)}


def _backup_corpus(dest_dir: Path) -> dict:
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    # `retrieval_hits.json` joined this list on 2026-09-08: it is the frozen
    # per-question rank vector the gate compares against, and it belongs with the
    # corpus it was measured on for the same reason `retrieval_env.json` does — a
    # restored corpus with someone else's baseline reports regressions that are
    # really just a different measurement.
    for rel in ("knowledge/chunks.jsonl", "knowledge/manifest.json",
                "knowledge/retrieval_env.json", "knowledge/retrieval_hits.json"):
        src = REPO / "data" / rel
        if not src.exists():
            continue
        dst = dest_dir / src.name
        if not dst.exists() or dst.stat().st_size != src.stat().st_size \
                or dst.stat().st_mtime < src.stat().st_mtime:
            shutil.copy2(src, dst)
            copied.append(src.name)
    return {"copied": copied}


def _backup_uploads(dest_dir: Path) -> dict:
    """Copy the BYTES, not the names. Copy what is missing, delete nothing.

    The visible ``{file_id}_{filename}`` entries are hard links to a blob under
    ``blobs/``, so walking them copied the same bytes once per name: measured on
    this machine, 112 names over 24 blobs, and it is why the off-site payload
    was several times the size of the store it protects. A blob plus the
    registry row is strictly more information than the name — the name is
    derived from both, and ``_uploaded_path`` re-links it on demand.

    Legacy files that predate content addressing have no blob, so they are
    copied individually; they are recognised by their inode not being one of
    the blobs'. Nothing is ever deleted here, because recovering from a deletion
    is half of what a backup is for.
    """
    src_dir = REPO / "ai-svc" / "data" / "uploads"
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not src_dir.exists():
        return {"copied": 0, "total": 0, "blobs": 0, "loose": 0, "bytes": 0}

    copied = bytes_copied = 0

    # 1. every blob — the bytes themselves.
    blob_src = src_dir / "blobs"
    blob_inodes: set[int] = set()
    blobs = [p for p in blob_src.iterdir() if p.is_file()] if blob_src.is_dir() else []
    if blobs:
        (dest_dir / "blobs").mkdir(parents=True, exist_ok=True)
    for f in blobs:
        st = f.stat()
        blob_inodes.add(st.st_ino)
        dst = dest_dir / "blobs" / f.name
        if not dst.exists() or dst.stat().st_size != st.st_size:
            shutil.copy2(f, dst)
            copied += 1
            bytes_copied += st.st_size

    # 2. anything not already covered by a blob — legacy files, and any name
    #    whose blob has gone missing. Skipping these to save space would be
    #    saving space by not backing something up.
    loose = 0
    for f in src_dir.iterdir():
        if not f.is_file():
            continue
        st = f.stat()
        if st.st_ino in blob_inodes:
            continue
        loose += 1
        dst = dest_dir / f.name
        if not dst.exists() or dst.stat().st_size != st.st_size:
            shutil.copy2(f, dst)
            copied += 1
            bytes_copied += st.st_size

    return {"copied": copied, "total": len(blobs) + loose,
            "blobs": len(blobs), "loose": loose, "bytes": bytes_copied}


def _optimize_live_db() -> bool:
    """``PRAGMA optimize`` on the conversation store's own connection.

    Imported inside the function, not at module scope: ``conversations`` imports
    plenty and this module is imported by ``main`` at startup, where the import
    graph is already load-bearing enough. Returns whether it ran — never raises,
    for the same reason the rest of this pass does not: a maintenance hint may not
    be the thing that stops a backup.
    """
    try:
        from . import conversations, sqlite_store
        return sqlite_store.optimize(conversations._connect())
    except Exception:  # noqa: BLE001 — opportunistic
        log.debug("PRAGMA optimize skipped", exc_info=True)
        return False


def run_backup() -> dict:
    """One full backup pass. Returns the report; failures never raise upward."""
    with _LOCK:
        report: dict[str, Any] = {"at": datetime.now(timezone.utc).isoformat()}
        try:
            BACKUP_DIR.mkdir(parents=True, exist_ok=True)
            (BACKUP_DIR / "README.txt").write_text(
                _README.format(keep=KEEP_DB_SNAPSHOTS), encoding="utf-8")
            db = Path(settings.DB_PATH)
            if db.exists():
                # Maintenance BEFORE the snapshot, not after, and on the live
                # connection rather than the copy: `_backup_sqlite` opens the source
                # `mode=ro`, so `PRAGMA optimize` could not run there even if it were
                # asked to — it may run ANALYZE, which writes. Running it here means
                # the snapshot carries fresh query statistics instead of whatever the
                # planner was last told, and the maintenance rides a boundary that is
                # already scheduled and already off every request path.
                report["optimized"] = _optimize_live_db()
                report["db"] = _backup_sqlite(db, BACKUP_DIR / "db")
            report["corpus"] = _backup_corpus(BACKUP_DIR / "corpus")
            report["uploads"] = _backup_uploads(BACKUP_DIR / "uploads")
            report["ok"] = True
            _STATE.update({"last_ok": report["at"], "last_error": None})
        except Exception as exc:  # noqa: BLE001 — a failed backup must be visible, not fatal
            log.exception("backup failed")
            report["ok"] = False
            report["error"] = str(exc)[:300]
            _STATE.update({"last_error": str(exc)[:300]})

        # Off the box, or it is not a backup. Everything above writes into
        # BACKUP_DIR, which on every deployment so far is the SAME disk holding
        # the database and the uploads it protects: it survives a mistake and
        # does not survive the disk, the instance being deleted, or a region
        # going away. This step is what makes the copy independent, and it is
        # reported rather than assumed — `push` in the report and in /ops/backup
        # says whether the off-site copy actually happened.
        report["push"] = push_offsite() if report.get("ok") else {
            "pushed": False, "reason": "backup_failed_nothing_to_push"}
        # KEPT, not only reported. The push result used to live in one HTTP
        # response and nowhere else, so "the off-site copy failed last night" was
        # knowable for exactly as long as somebody was looking at the reply.
        # `health()` reads this, `/health` reads `health()`, and a monitor reads
        # `/health` — which is the chain that turns a fact into an alarm.
        _STATE["offsite"] = dict(report["push"])

        # And a dead-man's switch. A daemon thread that stops produces no error
        # to alert on, which is precisely how this could have been silently dead
        # for weeks. An external watcher expects the ping and complains about the
        # silence; `/fail` is the healthchecks.io / Better Stack convention.
        healthy = bool(report.get("ok")) and report["push"].get("pushed") is not False
        report["heartbeat"] = notify.ping(
            os.environ.get("PLATFORM_BACKUP_HEARTBEAT_URL"),
            suffix="" if healthy else "/fail")

        if not report.get("ok"):
            notify.send(
                "Passive House Copilot — backup FAILED",
                f"The backup pass at {report['at']} did not complete.\n\n"
                f"error: {report.get('error')}\n"
                f"backup dir: {BACKUP_DIR}\n\n"
                "The database and uploads are unprotected until this succeeds.")

        _STATE.update({"last_run": report["at"], "runs": _STATE["runs"] + 1,
                       "last_report": report})
        return report


#: A command that copies BACKUP_DIR somewhere this instance cannot destroy. It is
#: run with the backup directory appended as its final argument and WITHOUT a
#: shell (``shlex.split`` + ``subprocess.run``), so nothing here can be injected
#: into and the operator's credentials stay in whatever tool they chose —
#: `rclone` for Cloudflare R2 or Backblaze B2, `aws s3 sync`, `restic`, `scp`.
#: Deliberately not an S3 client: adding boto3 to `requirements.lock.txt` would
#: put a 100 MB dependency and its transitive tree behind a nightly copy, and the
#: lock file is the reason the published numbers describe a reproducible machine.
#: See infra/backup-push.example.sh.
PUSH_CMD = "PLATFORM_BACKUP_PUSH_CMD"
PUSH_TIMEOUT_S = float(os.environ.get("PLATFORM_BACKUP_PUSH_TIMEOUT_S") or 900)


def push_offsite(directory: Optional[Path] = None) -> dict:
    """Copy the backup directory off this machine. Never raises.

    Returns ``{"pushed": bool, ...}``. ``pushed`` is ``None`` when no command is
    configured — distinct from ``False``, because "nobody asked for an off-site
    copy" and "the off-site copy failed" must never look the same in a report.
    """
    cmd = (os.environ.get(PUSH_CMD) or "").strip()
    if not cmd:
        return {"pushed": None, "reason": "not_configured"}

    target = str(directory or BACKUP_DIR)
    argv = shlex.split(cmd) + [target]
    started = time.time()
    try:
        r = subprocess.run(argv, capture_output=True, text=True,
                           timeout=PUSH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        log.error("off-site backup push timed out after %.0fs: %s", PUSH_TIMEOUT_S, argv[0])
        return {"pushed": False, "reason": "timeout", "seconds": PUSH_TIMEOUT_S}
    except Exception as exc:  # noqa: BLE001
        log.error("off-site backup push could not run (%s: %s)", type(exc).__name__, exc)
        return {"pushed": False, "reason": f"{type(exc).__name__}: {exc}"[:200]}

    took = round(time.time() - started, 1)
    if r.returncode == 0:
        log.info("off-site backup push ok in %.1fs", took)
        return {"pushed": True, "seconds": took}
    log.error("off-site backup push FAILED (exit %s) in %.1fs: %s",
              r.returncode, took, (r.stderr or "")[-400:])
    return {"pushed": False, "reason": f"exit {r.returncode}", "seconds": took,
            "stderr": (r.stderr or "")[-400:]}


def status() -> dict:
    st = dict(_STATE)
    st["offsite"] = dict(_STATE.get("offsite") or {})
    st["degradations"] = health()
    return st


#: How long after a missed pass the platform starts saying so. Two intervals, not
#: one: a single missed pass can be a slow upload or a restart landing badly, and
#: an alarm that fires on ordinary jitter is an alarm people learn to ignore.
STALE_AFTER_H = INTERVAL_H * 2


def health() -> list[str]:
    """What is wrong with this instance's backups, in the degradation vocabulary.

    THE ABSENCE OF AN OFF-SITE COPY WAS INVISIBLE, and that is a worse defect than
    the absence itself. `run_backup` has always called `push_offsite`, and
    `push_offsite` has always returned `{"pushed": None, "reason":
    "not_configured"}` when `PLATFORM_BACKUP_PUSH_CMD` is unset — a careful distinction
    between "nobody asked" and "it failed", written into a report that **nothing
    read**. `_degradations` covered the corpus and LibreOffice and said nothing
    about backups at all, so an instance could run for months writing seven
    snapshots to the same disk it was protecting, and no surface anywhere would
    mention it.

    Wiring the push command fixes today. This is what stops it silently
    un-wiring itself tomorrow — a redeploy that drops an environment variable, a
    rotated credential, a bucket that starts refusing writes. The wiring is a
    fact about one deployment; this is the check that the fact is still true.

    None of these is BLOCKING. A missing off-site copy is not a reason to stop
    sending an instance traffic, so `/ready` stays 200 and these surface on
    `/health` — which, since the probes were unblocked, a monitor can actually
    read.
    """
    out: list[str] = []
    if os.environ.get("PLATFORM_BACKUP_AUTO", "1") in ("0", "false", "no"):
        return ["backup_disabled: PLATFORM_BACKUP_AUTO is off, nothing is being copied"]

    last_ok = _STATE.get("last_ok")
    if not last_ok:
        # Not an alarm at boot: the scheduler's first pass is 60 s in, and a
        # process that has been up for two minutes has not missed anything.
        if time.time() - _BOOTED_AT > STALE_AFTER_H * 3600:
            out.append("backup_never_succeeded: no pass has completed since this "
                       "process started")
    else:
        age_h = (time.time() - _parse_at(last_ok)) / 3600 if _parse_at(last_ok) else None
        if age_h is not None and age_h > STALE_AFTER_H:
            out.append(f"backup_stale: last successful pass {age_h:.0f} h ago, "
                       f"interval is {INTERVAL_H:.0f} h")

    if _STATE.get("last_error"):
        out.append("backup_failing: the last pass raised — see the log")

    off = _STATE.get("offsite") or {}
    if not (os.environ.get(PUSH_CMD) or "").strip():
        out.append("backup_offsite_unconfigured: snapshots are written to the same "
                   "disk they protect and copied nowhere")
    elif off.get("pushed") is False:
        out.append(f"backup_offsite_failing: {off.get('reason', 'unknown')}")
    return out


def _parse_at(at: Any) -> Optional[float]:
    """`report["at"]` as a timestamp, or None. Never raises: this feeds a probe."""
    if isinstance(at, (int, float)):
        return float(at)
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001 — an unparseable stamp is not a crash
        return None


def start_scheduler() -> Optional[threading.Thread]:
    """Daemon thread: first pass 60s after startup, then every INTERVAL_H hours.

    Skipped under pytest (a TestClient must not copy 360 MB of uploads) and when
    PLATFORM_BACKUP_AUTO=0. Self-contained on purpose: no cron, no launchd, nothing
    to install — the backend protects its own state the way it cleans its own
    temp dirs.
    """
    if os.environ.get("PYTEST_CURRENT_TEST") or \
            os.environ.get("PLATFORM_BACKUP_AUTO", "1") in ("0", "false", "no"):
        return None

    def _loop() -> None:
        time.sleep(60)
        while True:
            run_backup()
            time.sleep(max(INTERVAL_H, 0.01) * 3600)

    t = threading.Thread(target=_loop, name="platform-backup", daemon=True)
    t.start()
    return t
