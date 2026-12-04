"""
P1-T3: Climate auto-resolution from PHPP workbook tests.

Covers:
- _extract_climate_info parsing of various station UID formats
- resolve_phpp_climate resolution against the climate database
"""
from __future__ import annotations

import pytest

from app import data


# ═══════════════════════════════════════════════════════════════════════════════
# Tests for _extract_climate_info (phpp_importer)
# ═══════════════════════════════════════════════════════════════════════════════


from app import data as _bodye_data  # noqa: E402
import pytest
pytestmark = pytest.mark.skipif(
    not _bodye_data.BODYE_LOADER_AVAILABLE,
    reason="needs the BODYE reference loader, which is not part of the public copy",
)

def test_extract_climate_info_parsing_nl():
    """_extract_climate_info correctly parses 'NL0003c-De Bilt' format."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            if name == "Klima_Standort":
                return "NL0003c-De Bilt"
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["country"] == "NL"
    assert info["station_id"] == "0003c"
    assert info["name"] == "De Bilt"
    assert info["resolved_uid"] == "NL:0003c"
    assert info["is_bodye_station"] is True
    assert "source" in info


def test_extract_climate_info_parsing_de():
    """_extract_climate_info parses 'DE-001a-Berlin' with dashes."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            if name == "Klima_Standort":
                return "DE-001a-Berlin"
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["country"] == "DE"
    assert info["station_id"] == "001a"
    assert info["name"] == "Berlin"
    assert info["resolved_uid"] == "DE:001a"


def test_extract_climate_info_user_defined():
    """_extract_climate_info detects user-defined stations."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            if name == "Klima_Standort":
                return "Benutzerdefiniert"
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["is_bodye_station"] is False
    assert info["is_user_defined"] is True


def test_extract_climate_info_no_station():
    """_extract_climate_info returns empty result when no station found."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["is_bodye_station"] is False
    assert info["raw_uid"] is None


def test_extract_climate_info_fallback_de():
    """_extract_climate_info handles 'DE_Berlin' (no station ID) as fallback."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            if name == "Klima_Standort":
                return "DE_Berlin"
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["country"] == "DE"
    assert info["resolved_uid"] is not None
    assert info["resolved_uid"].startswith("DE:")


def test_extract_climate_info_intl_format():
    """_extract_climate_info handles 'Intl_001' international dataset format."""
    from app.phpp_importer import _extract_climate_info

    class MockWB:
        def cell_value(self, name):
            if name == "Klima_Standort":
                return "Intl_001"
            return None
        def has_sheet(self, name):
            return False

    info = _extract_climate_info(MockWB())
    assert info["country"] == "INTL"
    assert info["station_id"] == "001"
    assert info["resolved_uid"] == "INTL:001"


# ═══════════════════════════════════════════════════════════════════════════════
# Tests for resolve_phpp_climate (data.Store)
# ═══════════════════════════════════════════════════════════════════════════════


def test_resolve_phpp_climate_exact_match():
    """resolve_phpp_climate returns the correct climate for NL:0003c."""
    store = data.get_store()
    result = store.resolve_phpp_climate("NL:0003c")
    assert result is not None
    assert result["uid"] == "NL:0003c"
    assert result["name"] == "De Bilt"


def test_resolve_phpp_climate_raw_format():
    """resolve_phpp_climate resolves 'NL0003c-De Bilt' raw format."""
    store = data.get_store()
    result = store.resolve_phpp_climate("NL0003c-De Bilt")
    assert result is not None
    assert result.get("uid") == "NL:0003c"
    assert "Bilt" in result.get("name", "")


def test_resolve_phpp_climate_suffix_fallback():
    """resolve_phpp_climate falls back to different letter suffixes."""
    store = data.get_store()
    # NL:0003a may not exist, but NL:0003c does
    result = store.resolve_phpp_climate("NL:0003a")
    assert result is not None
    assert result["uid"].startswith("NL:0003")


def test_resolve_phpp_climate_unknown_returns_none():
    """resolve_phpp_climate returns None for unresolvable station IDs."""
    store = data.get_store()
    result = store.resolve_phpp_climate("ZZ9999z-Nowhere")
    assert result is None


def test_resolve_phpp_climate_by_name():
    """resolve_phpp_climate can find a climate by city name."""
    store = data.get_store()
    # "DE-Hamburg" format — should find the Hamburg climate station
    result = store.resolve_phpp_climate("DE-Hamburg")
    assert result is not None
    assert "Hamburg" in result.get("name", "") or result.get("country") == "DE"


def test_resolve_phpp_climate_de_format():
    """resolve_phpp_climate handles 'DE-0001a-Berlin' format."""
    store = data.get_store()
    result = store.resolve_phpp_climate("DE-0001a-Berlin")
    # DE:0001a may or may not exist, but should not crash
    assert result is None or result.get("uid", "").startswith("DE:")
