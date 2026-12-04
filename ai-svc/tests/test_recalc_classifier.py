"""The classifier behind the LibreOffice-vs-Excel baseline (W4.3, 2026-09-08).

WHY THESE ARE UNIT TESTS AND NOT PART OF THE RUN
------------------------------------------------
The measurement itself needs LibreOffice, a licensed 9.7 MB workbook and a slot
where nothing else is recalculating, so it runs in the gate container by hand and
its output is committed under ``docs/gates/``. That makes the classifier the one
part a reviewer cannot re-run cheaply -- and the part that decides what the table
SAYS. A mis-parsed formula does not crash the run; it silently files a
disagreement under the wrong family, and the table is then a confident, wrong
answer to "which family do we fix first?".

So the arithmetic of the report is checked here, against formulas whose right
answer is obvious by inspection.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from classify_recalc_diffs import (  # noqa: E402
    _FAMILIES,
    _FUNCTION_TO_FAMILY,
    _NBSP,
    _REPLACEMENT_CHAR,
    _as_excel_serial,
    _summarise,
    classify,
    comparator_kind,
    family_of,
    functions_in,
    has_comparator,
    is_excel_error,
    render_markdown,
    text_subkind,
)

CRLF = chr(13) + chr(10)
LF = chr(10)
LEFT_TRIANGLE = chr(0x25C4)   # the arrow PHPP pads its Verification labels with


# -- the formula parser -------------------------------------------------------

def test_nested_calls_are_all_found_in_order():
    assert functions_in('=IF(SUMIF(A:A,">10",B:B)>0,MAX(C1:C9),0)') == [
        "IF", "SUMIF", "MAX"]


def test_a_function_name_inside_a_string_is_not_a_call():
    """``="SUM("&B1`` builds a label. Counting it would put a text cell in the
    aggregate family and inflate the family the report is used to prioritise."""
    assert functions_in('="SUM("&B1&")"') == []


def test_repeated_calls_are_not_collapsed():
    """Three IFs is three reasons to suspect IF, and a set would report one."""
    assert functions_in("=IF(A1,IF(B1,IF(C1,1,2),3),4)") == ["IF", "IF", "IF"]


def test_dotted_and_prefixed_names_survive():
    assert functions_in("=ERROR.TYPE(A1)") == ["ERROR.TYPE"]
    assert functions_in("=_xlfn.IFS(A1,1)") == ["IFS"]


def test_a_bare_reference_is_not_a_call():
    """``Data!B5`` and ``(A1+B1)*2`` contain no function, and a regex that keyed
    on the parenthesis alone would claim otherwise."""
    assert functions_in("=Data!B5&Data!D5") == []
    assert functions_in("=(A1+B1)*2") == []


# -- families -----------------------------------------------------------------

def test_the_outermost_function_decides_the_family():
    assert family_of('=IF(SUMIF(A:A,">10",B:B)>0,1,2)') == "logical"
    assert family_of('=SUMIF(A:A,">10",B:B)') == "criteria"


def test_a_cell_with_no_formula_is_distinguishable_from_one_with_no_call():
    """A constant that disagrees is a READER difference; an arithmetic formula
    that disagrees is an ENGINE difference. One bucket for both would hide it."""
    assert family_of(None) == "(no formula)"
    assert family_of("=A1+B1*2") == "(operators only)"


def test_an_unmapped_function_lands_in_other_rather_than_crashing():
    assert family_of("=WEBSERVICE(A1)") == "other"


def test_no_function_is_claimed_by_two_families():
    """``_FUNCTION_TO_FAMILY`` is built by flattening ``_FAMILIES``, so a name in
    two tuples would silently take whichever came last -- and the family a cell
    is filed under would depend on dict order rather than on meaning."""
    seen: dict[str, str] = {}
    duplicates = []
    for family, fns in _FAMILIES.items():
        for fn in fns:
            if fn in seen:
                duplicates.append((fn, seen[fn], family))
            seen[fn] = family
    assert not duplicates, f"functions in two families: {duplicates}"
    assert len(_FUNCTION_TO_FAMILY) == sum(len(v) for v in _FAMILIES.values())


# -- the comparator axis ------------------------------------------------------

def test_a_comparison_operator_is_found():
    assert comparator_kind("=IF(A1>B1,1,2)") == "operator"
    assert comparator_kind("=IF(A1<=B1,1,2)") == "operator"


def test_a_criteria_string_counts_even_though_it_has_no_operator():
    """THE ONE THAT MATTERS. ``=SUMIF(A:A,">10")`` compares, but the ``>`` is
    inside a string literal that the syntax scan deliberately blanks out.

    Reporting it as "without comparator" would file Excel's least-alike coercion
    rules -- criteria matching -- into the bucket the report treats as boring.
    """
    assert comparator_kind('=SUMIF(A:A,">10")') == "criteria"
    assert has_comparator('=SUMIF(A:A,">10")') is True


def test_a_comparison_in_both_places_is_labelled_both():
    assert comparator_kind('=SUMIF(A:A,">"&B1)+IF(C1=2,1,0)') == "both"


def test_the_criteria_heuristic_over_counts_label_building_and_says_so():
    """A KNOWN, BOUNDED IMPRECISION, asserted rather than left to be discovered.

    ``=CONCATENATE("<",A1)`` builds a label; the heuristic cannot tell that string
    from a criteria argument without knowing each function's parameter roles, so
    it calls it ``criteria``. That is the safe direction -- it over-counts the
    interesting bucket rather than hiding it -- and on the reference workbook the
    whole ``criteria`` bucket measured ZERO cells, so nothing in the committed
    table depends on it. Pinning it here means a future tightening shows up as a
    deliberate change to this test rather than as a quietly different table.
    """
    assert comparator_kind('=CONCATENATE("<",A1)') == "criteria"


def test_a_string_whose_angle_bracket_is_not_leading_is_not_a_comparison():
    assert comparator_kind('=A1&" is < the limit"') == "none"


def test_arithmetic_compares_nothing():
    assert comparator_kind("=A1+B1*2") == "none"
    assert has_comparator("=A1+B1*2") is False


def test_the_formulas_own_leading_equals_is_not_a_comparison():
    """Every formula starts with ``=``. Counting it would make the axis
    unanimous and therefore useless."""
    assert comparator_kind("=SUM(A1:A9)") == "none"


# -- error literals -----------------------------------------------------------

@pytest.mark.parametrize("v", ["#VALUE!", "#REF!", "#DIV/0!", "#N/A", " #NUM! "])
def test_excel_errors_are_recognised(v):
    assert is_excel_error(v)


@pytest.mark.parametrize("v", ["hello", "", None, 0, 1.5, True, "#hashtag"])
def test_ordinary_values_are_not_errors(v):
    assert not is_excel_error(v)


# -- the row classifier -------------------------------------------------------

def test_the_six_kinds():
    def kind(cached, recalced, formula="=SUM(A1:A9)"):
        return classify("S!A1", formula, cached, recalced)["kind"]

    assert kind(None, 1.0) == "appeared"
    assert kind(1.0, None) == "vanished"
    assert kind("#DIV/0!", 1.0) == "error_resolved"
    assert kind(1.0, "#DIV/0!") == "error_introduced"
    assert kind(1.0, 1.5) == "numeric"
    assert kind("yes", "no") == "type_or_text"


def test_a_boolean_is_not_a_numeric_disagreement():
    """``True`` is an ``int`` in Python. Without the explicit exclusion, TRUE vs 1
    -- a genuine type disagreement between the two engines -- would be filed as a
    numeric one with a relative error of 0.0, which is to say invisible.
    """
    row = classify("S!A1", "=A1>0", True, 1)
    assert row["kind"] == "type_or_text"
    assert "rel_error" not in row


def test_the_relative_error_is_scaled_the_way_the_platform_scales_it():
    small = classify("S!A1", "=A1", 0.0, 1e-7)["rel_error"]
    large = classify("S!A2", "=A2", 1e9, 1e9 + 1)["rel_error"]
    assert small == pytest.approx(1e-7)
    assert large == pytest.approx(1e-9, rel=1e-3)


def test_the_row_carries_what_the_report_groups_by():
    row = classify("Sheet 1!B7", '=SUMIF(A:A,">10")', 1.0, 2.0)
    assert row["coord"] == "Sheet 1!B7"
    assert row["family"] == "criteria"
    assert row["comparator_kind"] == "criteria"
    assert row["functions"] == ["SUMIF"]


# -- the axis that decides what the headline number MEANS ---------------------

def test_the_excel_serial_is_computed_not_assumed():
    """1899-12-30 is the zero point that makes Excel's arithmetic work, because
    Excel believes 1900 was a leap year. Getting this wrong by one day would file
    every date cell as a real disagreement -- or, worse, excuse a real one."""
    assert _as_excel_serial("1900-01-01") == 2.0
    assert _as_excel_serial("2005-05-02") == 38474.0
    assert _as_excel_serial("2003-09-01 06:00:00") == pytest.approx(37865.25)


@pytest.mark.parametrize("v", ["hello", "", None, 38474.0, "2005-13-45x",
                               "05/02/2005"])
def test_a_non_iso_value_has_no_serial(v):
    assert _as_excel_serial(v) is None


def test_a_real_datetime_object_has_a_serial_too():
    """THE ONE THAT COST A RUN. python-calamine returns ``datetime.datetime`` for
    a formatted date cell -- the ISO strings in the example dump are
    ``json.dumps(default=str)`` rendering those objects on the way out.

    A detector that only read strings matched NOTHING, and the first version of
    this report filed 450 formatting round-trips as engine disagreements. It was
    not wrong loudly; it was wrong with a confident zero in the `date_serial` row.
    """
    assert _as_excel_serial(dt.datetime(2005, 5, 2)) == 38474.0
    assert _as_excel_serial(dt.date(2005, 5, 2)) == 38474.0
    assert _as_excel_serial(dt.datetime(2003, 9, 1, 6)) == pytest.approx(37865.25)
    assert _as_excel_serial(dt.time(6, 0)) == pytest.approx(0.25)


def test_a_datetime_against_its_serial_is_a_round_trip_and_against_another_is_not():
    assert text_subkind(dt.datetime(2005, 5, 2), 38474.0) == "date_serial"
    assert text_subkind(38474.0, dt.datetime(2005, 5, 2)) == "date_serial"
    assert text_subkind(dt.datetime(2005, 5, 2), 38475.0) == "value"


def test_the_row_records_the_types_it_compared():
    """The JSON renders a datetime as an ISO string, so without this a reader
    cannot tell a `datetime` from a `str` that looks like one -- which is exactly
    how the date detector was first written against the wrong shape."""
    row = classify("S!A1", "=A1", dt.datetime(2005, 5, 2), 38474.0)
    assert row["cached_type"] == "datetime"
    assert row["recalced_type"] == "float"


def test_a_date_against_its_own_serial_is_a_format_round_trip():
    """THE ONE THAT DECIDES THE HEADLINE. LibreOffice's save drops the number
    format, so calamine reads the recalculated cell as a raw serial. The two
    engines computed the SAME instant. Counting that as a disagreement makes the
    residual a measure of formatting and sends the next fix to the wrong place.
    """
    assert text_subkind("2005-05-02", 38474.0) == "date_serial"
    assert text_subkind(38474.0, "2005-05-02") == "date_serial"


def test_a_date_against_the_WRONG_serial_is_still_a_disagreement():
    """The exemption is earned per cell, not granted to the shape. Granted to the
    shape, two engines that disagreed about a DATE -- worse than disagreeing
    about a number -- would be silently excused."""
    assert text_subkind("2005-05-02", 38475.0) == "value"
    assert text_subkind("2005-05-02", 1.0) == "value"


def test_line_endings_and_padding_are_not_disagreements():
    assert text_subkind("a" + CRLF + "b", "a" + LF + "b") == "whitespace"
    assert text_subkind("x" + _NBSP, "x") == "whitespace"


def test_mojibake_is_reported_as_itself():
    """A character lost in the round-trip is a real defect in the recalculated
    file -- not a number the engines computed differently, and not something to
    quietly forgive either."""
    assert text_subkind("EnerPHit " + LEFT_TRIANGLE,
                        "EnerPHit " + _REPLACEMENT_CHAR) == "encoding"


def test_genuinely_different_text_stays_a_value_disagreement():
    assert text_subkind("yes", "no") == "value"
    assert text_subkind(True, 1) == "value"


# -- the summary and its denominators -----------------------------------------

def _rows():
    return [
        classify("S!A1", '=SUMIF(A:A,">10")', 1.0, 2.0),
        classify("S!A2", "=IF(A1>0,1,2)", 1.0, None),
        classify("S!A3", None, "x", "y"),
    ]


def test_the_summary_counts_every_row_exactly_once():
    rows = _rows()
    s = _summarise(rows, total=100, agree=97, formulas={}, keep_examples=5)
    assert s["disagree"] == 3
    assert sum(s["by_kind"].values()) == 3
    assert sum(s["by_family"].values()) == 3
    assert sum(s["by_comparator"].values()) == 3
    assert s["agreement_pct"] == 97.0


def test_the_family_denominator_comes_from_the_whole_workbook():
    """A family with 3 disagreements out of 4 cells is broken; 3 out of 40,000 is
    noise. Both read as "3" without this, which is how a real defect hides."""
    formulas = {f"S!X{i}": '=SUMIF(A:A,">1")' for i in range(40000)}
    formulas["S!Y1"] = "=VLOOKUP(A1,B:C,2,0)"
    s = _summarise(_rows(), total=100, agree=97, formulas=formulas, keep_examples=5)
    assert s["family_population"]["criteria"] == 40000
    assert s["family_population"]["lookup"] == 1


def test_the_engine_count_subtracts_only_the_round_trip_kinds():
    """``date_serial`` and ``whitespace`` are the file changing shape; ``encoding``
    and ``value`` are not, and folding them in would flatter the number."""
    rows = [
        classify("S!A1", "=A1+1", "2005-05-02", 38474.0),                    # date
        classify("S!A2", None, "a" + CRLF + "b", "a" + LF + "b"),            # space
        classify("S!A3", None, "e " + LEFT_TRIANGLE, "e " + _REPLACEMENT_CHAR),
        classify("S!A4", "=SUM(A:A)", 1.0, 2.0),                             # numeric
        classify("S!A5", "=A5", "yes", "no"),                                # value
    ]
    s = _summarise(rows, total=1000, agree=995, formulas={}, keep_examples=5)
    assert s["by_subkind"]["date_serial"] == 1
    assert s["by_subkind"]["whitespace"] == 1
    assert s["engine_disagreements"] == 3, s["by_subkind"]


def test_the_markdown_reports_the_engine_only_agreement():
    rows = [classify("S!A1", "=A1+1", "2005-05-02", 38474.0),
            classify("S!A2", "=SUM(A:A)", 1.0, 2.0)]
    s = _summarise(rows, total=1000, agree=998, formulas={}, keep_examples=5)
    s.update(workbook="w.xlsx", soffice_version="x", elapsed_s=1.0)
    md = render_markdown(s)
    assert "99.9000 %" in md, md   # 999 of 1000 once the date cell is subtracted


def test_the_markdown_renders_every_family_row():
    formulas = {"S!X1": '=SUMIF(A:A,">1")'}
    s = _summarise(_rows(), total=100, agree=97, formulas=formulas, keep_examples=5)
    s.update(workbook="w.xlsx", soffice_version="LibreOffice 25.2", elapsed_s=1.0)
    md = render_markdown(s)
    for family in s["by_family"]:
        assert f"`{family}`" in md
    assert "97.0 %" in md


def test_a_pipe_in_a_formula_cannot_break_the_markdown_table():
    """A formula is user data pasted into a table cell. An unescaped ``|`` adds a
    column and silently shifts every value in that row one place left."""
    rows = [classify("S!A1", '=IF(A1="a|b",1,2)', 1.0, 2.0)]
    s = _summarise(rows, total=10, agree=9, formulas={}, keep_examples=5)
    s.update(workbook="w.xlsx", soffice_version="x", elapsed_s=1.0)
    line = next(line for line in render_markdown(s).splitlines() if "S!A1" in line)
    assert line.count("|") - line.count(chr(92) + "|") == 5, line
