"""Golden payload for the structured PHPP thermal-bridge schedule."""
from __future__ import annotations

from app import tool_spec


def _spec():
    tool_spec.load_specs()
    spec = tool_spec.get("inspect_thermal_bridges")
    assert spec is not None
    return spec


PSI_VALUE = {
    "state": "complete",
    "groups": [{
        "group_id": "thermal_bridge:Areas:31",
        "row": 31,
        "label": "Wall/roof eaves",
        "label_coordinate": "Areas!Q31",
        "state": "complete",
        "fields": {
            "psi": {"coordinate": "Areas!R31", "value": 0.021,
                    "unit": "W/(mK)", "ref_id": "c0123456789"},
            "length": {"coordinate": "Areas!P31", "value": 18.6,
                       "unit": "m", "ref_id": "c123456789a"},
            "fRsi": {"coordinate": "Areas!S31", "value": 0.79,
                     "unit": "1", "ref_id": "c23456789ab"},
            "connector": {"coordinate": "Areas!T31", "value": "detail-A",
                          "unit": None, "ref_id": "c3456789abc"},
            "psi_length_contribution": {
                "coordinate": None, "value": 0.3906, "unit": "W/K",
                "ref_id": "c456789abcd", "method": "psi * length",
                "inputs": ["c0123456789", "c123456789a"],
            },
        },
    }],
    "group_count": 1,
    "source": "workbook",
    "note": ("Each group keeps its row identity. psi_length_contribution is the "
             "derived conductance psi * length in W/K, not an annual energy loss. "
             "Missing fields are not inferred."),
}


PSI_EXPECTED = """\
inspect_thermal_bridges state=complete
source=workbook groups=1
group thermal_bridge:Areas:31: Wall/roof eaves (row 31, state complete)
  psi: 0.021 W/(mK) [c0123456789]
  length: 18.6 m [c123456789a]
  fRsi: 0.79 1 [c23456789ab]
  connector: detail-A [c3456789abc]
  psi_length_contribution: 0.3906 W/K [c456789abcd]
note: Each group keeps its row identity. psi_length_contribution is the derived conductance psi * length in W/K, not an annual energy loss. Missing fields are not inferred."""


def test_inspect_thermal_bridges_golden():
    tool_spec.assert_render_matches(_spec(), {}, PSI_VALUE, PSI_EXPECTED)
