"""Tests for the annual heating balance behind the Sankey surface.

A Sankey is persuasive whether or not it is true, so the properties worth pinning
are the ones a reader cannot check by eye: that every flow traces to a cell, that
the diagram conserves energy at each node, and that a workbook which does not hold
these cells produces an error instead of a partial diagram.
"""
from __future__ import annotations

from app import energy_balance


class _FakeGraph:
    def __init__(self, nodes):
        self.nodes = nodes


class _FakeSession:
    def __init__(self, nodes):
        self.graph = _FakeGraph(nodes)


# Reference workbook 034 (PHPP v10.6): losses 9,423.1 = usable gains 4,320.5 +
# heating demand 5,102.6, over a 88.7 m² treated floor area.
_VALUES = {
    "transmission_losses": 8617.7,
    "ventilation_losses": 805.4,
    "total_losses": 9423.1,
    "internal_gains": 2385.0,
    "solar_gains": 2600.0,
    "total_gains": 4985.0,
    "utilisation_factor": 0.8667,
    "usable_gains": 4320.5,
    "heating_demand": 5102.6,
    "treated_floor_area": 88.7,
}


def _nodes(overrides: dict | None = None) -> dict:
    values = {**_VALUES, **(overrides or {})}
    nodes = {}
    for term, coord in energy_balance.TERMS.items():
        if term not in values:
            continue
        sheet, cell = coord.split("!")
        nodes[coord] = {"sheet": sheet, "cell": cell, "value": values[term],
                        "formula": "=SUM(N27:N38)"}
    return nodes


def _build(overrides: dict | None = None) -> dict:
    return energy_balance.build(_FakeSession(_nodes(overrides)))


# ── provenance ────────────────────────────────────────────────────────────────

def test_every_flow_node_names_the_ref_it_came_from():
    out = _build()
    ledger = {r["ref_id"] for r in out["evidence"]}

    assert ledger
    for node in out["data"]["nodes"]:
        assert node["ref_id"] in ledger, f"{node['key']} cites a ref not in the ledger"


def test_the_one_quantity_phpp_does_not_store_is_derived_from_two_cells():
    out = _build()
    derived = [r for r in out["evidence"] if r["lane"] == "derived"]

    # Unusable gains is the only number here the workbook has no cell for, and it
    # must name the two cells it was subtracted from rather than stand alone.
    assert len(derived) == 1
    assert derived[0]["inputs"] == [
        r["ref_id"] for r in out["evidence"]
        if r.get("coordinate") in (energy_balance.TERMS["total_gains"],
                                   energy_balance.TERMS["usable_gains"])
    ]
    assert derived[0]["value"] == _VALUES["total_gains"] - _VALUES["usable_gains"]


def test_cell_flows_carry_the_coordinate_so_the_ui_can_open_them():
    out = _build()
    by_key = {n["key"]: n for n in out["data"]["nodes"]}

    assert by_key["transmission_losses"]["coordinate"] == "Heating!O27"
    # The derived node has no cell to open, and must say so rather than point at one.
    assert by_key["unusable_gains"]["coordinate"] is None


# ── the diagram itself ────────────────────────────────────────────────────────

def test_the_diagram_conserves_energy_at_every_interior_node():
    data = _build()["data"]
    keys = {n["key"] for n in data["nodes"]}
    inflow: dict[str, float] = {}
    outflow: dict[str, float] = {}
    for link in data["links"]:
        assert link["source"] in keys and link["target"] in keys
        outflow[link["source"]] = outflow.get(link["source"], 0.0) + link["value"]
        inflow[link["target"]] = inflow.get(link["target"], 0.0) + link["value"]

    # A node with flow on both sides must pass through exactly what it receives —
    # otherwise the renderer sizes it by the larger side and the picture overstates it.
    for key in inflow.keys() & outflow.keys():
        assert abs(inflow[key] - outflow[key]) < 0.01, f"{key} does not balance"


def test_gains_plus_delivered_heat_equal_the_losses_the_building_must_cover():
    totals = _build()["data"]["totals"]

    assert abs(totals["usable_gains"] + totals["heating_demand"] - totals["losses"]) < 0.01


def test_specific_demand_is_the_demand_over_the_treated_floor_area():
    totals = _build()["data"]["totals"]

    assert totals["specific_heating_demand"] == (
        _VALUES["heating_demand"] / _VALUES["treated_floor_area"])


# ── refusals ──────────────────────────────────────────────────────────────────

def test_a_workbook_missing_a_term_gets_an_error_naming_it_not_a_partial_diagram():
    out = energy_balance.build(_FakeSession(_nodes({"solar_gains": None})))

    assert out["data"] is None
    assert out["evidence"] == []
    assert "Heating!O65" in out["error"]
    assert out["guidance"]


def test_a_workbook_with_no_compiled_graph_is_refused():
    out = energy_balance.build(_FakeSession({}))

    assert out["data"] is None
    assert out["error"]
