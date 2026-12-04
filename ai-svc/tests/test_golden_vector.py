"""
Golden-vector test: loads the fixture from
ai-svc/tests/fixtures/golden_vector.json and verifies the Python engine agrees
with the expected values to within +/-1%.

The expected values were captured from the Python canonical engine. They were
once also reconciled against a Rust port of the engine, which has since been
removed; the fixture is now a regression freeze on the Python engine alone.
"""
import json
import math
from pathlib import Path

import pytest

from app import engine as E

# Path to the golden vector fixture (beside this test).
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "golden_vector.json"


def _load_fixture():
    with open(FIXTURE_PATH) as f:
        return json.load(f)


def _build_building(fx: dict) -> E.Building:
    """Construct a Python Building from the golden-vector JSON."""
    oc = []
    for c in fx["building"]["opaque_components"]:
        oc.append(
            E.OpaqueComponent(
                name=c["name"],
                area=c["area"],
                u_value=c["u_value"],
                boundary=c.get("boundary", "exterior"),
                reduction_factor=c.get("reduction_factor"),
                orientation=c.get("orientation"),
                absorptivity=c.get("absorptivity", 0.6),
            )
        )

    ws = []
    for w in fx["building"]["windows"]:
        ws.append(
            E.Window(
                name=w["name"],
                area=w["area"],
                u_installed=w["u_installed"],
                g_value=w["g_value"],
                frame_fraction=w["frame_fraction"],
                orientation=w["orientation"],
                shading_factor=w.get("shading_factor", 1.0),
                shading_horizon=w.get("shading_horizon", 1.0),
                shading_overhang=w.get("shading_overhang", 1.0),
                shading_reveal=w.get("shading_reveal", 1.0),
                boundary=w.get("boundary", "exterior"),
                reduction_factor=w.get("reduction_factor", 1.0),
                irradiation_override=w.get("irradiation_override"),
            )
        )

    tbs = []
    for t in fx["building"].get("thermal_bridges", []):
        tbs.append(
            E.ThermalBridge(
                name=t["name"],
                psi=t["psi"],
                length=t["length"],
                reduction_factor=t.get("reduction_factor", 1.0),
            )
        )

    ptbs = []
    for p in fx["building"].get("point_thermal_bridges", []):
        ptbs.append(
            E.PointThermalBridge(
                chi=p["chi"],
                count=p.get("count", 1),
                description=p.get("description", ""),
            )
        )

    bld = fx["building"]
    return E.Building(
        treated_floor_area=bld["treated_floor_area"],
        n50=bld["n50"],
        opaque_components=oc,
        windows=ws,
        thermal_bridges=tbs,
        point_thermal_bridges=ptbs,
        net_volume=bld.get("net_volume", 0.0),
        clear_height=bld.get("clear_height", 2.5),
        indoor_temp_heating=bld.get("indoor_temp_heating", 20.0),
        indoor_temp_cooling=bld.get("indoor_temp_cooling", 25.0),
        internal_gains=bld.get("internal_gains", 2.1),
        internal_gains_cooling=bld.get("internal_gains_cooling"),
        spec_heat_capacity=bld.get("spec_heat_capacity", 84.0),
        infiltration_e=bld.get("infiltration_e", 0.07),
        vent_design_ach=bld.get("vent_design_ach", 0.0),
        hrv_effective=bld.get("hrv_effective", 0.0),
        floor_width=bld.get("floor_width"),
        floor_depth=bld.get("floor_depth"),
        dhw_demand=bld.get("dhw_demand", 15.0),
        household_electricity=bld.get("household_electricity", 15.0),
        heating_spf=bld.get("heating_spf", 2.5),
        dhw_spf=bld.get("dhw_spf", 2.3),
        pv_generation=bld.get("pv_generation", 0.0),
    )


def _build_climate(fx: dict) -> E.Climate:
    """Construct a Python Climate from the golden-vector JSON."""
    cl = fx["climate"]
    return E.Climate(
        id=cl["id"],
        ext_temp=cl["ext_temp"],
        rad_north=cl["rad_north"],
        rad_east=cl["rad_east"],
        rad_south=cl["rad_south"],
        rad_west=cl["rad_west"],
        rad_horizontal=cl["rad_horizontal"],
        heating_design_temp=cl.get("heating_design_temp"),
        name=cl.get("name"),
        country=cl.get("country"),
        lat=cl.get("lat", 50.0),
        lon=cl.get("lon", 0.0),
        sky_temp=cl.get("sky_temp"),
    )


def _within(actual: float, expected: float, pct: float) -> bool:
    """Check if actual is within +/-pct% of expected."""
    if abs(expected) < 1e-9:
        return abs(actual) < 1e-6
    return abs((actual - expected) / expected) * 100.0 <= pct


def test_golden_vector_cross_language():
    """Golden-vector parity: Python engine vs shared fixture at +/-1%."""
    fx = _load_fixture()
    building = _build_building(fx)
    climate = _build_climate(fx)
    result = E.calculate(building, climate)

    tol = fx["tolerance_pct"]
    expected = fx["expected"]

    checks = [
        ("H_T", result["h_t_w_per_k"], expected["h_t"]),
        ("H_V", result["h_v_w_per_k"], expected["h_v"]),
        ("SHD", result["specific_heating_demand_kwh_m2"], expected["specific_heating_demand_kwh_m2"]),
        ("SCD", result["specific_cooling_demand_kwh_m2"], expected["specific_cooling_demand_kwh_m2"]),
        ("Load", result["heating_load_w_m2"], expected["heating_load_w_m2"]),
        ("Overheating", result["overheating_frequency_pct"], expected["overheating_frequency_pct"]),
        ("PER_demand", result["primary_energy"]["per_demand_kwh_m2a"], expected["per_demand_kwh_m2a"]),
    ]

    failures = []
    for name, actual, exp in checks:
        if not _within(actual, exp, tol):
            failures.append(f"  {name}: {actual:.4f} vs expected {exp:.4f} (tol {tol}%)")

    assert not failures, (
        f"Golden vector parity failed ({len(failures)}/{len(checks)} KPIs outside +/-{tol}%):\n"
        + "\n".join(failures)
    )


def test_golden_vector_python_engine_holds_the_cross_language_constants():
    """The PYTHON engine against constants originally captured from a Rust port. No Rust runs here.

    RENAMED 2026-09-08 (W4.15), because the old name and docstring said something
    this test cannot do. It was `test_golden_vector_rust_engine_agrees`, and it
    claimed "a pass here confirms bidirectional parity" — while calling
    `E.calculate` and comparing against literals. No `cargo`, no subprocess,
    nothing Rust. A green run confirms that the PYTHON engine still produces the
    numbers somebody once copied out of a Rust run, which is a useful regression
    guard and is not parity.

    The Rust port those constants came from has since been removed, so this test
    is now purely a freeze on the Python engine's side of that fixture. It keeps
    its assertions and no longer claims another engine.
    """
    fx = _load_fixture()
    building = _build_building(fx)
    climate = _build_climate(fx)
    result = E.calculate(building, climate)

    # Core KPIs the Python engine must reproduce (constants originally from the Rust port).
    assert result["h_t_w_per_k"] == pytest.approx(59.667, abs=0.01)
    assert result["h_v_w_per_k"] == pytest.approx(10.37, abs=0.01)
    assert result["specific_heating_demand_kwh_m2"] == pytest.approx(26.86, abs=0.05)
    assert result["specific_cooling_demand_kwh_m2"] == pytest.approx(13.27, abs=0.05)
    assert result["heating_load_w_m2"] == pytest.approx(18.38, abs=0.05)
    # PWE-T5: PER demand now uses unified grid-electricity factor (1.7)
    # for synthetic climates without per_factor data.
    assert result["primary_energy"]["per_demand_kwh_m2a"] == pytest.approx(63.9, abs=0.2)
    # Overheating from the monthly proxy.
    assert result["overheating_frequency_pct"] == pytest.approx(37.0, abs=1.0)
