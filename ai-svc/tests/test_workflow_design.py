"""
W2-T3: Design workflow golden tests.

End-to-end test of the PHPP design pipeline:
  Template detection → export round-trip

All numbers come from the engine, never invented.
"""
from __future__ import annotations

import os
import openpyxl
import pytest

from app import engine, phpp_importer

# Every test in this module re-extracts a real PHPP workbook (minutes of
# wall clock). Excluded from the default fast run; included in the full gate
# via `pytest -m ""`.
pytestmark = pytest.mark.slow

# ── Golden file paths ─────────────────────────────────────────────────────────

# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import TEMPLATE_WORKBOOK as _EMPTY_TEMPLATE, require_optional  # noqa: E402

# ── Helpers ───────────────────────────────────────────────────────────────────


def _ph_building(**overrides) -> engine.Building:
    """Return a PH-passing building with good envelope + systems.

    Designed to pass PH Classic in a mild temperate climate (London-like)
    with wall U=0.10, roof U=0.08, floor U=0.12, windows U=0.65, MVHR=0.85."""
    kwargs = {
        "treated_floor_area": 100,
        "n50": 0.35,
        "clear_height": 2.5,
        "net_volume": 250,
        "hrv_effective": 0.85,
        "heating_spf": 3.0,
        "dhw_spf": 2.5,
        "pv_generation": 60.0,
        "opaque_components": [
            engine.OpaqueComponent(name="Walls", area=150, u_value=0.10, boundary="exterior"),
            engine.OpaqueComponent(name="Roof", area=100, u_value=0.08, orientation="horizontal", absorptivity=0.6),
            engine.OpaqueComponent(name="Floor", area=100, u_value=0.12, boundary="ground"),
        ],
        "windows": [
            engine.Window(name="South", area=18, u_installed=0.65, g_value=0.52,
                          frame_fraction=0.30, orientation="south", shading_factor=0.7),
            engine.Window(name="North", area=4, u_installed=0.65, g_value=0.50,
                          frame_fraction=0.30, orientation="north", shading_factor=0.7),
        ],
        "thermal_bridges": [
            engine.ThermalBridge(name="Wall-Floor", psi=0.01, length=40),
            engine.ThermalBridge(name="Wall-Roof", psi=0.01, length=40),
        ],
    }
    kwargs.update(overrides)
    return engine.Building(**kwargs)


def _ph_climate() -> engine.Climate:
    """Mild temperate climate (London-like) for PH design testing.

    Monthly values sourced from typical London (Heathrow) TMY data.  This
    climate is mild enough that a well-insulated building with MVHR can
    achieve PH Classic heating demand (<= 15 kWh/m²·a).
    """
    return engine.Climate(
        id="GB:test-london",
        name="London (test)",
        country="GB",
        lat=51.5,
        lon=-0.12,
        heating_design_temp=-2.0,
        ext_temp=[4.3, 4.5, 6.7, 8.8, 12.1, 15.2, 17.3, 17.0, 14.5, 11.0, 7.3, 4.8],
        rad_north=[15, 20, 35, 50, 65, 72, 75, 65, 45, 30, 18, 13],
        rad_east=[25, 35, 60, 90, 120, 135, 145, 125, 80, 50, 30, 20],
        rad_south=[35, 50, 75, 95, 115, 120, 125, 115, 90, 65, 40, 30],
        rad_west=[25, 35, 60, 90, 120, 135, 145, 125, 80, 50, 30, 20],
        rad_horizontal=[20, 35, 65, 100, 145, 155, 160, 140, 90, 55, 25, 17],
    )



# ═══════════════════════════════════════════════════════════════════════════════
# T3.1: Template detection
# ═══════════════════════════════════════════════════════════════════════════════


class TestTemplateDetection:
    """Verify the PHPP empty template file exists and is structurally valid."""

    @pytest.fixture(autouse=True)
    def _requires_optional_template(self):
        # The empty template is OPTIONAL (tests/workbooks.OPTIONAL_WORKBOOKS). When it
        # is absent these structural checks skip rather than fail, and conftest's
        # reduced mode leaves the skip alone. Provide it to restore this coverage.
        require_optional(_EMPTY_TEMPLATE)

    def test_empty_template_file_exists(self):
        """The PHPP_EN_V10.6_Variants_Empty.xlsm template must be present."""
        path = str(_EMPTY_TEMPLATE)
        assert os.path.exists(path), (
            f"Empty template not found at {path}. "
            "Clone with Git LFS or copy manually from the PHPP course files."
        )

    def test_empty_template_has_42_sheets(self):
        """PHPP 10 has exactly 42 worksheets (including hidden/very-hidden)."""
        path = str(_EMPTY_TEMPLATE)
        wb = openpyxl.load_workbook(path, data_only=True, keep_vba=False)
        try:
            sheet_count = len(wb.sheetnames)
            assert sheet_count == 42, (
                f"Expected 42 sheets in PHPP 10 template, found {sheet_count}"
            )
        finally:
            wb.close()

    def test_empty_template_has_key_sheets(self):
        """Verify key PHPP sheets are present in the template."""
        path = str(_EMPTY_TEMPLATE)
        wb = openpyxl.load_workbook(path, data_only=True, keep_vba=False)
        try:
            required_sheets = [
                "Verification", "Climate", "Areas", "U-values", "Windows",
                "Ventilation", "Ground", "Shading", "Variants", "Overview",
            ]
            for sheet_name in required_sheets:
                assert sheet_name in wb.sheetnames, (
                    f"Required sheet '{sheet_name}' missing from template"
                )
        finally:
            wb.close()

    def test_empty_template_has_named_ranges(self):
        """The template must define named ranges (PHPP's calculation backbone)."""
        path = str(_EMPTY_TEMPLATE)
        wb = phpp_importer.PHPPWorkbook(path)
        try:
            names = wb.named_range_names
            assert len(names) > 1000, (
                f"Expected >1000 named ranges, found {len(names)}"
            )
            # Key named ranges must exist
            assert "Output_Heizwaerme_Monatsverfahren" in names, (
                "Missing critical named range: Output_Heizwaerme_Monatsverfahren"
            )
            assert "Output_EBF" in names, (
                "Missing critical named range: Output_EBF"
            )
            assert "Output_Luftdichtheit" in names, (
                "Missing critical named range: Output_Luftdichtheit"
            )
        finally:
            wb.close()



# ═══════════════════════════════════════════════════════════════════════════════
# T3.3: Export round-trip
# ═══════════════════════════════════════════════════════════════════════════════




# ═══════════════════════════════════════════════════════════════════════════════
# T3.4: Building baseline validation
# ═══════════════════════════════════════════════════════════════════════════════


class TestBaselineValidation:
    """Verify the PH-passing baseline building actually passes PH criteria."""

    def test_ph_building_passes_demand_side(self):
        """The _ph_building helper must pass PH Classic demand-side criteria.

        PH criteria allow compliance via EITHER specific heating demand <= 15 kWh/(m²·a)
        OR heating load <= 10 W/m².  The engine's heating_ok flag implements this OR
        logic per ISO 52016-1 / BODYE Criteria v10c.
        """
        b = _ph_building()
        clim = _ph_climate()
        kpi = engine.calculate(b, clim)
        cert = kpi["certification"]
        assert cert["heating_ok"], (
            f"Heating not OK: demand={kpi['specific_heating_demand_kwh_m2']:.1f}, "
            f"load={kpi['heating_load_w_m2']:.1f}"
        )
        assert cert["cooling_ok"], f"Cooling not OK: {kpi['specific_cooling_demand_kwh_m2']:.1f}"

    def test_ph_building_passes_airtightness(self):
        """n50 must be within PH limit."""
        b = _ph_building()
        assert b.n50 <= engine.N50_MAX

    def test_ph_building_certification_block(self):
        """The certification block must indicate PH-compliant design."""
        b = _ph_building()
        clim = _ph_climate()
        kpi = engine.calculate(b, clim)
        cert = kpi["certification"]
        assert cert["heating_ok"], "Heating criterion should pass"
        assert cert["airtightness_ok"], "Airtightness should pass"
        assert cert["cooling_ok"], "Cooling should pass"
        assert cert["passive_house_demand_side"], "Demand-side criteria should pass"
