"""The label layer: what a person would call a cell.

The platform could report that something contributed 5,004 kWh/a to the heating
demand without being able to say it was the windows, because the label rule looked
two columns left of the value and PHPP puts element names twelve columns left, as
formulas mirroring another sheet.  Both halves of that are pinned here.
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phpp-graph"))
from phpp import extract  # noqa: E402


class _Node:
    pass


class _Model:
    """Just enough GraphModel for the label pass: it only reads ``nodes``."""

    def __init__(self, coords):
        self.nodes = {c: _Node() for c in coords}


def _sheet(wb, title, cells):
    ws = wb.create_sheet(title) if title not in wb.sheetnames else wb[title]
    for coord, value in cells.items():
        ws[coord] = value
    return ws


def _books(cells_by_sheet, values_by_sheet=None):
    """A formula workbook and its cached-value twin, as openpyxl hands them over."""
    formulas = openpyxl.Workbook()
    formulas.remove(formulas.active)
    for title, cells in cells_by_sheet.items():
        _sheet(formulas, title, cells)
    values = openpyxl.Workbook()
    values.remove(values.active)
    for title, cells in (values_by_sheet or cells_by_sheet).items():
        _sheet(values, title, cells)
    return formulas, values


def test_a_row_label_is_found_far_to_the_left():
    # PHPP's Heating sheet: descriptions in column C, values in column O.
    formulas, values = _books({"Heating": {
        "C21": "Windows", "F21": "A", "O13": "kWh/a", "O21": "=G21*I21",
    }})
    ctx = extract.extract_cell_context(_Model(["Heating!O21"]), formulas, values)

    assert ctx["Heating!O21"]["row_label"] == "Windows"
    assert ctx["Heating!O21"]["label"] == "Windows"


def test_a_label_that_is_itself_a_formula_is_read_from_its_value():
    # Heating!C21 is =IF('Annual heating'!C19<>"",...); only the cached value says
    # "Windows". Reading the formula workbook alone loses every element name.
    formulas, values = _books(
        {"Heating": {"C21": "='Annual heating'!C19", "O21": "=G21*I21"}},
        {"Heating": {"C21": "Windows", "O21": 5004.3}},
    )
    ctx = extract.extract_cell_context(_Model(["Heating!O21"]), formulas, values)

    assert ctx["Heating!O21"]["label"] == "Windows"


def test_the_nearest_label_wins_over_a_neighbouring_table():
    # Two tables share row 27. Taking the leftmost text labels the transmission
    # total with the areas table beside it.
    formulas, values = _books({"Heating": {
        "A27": "Sum of all areas of the building envelope",
        "L27": "Total transmission heat losses QT",
        "O27": "=SUM(O14:O25)",
    }})
    ctx = extract.extract_cell_context(_Model(["Heating!O27"]), formulas, values)

    assert ctx["Heating!O27"]["label"] == "Total transmission heat losses QT"


def test_an_axis_code_is_not_a_label():
    formulas, values = _books({"S": {"F5": "A", "C5": "External wall - ambient",
                                     "O5": "=1"}})
    ctx = extract.extract_cell_context(_Model(["S!O5"]), formulas, values)

    assert ctx["S!O5"]["label"] == "External wall - ambient"


def test_a_units_row_becomes_the_unit_not_the_meaning():
    formulas, values = _books({"S": {"C9": "Windows", "O7": "kWh/a", "O9": "=1"}})
    ctx = extract.extract_cell_context(_Model(["S!O9"]), formulas, values)

    assert ctx["S!O9"]["unit"] == "kWh/a"
    assert ctx["S!O9"]["label"] == "Windows"
    assert "column_header" not in ctx["S!O9"]


def test_a_distant_column_header_is_not_borrowed():
    formulas, values = _books({"S": {"O1": "Heading far above", "O40": "=1"}})
    ctx = extract.extract_cell_context(_Model(["S!O40"]), formulas, values)

    assert "S!O40" not in ctx


@pytest.mark.parametrize("text", ["kWh/a", "W/m²K", "m²", "%", "1/h", "-", "°C"])
def test_unit_strings_are_recognised(text):
    assert extract._is_unit(text)


@pytest.mark.parametrize("text", ["Windows", "External wall - ambient", "Airtightness"])
def test_real_labels_are_not_mistaken_for_units(text):
    assert not extract._is_unit(text)


def test_cell_context_survives_the_store_round_trip():
    """A restored session must still know the words.

    ``_rehydrate_knowledge`` built its namespace from a fixed field list that
    omitted ``cell_context``, so every cross-turn restore silently dropped it and
    labels fell back to raw cell text — the transmission rows came back as ``'='``
    and the platform could report 5,004 kWh/a without being able to say "windows".
    Clearing the graph cache never fixed it, because the loss was on the read side.
    """
    from app import phpp_graph_store

    assert "cell_context" in phpp_graph_store._FULL_KNOWLEDGE_FIELDS
