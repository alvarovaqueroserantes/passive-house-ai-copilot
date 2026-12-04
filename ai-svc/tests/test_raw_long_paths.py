r"""`raw/` has files no bare Windows path can open, and the failure is a lie.

Measured 2026-09-11 on the 3,021-file archive: the longest path RELATIVE to the
archive root is 316 characters against a 260-character limit, so **no base
directory is short enough** — `C:\platform-raw` still strands 4 files. `rclone check`
reported 3,021 matching files and 0 differences at the same moment `pathlib`
reached 3,000, because rclone uses the extended-length prefix and bare `pathlib`
does not. A verified-complete copy and a half-read corpus are not a
contradiction; they are the normal state of this archive on Windows.

The failure mode matters more than the count, and it is not absence. Measured on
the one genuinely-lost document (a 274-character window/door specification, 7
pages):

    rglob / iterdir   returns the entry, no exception
    .exists()         False
    .is_file()        False
    open()            FileNotFoundError

So the path is listed and then denied. `for p in d.rglob("*.pdf"): if
p.is_file()` — the idiom used across the ingest modules — drops it in silence;
nothing raises, no count looks wrong, and the chunk simply never exists.

`common.long_path` is the fix and `common.extended` is the rule it applies. The
split exists because the canonical gate runs on Linux, where `long_path` returns
its argument untouched: a rule written only inside it would be a rule the gate
never executes. So the string rule is tested everywhere, and the filesystem
behaviour is tested on Windows, where it is real.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from data.rag import common  # noqa: E402

BS = chr(92)
PREFIX = BS * 2 + "?" + BS  # \\?\
ON_WINDOWS = os.name == "nt"


# ── the rule, tested on every platform including the Linux gate ──────────────

def test_extended_prefixes_a_plain_absolute_path():
    assert common.extended("C:" + BS + "x") == PREFIX + "C:" + BS + "x"


def test_extended_is_idempotent():
    """Applied twice it must not double the prefix: RAW is built from a value a
    caller may already have prefixed."""
    once = common.extended("C:" + BS + "x")
    assert common.extended(once) == once


def test_extended_leaves_a_unc_path_alone():
    """A UNC path already starts with two backslashes and has its own prefix
    form; prefixing it again would produce a path that resolves to nothing."""
    unc = BS * 2 + "server" + BS + "share" + BS + "file.pdf"
    assert common.extended(unc) == unc


def test_plain_path_inverts_extended():
    p = Path(common.extended("C:" + BS + "Users" + BS + "x"))
    assert str(common.plain_path(p)) == "C:" + BS + "Users" + BS + "x"


def test_plain_path_leaves_an_unprefixed_path_alone():
    p = Path("C:" + BS + "Users" + BS + "x")
    assert common.plain_path(p) == p


def test_the_prefix_constant_is_exactly_four_characters():
    """The whole defect class here is miscounting backslashes, so this asserts
    the VALUE rather than the literal — the part that kept going wrong."""
    assert common._EXT_PREFIX == PREFIX
    assert len(common._EXT_PREFIX) == 4
    assert common._EXT_PREFIX.count(BS) == 3


# ── the behaviour, tested where it is real ───────────────────────────────────

@pytest.mark.skipif(not ON_WINDOWS, reason="MAX_PATH is a Windows limit")
def test_a_long_path_is_listed_and_then_denied(tmp_path):
    """Reproduce the archive's failure exactly: a directory comfortably under
    the limit holding a file whose full path is over it.

    This is the shape that occurs in `raw/` — Passipedia names assets after the
    article slug — and it is the shape that lies, because `scandir` on the short
    parent succeeds and every subsequent question about the entry fails.
    """
    name = "w" * 200 + ".pdf"
    target = tmp_path / name
    assert len(str(target)) > 260, f"only got {len(str(target))}"

    Path(common.extended(str(target))).write_bytes(b"%PDF-1.4 ")

    # Listed.
    assert name in [p.name for p in tmp_path.iterdir()]
    assert any(p.name == name for p in tmp_path.rglob("*"))

    # Then denied — no exception, just two false answers.
    assert target.exists() is False
    assert target.is_file() is False
    with pytest.raises(OSError):
        target.open("rb")

    # The idiom the ingest modules use drops it, and that is the whole bug.
    assert [p for p in tmp_path.rglob("*.pdf") if p.is_file()] == []

    # Through long_path every one of those answers is correct.
    fixed = common.long_path(target)
    assert fixed.exists() is True
    assert fixed.is_file() is True
    assert fixed.read_bytes().startswith(b"%PDF")
    assert [p for p in common.long_path(tmp_path).rglob("*.pdf")
            if p.is_file()] != []


@pytest.mark.skipif(not ON_WINDOWS, reason="the prefix is applied on Windows only")
def test_raw_carries_the_prefix_on_windows():
    assert str(common.RAW).startswith(PREFIX)


@pytest.mark.skipif(ON_WINDOWS, reason="the no-op branch is the non-Windows one")
def test_long_path_is_a_no_op_off_windows():
    """POSIX has no MAX_PATH, and the prefix there would be a literal directory
    name. The gate runs here, so this is the branch it checks."""
    p = Path("/tmp/x")
    assert common.long_path(p) == p
    assert not str(common.RAW).startswith(PREFIX)
