"""The off-site copy: that it is wired, and that its absence is audible.

WHY THIS FILE. `app/backup.py` has always called `push_offsite()` on every
successful pass, and `push_offsite` has always distinguished "nobody configured a
destination" from "the copy failed" — carefully, with a comment explaining why the
two must never look alike. It wrote that distinction into a report **nothing
read**. `_degradations` covered the corpus and LibreOffice and said nothing about
backups, and `PLATFORM_BACKUP_PUSH_CMD` appeared zero times in the production compose
file or its template.

So the machinery was complete, correct, and connected to nowhere: seven snapshots
a week, written to the same disk they protect, for as long as anyone cared to
leave it. That is the platform's single largest operational risk and it was
invisible from every surface.

These tests hold both halves. The first four are about the deployment being wired;
the rest are about the platform saying so when it is not — because a wiring is a
fact about one machine on one day, and the check is what makes it a promise.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from app import backup

INFRA = Path(__file__).resolve().parent.parent.parent / "infra"


def _read(name: str) -> str:
    p = INFRA / name
    assert p.exists(), f"{p} is missing"
    return p.read_text(encoding="utf-8")


# ── the deployment is wired ──────────────────────────────────────────────────

def test_production_passes_a_push_command_through_to_the_backend():
    compose = _read("docker-compose.prod.yml")
    assert "PLATFORM_BACKUP_PUSH_CMD:" in compose, (
        "the backend cannot copy anything off the box without this")
    assert "backup-push.sh:/srv/infra/backup-push.sh:ro" in compose, (
        "the push command names a path that must exist INSIDE the container; "
        "without the mount it points at nothing and the copy fails every night")


def test_the_credentials_have_a_place_that_is_not_the_repository():
    compose = _read("docker-compose.prod.yml")
    assert "RCLONE_CONFIG:" in compose
    assert "./secrets:/srv/secrets:ro" in compose, "read-only, and outside the image"
    # The directory must EXIST in the checkout, or Docker creates the bind mount
    # as a root-owned empty directory and the push finds no config rather than
    # failing loudly — the quiet failure this whole file exists to prevent.
    assert (INFRA / "secrets" / ".gitkeep").exists()


def test_the_image_carries_the_tool_that_does_the_copying():
    assert "rclone" in _read("ai-svc.Dockerfile"), (
        "push_offsite runs a command; without a client in the image there is "
        "nothing for it to run")


def test_the_template_documents_the_setup_rather_than_assuming_it():
    example = _read(".env.prod.example")
    for token in ("PLATFORM_BACKUP_PUSH_CMD", "PLATFORM_BACKUP_REMOTE", "rclone config"):
        assert token in example, f"{token} is not documented"
    # Commented out, not blank. `NAME=` is not the same as omitting NAME —
    # python-dotenv puts the key in the environment with the value "", and every
    # default in settings.py only fires when the key is ABSENT. This repository
    # has already paid for that four times.
    assert "#PLATFORM_BACKUP_PUSH_CMD=" in example
    assert "\nPLATFORM_BACKUP_PUSH_CMD=\n" not in example


# ── the absence is audible ───────────────────────────────────────────────────

def test_an_unconfigured_destination_is_reported_as_a_degradation(monkeypatch):
    monkeypatch.delenv("PLATFORM_BACKUP_PUSH_CMD", raising=False)
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    slugs = backup.health()
    assert any(s.startswith("backup_offsite_unconfigured") for s in slugs), slugs


def test_a_configured_destination_is_silent(monkeypatch):
    """ANTI-VACUITY. The assertion above would also pass over a `health()` that
    complained unconditionally, which is the same as not checking."""
    monkeypatch.setenv("PLATFORM_BACKUP_PUSH_CMD", "/srv/infra/backup-push.sh")
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    monkeypatch.setattr(backup, "_STATE",
                        {"last_run": None, "last_ok": None, "last_error": None,
                         "runs": 0, "offsite": {"pushed": True}})
    assert backup.health() == []


def test_a_failed_push_is_a_different_report_from_an_absent_one(monkeypatch):
    """`push_offsite` returns `None` for "nobody asked" and `False` for "it
    failed", and its docstring says the two must never look the same. They must
    not collapse on the way out either."""
    monkeypatch.setenv("PLATFORM_BACKUP_PUSH_CMD", "/srv/infra/backup-push.sh")
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    monkeypatch.setattr(backup, "_STATE",
                        {"last_run": None, "last_ok": None, "last_error": None,
                         "runs": 0, "offsite": {"pushed": False, "reason": "exit 1"}})
    slugs = backup.health()
    assert any(s.startswith("backup_offsite_failing") for s in slugs), slugs
    assert not any(s.startswith("backup_offsite_unconfigured") for s in slugs)


def test_backups_turned_off_says_that_and_nothing_else(monkeypatch):
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "0")
    assert backup.health() == [
        "backup_disabled: PLATFORM_BACKUP_AUTO is off, nothing is being copied"]


def test_a_stale_backup_is_reported_but_a_fresh_one_is_not(monkeypatch):
    import time
    monkeypatch.setenv("PLATFORM_BACKUP_PUSH_CMD", "/srv/infra/backup-push.sh")
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    fresh = time.time() - 3600
    stale = time.time() - (backup.STALE_AFTER_H + 5) * 3600

    monkeypatch.setattr(backup, "_STATE",
                        {"last_ok": fresh, "last_error": None, "runs": 1,
                         "offsite": {"pushed": True}})
    assert backup.health() == []

    monkeypatch.setattr(backup, "_STATE",
                        {"last_ok": stale, "last_error": None, "runs": 1,
                         "offsite": {"pushed": True}})
    assert any(s.startswith("backup_stale") for s in backup.health())


def test_a_fresh_process_is_not_accused_of_missing_a_backup(monkeypatch):
    """The scheduler's first pass is 60 s after boot. A process that has been up
    for a minute has not missed anything, and an alarm that fires on every
    restart is one nobody reads."""
    monkeypatch.setenv("PLATFORM_BACKUP_PUSH_CMD", "/srv/infra/backup-push.sh")
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    monkeypatch.setattr(backup, "_STATE",
                        {"last_ok": None, "last_error": None, "runs": 0,
                         "offsite": {"pushed": True}})
    assert backup.health() == []


def test_the_probe_reports_backup_state_and_never_blocks_on_it(monkeypatch):
    """A missing off-site copy is a reason to KNOW, not a reason to stop serving.
    It belongs on /health and must not turn /ready into a 503."""
    import app.main as main
    monkeypatch.delenv("PLATFORM_BACKUP_PUSH_CMD", raising=False)
    monkeypatch.setenv("PLATFORM_BACKUP_AUTO", "1")
    from app import data
    slugs = main._safe_degradations(data.get_store())
    assert any(s.startswith("backup_offsite_unconfigured") for s in slugs), slugs
    assert not any(s.startswith("backup") and s.startswith(main.BLOCKING_DEGRADATIONS)
                   for s in slugs)


def test_available_and_runnable_ask_the_same_function():
    """`phpp_bridge.soffice_available` used to re-implement `_soffice_bin` under a
    comment promising the two "cannot disagree". They disagreed the moment
    `_soffice_bin` grew a platform fallback: the recalc ran a real workbook while
    /health reported `libreoffice_missing`. A duplicated rule is a rule that will
    diverge."""
    import inspect
    from app import phpp_bridge
    src = inspect.getsource(phpp_bridge.soffice_available)
    assert "_soffice_bin()" in src, (
        "the availability check must ASK the resolver the recalc uses, not "
        "re-derive what it would answer")


# ── the restore drill ────────────────────────────────────────────────────────

DRILL = Path(__file__).resolve().parent.parent / "scripts" / "restore_drill.py"


def _make_db(path: Path, conversations: int) -> None:
    import sqlite3
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT, "
                   "owner TEXT, updated_at REAL)")
        db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY)")
        db.execute("CREATE TABLE uploads (file_id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE projects_phpp (id TEXT PRIMARY KEY)")
        for i in range(conversations):
            db.execute("INSERT INTO conversations VALUES (?,?,?,?)",
                       (f"c{i}", f"thread {i}", "alice@example.com", 1.0 + i))
        db.commit()


def _drill(snapshot: Path, live: Path) -> tuple:
    import subprocess
    r = subprocess.run([sys.executable, str(DRILL), "--snapshot", str(snapshot)],
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, "PLATFORM_DB_PATH": str(live)})
    return r.returncode, r.stdout + r.stderr


def test_the_drill_passes_a_snapshot_that_matches_its_source(tmp_path):
    live, snap = tmp_path / "live.sqlite3", tmp_path / "platform-x.sqlite3"
    _make_db(live, 3)
    _make_db(snap, 3)
    code, out = _drill(snap, live)
    assert code == 0, out
    assert "A RESTORE FROM THIS SNAPSHOT WOULD WORK" in out


def test_the_drill_passes_an_empty_snapshot_of_an_empty_instance(tmp_path):
    """A fresh deployment has no conversations, backs up correctly and restores
    correctly. The first version of this script demanded at least one row and
    failed on its very first run against a perfectly good snapshot — a drill that
    cries wolf is a drill nobody runs."""
    live, snap = tmp_path / "live.sqlite3", tmp_path / "platform-x.sqlite3"
    _make_db(live, 0)
    _make_db(snap, 0)
    code, out = _drill(snap, live)
    assert code == 0, out
    assert "a fresh instance, correctly backed up" in out


def test_the_drill_FAILS_on_an_empty_snapshot_of_a_populated_instance(tmp_path):
    """THE FAILURE IT EXISTS TO FIND: the backup is snapshotting a different
    database, or an empty one, while the platform has data. Without this
    assertion the two passing tests above prove only that the script runs."""
    live, snap = tmp_path / "live.sqlite3", tmp_path / "platform-x.sqlite3"
    _make_db(live, 42)
    _make_db(snap, 0)
    code, out = _drill(snap, live)
    assert code == 1, out
    assert "snapshot against the live database" in out
    assert "conversations 42->0" in out


def test_the_drill_FAILS_on_a_corrupt_snapshot(tmp_path):
    live, snap = tmp_path / "live.sqlite3", tmp_path / "platform-x.sqlite3"
    _make_db(live, 1)
    _make_db(snap, 1)
    # Truncate the middle of the file: SQLite's own integrity_check must object.
    raw = bytearray(snap.read_bytes())
    for i in range(2048, min(len(raw), 6144)):
        raw[i] = 0
    snap.write_bytes(bytes(raw))
    code, out = _drill(snap, live)
    assert code == 1, out


def test_the_drill_FAILS_when_a_table_is_missing(tmp_path):
    import sqlite3
    live, snap = tmp_path / "live.sqlite3", tmp_path / "platform-x.sqlite3"
    _make_db(live, 1)
    with sqlite3.connect(snap) as db:
        db.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT, "
                   "owner TEXT, updated_at REAL)")
        db.commit()
    code, out = _drill(snap, live)
    assert code == 1, out
    assert "essential tables" in out


# ── the two files that describe one destination must describe the SAME one ───
#
# Found 2026-09-02, wired but contradictory. `.env.prod.example` told the operator
# to create an rclone remote named `r2` and reasoned about Cloudflare's egress
# pricing; `backup-push.sh` fell back to a remote named `gdrive` and reasoned, at
# equal length and equal confidence, about why NOT to use R2. Both were committed,
# both were internally coherent, and following either one produced a destination
# the other did not expect.
#
# Every guard above asks "is it wired?". None asked "is it wired to the same
# place?" — so the contradiction sat there through the review that added them.

def _script() -> str:
    return _read("backup-push.sh")


def test_the_template_and_the_script_name_the_same_destination():
    """A remote name in one file and a different one in the other is not wiring."""
    import re

    example = _read(".env.prod.example")
    remotes_in_example = set(re.findall(r"^#?PLATFORM_BACKUP_REMOTE=(\w+):", example, re.M))
    assert remotes_in_example, "the template no longer shows a destination at all"

    # Whatever the script mentions as a usable destination must be among them.
    hinted = set(re.findall(r"\b(gdrive|r2|b2|s3|drive)[:\s]", _script()))
    stray = {h for h in hinted if h not in remotes_in_example and h != "drive"}
    assert not stray, (
        f"backup-push.sh names {sorted(stray)} but .env.prod.example configures "
        f"{sorted(remotes_in_example)}. An operator following the template creates "
        "a remote the script does not expect, which is how a backup silently goes "
        "to a bucket nobody watches.")


def test_the_push_script_keeps_no_destination_fallback():
    """Unset must refuse. A guessed backup destination is worse than none.

    The old line was `REMOTE="${PLATFORM_BACKUP_REMOTE:-gdrive:phcopilot-backups}"`,
    carrying a comment that claimed the default stopped a missing variable from
    pushing "to the wrong place". A hard-coded default IS the wrong place: it is a
    destination nobody named, chosen by a file rather than by an operator.
    """
    import re

    assign = re.search(r'^REMOTE=(.+)$', _script(), re.M)
    assert assign, "backup-push.sh no longer assigns REMOTE"
    assert ":-}" in assign.group(1) or assign.group(1).strip() in (
        '"${PLATFORM_BACKUP_REMOTE:-}"', '"${PLATFORM_BACKUP_REMOTE}"'), (
        f"REMOTE falls back to a hard-coded destination: {assign.group(1)}. "
        "Unset must refuse, not guess.")
    assert "refusing to guess" in _script(), (
        "the refusal message is gone, so an unset destination fails without "
        "saying what to set")


def _test_bash():
    import shutil
    if os.name == "nt":
        # System32/bash.exe is a WSL launcher, not a shell that accepts Windows
        # checkout paths. Git Bash is the native runner for these shell contracts.
        for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                for relative in ("Git/bin/bash.exe", "Programs/Git/bin/bash.exe"):
                    candidate = Path(base) / relative
                    if candidate.is_file():
                        return str(candidate)
        return None
    return shutil.which("bash")


@pytest.mark.skipif(not _test_bash(),
                    reason="needs bash to execute the push script")
@pytest.mark.parametrize("env,label", [
    ({}, "unset"),
    ({"PLATFORM_BACKUP_REMOTE": ""}, "blank — the documented .env hazard"),
])
def test_an_unset_destination_refuses_instead_of_pushing(env, label, tmp_path):
    """Executed, not read. The one property that must hold on the live box."""
    import subprocess

    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "rclone").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (stub / "rclone").chmod(0o755)

    e = dict(os.environ)
    e.pop("PLATFORM_BACKUP_REMOTE", None)
    e.update(env)
    e["PATH"] = f"{stub}{os.pathsep}{e['PATH']}"

    r = subprocess.run([_test_bash(), (INFRA / "backup-push.sh").as_posix(),
                        tmp_path.as_posix()], capture_output=True, text=True, env=e,
                       timeout=60)
    assert r.returncode != 0, (
        f"with the destination {label}, the script exited 0 — it pushed somewhere, "
        "or claimed to. `push_offsite` would record `pushed: true` and the platform "
        "would report a healthy off-site copy that does not exist.")
    assert "PLATFORM_BACKUP_REMOTE" in r.stderr, (
        f"it refused but did not name the variable to set: {r.stderr!r}")
