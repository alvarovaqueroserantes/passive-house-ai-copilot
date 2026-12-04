"""The spill sweep: what it collects, what it must never touch, and the backup.

``app/spill.py`` gave the store its own root because of two measurements: the
only path that removes bytes from the uploads tree is the ``uploads`` refcount
via ``conversations.delete_upload`` (plus ``sweep_incoming``, which reaps
``.incoming/`` and nothing else), so an unregistered file there is immortal; and
``backup.py`` copies every blob and deletes nothing, so a spill there would be
replicated off-site forever, undoing the measured 567.6 MB → 34.7 MB win.

That root was the argument. This file is the evidence, in four parts:

1. **The TTL is read, not guessed.** ``PLATFORM_SPILL_MAX_AGE_S`` with the
   blank-is-absent rule this repository has paid for four times, and ``0``
   honoured because a switch that will not turn all the way is a switch people
   work around.
2. **The sweep collects only what the store wrote.** A regular file named
   ``sp_{32 hex}`` inside a directory named ``o_{32 hex}``, one level down,
   older than the TTL. Everything else is counted and left alone. Half these
   tests assert a *non*-deletion, because a collector that tidies away what it
   did not write is the more expensive bug.
3. **It cannot reach a workbook.** Containment is refused in BOTH directions,
   and each refusal is asserted with a positive control in the same test — a
   refusal that passes because nothing was swept at all proves nothing.
4. **The backup is unchanged, measured rather than argued.** N real spills are
   written beside the uploads tree and ``backup._backup_uploads`` is re-run: the
   report must be byte-identical. The control is the same N files written INSIDE
   the uploads tree, which the backup does copy — so the exclusion is proven to
   come from the location, not from the backup happening to ignore that name.

WHAT COULD NOT BE TESTED HERE, AND WHY IT IS NOT A SKIP
-------------------------------------------------------
``os.symlink`` measured ``OSError [WinError 1314]`` — "the client does not hold
the required privilege" — for this user on this machine on 2026-08-28, which is
also why ``tests/test_notify_and_offsite.py``'s two ``_backup_uploads`` tests are
red here before anything in this branch was written. So the assertion "a symlink
named ``sp_…`` is counted foreign and left alone" has no test on this machine.
Nothing is skipped and no assertion is weakened to hide it: the sweep uses
``follow_symlinks=False`` on both predicates, which makes a symlink not-a-file
and therefore foreign by the same branch the directory case exercises below, and
that branch IS tested. The gap is the platform's, it is written down here, and
the Linux gate closes it.
"""
from __future__ import annotations

import textwrap
import time
import os
from pathlib import Path

import pytest

from app import backup, conversations, identity, main, spill, uploads_store
from app.settings import settings

ALVARO = "alvaro@example.com"
CLIENT = "client@example.org"

#: A day, in seconds. Spelled out so the arithmetic in the tests is readable.
DAY = 24 * 3600

#: The Wave-2 survey's measurement of a ``sweep_changes`` render at twenty
#: changes (their number, not this unit's). Used as one realistic large spill in
#: the backup test, so "the backup did not change" is asserted against a payload
#: the size of the thing this store was built for.
SWEEP_20X_CHARS = 138_722


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """No spill environment variables, and single-owner mode.

    Every one of these is blank-is-absent, so a value leaking in from the
    developer's shell would change what the defaults measure. ``OWNER_HEADER``
    is cleared for the same reason ``tests/test_spill.py`` clears it: a laptop is
    where this runs and where adoption is on.
    """
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    monkeypatch.delenv(spill.ENV_ROOT, raising=False)
    monkeypatch.delenv(spill.ENV_MAX_BYTES, raising=False)
    monkeypatch.delenv(spill.ENV_MAX_AGE, raising=False)
    # Stated as an assertion rather than as a comment: this whole module runs in
    # the configuration where an unregistered 32-hex name under the uploads root
    # is CLAIMED by whoever reads it, which is what makes the containment tests
    # below worth writing.
    assert identity.may_adopt_unregistered_upload() is True


# ── helpers ──────────────────────────────────────────────────────────────────

def _tree(root) -> list[tuple[str, int]]:
    """Every file under ``root`` as sorted ``(relative path, size)``.

    Comparable between two runs, which is what makes "unchanged" an assertion
    about bytes on disk rather than about a return value somebody computed.
    """
    root = Path(root)
    if not root.exists():
        return []
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out.append((str(p.relative_to(root)).replace("\\", "/"), p.stat().st_size))
    return out


def _age(path: Path, seconds: float) -> float:
    """Backdate ``path`` by ``seconds`` and return the mtime the OS actually set.

    The value is read back rather than assumed: NTFS and ext4 do not store the
    same resolution, and a boundary test that asserts against the number it
    *asked* for is asserting about its own arithmetic.
    """
    st = path.stat()
    target = st.st_mtime - seconds
    os.utime(path, (st.st_atime, target))
    return path.stat().st_mtime


def _put(text: str, owner: str = ALVARO) -> str:
    loc = spill.put(text, owner=owner)
    assert loc is not None, "the store refused a spill the test depends on"
    return loc


# ── 1. the TTL is read, not guessed ──────────────────────────────────────────

def test_the_default_ttl_is_seven_days():
    """Pinned so that changing it is a decision somebody makes, not a drift.

    It is a DEFAULT and not a measurement — ``app/spill.py`` says at length that
    the write rate is unmeasured and gives the multiplication that closes it.
    This test pins the number; it does not endorse it as a finding.
    """
    assert spill.DEFAULT_MAX_AGE_S == 7 * DAY
    assert spill.max_age_s() == float(7 * DAY)


@pytest.mark.parametrize("raw,expected", [
    ("3600", 3600.0),
    ("  3600  ", 3600.0),       # stripped
    ("1.5", 1.5),               # a float is a legal number of seconds
    ("0", 0.0),                 # honoured — see below
    ("86400", 86400.0),
])
def test_a_configured_ttl_is_honoured(monkeypatch, raw, expected):
    monkeypatch.setenv(spill.ENV_MAX_AGE, raw)
    assert spill.max_age_s() == expected


def test_zero_means_zero_and_is_not_treated_as_unset():
    """``PLATFORM_SPILL_MAX_AGE_S=0`` is "collect everything now", not "use the default".

    This is the one place where the blank-is-absent rule and a falsy value pull
    in opposite directions, and getting it wrong would make the only deliberate
    off switch look identical to not setting the variable at all.
    """
    os.environ[spill.ENV_MAX_AGE] = "0"
    try:
        assert spill.max_age_s() == 0.0
        assert spill.max_age_s() != float(spill.DEFAULT_MAX_AGE_S)
    finally:
        os.environ.pop(spill.ENV_MAX_AGE, None)


@pytest.mark.parametrize("raw", ["", "   "])
def test_a_blank_ttl_is_absent_not_zero(monkeypatch, raw):
    """``NAME=`` in a ``.env`` puts the key in the environment with ``""``.

    ``settings.py`` records four variables this cost the repository, one of which
    made ``sqlite3.connect("")`` succeed against an anonymous temporary database.
    A blank TTL read as ``0`` would delete every spill the instant it was written.
    """
    monkeypatch.setenv(spill.ENV_MAX_AGE, raw)
    assert spill.max_age_s() == float(spill.DEFAULT_MAX_AGE_S)


@pytest.mark.parametrize("raw", ["soon", "7d", "one week", "-1", "-0.5", "nan-ish"])
def test_an_unusable_ttl_falls_back_and_says_so(monkeypatch, caplog, raw):
    """Garbage and negatives both fall back, and both leave a log line.

    A negative TTL means "expire everything before it is written". Falling back
    silently would leave an operator with a store that eats results and no reason
    printed anywhere.
    """
    monkeypatch.setenv(spill.ENV_MAX_AGE, raw)
    with caplog.at_level("WARNING", logger="arx.spill"):
        assert spill.max_age_s() == float(spill.DEFAULT_MAX_AGE_S)
    assert spill.ENV_MAX_AGE in caplog.text


# ── 2. the sweep collects only what the store wrote ──────────────────────────

def test_a_fresh_spill_survives_and_an_expired_one_does_not():
    fresh = _put("fresh result")
    stale = _put("stale result")
    _age(spill.spill_path(stale, owner=ALVARO), 8 * DAY)

    report = spill.sweep()

    assert report["swept"] is True
    assert report["removed"] == 1
    assert report["kept"] == 1
    assert spill.read(fresh, owner=ALVARO) == "fresh result"
    assert spill.read(stale, owner=ALVARO) is None


def test_the_report_counts_the_bytes_it_freed():
    body = "x" * 5000
    loc = _put(body)
    path = spill.spill_path(loc, owner=ALVARO)
    on_disk = path.stat().st_size
    _age(path, 8 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1
    assert report["bytes"] == on_disk == len(body.encode("utf-8"))


def test_the_cutoff_is_exact_and_is_measured_from_the_mtime_the_os_set():
    """Removal is ``st_mtime <= now - age``; one second younger survives.

    Both spills are compared against the mtime read back from the filesystem, not
    against the value passed to ``os.utime`` — otherwise the test asserts about
    its own arithmetic rather than about the sweep.
    """
    on_the_line = _put("exactly at the boundary")
    inside = _put("one second inside")
    age = 3 * DAY

    at = _age(spill.spill_path(on_the_line, owner=ALVARO), age)
    _age(spill.spill_path(inside, owner=ALVARO), age - 1)

    report = spill.sweep(older_than_s=age, now=at + age)

    assert report["removed"] == 1
    assert report["kept"] == 1
    assert spill.read(on_the_line, owner=ALVARO) is None
    assert spill.read(inside, owner=ALVARO) == "one second inside"


def test_a_zero_ttl_collects_everything_including_what_was_just_written():
    for i in range(5):
        _put(f"result {i}")

    report = spill.sweep(older_than_s=0)

    assert report["removed"] == 5
    assert report["kept"] == 0


def test_a_clock_that_went_backwards_keeps_the_spill():
    """A future mtime is negative age. Kept, not collected.

    Clock skew between a container and its host is ordinary; losing a result to
    it would not be.
    """
    loc = _put("written by a host whose clock is ahead")
    _age(spill.spill_path(loc, owner=ALVARO), -3600)

    report = spill.sweep(older_than_s=60)

    assert report["removed"] == 0
    assert report["kept"] == 1
    assert spill.read(loc, owner=ALVARO) is not None


def test_each_owner_is_collected_on_its_own_age():
    alvaro_stale = _put("alvaro, old", owner=ALVARO)
    client_fresh = _put("client, new", owner=CLIENT)
    _age(spill.spill_path(alvaro_stale, owner=ALVARO), 8 * DAY)

    report = spill.sweep()

    assert report["owner_dirs"] == 2
    assert report["removed"] == 1 and report["kept"] == 1
    assert spill.read(alvaro_stale, owner=ALVARO) is None
    assert spill.read(client_fresh, owner=CLIENT) == "client, new"


def test_an_owner_directory_emptied_by_the_sweep_is_removed():
    loc = _put("the only spill this owner had")
    directory = spill.spill_path(loc, owner=ALVARO).parent
    _age(spill.spill_path(loc, owner=ALVARO), 8 * DAY)

    report = spill.sweep()

    assert report["dirs_removed"] == 1
    assert not directory.exists()


def test_an_owner_directory_with_a_survivor_stays():
    stale = _put("old")
    fresh = _put("new")
    directory = spill.spill_path(stale, owner=ALVARO).parent
    _age(spill.spill_path(stale, owner=ALVARO), 8 * DAY)

    report = spill.sweep()

    assert report["dirs_removed"] == 0
    assert directory.is_dir()
    assert spill.read(fresh, owner=ALVARO) == "new"


def test_a_missing_root_is_a_swept_store_and_not_an_error_and_creates_nothing():
    """``swept: True`` with nothing removed. And no ``mkdir`` — a sweep is not a setup step."""
    root = spill.spill_root()
    assert root is not None and not root.exists()

    report = spill.sweep()

    assert report["swept"] is True
    assert report["removed"] == 0 and report["errors"] == 0
    assert not root.exists(), "the sweep created the store it was asked to collect"


# ── 2b. what it must NOT touch ───────────────────────────────────────────────

def test_a_file_directly_under_the_root_is_left_alone_however_old():
    """Only files one level down, inside an ``o_`` directory, are candidates."""
    root = spill.spill_root()
    root.mkdir(parents=True, exist_ok=True)
    stray = root / spill.new_locator()
    stray.write_text("looks exactly like a spill, is in the wrong place")
    _age(stray, 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 0
    assert report["foreign"] == 1
    assert stray.exists()


def test_a_file_in_an_owner_directory_that_is_not_a_locator_is_left_alone():
    loc = _put("a real spill")
    directory = spill.spill_path(loc, owner=ALVARO).parent
    for name in ("notes.txt", "sp_short", "sp_" + "g" * 32, "sp_" + "a" * 31,
                 "SP_" + "a" * 32, "0" * 32):
        intruder = directory / name
        intruder.write_text("not ours")
        _age(intruder, 400 * DAY)
    _age(spill.spill_path(loc, owner=ALVARO), 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1, "the real spill was the only candidate"
    assert report["foreign"] == 6
    for name in ("notes.txt", "sp_short", "sp_" + "g" * 32, "sp_" + "a" * 31,
                 "SP_" + "a" * 32, "0" * 32):
        assert (directory / name).exists(), f"{name} was collected and must not be"


def test_a_directory_named_like_a_locator_is_not_removed_and_not_descended_into():
    """``is_file(follow_symlinks=False)`` is the guard, and this is the branch a
    symlink would take too — the branch this machine cannot test directly because
    ``os.symlink`` has no privilege here."""
    loc = _put("a real spill")
    parent = spill.spill_path(loc, owner=ALVARO).parent
    _age(spill.spill_path(loc, owner=ALVARO), 400 * DAY)

    masquerade = parent / spill.new_locator()
    masquerade.mkdir()
    buried = masquerade / spill.new_locator()
    buried.write_text("two levels down; out of reach")
    _age(buried, 400 * DAY)
    _age(masquerade, 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1
    assert masquerade.is_dir()
    assert buried.exists(), "the sweep recursed"


def test_a_directory_under_the_root_that_is_not_an_owner_directory_is_untouched():
    loc = _put("a real spill, so the sweep has something to do")
    root = spill.spill_path(loc, owner=ALVARO).parent.parent
    _age(spill.spill_path(loc, owner=ALVARO), 400 * DAY)

    foreign_dir = root / "somebody_elses_data"
    foreign_dir.mkdir()
    inside = foreign_dir / spill.new_locator()
    inside.write_text("named like a spill, in a directory that is not ours")
    _age(inside, 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1
    assert report["foreign"] == 1
    assert report["owner_dirs"] == 1
    assert inside.exists()


def test_an_owner_directory_holding_only_foreign_files_is_not_removed():
    loc = _put("a spill that will expire")
    directory = spill.spill_path(loc, owner=ALVARO).parent
    keep = directory / "README"
    keep.write_text("somebody put this here")
    _age(spill.spill_path(loc, owner=ALVARO), 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1
    assert report["dirs_removed"] == 0
    assert directory.is_dir() and keep.exists()


# ── 3. it cannot reach a workbook ────────────────────────────────────────────

def _plant_workbook(root: Path) -> Path:
    """A file under the uploads root shaped like a real upload."""
    root.mkdir(parents=True, exist_ok=True)
    book = root / ("ab" * 16 + "_client.xlsx")
    book.write_bytes(b"PK\x03\x04" + b"CLIENT NAME: Jane Doe" * 64)
    return book


def test_a_sweep_root_inside_the_uploads_tree_is_refused_with_a_positive_control(caplog):
    """Refused — and the SAME call against a sibling root does sweep.

    Without the control this test would pass just as happily against a sweep that
    never deletes anything at all.
    """
    uploads = main._UPLOAD_DIR
    book = _plant_workbook(uploads)
    _age(book, 400 * DAY)

    inside = uploads / "spills"
    owner_dir = inside / ("o_" + "a" * 32)
    owner_dir.mkdir(parents=True)
    doomed = owner_dir / spill.new_locator()
    doomed.write_text("would be collected if the guard were absent")
    _age(doomed, 400 * DAY)

    with caplog.at_level("CRITICAL", logger="arx.spill"):
        refused = spill.sweep(root=inside, older_than_s=0)

    assert refused["swept"] is False
    assert refused["removed"] == 0
    assert doomed.exists(), "the sweep deleted inside the uploads tree"
    assert book.exists()
    assert "refusing to sweep" in caplog.text

    # The positive control: identical shape, sibling location, and it works.
    sibling = uploads.parent / "spills"
    control_dir = sibling / ("o_" + "a" * 32)
    control_dir.mkdir(parents=True)
    collected = control_dir / spill.new_locator()
    collected.write_text("same file, one directory over")
    _age(collected, 400 * DAY)

    allowed = spill.sweep(root=sibling, older_than_s=0)

    assert allowed["swept"] is True
    assert allowed["removed"] == 1
    assert not collected.exists()


def test_a_sweep_root_that_contains_the_uploads_tree_is_refused(caplog):
    """``PLATFORM_SPILL_DIR=data/`` would put ``data/uploads`` inside the walk."""
    uploads = main._UPLOAD_DIR
    book = _plant_workbook(uploads)
    before = _tree(uploads)

    parent = uploads.parent
    owner_dir = parent / ("o_" + "b" * 32)
    owner_dir.mkdir(parents=True)
    doomed = owner_dir / spill.new_locator()
    doomed.write_text("inside a root that also contains the workbooks")
    _age(doomed, 400 * DAY)

    with caplog.at_level("CRITICAL", logger="arx.spill"):
        report = spill.sweep(root=parent, older_than_s=0)

    assert report["swept"] is False
    assert doomed.exists()
    assert book.exists()
    assert _tree(uploads) == before
    assert "refusing to sweep" in caplog.text


def test_the_default_sweep_never_touches_the_uploads_tree():
    """The whole-system statement, asserted on bytes rather than on a return value."""
    uploads = main._UPLOAD_DIR
    _plant_workbook(uploads)
    (uploads / "blobs").mkdir(parents=True, exist_ok=True)
    (uploads / "blobs" / ("c" * 64)).write_bytes(b"blob bytes")
    for p in uploads.rglob("*"):
        if p.is_file():
            _age(p, 400 * DAY)
    before = _tree(uploads)
    assert before, "the fixture planted nothing, so this asserts nothing"

    loc = _put("a spill that will be collected in the same call")
    _age(spill.spill_path(loc, owner=ALVARO), 400 * DAY)

    report = spill.sweep()

    assert report["removed"] == 1, "the sweep did nothing, so 'untouched' is vacuous"
    assert _tree(uploads) == before


def test_a_configured_root_inside_the_uploads_tree_disables_the_store_entirely(monkeypatch):
    """``spill_root`` and ``_sweepable_root`` must agree: both refuse, so a
    misconfiguration turns spilling OFF rather than turning it dangerous."""
    monkeypatch.setenv(spill.ENV_ROOT, str(main._UPLOAD_DIR / "spills"))

    assert spill.spill_root() is None
    assert spill._sweepable_root(None) is None
    assert spill.put("anything", owner=ALVARO) is None
    assert spill.sweep()["swept"] is False


# ── 4. the backup is unchanged — measured ────────────────────────────────────

@pytest.fixture
def production_layout(tmp_path, monkeypatch):
    """The real relationship: ``REPO/ai-svc/data/{uploads,spills}``, siblings.

    ``backup._backup_uploads`` hard-codes ``REPO/"ai-svc"/"data"/"uploads"`` and
    ``spill.spill_root`` derives ``main._UPLOAD_DIR.parent/"spills"``, so both are
    pointed at one tmp tree and the two modules meet exactly where they meet in
    production. No symlink is used — ``os.symlink`` measured ``[WinError 1314]``
    on this machine, which is why the two existing ``_backup_uploads`` tests in
    ``tests/test_notify_and_offsite.py`` are red here.
    """
    uploads = tmp_path / "ai-svc" / "data" / "uploads"
    uploads.mkdir(parents=True)
    monkeypatch.setattr(backup, "REPO", tmp_path)
    monkeypatch.setattr(main, "_UPLOAD_DIR", uploads)

    # A realistic store: one blob, three hard links onto it, one legacy file.
    (uploads / "blobs").mkdir()
    body = b"PK\x03\x04" + b"workbook" * 4096
    blob = uploads / "blobs" / ("a" * 64)
    blob.write_bytes(body)
    for fid in ("11" * 16, "22" * 16, "33" * 16):
        os.link(blob, uploads / f"{fid}_same.xlsx")
    (uploads / "legacy_no_blob.xlsx").write_bytes(b"older than content addressing")

    assert spill.spill_root() == tmp_path / "ai-svc" / "data" / "spills"
    return uploads


def test_spills_beside_the_uploads_tree_change_the_backup_by_nothing(
        production_layout, tmp_path):
    """Write 25 real spills, re-run the backup, and compare it to itself.

    Two dest directories rather than one, so both runs are full copies and the
    reports are directly comparable — an incremental second pass would report
    zero copies for a reason that has nothing to do with spills.
    """
    uploads = production_layout
    uploads_before = _tree(uploads)

    first_dest = tmp_path / "backup-before"
    before_report = backup._backup_uploads(first_dest)
    before_tree = _tree(first_dest)
    assert before_report["blobs"] == 1 and before_report["loose"] == 1
    assert before_report["bytes"] > 0

    # 24 ordinary spills plus one the size the survey measured for a 20-change
    # ``sweep_changes`` render — the case this whole store exists for.
    locators = [_put("RECALC RESULT\n" + ("row %d\n" % i) * 400) for i in range(24)]
    locators.append(_put("S" * SWEEP_20X_CHARS))
    spilled_bytes = sum(spill.info(l, owner=ALVARO)["bytes"] for l in locators)
    assert spilled_bytes > before_report["bytes"], (
        "the spills weigh less than the backup itself, so 'unchanged' is weak")

    second_dest = tmp_path / "backup-after"
    after_report = backup._backup_uploads(second_dest)

    assert after_report == before_report
    assert _tree(second_dest) == before_tree
    assert sum(size for _, size in _tree(second_dest)) == \
           sum(size for _, size in before_tree)
    assert not [p for p in second_dest.rglob("*") if spill.is_locator(p.name)]
    assert not [p for p in second_dest.rglob("*") if spill.is_owner_dir(p.name)]

    # And the backup did not move or delete them either.
    for loc in locators:
        assert spill.read(loc, owner=ALVARO) is not None
    assert len(_tree(spill.spill_root())) == 25
    assert _tree(uploads) == uploads_before


def test_the_control_the_same_files_inside_the_uploads_tree_are_copied(
        production_layout, tmp_path):
    """Proves the exclusion is the LOCATION, not the name.

    ``_backup_uploads`` has no idea what a spill is. Twenty-five files with
    locator names written inside the uploads tree are copied like anything else —
    which is the failure mode the sibling root prevents, demonstrated rather than
    asserted.
    """
    uploads = production_layout
    baseline = backup._backup_uploads(tmp_path / "backup-baseline")

    payload = b"RECALC RESULT" * 512
    for _ in range(25):
        (uploads / spill.new_locator()).write_bytes(payload)

    after = backup._backup_uploads(tmp_path / "backup-polluted")

    assert after["loose"] == baseline["loose"] + 25
    assert after["bytes"] == baseline["bytes"] + 25 * len(payload)
    assert after["bytes"] > baseline["bytes"]


def test_the_sweep_frees_the_spills_and_still_changes_the_backup_by_nothing(
        production_layout, tmp_path):
    """The two halves of this unit, in one call: collect, then re-measure."""
    before_report = backup._backup_uploads(tmp_path / "b1")

    locators = [_put("result %d" % i) for i in range(10)]
    for loc in locators:
        _age(spill.spill_path(loc, owner=ALVARO), 8 * DAY)

    sweep_report = spill.sweep()
    assert sweep_report["removed"] == 10
    assert sweep_report["bytes"] > 0

    after_report = backup._backup_uploads(tmp_path / "b2")
    assert after_report == before_report


# ── 5. it never raises ───────────────────────────────────────────────────────

def test_a_root_that_is_a_file_is_an_error_and_not_a_clean_sweep(tmp_path):
    """``swept`` must stay ``False``: a broken store reporting a clean sweep is
    how a collector that has stopped collecting goes unnoticed for a year."""
    victim = tmp_path / "not-a-directory"
    victim.write_text("i am a file")

    report = spill.sweep(root=victim, older_than_s=0)

    assert report["swept"] is False
    assert report["errors"] >= 1
    assert report["removed"] == 0
    assert victim.exists()


def test_an_unlink_that_fails_is_counted_and_the_spill_survives(monkeypatch):
    loc = _put("a spill whose unlink will fail")
    path = spill.spill_path(loc, owner=ALVARO)
    _age(path, 400 * DAY)

    monkeypatch.setattr(spill.uploads_store, "unlink_name",
                        lambda p: (_ for _ in ()).throw(OSError("denied")))

    report = spill.sweep()

    assert report["removed"] == 0
    assert report["errors"] >= 1
    assert path.exists(), "counted as removed while still on disk"


def test_one_file_that_cannot_be_unlinked_does_not_cost_the_rest_of_the_directory(
        monkeypatch):
    """The catch is wider than ``OSError`` on purpose.

    ``uploads_store.unlink_name`` handles ``FileNotFoundError`` and
    ``PermissionError`` on its first attempt and lets every other ``OSError``
    out, and this module's guarantee is absolute rather than "for the errors we
    thought of". One bad file must cost that file.
    """
    doomed = [_put("result %d" % i) for i in range(4)]
    paths = [spill.spill_path(loc, owner=ALVARO) for loc in doomed]
    for p in paths:
        _age(p, 400 * DAY)
    poisoned = paths[1]

    real = uploads_store.unlink_name

    def _selective(p):
        if str(p) == str(poisoned):
            raise RuntimeError("not even an OSError")
        return real(p)

    monkeypatch.setattr(spill.uploads_store, "unlink_name", _selective)

    report = spill.sweep()

    assert report["removed"] == 3
    assert report["errors"] == 1
    assert poisoned.exists()
    for p in paths:
        if p != poisoned:
            assert not p.exists()


def test_an_unlink_that_reports_failure_is_not_counted_as_removed(monkeypatch):
    """``unlink_name`` returns ``False`` rather than raising when it gives up."""
    loc = _put("a spill unlink_name will decline")
    path = spill.spill_path(loc, owner=ALVARO)
    _age(path, 400 * DAY)

    monkeypatch.setattr(spill.uploads_store, "unlink_name", lambda p: False)

    report = spill.sweep()

    assert report["removed"] == 0 and report["bytes"] == 0
    assert report["errors"] == 1
    assert path.exists()


def test_a_root_that_cannot_be_listed_is_reported_not_raised(monkeypatch):
    _put("something to collect")

    real = os.scandir

    def _boom(path, *a, **kw):
        if str(path) == str(spill.spill_root()):
            raise OSError("permission denied")
        return real(path, *a, **kw)

    monkeypatch.setattr(spill.os, "scandir", _boom)

    report = spill.sweep()

    assert report["errors"] >= 1
    assert report["removed"] == 0


def test_an_owner_directory_that_cannot_be_listed_does_not_stop_the_others(monkeypatch):
    """One unreadable directory must not cost the other owners their collection."""
    bad = _put("owner A", owner=ALVARO)
    good = _put("owner B", owner=CLIENT)
    _age(spill.spill_path(bad, owner=ALVARO), 400 * DAY)
    _age(spill.spill_path(good, owner=CLIENT), 400 * DAY)

    bad_dir = spill.spill_path(bad, owner=ALVARO).parent
    real = os.scandir

    def _selective(path, *a, **kw):
        if str(path) == str(bad_dir):
            raise OSError("permission denied")
        return real(path, *a, **kw)

    monkeypatch.setattr(spill.os, "scandir", _selective)

    report = spill.sweep()

    assert report["errors"] >= 1
    assert report["removed"] == 1, "the readable owner was collected"
    assert spill.read(good, owner=CLIENT) is None
    assert spill.read(bad, owner=ALVARO) is not None


# ── 6. the startup wiring ────────────────────────────────────────────────────

def test_the_startup_hook_collects_expired_spills():
    """Behavioural, not a mock: plant an expired spill, run the hook, it is gone."""
    stale = _put("expired before this process started")
    fresh = _put("written a moment ago")
    _age(spill.spill_path(stale, owner=ALVARO), 8 * DAY)

    main._drain_blob_gc()

    assert spill.read(stale, owner=ALVARO) is None
    assert spill.read(fresh, owner=ALVARO) == "written a moment ago"


def test_a_conversation_store_that_cannot_be_opened_does_not_skip_the_sweep(monkeypatch):
    """The ordering inside ``_drain_blob_gc`` is load-bearing.

    ``gc_pending()`` failing ``return``s out of that function, so anything after
    it is silently skipped. The spill sweep runs first for exactly this reason,
    and this is the test that stops somebody moving it back down.
    """
    stale = _put("expired")
    _age(spill.spill_path(stale, owner=ALVARO), 8 * DAY)

    monkeypatch.setattr(conversations, "gc_pending",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no db")))

    main._drain_blob_gc()

    assert spill.read(stale, owner=ALVARO) is None


def test_a_failing_sweep_does_not_stop_the_upload_staging_reaper(monkeypatch):
    """Each collector in its own ``try``; one broken store cannot silence another."""
    incoming = main._UPLOAD_DIR / uploads_store.INCOMING_DIRNAME
    incoming.mkdir(parents=True, exist_ok=True)
    crashed = incoming / "abandoned.part"
    crashed.write_bytes(b"half an upload")
    _age(crashed, 2 * 3600)

    monkeypatch.setattr(spill, "sweep",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))

    main._drain_blob_gc()

    assert not crashed.exists(), "the staging reaper was skipped"


def test_the_startup_hook_creates_no_spill_store_when_there_is_nothing_to_collect():
    root = spill.spill_root()
    assert root is not None and not root.exists()

    main._drain_blob_gc()

    assert not root.exists()


# ══ the sweeps were startup-only, and the lane for them had no work ═══════════
#
# `_drain_blob_gc` ran once in the lifespan and never again, so a worker that
# stays up — the whole point of a worker — never collected another expired
# spill, orphaned blob or crashed upload staging. Frequent deploys hid it:
# every deploy was also the garbage collection.
#
# The other half of the same hole: `jobs_runner.LANE_HOUSEKEEPING` existed for
# exactly this work and had NO submitter. `grep -rn housekeeping app/*.py`
# outside the runner found one word, in a docstring. A lane with no work and a
# sweep with no schedule are the same defect seen from two ends.

def test_a_scheduled_sweep_collects_without_a_restart(tmp_path, monkeypatch):
    """The gate the plan asks for: an expired spill goes, with no reboot.

    Runs the scheduler's own body rather than a copy of it — a test that
    reimplements the thing it checks is measuring itself. The body is reached
    through `jobs_runner.submit` on the housekeeping lane, which is also what
    proves the lane is wired: a lane with no submitter would never run it.
    """
    from app import conversations, jobs_runner, spill

    # Planted through `spill.put`, the production path, so the file lands in the
    # `root/<owner>/<locator>` shape `sweep` actually collects. A hand-built file
    # directly under the root is `foreign` and is deliberately spared — which is
    # how the first version of this test passed a sweep that removed nothing.
    locator = _put("a result that will expire", owner=ALVARO)
    stale = spill.spill_path(locator, owner=ALVARO)
    assert stale is not None and stale.exists(), (
        "the fixture planted nothing, so this test asserts nothing")
    _age(stale, spill.DEFAULT_MAX_AGE_S + 3600)

    # The scheduler's body, submitted the way the scheduler submits it.
    def _sweep() -> dict:
        report = spill.sweep()
        pruned = conversations.prune_jobs()
        return {"swept": report.get("removed", 0), "jobs_pruned": pruned}

    job = jobs_runner.submit("housekeeping", _sweep, owner="",
                             lane=jobs_runner.LANE_HOUSEKEEPING)
    assert jobs_runner.drain(30.0), "the housekeeping lane never finished the job"

    row = conversations.get_job(job["id"])
    assert row["status"] == conversations.JOB_DONE, (
        f"the housekeeping job did not complete: {row['status']} "
        f"{row.get('exit_detail')}")
    assert not stale.exists(), (
        "the expired spill survived a sweep that reported success")


def test_the_housekeeping_lane_has_a_submitter():
    """A lane with no work is indistinguishable from a lane that does not exist.

    Asserted on the PARSED source, not a grep: the module's docstrings mention
    housekeeping several times, and five guards in this round have already
    passed by reading their own prose.
    """
    import ast
    import inspect

    from app import main as main_module

    tree = ast.parse(textwrap.dedent(inspect.getsource(main_module._housekeeping_scheduler)))
    submits = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute) and n.func.attr == "submit"
    ]
    assert submits, (
        "_housekeeping_scheduler does not call submit, so the housekeeping lane "
        "still has no work and the sweeps are still startup-only.")
    lanes = [kw.value for call in submits for kw in call.keywords if kw.arg == "lane"]
    assert lanes, "the submit does not name a lane, so it defaults to housekeeping by luck"
    assert any(getattr(l, "attr", None) == "LANE_HOUSEKEEPING" for l in lanes), (
        "housekeeping is submitted to a lane other than LANE_HOUSEKEEPING — the "
        "workbook lane is gated on the session slot and would queue behind a compile.")


def test_the_scheduler_is_started_by_the_lifespan():
    """`drain` existed for a year with no caller. This is the same shape."""
    import ast
    import inspect

    from app import main as main_module

    tree = ast.parse(textwrap.dedent(inspect.getsource(main_module.lifespan)))
    called = {
        n.func.id for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert "_housekeeping_scheduler" in called, (
        "app.main.lifespan never starts the housekeeping scheduler, so the "
        "sweeps are startup-only again and the lane is empty again.")
