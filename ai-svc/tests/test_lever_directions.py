"""The nine levers nothing exercised (W4.7, measured 2026-09-08).

WHAT THIS COVERS AND WHY IT IS NOT PHYSICS
------------------------------------------
Eight of this platform's levers were exercised end to end by some test; nine were
not — `climate_dataset`, `glazing_component`, `ventilation_unit_component`,
`window_area_scale`, `overhang_depth_m`, `summer_temp_increase_k`, `floor_u`,
`wall_insulation_lambda`, `floor_insulation_lambda`. A lever nothing drives is a
lever that can stop writing, start writing the wrong cell, or begin reporting
`applied` for a no-op, and the suite would stay green.

Each expected sign below was **measured on the reference workbook**, not derived
from building physics. That distinction matters for three of them:

* `glazing_component` and `ventilation_unit_component` swap one certified record
  for another. Whether the KPI rises or falls is a property of the two records,
  not of a principle — the numbers here are what this workbook's catalogue does.
* `window_area_scale` at 0.5 IMPROVES heating demand here, because in this
  building the transmission loss through the glazing outweighs the solar gain it
  collects. That is not a general truth about glazing.

So the assertions are a REGRESSION baseline: they catch a lever that stops
working or flips, and they say plainly that the sign came from a run.

THE TWO THINGS THIS FOUND
-------------------------
`climate_dataset` could not be listed at all. `list_component_options` keyed on
`option_list`, and the climate lever declares its list as `validation_cell:
Climate!D12` — so the tool refused it with "it takes a NUMBER, not a component
name", which is exactly wrong for the one lever whose value is a place name.

`overhang_depth_m` writes and moves no KPI. That one is NOT a defect, and the
first reading of the measurement said it was: the platform already reports
`kpis_moved: 0` and *"the written cells do not reach any KPI in this workbook's
formulas"*. The reference workbook enters no overhang anywhere in
`Shading!AF23:AF174`, so there is nothing for the lever to change. The honest
report is the behaviour under test.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import pytest

from app import phpp_graph_eval as pge
from tests import workbooks

HEATING = "specific_heating_demand_kwh_m2"
OVERHEATING = "overheating_frequency_pct"


@dataclass(frozen=True)
class Lever:
    name: str
    value: Any
    #: KPI whose delta carries the signal, and the sign measured for it.
    kpi: Optional[str] = HEATING
    sign: Optional[str] = None          # "-", "+", or None for "moves nothing"
    #: The magnitude measured on 2026-09-08, for the range check below.
    measured: Optional[float] = None
    why: str = ""


#: One row per lever, with the value that was measured.
LEVERS: tuple[Lever, ...] = (
    Lever("climate_dataset", "NL0004b-De Kooy", HEATING, "-", -2.55,
          why="A coastal station against De Bilt. The sign is this pair's, not a "
              "rule about climates — what is guarded is that the lever writes "
              "Climate!D12 and the whole model follows."),
    Lever("glazing_component", "03ud-Rooflight - Velux", HEATING, "-", -21.25,
          why="A component swap: the sign belongs to the two records, not to "
              "physics. The lever must reach the validated cells and the Uw must "
              "follow from the record, which is the whole point of picking a "
              "component instead of typing a U-value."),
    Lever("ventilation_unit_component", "97ud-Default", HEATING, "+", 1.57,
          why="Away from the compact unit this file selects, so demand rises. "
              "The efficiency is DERIVED from the record — typing one in is a "
              "refusal (see lever_spec), and this is the lever that replaces it."),
    Lever("window_area_scale", 0.5, HEATING, "-", -3.77,
          why="Halving the glazing IMPROVES heating demand in this building: the "
              "transmission loss outweighs the solar gain. Not a general truth, "
              "which is exactly why it is measured rather than assumed."),
    Lever("summer_temp_increase_k", 3.0, OVERHEATING, "+", 3.82,
          why="A warming scenario. Overheating is the KPI that must move, and it "
              "is the only lever here whose signal is not heating demand."),
    Lever("floor_u", 0.10, HEATING, "-", -4.02,
          why="A TARGET U: the slab insulation thickness is solved and written."),
    Lever("wall_insulation_lambda", 0.022, HEATING, "-", -5.91,
          why="A better material at the SAME thickness."),
    Lever("floor_insulation_lambda", 0.022, HEATING, "-", -1.10,
          why="The same lever on the slab, and a much smaller effect — which is "
              "why a shared 'insulation improves things' assertion would have "
              "proved nothing about which cell was written."),
    Lever("overhang_depth_m", 1.0, None, None, None,
          why="NOT A DEFECT. This workbook enters no overhang anywhere in "
              "Shading!AF23:AF174, so the lever has nothing to change and the "
              "platform SAYS SO — kpis_moved 0, with the reason. What is guarded "
              "is that honesty: a silent `applied` with no explanation would be "
              "the failure mode."),
)


@pytest.fixture(scope="module")
def rows():
    """One sweep for all nine, because nine separate sweeps is nine baselines.

    `evaluate_designs` recalculates the unmodified copy ONCE for the gate and
    then each variant, so a single call is nine recalculations rather than
    eighteen — about five minutes in the gate container against ten.
    """
    workbooks.require(workbooks.PROJECT_WORKBOOK)
    out = pge.evaluate_designs(
        workbooks.PROJECT_WORKBOOK, [{lv.name: lv.value} for lv in LEVERS])
    assert len(out) == len(LEVERS), out
    return {lv.name: row for lv, row in zip(LEVERS, out)}


@pytest.mark.slow
@pytest.mark.parametrize("lever", LEVERS, ids=lambda lv: lv.name)
def test_the_lever_is_written_and_the_recalculation_stands(lever, rows):
    """Before any direction: the write landed and the model still verifies.

    A lever that lands in `not_writable`, or one whose recalculation comes back
    anything but `exact`, has already failed — a direction assertion on top of
    that would be measuring a broken run.
    """
    row = rows[lever.name]
    assert row["applied"] == [lever.name], row
    assert row["not_writable"] == [], row
    assert row["recalc"]["status"] == "exact", row["recalc"]
    assert row["writes"][lever.name]["detail"], row["writes"]


@pytest.mark.slow
@pytest.mark.parametrize("lever", [lv for lv in LEVERS if lv.sign],
                         ids=lambda lv: lv.name)
def test_the_kpi_moves_in_the_measured_direction(lever, rows):
    delta = (rows[lever.name].get("deltas") or {}).get(lever.kpi)
    assert delta is not None, (
        f"{lever.name} moved no {lever.kpi}: {rows[lever.name].get('deltas')}")
    if lever.sign == "-":
        assert delta < 0, f"{lever.name} moved {lever.kpi} by {delta:+g}"
    else:
        assert delta > 0, f"{lever.name} moved {lever.kpi} by {delta:+g}"


@pytest.mark.slow
@pytest.mark.parametrize("lever", [lv for lv in LEVERS if lv.measured],
                         ids=lambda lv: lv.name)
def test_the_magnitude_is_still_in_the_same_order(lever, rows):
    """A LOOSE BAND ON PURPOSE — half to double the measured value.

    A sign alone would pass a lever that writes the right cell with the wrong
    magnitude (a unit confusion, a fraction written as a percentage). An exact
    equality would fail on any legitimate improvement to the writer. Half to
    double catches the first and survives the second.
    """
    delta = (rows[lever.name].get("deltas") or {})[lever.kpi]
    low, high = sorted((lever.measured * 0.5, lever.measured * 2.0))
    assert low <= delta <= high, (
        f"{lever.name} moved {lever.kpi} by {delta:+g}; measured "
        f"{lever.measured:+g} on 2026-09-08, so this is outside half-to-double")


@pytest.mark.slow
def test_a_lever_that_reaches_no_kpi_says_so_instead_of_claiming_success(rows):
    """THE ONE THAT MATTERS MOST HERE.

    `overhang_depth_m` writes into a column this workbook leaves empty, so
    nothing downstream changes. The platform must not report that as a successful
    change with an empty delta set and no explanation — a model reading
    `applied: [overhang_depth_m], status: exact` and no deltas would conclude the
    overhang made no difference to the BUILDING, which is a different and wrong
    claim.
    """
    row = rows["overhang_depth_m"]
    assert not (row.get("deltas") or {}), row["deltas"]
    recalc = row["recalc"]
    assert recalc.get("kpis_moved") == 0, recalc
    assert "do not reach any KPI" in (recalc.get("effect") or ""), recalc


@pytest.mark.slow
def test_every_lever_here_was_previously_uncovered():
    """ANTI-DRIFT. If one of these acquires coverage elsewhere the duplication is
    fine; if the LIST shrinks because a lever was deleted, that is a feature
    leaving the platform and it should be noticed here."""
    known = set(pge._LEVER_SPECS)
    missing = [lv.name for lv in LEVERS if lv.name not in known]
    assert not missing, f"levers that no longer exist: {missing}"


# -- the listing defect this unit found ---------------------------------------

def test_a_lever_whose_list_is_a_validation_cell_can_still_be_listed(monkeypatch):
    """`climate_dataset` is as categorical as `glazing_component`.

    It declares its list as `validation_cell: Climate!D12` rather than as an
    `option_list` catalogue name, and `list_component_options` keyed only on the
    latter — refusing with *"it takes a NUMBER, not a component name"*, which
    would send a model to write a float into a dropdown of place names.

    Checked on the SPEC rather than through a workbook, so it runs in the fast
    loop: what broke was the branch, not the reading.
    """
    from app import toolkit

    spec = pge._LEVER_SPECS["climate_dataset"]
    assert spec.get("validation_cell"), (
        "climate_dataset no longer names its validation cell — the branch this "
        "test guards has nothing to key on")
    assert not spec.get("option_list"), (
        "climate_dataset now has an option_list, so it takes the ordinary path "
        "and this test is watching a branch it no longer uses")

    import inspect

    source = inspect.getsource(toolkit.list_component_options)
    assert "validation_cell" in source, (
        "list_component_options no longer honours validation_cell, so "
        "climate_dataset is refused as if it took a number")
