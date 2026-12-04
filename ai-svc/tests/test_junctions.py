"""
Tests for the module-junction thermal bridge library (E19).

Covers:
- Engine χ term:  H_T includes Σχ·n, backward compat (no χ → same results),
  multiple point bridges sum correctly, χ contribution is exact.
- Catalog integrity:  all 6 junction types present, every entry has a source,
  filtering by construction type works, linear vs point classification,
  certified flag detection.
"""
import math
import pytest

from app import engine as E
from app.junction_catalog import (
    JunctionEntry, load_catalog, filter_by_type, filter_by_construction,
    filter_certified, get_all_types, catalog_summary, JUNCTION_TYPES,
)

# ═══════════════════════════════════════════════════════════════════════════════
# Engine χ term tests
# ═══════════════════════════════════════════════════════════════════════════════

# reuse the synthetic climate and base building from test_engine
SYN = E.Climate(
    id="SYN", name="Synthetic", country="XX",
    ext_temp=[0, 1, 4, 8, 13, 17, 19, 18, 14, 9, 4, 1],
    rad_north=[10, 15, 25, 35, 45, 50, 48, 40, 30, 20, 12, 8],
    rad_east=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_south=[35, 55, 80, 95, 105, 110, 108, 100, 85, 60, 40, 30],
    rad_west=[15, 25, 45, 70, 95, 105, 100, 85, 60, 35, 18, 12],
    rad_horizontal=[20, 35, 65, 100, 135, 150, 145, 120, 85, 50, 25, 15],
    heating_design_temp=-10.0,
)


def base_building(**kw):
    b = E.Building(
        treated_floor_area=100, n50=0.6, net_volume=250, hrv_effective=0.8,
        opaque_components=[
            E.OpaqueComponent("Walls", 150, 0.13),
            E.OpaqueComponent("Roof", 100, 0.11),
            E.OpaqueComponent("Floor", 100, 0.14, boundary="ground"),
        ],
        windows=[E.Window("S", 20, 0.85, 0.5, 0.3, "south", 0.9)],
        thermal_bridges=[E.ThermalBridge("J", 0.01, 60)],
    )
    for k, v in kw.items():
        setattr(b, k, v)
    return b


# -- PointThermalBridge dataclass sanity ----------------------------------------

def test_point_bridge_defaults():
    """Default count=1, description empty."""
    p = E.PointThermalBridge(chi=0.03)
    assert p.chi == 0.03
    assert p.count == 1
    assert p.description == ""


# -- H_T includes Σχ·n ----------------------------------------------------------

def test_h_t_includes_point_bridges():
    """H_T = Σ A·U·f + Σ A_w·U_w + Σ ψ·L + Σ χ·n"""
    b = base_building()
    # baseline H_T (no point bridges)
    ht_base = E.h_t(b)

    # add 4 lifting lugs at χ=0.03 W/K each
    b.point_thermal_bridges = [
        E.PointThermalBridge(chi=0.03, count=4, description="4 steel lifting lugs")
    ]
    ht_with = E.h_t(b)
    expected = ht_base + 0.03 * 4  # +0.12 W/K
    assert ht_with == pytest.approx(expected, abs=1e-9)


def test_multiple_point_bridges_sum():
    """Multiple distinct point bridge entries sum correctly."""
    b = base_building()
    ht_base = E.h_t(b)
    b.point_thermal_bridges = [
        E.PointThermalBridge(chi=0.03, count=4, description="lifting lugs"),
        E.PointThermalBridge(chi=0.01, count=2, description="MVHR ducts"),
        E.PointThermalBridge(chi=0.004, count=20, description="wall ties"),
    ]
    ht_with = E.h_t(b)
    expected_addition = 0.03 * 4 + 0.01 * 2 + 0.004 * 20  # = 0.12 + 0.02 + 0.08 = 0.22 W/K
    expected = ht_base + expected_addition
    assert ht_with == pytest.approx(expected, abs=1e-9)


# -- Backward compatibility -----------------------------------------------------

def test_no_point_bridges_gives_same_results():
    """Empty point_thermal_bridges (default) → identical results to before χ feature."""
    b = base_building()
    assert b.point_thermal_bridges == []  # default
    r = E.calculate(b, SYN)
    # golden vectors should be unchanged
    assert r["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)
    assert r["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    assert r["specific_cooling_demand_kwh_m2"] == pytest.approx(13.27, abs=0.05)


def test_chi_increases_heating_demand():
    """Adding point bridges increases transmission losses → higher heating demand."""
    b = base_building()
    r_no_chi = E.calculate(b, SYN)

    b.point_thermal_bridges = [
        E.PointThermalBridge(chi=0.05, count=8, description="8 heavy steel lugs")
    ]
    r_with_chi = E.calculate(b, SYN)

    # 8 × 0.05 = 0.40 W/K added to H_T → higher heating demand
    assert r_with_chi["specific_heating_demand_kwh_m2"] > r_no_chi["specific_heating_demand_kwh_m2"]
    assert r_with_chi["h_t_w_per_k"] == pytest.approx(r_no_chi["h_t_w_per_k"] + 0.40, abs=0.01)


def test_chi_effect_on_cooling():
    """Point bridges increase H_T → also increases cooling demand (worse envelope)."""
    WARM = E.Climate(
        id="WARM", name="Warm", country="XX",
        ext_temp=[24, 25, 27, 29, 31, 33, 34, 34, 32, 29, 26, 24],
        rad_north=[40] * 12, rad_east=[70] * 12, rad_south=[90] * 12,
        rad_west=[70] * 12, rad_horizontal=[130] * 12, heating_design_temp=18.0,
    )
    b = base_building()
    r_no_chi = E.calculate(b, WARM)

    b.point_thermal_bridges = [
        E.PointThermalBridge(chi=0.03, count=4)
    ]
    r_with_chi = E.calculate(b, WARM)

    # In a warm climate, the extra H_T from χ increases cooling demand
    # (more conductive ingress when T_ext > T_cooling_setpoint)
    assert r_with_chi["specific_cooling_demand_kwh_m2"] >= r_no_chi["specific_cooling_demand_kwh_m2"]


def test_point_bridge_closed_form_h_t():
    """H_T with point bridges matches closed-form algebraic sum exactly."""
    b = base_building()
    b.point_thermal_bridges = [
        E.PointThermalBridge(chi=0.03, count=4),
        E.PointThermalBridge(chi=0.01, count=2),
    ]
    gf = E.ground_reduction_factor(b, b.opaque_components[2])
    expected = (150 * 0.13 + 100 * 0.11 + 100 * 0.14 * gf
                + 20 * 0.85 + 0.01 * 60
                + 0.03 * 4 + 0.01 * 2)
    assert E.h_t(b) == pytest.approx(expected, abs=1e-6)


# ═══════════════════════════════════════════════════════════════════════════════
# Junction catalog tests
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def catalog():
    return load_catalog()


def test_catalog_loads(catalog):
    """Catalog loads with exactly 28 entries."""
    assert len(catalog) == 28
    assert all(isinstance(e, JunctionEntry) for e in catalog)


def test_all_six_types_present(catalog):
    """All 6 parametric junction types present in the catalog."""
    types = get_all_types(catalog)
    for t in JUNCTION_TYPES:
        assert t in types, f"Missing junction type: {t}"


def test_every_entry_has_source(catalog):
    """Every catalog entry has a non-empty source string."""
    for e in catalog:
        assert e.source, f"Entry '{e.junction_id}' has no source"


def test_certified_entries_present(catalog):
    """At least some entries are backed by certified BODYE products."""
    certified = filter_certified(catalog)
    assert len(certified) >= 4, f"Expected ≥4 certified entries, got {len(certified)}"
    for c in certified:
        assert c.is_certified()


def test_indicative_entries_flagged(catalog):
    """Indicative entries are correctly flagged as non-certified."""
    indicative = [e for e in catalog if e.is_indicative()]
    assert len(indicative) >= 10  # most are indicative defaults
    for e in indicative:
        assert "indicative" in e.source.lower()


def test_linear_vs_point_classification(catalog):
    """Linear entries have psi (not chi); point entries have chi (not psi)."""
    for e in catalog:
        if e.is_linear():
            assert e.psi is not None, f"Linear entry '{e.junction_id}' has no psi"
            assert e.chi is None, f"Linear entry '{e.junction_id}' has chi (should be psi only)"
        elif e.is_point():
            assert e.chi is not None, f"Point entry '{e.junction_id}' has no chi"
            assert e.psi is None, f"Point entry '{e.junction_id}' has psi (should be chi only)"


def test_point_bridge_entries_positive_chi(catalog):
    """All point χ entries have positive chi values."""
    for e in catalog:
        if e.is_point():
            assert e.chi > 0, f"Point entry '{e.junction_id}' has non-positive chi={e.chi}"


def test_linear_bridge_entries_positive_psi(catalog):
    """All linear ψ entries have positive psi values."""
    for e in catalog:
        if e.is_linear():
            assert e.psi > 0, f"Linear entry '{e.junction_id}' has non-positive psi={e.psi}"


def test_filter_by_type(catalog):
    """filter_by_type returns only entries of the requested type."""
    for jtype in JUNCTION_TYPES:
        filtered = filter_by_type(catalog, jtype)
        assert all(e.type == jtype for e in filtered)
        assert len(filtered) >= 1, f"No entries for type {jtype}"


def test_filter_by_construction(catalog):
    """filter_by_construction returns entries applicable to the given construction."""
    for ct in ("timber_frame", "light_steel", "steel_frame", "concrete"):
        filtered = filter_by_construction(catalog, ct)
        assert len(filtered) >= 1, f"No entries for construction {ct}"
        for e in filtered:
            assert ct in e.applies_to_construction, \
                f"Entry '{e.junction_id}' not applicable to {ct}"


def test_lifting_lug_maps_to_facadeanchor(catalog):
    """Lifting lug entries reference products from the BODYE facadeanchor certified DB."""
    lug_entries = filter_by_type(catalog, "lifting_lug")
    # At least the facade anchor entry has product refs
    facade_anchor = [e for e in lug_entries if "facade_anchor" in e.junction_id or "Facade" in e.description]
    assert len(facade_anchor) >= 1


def test_catalog_summary_stats(catalog):
    """catalog_summary returns consistent statistics."""
    s = catalog_summary(catalog)
    assert s["total"] == 28
    assert s["linear_psi"] + s["point_chi"] == 28
    assert s["certified"] + s["indicative"] == 28
    assert sum(s["types"].values()) == 28


def test_catalog_entries_have_unique_ids(catalog):
    """All junction_ids are unique."""
    ids = [e.junction_id for e in catalog]
    assert len(ids) == len(set(ids)), "Duplicate junction_ids found"


def test_length_per_joint_only_on_linear(catalog):
    """length_per_joint_m is only meaningful on linear ψ entries."""
    for e in catalog:
        if e.length_per_joint_m is not None:
            assert e.is_linear(), \
                f"Point entry '{e.junction_id}' has length_per_joint_m (should be null)"
