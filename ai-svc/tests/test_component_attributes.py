"""The catalogue's own numbers attached to component options (test 5, 2026-08-21)."""
from __future__ import annotations

from app import component_select as cs


def test_catalogue_attributes_parse_glazing_and_frame_blocks_from_headers():
    cells = {
        "IH11": "ID", "II11": "Description", "IJ11": "g-value", "IK11": "Ug-value",
        "IH119": "0412gl03", "II119": "Guardian - ClimaGuard nrG", "IJ119": 0.62, "IK119": 0.6,
        "IO11": "ID", "IP11": "Description", "IR11": "Ψg (average)",
        "IT11": "Width", "IU11": "Uf", "IV11": "Width", "IW11": "Uf",
        "IO64": "52ud", "IP64": "PH-RAHMEN: gute therm. Qualität",
        "IR64": 0.04, "IT64": 140, "IU64": 0.72, "IV64": 140, "IW64": 0.68,
        "IO65": "99ud", "IP65": "empty row",          # no numbers → no attrs
    }
    blocks = cs.catalogue_blocks_from_cells(cells)
    assert len(blocks) == 2 and "0412gl03" in blocks[0] and "52ud" in blocks[1]
    by_code = cs.catalogue_attributes_from_cells(cells)
    assert by_code["0412gl03"] == {"g": 0.62, "ug": 0.6}
    frame = by_code["52ud"]
    assert frame["uf"] == 0.72 and frame["uf_sides"] == 2 and frame["uf_max"] == 0.72
    assert frame["psi_g"] == 0.04 and frame["width_mm"] == 140.0
    assert "99ud" not in by_code


def test_code_of_reads_the_dropdown_prefix_only():
    assert cs._code_of("0412gl03-Guardian - ClimaGuard nrG (4:/12/4/12/:4 Kr 90%)") == "0412gl03"
    assert cs._code_of("52ud-PH-RAHMEN: gute therm. Qualität") == "52ud"
    assert cs._code_of("no code here") == ""
    assert cs._code_of(None) == ""


def test_a_code_shared_by_two_blocks_resolves_per_family():
    """"01ud" is both a glazing and a frame in the reference workbook; the
    glazing list must read Ug from the glazing block, never Uf from frames."""
    cells = {"IH11": "ID", "IJ11": "g-value", "IK11": "Ug-value", "IH12": "01ud", "IJ12": 0.5, "IK12": 0.7,
             "IO11": "ID", "IU11": "Uf", "IO12": "01ud", "IU12": 1.59}
    blocks = cs.catalogue_blocks_from_cells(cells)
    assert blocks[0]["01ud"] == {"g": 0.5, "ug": 0.7} and blocks[1]["01ud"] == {"uf": 1.59}
    assert cs.wanted_attribute("PHPP_Komponenten_Liste_Verglasung") == "ug"
    assert cs.wanted_attribute("PHPP_Komponenten_Liste_Fensterrahmen") == "uf"
    assert cs.wanted_attribute("PHPP_Komponenten_Liste_Waermerueckgewinnungsgeraet") == "hr_efficiency"
    assert cs.wanted_attribute("PHPP_Komponenten_Liste_Klima") is None


def test_ventilation_block_yields_heat_recovery_and_electric_power():
    cells = {"LQ11": "ID", "LR11": "Description", "LS11": "Heat recovery efficiency",
             "LW11": "Specific electric power",
             "LQ40": "1234vu01", "LR40": "Some MVHR", "LS40": 0.86, "LW40": 0.31,
             "LQ13": "01ud", "LR13": None}
    blocks = cs.catalogue_blocks_from_cells(cells)
    assert blocks and blocks[0]["1234vu01"] == {"hr_efficiency": 0.86, "electric_w_per_m3h": 0.31}
    assert "01ud" not in blocks[0], "a placeholder row carries no numbers and must not appear"
    assert cs.wanted_attribute("PHPP_Komponenten_Liste_Waermerueckgewinnungsgeraet") == "hr_efficiency"
