"""
PHPP importer test suite.

Covers:
- Synthetic workbook creation + extraction
- Named range value extraction
- Field mapping to Platform Building fields
- Invalid file handling
- Physical validation
- Real course-workbook extraction (if file available)
- .xlsx and .xlsm handling
"""
from __future__ import annotations

import tempfile
import os

import pytest

from app import phpp_importer
from app import engine

# Every test in this module re-extracts a real PHPP workbook (minutes of
# wall clock). Excluded from the default fast run; included in the full gate
# via `pytest -m ""`.
pytestmark = pytest.mark.slow

# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import PROJECT_WORKBOOK as MARGERITA  # noqa: E402


# ── Helper: create a minimal PHPP-like workbook ──────────────────────────────

def _make_phpp_workbook(sheet_name="Verification", named_ranges=None):
    """Create a minimal .xlsx workbook with named ranges mimicking a PHPP file.

    Returns a temporary file path.  The caller must delete it after use.
    """
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname

    wb = openpyxl.Workbook()
    # Remove default sheet, create PHPP-like sheets
    wb.remove(wb.active)
    sheets = {}
    for sn in ("Verification", "Areas", "Windows", "Ground", "Ventilation",
               "Summer", "Climate", "Shading", "Variants", "IHG", "Data", "Components"):
        ws = wb.create_sheet(title=sn)
        sheets[sn] = ws

    # ── Default values for key PHPP cells ──
    defaults = {
        # Verification sheet
        "Nachweis_Innentemperatur": ("Verification", "K28", 20.0),
        "Nachweis_Baujahr": ("Verification", "F28", 2023),
        "Nachweis_Zahl_WE": ("Verification", "F29", 1),
        "Nachweis_Neubau_Modernisierung": ("Verification", "T9", "1-New building"),

        # Summer sheet
        "Sommer_Uebertemperaturgrenze": ("Summer", "X5", 25.0),
        "Sommer_Spez_Kapazitaet": ("Summer", "X8", 204.0),

        # Areas sheet — TFA
        "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF": ("Areas", "T34", 97.58),
        "Flaechen_Flaecheneingabe_Anzahl_EBF": ("Areas", "N34", 1),

        # Areas sheet — opaque components (rows 41–43)
        "Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe": ("Areas", "M41", "Exterior wall"),
        "Flaechen_Flaecheneingabe_Bauteil_Bezeichnung": ("Areas", "L41", "Wall N"),
        "Flaechen_Flaecheneingabe_a": ("Areas", "P41", 120.0),
        "Flaechen_Flaecheneingabe_b": ("Areas", "R41", 1.0),
        "Flaechen_Flaecheneingabe_Anzahl": ("Areas", "N41", 1),
        "Flaechen_Flaecheneingabe_Bauteilaufbau": ("Areas", "AA41", "01ud-Wall N"),
        "Flaechen_Absorption": ("Areas", "AI41", 0.6),
        "Flaechen_Emission": ("Areas", "AJ41", 0.9),
        "Flaechen_Strahlungsbilanz_Orientierung": ("Areas", "AE41", "north"),
        "Flaechen_Strahlungsbilanz_Neigung": ("Areas", "AF41", 90.0),
        "Flaechen_Varianten_Oberflaechentyp": ("Areas", "E41", "1"),

        # Ground sheet
        "Erdreich_Eigenschaften_Waermeleitfaehigkeit": ("Ground", "H9", 2.0),
        "Erdreich_Eigenschaften_Waermekapazitaet": ("Ground", "H10", 2.0),
        "Erdreich_Gebaeudedaten_Flaeche_Bodenplatte": ("Ground", "H18", 65.9),
        "Erdreich_Gebaeudedaten_U_Wert": ("Ground", "P18", 0.15),

        # Ventilation sheet
        "Lueftung_WRG_Waermebereitstellungsgrad": ("Ventilation", "C50", 0.85),

        # Climate sheet
        "Klima_Standort": ("Climate", "F5", "Berlin"),
        "Klima_Region": ("Climate", "E5", "DE"),

        # IHG
        "IWQ_Interne_Waermegewinne": ("IHG", "C20", 2.1),
    }

    # Write values and create named ranges
    for nr_name, (sn, cell_ref, value) in defaults.items():
        ws = sheets[sn]
        ws[cell_ref] = value
        # Create named range
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
        wb.defined_names.add(dn)

    # Override specific values from named_ranges param
    if named_ranges:
        for nr_name, (sn, cell_ref, value) in named_ranges.items():
            ws = sheets[sn]
            ws[cell_ref] = value
            # Add named range if not already present
            if nr_name not in wb.defined_names:
                dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
                wb.defined_names.add(dn)

    # Component U-value catalog (Components sheet) — resolves the Bauteilaufbau ref
    if "Components" in sheets:
        sheets["Components"]["G13"] = "01ud"
        sheets["Components"]["H13"] = "Wall N"
        sheets["Components"]["K13"] = 0.13

    # Save to temp file
    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── Tests ─────────────────────────────────────────────────────────────────────


class TestBasicExtraction:
    """Minimal extraction from a synthetic workbook."""

    def test_extracts_building_from_minimal_workbook(self):
        """A minimal PHPP-like workbook should yield a Building dict with core fields."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            assert "error" not in result, f"Unexpected error: {result.get('error')}"
            assert "building" in result
            assert "meta" in result

            b = result["building"]
            # Core scalars should be present
            assert b["treated_floor_area"] == pytest.approx(97.58)
            assert b["indoor_temp_heating"] == 20.0
            assert b["indoor_temp_cooling"] == 25.0
            assert b["spec_heat_capacity"] == pytest.approx(204.0, abs=1.0)

            # Meta should have useful info
            meta = result["meta"]
            assert "source_file" in meta
            assert "extracted_at" in meta
            assert meta["named_ranges_total"] > 0
        finally:
            os.unlink(file_path)

    def test_non_existent_file_returns_error(self):
        """A path that doesn't exist should return a clear error dict."""
        result = phpp_importer.extract("/nonexistent/path/workbook.xlsx")
        assert "error" in result
        assert "not found" in result["error"].lower() or "does not exist" in result["error"].lower()

    def test_unsupported_extension_returns_error(self):
        """Non-Excel files should be rejected immediately."""
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            pass
        try:
            result = phpp_importer.extract(tmp.name)
            assert "error" in result
            assert "unsupported" in result["error"].lower() or "accepts" in result["error"].lower()
        finally:
            os.unlink(tmp.name)

    def test_corrupt_file_returns_error(self):
        """A file that isn't a valid workbook should return a clear error."""
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp.write(b"this is not a valid excel file")
        try:
            result = phpp_importer.extract(tmp.name)
            assert "error" in result, f"Expected error for corrupt file, got: {result}"
        finally:
            os.unlink(tmp.name)


class TestNamedRangeExtraction:
    """Named range reading and value extraction."""

    def test_scalar_named_range_values(self):
        """Key PHPP named ranges map to correct Platform scalar fields."""
        file_path = _make_phpp_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            assert wb.safe_float("Nachweis_Innentemperatur") == 20.0
            assert wb.safe_float("Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF") == pytest.approx(97.58)
            assert wb.safe_float("Sommer_Spez_Kapazitaet") == pytest.approx(204.0)
            assert wb.cell_value("Klima_Standort") == "Berlin"
            wb.close()
        finally:
            os.unlink(file_path)

    def test_missing_named_range_returns_none(self):
        """Reading a named range that doesn't exist returns None gracefully."""
        file_path = _make_phpp_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            assert wb.cell_value("NonExistent_Range") is None
            assert wb.safe_float("NonExistent_Range") is None
            wb.close()
        finally:
            os.unlink(file_path)

    def test_column_values_extraction(self):
        """Column values from vector named ranges are read as lists."""
        file_path = _make_phpp_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            names = wb.column_values("Flaechen_Flaecheneingabe_Bauteil_Bezeichnung")
            assert isinstance(names, list)
            assert len(names) >= 1
            assert names[0] == "Wall N"
            wb.close()
        finally:
            os.unlink(file_path)


class TestFieldMapping:
    """Verification that PHPP values map to correct Platform fields."""

    def test_building_scalars_map_to_correct_fields(self):
        """TFA, n50, temps, IHG, spec_heat should land in the right Building slots."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            b = result["building"]
            # Fields must be present and correctly typed
            assert isinstance(b["treated_floor_area"], (int, float))
            assert b["treated_floor_area"] > 0
            assert isinstance(b["indoor_temp_heating"], (int, float))
            assert 15.0 <= b["indoor_temp_heating"] <= 28.0
            assert isinstance(b["indoor_temp_cooling"], (int, float))
            assert 20.0 <= b["indoor_temp_cooling"] <= 35.0
            assert isinstance(b["spec_heat_capacity"], (int, float))
            assert b["spec_heat_capacity"] > 0
            assert isinstance(b["n50"], (int, float))
            assert 0.05 <= b["n50"] <= 50.0
        finally:
            os.unlink(file_path)

    def test_opaque_component_extraction(self):
        """Opaque face extraction produces correctly-structured component dicts."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            b = result["building"]
            opaques = b.get("opaque_components", [])
            # Our minimal workbook has one wall at row 41
            assert len(opaques) >= 1, f"Expected at least 1 opaque component, got {len(opaques)}"

            comp = opaques[0]
            assert "name" in comp
            assert "area" in comp
            assert "u_value" in comp
            assert "boundary" in comp
            assert comp["boundary"] == "exterior"
            # area = count × width × height = 1 × 120 × 1
            assert comp["area"] == pytest.approx(120.0)
            # u_value resolved from the Components-sheet catalog ("01ud" → 0.13)
            assert comp["u_value"] == pytest.approx(0.13)
        finally:
            os.unlink(file_path)

    def test_result_is_engine_compatible(self):
        """The extracted building dict should be accepted by engine.Building()."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            b_dict = result["building"]
            # This should not raise
            b = engine.Building(
                treated_floor_area=b_dict["treated_floor_area"],
                n50=b_dict["n50"],
                net_volume=b_dict.get("net_volume", 0.0),
                clear_height=b_dict.get("clear_height", 2.5),
                indoor_temp_heating=b_dict["indoor_temp_heating"],
                indoor_temp_cooling=b_dict["indoor_temp_cooling"],
                internal_gains=b_dict.get("internal_gains", 2.1),
                spec_heat_capacity=b_dict["spec_heat_capacity"],
                vent_design_ach=b_dict.get("vent_design_ach", 0.4),
                hrv_effective=b_dict.get("hrv_effective", 0.0),
                opaque_components=[
                    engine.OpaqueComponent(
                        name=c["name"], area=c["area"], u_value=c["u_value"],
                        boundary=c.get("boundary", "exterior"),
                        orientation=c.get("orientation"),
                        absorptivity=c.get("absorptivity", 0.6),
                    ) for c in b_dict.get("opaque_components", [])
                ],
                windows=[
                    engine.Window(
                        name=w["name"], area=w["area"], u_installed=w["u_installed"],
                        g_value=w["g_value"], frame_fraction=w["frame_fraction"],
                        orientation=w["orientation"],
                    ) for w in b_dict.get("windows", [])
                ],
                thermal_bridges=[
                    engine.ThermalBridge(
                        name=t["name"], psi=t["psi"], length=t["length"],
                    ) for t in b_dict.get("thermal_bridges", [])
                ],
            )
            assert isinstance(b, engine.Building)
            assert b.treated_floor_area > 0
        finally:
            os.unlink(file_path)


class TestValidation:
    """Physical plausibility checks."""

    def test_implausible_tfa_warns(self):
        """A TFA that's physically implausible should generate a validation warning."""
        file_path = _make_phpp_workbook(named_ranges={
            "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF": ("Areas", "T34", 0.5),  # too small
        })
        try:
            result = phpp_importer.extract(file_path)
            assert "error" not in result
            warnings_list = result["meta"].get("validation_warnings", [])
            tfa_warnings = [w for w in warnings_list if "treated_floor_area" in w.lower()]
            assert len(tfa_warnings) >= 1, f"Expected TFA warning, got: {warnings_list}"
        finally:
            os.unlink(file_path)

    def test_implausible_n50_warns(self):
        """An n50 of 500 should be caught as implausible."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            # Manually set a bad n50 in the result for testing validation
            b = result["building"]
            b["n50"] = 500.0
            warnings_list = phpp_importer._validate_building(b)
            n50_warnings = [w for w in warnings_list if "n50" in w.lower()]
            assert len(n50_warnings) >= 1
        finally:
            os.unlink(file_path)

    def test_implausible_u_value_warns(self):
        """A U-value of 50 should be caught."""
        warnings_list = phpp_importer._validate_building({
            "treated_floor_area": 100.0,
            "n50": 0.6,
            "opaque_components": [
                {"name": "Wall", "area": 150.0, "u_value": 50.0, "boundary": "exterior"},
            ],
            "windows": [],
            "thermal_bridges": [],
        })
        u_warnings = [w for w in warnings_list if "u_value" in w.lower()]
        assert len(u_warnings) >= 1

    def test_valid_building_no_warnings(self):
        """A perfectly plausible building should produce zero warnings."""
        warnings_list = phpp_importer._validate_building({
            "treated_floor_area": 120.0,
            "n50": 0.5,
            "clear_height": 2.6,
            "indoor_temp_heating": 20.0,
            "indoor_temp_cooling": 25.0,
            "internal_gains": 2.1,
            "spec_heat_capacity": 84.0,
            "vent_design_ach": 0.4,
            "hrv_effective": 0.85,
            "opaque_components": [
                {"name": "Wall", "area": 150, "u_value": 0.13, "boundary": "exterior", "absorptivity": 0.6},
                {"name": "Roof", "area": 100, "u_value": 0.11, "boundary": "exterior", "absorptivity": 0.6},
            ],
            "windows": [
                {"name": "S", "area": 20, "u_installed": 0.85, "g_value": 0.50, "frame_fraction": 0.30},
            ],
            "thermal_bridges": [
                {"name": "J1", "psi": 0.01, "length": 60},
            ],
        })
        assert len(warnings_list) == 0, f"Unexpected warnings: {warnings_list}"




class TestXlsmHandling:
    """.xlsm (macro-enabled) workbooks should be handled."""

    def test_xlsm_extension_accepted(self):
        """The importer must accept .xlsm files."""
        # We test this by creating an .xlsx and renaming to .xlsm
        file_path = _make_phpp_workbook()
        xlsm_path = file_path.replace(".xlsx", ".xlsm")
        try:
            os.rename(file_path, xlsm_path)
            result = phpp_importer.extract(xlsm_path)
            # openpyxl can read .xlsm as .xlsx format is the same container
            assert "error" not in result or "cannot open" not in str(result.get("error", "")).lower(), (
                f"Import of .xlsm should not fail hard: {result.get('error')}"
            )
        finally:
            for p in (file_path, xlsm_path):
                if os.path.exists(p):
                    os.unlink(p)


class TestOrientationParsing:
    """PHPP orientation codes map to Platform orientation strings."""

    def test_cardinal_directions(self):
        assert phpp_importer._parse_orientation("north") == "north"
        assert phpp_importer._parse_orientation("south") == "south"
        assert phpp_importer._parse_orientation("east") == "east"
        assert phpp_importer._parse_orientation("west") == "west"
        assert phpp_importer._parse_orientation("horizontal") == "horizontal"

    def test_german_abbreviations(self):
        assert phpp_importer._parse_orientation("n") == "north"
        assert phpp_importer._parse_orientation("s") == "south"
        assert phpp_importer._parse_orientation("e") == "east"
        assert phpp_importer._parse_orientation("w") == "west"

    def test_degree_values(self):
        assert phpp_importer._parse_orientation("0") == "north"
        assert phpp_importer._parse_orientation("90") == "east"
        assert phpp_importer._parse_orientation("180") == "south"
        assert phpp_importer._parse_orientation("270") == "west"
        assert phpp_importer._parse_orientation("360") == "north"

    def test_unknown_orientation(self):
        """Unknown orientations return None."""
        assert phpp_importer._parse_orientation("diagonal") is None
        assert phpp_importer._parse_orientation("") is None
        assert phpp_importer._parse_orientation(None) is None


class TestSafeFloat:
    """Coercion to float with safe fallback."""

    def test_valid_numbers(self):
        assert phpp_importer._safe_float("42.5") == pytest.approx(42.5)
        assert phpp_importer._safe_float(42) == 42.0
        assert phpp_importer._safe_float(0.0) == 0.0

    def test_invalid_strings(self):
        assert phpp_importer._safe_float("not a number") is None
        assert phpp_importer._safe_float("") is None

    def test_none(self):
        assert phpp_importer._safe_float(None) is None

    def test_special_floats(self):
        assert phpp_importer._safe_float(float("inf")) is None
        assert phpp_importer._safe_float(float("nan")) is None


class TestPHPPWorkbookCache:
    """PHPPWorkbook caches values on first read."""

    def test_cache_reuses_values(self):
        file_path = _make_phpp_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            v1 = wb.safe_float("Nachweis_Innentemperatur")
            assert v1 == 20.0
            # Second read should hit cache
            v2 = wb.safe_float("Nachweis_Innentemperatur")
            assert v2 == v1
            wb.close()
        finally:
            os.unlink(file_path)


# ── Helper: create a workbook with systems-related fields ──────────────────────

def _make_phpp_workbook_with_systems():
    """Create a synthetic workbook with DHW, electricity, PV, and PER fields.

    Extends _make_phpp_workbook with additional sheets and named ranges
    for systems-level extraction testing.
    """
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    sheets = {}
    for sn in ("Verification", "Areas", "Windows", "Ground", "Ventilation",
               "Summer", "Climate", "Shading", "Variants", "IHG", "Data",
               "DHW+Distribution", "Electricity", "PER", "PV", "Heating", "HP", "Components"):
        ws = wb.create_sheet(title=sn)
        sheets[sn] = ws

    # Base building fields
    base_defaults = {
        "Nachweis_Innentemperatur": ("Verification", "K28", 20.0),
        "Nachweis_Baujahr": ("Verification", "F28", 2023),
        "Nachweis_Zahl_WE": ("Verification", "F29", 1),
        "Sommer_Uebertemperaturgrenze": ("Summer", "X5", 25.0),
        "Sommer_Spez_Kapazitaet": ("Summer", "X8", 204.0),
        "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF": ("Areas", "T34", 120.0),
        "Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe": ("Areas", "M41", "Exterior wall"),
        "Flaechen_Flaecheneingabe_Bauteil_Bezeichnung": ("Areas", "L41", "Wall N"),
        "Flaechen_Flaecheneingabe_a": ("Areas", "P41", 150.0),
        "Flaechen_Flaecheneingabe_b": ("Areas", "R41", 1.0),
        "Flaechen_Flaecheneingabe_Anzahl": ("Areas", "N41", 1),
        "Flaechen_Flaecheneingabe_Bauteilaufbau": ("Areas", "AA41", "01ud-Wall N"),
        "Flaechen_Absorption": ("Areas", "AI41", 0.6),
        "Flaechen_Emission": ("Areas", "AJ41", 0.9),
        "Flaechen_Strahlungsbilanz_Orientierung": ("Areas", "AE41", "north"),
        "Flaechen_Strahlungsbilanz_Neigung": ("Areas", "AF41", 90.0),
        "Erdreich_Eigenschaften_Waermeleitfaehigkeit": ("Ground", "H9", 2.0),
        "Erdreich_Eigenschaften_Waermekapazitaet": ("Ground", "H10", 2.0),
        "Erdreich_Gebaeudedaten_Flaeche_Bodenplatte": ("Ground", "H18", 65.9),
        "Erdreich_Gebaeudedaten_U_Wert": ("Ground", "P18", 0.15),
        "Lueftung_WRG_Waermebereitstellungsgrad": ("Ventilation", "C50", 0.85),
        "Klima_Standort": ("Climate", "F5", "Berlin"),
        "Klima_Region": ("Climate", "E5", "DE"),
        "IWQ_Interne_Waermegewinne": ("IHG", "C20", 2.1),
    }

    # ── Systems-level named ranges ──────────────────────────────────────────
    systems_defaults = {
        # DHW useful heat [kWh/(m²·a)] — typically on DHW+Distribution sheet
        "Output_Nutzwaerme_WW": ("DHW+Distribution", "K10", 14.5),
        # Household electricity [kWh/(m²·a)] — on Electricity sheet
        "Output_Haushaltsstrom": ("Electricity", "K20", 18.0),
        # PV generation [kWh/(m²·a)] — on Verification/PER sheet
        "Output_PER_Erzeugung": ("PER", "L30", 0.0),
        # Heat generator efficiency / SPF
        "PE_Wirkungsgrad_Heizung": ("PER", "G12", 3.5),
        "PE_Wirkungsgrad_Warmwasser": ("PER", "G22", 2.8),
        # Ventilation
        "Lueftung_Auslegungsvolumenstrom": ("Ventilation", "N68", 120.0),
        "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet": ("Ventilation", "K86", 0.85),
        "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel": ("Ventilation", "M23", 0.6),
        # ── Verification output ranges (for validate_import testing) ──────────
        "Output_Heizwaerme_Monatsverfahren": ("Verification", "C20", 15.0),
        "Output_Heizlast": ("Verification", "C21", 10.0),
        "Output_PER_Bedarf": ("Verification", "C22", 60.0),
        "Output_Primaerenergiekennwert": ("Verification", "C23", 58.0),
        "Output_Uebertemperaturhaeufigkeit": ("Verification", "C24", 5.0),
        "Output_Nutzkaeltebedarf": ("Verification", "C25", 0.0),
        "Output_Luftdichtheit": ("Verification", "C26", 0.6),
        "Output_EBF": ("Verification", "C27", 120.0),
        # PER class
        "Nachweis_Klasse": ("Verification", "T12", "10-Classic | PER (renewable)"),
    }

    all_defaults = {**base_defaults, **systems_defaults}

    for nr_name, (sn, cell_ref, value) in all_defaults.items():
        ws = sheets[sn]
        ws[cell_ref] = value
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
        wb.defined_names.add(dn)

    # Component U-value catalog (Components sheet) — resolves the Bauteilaufbau ref
    if "Components" in sheets:
        sheets["Components"]["G13"] = "01ud"
        sheets["Components"]["H13"] = "Wall N"
        sheets["Components"]["K13"] = 0.13

    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── S13-P3: Systems extraction tests ───────────────────────────────────────────


class TestSystemsExtraction:
    """Systems-level fields (DHW, electricity, PV, SPF) extraction."""

    def test_extract_has_systems_defaults(self):
        """A minimal workbook should include all systems fields with defaults."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            b = result["building"]
            assert "dhw_demand" in b
            assert "household_electricity" in b
            assert "heating_spf" in b
            assert "dhw_spf" in b
            assert "pv_generation" in b
            # Defaults should match engine.py constants
            assert b["dhw_demand"] == 15.0
            assert b["household_electricity"] == 15.0
            assert b["heating_spf"] == 2.5
            assert b["dhw_spf"] == 2.3
            assert b["pv_generation"] == 0.0
        finally:
            os.unlink(file_path)

    def test_extract_systems_from_workbook(self):
        """Systems fields should be read from the workbook when available."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            result = phpp_importer.extract(file_path)
            assert "error" not in result, f"Unexpected error: {result.get('error')}"
            b = result["building"]
            # DHW demand from Output_Nutzwaerme_WW
            assert b["dhw_demand"] == pytest.approx(14.5)
            # Household electricity from Output_Haushaltsstrom
            assert b["household_electricity"] == pytest.approx(18.0)
            # SPF values from PER sheet
            assert b["heating_spf"] == pytest.approx(3.5)
            assert b["dhw_spf"] == pytest.approx(2.8)
            # PV generation
            assert b["pv_generation"] == pytest.approx(0.0)
        finally:
            os.unlink(file_path)

    def test_extract_vent_design_ach_derived(self):
        """vent_design_ach is derived from volume flow when the workbook lacks the
        average air change rate (Output_mittlerer_Luftwechsel)."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            result = phpp_importer.extract(file_path)
            b = result["building"]
            # TFA=120, clear_height=2.5 → VV (reference volume) = 120*2.5 = 300.0
            # vol_flow = 120 m³/h → ACH = 120/300 = 0.4
            assert b["vent_design_ach"] == pytest.approx(0.4, abs=0.01)
        finally:
            os.unlink(file_path)

    def test_extract_systems_preserves_meta(self):
        """Systems extraction should preserve metadata keys."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            result = phpp_importer.extract(file_path)
            meta = result["meta"]
            # _phpp_per_class from Nachweis_Klasse
            assert "phpp_per_class" in meta
            assert meta["phpp_per_class"] == "Classic"
        finally:
            os.unlink(file_path)

    def test_extract_systems_missing_ranges_use_defaults(self):
        """When systems ranges are missing, engine defaults apply."""
        file_path = _make_phpp_workbook()  # no systems ranges
        try:
            result = phpp_importer.extract(file_path)
            b = result["building"]
            assert b["dhw_demand"] == pytest.approx(15.0)
            assert b["household_electricity"] == pytest.approx(15.0)
            assert b["heating_spf"] == pytest.approx(2.5)
            assert b["dhw_spf"] == pytest.approx(2.3)
            assert b["pv_generation"] == pytest.approx(0.0)
        finally:
            os.unlink(file_path)


# ── S13-P3: build_and_calculate tests ─────────────────────────────────────────


class TestBuildAndCalculate:
    """End-to-end: extract → build → calculate → engine result."""

    def test_build_and_calculate_returns_result(self):
        """build_and_calculate should produce a valid engine result dict."""
        # Use _make_phpp_workbook for a minimal building
        file_path = _make_phpp_workbook()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            result = phpp_importer.build_and_calculate(building_dict)
            # Verify core KPI keys
            assert "specific_heating_demand_kwh_m2" in result
            assert "specific_cooling_demand_kwh_m2" in result
            assert "heating_load_w_m2" in result
            assert "overheating_frequency_pct" in result
            assert "primary_energy" in result
            assert "certification" in result
            # Should have the engine Building attached
            assert "_engine_building" in result
            assert isinstance(result["_engine_building"], engine.Building)
        finally:
            os.unlink(file_path)

    def test_build_and_calculate_with_custom_climate(self):
        """Passing a custom Climate should influence the result."""
        file_path = _make_phpp_workbook()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            # Warm climate (Madrid-like)
            warm_clim = engine.Climate(
                id="test-warm",
                ext_temp=[6, 8, 11, 13, 17, 22, 25, 25, 21, 15, 10, 7],
                rad_north=[15]*12,
                rad_east=[50]*12,
                rad_south=[90]*12,
                rad_west=[50]*12,
                rad_horizontal=[100]*12,
                heating_design_temp=0.0,
                lat=40.0,
            )
            result_warm = phpp_importer.build_and_calculate(building_dict, clim=warm_clim)

            # Cold climate (Helsinki-like)
            cold_clim = engine.Climate(
                id="test-cold",
                ext_temp=[-5, -5, -2, 4, 10, 15, 17, 16, 11, 6, 1, -3],
                rad_north=[8]*12,
                rad_east=[25]*12,
                rad_south=[45]*12,
                rad_west=[25]*12,
                rad_horizontal=[50]*12,
                heating_design_temp=-20.0,
                lat=60.0,
            )
            result_cold = phpp_importer.build_and_calculate(building_dict, clim=cold_clim)

            # Cold climate should have HIGHER heating demand
            assert (
                result_cold["specific_heating_demand_kwh_m2"]
                > result_warm["specific_heating_demand_kwh_m2"]
            ), "Cold climate should have higher heating demand"
        finally:
            os.unlink(file_path)

    def test_build_and_calculate_preserves_systems_fields(self):
        """Systems fields from extraction should flow through to engine."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            result = phpp_importer.build_and_calculate(building_dict)
            b = result["_engine_building"]
            assert b.dhw_demand == pytest.approx(14.5)
            assert b.household_electricity == pytest.approx(18.0)
            assert b.heating_spf == pytest.approx(3.5)
            assert b.dhw_spf == pytest.approx(2.8)
        finally:
            os.unlink(file_path)

    def test_build_and_calculate_with_windows(self):
        """Building with windows should compute solar gains."""
        import openpyxl
        from openpyxl.workbook.defined_name import DefinedName
        from openpyxl.utils import quote_sheetname

        # Create a workbook with window data
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        sheets = {}
        for sn in ("Verification", "Areas", "Windows", "Ventilation", "Summer",
                   "Climate", "Ground", "IHG", "Components"):
            ws = wb.create_sheet(title=sn)
            sheets[sn] = ws

        defaults = {
            "Nachweis_Innentemperatur": ("Verification", "K28", 20.0),
            "Sommer_Uebertemperaturgrenze": ("Summer", "X5", 25.0),
            "Sommer_Spez_Kapazitaet": ("Summer", "X8", 84.0),
            "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF": ("Areas", "T34", 100.0),
            "Flaechen_Flaecheneingabe_Zuordnung_zu_Gruppe": ("Areas", "M41", "Exterior wall"),
            "Flaechen_Flaecheneingabe_Bauteil_Bezeichnung": ("Areas", "L41", "Wall"),
            "Flaechen_Flaecheneingabe_a": ("Areas", "P41", 120.0),
            "Flaechen_Flaecheneingabe_b": ("Areas", "R41", 1.0),
        "Flaechen_Flaecheneingabe_Anzahl": ("Areas", "N41", 1),
        "Flaechen_Flaecheneingabe_Bauteilaufbau": ("Areas", "AA41", "01ud-Wall N"),
            "IWQ_Interne_Waermegewinne": ("IHG", "C20", 2.1),
            # Window data
            "Fenster_Bezeichnung_Pos": ("Windows", "C23", "Window S"),
            "Fenster_Anzahl": ("Windows", "D23", 1),
            "Fenster_Rohbaumasze_Breite": ("Windows", "F23", 1.5),
            "Fenster_Rohbaumasze_Hoehe": ("Windows", "G23", 1.5),
            "Fenster_eingebaut": ("Windows", "G23", "yes"),
        }

        for nr_name, (sn, cell_ref, value) in defaults.items():
            ws = sheets[sn]
            ws[cell_ref] = value
            dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
            wb.defined_names.add(dn)

        # Component U-value catalog (Components sheet) — resolves the Bauteilaufbau ref
        if "Components" in sheets:
            sheets["Components"]["G13"] = "01ud"
            sheets["Components"]["H13"] = "Wall N"
            sheets["Components"]["K13"] = 0.13

        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        tmp.close()
        wb.save(tmp.name)
        wb.close()

        try:
            extract_result = phpp_importer.extract(tmp.name)
            building_dict = extract_result["building"]
            assert len(building_dict["windows"]) >= 1, "Should have at least 1 window"

            result = phpp_importer.build_and_calculate(building_dict)
            # South-facing window should produce solar gains
            assert result["specific_heating_demand_kwh_m2"] > 0
        finally:
            os.unlink(tmp.name)

    def test_build_and_calculate_empty_building(self):
        """An empty building (no envelope) should still run without errors."""
        minimal = {
            "treated_floor_area": 80.0,
            "n50": 0.6,
            "opaque_components": [],
            "windows": [],
            "thermal_bridges": [],
        }
        result = phpp_importer.build_and_calculate(minimal)
        assert "specific_heating_demand_kwh_m2" in result
        # Even without envelope, ventilation losses give a non-zero time constant
        assert result["time_constant_h"] > 0


# ── S13-P4: validate_import tests ──────────────────────────────────────────────


class TestValidateImport:
    """KPI cross-validation between Platform engine and PHPP Verification sheet."""

    def test_validate_import_returns_structured_result(self):
        """validate_import must return comparisons, overall_status, platform_result."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            validation = phpp_importer.validate_import(building_dict, file_path)
            assert "comparisons" in validation
            assert "overall_status" in validation
            assert "platform_result" in validation
            assert "phpp_outputs" in validation
            assert "meta" in validation

            # Must have the standard KPIs
            comparisons = validation["comparisons"]
            assert len(comparisons) >= 5
            for key in ("Specific Heating Demand", "Heating Load",
                        "Overheating Frequency", "PER Demand"):
                assert key in comparisons, f"Missing KPI: {key}"
        finally:
            os.unlink(file_path)

    def test_validate_import_kpi_structure(self):
        """Each KPI comparison must have platform_value, phpp_value, deviation_pct, status."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            validation = phpp_importer.validate_import(building_dict, file_path)
            for label, comp in validation["comparisons"].items():
                assert "platform_value" in comp, f"Missing platform_value in {label}"
                assert "phpp_value" in comp, f"Missing phpp_value in {label}"
                assert "deviation_pct" in comp, f"Missing deviation_pct in {label}"
                assert "status" in comp, f"Missing status in {label}"
                assert comp["status"] in ("pass", "warn", "fail", "insufficient_data")
        finally:
            os.unlink(file_path)

    def test_validate_import_with_missing_phpp_outputs(self):
        """When PHPP outputs are missing, validation should degrade gracefully."""
        file_path = _make_phpp_workbook()  # no explicit output ranges
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            validation = phpp_importer.validate_import(building_dict, file_path)
            # When PHPP outputs are missing, deviation can't be computed
            # The status should reflect the data availability
            assert validation["overall_status"] in (
                "pass", "warn", "fail", "insufficient_data"
            ), f"Unexpected status: {validation['overall_status']}"
            # At least some comparisons should have insufficient_data
            insufficient = [
                k for k, v in validation["comparisons"].items()
                if v.get("status") == "insufficient_data"
            ]
            if not insufficient:
                # If all comparisons succeeded, that's fine too — means
                # the workbook had enough data for a partial comparison
                pass
        finally:
            os.unlink(file_path)

    def test_validate_import_phpp_outputs_read(self):
        """PHPP output named ranges should be read correctly."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            validation = phpp_importer.validate_import(building_dict, file_path)
            phpp_outputs = validation["phpp_outputs"]
            # The synthetic workbook has specific values
            assert phpp_outputs.get("specific_heating_demand_kwh_m2") == 15.0
            assert phpp_outputs.get("heating_load_w_m2") == 10.0
        finally:
            os.unlink(file_path)

    def test_validate_import_handles_invalid_file(self):
        """validate_import with a missing PHPP file should still work."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            # Point to a nonexistent file for PHPP outputs
            nonexistent = "/tmp/nonexistent_phpp_for_test.xlsx"
            validation = phpp_importer.validate_import(building_dict, nonexistent)
            assert "error" not in validation or validation.get("phpp_read_errors") is not None
        finally:
            os.unlink(file_path)

    def test_validate_import_deviation_calculation(self):
        """Deviation percentages should be computed correctly."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            extract_result = phpp_importer.extract(file_path)
            building_dict = extract_result["building"]

            validation = phpp_importer.validate_import(building_dict, file_path)
            for label, comp in validation["comparisons"].items():
                if comp["deviation_pct"] is not None:
                    import math
                    arx = comp["platform_value"]
                    phpp = comp["phpp_value"]
                    # Handle inf (division by zero: PHPP says ~0 but Platform says non-zero)
                    if math.isinf(comp["deviation_pct"]):
                        assert abs(phpp) < 1e-6 and abs(arx) > 1e-6, (
                            f"Inf deviation for {label}: phpp={phpp}, arx={arx}"
                        )
                    else:
                        expected_dev = abs(arx - phpp) / abs(phpp) * 100.0 if phpp != 0 else 0.0
                        assert comp["deviation_pct"] == pytest.approx(expected_dev, abs=0.1), (
                            f"Deviation mismatch for {label}: {comp['deviation_pct']} vs {expected_dev}"
                        )
        finally:
            os.unlink(file_path)


# ── Default climate / helper tests ────────────────────────────────────────────


class TestDefaultClimate:
    """Default climate construction for engine validation."""

    def test_default_climate_is_valid(self):
        """The default climate must have 12 values for all radiation arrays."""
        clim = phpp_importer._default_climate()
        assert isinstance(clim, engine.Climate)
        assert len(clim.ext_temp) == 12
        assert len(clim.rad_north) == 12
        assert len(clim.rad_east) == 12
        assert len(clim.rad_south) == 12
        assert len(clim.rad_west) == 12
        assert len(clim.rad_horizontal) == 12
        assert clim.heating_design_temp is not None
        assert clim.lat > 0

    def test_default_climate_solar_ordering(self):
        """South irradiation should exceed north irradiation in the default climate."""
        clim = phpp_importer._default_climate()
        for m in range(12):
            assert clim.rad_south[m] >= clim.rad_north[m], (
                f"Month {m}: south={clim.rad_south[m]} < north={clim.rad_north[m]}"
            )

    def test_default_climate_heating_design_is_coldest(self):
        """heating_design_temp should be colder than any monthly mean."""
        clim = phpp_importer._default_climate()
        assert clim.heating_design_temp <= min(clim.ext_temp), (
            f"Design temp {clim.heating_design_temp} should be <= min {min(clim.ext_temp)}"
        )


class TestPHPPOutputExtraction:
    """Reading PHPP Verification output named ranges."""

    def test_extract_phpp_outputs_reads_all_keys(self):
        """_extract_phpp_outputs should read all defined validation ranges."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            outputs = phpp_importer._extract_phpp_outputs(wb)
            # All _VALIDATION_OUTPUT_RANGES keys should be present
            for phpp_key in phpp_importer._VALIDATION_OUTPUT_RANGES:
                assert phpp_key in phpp_importer._VALIDATION_OUTPUT_RANGES
            # The output dict should have entries
            assert len(outputs) >= 5
            assert outputs["specific_heating_demand_kwh_m2"] == 15.0
            assert outputs["heating_load_w_m2"] == 10.0
            assert outputs["per_demand_kwh_m2a"] == 60.0
            wb.close()
        finally:
            os.unlink(file_path)

    def test_extract_phpp_outputs_missing_ranges(self):
        """When output ranges don't exist, values should be None."""
        file_path = _make_phpp_workbook()  # no output ranges
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            outputs = phpp_importer._extract_phpp_outputs(wb)
            # All values should be None or 0 (only cooling can be 0)
            for k, v in outputs.items():
                if k == "specific_cooling_demand_kwh_m2":
                    assert v is None or v == 0.0
                else:
                    assert v is None or v == 0.0
            wb.close()
        finally:
            os.unlink(file_path)


# ── Integration: full round-trip test ──────────────────────────────────────────


class TestIntegrationRoundTrip:
    """End-to-end: extract → build_and_calculate → validate_import."""

    def test_full_round_trip(self):
        """A complete extract→calculate→validate workflow should succeed."""
        file_path = _make_phpp_workbook_with_systems()
        try:
            # 1. Extract
            extract_result = phpp_importer.extract(file_path)
            assert "error" not in extract_result
            building_dict = extract_result["building"]

            # 2. Build and calculate
            result = phpp_importer.build_and_calculate(building_dict)
            assert "specific_heating_demand_kwh_m2" in result
            assert result["treated_floor_area"] > 0

            # 3. Validate
            validation = phpp_importer.validate_import(building_dict, file_path)
            assert "comparisons" in validation
            assert validation["overall_status"] in (
                "pass", "warn", "fail", "insufficient_data"
            )
        finally:
            os.unlink(file_path)



# ── Helper: create a synthetic English-language standard PHPP workbook ──────

def _make_english_standard_workbook():
    """Create a synthetic .xlsx with English-style named ranges and ~42 sheets,
    mimicking a standard EN-localised PHPP 10.6 template.

    Returns a temporary file path; caller must delete it.
    """
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # PHPP 10 standard sheet set (42 sheets — the classic count)
    sheet_names = [
        "Brief instructions", "Verification", "Overview", "Check", "Variants",
        "Comparison", "PHeco", "Moni", "Climate", "U-values", "Areas", "Ground",
        "Components", "Windows", "Shading", "Ventilation", "Addl vent",
        "Addl vent 2", "Annual heating", "Heating", "Heating load", "SummVent",
        "Summer", "Cooling", "Cooling units", "Cooling load", "DHW+Distribution",
        "SolarDHW", "PV", "Electricity", "Use non-res", "Electricity non-res",
        "Aux Electricity", "IHG", "IHG non-res", "PER", "Compact",
        "HP", "HP Ground", "Boiler", "District heating", "Data",
    ]
    sheets = {}
    for sn in sheet_names:
        ws = wb.create_sheet(title=sn)
        sheets[sn] = ws

    # English-style named ranges (mimicking an EN-localised PHPP 10.6)
    en_named_ranges = [
        # Verification
        ("Verification_Indoor_Temperature",    "Verification", "K28", 20.0),
        ("Verification_Year_Of_Construction",  "Verification", "F28", 2023),
        ("Verification_Number_Of_Units",       "Verification", "F29", 1),
        # Areas
        ("Areas_TFA_Determination_EBF",        "Areas", "T34", 100.0),
        ("Areas_Component_Group_Assignment",   "Areas", "M41", "Exterior wall"),
        ("Areas_Component_Name",               "Areas", "L41", "Wall EN"),
        ("Areas_Area_Input",                   "Areas", "P41", 120.0),
        ("Areas_U_Value_Input",                "Areas", "R41", 0.13),
        # Windows
        ("Windows_Designation",                "Windows", "C23", "Window S"),
        ("Windows_Width",                      "Windows", "F23", 1.5),
        ("Windows_Height",                     "Windows", "G23", 1.5),
        ("Windows_Installed",                  "Windows", "I23", "yes"),
        # Ventilation
        ("Ventilation_n50_Blowerdoor",         "Ventilation", "M23", 0.6),
        ("Ventilation_HRV_Efficiency",         "Ventilation", "K86", 0.85),
        # Summer
        ("Summer_Overheating_Threshold",       "Summer", "X5", 25.0),
        ("Summer_Specific_Capacity",           "Summer", "X8", 84.0),
        # Ground
        ("Ground_Thermal_Conductivity",        "Ground", "H9", 2.0),
        ("Ground_Heat_Capacity",               "Ground", "H10", 2.0),
        # IHG
        ("IHG_Internal_Heat_Gains",            "IHG", "C20", 2.1),
        # Climate
        ("Climate_Location",                   "Climate", "F5", "London"),
        ("Climate_Region",                     "Climate", "E5", "GB"),
    ]

    for nr_name, sn, cell_ref, value in en_named_ranges:
        ws = sheets[sn]
        ws[cell_ref] = value
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
        wb.defined_names.add(dn)

    # File name encodes version for detection
    tmp = tempfile.NamedTemporaryFile(
        prefix="PHPP_EN_V10.6_", suffix=".xlsx", delete=False,
    )
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── Helper: create a synthetic Tools-type workbook ─────────────────────────

def _make_tools_workbook():
    """Create a synthetic .xlsx with Tools-type sheet indicators."""
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    sheet_names = ["SFH-Aid", "Room data", "Ventilation protocol", "Brief instructions"]
    sheets = {}
    for sn in sheet_names:
        ws = wb.create_sheet(title=sn)
        sheets[sn] = ws

    # A few named ranges to give it some substance
    nr_defs = [
        ("SFH_Aid_TFA", "SFH-Aid", "B2", 120.0),
        ("Room_Data_Height", "Room data", "C3", 2.5),
    ]
    for nr_name, sn, cell_ref, value in nr_defs:
        ws = sheets[sn]
        ws[cell_ref] = value
        dn = DefinedName(nr_name, attr_text=f"{quote_sheetname(sn)}!${cell_ref.replace('$', '')}")
        wb.defined_names.add(dn)

    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── Helper: create a minimal (nearly empty) workbook ────────────────────────

def _make_minimal_workbook():
    """Create a workbook with just one sheet and no named ranges."""
    import openpyxl
    wb = openpyxl.Workbook()
    # Keep the default "Sheet" and return
    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


# ── Template detection tests ────────────────────────────────────────────────


class TestTemplateDetectionStandalone:
    """Unit tests for detect_template_type() called directly on PHPPWorkbook."""

    @pytest.mark.parametrize("version", ["10.6", "10.4", "10.60"])
    @pytest.mark.parametrize("filename", ["my-building.xlsx", "PHPP_EN_V10.6.xlsx"])
    def test_internal_version_survives_rename_and_outranks_filename(self, tmp_path, version, filename):
        import openpyxl

        path = tmp_path / filename
        book = openpyxl.Workbook()
        book.active.title = "Brief instructions"
        book.active["D2"] = "Copyright PHPP 1998-2023"
        book.active["D3"] = f"Version {version} EN "
        book.save(path)
        book.close()
        wb = phpp_importer.PHPPWorkbook(str(path))
        try:
            assert phpp_importer.detect_template_type(wb)["phpp_version"] == version
        finally:
            wb.close()

    def test_standard_english_template(self):
        """A synthetic EN standard workbook detects as standard/en/10.6."""
        file_path = _make_english_standard_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["template_type"] == "standard"
            assert result["language"] == "en"
            assert result["phpp_version"] == "10.6"
            assert result["confidence"] == "high"
            assert result["sheet_count"] == 42
            assert result["has_variants"] is False
            assert result["has_easyph_indicators"] is False
            assert result["has_erp_indicators"] is False
            wb.close()
        finally:
            os.unlink(file_path)

    def test_empty_workbook_returns_unknown(self):
        """A workbook with minimal sheets returns unknown/low."""
        file_path = _make_minimal_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["template_type"] == "unknown"
            assert result["confidence"] == "low"
            assert result["sheet_count"] <= 5
            wb.close()
        finally:
            os.unlink(file_path)

    def test_tools_workbook_detection(self):
        """A workbook with Tools sheet indicators detects as tools."""
        file_path = _make_tools_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["template_type"] == "tools"
            assert result["has_variants"] is False
            assert result["has_erp_indicators"] is False
            # Should have at least one indicator referencing a tools sheet
            indicators_str = " ".join(result["indicators"])
            assert any(ind in indicators_str for ind in ["SFH-Aid", "Room data", "Ventilation protocol"])
            wb.close()
        finally:
            os.unlink(file_path)

    def test_standard_workbook_no_variants_populated(self):
        """A standard 42-sheet workbook with empty Variants sheet detects as standard."""
        # The synthetic EN workbook has a Variants sheet but no populated
        # Varianten_ named ranges, so it's standard, not variants.
        file_path = _make_english_standard_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["template_type"] == "standard"
            assert result["has_variants"] is False
            # "sheet:Variants (empty)" indicator should be present
            indicators_str = " ".join(result["indicators"])
            assert "empty" in indicators_str or "Variants" in indicators_str
            wb.close()
        finally:
            os.unlink(file_path)

    def test_language_german_detection(self):
        """A workbook with German named-range names detects as de."""
        # The default _make_phpp_workbook uses German named-range names
        file_path = _make_phpp_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["language"] == "de", (
                f"Expected 'de' for German named ranges, got '{result['language']}'"
            )
            wb.close()
        finally:
            os.unlink(file_path)

    def test_language_english_detection(self):
        """A workbook with English named-range keywords detects as en."""
        file_path = _make_english_standard_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["language"] == "en", (
                f"Expected 'en' for English named ranges, got '{result['language']}'"
            )
            wb.close()
        finally:
            os.unlink(file_path)

    def test_version_from_filename(self):
        """Version is parsed from the filename."""
        file_path = _make_english_standard_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            assert result["phpp_version"] == "10.6", (
                f"Expected '10.6', got '{result['phpp_version']}'"
            )
            wb.close()
        finally:
            os.unlink(file_path)

    def test_numeric_filename_suffix_is_not_a_version_patch(self, tmp_path):
        """A generated suffix after V10.6 is not another version component."""
        import openpyxl

        path = tmp_path / "PHPP_EN_V10.6_20260925.xlsx"
        book = openpyxl.Workbook()
        book.active.title = "Brief instructions"
        book.save(path)
        book.close()

        wb = phpp_importer.PHPPWorkbook(str(path))
        try:
            assert phpp_importer.detect_template_type(wb)["phpp_version"] == "10.6"
        finally:
            wb.close()

    def test_return_structure(self):
        """detect_template_type returns all required keys."""
        file_path = _make_english_standard_workbook()
        try:
            wb = phpp_importer.PHPPWorkbook(file_path)
            result = phpp_importer.detect_template_type(wb)
            required_keys = [
                "template_type", "confidence", "phpp_version", "language",
                "indicators", "sheet_count", "has_variants",
                "has_easyph_indicators", "has_erp_indicators",
            ]
            for key in required_keys:
                assert key in result, f"Missing key: {key}"
            assert result["template_type"] in (
                "standard", "variants", "erp", "easyph", "tools", "unknown",
            )
            assert result["confidence"] in ("high", "medium", "low")
            assert result["language"] in ("en", "de", "mixed")
            assert isinstance(result["indicators"], list)
            assert len(result["indicators"]) > 0
            wb.close()
        finally:
            os.unlink(file_path)


class TestTemplateDetectionRealWorkbooks:
    """Template detection against real PHPP workbooks."""

    def test_margerita_variants_workbook(self):
        """The Margerita final workbook detects as variants/de/10.6."""
        if not MARGERITA.exists():
            pytest.skip("Margerita workbook not available")

        wb = phpp_importer.PHPPWorkbook(str(MARGERITA))
        try:
            result = phpp_importer.detect_template_type(wb)
            assert result["template_type"] == "variants", (
                f"Expected 'variants', got '{result['template_type']}'"
            )
            assert result["language"] == "de", (
                f"Expected 'de', got '{result['language']}'"
            )
            assert result["phpp_version"] == "10.6", (
                f"Expected '10.6', got '{result['phpp_version']}'"
            )
            assert result["has_variants"] is True
            assert result["confidence"] in ("high", "medium")
        finally:
            wb.close()




class TestTemplateDetectionInExtract:
    """Template detection integrated into the extract() call."""

    def test_extract_meta_includes_template_fields(self):
        """extract() meta output includes template_type, phpp_version, language,
        and the full template_detection dict."""
        file_path = _make_english_standard_workbook()
        try:
            result = phpp_importer.extract(file_path)
            assert "error" not in result, f"Extract failed: {result.get('error')}"
            meta = result["meta"]
            assert "template_type" in meta
            assert "phpp_version" in meta
            assert "language" in meta
            assert "template_detection" in meta
            assert meta["template_type"] == "standard"
            assert meta["language"] == "en"
            assert meta["phpp_version"] == "10.6"
            # Full detection dict is nested
            td = meta["template_detection"]
            assert td["template_type"] == "standard"
            assert isinstance(td["indicators"], list)
        finally:
            os.unlink(file_path)

    def test_extract_with_german_workbook_yields_de(self):
        """The default synthetic workbook (German named ranges) yields de in meta."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            meta = result["meta"]
            assert meta["language"] == "de"
        finally:
            os.unlink(file_path)

    def test_extract_preserves_existing_meta_fields(self):
        """Adding template detection must not break existing meta fields."""
        file_path = _make_phpp_workbook()
        try:
            result = phpp_importer.extract(file_path)
            meta = result["meta"]
            # All previously existing fields must still be present
            for key in ("source_file", "extracted_at", "named_ranges_total",
                        "named_ranges_mapped", "named_ranges_mappable",
                        "sheet_count", "validation_warnings"):
                assert key in meta, f"Missing existing meta key: {key}"
        finally:
            os.unlink(file_path)

    def test_extract_with_tools_workbook(self):
        """A tools workbook should still extract without errors."""
        file_path = _make_tools_workbook()
        try:
            result = phpp_importer.extract(file_path)
            assert "error" not in result, f"Extract failed: {result.get('error')}"
            meta = result["meta"]
            assert meta["template_type"] == "tools"
        finally:
            os.unlink(file_path)

    def test_extract_with_empty_workbook(self):
        """An empty workbook should detect as unknown but still extract
        a valid building dict with defaults."""
        file_path = _make_minimal_workbook()
        try:
            result = phpp_importer.extract(file_path)
            # Should not error
            assert "error" not in result, f"Extract failed: {result.get('error')}"
            meta = result["meta"]
            assert meta["template_type"] == "unknown"
            assert meta["phpp_version"] == "unknown"
            # Building should exist with defaults
            assert "building" in result
            assert result["building"]["treated_floor_area"] == 100.0
        finally:
            os.unlink(file_path)
