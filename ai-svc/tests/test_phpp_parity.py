"""Synthetic tests for the PHPP parity comparator (``app/phpp_parity``).

No LibreOffice, no workbook, no ``engine.calculate()`` — every case feeds hand-built
dicts to ``compare()``.  Asserts the tiered-fidelity framing: tier-0 identity, tier-2
±15 % band, tier-3 structural divergence, graceful skips, and the mandatory two-provenance
disclaimer (docs/phpp-graph.md).
"""
import pytest

from app import phpp_parity


def _cmp(result, kpi):
    """Return the single comparison entry for ``kpi`` from a ``compare()`` result."""
    return next(c for c in result["comparisons"] if c["kpi"] == kpi)


# ── relative error + tier verdicts ──────────────────────────────────────────────

def test_relative_error_synthetic():
    result = phpp_parity.compare(
        {"specific_heating_demand_kwh_m2": 80.0},
        {"specific_heating_demand_kwh_m2": 84.0},
    )
    c = _cmp(result, "specific_heating_demand_kwh_m2")
    assert c["error_pct"] == pytest.approx(5.0)
    assert c["tier"] == 2
    assert c["verdict"] == "within-band"  # 5.0 % is inside ±15 %
    assert result["n_comparable"] == 1


def test_tier2_outside_band():
    result = phpp_parity.compare(
        {"specific_cooling_demand_kwh_m2": 10.0},
        {"specific_cooling_demand_kwh_m2": 12.0},  # +20 %
    )
    c = _cmp(result, "specific_cooling_demand_kwh_m2")
    assert c["error_pct"] == pytest.approx(20.0)
    assert c["verdict"] == "outside-band"


def test_tier0_identity_n50():
    result = phpp_parity.compare({"n50": 0.6}, {}, building_n50=0.6)
    c = _cmp(result, "n50")
    assert c["error_pct"] == pytest.approx(0.0)
    assert c["tier"] == 0
    assert c["verdict"] == "identity"


def test_tier0_treated_floor_area_from_engine():
    result = phpp_parity.compare(
        {"treated_floor_area": 120.0},
        {"treated_floor_area": 120.0},
    )
    c = _cmp(result, "treated_floor_area")
    assert c["error_pct"] == pytest.approx(0.0)
    assert c["verdict"] == "identity"


def test_per_demand_nested_lookup_resolves():
    result = phpp_parity.compare(
        {"per_demand_kwh_m2a": 60.0},
        {"primary_energy": {"per_demand_kwh_m2a": 63.0}},
    )
    c = _cmp(result, "per_demand_kwh_m2a")
    assert c["engine_value"] == pytest.approx(63.0)
    assert c["error_pct"] == pytest.approx(5.0)
    assert c["tier"] == 3
    assert c["verdict"] == "structural-divergence-expected"


def test_tier3_no_hard_band_even_when_far_apart():
    result = phpp_parity.compare(
        {"overheating_frequency_pct": 3.0},
        {"overheating_frequency_pct": 30.0},
    )
    c = _cmp(result, "overheating_frequency_pct")
    assert c["verdict"] == "structural-divergence-expected"  # reported, not flagged


# ── graceful skips ──────────────────────────────────────────────────────────────

def test_missing_engine_key_is_skipped_without_keyerror():
    result = phpp_parity.compare(
        {"per_primary_kwh_m2a": 55.0},
        {},  # engine_kpi has no primary_energy at all
    )
    c = _cmp(result, "per_primary_kwh_m2a")
    assert c["error_pct"] is None
    assert c["verdict"] == "skip"
    assert result["n_comparable"] == 0


def test_unknown_exact_outputs_key_ignored():
    # An extra key the comparator does not model must not raise or appear in comparisons.
    result = phpp_parity.compare({"not_a_kpi": 123.0}, {})
    assert all(c["kpi"] != "not_a_kpi" for c in result["comparisons"])
    assert result["n_comparable"] == 0


def test_zero_workbook_reference_is_skipped():
    result = phpp_parity.compare(
        {"heating_load_w_m2": 0.0},
        {"heating_load_w_m2": 12.0},
    )
    c = _cmp(result, "heating_load_w_m2")
    assert c["error_pct"] is None
    assert c["verdict"] == "skip"
    assert result["n_comparable"] == 0


def test_missing_building_n50_skips_n50():
    result = phpp_parity.compare({"n50": 0.6}, {}, building_n50=None)
    c = _cmp(result, "n50")
    assert c["verdict"] == "skip"
    assert c["error_pct"] is None


# ── top-level shape + disclaimer ────────────────────────────────────────────────

def test_n_comparable_counts_only_actual_comparisons():
    result = phpp_parity.compare(
        {
            "specific_heating_demand_kwh_m2": 80.0,
            "n50": 0.6,
            "per_primary_kwh_m2a": 55.0,  # engine value missing → skip
        },
        {"specific_heating_demand_kwh_m2": 84.0},
        building_n50=0.6,
    )
    assert result["n_comparable"] == 2  # heating + n50; per_primary skipped


def test_overall_status_and_note_present_with_disclaimer():
    result = phpp_parity.compare({}, {})
    assert result["overall_status"] == "tiered-band"
    assert isinstance(result["note"], str)
    assert "not a certification" in result["note"].lower()
    assert "≤0.1%" in result["note"]
    assert result["n_comparable"] == 0
