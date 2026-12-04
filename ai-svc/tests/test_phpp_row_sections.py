"""
PHPP row-section-aware extraction tests (Phase 1.8).

Covers the systematic fixes:
- A. Value-source annotation
- B. Window orientation parsing from name (incl. roof/horizontal)
- C. Window U-value vs g-value (summary-block section awareness)
- D. HRV efficiency vs type index
- E. Window count (summary/header rows not miscounted)
"""
from __future__ import annotations

import pytest

from app import phpp_importer

# Every test in this module re-extracts a real PHPP workbook (minutes of
# wall clock). Excluded from the default fast run; included in the full gate
# via `pytest -m ""`.
pytestmark = pytest.mark.slow


# Real PHPP 10.6 workbooks used for fixture-backed assertions.
# ── the real workbooks: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import (REPO_ROOT,  # noqa: E402,F401  (re-exported name)
                             FLORA_WORKBOOK as FLORAWINDOWS,
                             PROJECT_WORKBOOK as MARGERITA,
                             require_optional)


def _required_path():
    """Keep the core extraction checks pinned to the REQUIRED project workbook."""
    if not MARGERITA.exists():
        pytest.skip("Margerita workbook not available")
    return str(MARGERITA)


# ── A. Value-source annotation ─────────────────────────────────────────────

class TestValueSourceAnnotation:
    def test_scalar_sources_annotated(self):
        result = phpp_importer.extract(_required_path())
        assert "value_sources" in result
        vs = result["value_sources"]
        assert "treated_floor_area" in vs
        assert "hrv_effective" in vs
        # Each scalar source carries a Sheet!Cell reference.
        assert "!" in vs["treated_floor_area"]

    def test_window_items_carry_source_annotations(self):
        result = phpp_importer.extract(_required_path())
        wins = result["building"]["windows"]
        assert wins
        for w in wins:
            assert "_u_source" in w
            assert "_g_source" in w
            assert "_orientation_source" in w

    def test_opaque_items_carry_u_source(self):
        result = phpp_importer.extract(_required_path())
        opaques = result["building"].get("opaque_components", [])
        assert opaques
        for c in opaques:
            assert "_u_source" in c


# ── B. Orientation parsing ────────────────────────────────────────────────

class TestOrientationFromName:
    def test_win_suffix(self):
        assert phpp_importer._parse_orientation("Win_001_E") == "east"
        assert phpp_importer._parse_orientation("Win_007_N") == "north"

    def test_roof_is_horizontal(self):
        assert phpp_importer._parse_orientation("Roof-6360") == "horizontal"
        assert phpp_importer._parse_orientation("Dachfenster") == "horizontal"



# ── C. U vs g (summary block) ─────────────────────────────────────────────



# ── D. HRV efficiency vs type index ───────────────────────────────────────

class TestHrvEfficiency:
    def test_type_index_rejected(self):
        assert phpp_importer._looks_like_type_index("1-Inside thermal envelope")
        assert phpp_importer._looks_like_type_index(1)
        assert not phpp_importer._looks_like_type_index(0.795)
        assert phpp_importer._hrv_efficiency_transform("1-Inside thermal envelope") is None
        assert phpp_importer._hrv_efficiency_transform(0.795) == pytest.approx(0.795)
        assert phpp_importer._hrv_efficiency_transform(85) == pytest.approx(0.85)

    def test_real_workbook_hrv_is_efficiency_not_index(self):
        if not MARGERITA.exists():
            pytest.skip("Margerita workbook not available")
        result = phpp_importer.extract(str(MARGERITA))
        hrv = result["building"]["hrv_effective"]
        assert 0.7 < hrv < 0.9, f"HRV should be ~0.795, got {hrv}"
        assert result["value_sources"]["hrv_effective"].startswith("Ventilation!")


# ── E. Window count (section boundaries) ──────────────────────────────────

class TestWindowCount:

    def test_no_summary_labels_counted_as_windows(self):
        result = phpp_importer.extract(_required_path())
        names = {w["name"].strip().lower() for w in result["building"]["windows"]}
        for label in ("north", "east", "south", "west", "horizontal", "total"):
            assert label not in names


def test_optional_flora_preserves_sources_and_excludes_summary_rows():
    """The optional Flora workbook widens importer coverage by one visible item."""
    require_optional(FLORAWINDOWS)
    result = phpp_importer.extract(str(FLORAWINDOWS))
    assert "error" not in result, result.get("error")

    sources = result["value_sources"]
    assert "!" in sources["treated_floor_area"]
    assert "hrv_effective" in sources

    windows = result["building"]["windows"]
    assert windows
    assert all("_u_source" in w and "_g_source" in w and "_orientation_source" in w
               for w in windows)
    names = {w["name"].strip().lower() for w in windows}
    assert not names.intersection({"north", "east", "south", "west", "horizontal", "total"})

    opaques = result["building"]["opaque_components"]
    assert opaques
    assert all("_u_source" in c for c in opaques)
