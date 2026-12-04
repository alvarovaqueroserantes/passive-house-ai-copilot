"""Getting something out of the process, and getting the backup off the box.

Both were holes rather than missing features. `grep -r "smtplib\\|sendgrid"` over
`ai-svc/app` returned nothing before `notify.py`, so a report the platform
rendered and an integrity record it computed both died where they were made. And
`backup.py` wrote its copies onto the same disk it was protecting — safe against
a mistake, useless against the disk.

The rule these tests exist to pin: **nothing here may ever raise into its
caller.** A notification that takes down the backup it was reporting on, or a
failed upload that loses the local copy, is strictly worse than silence.
"""
from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from app import backup, notify


# ── off by default, and inert rather than broken ─────────────────────────────

def test_mail_is_inert_until_configured(monkeypatch):
    monkeypatch.delenv("PLATFORM_SMTP_HOST", raising=False)
    monkeypatch.delenv("PLATFORM_NOTIFY_TO", raising=False)
    assert notify.configured() is False
    assert notify.send("subject", "body") == {"sent": False, "reason": "not_configured"}


def test_a_host_without_recipients_is_not_configured(monkeypatch):
    monkeypatch.setenv("PLATFORM_SMTP_HOST", "smtp.example.com")
    monkeypatch.delenv("PLATFORM_NOTIFY_TO", raising=False)
    assert notify.configured() is False


def test_recipients_accept_commas_and_semicolons(monkeypatch):
    monkeypatch.setenv("PLATFORM_NOTIFY_TO", "user-381e9b@example.com, user-c37755@example.com; user-5cd8e1@example.com ")
    assert notify.recipients() == ["user-381e9b@example.com", "user-c37755@example.com", "user-5cd8e1@example.com"]


def test_a_broken_mail_server_is_reported_never_raised(monkeypatch):
    """The whole point: a backup failure notification must not become a second
    failure. Port 9 is discard — nothing listens."""
    monkeypatch.setenv("PLATFORM_SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("PLATFORM_SMTP_PORT", "9")
    monkeypatch.setenv("PLATFORM_NOTIFY_TO", "someone@example.com")
    out = notify.send("x", "y", timeout=0.4)
    assert out["sent"] is False and out["reason"] != "not_configured"


def test_the_heartbeat_is_inert_without_a_url():
    assert notify.ping(None) == {"pinged": False, "reason": "not_configured"}


def test_a_broken_heartbeat_url_is_reported_never_raised():
    assert notify.ping("http://127.0.0.1:9/ping", timeout=0.4)["pinged"] is False


# ── the off-site push ────────────────────────────────────────────────────────

def test_not_configured_is_None_not_False(monkeypatch):
    """`None` means nobody asked for an off-site copy; `False` means one was
    asked for and did not happen. A report that cannot tell those apart lets a
    broken backup look like a deliberate choice."""
    monkeypatch.delenv(backup.PUSH_CMD, raising=False)
    assert backup.push_offsite()["pushed"] is None


def test_a_successful_push_receives_the_backup_directory(monkeypatch, tmp_path):
    marker = tmp_path / "got.txt"
    script = tmp_path / "push.py"
    script.write_text("import pathlib, sys\n"
                      f"pathlib.Path({str(marker)!r}).write_text(sys.argv[1])\n")
    monkeypatch.setenv(backup.PUSH_CMD, shlex.join([sys.executable, str(script)]))

    out = backup.push_offsite(tmp_path / "backups")
    assert out["pushed"] is True
    assert marker.read_text() == str(tmp_path / "backups")


def test_a_failing_push_is_reported_with_its_stderr(monkeypatch, tmp_path):
    script = tmp_path / "push.py"
    script.write_text('import sys\nprint("no such bucket", file=sys.stderr)\nsys.exit(3)\n')
    monkeypatch.setenv(backup.PUSH_CMD, shlex.join([sys.executable, str(script)]))

    out = backup.push_offsite(tmp_path)
    assert out["pushed"] is False
    assert "exit 3" in out["reason"]
    assert "no such bucket" in out["stderr"]


def test_a_missing_push_command_does_not_raise(monkeypatch, tmp_path):
    monkeypatch.setenv(backup.PUSH_CMD, str(tmp_path / "does-not-exist"))
    assert backup.push_offsite(tmp_path)["pushed"] is False


def test_the_command_is_not_run_through_a_shell(monkeypatch, tmp_path):
    """The command is operator config, but it is still split with `shlex` and run
    without a shell — so a path with a space is an argument, not two, and no
    metacharacter is ever interpreted.

    **This test used to pass on Windows while asking nothing.** It wrote a
    `#!/bin/sh` script and asserted a `touch`-ed victim file never appeared.
    Measured 2026-08-28 by calling `push_offsite` directly with the old payload:
    `shlex.split` is POSIX-mode, so it ate every backslash of the script path
    (`/path/to/push.sh` -> `C:UsersUser...push.sh`), the call returned
    `FileNotFoundError [WinError 2]`, and the victim was absent because *nothing
    had run*. A green with no question in it.

    So the command is now the running interpreter — `sys.executable`, which
    exists on both platforms and needs no exec bit or shebang — driving a helper
    that RECORDS the argv it was handed, and the separator is `&`, a command
    separator to `/bin/sh` and to `cmd.exe` alike, so one payload probes both.
    The first assertion is what makes the rest non-vacuous: if the command does
    not execute, the test now FAILS instead of passing — verified by rebinding
    `backup.subprocess.run` to a stub that raises `FileNotFoundError`, which
    leaves the old assertion green and this one red.

    Measured on Windows 2026-08-28, `subprocess.run` given this exact argv:
    shell=False (what `push_offsite` does) -> helper argv
    `["&", "<python>", "-c", "open(...)", "<target>"]`, no victim; the same
    line through `shell=True` -> helper argv `[]`, because cmd.exe cut the
    command at `&`, and **the victim file was created**. The payload therefore
    discriminates: it goes red if `push_offsite` ever grows a shell. The `/bin/sh`
    half of that claim is reasoning about a POSIX separator, not a measurement —
    this machine is Windows.
    """
    # A space in the command path, quoted: `shlex.split` must return ONE token.
    # If it split, the interpreter would be handed ".../a dir" and the push would
    # report False — which is why `pushed is True` also pins the space claim.
    home = tmp_path / "a dir with spaces"
    home.mkdir()
    helper = home / "record_argv.py"
    helper.write_text(
        "import json, pathlib, sys\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))\n"
    )
    marker = tmp_path / "argv.json"
    victim = tmp_path / "pwned"
    make_victim = "open(" + repr(str(victim)) + ", 'w').close()"
    monkeypatch.setenv(backup.PUSH_CMD, " ".join([
        shlex.quote(sys.executable), shlex.quote(str(helper)),
        shlex.quote(str(marker)), "&",
        shlex.quote(sys.executable), "-c", shlex.quote(make_victim),
    ]))

    out = backup.push_offsite(tmp_path / "backups")

    assert out["pushed"] is True, out       # it RAN — the old test never got here
    assert not victim.exists(), "the second command executed: this went via a shell"
    assert marker.exists(), "the helper never recorded its argv"
    argv = json.loads(marker.read_text())
    # the separator and the whole second command arrived as literal arguments…
    assert argv, "the helper was handed no arguments — a shell ate the tail at `&`"
    assert argv[0] == "&", argv
    assert argv[1] == sys.executable and argv[2] == "-c", argv
    assert argv[3] == make_victim, argv     # one argument, quotes and all
    # …and the backup directory is still last, where the callee expects it.
    assert argv[-1] == str(tmp_path / "backups"), argv


def test_a_push_that_hangs_is_bounded(monkeypatch, tmp_path):
    script = tmp_path / "push.py"
    script.write_text('import time\ntime.sleep(30)\n')
    monkeypatch.setenv(backup.PUSH_CMD, shlex.join([sys.executable, str(script)]))
    monkeypatch.setattr(backup, "PUSH_TIMEOUT_S", 0.5)
    out = backup.push_offsite(tmp_path)
    assert out["pushed"] is False and out["reason"] == "timeout"


# ── the backup copies bytes, not names ───────────────────────────────────────

def test_the_upload_backup_copies_blobs_not_their_hard_links(monkeypatch, tmp_path):
    """It walked the visible `{file_id}_{filename}` names, which are hard links
    to a blob — so the same bytes were stored once per name. Measured on the
    real store: 89 names over 24 blobs, 568 MB copied to protect 35 MB."""
    import os
    from app import backup as bk

    root = tmp_path / "ai-svc" / "data" / "uploads"
    (root / "blobs").mkdir(parents=True)
    body = b"PK\x03\x04" + b"x" * 4096
    sha = "a" * 64
    blob = root / "blobs" / sha
    blob.write_bytes(body)
    for fid in ("11" * 16, "22" * 16, "33" * 16):        # three names, one blob
        os.link(blob, root / f"{fid}_same.xlsx")
    (root / "legacy_no_blob.xlsx").write_bytes(b"older than content addressing")

    monkeypatch.setattr(bk, "REPO", tmp_path)

    dest = tmp_path / "backup"
    r = bk._backup_uploads(dest)

    assert r["blobs"] == 1
    assert r["loose"] == 1, "a file with no blob must still be copied"
    assert (dest / "blobs" / sha).read_bytes() == body
    assert (dest / "legacy_no_blob.xlsx").exists()
    # the three hard links are NOT copied — their bytes are already in the blob
    assert not list(dest.glob("*_same.xlsx"))
    assert r["bytes"] < 3 * len(body), "the same bytes were stored more than once"


def test_the_upload_backup_never_deletes(monkeypatch, tmp_path):
    """Recovering from a deletion is half of what a backup is for."""
    from app import backup as bk
    root = tmp_path / "ai-svc" / "data" / "uploads"
    root.mkdir(parents=True)
    (root / "still_here.xlsx").write_bytes(b"a")
    monkeypatch.setattr(bk, "REPO", tmp_path)

    dest = tmp_path / "backup"
    bk._backup_uploads(dest)
    (root / "still_here.xlsx").unlink()                  # the source loses it…
    bk._backup_uploads(dest)
    assert (dest / "still_here.xlsx").exists()           # …the backup does not
