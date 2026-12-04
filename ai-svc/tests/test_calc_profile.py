"""The LibreOffice profile the recalculation runs under (W4.4, 2026-09-08).

WHY A TEST AND NOT A COMMENT
----------------------------
The throwaway profile decides what a criteria string MEANS to Calc. With
wildcards off, `SUMIF(range,"Wall*",sum)` matches nothing; with regular
expressions on instead, it matches by a different grammar; `MatchWholeCell`
decides whether `"Wall"` matches `"Wall type A"`. PHPP's Areas and Components
sheets are built on 2,023 such calls, so a key that silently stops being written
is a customer's KPI silently changing.

`UseThreadedCalculationForFormulaGroups=false` is here for a measured reason
rather than a cautious one: at LibreOffice's default, sixteen cells of
`Areas!AU:AX35:38` recalculate EMPTY from `=IF(Z35<>0,AC35*Z35,"")` while `Z35`
is 9.81. The full before/after is `docs/gates/libreoffice-vs-excel.md`.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import itertools

import pytest

_PHPP_GRAPH = Path(__file__).resolve().parents[1] / "phpp-graph"
if str(_PHPP_GRAPH) not in sys.path:
    sys.path.insert(0, str(_PHPP_GRAPH))

from phpp import recalc  # noqa: E402

_OOR = "{http://openoffice.org/2001/registry}"


def _props(xcu: str) -> dict[tuple[str, str], str]:
    """``{(path, property): value}`` parsed from the profile, not grepped.

    Parsed rather than substring-matched because a key that appears in a comment,
    in a neighbouring path, or with the wrong `oor:op` would satisfy `in` and
    change nothing in Calc.
    """
    root = ET.fromstring(xcu)
    out: dict[tuple[str, str], str] = {}
    for item in root.findall("item"):
        path = item.get(f"{_OOR}path")
        for prop in item.findall("prop"):
            assert prop.get(f"{_OOR}op") == "fuse", (
                f"{path}/{prop.get(f'{_OOR}name')} is not a fuse; it will not apply")
            value = prop.find("value")
            out[(path, prop.get(f"{_OOR}name"))] = (value.text or "").strip()
    return out


CALC = "/org.openoffice.Office.Calc"

#: Every key the recalculation lane depends on, with the value it depends on.
REQUIRED = {
    # Never read Excel's cached values back out as if they were computed here.
    (f"{CALC}/Formula/Load", "OOXMLRecalcMode"): "0",
    (f"{CALC}/Formula/Load", "ODFRecalcMode"): "0",
    # Excel's criteria grammar.
    (f"{CALC}/Calculate/Other", "Wildcards"): "true",
    (f"{CALC}/Calculate/Other", "RegularExpressions"): "false",
    (f"{CALC}/Calculate/Other", "MatchWholeCell"): "true",
    (f"{CALC}/Calculate/Other", "CaseSensitive"): "false",
    # Measured: see the module docstring.
    (f"{CALC}/Formula/Calculation", "UseThreadedCalculationForFormulaGroups"): "false",
}


def test_the_profile_is_well_formed_xml():
    """A malformed profile is not an error LibreOffice reports — it starts with
    defaults and recalculates the workbook under settings nobody chose."""
    ET.fromstring(recalc._force_recalc_xcu())


@pytest.mark.parametrize("key,expected", sorted(REQUIRED.items()))
def test_every_required_key_is_written_with_its_required_value(key, expected):
    props = _props(recalc._force_recalc_xcu())
    assert key in props, f"{key[1]} is no longer written to the profile"
    assert props[key] == expected, (
        f"{key[1]} is {props[key]!r}, not {expected!r}")


def test_the_profile_writes_nothing_else():
    """An extra key is a setting nobody measured. The list above is the contract;
    growing it should be a deliberate edit here, not a surprise in production."""
    assert set(_props(recalc._force_recalc_xcu())) == set(REQUIRED)


def test_the_module_level_constant_agrees_with_the_function():
    """`_FORCE_RECALC_XCU` is what a reader greps for and what an older test
    imports. If it drifted from what `_recalc_profile` actually writes, both
    would be right about different things."""
    assert _props(recalc._FORCE_RECALC_XCU) == _props(recalc._force_recalc_xcu())


def _fresh(path: Path) -> Path:
    """A directory that exists, for a `_mkdtemp` stand-in."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_the_profile_is_what_the_throwaway_user_dir_receives(tmp_path, monkeypatch):
    """The keys are worth nothing if `_recalc_profile` writes a different string.

    Driven through the real function rather than asserted about the constant,
    because the gap between "the constant is right" and "the file on disk is
    right" is exactly one forgotten call site.
    """
    # A UNIQUE directory per call, not one shared `tmp_path`. Since X7.2
    # `_recalc_profile` may build a template first, and that path calls
    # `_mkdtemp` for the template, the seed and the output — a constant would
    # hand all four the same directory and the test would be measuring a
    # collision rather than the profile.
    counter = itertools.count()
    monkeypatch.setattr(
        recalc, "_mkdtemp",
        lambda prefix, configured=None: _fresh(tmp_path / f"{prefix}{next(counter)}"))

    # EXACTLY these keys on the profile this module writes itself.
    bare = (Path(recalc._bare_profile()) / "user" / "registrymodifications.xcu")
    assert _props(bare.read_text(encoding="utf-8")) == REQUIRED

    # AND EXACTLY these on the one production actually gets. Since X7.2 a
    # recalculation runs on a COPY of a pre-bootstrapped template, and this is
    # the assertion that caught the trap in it: LibreOffice REWRITES
    # `registrymodifications.xcu` while bootstrapping — 1,305 bytes become 4,298,
    # `OpenCLMinimumDataSize` appears and **`MatchWholeCell` disappears**, which
    # decides whether a lookup matches a whole cell or a substring. A copy taken
    # as-is would have run every PHPP lookup under settings this repository did
    # not choose. `_recalc_profile` writes the intended file back over the copy,
    # so equality holds — and if that line is ever removed, this goes red.
    copied = (Path(recalc._recalc_profile()) / "user" / "registrymodifications.xcu")
    assert _props(copied.read_text(encoding="utf-8")) == REQUIRED


# -- the measurement selector -------------------------------------------------

def test_the_default_profile_is_the_full_one(monkeypatch):
    monkeypatch.delenv(recalc._PROFILE_ENV, raising=False)
    assert _props(recalc._force_recalc_xcu()) == REQUIRED


def test_an_unknown_profile_name_falls_back_to_full_rather_than_to_nothing():
    """A typo in the measurement variable must not silently recalculate the
    customer's workbook under LibreOffice's defaults."""
    import os
    os.environ[recalc._PROFILE_ENV] = "typo"
    try:
        assert _props(recalc._force_recalc_xcu()) == REQUIRED
    finally:
        os.environ.pop(recalc._PROFILE_ENV, None)


@pytest.mark.parametrize("name,absent", [
    ("minimal", ("Wildcards", "UseThreadedCalculationForFormulaGroups")),
    ("criteria", ("UseThreadedCalculationForFormulaGroups",)),
    ("threading", ("Wildcards",)),
])
def test_each_measurement_profile_actually_drops_its_group(name, absent, monkeypatch):
    """The A/B in `docs/gates/` is only worth reading if the profiles differ.

    Three runs that all wrote the same keys would have produced three identical
    numbers and a confident, meaningless conclusion.
    """
    monkeypatch.setenv(recalc._PROFILE_ENV, name)
    written = {k[1] for k in _props(recalc._force_recalc_xcu())}
    for key in absent:
        assert key not in written, f"profile {name!r} still writes {key}"
    assert "OOXMLRecalcMode" in written, (
        f"profile {name!r} dropped the recalc mode, so it measures a cache read")
