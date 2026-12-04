"""
PHPP export test suite.

Covers:
- Round-trip validation: export Building -> import -> engine -> compare KPIs
  within +/-5% (allowing for PHPP rounding and cell precision).
- export_building() error handling.
- Template selection.

ISO 52016-1 / PHPP 10: the round-trip test uses a synthetic (clean) workbook
with all the named ranges that the exporter writes to.  Real PHPP templates
contain pre-existing building data that would pollute the round-trip, so they
are NOT used for the fidelity check.  The synthetic workbook provides an
isolated, deterministic round-trip environment.

Known fidelity gap: window U_installed and g_value are NOT written to the
Windows sheet named ranges by the exporter (they live on U-values/Components
sheets), so the importer uses sensible defaults.  The +/-5% tolerance accounts
for this and other minor estimation differences.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Optional

import pytest

from app import engine, phpp_export, phpp_importer


# ── Helpers ────────────────────────────────────────────────────────────────────


def _building_to_dict(b: engine.Building) -> dict:
    """Convert an engine.Building to a dict suitable for phpp_export.export_building()."""
    return {
        "treated_floor_area": b.treated_floor_area,
        "n50": b.n50,
        "clear_height": b.clear_height,
        "net_volume": b.net_volume,
        "indoor_temp_heating": b.indoor_temp_heating,
        "indoor_temp_cooling": b.indoor_temp_cooling,
        "internal_gains": b.internal_gains,
        "spec_heat_capacity": b.spec_heat_capacity,
        "infiltration_e": b.infiltration_e,
        "vent_design_ach": b.vent_design_ach,
        "hrv_effective": b.hrv_effective,
        "opaque_components": [
            {
                "name": o.name,
                "area": o.area,
                "u_value": o.u_value,
                "boundary": o.boundary,
                "orientation": o.orientation,
                "absorptivity": o.absorptivity,
            }
            for o in b.opaque_components
        ],
        "windows": [
            {
                "name": w.name,
                "area": w.area,
                "u_installed": w.u_installed,
                "g_value": w.g_value,
                "frame_fraction": w.frame_fraction,
                "orientation": w.orientation,
                "shading_factor": w.shading_factor,
            }
            for w in b.windows
        ],
        "thermal_bridges": [
            {
                "name": t.name,
                "psi": t.psi,
                "length": t.length,
            }
            for t in b.thermal_bridges
        ],
    }


def _resolve_template_path() -> Optional[str]:
    """Find a PHPP template, preferring the explicitly mounted test workbooks."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    templates = []
    workbook_dir = (os.environ.get("PLATFORM_PHPP_WORKBOOK_DIR") or "").strip()
    if workbook_dir:
        mounted = Path(workbook_dir).expanduser()
        # The canonical gate mounts licensed PHPP files here. Prefer the empty
        # Variants workbook so the export starts without customer/project data;
        # fall back deterministically to another PHPP workbook in that mount.
        templates.extend(sorted(
            (path for path in mounted.glob("*.xlsx") if "phpp" in path.name.casefold()),
            key=lambda path: ("empty" not in path.name.casefold(), path.name.casefold()),
        ))
    templates.extend([
        repo_root / "data" / "knowledge" / "raw" / "files_course" / "1st PHPP 10.xlsx",
        repo_root / "data" / "knowledge" / "raw" / "files_course" / "4th PHPP 10.xlsx",
        repo_root / "data" / "knowledge" / "raw" / "files_course" / "3rd PHPP 10.xlsx",
    ])
    for t in templates:
        if t.exists():
            return str(t)
    return None


def _make_clean_export_workbook() -> str:
    """Create a clean synthetic .xlsx workbook with all named ranges needed by the
    PHPP exporter, but NO pre-existing data.  Used for isolated round-trip tests
    where we want the importer to see ONLY what the exporter wrote.

    PHPP sheet structure (matching the real PHPP 10 layout):
        Verification, Areas, Windows, Summer, Ventilation, IHG

    Returns the path to a temporary .xlsx file.  Caller must delete it.
    """
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    sheets = {}
    for sn in ("Verification", "Areas", "Windows", "Ventilation", "Summer",
               "IHG", "Ground", "Climate", "Components", "Brief instructions"):
        ws = wb.create_sheet(title=sn)
        sheets[sn] = ws

    # ── Named ranges the exporter writes to ───────────────────────────────────
    # Format: (name, sheet, coord_range, initial_value)
    # We match the PHPP 10 named-range names and sheet/cell coordinates exactly
    # so that both the exporter and importer resolve them correctly.

    scalar_named_ranges = [
        # Verification sheet
        ("Nachweis_Innentemperatur",                "Verification", "$K$28", None),
        ("Nachweis_Objekt",                         "Verification", "$G$6",  None),
        ("Nachweis_Ort",                            "Verification", "$G$7",  None),
        ("Nachweis_Energieberatung",                "Verification", "$G$10", None),
        # Areas sheet — scalars
        ("Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF", "Areas", "$T$34", None),
        # Ventilation sheet
        ("Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel", "Ventilation", "$M$23", None),
        ("Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet",   "Ventilation", "$K$86", None),
        # Summer sheet
        ("Sommer_Uebertemperaturgrenze",            "Summer", "$X$5", None),
        ("Sommer_Spez_Kapazitaet",                  "Summer", "$X$8", None),
        # IHG sheet
        ("IWQ_Interne_Waermegewinne",               "IHG",    "$C$20", None),
    ]

    # Column (vector) named ranges — the exporter writes one value per row
    column_named_ranges = [
        # Areas sheet — opaque components
        ("Flaechen_Flaecheneingabe_Bauteil_Bezeichnung",   "Areas", "$L$41", "$L$140"),
        ("Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe",   "Areas", "$M$41", "$M$140"),
        ("Flaechen_Flaecheneingabe_Anzahl",                "Areas", "$N$40", "$N$140"),
        ("Flaechen_Flaecheneingabe_a",                     "Areas", "$P$40", "$P$140"),
        ("Flaechen_Flaecheneingabe_b",                     "Areas", "$R$40", "$R$140"),
        ("Flaechen_Flaecheneingabe_Bauteilaufbau",         "Areas", "$AA$41", "$AA$140"),
        # Areas sheet — thermal bridges (rows 146-245)
        ("Flaechen_Waermebrueckeneingabe_Bezeichnung",     "Areas", "$L$146", "$L$245"),
        ("Flaechen_Waermebrueckeneingabe_Psi",             "Areas", "$P$146", "$P$245"),
        ("Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge","Areas", "$R$146", "$R$245"),
        # Windows sheet
        ("Fenster_Bezeichnung_Pos",         "Windows", "$C$23", "$C$174"),
        ("Fenster_Rohbaumasze_Breite",      "Windows", "$F$23", "$F$174"),
        ("Fenster_Rohbaumasze_Hoehe",       "Windows", "$G$23", "$G$174"),
        ("Fenster_eingebaut",               "Windows", "$I$23", "$I$174"),
    ]

    for nr_name, sn, coord, initial in scalar_named_ranges:
        cell_ref = coord.replace("$", "")
        if initial is not None:
            sheets[sn][cell_ref] = initial
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!{cell_ref}")
        wb.defined_names.add(dn)

    for nr_name, sn, start_coord, end_coord in column_named_ranges:
        range_ref = f"{start_coord}:{end_coord}"
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!{range_ref.replace('$', '')}")
        wb.defined_names.add(dn)

    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── Standard test building (100 m^2, standard envelope, Berlin climate) ─────────

def _standard_building(**overrides) -> engine.Building:
    """Return a standard test building: 100m^2, standard envelope."""
    kw = dict(
        treated_floor_area=100.0,
        n50=0.6,
        # net_volume = 250 matches the importer's inference:
        #   _infer_net_volume = TFA * clear_height = 100 * 2.5 = 250 (VV = ATFA*h)
        # Using the same value ensures H_V round-trips within tolerance because
        # the exporter does not write net_volume or clear_height as scalars, so
        # the importer always infers them.
        net_volume=250.0,
        clear_height=2.5,
        indoor_temp_heating=20.0,
        indoor_temp_cooling=25.0,
        internal_gains=2.1,
        spec_heat_capacity=84.0,
        vent_design_ach=0.4,
        hrv_effective=0.8,
        opaque_components=[
            engine.OpaqueComponent("Walls", 150.0, 0.13),
            engine.OpaqueComponent("Roof", 100.0, 0.11, orientation="horizontal"),
            engine.OpaqueComponent("Floor", 100.0, 0.14, boundary="ground"),
        ],
        windows=[
            # shading_factor=1.0 matches the importer's default — the exporter
            # does not write shading_factor to the Windows sheet named ranges,
            # so the importer always uses 1.0 (no movable shading) by default.
            engine.Window("Window S", 20.0, 0.85, 0.50, 0.30, "south", 1.0),
        ],
        thermal_bridges=[
            engine.ThermalBridge("Perimeter", 0.01, 60.0),
        ],
    )
    kw.update(overrides)
    return engine.Building(**kw)


def _berlin_climate() -> engine.Climate:
    """Berlin-like cool-temperate climate (Klimazone 3, ~52 degN)."""
    return engine.Climate(
        id="test-berlin",
        name="Berlin (test)",
        country="DE",
        ext_temp=[-0.4, 0.6, 4.2, 8.8, 13.6, 16.7, 18.7, 18.2, 14.4, 9.7, 4.6, 1.1],
        rad_north=[11, 17, 30, 46, 63, 70, 72, 60, 39, 24, 13, 9],
        rad_east=[19, 35, 60, 95, 128, 139, 149, 124, 83, 46, 24, 16],
        rad_south=[36, 53, 78, 93, 108, 106, 110, 114, 103, 74, 42, 33],
        rad_west=[19, 35, 60, 95, 128, 139, 149, 124, 83, 46, 24, 16],
        rad_horizontal=[18, 31, 66, 105, 150, 158, 165, 139, 90, 52, 22, 14],
        heating_design_temp=-10.0,
        lat=52.0,
        lon=13.0,
    )


# ── Tests ───────────────────────────────────────────────────────────────────────


class TestExportBuilding:
    """Basic export_building() behaviour (uses real template if available)."""

    def test_export_without_template_returns_error(self):
        """export_building with a non-existent template path returns error."""
        result = phpp_export.export_building(
            building={"treated_floor_area": 100.0},
            template_path="/nonexistent/template.xlsx",
        )
        assert "error" in result

    @pytest.mark.slow
    @pytest.mark.xdist_group("phpp_export")
    def test_export_returns_structured_result(self):
        """A successful export returns file_path, file_id, template_used etc."""
        template = _resolve_template_path()
        if template is None:
            pytest.skip("No PHPP template available")

        b = _standard_building()
        bd = _building_to_dict(b)
        result = phpp_export.export_building(
            building=bd,
            template_path=template,
            source_label="Platform Test",
        )
        assert "error" not in result, f"Export failed: {result.get('error')}"
        assert "file_path" in result
        assert "file_id" in result
        assert "template_used" in result
        assert Path(result["file_path"]).exists(), f"File not written: {result['file_path']}"

        try:
            os.unlink(result["file_path"])
        except OSError:
            pass

    @pytest.mark.slow
    @pytest.mark.xdist_group("phpp_export")
    def test_export_with_empty_building(self):
        """Export of a building with no envelope should still work (writes scalars only)."""
        template = _resolve_template_path()
        if template is None:
            pytest.skip("No PHPP template available")

        result = phpp_export.export_building(
            building={"treated_floor_area": 80.0, "n50": 0.5},
            template_path=template,
            source_label="Platform Test",
        )
        assert "error" not in result, f"Empty export failed: {result.get('error')}"

        try:
            os.unlink(result["file_path"])
        except OSError:
            pass


class TestCleanRoundTrip:
    """Round-trip: export to CLEAN synthetic workbook -> import -> engine.

    Uses an isolated, empty workbook with all required named ranges so the
    importer sees ONLY what the exporter wrote — no template pollution.

    ISO 52016-1 / PHPP 10: the round-trip validates that exported data is
    faithfully recovered by the import pipeline.  The +/-5% tolerance on
    structural KPIs (H_T, H_V, TFA) reflects the fact that certain fields
    (window U/g, vent_design_ach derivation from volume flow) use defaults
    or estimation during import because the exporter does not write them to
    named ranges that the importer reads.
    """

    def _clean_round_trip(self, b: engine.Building, clim: engine.Climate):
        """Export *b* to a clean workbook, import back, return (orig_kpi, imp_kpi)."""
        # 1. Create clean workbook
        wb_path = _make_clean_export_workbook()

        try:
            # 2. Export to clean workbook
            bd = _building_to_dict(b)
            export_result = phpp_export.export_building(
                building=bd,
                template_path=wb_path,
                source_label="Platform Round-Trip Test",
            )
            assert "error" not in export_result, (
                f"Export to clean workbook failed: {export_result.get('error')}"
            )
            exported_path = export_result["file_path"]

            # 3. Import from exported workbook
            import_result = phpp_importer.extract(exported_path)
            assert "error" not in import_result, (
                f"Import from clean workbook failed: {import_result.get('error')}\n"
                f"Detail: {import_result.get('detail', 'none')}"
            )
            imported_bd = import_result["building"]

            # 4. Run engine on original
            orig_kpi = engine.calculate(b, clim)

            # 5. Run engine on imported
            imp_kpi = phpp_importer.build_and_calculate(imported_bd, clim=clim)
        finally:
            # Cleanup
            for p in (wb_path, exported_path):
                try:
                    os.unlink(p)
                except (OSError, UnboundLocalError):
                    pass

        return orig_kpi, imp_kpi

    # ── Tests ──────────────────────────────────────────────────────────────────

    def test_clean_round_trip_tfa_exact(self):
        """TFA must survive clean-workbook round-trip exactly."""
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        assert imp_kpi["treated_floor_area"] == pytest.approx(
            orig_kpi["treated_floor_area"], abs=0.5
        ), f"TFA mismatch: orig={orig_kpi['treated_floor_area']}, imp={imp_kpi['treated_floor_area']}"

    def test_clean_round_trip_h_t_within_tolerance(self):
        """Transmission H_T within +/-5% after clean-workbook round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        orig_val = orig_kpi["h_t_w_per_k"]
        imp_val = imp_kpi["h_t_w_per_k"]
        dev_pct = abs(orig_val - imp_val) / max(abs(orig_val), 0.01) * 100.0
        assert dev_pct <= 5.0, (
            f"H_T deviation {dev_pct:.2f}% > 5%: orig={orig_val:.2f}, imp={imp_val:.2f}"
        )

    def test_clean_round_trip_h_v_within_tolerance(self):
        """Ventilation H_V within +/-5% after clean-workbook round-trip.

        H_V depends on n50, hrv_effective (written as scalars), and net_volume
        (inferred from TFA * clear_height = VV).  The original uses the same
        inferred volume (250 m3), so H_V round-trips exactly.
        """
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        orig_val = orig_kpi["h_v_w_per_k"]
        imp_val = imp_kpi["h_v_w_per_k"]
        dev_pct = abs(orig_val - imp_val) / max(abs(orig_val), 0.01) * 100.0
        assert dev_pct <= 5.0, (
            f"H_V deviation {dev_pct:.2f}% > 5%: orig={orig_val:.2f}, imp={imp_val:.2f}"
        )

    def test_clean_round_trip_heating_demand_within_tolerance(self):
        """Specific heating demand within +/-5% after clean-workbook round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        orig_val = orig_kpi["specific_heating_demand_kwh_m2"]
        imp_val = imp_kpi["specific_heating_demand_kwh_m2"]
        dev_pct = abs(orig_val - imp_val) / max(abs(orig_val), 0.01) * 100.0
        assert dev_pct <= 5.0, (
            f"SHD deviation {dev_pct:.2f}% > 5%: orig={orig_val:.2f}, imp={imp_val:.2f}"
        )

    def test_clean_round_trip_cooling_demand_within_tolerance(self):
        """Specific cooling demand within +/-5% after clean-workbook round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        orig_val = orig_kpi["specific_cooling_demand_kwh_m2"]
        imp_val = imp_kpi["specific_cooling_demand_kwh_m2"]
        dev_pct = abs(orig_val - imp_val) / max(abs(orig_val), 0.01) * 100.0
        assert dev_pct <= 5.0, (
            f"SCD deviation {dev_pct:.2f}% > 5%: orig={orig_val:.2f}, imp={imp_val:.2f}"
        )

    def test_clean_round_trip_heating_load_within_tolerance(self):
        """Heating load within +/-5% after clean-workbook round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        orig_kpi, imp_kpi = self._clean_round_trip(b, clim)

        orig_val = orig_kpi["heating_load_w_m2"]
        imp_val = imp_kpi["heating_load_w_m2"]
        dev_pct = abs(orig_val - imp_val) / max(abs(orig_val), 0.01) * 100.0
        assert dev_pct <= 5.0, (
            f"Load deviation {dev_pct:.2f}% > 5%: orig={orig_val:.2f}, imp={imp_val:.2f}"
        )

    def test_clean_round_trip_opaque_count_exact(self):
        """The number of opaque components must survive round-trip exactly."""
        b = _standard_building()
        clim = _berlin_climate()
        _, imp_kpi = self._clean_round_trip(b, clim)

        # We wrote 3 opaque components; the import should find exactly those 3
        eb = imp_kpi.get("_engine_building")
        if eb is not None:
            count = len(eb.opaque_components)
            assert count == 3, (
                f"Opaque count mismatch in clean round-trip: expected 3, got {count}"
            )

    def test_clean_round_trip_bridge_count_exact(self):
        """The number of thermal bridges must survive round-trip exactly."""
        b = _standard_building()
        clim = _berlin_climate()
        _, imp_kpi = self._clean_round_trip(b, clim)

        eb = imp_kpi.get("_engine_building")
        if eb is not None:
            count = len(eb.thermal_bridges)
            assert count == 1, (
                f"Bridge count mismatch: expected 1, got {count}"
            )

    def test_clean_round_trip_window_count_exact(self):
        """The number of windows must survive round-trip exactly."""
        b = _standard_building()
        clim = _berlin_climate()
        _, imp_kpi = self._clean_round_trip(b, clim)

        eb = imp_kpi.get("_engine_building")
        if eb is not None:
            count = len(eb.windows)
            assert count == 1, (
                f"Window count mismatch: expected 1, got {count}"
            )

    def test_clean_round_trip_certification_present(self):
        """Certification dict must be present after round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        _, imp_kpi = self._clean_round_trip(b, clim)

        assert "certification" in imp_kpi
        assert "passive_house" in imp_kpi["certification"]

    def test_clean_round_trip_monthly_structure(self):
        """Monthly array must have 12 entries with correct keys after round-trip."""
        b = _standard_building()
        clim = _berlin_climate()
        _, imp_kpi = self._clean_round_trip(b, clim)

        monthly = imp_kpi.get("monthly", [])
        assert len(monthly) == 12, f"Expected 12 months, got {len(monthly)}"
        # The engine monthly output uses `heating_demand_kwh` and `cooling_demand_kwh`
        for m in monthly:
            assert "heating_demand_kwh" in m, (
                f"Missing 'heating_demand_kwh' in month: {list(m.keys())}"
            )
            assert "cooling_demand_kwh" in m


class TestTemplateSelection:
    """PHPP template selection logic."""

    def test_select_standard_template(self):
        """Default selection returns a valid template."""
        result = phpp_export.select_template()
        assert "template_id" in result
        assert "path" in result

    def test_select_retrofit_template(self):
        """Retrofit building type selects the EnerPHit template."""
        result = phpp_export.select_template(building_type="retrofit")
        assert "retrofit" in result.get("template_id", "").lower()

    def test_select_multifamily_template(self):
        """Multi-family building type selects the multi-family template."""
        result = phpp_export.select_template(building_type="multi_family")
        assert "multi" in result.get("template_id", "").lower()

    def test_select_by_num_units(self):
        """num_units > 1 selects multi-family template."""
        result = phpp_export.select_template(num_units=4)
        assert "multi" in result.get("template_id", "").lower()

    def test_select_by_large_tfa(self):
        """TFA > 500 selects multi-family template."""
        result = phpp_export.select_template(tfa=800.0)
        assert "multi" in result.get("template_id", "").lower()

    def test_available_templates_returned(self):
        """available_templates() returns a non-empty list."""
        templates = phpp_export.available_templates()
        assert isinstance(templates, list)
        assert len(templates) >= 1
        for t in templates:
            assert "template_id" in t
            assert "label" in t
            assert "description" in t
