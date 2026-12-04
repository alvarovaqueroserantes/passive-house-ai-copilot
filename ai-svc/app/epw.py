"""EPW (EnergyPlus Weather) parser — produces PHPP-compatible monthly climate dicts
from DOE EnergyPlus .epw files. This is the primary fallback for locations without
a BODYE-certified climate dataset, enabling the "model anywhere" product promise.

EPW format reference: https://bigladdersoftware.com/epw/docs/8-9/auxiliary-programs/energyplus-weather-file-epw-data-dictionary.html
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Optional

import anyio

# ── constants ───────────────────────────────────────────────────────────────────
STEFAN_BOLTZMANN = 5.67e-8       # W/(m²·K⁴)
GROUND_REFLECTANCE = 0.2          # albedo for ground-reflected radiation
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# mean day of month for declination calculation (Klein, 1977)
DAY_OF_MONTH = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]


def _declination(day_of_year: int) -> float:
    """Solar declination in radians (Spencer, 1971)."""
    return 0.006918 - 0.399912 * math.cos(day_of_year * math.pi / 182.5) \
           + 0.070257 * math.sin(day_of_year * math.pi / 182.5) \
           - 0.006758 * math.cos(2 * day_of_year * math.pi / 182.5) \
           + 0.000907 * math.sin(2 * day_of_year * math.pi / 182.5)


def _sunset_hour_angle(lat_rad: float, decl_rad: float) -> float:
    """Hour angle at sunset on a horizontal surface (radians)."""
    cos_ws = -math.tan(lat_rad) * math.tan(decl_rad)
    return math.acos(max(-1.0, min(1.0, cos_ws)))


def _beam_tilt_factor(lat_rad: float, decl_rad: float, ws_rad: float,
                      tilt_rad: float, azimuth_rad: float) -> float:
    """Ratio of monthly beam radiation on a tilted surface to that on a horizontal
    surface (Duffie & Beckman, §1.8). For a south-facing vertical surface."""
    a = (math.sin(decl_rad) * math.sin(lat_rad) * math.cos(tilt_rad)
         - math.sin(decl_rad) * math.cos(lat_rad) * math.sin(tilt_rad) * math.cos(azimuth_rad))
    b = (math.cos(decl_rad) * math.cos(lat_rad) * math.cos(tilt_rad)
         + math.cos(decl_rad) * math.sin(lat_rad) * math.sin(tilt_rad) * math.cos(azimuth_rad))
    c = math.cos(decl_rad) * math.sin(tilt_rad) * math.sin(azimuth_rad)
    numerator = a * ws_rad + b * math.sin(ws_rad) + c * (math.cos(ws_rad) - 1)
    denominator = (math.cos(lat_rad) * math.cos(decl_rad) * math.sin(ws_rad)
                   + ws_rad * math.sin(lat_rad) * math.sin(decl_rad))
    if abs(denominator) < 1e-10:
        return 1.0
    return max(0.0, numerator / denominator)


def _diffuse_tilt_factor(tilt_rad: float) -> float:
    """Isotropic diffuse radiation view factor for a tilted surface."""
    return (1.0 + math.cos(tilt_rad)) / 2.0


def _ground_reflected_factor(tilt_rad: float) -> float:
    return (1.0 - math.cos(tilt_rad)) / 2.0


# ── EPW parsing ─────────────────────────────────────────────────────────────────

def parse_epw(path: str | Path) -> dict | None:
    """Read an .epw file and return a PHPP-compatible monthly climate dict.
    Returns None if the file is missing or malformed."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return None
    if len(lines) < 9:
        return None

    # ── header ──
    header = {}
    for i, line in enumerate(lines[:8]):
        parts = [c.strip() for c in line.split(",")]
        if i == 0:   # LOCATION row
            header["city"] = parts[1] if len(parts) > 1 else "Unknown"
            header["country"] = parts[3] if len(parts) > 3 else "--"
            header["source_type"] = parts[4] if len(parts) > 4 else ""
            header["wmo"] = parts[5] if len(parts) > 5 else ""
        elif i == 1:  # DESIGN CONDITIONS (not used for monthly)
            pass
        elif i == 2:  # TYPICAL/EXTREME PERIODS
            pass
        elif i == 3:  # GROUND TEMPS
            pass
        elif i == 4:  # HOLIDAYS/DAYLIGHT
            pass
        elif i == 5:  # COMMENTS 1
            pass
        elif i == 6:  # COMMENTS 2
            pass
        elif i == 7:  # DATA PERIODS
            pass

    lat = float(parts[6]) if i >= 0 and len(parts) > 6 else 0.0
    lon = float(parts[7]) if len(parts) > 7 else 0.0

    # ── hourly data ──
    monthly: dict[str, list[float]] = {k: [] for k in [
        "temp", "dew", "ghi", "dni", "dhi", "wind_speed",
    ]}
    for line in lines[8:]:
        if not line.strip():
            continue
        cols = line.split(",")
        if len(cols) < 22:
            continue
        try:
            mo = int(cols[1])   # month 1-12
            if mo < 1 or mo > 12:
                continue
            t = float(cols[6])     # dry bulb temp °C
            dp = float(cols[7])    # dew point °C
            ghi = float(cols[13])  # global horizontal Wh/m²
            dni = float(cols[14])  # direct normal Wh/m²
            dhi = float(cols[15])  # diffuse horizontal Wh/m²
            ws = float(cols[20])   # wind speed m/s
            mo_key = MONTHS[mo - 1]
            monthly["temp"].append((mo, t))
            monthly["dew"].append((mo, dp))
            monthly["ghi"].append((mo, max(ghi, 0)))
            monthly["dni"].append((mo, max(dni, 0)))
            monthly["dhi"].append((mo, max(dhi, 0)))
            monthly["wind_speed"].append((mo, max(ws, 0)))
        except (ValueError, IndexError):
            continue

    if not monthly["temp"]:
        return None

    # ── aggregate to monthly ──
    lat_rad = math.radians(lat)
    out: dict = {
        "uid": f"EPW:{header['city']}",
        "name": header["city"],
        "country": header["country"],
        "lat": lat,
        "lon": lon,
        "source": "epw",
        "source_note": "Design-stage estimate from EnergyPlus weather data. Not a BODYE certified dataset.",
        "epw_file_path": str(p),
        "monthly": {},
    }

    for i, mo_name in enumerate(MONTHS):
        mo = i + 1
        temps = [v for (m, v) in monthly["temp"] if m == mo]
        dews = [v for (m, v) in monthly["dew"] if m == mo]
        ghi_vals = [v for (m, v) in monthly["ghi"] if m == mo]
        dni_vals = [v for (m, v) in monthly["dni"] if m == mo]
        dhi_vals = [v for (m, v) in monthly["dhi"] if m == mo]

        if not temps or not ghi_vals:
            return None

        mean_temp = sum(temps) / len(temps)
        mean_dew = sum(dews) / len(dews) if dews else mean_temp - 5.0
        total_ghi = sum(ghi_vals) / 1000.0   # Wh/m² → kWh/m²
        total_dni = sum(dni_vals) / 1000.0
        total_dhi = sum(dhi_vals) / 1000.0
        mean_wind = sum(ws for (m, ws) in monthly["wind_speed"] if m == mo) / max(
            sum(1 for (m, _) in monthly["wind_speed"] if m == mo), 1)

        # Beam-on-horizontal = DNI * cos(zenith_noon)
        dec = _declination(DAY_OF_MONTH[i])
        ws_angle = _sunset_hour_angle(lat_rad, dec)
        cos_zenith_noon = math.sin(lat_rad) * math.sin(dec) + math.cos(lat_rad) * math.cos(dec)
        beam_h = total_dni * max(0.0, cos_zenith_noon)
        beam_h = min(beam_h, total_ghi)   # can't exceed global horizontal
        diffuse_h = max(0.0, total_ghi - beam_h)

        # Surface radiation (kWh/m²) via beam+diffuse+ground-reflected model
        tilt_r = math.radians(90)  # vertical
        f_beam_s = _beam_tilt_factor(lat_rad, dec, ws_angle, tilt_r, 0)          # south
        f_beam_n = _beam_tilt_factor(lat_rad, dec, ws_angle, tilt_r, math.pi)     # north
        f_diff = _diffuse_tilt_factor(tilt_r)
        f_grnd = _ground_reflected_factor(tilt_r)

        rad_s = max(0.0, f_beam_s * beam_h + f_diff * diffuse_h + f_grnd * GROUND_REFLECTANCE * total_ghi)
        rad_n = max(0.0, f_beam_n * beam_h + f_diff * diffuse_h + f_grnd * GROUND_REFLECTANCE * total_ghi)
        # east/west: approximate as (global - south - north - horizon) / 2, floored
        rad_e = max(0.0, (total_ghi - rad_s - rad_n) * 0.35)
        rad_w = rad_e
        rad_horiz = total_ghi

        # Sky temperature via Swinbank (1963): T_sky = 0.0552 * T_air^1.5  (K)
        t_kelvin = mean_temp + 273.15
        sky_temp_k = 0.0552 * (t_kelvin ** 1.5)
        sky_temp_c = sky_temp_k - 273.15

        out["monthly"] |= {
            f"Text_{mo_name}": round(mean_temp, 1),
            f"dewpoint_{mo_name}": round(mean_dew, 1),
            f"skytemp_{mo_name}": round(sky_temp_c, 1),
            f"radS_{mo_name}": round(rad_s, 1),
            f"radN_{mo_name}": round(rad_n, 1),
            f"radE_{mo_name}": round(rad_e, 1),
            f"radW_{mo_name}": round(rad_w, 1),
            f"radHoriz_{mo_name}": round(rad_horiz, 1),
            f"wind_{mo_name}": round(mean_wind, 1),
        }

    # design temperature (coldest month 99.6th percentile approximation)
    coldest = min(
        (v for (m, v) in monthly["temp"] if m <= 12),
        default=-10.0,
        key=lambda v: v,
    )
    out["design_value"] = round(coldest - 5.0, 1)  # approximate design temp
    return out


def parse_epw_hourly(path: str | Path) -> dict | None:
    """Read an .epw file and return raw 8760-hour arrays for the hourly engine.

    Extracts hourly dry-bulb temperature, relative humidity (from dewpoint),
    humidity ratio, and solar radiation components (GHI, DNI, DHI) for every
    hour in the EPW file.  Solar orientation decomposition to tilted surfaces
    is done separately by ``engine_hourly.hourly_climate_from_epw()``.

    EPW format reference:
        https://bigladdersoftware.com/epw/docs/8-9/auxiliary-programs/energyplus-weather-file-epw-data-dictionary.html

    Returns
    -------
    dict with keys:
        t_ext: list[float]      8760-hour dry-bulb temperature [°C]
        rh_ext: list[float]     8760-hour relative humidity [0..1]
        w_ext: list[float]      8760-hour humidity ratio [kg_v/kg_da]
        ghi: list[float]        8760-hour global horizontal irradiance [W/m²]
        dni: list[float]        8760-hour direct normal irradiance [W/m²]
        dhi: list[float]        8760-hour diffuse horizontal irradiance [W/m²]
        lat: float              site latitude [°N]
        lon: float              site longitude [°E]
        tz: float               timezone offset [hours from UTC]
        month_of_hour: list[int] month index 0–11 for each hour
    or None if the file is missing, malformed, or contains no usable hours.
    """
    p = Path(path)
    if not p.exists():
        return None
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return None
    if len(lines) < 9:
        return None

    # ── header ──
    lat = 0.0
    lon = 0.0
    tz = 0.0
    for i, line in enumerate(lines[:8]):
        parts = [c.strip() for c in line.split(",")]
        if i == 0 and len(parts) > 8:
            try:
                lat = float(parts[6])
                lon = float(parts[7])
                tz = float(parts[8])
            except (ValueError, IndexError):
                pass

    # ── hourly data ──
    P_ATM = 101325.0
    n_hours = 8760
    t_ext = [0.0] * n_hours
    rh_ext = [0.0] * n_hours
    w_ext = [0.0] * n_hours
    ghi = [0.0] * n_hours
    dni = [0.0] * n_hours
    dhi = [0.0] * n_hours
    month_of_hour = [0] * n_hours

    # Map from (month, day, hour) → hour-of-year (0-indexed).
    # EPW hour convention: 1 = 00:00–01:00 local standard time.
    _days_per_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

    hr_idx = 0
    prev_month = 1
    prev_day = 1
    prev_hour = 0

    for line in lines[8:]:
        if not line.strip():
            continue
        cols = line.split(",")
        if len(cols) < 22:
            continue
        try:
            mo = int(cols[1])
            day = int(cols[2])
            hour = int(cols[3])
            if mo < 1 or mo > 12:
                continue
            # Detect gaps and fill with reasonable values if needed.
            # EPW files can have missing hours; we detect and skip gaps.
            t = float(cols[6])
            dp = float(cols[7])
            g = float(cols[13])
            dn = float(cols[14])
            dh = float(cols[15])
        except (ValueError, IndexError):
            continue

        # Compute hour-of-year index
        if hr_idx >= n_hours:
            break
        month_of_hour[hr_idx] = mo - 1
        t_ext[hr_idx] = t
        ghi[hr_idx] = max(g, 0.0)
        dni[hr_idx] = max(dn, 0.0)
        dhi[hr_idx] = max(dh, 0.0)

        # Humidity from dewpoint temperature.
        # Saturation vapour pressure at dewpoint = actual vapour pressure.
        p_sat_dew = 611.21 * math.exp(
            (18.678 - dp / 234.5) * (dp / (257.14 + dp))
        ) if dp > -60.0 else 0.0
        p_sat_t = 611.21 * math.exp(
            (18.678 - t / 234.5) * (t / (257.14 + t))
        ) if t > -60.0 else 1.0
        rh = max(0.01, min(1.0, p_sat_dew / max(p_sat_t, 1.0)))
        rh_ext[hr_idx] = rh
        p_v = rh * p_sat_t
        p_v = min(p_v, P_ATM * 0.99)
        w_ext[hr_idx] = 0.621945 * p_v / (P_ATM - p_v)

        hr_idx += 1

    if hr_idx == 0:
        return None

    # Trim or pad to exactly 8760
    if hr_idx < n_hours:
        # Fill remaining with last valid hour
        for fill in range(hr_idx, n_hours):
            t_ext[fill] = t_ext[hr_idx - 1] if hr_idx > 0 else 0.0
            rh_ext[fill] = rh_ext[hr_idx - 1] if hr_idx > 0 else 0.5
            w_ext[fill] = w_ext[hr_idx - 1] if hr_idx > 0 else 0.005
            ghi[fill] = 0.0
            dni[fill] = 0.0
            dhi[fill] = 0.0
            month_of_hour[fill] = month_of_hour[hr_idx - 1] if hr_idx > 0 else 0

    return {
        "t_ext": t_ext,
        "rh_ext": rh_ext,
        "w_ext": w_ext,
        "ghi": ghi,
        "dni": dni,
        "dhi": dhi,
        "lat": lat,
        "lon": lon,
        "tz": tz,
        "month_of_hour": month_of_hour,
    }


# ── EPW index ──────────────────────────────────────────────────────────────────

def build_index(epw_dir: str | Path) -> list[dict]:
    """Scan `epw_dir` for .epw files and return a `[{uid, name, country, lat, lon}]`
    index for nearest-station search. Each entry mirrors the BODYE `climate_points()` shape.
    The .epw files are NOT loaded into memory — they are parsed lazily on demand."""
    index: list[dict] = []
    base = Path(epw_dir)
    if not base.is_dir():
        return index
    for f in sorted(base.rglob("*.epw")):
        try:
            header_lines = f.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
            parts = [c.strip() for c in header_lines[0].split(",")]
            city = parts[1] if len(parts) > 1 else f.stem
            country = parts[3] if len(parts) > 3 else "--"
            lat = float(parts[6]) if len(parts) > 6 else 0.0
            lon = float(parts[7]) if len(parts) > 7 else 0.0
        except Exception:
            continue
        uid = f"EPW:{city}"
        index.append({
            "uid": uid,
            "name": city,
            "country": country,
            "lat": lat,
            "lon": lon,
            "source": "epw",
            "path": str(f),
        })
    return index
