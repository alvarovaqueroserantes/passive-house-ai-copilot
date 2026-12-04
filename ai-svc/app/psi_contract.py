"""Structured thermal-bridge evidence for PHPP workbook turns.

The PHPP thermal-bridge table is a row-oriented contract. A junction name, its
length, its psi value and its fRsi value belong together because they share the
same row. This module preserves that relationship and gives every populated
field its own coordinate, unit and evidence reference.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from . import evidence


_RANGES = {
    "label": "Flaechen_Waermebrueckeneingabe_Bezeichnung",
    "psi": "Flaechen_Waermebrueckeneingabe_Psi",
    "length": "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge",
    "fRsi": "Flaechen_Waermebrueckeneingabe_fRsi",
    "connector": "Flaechen_Waermebrueckeneingabe_Bausystem",
}

_UNITS = {
    "psi": "W/(mK)",
    "length": "m",
    "fRsi": "1",
    "connector": None,
}


def _cells(knowledge: Any, name: str) -> list[str]:
    named_ranges = getattr(knowledge, "named_ranges", None)
    if named_ranges is None and isinstance(knowledge, Mapping):
        named_ranges = knowledge.get("named_ranges")
    record = (named_ranges or {}).get(name) or {}
    return [str(cell) for cell in record.get("cells") or []]


def _row(coordinate: str) -> int | None:
    digits = ""
    for char in reversed(coordinate):
        if not char.isdigit():
            break
        digits = char + digits
    return int(digits) if digits else None


def _sheet(coordinate: str) -> str:
    return coordinate.split("!", 1)[0] if "!" in coordinate else ""


def _node_value(graph: Any, coordinate: str | None) -> Any:
    if not coordinate:
        return None
    nodes = getattr(graph, "nodes", None)
    if nodes is None and isinstance(graph, Mapping):
        nodes = graph.get("nodes")
    if nodes is None:
        return None
    try:
        node = nodes.get(coordinate) or {}
    except AttributeError:
        return None
    if isinstance(node, Mapping):
        return node.get("value")
    try:
        return node.value
    except AttributeError:
        return None


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _field(coordinate: str | None, value: Any, name: str) -> dict[str, Any]:
    return {
        "coordinate": coordinate,
        "value": value,
        "unit": _UNITS[name],
    }


def extract_thermal_bridge_groups(graph: Any, knowledge: Any) -> list[dict[str, Any]]:
    """Return labelled PHPP thermal-bridge rows as stable evidence groups."""
    label_cells = _cells(knowledge, _RANGES["label"])
    cells_by_field = {
        name: {_row(coordinate): coordinate for coordinate in _cells(knowledge, range_name)
               if _row(coordinate) is not None}
        for name, range_name in _RANGES.items()
        if name != "label"
    }
    groups: list[dict[str, Any]] = []
    for label_coordinate in label_cells:
        row = _row(label_coordinate)
        label = _node_value(graph, label_coordinate)
        if row is None or _blank(label):
            continue
        sheet = _sheet(label_coordinate)
        group_id = f"thermal_bridge:{sheet}:{row}"
        fields: dict[str, dict[str, Any]] = {}
        for name in ("psi", "length", "fRsi", "connector"):
            coordinate = cells_by_field[name].get(row)
            fields[name] = _field(coordinate, _node_value(graph, coordinate), name)
        complete = (
            _numeric(fields["psi"]["value"])
            and _numeric(fields["length"]["value"])
            and fields["length"]["value"] > 0
            and _numeric(fields["fRsi"]["value"])
            and not _blank(fields["connector"]["value"])
        )
        groups.append({
            "group_id": group_id,
            "row": row,
            "label": label,
            "label_coordinate": label_coordinate,
            "state": "complete" if complete else "partial",
            "fields": fields,
        })
    return groups


def attach_evidence(groups: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[evidence.EvidenceRef]]:
    """Attach field refs and a derived psi-times-length ref without recombining rows."""
    decorated = deepcopy(groups)
    refs: list[evidence.EvidenceRef] = []
    for group in decorated:
        group_id = str(group["group_id"])
        label = str(group.get("label") or group_id)
        fields = group.setdefault("fields", {})
        field_refs: dict[str, evidence.EvidenceRef] = {}
        for name in ("psi", "length", "fRsi", "connector"):
            item = fields[name]
            coordinate = item.get("coordinate")
            value = item.get("value")
            if not coordinate or _blank(value):
                item["ref_id"] = None
                continue
            ref = evidence.cell_ref(
                coordinate,
                label=f"{label} {name}",
                value=value,
                unit=item.get("unit"),
                sheet=_sheet(coordinate),
                group_id=group_id,
                field=name,
            )
            item["ref_id"] = ref.ref_id
            field_refs[name] = ref
            refs.append(ref)

        psi_ref = field_refs.get("psi")
        length_ref = field_refs.get("length")
        psi_value = fields.get("psi", {}).get("value")
        length_value = fields.get("length", {}).get("value")
        if psi_ref and length_ref and _numeric(psi_value) and _numeric(length_value):
            value = psi_value * length_value
            ref = evidence.computed_ref(
                "psi * length",
                label=f"{label} linear thermal-bridge contribution",
                inputs=[psi_ref, length_ref],
                value=value,
                unit="W/K",
                group_id=group_id,
                field="psi_length_contribution",
            )
            fields["psi_length_contribution"] = {
                "coordinate": None,
                "value": value,
                "unit": "W/K",
                "ref_id": ref.ref_id,
                "method": "psi * length",
                "inputs": [psi_ref.ref_id, length_ref.ref_id],
            }
            refs.append(ref)
    return decorated, refs


def validate_group_evidence(data: Mapping[str, Any], refs: list[dict[str, Any]]) -> list[str]:
    """Find mismatches between group fields and their published evidence refs."""
    by_id = {str(ref.get("ref_id")): ref for ref in refs if ref.get("ref_id")}
    referenced: set[str] = set()
    faults: list[str] = []
    for group in data.get("groups") or []:
        group_id = str(group.get("group_id") or "")
        for name, item in (group.get("fields") or {}).items():
            ref_id = item.get("ref_id")
            if not ref_id:
                continue
            referenced.add(str(ref_id))
            ref = by_id.get(str(ref_id))
            if ref is None:
                faults.append(f"{group_id}.{name} points to an unknown ref")
                continue
            if ref.get("group_id") != group_id or ref.get("field") != name:
                faults.append(f"{group_id}.{name} has the wrong ref identity")
            if ref.get("coordinate") != item.get("coordinate"):
                faults.append(f"{group_id}.{name} has the wrong coordinate")
            if ref.get("value") != item.get("value"):
                faults.append(f"{group_id}.{name} has the wrong value")
            if ref.get("unit") != item.get("unit"):
                faults.append(f"{group_id}.{name} has the wrong unit")
            if name == "psi_length_contribution":
                if list(ref.get("inputs") or []) != list(item.get("inputs") or []):
                    faults.append(f"{group_id}.{name} has the wrong inputs")
                for input_id in item.get("inputs") or []:
                    input_ref = by_id.get(str(input_id))
                    if input_ref and input_ref.get("group_id") != group_id:
                        faults.append(f"{group_id}.{name} uses an input from another group")
    for ref_id, ref in by_id.items():
        if ref.get("group_id") and ref_id not in referenced:
            faults.append(f"{ref.get('group_id')}.{ref.get('field')} has no group field")
    return faults