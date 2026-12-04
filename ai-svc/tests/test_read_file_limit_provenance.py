"""Every limit `read_file` prints says where it came from (W4.2, 2026-09-08).

THE DEFECT
----------
`read_file` printed `KPI_MAP`'s BODYE constant as `limit` on every KPI row, with a
`verdict` beside it and no provenance of any kind — while the same payload's
`limits_source` field, three keys further down, explained at length the
difference between `limit_source: workbook` and `limit_source: bodye_constant`.

The caveat described a distinction the rows could not make. A reader who followed
it would look for the field, not find it, and conclude the limit came from the
workbook cell cited as evidence one line above. That is precisely the confusion
`CLAUDE.md` names twice: *a limit printed by a file tool is never a source for
that limit*, and *an answer must carry that distinction, never flatten it*.

`check_compliance` had it right the whole time. This makes `read_file` agree.

THE THREE QUALIFICATIONS
------------------------
A number and a verdict also flatten three things that are not about provenance:
the load criterion is an ALTERNATIVE to the demand one and not an extra hurdle;
overheating is judged only where there is no active cooling; and the cooling
figure is a floor that BODYE adds a climate supplement to. None of those is stated
here as the standard — a file tool may not be a source for the standard — each
says what THIS PLATFORM applies and sends the reader to `search_knowledge`.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import toolkit


KPI_NAMES = {
    "Verification!I36": "specific_heating_demand",
    "Verification!I37": "peak_heating_load",
    "Verification!I39": "cooling_demand",
    "Verification!I40": "overheating_frequency",
}


class _Graph:
    def __init__(self, nodes):
        self.nodes = nodes


@pytest.fixture
def workbook(monkeypatch, tmp_path):
    """A workbook whose limit column is under the test's control.

    `_LIMIT_COLUMN` is where PHPP keeps each criterion's own limit; putting a
    value there is what makes a row `limit_source: workbook`.
    """
    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")
    col = toolkit._LIMIT_COLUMN
    nodes = {
        "Verification!I36": {"value": 15.2, "sheet": "Verification"},
        "Verification!I37": {"value": 9.4, "sheet": "Verification"},
        "Verification!I39": {"value": 2.0, "sheet": "Verification"},
        "Verification!I40": {"value": 3.0, "sheet": "Verification"},
        # THIS workbook states its own heating-demand limit; the others it does not.
        f"Verification!{col}36": {"value": 30.0, "sheet": "Verification"},
        # PHPP writes "-" for a criterion the selected standard does not apply.
        f"Verification!{col}39": {"value": "-", "sheet": "Verification"},
    }
    session = SimpleNamespace(graph=_Graph(nodes), knowledge=SimpleNamespace(
        named_ranges={}, labels={}, cell_context={}), path=str(path))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: dict(KPI_NAMES))
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {
        "specific_heating_demand": {"label": "Heating demand", "limit": 15.0,
                                    "unit": "kWh/(m2a)", "compare": "<="},
        "peak_heating_load": {"label": "Heating load", "limit": 10.0,
                              "unit": "W/m2", "compare": "<="},
        "cooling_demand": {"label": "Cooling demand", "limit": 15.0,
                           "unit": "kWh/(m2a)", "compare": "<="},
        "overheating_frequency": {"label": "Overheating", "limit": 10.0,
                                  "unit": "%", "compare": "<="},
    })
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    return SimpleNamespace(nodes=nodes, ctx={"file_path": str(path)}, col=col)


def _rows(workbook):
    out = toolkit.read_file({}, workbook.ctx)
    return {r["kpi"]: r for r in out["data"]["kpis"]}, out


# -- provenance ---------------------------------------------------------------

def test_a_limit_this_workbook_states_is_labelled_as_the_workbooks(workbook):
    rows, _ = _rows(workbook)
    row = rows["specific_heating_demand"]
    assert row["limit"] == 30.0, "the BODYE constant won over the workbook's own cell"
    assert row["limit_source"] == "workbook"
    assert row["limit_exactness"] == "exact"
    assert row["limit_cell"] == f"Verification!{workbook.col}36"


def test_a_limit_the_platform_supplies_says_it_is_not_from_the_workbook(workbook):
    rows, _ = _rows(workbook)
    row = rows["peak_heating_load"]
    assert row["limit"] == 10.0
    assert row["limit_source"] == "bodye_constant"
    assert row["limit_exactness"] == "not_from_workbook"
    assert row["limit_cell"] is None, (
        "a bodye_constant row cited a workbook cell as its limit's location")


def test_a_dash_is_not_a_limit(workbook):
    """PHPP writes "-" where the selected standard applies no criterion. Read as
    a number that is a zero, and a zero limit fails every building."""
    rows, _ = _rows(workbook)
    row = rows["cooling_demand"]
    assert row["limit"] == 15.0
    assert row["limit_source"] == "bodye_constant"


def test_a_kpi_with_no_limit_at_all_claims_no_provenance(workbook, monkeypatch):
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {
        "specific_heating_demand": {"label": "Heating demand", "limit": None,
                                    "unit": "kWh/(m2a)"},
    })
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names",
                        lambda: {"Verification!I36": "specific_heating_demand"})
    workbook.nodes.pop(f"Verification!{workbook.col}36")
    rows, _ = _rows(workbook)
    row = rows["specific_heating_demand"]
    assert row["limit"] is None
    assert row["limit_source"] is None, "a row with no limit invented a source for it"
    assert row["limit_exactness"] is None
    assert row["margin"] is None


def test_the_verdict_is_judged_against_the_limit_that_was_printed(workbook):
    """THE ONE THAT WOULD BE WORST TO GET WRONG. The row prints the workbook's
    30.0 and the value is 15.2. Judging against the BODYE 15.0 instead would print
    a `fail` beside a limit the number passes — a self-contradicting row."""
    rows, _ = _rows(workbook)
    row = rows["specific_heating_demand"]
    assert row["limit"] == 30.0
    assert row["verdict"] == "pass", row
    assert row["margin"] == pytest.approx(30.0 - 15.2)


def test_every_row_that_prints_a_limit_prints_where_it_came_from(workbook):
    """The general rule, not four examples of it."""
    rows, out = _rows(workbook)
    for kpi, row in rows.items():
        if row["limit"] is None:
            continue
        assert row["limit_source"] in ("workbook", "bodye_constant"), (kpi, row)
        assert row["limit_exactness"] in ("exact", "not_from_workbook"), (kpi, row)
    assert out["data"]["limits_source"] == toolkit.LIMITS_SOURCE


# -- the qualifications -------------------------------------------------------

def test_the_load_criterion_says_it_is_an_alternative(workbook):
    rows, _ = _rows(workbook)
    note = rows["peak_heating_load"]["qualification"]
    assert note and "ALTERNATIVE" in note


def test_overheating_says_it_applies_without_active_cooling(workbook):
    rows, _ = _rows(workbook)
    note = rows["overheating_frequency"]["qualification"]
    assert note and "WITHOUT active cooling" in note


def test_the_cooling_limit_says_it_is_a_floor(workbook):
    rows, _ = _rows(workbook)
    note = rows["cooling_demand"]["qualification"]
    assert note and "FLOOR" in note


def test_a_kpi_with_nothing_to_qualify_carries_none(workbook):
    """An empty caveat on every row is noise, and noise is what stops a caveat
    being read."""
    rows, _ = _rows(workbook)
    assert rows["specific_heating_demand"]["qualification"] is None


@pytest.mark.parametrize("kpi", sorted(toolkit._CRITERION_QUALIFICATIONS))
def test_no_qualification_states_the_standard_itself(kpi):
    """A FILE TOOL MAY NOT BE A SOURCE FOR A LIMIT — `CLAUDE.md`, twice.

    Each caveat says what this platform applies and points at the one lane that
    can cite BODYE. A sentence here that read as the standard's own text would be
    the exact substitution these fields exist to prevent.
    """
    note = toolkit._CRITERION_QUALIFICATIONS[kpi]
    assert "search_knowledge" in note, (
        f"{kpi}'s qualification does not send the reader to the corpus")
    for forbidden in ("BODYE requires", "the standard requires", "you must",
                      "according to ISO", "per BODYE"):
        assert forbidden.lower() not in note.lower(), (
            f"{kpi}'s qualification states the standard rather than the "
            f"platform's own handling: {forbidden!r}")


# -- the render ---------------------------------------------------------------

def test_the_render_puts_the_provenance_on_the_limit(workbook):
    """Anywhere else it is a footnote to a number the reader has already used."""
    from app import tool_spec

    tool_spec.load_specs()
    _, out = _rows(workbook)
    text = tool_spec.get("read_file").render({}, out["data"])
    assert "limit 30.0 (this workbook, Verification!" in text or \
           "limit 30 (this workbook, Verification!" in text, text
    assert "(BODYE constant, not from this workbook)" in text
    assert "ALTERNATIVE" in text, "the qualification never reached the render"
