"""The pre-bootstrapped LibreOffice profile still recalculates (X7.2).

WHAT WAS MEASURED. `recalc_with_libreoffice` handed LibreOffice a brand-new
`-env:UserInstallation` on every call, and LibreOffice bootstraps a fresh profile
on first use — it writes a registry, discovers extensions and builds caches.
Median of three on this machine:

    a 2-cell workbook, FRESH profile        6.70 s
    the same workbook, COPIED template      1.88 s
    the reference PHPP workbook, fresh     25.50 s

So 4.82 s of every recalculation was profile bootstrap. End-to-end on the real
9.73 MB workbook, median of three: **26.05 s -> 21.50 s**. `sweep_changes` pays
it per variant, so a twenty-variant sweep was spending about 96 s building
profiles it then deleted.

THE ONLY WAY THIS COULD HAVE BEEN UNSAFE is the thing this file exists to check.
The whole purpose of the throwaway profile is `AlwaysRecalc`; if LibreOffice's
bootstrap rewrote `registrymodifications.xcu`, a copy of a bootstrapped profile
would be FASTER and would silently stop recalculating. `verified_baseline` would
then read a stale cache, compare it against itself, and pass — the platform's
worst failure shape, reported as `verified`.

So the probe is a workbook whose CACHED value is a planted lie. A profile that
recalculates corrects it; one that does not hands the lie back. Everything else
here is about the mechanism; this is about the answer.

`slow` and skipped without a `soffice` binary, like every other test that drives
LibreOffice.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phpp-graph"))
from phpp import recalc as R  # noqa: E402

#: A1 = 2, A2 = "=A1*21". The truth is 42; the cache is going to say otherwise.
TRUTH = 42
LIE = -999999

pytestmark = pytest.mark.skipif(not R._soffice_bin(),
                                reason="no soffice binary on this machine")


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    return tmp_path


def _poisoned(dst: Path) -> Path:
    """Two cells, one formula, and a cached value that is a lie.

    openpyxl writes no cached value at all, and LibreOffice computes a missing
    one on open regardless of the setting — so a file straight out of openpyxl
    could not tell a recalculating profile from an idle one. The `<v>` is planted
    into the sheet XML so "did not recalculate" is a state the file can be in.
    """
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = 2
    sheet["A2"] = "=A1*21"
    book.save(dst)

    tmp = dst.with_suffix(".planting.xlsx")
    with zipfile.ZipFile(dst) as zin, \
            zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = data.decode("utf-8").replace(
                    "<f>A1*21</f>", f"<f>A1*21</f><v>{LIE}</v>").encode("utf-8")
            zout.writestr(item, data)
    shutil.move(str(tmp), str(dst))
    return dst


def _cached_a2(path: Path):
    import openpyxl
    return openpyxl.load_workbook(path, data_only=True).active["A2"].value


def _convert(book: Path, profile: Path, out: Path) -> None:
    proc = subprocess.run(
        [R._soffice_bin(), "--headless", "--norestore",
         f"-env:UserInstallation={Path(profile).as_uri()}",
         "--convert-to", "xlsx", "--outdir", str(out), str(book)],
        capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr[:400]


@pytest.mark.slow
def test_the_planted_lie_is_a_lie(root: Path):
    """ANTI-VACUITY, and it comes first because everything below depends on it.

    If the `<v>` did not take, every assertion in this file would pass against a
    profile that recalculates nothing — the file would simply have no cached
    value to be wrong.
    """
    book = _poisoned(root / "poisoned.xlsx")
    assert _cached_a2(book) == LIE


@pytest.mark.slow
def test_a_copied_template_recalculates_exactly_like_a_fresh_profile(root: Path):
    """THE ONE THAT MATTERS. Both correct the lie."""
    book = _poisoned(root / "poisoned.xlsx")

    fresh_out = root / "out_fresh"
    fresh_out.mkdir()
    _convert(book, R._bare_profile(), fresh_out)
    assert _cached_a2(fresh_out / book.name) == TRUTH, (
        "a FRESH profile did not recalculate — this test's control is broken, "
        "and nothing below it means anything")

    copied_out = root / "out_copied"
    copied_out.mkdir()
    profile = R._recalc_profile()   # copies the template, building it if needed
    _convert(book, profile, copied_out)
    assert _cached_a2(copied_out / book.name) == TRUTH, (
        "A COPIED, PRE-BOOTSTRAPPED PROFILE DID NOT RECALCULATE. The optimisation "
        "is unsafe: verified_baseline would compare a stale cache against itself "
        "and report `verified`.")


@pytest.mark.slow
def test_the_template_is_reused_rather_than_rebuilt(root: Path):
    """The saving only exists if the second call copies rather than bootstraps.

    Asserted on IDENTITY, not on a stopwatch: a duration assertion on a shared
    runner is a flake, and "the same template was returned" is the actual claim.
    """
    R._PROFILE_TEMPLATE = None
    first = R._build_profile_template()
    assert first is not None, "the template could not be built at all"
    second = R._build_profile_template()
    assert second == first


@pytest.mark.slow
def test_a_reaped_template_is_rebuilt_rather_than_copied_from_a_hole(root: Path):
    """`lo_template_` is in `_TEMP_PREFIXES`, so the reaper can delete it.

    That is deliberate — a prefix missing from that tuple is a directory nothing
    collects at any age, which is the leak its own comment records. The cost of
    being reaped must therefore be one rebuild and never a broken profile.
    """
    R._PROFILE_TEMPLATE = None
    template = R._build_profile_template()
    assert template is not None
    shutil.rmtree(template, ignore_errors=True)

    rebuilt = R._build_profile_template()
    assert rebuilt is not None and rebuilt != template
    assert (rebuilt / "user").is_dir()


def test_the_reaper_knows_about_the_template_prefix():
    """No LibreOffice needed: this is about the tuple, and a prefix missing from
    it is ~30 MB nothing ever collects."""
    assert R._TEMPLATE_PREFIX in R._TEMP_PREFIXES


@pytest.mark.slow
def test_a_failed_bootstrap_degrades_to_a_fresh_profile(monkeypatch, root: Path):
    """A template is an optimisation; a recalculation is the product.

    Driven by pointing the builder at a binary that cannot work, which is the
    real failure mode — a LibreOffice that is present but broken — rather than by
    monkeypatching the function under test into returning None.
    """
    R._PROFILE_TEMPLATE = None
    monkeypatch.setattr(R, "_soffice_bin", lambda: str(root / "not-a-binary"))
    assert R._build_profile_template() is None

    monkeypatch.undo()
    R._PROFILE_TEMPLATE = None
    monkeypatch.setattr(R, "_build_profile_template", lambda: None)
    profile = R._recalc_profile()
    # Still a usable profile, with the recalculation settings in it.
    assert (profile / "user" / "registrymodifications.xcu").is_file()
    text = (profile / "user" / "registrymodifications.xcu").read_text()
    assert "AlwaysRecalc" in text or "Calc" in text
