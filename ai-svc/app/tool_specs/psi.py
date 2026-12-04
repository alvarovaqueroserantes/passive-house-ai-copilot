"""Output contract for the structured PHPP thermal-bridge schedule."""
from __future__ import annotations

from typing import Any

from .. import tool_schemas
from ..tool_spec import ToolSpec, number_text, register


_VALUE = {"type": ["number", "string", "boolean", "null"]}
_FIELD = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "value", "unit", "ref_id"],
    "properties": {
        "coordinate": {"type": ["string", "null"]},
        "value": _VALUE,
        "unit": {"type": ["string", "null"]},
        "ref_id": {"type": ["string", "null"]},
    },
}
_DERIVED_FIELD = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "value", "unit", "ref_id", "method", "inputs"],
    "properties": {
        "coordinate": {"type": ["string", "null"]},
        "value": {"type": ["number", "null"]},
        "unit": {"type": ["string", "null"]},
        "ref_id": {"type": ["string", "null"]},
        "method": {"type": "string"},
        "inputs": {"type": "array", "items": {"type": "string"}},
    },
}

_GROUP = {
    "type": "object",
    "additionalProperties": False,
    "required": ["group_id", "row", "label", "label_coordinate", "state", "fields"],
    "properties": {
        "group_id": {"type": "string"},
        "row": {"type": ["integer", "null"]},
        "label": _VALUE,
        "label_coordinate": {"type": ["string", "null"]},
        "state": {"enum": ["complete", "partial"]},
        "fields": {
            "type": "object",
            "additionalProperties": False,
            "required": ["psi", "length", "fRsi", "connector"],
            "properties": {
                "psi": _FIELD,
                "length": _FIELD,
                "fRsi": _FIELD,
                "connector": _FIELD,
                "psi_length_contribution": _DERIVED_FIELD,
            },
        },
    },
}

_OUTPUT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["state", "groups", "group_count", "source"],
    "properties": {
        "state": {"enum": ["complete", "partial", "empty"]},
        "groups": {"type": "array", "items": _GROUP},
        "group_count": {"type": "integer"},
        "source": {"type": "string", "enum": ["workbook"]},
        "returned": {"type": "integer"},
        "truncated": {"type": "boolean"},
        "note": {"type": "string"},
    },
}


def _scalar(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return number_text(value)
    if value is None:
        return "missing"
    return str(value)


def _render_field(name: str, value: dict[str, Any]) -> str:
    unit = f" {value['unit']}" if value.get("unit") else ""
    ref = f" [{value['ref_id']}]" if value.get("ref_id") else " [no evidence ref]"
    return f"  {name}: {_scalar(value.get('value'))}{unit}{ref}"


def _render_inspect_thermal_bridges(_args: dict, value: Any) -> str:
    if not isinstance(value, dict):
        return "inspect_thermal_bridges: invalid payload"
    lines = [
        f"inspect_thermal_bridges state={value.get('state')}",
        f"source={value.get('source')} groups={_scalar(value.get('group_count'))}",
    ]
    for group in value.get("groups") or []:
        lines.append(
            f"group {group.get('group_id')}: {group.get('label')} "
            f"(row {group.get('row')}, state {group.get('state')})"
        )
        fields = group.get("fields") or {}
        for name in ("psi", "length", "fRsi", "connector", "psi_length_contribution"):
            if name in fields:
                lines.append(_render_field(name, fields[name]))
    if value.get("note"):
        lines.append(f"note: {value['note']}")
    return "\n".join(lines)


register(ToolSpec(
    name="inspect_thermal_bridges",
    parameters=next(
        schema["function"]["parameters"]
        for schema in tool_schemas.TOOLS
        if schema["function"]["name"] == "inspect_thermal_bridges"
    ),
    output_schema=_OUTPUT_SCHEMA,
    render=_render_inspect_thermal_bridges,
))