"""A what-if cleans up after itself (W4.6, 2026-09-08).

MEASURED BEFORE AND AFTER, one `evaluate_designs` on the reference workbook in
the gate container:

    before   27,863,705 bytes in 3 directories
             phpp_sweep_7_3l8h237r   8,812,550   the variant workbook copy
             recalc_7_1miu6_0q       9,434,012   the gate's baseline
             recalc_7_2s4_rezd       9,617,143   the variant's recalculation

    after     9,616,320 bytes in 1 directory
             recalc_7_wegg_y12       9,616,320   the gate's baseline

Nothing deleted those at the end of the turn. `_reap_stale` collects them after
six hours, and only when the NEXT sweep runs, so a conversation of ten what-ifs
is a quarter of a gigabyte of files whose values are already in memory — on a
6.66 EUR VPS with 8 GB.

THE ONE THAT MUST SURVIVE
-------------------------
The gate's own recalculated baseline. `_extra_before` reads it back to answer
"what was this cell before?", and deleting it does not fail loudly: every such
row silently downgrades to the workbook's Excel cache and SAYS so in
`before_source`. That downgrade is the regression this unit could plausibly
cause, so it is the thing the slow test below asserts.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import phpp_graph_eval as pge
from tests import workbooks


# -- the deletion rule, offline ----------------------------------------------

def test_a_sweep_directory_is_removable(tmp_path):
    victim = tmp_path / "phpp_sweep_123_abc"
    victim.mkdir()
    (victim / "big.xlsx").write_bytes(b"x" * 1024)
    assert pge._discard_intermediate(victim) is True
    assert not victim.exists()


def test_a_recalc_directory_is_removable(tmp_path):
    victim = tmp_path / "recalc_7_abc"
    victim.mkdir()
    (victim / "out.xlsx").write_bytes(b"x" * 1024)
    assert pge._discard_intermediate(victim) is True
    assert not victim.exists()


def test_a_file_inside_one_removes_the_directory(tmp_path):
    """`read_recalculated` hands back the FILE, not its directory, and the
    directory is what holds the 9.6 MB."""
    victim = tmp_path / "recalc_7_abc"
    victim.mkdir()
    target = victim / "out.xlsx"
    target.write_bytes(b"x" * 1024)
    assert pge._discard_intermediate(target) is True
    assert not victim.exists()


@pytest.mark.parametrize("name", [
    "uploads", "data", "phpp_graphs", "testdata", "recalculated", "sweep",
    "my_recalc_output",
])
def test_nothing_outside_the_two_prefixes_is_ever_removed(tmp_path, name):
    """THE ONE THAT MATTERS MORE THAN THE CLEANUP.

    The difference between "an intermediate" and "the customer's upload
    directory" is one bad join, and a cleanup that deletes the wrong tree is a
    far worse defect than the leak it fixes. `recalculated` and `my_recalc_output`
    are in this list deliberately: a `in name` or `startswith("recalc")` check
    without the underscore would take both.
    """
    keep = tmp_path / name
    keep.mkdir()
    (keep / "customer.xlsx").write_bytes(b"payload")
    assert pge._discard_intermediate(keep) is False
    assert (keep / "customer.xlsx").exists()


@pytest.mark.parametrize("value", [None, "", 0])
def test_a_falsy_path_is_a_no_op(value):
    """`read_recalculated` returns "" when it could not produce a file."""
    assert pge._discard_intermediate(value) is False


def test_a_path_that_does_not_exist_does_not_raise(tmp_path):
    """Cleanup runs at the end of a turn. Raising there would turn a tidy-up
    into a failed answer."""
    assert pge._discard_intermediate(tmp_path / "recalc_7_gone") is True


def test_the_prefixes_match_the_ones_recalc_reaps():
    """Two lists of temp prefixes in two modules is one list that rots. The
    reaper's tuple is the authority; this asserts they have not drifted apart."""
    from phpp import recalc as _recalc

    assert set(pge._REMOVABLE_PREFIXES) <= set(_recalc._TEMP_PREFIXES), (
        f"{pge._REMOVABLE_PREFIXES} names a prefix the reaper does not know")


# -- the end-to-end claim, and the regression it could cause -----------------

@pytest.mark.slow
def test_a_what_if_leaves_only_the_gates_baseline(tmp_path, monkeypatch):
    """One recalculation, and what is on disk afterwards.

    The assertion is not "nothing is left" — the gate's baseline MUST be left.
    It is "the variant copy and the variant's recalculation are gone, and the
    baseline is not".
    """
    from app.settings import settings

    workbooks.require(workbooks.PROJECT_WORKBOOK)
    root = tmp_path / "sweeps"
    root.mkdir()
    # BOTH, and the first version of this test set only the first and measured
    # nothing. `settings.SWEEP_DIR` steers the sweep copies; the RECALC outputs
    # are created by `phpp/recalc.py`, a vendored package that cannot import
    # `app.settings` and reads `PLATFORM_SWEEP_DIR` directly. With only the setting
    # patched, the baseline landed in the system temp and the assertion below
    # counted zero.
    monkeypatch.setattr(settings, "SWEEP_DIR", str(root))
    monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(root))
    # AND THE GATE HAS TO RUN HERE, which is what made this test order-dependent.
    #
    # `_baseline` is `lru_cache(maxsize=8)`. Alone, this test computes the gate
    # itself and its recalculation lands in `root`. In the full gate an earlier
    # test has already computed the same baseline, so the cached row is reused --
    # its `recalc_path` points into THAT test's directory, `root` never receives
    # one, and "exactly one survivor" counted zero. It passed alone and failed in
    # the suite, which is the worst way for a test to be wrong.
    pge._baseline.cache_clear()

    rows = pge.evaluate_designs(workbooks.PROJECT_WORKBOOK, [{"wall_u": 0.10}])
    assert rows and (rows[0].get("recalc") or {}).get("status") == "exact", rows

    left = sorted(p.name for p in root.iterdir())
    assert not any(n.startswith("phpp_sweep_") for n in left), (
        f"the variant workbook copies were not collected: {left}")
    assert sum(1 for n in left if n.startswith("recalc_")) == 1, (
        f"expected only the gate's baseline to survive, found: {left}")


@pytest.mark.slow
def test_the_baseline_survives_so_extra_coords_keep_their_before(
        tmp_path, monkeypatch):
    """THE REGRESSION THIS UNIT COULD CAUSE, asserted directly.

    Deleting the gate's recalculated baseline does not fail loudly. `_extra_before`
    falls back to the workbook's Excel cache and labels the row honestly — so the
    symptom is a quietly worse answer, not an error, which is the kind that
    survives a green suite.
    """
    from app import criteria_standards
    from app.settings import settings

    workbooks.require(workbooks.PROJECT_WORKBOOK)
    root = tmp_path / "sweeps"
    root.mkdir()
    monkeypatch.setattr(settings, "SWEEP_DIR", str(root))
    monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(root))

    rows = pge.evaluate_designs(
        workbooks.PROJECT_WORKBOOK, [{"wall_u": 0.10}],
        extra_coords=criteria_standards.required_coords())
    assert rows
    extra = rows[0].get("extra")
    assert extra, "the row carries no extra_coords block to check"
    assert extra["before_source"] == pge._EXTRA_FROM_RECALC, (
        f"the baseline was collected too: before_source is "
        f"{extra['before_source']!r}, so every 'before' is now the Excel cache")


@pytest.mark.slow
def test_a_directory_the_CALLER_named_is_never_collected(tmp_path, monkeypatch):
    """Ownership, and nothing else covered it.

    `evaluate_designs(out_dir=...)` is how `_diagnose_broken_write` and the
    lever tests place their copies somewhere they can inspect afterwards. A
    caller who names a directory owns its lifetime; deleting a path somebody else
    chose is how a tidy-up becomes an incident. The mutation that set
    `owned_out_dir = True` unconditionally passed every other test here.
    """
    from app.settings import settings

    workbooks.require(workbooks.PROJECT_WORKBOOK)
    root = tmp_path / "sweeps"
    root.mkdir()
    monkeypatch.setattr(settings, "SWEEP_DIR", str(root))
    monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(root))

    # NAMED WITH THE SWEEP PREFIX ON PURPOSE. With any other name the prefix
    # guard already refuses, and this test passed with `owned_out_dir` forced to
    # True -- proving the prefix check, not the ownership check. This is the one
    # shape where the ownership flag is the ONLY thing standing between a
    # caller's directory and rmtree.
    mine = tmp_path / "phpp_sweep_the_caller_owns_this"
    rows = pge.evaluate_designs(workbooks.PROJECT_WORKBOOK, [{"wall_u": 0.10}],
                                mine)
    assert rows
    assert mine.exists(), (
        "evaluate_designs deleted a directory its caller named and owns")
    assert list(mine.glob("*_SWEEP*.xlsx")), (
        "the caller's directory survived but its contents did not")
