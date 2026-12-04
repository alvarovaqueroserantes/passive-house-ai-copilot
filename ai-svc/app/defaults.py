"""Climate-aware baseline design — auto-populates a sensible starting Building dict
when a user drops a pin (no design yet). The copilot can then optimize from a
reasonable baseline rather than starting cold.

Heating-dominated (>2000 HDD): better insulation, higher g-value, south orientation, MVHR.
Cooling-dominated (>1000 CDD): lower g-value, shading, lighter roof, north/east orientation.
Mixed: balanced defaults (100 m² family home).
"""
from __future__ import annotations


def _approx_hdd_cdd(climate: dict) -> tuple[float, float]:
    """Heating and cooling degree-days from the monthly temperature profile."""
    hdd = cdd = 0.0
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    for i, mo in enumerate(months):
        t_key = f"Text_{mo}"
        t = climate.get("monthly", {}).get(t_key)
        if t is None:
            t = climate.get(t_key)
        if t is None:
            continue
        hdd += max(0.0, 20.0 - t) * days[i]
        cdd += max(0.0, t - 18.0) * days[i]
    return hdd, cdd


def design_for_climate(climate: dict) -> dict:
    """Return a sensible starting Building dict for the given climate profile."""
    hdd, cdd = _approx_hdd_cdd(climate)
    heating_dominant = hdd > 2000
    cooling_dominant = cdd > 1000

    if heating_dominant and not cooling_dominant:
        return _heating_default()
    elif cooling_dominant and not heating_dominant:
        return _cooling_default()
    else:
        return _mixed_default()


def _heating_default() -> dict:
    """Cold climate: good insulation, high-g windows, south, MVHR."""
    return {
        "treated_floor_area": 100,
        "n50": 0.6,
        "net_volume": 250,
        "clear_height": 2.5,
        "indoor_temp_heating": 20,
        "indoor_temp_cooling": 25,
        "internal_gains": 2.1,
        "spec_heat_capacity": 84,
        "infiltration_e": 0.07,
        "vent_design_ach": 0.4,
        "hrv_effective": 0.78,
        "dhw_demand": 15,
        "household_electricity": 15,
        "heating_spf": 2.5,
        "dhw_spf": 2.3,
        "pv_generation": 0,
        "opaque_components": [
            {"name": "Walls", "area": 150, "u_value": 0.13, "boundary": "exterior"},
            {"name": "Roof", "area": 100, "u_value": 0.10, "boundary": "exterior",
             "orientation": "horizontal", "absorptivity": 0.6},
            {"name": "Floor", "area": 100, "u_value": 0.14, "boundary": "ground"},
        ],
        "windows": [
            {"name": "South glazing", "area": 25, "u_installed": 0.85,
             "g_value": 0.55, "frame_fraction": 0.3, "orientation": "south",
             "shading_factor": 0.9},
        ],
        "thermal_bridges": [
            {"name": "Wall-floor", "psi": 0.05, "length": 40},
        ],
    }


def _cooling_default() -> dict:
    """Hot climate: shading, lower-g windows, lighter roof, east/north orientation."""
    return {
        "treated_floor_area": 100,
        "n50": 0.6,
        "net_volume": 250,
        "clear_height": 2.5,
        "indoor_temp_heating": 20,
        "indoor_temp_cooling": 25,
        "internal_gains": 2.1,
        "spec_heat_capacity": 84,
        "infiltration_e": 0.07,
        "vent_design_ach": 0.6,
        "hrv_effective": 0.0,
        "dhw_demand": 15,
        "household_electricity": 15,
        "heating_spf": 2.5,
        "dhw_spf": 2.3,
        "pv_generation": 30,
        "opaque_components": [
            {"name": "Walls", "area": 150, "u_value": 0.20, "boundary": "exterior"},
            {"name": "Roof", "area": 100, "u_value": 0.17, "boundary": "exterior",
             "orientation": "horizontal", "absorptivity": 0.4},
            {"name": "Floor", "area": 100, "u_value": 0.22, "boundary": "ground"},
        ],
        "windows": [
            {"name": "East glazing", "area": 12, "u_installed": 0.85,
             "g_value": 0.40, "frame_fraction": 0.3, "orientation": "east",
             "shading_factor": 0.5},
            {"name": "North glazing", "area": 8, "u_installed": 0.85,
             "g_value": 0.40, "frame_fraction": 0.3, "orientation": "north",
             "shading_factor": 0.5},
        ],
        "thermal_bridges": [
            {"name": "Wall-floor", "psi": 0.05, "length": 40},
        ],
    }


def _mixed_default() -> dict:
    """Temperate climate: balanced — returns a family-home template."""
    return {
        "treated_floor_area": 100,
        "n50": 0.6,
        "net_volume": 250,
        "clear_height": 2.5,
        "indoor_temp_heating": 20,
        "indoor_temp_cooling": 25,
        "internal_gains": 2.1,
        "spec_heat_capacity": 84,
        "infiltration_e": 0.07,
        "vent_design_ach": 0.4,
        "hrv_effective": 0.78,
        "dhw_demand": 15,
        "household_electricity": 15,
        "heating_spf": 2.5,
        "dhw_spf": 2.3,
        "pv_generation": 0,
        "opaque_components": [
            {"name": "Walls", "area": 150, "u_value": 0.17, "boundary": "exterior"},
            {"name": "Roof", "area": 100, "u_value": 0.15, "boundary": "exterior",
             "orientation": "horizontal", "absorptivity": 0.6},
            {"name": "Floor", "area": 100, "u_value": 0.16, "boundary": "ground"},
        ],
        "windows": [
            {"name": "South glazing", "area": 25, "u_installed": 0.85,
             "g_value": 0.50, "frame_fraction": 0.3, "orientation": "south",
             "shading_factor": 0.9},
        ],
        "thermal_bridges": [
            {"name": "Wall-floor", "psi": 0.05, "length": 40},
        ],
    }
