"""
Floor/roof opaque-component extraction tests.

Covers the fix for the "floor_u / roof_u dead variable" bug: imported PHPP
buildings produced opaque components that were all classified ``exterior``
(named ``Wall_*``), so the optimizer's ``floor_u`` / ``roof_u`` overrides had
no component to land on (the "no component matched 'floor'" log flood).

Root causes fixed in ``phpp_importer``:
- Opaque columns were aligned by list position, but ``name``/``group`` start
  one row below ``area``/``u-value`` — every component read the *previous*
  row's area/U-value and the first wall + floor/roof rows were dropped.
- ``Roof/Ceiling`` and ``External Wall`` group labels were not matched against
  ``_GROUP_ROLE_MAP`` (punctuation/case mismatch), so roofs got ``boundary=
  exterior`` with a bogus compass orientation and floors were never classified.
- A floor described only on the Ground sheet (area + U-value at
  ``Erdreich_Gebaeudedaten_*``, no Areas row with an area) was never emitted.
"""
from __future__ import annotations

import pytest

from app import phpp_importer

# Every test in this module re-extracts a real PHPP workbook (minutes of
# wall clock). Excluded from the default fast run; included in the full gate
# via `pytest -m ""`.
pytestmark = pytest.mark.slow


# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (REPO_ROOT,  # noqa: E402,F401  (re-exported name)
                             PROJECT_WORKBOOK as MARGERITA)


# ── Pure classification ────────────────────────────────────────────────────

class TestGroupClassification:
    def test_normalize_group_collapses_punctuation(self):
        assert phpp_importer._normalize_group("10-Roof/Ceiling - Ambient") == \
            "10 roof ceiling ambient"
        assert phpp_importer._normalize_group("Roof / ceiling - ambient") == \
            "roof ceiling ambient"
        assert phpp_importer._normalize_group("8-External Wall - Ambient") == \
            "8 external wall ambient"

    def test_roof_group_maps_to_exterior(self):
        # EN localisation with no spaces around the slash (Margerita).
        assert phpp_importer._parse_boundary("10-Roof/Ceiling - Ambient") == "exterior"
        assert phpp_importer._parse_role("10-Roof/Ceiling - Ambient") == "Roof"
        # EN localisation with spaces (FloraWindows).
        assert phpp_importer._parse_role("10-Roof / ceiling - ambient") == "Roof"

    def test_floor_group_maps_to_ground(self):
        assert phpp_importer._parse_boundary("11-Floor slab / Basement ceiling") == "ground"
        assert phpp_importer._parse_role("11-Floor slab / Basement ceiling") == "Floor"

    def test_external_wall_group_maps_to_exterior(self):
        assert phpp_importer._parse_boundary("8-External Wall - Ambient") == "exterior"
        assert phpp_importer._parse_role("8-External Wall - Ambient") == "Walls"


# ── Synthetic floor ────────────────────────────────────────────────────────

class TestSynthesizeFloor:
    def test_synthesizes_when_ground_sheet_has_floor_u_and_area(self):
        comps = [{"name": "Wall", "area": 10.0, "u_value": 0.15, "boundary": "exterior"}]
        ground = {"floor_area_m2": 67.07, "_ground_floor_u_value": 0.2044}
        out = phpp_importer._synthesize_floor_component(comps, ground, tfa=100.0)
        assert len(out) == 2
        floor = out[-1]
        assert floor["boundary"] == "ground"
        assert floor["u_value"] == pytest.approx(0.2044)
        assert floor["_synthetic"] is True
        assert "Erdreich_Gebaeudedaten_U_Wert" in floor["_u_source"]

    def test_no_floor_u_means_no_synthesis(self):
        comps = [{"name": "Wall", "area": 10.0, "u_value": 0.15, "boundary": "exterior"}]
        ground = {"floor_area_m2": 67.07}  # no U-value — must not invent one
        out = phpp_importer._synthesize_floor_component(comps, ground, tfa=100.0)
        assert len(out) == 1

    def test_existing_ground_component_blocks_synthesis(self):
        comps = [{"name": "Floor", "area": 50.0, "u_value": 0.2, "boundary": "ground"}]
        ground = {"floor_area_m2": 67.07, "_ground_floor_u_value": 0.2044}
        out = phpp_importer._synthesize_floor_component(comps, ground, tfa=100.0)
        assert len(out) == 1  # no duplicate floor


# ── Real-workbook extraction ───────────────────────────────────────────────

class TestRealWorkbookFloorRoof:
    def test_margerita_has_ground_floor_and_horizontal_roofs(self):
        if not MARGERITA.exists():
            pytest.skip("Margerita workbook not available")
        result = phpp_importer.extract(str(MARGERITA))
        assert "error" not in result, result.get("error")
        comps = result["building"]["opaque_components"]

        floors = [c for c in comps if c.get("boundary") == "ground"]
        roofs = [c for c in comps if c.get("orientation") == "horizontal"]

        # The Areas-sheet floor row carries its area in the "Eigene Ermittlung"
        # (own_calc) column and resolves its U-value from the component catalog
        # (01ud "Ground Floor Slab", U=0.2044) — a real component, not synthetic.
        assert floors, "expected a ground-boundary floor component"
        assert floors[0].get("_synthetic") is None
        assert floors[0]["u_value"] == pytest.approx(0.2044, abs=0.01)
        assert "Ground Floor Slab" in floors[0]["_u_source"]

        # Roofs must be horizontal (not "east" as the bogus 91.8° orientation
        # would suggest) and carry the real Areas-sheet areas.
        assert roofs, "expected horizontal roof components"
        assert all("roof" in c["name"].lower() for c in roofs)


    def test_margerita_walls_read_correct_areas(self):
        """The one-row offset is gone: Wall_002_E must be present with its real
        area (a·b = 1.96 × 0.32 = 0.63), not the previous row's."""
        if not MARGERITA.exists():
            pytest.skip("Margerita workbook not available")
        result = phpp_importer.extract(str(MARGERITA))
        comps = result["building"]["opaque_components"]
        by_name = {c["name"]: c for c in comps}
        assert "Wall_002_E" in by_name, "first wall was dropped by row misalignment"
        assert by_name["Wall_002_E"]["area"] == pytest.approx(0.63, abs=0.01)
        assert by_name["Wall_003_E"]["area"] == pytest.approx(0.32, abs=0.01)
