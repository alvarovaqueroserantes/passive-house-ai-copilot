"""Array formulas are formulas.

openpyxl returns a plain ``str`` for an ordinary formula and an ``ArrayFormula``
object for an array-entered one. The compiler tested ``isinstance(v, str) and
v.startswith("=")``, so every array formula failed it: the cell was registered as a
LEAF_INPUT with ``formula: None`` and the edge pass skipped it — 1,993 cells on the
real workbook.

They were not incidental. ``Verification!AN8`` is ``SUM(IF(Areas!AD41:AD140="x")…)``
and ``Overview!DN1023`` is ``INDEX(…MATCH(…COUNTIF(…)))`` — the assembly-to-envelope
joins the platform had been reporting as structurally unreachable. Restoring them
takes ``U-values!M98``, ``U-values!R109`` and ``Areas!AA41`` from 0 KPIs to 7.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phpp-graph"))
from phpp.graph_engine import _formula_text  # noqa: E402


class _ArrayFormula:
    """openpyxl's shape: ``.text`` is the formula, ``.ref`` the spill range."""

    def __init__(self, text: str, ref: str = "A1:A9"):
        self.text = text
        self.ref = ref


def test_an_array_formula_is_read_as_a_formula():
    array = _ArrayFormula('=SUM(IF((Areas!AD41:AD140="x"),1))')

    assert _formula_text(array) == '=SUM(IF((Areas!AD41:AD140="x"),1))'


def test_an_ordinary_formula_still_reads():
    assert _formula_text("=INDEX(A1:A9,MATCH(1,B1:B9,0))") == "=INDEX(A1:A9,MATCH(1,B1:B9,0))"


@pytest.mark.parametrize("value", ["Windows", "External wall - ambient", 41.6, 0, None, ""])
def test_a_value_that_is_not_a_formula_is_not_one(value):
    assert _formula_text(value) is None


def test_a_string_without_the_leading_equals_is_not_a_formula():
    # PHPP holds plenty of text that mentions functions without being one.
    assert _formula_text("SUM of all areas") is None


def test_an_array_object_holding_a_non_formula_is_rejected():
    # Defensive: `.text` is not guaranteed to be a formula on every openpyxl shape.
    assert _formula_text(_ArrayFormula("not a formula")) is None
    assert _formula_text(_ArrayFormula(None)) is None
