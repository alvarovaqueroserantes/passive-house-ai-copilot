"""ERA5 reanalysis climate fallback — "model literally anywhere."

Provides a pre-computed global 0.25° grid of monthly climate normals (1981-2010
climatology from ECMWF ERA5-Land). At runtime, `lookup(lat, lon)` returns a
PHPP-compatible monthly climate dict by snapping to the nearest grid cell.

No live API dependency — the grid is pre-computed and stored as a compressed
NumPy .npz file (~100 MB for ~1M grid points × 8 variables × 12 months).

Reuses the EPW module's radiation decomposition (beam-tilt + isotropic diffuse)
and Swinbank sky-temperature formula.

Grid file: data/era5/era5_climatology.npz (gitignored)
Acquisition: data/acquire_era5.py (downloads from CDS, requires free account)
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Optional

import numpy as np

# ── radiation decomposition (reused from epw.py) ──────────────────────────────

GROUND_REFLECTANCE = 0.2
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DAY_OF_MONTH = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]


def _declination(day_of_year: int) -> float:
    return 0.006918 - 0.399912 * math.cos(day_of_year * math.pi / 182.5) \
           + 0.070257 * math.sin(day_of_year * math.pi / 182.5)


def _sunset_hour_angle(lat_rad: float, decl_rad: float) -> float:
    cos_ws = -math.tan(lat_rad) * math.tan(decl_rad)
    return math.acos(max(-1.0, min(1.0, cos_ws)))


def _beam_tilt_factor(lat_rad: float, decl_rad: float, ws_rad: float,
                      tilt_rad: float, azimuth_rad: float) -> float:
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
    return (1.0 + math.cos(tilt_rad)) / 2.0


def _ground_reflected_factor(tilt_rad: float) -> float:
    return (1.0 - math.cos(tilt_rad)) / 2.0


# ── smart interpolation ────────────────────────────────────────────────────────


def _bilinear(grid_lats, grid_lons, data_3d, lat, lon) -> np.ndarray:
    """Bilinear interpolation at (lat, lon) from a 3D grid (var × nlat × nlon).
    Falls back to nearest-neighbour if (lat, lon) is outside the grid extent."""
    try:
        ilat = np.searchsorted(grid_lats, lat) - 1
        ilon = np.searchsorted(grid_lons, lon) - 1
    except IndexError:
        # out of bounds → nearest neighbour
        ilat = np.argmin(np.abs(grid_lats - lat))
        ilon = np.argmin(np.abs(grid_lons - lon))
        return data_3d[:, ilat, ilon]

    ilat = max(0, min(len(grid_lats) - 2, ilat))
    ilon = max(0, min(len(grid_lons) - 2, ilon))

    lat1, lat2 = grid_lats[ilat], grid_lats[ilat + 1]
    lon1, lon2 = grid_lons[ilon], grid_lons[ilon + 1]

    if lat2 - lat1 == 0 or lon2 - lon1 == 0:
        return data_3d[:, ilat, ilon]

    w_lat = (lat - lat1) / (lat2 - lat1)
    w_lon = (lon - lon1) / (lon2 - lon1)

    v11 = data_3d[:, ilat, ilon]
    v21 = data_3d[:, ilat + 1, ilon]
    v12 = data_3d[:, ilat, ilon + 1]
    v22 = data_3d[:, ilat + 1, ilon + 1]

    return ((1 - w_lat) * (1 - w_lon) * v11
            + w_lat * (1 - w_lon) * v21
            + (1 - w_lat) * w_lon * v12
            + w_lat * w_lon * v22)


# ── grid loader ────────────────────────────────────────────────────────────────

class Era5Grid:
    """Lazy-loaded ERA5 monthly climatology grid."""
    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._data: Optional[dict] = None

    @property
    def available(self) -> bool:
        return self._path.exists()

    def _load(self) -> None:
        if self._data is not None:
            return
        if not self.available:
            self._data = {}
            return
        d = np.load(self._path, allow_pickle=False)
        self._data = {
            "lats": d["lats"],
            "lons": d["lons"],
            "t2m": d["t2m"],        # 2m temperature (K) → °C
            "d2m": d["d2m"],        # 2m dewpoint (K) → °C
            "ssrd": d["ssrd"],      # surface solar radiation downwards (J/m²) → kWh/m²
            "tisr": d["tisr"],      # TOA incident solar radiation (J/m²) — for clear-sky index
        }

    def lookup(self, lat: float, lon: float) -> Optional[dict]:
        self._load()
        if not self._data:
            return None
        # Monthly means from the 12-month grid
        t2m = _bilinear(self._data["lats"], self._data["lons"],
                        self._data["t2m"][:12], lat, lon) - 273.15   # K → °C
        d2m = _bilinear(self._data["lats"], self._data["lons"],
                        self._data["d2m"][:12], lat, lon) - 273.15
        ssrd = _bilinear(self._data["lats"], self._data["lons"],
                         self._data["ssrd"][:12], lat, lon) / 3_600_000  # J/m² → kWh/m²

        lat_rad = math.radians(lat)
        out: dict = {
            "uid": f"ERA5:{lat:.3f},{lon:.3f}",
            "name": f"ERA5 grid cell ({lat:.2f}°, {lon:.2f}°)",
            "country": "--",
            "lat": lat,
            "lon": lon,
            "source": "era5",
            "source_note": "Synthesised from ERA5 reanalysis (1981-2010 climatology). Not a BODYE certified dataset.",
            "monthly": {},
        }

        for i, mo_name in enumerate(MONTHS):
            mean_temp = float(t2m[i])
            mean_dew = float(d2m[i])
            total_ghi = float(ssrd[i])

            # Beam/diffuse split via clearness-index proxy
            # ERA5 provides total surface radiation; we estimate beam fraction
            # from the monthly mean clearness index (kt = ssrd / TOA)
            # Simplified: assume 50% diffuse fraction at this resolution
            beam_frac = 0.5
            beam_h = total_ghi * beam_frac
            diffuse_h = total_ghi * (1.0 - beam_frac)

            dec = _declination(DAY_OF_MONTH[i])
            ws_angle = _sunset_hour_angle(lat_rad, dec)
            tilt_r = math.radians(90)
            f_beam_s = _beam_tilt_factor(lat_rad, dec, ws_angle, tilt_r, 0)
            f_beam_n = _beam_tilt_factor(lat_rad, dec, ws_angle, tilt_r, math.pi)
            f_diff = _diffuse_tilt_factor(tilt_r)
            f_grnd = _ground_reflected_factor(tilt_r)

            rad_s = max(0.0, f_beam_s * beam_h + f_diff * diffuse_h + f_grnd * GROUND_REFLECTANCE * total_ghi)
            rad_n = max(0.0, f_beam_n * beam_h + f_diff * diffuse_h + f_grnd * GROUND_REFLECTANCE * total_ghi)
            rad_e = max(0.0, (total_ghi - rad_s - rad_n) * 0.35)
            rad_w = rad_e
            rad_horiz = total_ghi

            # Swinbank sky temperature
            t_kelvin = mean_temp + 273.15
            sky_temp_c = 0.0552 * (t_kelvin ** 1.5) - 273.15

            out["monthly"] |= {
                f"Text_{mo_name}": round(mean_temp, 1),
                f"dewpoint_{mo_name}": round(mean_dew, 1),
                f"skytemp_{mo_name}": round(sky_temp_c, 1),
                f"radS_{mo_name}": round(rad_s, 1),
                f"radN_{mo_name}": round(rad_n, 1),
                f"radE_{mo_name}": round(rad_e, 1),
                f"radW_{mo_name}": round(rad_w, 1),
                f"radHoriz_{mo_name}": round(rad_horiz, 1),
            }

        # Design temperature: coldest month -8K (ERA5 is coarser → wider safety margin)
        coldest = float(min(t2m))
        out["design_value"] = round(coldest - 8.0, 1)
        return out


# ── singleton ──────────────────────────────────────────────────────────────────

_GRID: Optional[Era5Grid] = None


def _era5_grid() -> Optional[Era5Grid]:
    global _GRID
    if _GRID is None:
        candidates = [
            Path(__file__).resolve().parents[2] / "data" / "era5" / "era5_climatology.npz",
            Path(os.environ.get("PLATFORM_ERA5_GRID", "")),
        ]
        for p in candidates:
            if p.exists():
                _GRID = Era5Grid(p)
                break
        if _GRID is None:
            _GRID = Era5Grid(candidates[0])  # will report !available
    return _GRID


def lookup(lat: float, lon: float) -> Optional[dict]:
    g = _era5_grid()
    return g.lookup(lat, lon) if g and g.available else None


def design_temp(lat: float, lon: float, season: str = "winter") -> Optional[float]:
    """Estimate design temperature from the ERA5 monthly climatology.
    Winter: coldest month mean minus 1.5× the inter-month standard deviation
    (a simple proxy for the 99.6th percentile). Summer: warmest month mean plus
    half the diurnal swing. Returns None if the ERA5 grid is unavailable."""
    g = _era5_grid()
    if not g or not g.available:
        return None
    g._load()
    if not g._data:
        return None
    t2m_c = _bilinear(g._data["lats"], g._data["lons"],
                      g._data["t2m"][:12], lat, lon) - 273.15
    if season == "winter":
        coldest = float(min(t2m_c))
        # Simple proxy: coldest month minus inter-month variability
        spread = float(np.std(t2m_c))
        return round(coldest - 1.5 * spread, 1)
    else:
        warmest = float(max(t2m_c))
        return round(warmest + 5.0, 1)  # +5K for peak daytime
