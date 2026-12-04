"""RPO/RTO drill for the Litestream replica (P6.2).

A replica nobody has restored is a belief, not a backup. This writes a marker row
into a database Litestream is replicating, waits, restores the replica into a
scratch directory, and asserts the marker is there — timing both halves.

    RPO  how much work a restore would lose. Measured as the age of the newest
         change the restore contains, which is why the marker carries a
         timestamp rather than a counter.
    RTO  how long the restore itself takes.

RUN IT TWO WAYS, and the second is the one that matters:

    # against a throwaway S3 (MinIO) — proves the mechanism, costs nothing
    python infra/checks/litestream_drill.py --self-contained

    # against the real replica, from the production host
    docker compose -f infra/docker-compose.prod.yml --profile replication \\
        exec litestream litestream restore -o /tmp/drill.sqlite3 /srv/data/arx.sqlite3

`--self-contained` starts MinIO and Litestream in containers, drives the whole
cycle and tears them down. It touches no production path and no B2 bucket, so it
is safe to run on a laptop and in the container gate.

WHY A SEPARATE DATABASE AND NOT THE REAL ONE, even in the self-contained mode:
two Litestream processes on one replica corrupt its generation sequence, and a
drill that raced the production replicator would be the exact failure this file
exists to catch. The scratch database is created here and deleted after.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

#: Pinned, like every other image this repository runs. `litestream/litestream`
#: is the upstream image; 0.5 is the series the config format below belongs to.
LITESTREAM_IMAGE = "litestream/litestream:0.5"
#: BY DIGEST, and this line used to say `minio/minio:latest` directly under a
#: comment claiming everything here is pinned. `latest` is the opposite of a pin:
#: a drill that silently changes what it runs cannot tell "the replica broke"
#: from "MinIO changed". This is the digest the drill was actually measured on
#: (RELEASE.2025-09-07T16-13-09Z).
MINIO_IMAGE = ("minio/minio@sha256:"
               "14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e")

BUCKET = "platform-drill"
ACCESS_KEY = "arxdrillaccess"
SECRET_KEY = "arxdrillsecret0123456789"


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = _run(["docker", *args])
    if check and proc.returncode != 0:
        raise SystemExit(f"docker {' '.join(args)} failed:\n{proc.stderr.strip()}")
    return proc


def _wait_for(predicate, timeout_s: float, what: str) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.5)
    raise SystemExit(f"timed out after {timeout_s:.0f}s waiting for {what}")


def _seed(db: Path) -> None:
    """A database in the shape Litestream replicates: WAL, one small table."""
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS drill "
                 "(id TEXT PRIMARY KEY, written_at REAL NOT NULL)")
    conn.commit()
    conn.close()


def _write_marker(db: Path) -> tuple[str, float]:
    marker, now = uuid.uuid4().hex, time.time()
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO drill VALUES (?, ?)", (marker, now))
    conn.commit()
    conn.close()
    return marker, now


def _has_marker(db: Path, marker: str) -> bool:
    if not db.exists():
        return False
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT written_at FROM drill WHERE id = ?",
                           (marker,)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def self_contained(settle_s: float, negative: bool = False) -> int:
    work = Path(tempfile.mkdtemp(prefix="platform-litestream-drill-"))
    net = f"arxdrill{uuid.uuid4().hex[:8]}"
    minio = f"{net}-minio"
    lite = f"{net}-litestream"
    data = work / "data"
    data.mkdir()
    db = data / "drill.sqlite3"
    _seed(db)

    (work / "litestream.yml").write_text(
        "dbs:\n"
        "  - path: /data/drill.sqlite3\n"
        "    replica:\n"
        "      type: s3\n"
        f"      bucket: {BUCKET}\n"
        "      path: drill\n"
        f"      endpoint: http://{minio}:9000\n"
        "      region: us-east-1\n"
        f"      access-key-id: {ACCESS_KEY}\n"
        f"      secret-access-key: {SECRET_KEY}\n"
        "      force-path-style: true\n"
        "snapshot:\n"
        "  interval: 24h\n"
        "  retention: 168h\n",
        encoding="utf-8")

    def mount(host: Path) -> str:
        # Docker on Windows wants a drive-letter path; `as_posix` gives one that
        # both the daemon and a POSIX shell accept.
        return host.resolve().as_posix()

    try:
        _docker("network", "create", net)
        _docker("run", "-d", "--name", minio, "--network", net,
                "-e", f"MINIO_ROOT_USER={ACCESS_KEY}",
                "-e", f"MINIO_ROOT_PASSWORD={SECRET_KEY}",
                MINIO_IMAGE, "server", "/data")

        def minio_up() -> bool:
            probe = _docker("run", "--rm", "--network", net,
                            "--entrypoint", "/bin/sh", MINIO_IMAGE,
                            "-c", f"mc alias set d http://{minio}:9000 "
                                  f"{ACCESS_KEY} {SECRET_KEY} >/dev/null 2>&1 && echo up",
                            check=False)
            return "up" in probe.stdout

        _wait_for(minio_up, 60, "MinIO to accept a connection")
        _docker("run", "--rm", "--network", net, "--entrypoint", "/bin/sh",
                MINIO_IMAGE, "-c",
                f"mc alias set d http://{minio}:9000 {ACCESS_KEY} {SECRET_KEY} "
                f"&& mc mb -p d/{BUCKET}")

        _docker("run", "-d", "--name", lite, "--network", net,
                "-v", f"{mount(data)}:/data",
                "-v", f"{mount(work / 'litestream.yml')}:/etc/litestream.yml:ro",
                LITESTREAM_IMAGE, "replicate", "-config", "/etc/litestream.yml")

        # The marker goes in AFTER the replicator is watching, which is the whole
        # point: a row written before it started would prove only that the file
        # was copied once.
        def lite_watching() -> bool:
            logs = _docker("logs", lite, check=False)
            return "replicating" in (logs.stdout + logs.stderr).lower()

        _wait_for(lite_watching, 60, "Litestream to start replicating")

        if negative:
            # ANTI-VACUITY, and the shape of it matters. Simply never starting
            # the replicator makes `restore` fail with "no matching backup files",
            # which proves only that an EMPTY bucket is empty — the drill would
            # have caught that anyway. The failure worth catching is a replica
            # that EXISTS and is BEHIND, because that one restores cleanly, exits
            # 0, and hands back a database that is quietly missing the last hour.
            #
            # So: one marker replicated for real, then the replicator stopped,
            # then a second marker. A working drill sees the first and not the
            # second.
            first, _ = _write_marker(db)
            time.sleep(settle_s)
            _docker("stop", lite)
            print(f"negative run: {first[:12]} was replicated, then the "
                  "replicator was stopped")

        marker, written_at = _write_marker(db)
        print(f"marker {marker[:12]} written at {written_at:.3f}")

        time.sleep(settle_s)

        out = work / "restored.sqlite3"
        dry = _docker("run", "--rm", "--network", net,
                      "-v", f"{mount(work / 'litestream.yml')}:/etc/litestream.yml:ro",
                      LITESTREAM_IMAGE, "restore", "-config", "/etc/litestream.yml",
                      "-dry-run", "-o", "/tmp/x", "/data/drill.sqlite3", check=False)
        print("dry-run:", (dry.stdout + dry.stderr).strip().splitlines()[-1]
              if (dry.stdout + dry.stderr).strip() else "(no output)")

        started = time.monotonic()
        real = _docker("run", "--rm", "--network", net,
                       "-v", f"{mount(work)}:/out",
                       "-v", f"{mount(work / 'litestream.yml')}:/etc/litestream.yml:ro",
                       LITESTREAM_IMAGE, "restore", "-config", "/etc/litestream.yml",
                       "-o", "/out/restored.sqlite3", "/data/drill.sqlite3",
                       check=False)
        rto_s = time.monotonic() - started
        if real.returncode != 0:
            print((real.stdout + real.stderr).strip(), file=sys.stderr)
            raise SystemExit("restore failed")

        found = _has_marker(out, marker)
        if negative:
            replicated = _has_marker(out, first)
            if not replicated:
                print("the FIRST marker is missing too -- the replica never "
                      "worked, so this run proves nothing about staleness.",
                      file=sys.stderr)
                return 1
            if found:
                print("THE DRILL CANNOT FAIL: the second marker came back from a "
                      "replica that was stopped before it was written.",
                      file=sys.stderr)
                return 1
            print("OK -- the replicated marker came back and the one written after "
                  "the replicator stopped did not, so a passing run means "
                  "the replica is CURRENT and not merely present.")
            return 0
        rpo_s = time.time() - written_at
        verdict = {
            "marker_restored": found,
            "settle_s": settle_s,
            "rpo_s": round(rpo_s, 2),
            "rto_s": round(rto_s, 2),
        }
        print(json.dumps(verdict, indent=2))
        if not found:
            print("THE MARKER IS NOT IN THE RESTORE. The replica is behind or "
                  "broken; do not treat it as a backup.", file=sys.stderr)
            return 1
        print(f"OK -- a row written {rpo_s:.1f} s ago came back, "
              f"and the restore took {rto_s:.1f} s.")
        return 0
    finally:
        for name in (lite, minio):
            _docker("rm", "-f", name, check=False)
        _docker("network", "rm", net, check=False)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-contained", action="store_true",
                    help="start MinIO and Litestream in containers and drive the "
                         "whole cycle; touches nothing in production")
    ap.add_argument("--negative", action="store_true",
                    help="stop the replicator BEFORE writing the marker; the run "
                         "passes only if the marker is then absent from the "
                         "restore. This is what makes a green run mean something")
    ap.add_argument("--settle", type=float, default=5.0,
                    help="seconds to wait after writing the marker before "
                         "restoring (default 5, the plan's figure)")
    args = ap.parse_args()
    if not args.self_contained:
        print(__doc__)
        return 2
    if not shutil.which("docker"):
        print("docker is not on PATH", file=sys.stderr)
        return 2
    return self_contained(args.settle, negative=args.negative)


if __name__ == "__main__":
    raise SystemExit(main())
