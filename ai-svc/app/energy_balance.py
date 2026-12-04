"""The annual heating energy balance, read out of the workbook's own cells.

The Sankey the UI draws is the one view a Passive House designer reads fastest, but
it is also the easiest place to lie: a flow diagram of invented magnitudes looks
exactly like a flow diagram of measured ones.  So every flow here is a cell in the
user's file, and the single quantity PHPP does not store — the share of gains the
building cannot use — is returned as a derived value that names the two cells it
came from.

The coordinates below are a lookup into the PHPP v10.6 Heating sheet, not a physical
law.  A workbook that does not have them gets an error saying so, never a diagram
built from whatever happened to parse.
"""
from __future__ import annotations

from typing import Any, Optional

from . import evidence
from .evidence import cell_ref, computed_ref

# PHPP v10.6 Heating sheet, annual (not monthly) columns.
TERMS: dict[str, str] = {
    "transmission_losses": "Heating!O27",
    "ventilation_losses": "Heating!O43",
    "total_losses": "Heating!O45",
    "internal_gains": "Heating!O61",
    "solar_gains": "Heating!O65",
    "total_gains": "Heating!O69",
    "utilisation_factor": "Heating!O72",
    "usable_gains": "Heating!O74",
    "heating_demand": "Heating!O78",
    "treated_floor_area": "Heating!O9",
}

LABELS: dict[str, str] = {
    "transmission_losses": "Transmission losses",
    "ventilation_losses": "Ventilation losses",
    "total_losses": "Total heat losses",
    "internal_gains": "Internal heat gains",
    "solar_gains": "Solar gains",
    "total_gains": "Total heat gains",
    "utilisation_factor": "Gain utilisation factor",
    "usable_gains": "Usable heat gains",
    "heating_demand": "Annual heating demand",
    "treated_floor_area": "Treated floor area",
}

_UNITS: dict[str, str] = {"utilisation_factor": "–", "treated_floor_area": "m²"}
_DEFAULT_UNIT = "kWh/a"


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def build(session) -> dict:
    """Return the balance as ``{data, evidence}``, or an error result."""
    graph = getattr(session, "graph", None)
    if graph is None or not graph.nodes:
        return evidence.error("The formula graph for this workbook is not available.")

    nodes = graph.nodes
    values: dict[str, float] = {}
    refs = []
    missing: list[str] = []

    for term, coord in TERMS.items():
        node = nodes.get(coord)
        number = _number((node or {}).get("value"))
        if number is None:
            missing.append(f"{LABELS[term]} ({coord})")
            continue
        values[term] = number
        refs.append(cell_ref(
            coord, label=LABELS[term], value=number, sheet=(node or {}).get("sheet"),
            formula=(node or {}).get("formula"), unit=_UNITS.get(term, _DEFAULT_UNIT),
        ))

    if missing:
        return evidence.error(
            "This workbook does not expose the annual heating balance where PHPP "
            f"v10.6 keeps it — missing: {', '.join(missing)}.",
            guidance="The energy-balance view is currently specific to the PHPP "
                     "v10.6 Heating sheet. Ask the question in the conversation "
                     "instead — the graph is traced per file there.",
        )

    by_coord = {r.coordinate: r for r in refs}
    unused = values["total_gains"] - values["usable_gains"]
    unused_ref = computed_ref(
        "total_gains - usable_gains",
        label="Unusable heat gains",
        inputs=[by_coord[TERMS["total_gains"]], by_coord[TERMS["usable_gains"]]],
        value=unused,
        unit=_DEFAULT_UNIT,
    )
    refs.append(unused_ref)

    # Read left to right: gains arrive and split at the utilisation factor, the usable
    # share plus delivered heat covers the losses, and the losses split by path.
    flow_nodes = [
        {"key": "solar_gains", "label": LABELS["solar_gains"]},
        {"key": "internal_gains", "label": LABELS["internal_gains"]},
        {"key": "total_gains", "label": LABELS["total_gains"]},
        {"key": "unusable_gains", "label": "Unusable heat gains"},
        {"key": "usable_gains", "label": LABELS["usable_gains"]},
        {"key": "heating_demand", "label": LABELS["heating_demand"]},
        {"key": "total_losses", "label": LABELS["total_losses"]},
        {"key": "transmission_losses", "label": LABELS["transmission_losses"]},
        {"key": "ventilation_losses", "label": LABELS["ventilation_losses"]},
    ]
    for n in flow_nodes:
        key = n["key"]
        n["value"] = unused if key == "unusable_gains" else values[key]
        n["unit"] = _DEFAULT_UNIT
        n["ref_id"] = (unused_ref.ref_id if key == "unusable_gains"
                       else by_coord[TERMS[key]].ref_id)
        n["coordinate"] = None if key == "unusable_gains" else TERMS[key]

    links = [
        ("solar_gains", "total_gains", values["solar_gains"]),
        ("internal_gains", "total_gains", values["internal_gains"]),
        ("total_gains", "usable_gains", values["usable_gains"]),
        ("total_gains", "unusable_gains", unused),
        ("usable_gains", "total_losses", values["usable_gains"]),
        ("heating_demand", "total_losses", values["heating_demand"]),
        ("total_losses", "transmission_losses", values["transmission_losses"]),
        ("total_losses", "ventilation_losses", values["ventilation_losses"]),
    ]

    tfa = values["treated_floor_area"]
    return evidence.result({
        "nodes": flow_nodes,
        "links": [{"source": s, "target": t, "value": v} for s, t, v in links],
        "totals": {
            "losses": values["total_losses"],
            "gains": values["total_gains"],
            "usable_gains": values["usable_gains"],
            "heating_demand": values["heating_demand"],
            "utilisation_factor": values["utilisation_factor"],
            "treated_floor_area": tfa,
            "specific_heating_demand": values["heating_demand"] / tfa if tfa else None,
        },
        "unit": _DEFAULT_UNIT,
        "basis": "Annual, referred to the treated floor area (TFA) PHPP states.",
    }, refs)
