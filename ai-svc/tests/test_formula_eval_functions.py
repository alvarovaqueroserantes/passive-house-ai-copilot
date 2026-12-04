"""The functions W4.8 added to the formula evaluator (2026-09-08).

CHOSEN BY MEASUREMENT, NOT BY A WISH LIST
------------------------------------------
A 4,000-cell random sample of the reference workbook's 303,319 formula cells,
before:

    verified      3,134   78.3 %
    err             731   18.3 %
    mismatch         71    1.8 %
    parse-error      64    1.6 %

and the unsupported names blocking those cells were

    COS 476 · SIN 394 · ACOS 28 · PI 26 · SUMPRODUCT 24 · SUMIFS 18
    MOD 18 · LINEST 8 · ATAN 5 · SIGN 3 · COUNTIFS 2 · ROW 1

**Nine hundred and twenty-four of them are trigonometry.** PHPP computes solar
geometry per window, per orientation, per month, so `COS` and `SIN` alone appear
in 79,831 cells of this workbook.

After: **88.8 % verified**, with `LINEST` (8) and `ROW` (1) the only unsupported
names left — exactly the two the plan expected to remain.

WHAT THIS BUYS, AND WHAT IT DOES NOT
------------------------------------
`formula_eval` verifies a HOP in `explain_number` and `find_levers` — "does this
cell's formula reproduce its cached value?" An unsupported function makes a hop
*unverified*, never wrong. The KPI a customer reads still comes from LibreOffice
recalculating their own workbook behind `verified_baseline`, and nothing here
touches that path.

WHY `mismatch` WENT UP, WHICH LOOKS LIKE A REGRESSION AND IS NOT
-----------------------------------------------------------------
71 -> 204. Classified: **181 of them are cells whose CACHED value is an Excel
error** (`#VALUE!` in unused `Windows` rows, mostly). Those cells were never
verifiable; they moved from "unsupported, so unverified" to "computed, and
disagrees with an error", which is the same verdict with more information. 9 more
have a blank cached value. That leaves **13 genuine numeric disagreements above
1e-3** in the sample — a bounded, named residue rather than a silent one.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

_PHPP = Path(__file__).resolve().parents[1] / "phpp-graph"
if str(_PHPP) not in sys.path:
    sys.path.insert(0, str(_PHPP))

from phpp import formula_eval as fe  # noqa: E402


@pytest.fixture
def sheet():
    """A tiny sheet: A1=5, A2=2, B1=10, B2=20, C1 blank, C2="x"."""
    return {
        "S!A1": {"formula": None, "value": 5.0},
        "S!A2": {"formula": None, "value": 2.0},
        "S!B1": {"formula": None, "value": 10.0},
        "S!B2": {"formula": None, "value": 20.0},
        "S!C1": {"formula": None, "value": None},
        "S!C2": {"formula": None, "value": "x"},
    }


def _value(nodes, formula):
    nodes["S!Z1"] = {"formula": formula, "value": None}
    return fe.evaluate_cell("S!Z1", nodes, {}, budget=5000).get("value")


# -- trigonometry, which is 92 % of what was blocked --------------------------

@pytest.mark.parametrize("formula,expected", [
    ("=COS(0)", 1.0),
    ("=SIN(0)", 0.0),
    ("=TAN(0)", 0.0),
    ("=ACOS(1)", 0.0),
    ("=ASIN(0)", 0.0),
    ("=ATAN(1)", math.pi / 4),
    ("=PI()", math.pi),
    ("=RADIANS(180)", math.pi),
    ("=DEGREES(0)", 0.0),
    ("=SINH(0)", 0.0),
    ("=COSH(0)", 1.0),
    ("=TANH(0)", 0.0),
])
def test_the_trig_block(sheet, formula, expected):
    assert _value(sheet, formula) == pytest.approx(expected)


@pytest.mark.parametrize("formula", ["=ACOS(2)", "=ASIN(-1.5)"])
def test_a_domain_error_is_excels_NUM_and_not_a_python_crash(sheet, formula):
    """`math.acos(2)` raises. An exception here would take out the whole hop
    verification for a cell PHPP is perfectly happy with."""
    assert _value(sheet, formula) is fe.NUM or str(_value(sheet, formula)) == "#NUM!"


def test_atan2_takes_excels_argument_order(sheet):
    """THE ONE THAT IS SILENTLY WRONG IF YOU COPY THE C SIGNATURE.

    Excel's `ATAN2(x, y)` is `atan2(y, x)` everywhere else. Reversed, the result
    is still a plausible angle in a different quadrant, so nothing crashes and
    every solar-geometry hop verifies against the wrong number.
    """
    assert _value(sheet, "=ATAN2(1,0)") == pytest.approx(0.0)
    assert _value(sheet, "=ATAN2(0,1)") == pytest.approx(math.pi / 2)


def test_atan2_of_the_origin_is_a_division_error(sheet):
    assert str(_value(sheet, "=ATAN2(0,0)")) == "#DIV/0!"


# -- the arithmetic tail ------------------------------------------------------

@pytest.mark.parametrize("formula,expected", [
    ("=MOD(5,2)", 1.0),
    ("=MOD(5,-2)", -1.0),
    ("=MOD(-5,2)", 1.0),
    ("=MOD(-5,-2)", -1.0),
])
def test_mod_takes_the_sign_of_the_divisor_the_way_excel_does(sheet, formula,
                                                              expected):
    """Excel's MOD follows the DIVISOR's sign — Python's `%`, not C's `fmod`.
    `MOD(-5,2)` is 1 in Excel and -1 in C, and a sign error in a solar azimuth
    is a window facing the wrong way."""
    assert _value(sheet, formula) == pytest.approx(expected)


def test_mod_by_zero_is_a_division_error(sheet):
    assert str(_value(sheet, "=MOD(5,0)")) == "#DIV/0!"


@pytest.mark.parametrize("formula,expected", [
    ("=SIGN(-3)", -1.0), ("=SIGN(0)", 0.0), ("=SIGN(2.5)", 1.0),
    ("=POWER(2,3)", 8.0), ("=POWER(9,0.5)", 3.0),
    ("=LOG(100)", 2.0), ("=LOG(8,2)", 3.0),
    ("=TRUNC(1.79)", 1.0), ("=TRUNC(1.79,1)", 1.7), ("=TRUNC(-1.79,1)", -1.7),
])
def test_the_scalar_maths(sheet, formula, expected):
    assert _value(sheet, formula) == pytest.approx(expected)


def test_truncate_is_toward_zero_and_not_a_floor(sheet):
    """`INT(-1.79)` is -2 and `TRUNC(-1.79)` is -1. Excel has both, and using one
    for the other is off by a whole unit on every negative number."""
    assert _value(sheet, "=TRUNC(-1.79)") == pytest.approx(-1.0)
    assert _value(sheet, "=INT(-1.79)") == pytest.approx(-2.0)


def test_a_power_that_would_be_complex_is_NUM_not_a_python_complex(sheet):
    """`(-8) ** 0.5` is a complex number in Python and `#NUM!` in Excel. A
    complex leaking into a hop comparison would compare unequal to everything
    and report a mismatch nobody could explain."""
    assert str(_value(sheet, "=POWER(-8,0.5)")) == "#NUM!"


# -- the range functions ------------------------------------------------------

def test_sumproduct_multiplies_pairwise(sheet):
    assert _value(sheet, "=SUMPRODUCT(A1:A2,B1:B2)") == pytest.approx(5 * 10 + 2 * 20)


def test_sumproduct_treats_text_and_blanks_as_zero(sheet):
    """Excel coerces both to 0 inside SUMPRODUCT, and that is what makes the
    criteria idiom `SUMPRODUCT((A:A="x")*B:B)` work at all. Skipping them
    instead would shift every later pair by one position."""
    assert _value(sheet, "=SUMPRODUCT(C1:C2,B1:B2)") == pytest.approx(0.0)


def test_sumproduct_of_one_range_is_its_sum(sheet):
    assert _value(sheet, "=SUMPRODUCT(A1:A2)") == pytest.approx(7.0)


def test_sumifs_takes_its_sum_range_FIRST(sheet):
    """SUMIF puts the sum range LAST and SUMIFS puts it FIRST. Getting that the
    wrong way round sums the criteria column — a number, plausible, wrong."""
    assert _value(sheet, '=SUMIFS(B1:B2,A1:A2,">3")') == pytest.approx(10.0)
    assert _value(sheet, '=SUMIF(A1:A2,">3",B1:B2)') == pytest.approx(10.0)


def test_sumifs_applies_every_criterion(sheet):
    assert _value(sheet, '=SUMIFS(B1:B2,A1:A2,">0",B1:B2,">15")') == pytest.approx(20.0)


def test_countifs_counts_rows_matching_all_criteria(sheet):
    assert _value(sheet, '=COUNTIFS(A1:A2,">1")') == pytest.approx(2.0)
    assert _value(sheet, '=COUNTIFS(A1:A2,">1",B1:B2,">15")') == pytest.approx(1.0)


def test_averageifs_divides_by_the_hits(sheet):
    assert _value(sheet, '=AVERAGEIFS(B1:B2,A1:A2,">0")') == pytest.approx(15.0)


def test_averageifs_with_no_hits_is_a_division_error(sheet):
    assert str(_value(sheet, '=AVERAGEIFS(B1:B2,A1:A2,">99")')) == "#DIV/0!"


def test_countblank_counts_the_empty_ones(sheet):
    assert _value(sheet, "=COUNTBLANK(C1:C2)") == pytest.approx(1.0)


@pytest.mark.parametrize("formula,expected", [
    ("=ROWS(A1:A2)", 2.0), ("=COLUMNS(A1:B1)", 2.0), ("=ROWS(A1:B2)", 2.0),
    ("=COLUMNS(A1:B2)", 2.0),
])
def test_the_shape_functions(sheet, formula, expected):
    assert _value(sheet, formula) == pytest.approx(expected)


def test_row_of_a_reference_is_its_row(sheet):
    assert _value(sheet, "=ROW(B2)") == pytest.approx(2.0)
    assert _value(sheet, "=COLUMN(B2)") == pytest.approx(2.0)


def test_bare_ROW_stays_unsupported_rather_than_guessing(sheet):
    """`ROW()` means "this cell", and this evaluator is handed a formula rather
    than a position. One cell in the 4,000 sample uses it; a plausible number
    would be worse than an honest refusal."""
    nodes = dict(sheet)
    nodes["S!Z1"] = {"formula": "=ROW()", "value": 1.0}
    out = fe.evaluate_cell("S!Z1", nodes, {}, budget=5000)
    assert "ROW" in (getattr(out["ctx"], "unsup", None) or set())


# -- what is deliberately still missing ---------------------------------------

def test_linest_is_still_unsupported_and_that_is_the_decision(sheet):
    """8 cells in the sample. A least-squares regression returning an array is a
    second numerical routine whose disagreement with Excel would be invisible;
    those cells stay honestly unverified rather than confidently wrong."""
    nodes = dict(sheet)
    nodes["S!Z1"] = {"formula": "=LINEST(A1:A2,B1:B2)", "value": 1.0}
    out = fe.evaluate_cell("S!Z1", nodes, {}, budget=5000)
    assert "LINEST" in (getattr(out["ctx"], "unsup", None) or set())


def test_an_unknown_function_is_recorded_by_name(sheet):
    """The census that chose this whole block came out of `ctx.unsup`. If it
    stopped naming what it could not do, the next round of this work would have
    nothing to aim at."""
    nodes = dict(sheet)
    nodes["S!Z1"] = {"formula": "=WEBSERVICE(A1)", "value": 1.0}
    out = fe.evaluate_cell("S!Z1", nodes, {}, budget=5000)
    assert "WEBSERVICE" in (getattr(out["ctx"], "unsup", None) or set())
