"""
ISO 52016-1 hourly (8760) engine with latent cooling for the Passive House Copilot platform.

Implements a full 8760-hour thermal balance using the simplified lumped-capacitance
(RC) method of ISO 52016-1 §6.4, plus a psychrometric latent (humidity) balance that
reports sensible, latent, and total cooling separately.

Design motivations (see docs/physics-engine.md):
  - The monthly method under-counts humid-climate cooling by 30–100 %+ because it
    cannot resolve dehumidification loads or diurnal peak dynamics.
  - The monthly method cannot capture diurnal thermal storage, night-flush
    ventilation, or free-float temperature excursions — the hourly method resolves
    all of these at a 1 h time-step.
  - The latent model adds the dehumidification demand driven by occupancy moisture
    and outdoor humidity, giving a total cooling demand that is defensible in all
    climate zones.

Fidelity class: DESIGN-STAGE ESTIMATE — NOT A CERTIFICATION.  When an EPW TMY file
is available via ``Climate.epw_file_path``, the hourly engine reads real 8760
temperature, humidity, and solar radiation; otherwise it synthesises hourly profiles
from monthly means (sinusoidal temperature, CPR solar disaggregation).  The latent
model uses a simplified steady-state psychrometric balance per hour.

References
----------
- ISO 52016-1:2017 §6.4 (hourly RC-network method)
- ISO 13790:2008 Annex C (utilization factors; monthly basis)
- ASHRAE Handbook — Fundamentals (2017) Ch. 1 (psychrometrics)
- ASHRAE Standard 140 / BESTEST (for validation tolerances)
- Collares-Pereira & Rabl (1979), Solar Energy 22:155–164
"""

from __future__ import annotations
import math
import os
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import engine as E

# ── psychrometric constants (ASHRAE Fundamentals 2017 Ch. 1) ──────────────────────
P_ATM = 101325.0           # Pa, standard atmospheric pressure
R_AIR = 287.058            # J/(kg·K), specific gas constant for dry air
R_VAP = 461.495            # J/(kg·K), specific gas constant for water vapour
H_FG = 2_500_000.0         # J/kg, latent heat of vaporization of water at ~0°C
                            # (varies <3% between 0–30°C; using fixed value per
                            #  ISO 52016-1 §6.4.2 simplification)
CP_AIR = 1005.0            # J/(kg·K), specific heat of dry air
RHO_AIR_STD = 1.204         # kg/m³ at 20°C, 101325 Pa (rough)

# ── hourly schedule profiles (ASHRAE 90.1-2019 / typical residential) ────────────
# Internal gains as fraction of daily total for each hour.
# Residential occupancy/gains: low at night, morning peak, daytime dip, evening peak.
# Source: ASHRAE Fundamentals 2017 Ch. 17, Table 7 (residential, weekday).
_HOURLY_GAIN_FRAC_WD = [
    0.015, 0.015, 0.015, 0.015, 0.015, 0.015,  # 00–05: minimal (sleeping)
    0.030, 0.060, 0.040, 0.030, 0.030, 0.030,  # 06–11: morning activity
    0.030, 0.040, 0.050, 0.060, 0.060, 0.070,  # 12–17: afternoon
    0.090, 0.100, 0.090, 0.070, 0.040, 0.025,  # 18–23: evening peak → wind down
]
_HOURLY_GAIN_FRAC_WE = [
    0.015, 0.015, 0.015, 0.015, 0.015, 0.015,  # 00–05
    0.030, 0.050, 0.050, 0.050, 0.050, 0.055,  # 06–11: later rise
    0.060, 0.060, 0.060, 0.060, 0.060, 0.065,  # 12–17: flat daytime
    0.070, 0.080, 0.070, 0.060, 0.030, 0.020,  # 18–23: evening
]

# Moisture generation schedule [kg/h per m² TFA], ASHRAE Fundamentals 2017 Ch. 17.
# Typical residential: ~5–10 kg/day for a 100 m² dwelling = 2.1–4.2 g/(h·m²).
# We use 3.0 g/(h·m²) base rate, scaled by the same hourly profile as internal gains.
_MOISTURE_BASE_RATE = 0.003   # kg/(h·m²) base
_MOISTURE_FRAC = _HOURLY_GAIN_FRAC_WD  # same diurnal pattern as sensible gains

# ── MVHR control constants ───────────────────────────────────────────────────────
# Bypass conditions: outdoor temperature between these bounds → bypass heat recovery
# to enable free cooling when the building needs cooling and outdoor air is cool.
BYPASS_T_LOW = 12.0          # °C — below this, heat recovery is beneficial
BYPASS_T_HIGH = 22.0         # °C — above this, outdoor air is too warm for free cooling


# ═══════════════════════════════════════════════════════════════════════════════════
# Psychrometric helpers
# ═══════════════════════════════════════════════════════════════════════════════════

def saturation_vapour_pressure(t_c: float) -> float:
    """Saturation vapour pressure over liquid water [Pa] at temperature t_c [°C].

    Buck (1981) equation — widely used, accurate to ±0.1 % in the −30 to +50 °C
    range.  ASHRAE Fundamentals 2017 Ch. 1 eq. (5).
    """
    t = t_c
    return 611.21 * math.exp((18.678 - t / 234.5) * (t / (257.14 + t)))


def humidity_ratio(t_c: float, rh: float, p: float = P_ATM) -> float:
    """Humidity ratio w [kg_v/kg_da] from temperature and relative humidity.

    w = 0.621945 · p_v / (p − p_v), where p_v = rh · p_sat.
    ASHRAE Fundamentals 2017 Ch. 1 eq. (22).
    """
    p_v = rh * saturation_vapour_pressure(t_c)
    p_v = min(p_v, p * 0.99)  # prevent division by zero
    return 0.621945 * p_v / (p - p_v)


def relative_humidity_from_w(t_c: float, w: float, p: float = P_ATM) -> float:
    """Relative humidity [0..1] from temperature and humidity ratio w."""
    p_sat = saturation_vapour_pressure(t_c)
    if p_sat <= 0:
        return 1.0
    p_v = w * p / (0.621945 + w)
    rh = p_v / p_sat
    return max(0.0, min(1.0, rh))


def dewpoint_from_w(w: float, p: float = P_ATM) -> float:
    """Dewpoint temperature [°C] from humidity ratio w, via iterative inversion."""
    p_v = w * p / (0.621945 + w)
    if p_v <= 0:
        return -50.0
    # Initial guess via Magnus approximation
    t = math.log(p_v / 611.21) * 243.12 / (17.62 - math.log(p_v / 611.21))
    # Newton-Raphson for Buck (1981) — usually converges in 3–5 iterations
    for _ in range(20):
        p_sat = saturation_vapour_pressure(t)
        # dp_sat/dt approximated numerically
        eps = 0.01
        dp_dt = (saturation_vapour_pressure(t + eps) - p_sat) / eps
        if abs(dp_dt) < 1e-12:
            break
        f = p_sat - p_v
        t_new = t - f / dp_dt
        if abs(t_new - t) < 0.001:
            return t_new
        t = t_new
    return t


# ═══════════════════════════════════════════════════════════════════════════════════
# Hourly climate synthesis from monthly data
# ═══════════════════════════════════════════════════════════════════════════════════

def _days_in_month(m: int) -> int:
    """Number of days in month m (0=Jan..11=Dec), non-leap year."""
    return [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m]


def _day_of_year(m: int, day: int) -> int:
    """Day of year (1–365) for month m (0-based) and day (1-based)."""
    doy = day
    for p in range(m):
        doy += _days_in_month(p)
    return doy


@dataclass
class HourlyClimate:
    """Pre-computed 8760-hour climate vector.

    All arrays are indexed by hour of year (0–8759).
    """
    t_ext: List[float]         # [°C] outdoor dry-bulb temperature
    rh_ext: List[float]        # [0..1] outdoor relative humidity
    w_ext: List[float]         # [kg_v/kg_da] outdoor humidity ratio
    rad_north: List[float]     # [W/m²] direct + diffuse on north-facing plane
    rad_east: List[float]      # [W/m²]
    rad_south: List[float]     # [W/m²]
    rad_west: List[float]      # [W/m²]
    rad_horizontal: List[float]  # [W/m²]
    lat: float                 # site latitude [°N]
    lon: float                 # site longitude [°E]
    month_of_hour: List[int]   # month index 0–11 for each hour


def synthesise_hourly_climate(clim: E.Climate, diurnal_range: float = 8.0) -> HourlyClimate:
    """Synthesise 8760-hour climate profiles from monthly-mean climate data.

    Temperature: sinusoidal diurnal cycle peaking at 15:00 local time.
    Solar: Collares-Pereira-Rabl (1979) hourly disaggregation of monthly
           irradiation, applied per orientation.
    Humidity: constant daily mean RH (from monthly mean temperature and an
              estimated monthly dewpoint depression), or from sky_temp if available.

    ISO 52016-1 §6.4 permits synthesised hourly climate when TMY is unavailable.
    Accuracy is adequate for design-stage estimates; certification requires real
    hourly data.

    Parameters
    ----------
    clim : E.Climate
        Monthly-mean climate data (12-element arrays).
    diurnal_range : float
        Representative peak-to-mean diurnal temperature swing [K].  Default 8 K
        is typical for mid-latitude continental climates.

    Returns
    -------
    HourlyClimate with 8760-element arrays.
    """
    lat = getattr(clim, "lat", 50.0)
    lon = getattr(clim, "lon", 0.0)

    # Pre-allocate arrays
    n_hours = 8760
    t_ext = [0.0] * n_hours
    rh_ext = [0.0] * n_hours
    w_ext = [0.0] * n_hours
    rad_north = [0.0] * n_hours
    rad_east = [0.0] * n_hours
    rad_south = [0.0] * n_hours
    rad_west = [0.0] * n_hours
    rad_horizontal = [0.0] * n_hours
    month_of_hour = [0] * n_hours

    lat_rad = math.radians(lat)

    hr_idx = 0
    for m in range(12):
        ndays = _days_in_month(m)
        t_mean = clim.ext_temp[m]
        hours_month = ndays * 24

        # ── Collares-Pereira-Rabl parameters for this month ──────────────────────
        doy_rep = 15 + int(30.44 * m)  # representative mid-month day
        dec = math.radians(23.45 * math.sin(2 * math.pi * (284 + doy_rep) / 365.0))
        ws = math.acos(max(-1.0, min(1.0, -math.tan(lat_rad) * math.tan(dec))))
        a_cpr = 0.409 + 0.5016 * math.sin(ws - 1.047)
        b_cpr = 0.6609 - 0.4767 * math.sin(ws - 1.047)

        # CPR hourly fractions for a representative day
        cpr = [0.0] * 24
        rad_sum = 0.0
        for hr in range(24):
            omega = math.radians((hr - 12.0) * 15.0)
            cos_z = (math.sin(lat_rad) * math.sin(dec)
                     + math.cos(lat_rad) * math.cos(dec) * math.cos(omega))
            if cos_z <= 0.01:
                r = 0.0
            else:
                r = (math.pi / 24.0) * (a_cpr + b_cpr * math.cos(omega)) * (
                    (math.cos(omega) - math.cos(ws))
                    / (math.sin(ws) - ws * math.cos(ws) + 1e-10))
                r = max(0.0, r)
            cpr[hr] = r
            rad_sum += r

        # Monthly irradiation per orientation [kWh/(m²·month)]
        irr = {
            "north": clim.rad_north[m],
            "east": clim.rad_east[m],
            "south": clim.rad_south[m],
            "west": clim.rad_west[m],
            "horizontal": clim.rad_horizontal[m],
        }

        for day in range(ndays):
            doy = _day_of_year(m, day + 1)

            for hr in range(24):
                # Temperature: sinusoidal diurnal cycle, peak at 15:00
                t_ext[hr_idx] = t_mean + 0.5 * diurnal_range * math.sin(
                    math.pi * (hr - 6.0) / 12.0)

                # Solar: CPR fraction × (monthly total / days) converted to W/m²
                # monthly kWh/(m²·month) → average W/m² for the hour
                if rad_sum > 0:
                    for orient, key in [("north", "north"), ("east", "east"),
                                         ("south", "south"), ("west", "west"),
                                         ("horizontal", "horizontal")]:
                        # kWh/m²-month → W/m² for this hour
                        irr_wm2 = irr[key] * 1000.0 * cpr[hr] / (ndays * max(rad_sum, 0.01))
                        # Time zone correction: ensure solar noon is near local noon
                        # (longitude correction ≈ 4 min/degree, negligible at hourly resolution)
                        if key == "north":
                            rad_north[hr_idx] = irr_wm2
                        elif key == "east":
                            rad_east[hr_idx] = irr_wm2
                        elif key == "south":
                            rad_south[hr_idx] = irr_wm2
                        elif key == "west":
                            rad_west[hr_idx] = irr_wm2
                        elif key == "horizontal":
                            rad_horizontal[hr_idx] = irr_wm2

                # ── Humidity ─────────────────────────────────────────────────────
                # Estimate outdoor RH from a simple model:
                # We assume mean daily RH ~70% (typical outdoor) adjusted by
                # the diurnal temperature swing (RH rises at night when temp drops).
                # A more rigorous approach would use dewpoint temperature data.
                rh_mean = 0.70  # default outdoor mean RH
                # If sky_temp is available, we can estimate dewpoint from it
                # (sky temperature is correlated with atmospheric moisture).
                t_diff = t_ext[hr_idx] - t_mean
                # RH varies inversely with temperature over the diurnal cycle
                # (dewpoint ≈ constant over the day).
                rh_ext[hr_idx] = max(0.05, min(0.99, rh_mean * saturation_vapour_pressure(t_mean)
                                               / max(saturation_vapour_pressure(t_ext[hr_idx]), 1.0)))

                # Humidity ratio
                w_ext[hr_idx] = humidity_ratio(t_ext[hr_idx], rh_ext[hr_idx])

                month_of_hour[hr_idx] = m
                hr_idx += 1

    return HourlyClimate(
        t_ext=t_ext, rh_ext=rh_ext, w_ext=w_ext,
        rad_north=rad_north, rad_east=rad_east, rad_south=rad_south,
        rad_west=rad_west, rad_horizontal=rad_horizontal,
        lat=lat, lon=lon, month_of_hour=month_of_hour,
    )


def hourly_climate_from_epw(epw_path: str) -> Optional[HourlyClimate]:
    """Build an ``HourlyClimate`` from real TMY hourly data in an EPW file.

    Reads the EPW file via ``epw.parse_epw_hourly()``, then decomposes hourly
    GHI/DNI/DHI to five oriented surfaces (N, E, S, W, horizontal) using the
    isotropic-sky model (Duffie & Beckman §1.8) at each hour.  Temperature and
    humidity are taken directly from the EPW.

    ISO 52016-1 §6.4 favours real hourly climate data over synthesised diurnal
    profiles.  When the EPW file is available, this function produces the
    ``HourlyClimate``; otherwise ``synthesise_hourly_climate()`` is the fallback.

    Returns None if the EPW file cannot be parsed or contains no valid hours.
    """
    from . import epw as _epw

    raw = _epw.parse_epw_hourly(epw_path)
    if raw is None:
        return None

    lat = raw["lat"]
    lon = raw["lon"]
    tz = raw["tz"]
    t_ext = raw["t_ext"]
    rh_ext = raw["rh_ext"]
    w_ext = raw["w_ext"]
    ghi = raw["ghi"]
    dni = raw["dni"]
    dhi = raw["dhi"]
    month_of_hour = raw["month_of_hour"]

    n_hours = len(t_ext)
    lat_rad = math.radians(lat)

    rad_north = [0.0] * n_hours
    rad_east = [0.0] * n_hours
    rad_south = [0.0] * n_hours
    rad_west = [0.0] * n_hours
    rad_horizontal = [0.0] * n_hours

    # Ground albedo (standard for suburban/grass)
    ALBEDO = 0.2

    # Orientation definitions: {key: (tilt_rad, azimuth_rad)}
    # tilt = 90° = vertical wall; azimuth: 0 = south, pi/2 = west, pi = north, -pi/2 = east
    ORIENT = {
        "south": (math.radians(90.0), 0.0),
        "north": (math.radians(90.0), math.pi),
        "east": (math.radians(90.0), -math.pi / 2.0),
        "west": (math.radians(90.0), math.pi / 2.0),
        "horizontal": (0.0, 0.0),
    }

    # Days-per-month (non-leap — TMY uses 365 days / 8760 hours)
    _DOM = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]

    def doy_from_hour(h: int) -> int:
        """Day of year (1–365) for hour index h (0–8759)."""
        return h // 24 + 1

    for hr in range(n_hours):
        doy = doy_from_hour(hr)

        # ── Solar geometry (Spencer 1971, Duffie & Beckman §1.5–1.6) ──────────
        B = math.radians((doy - 1) * 360.0 / 365.0)

        # Equation of time [minutes] (Spencer 1971)
        eot = 229.2 * (0.000075 + 0.001868 * math.cos(B) - 0.032077 * math.sin(B)
                       - 0.014615 * math.cos(2.0 * B) - 0.04089 * math.sin(2.0 * B))

        # Solar declination [rad] (Spencer 1971)
        dec = (0.006918 - 0.399912 * math.cos(B) + 0.070257 * math.sin(B)
               - 0.006758 * math.cos(2.0 * B) + 0.000907 * math.sin(2.0 * B)
               - 0.002697 * math.cos(3.0 * B) + 0.00148 * math.sin(3.0 * B))

        # Local standard time midpoint of this hour.
        # EPW hour 1 = 00:00–01:00 → midpoint = 0.5 h. Hour 24 = 23:00–24:00 → 23.5 h.
        hour_of_day_epw = (hr % 24) + 1  # 1–24
        lst = hour_of_day_epw - 0.5      # midpoint local standard time

        # Solar time [hours] with longitude correction
        L_std = tz * 15.0               # standard meridian [°]
        solar_time = lst + (lon - L_std) / 15.0 + eot / 60.0

        # Hour angle [rad], positive afternoon
        omega = math.radians((solar_time - 12.0) * 15.0)

        # Solar zenith
        cos_z = (math.sin(lat_rad) * math.sin(dec)
                 + math.cos(lat_rad) * math.cos(dec) * math.cos(omega))
        cos_z_clamped = max(-1.0, min(1.0, cos_z))
        zenith = math.acos(cos_z_clamped)

        # Solar azimuth (Duffie & Beckman §1.6)
        sin_az = -math.cos(dec) * math.sin(omega) / max(math.sin(zenith), 1e-10)
        cos_az = ((math.sin(dec) - math.sin(lat_rad) * math.cos(zenith))
                  / max(math.cos(lat_rad) * math.sin(zenith), 1e-10))
        sin_az = max(-1.0, min(1.0, sin_az))
        cos_az = max(-1.0, min(1.0, cos_az))
        az_solar = math.atan2(sin_az, cos_az)  # rad, 0 = south, positive west

        # Conditions for sun-up
        sun_up = cos_z > 0.01

        # Direct beam on horizontal: DNI * cos(zenith) — physically this is the
        # beam component of GHI.  DHI is the diffuse component.
        beam_h = dni[hr] * cos_z if sun_up and dni[hr] > 0 else 0.0
        diffuse_h = dhi[hr]

        # ── Isotropic-sky decomposition per orientation ───────────────────────
        for orient_key, (tilt, az_surface) in ORIENT.items():
            # Azimuth difference: surface azimuth relative to solar azimuth
            # Convention: az_surface = 0 is south (which in Duffie & Beckman
            # corresponds to gamma = 0 when facing equator in northern hemisphere).
            #
            # The incidence angle θ for a tilted surface (Duffie & Beckman eq. 1.6.2):
            # cos θ = sin δ sin φ cos β
            #        - sin δ cos φ sin β cos γ
            #        + cos δ cos φ cos β cos ω
            #        + cos δ sin φ sin β cos γ cos ω
            #        + cos δ sin β sin γ sin ω
            #
            # where β = tilt, γ = surface azimuth (= 0 for south, π/2 for west, etc.)
            # and φ = lat, δ = dec, ω = hour angle.
            beta = tilt
            gamma = az_surface

            cos_theta = (math.sin(dec) * math.sin(lat_rad) * math.cos(beta)
                         - math.sin(dec) * math.cos(lat_rad) * math.sin(beta) * math.cos(gamma)
                         + math.cos(dec) * math.cos(lat_rad) * math.cos(beta) * math.cos(omega)
                         + math.cos(dec) * math.sin(lat_rad) * math.sin(beta) * math.cos(gamma) * math.cos(omega)
                         + math.cos(dec) * math.sin(beta) * math.sin(gamma) * math.sin(omega))

            # Beam on tilted surface: DNI * cos(θ).  Only positive when sun is
            # up and the surface faces the sun.
            beam_tilted = dni[hr] * max(0.0, cos_theta) if sun_up else 0.0

            # Isotropic diffuse on tilted surface: (1 + cos β)/2
            diff_tilted = diffuse_h * (1.0 + math.cos(beta)) / 2.0

            # Ground-reflected: GHI * albedo * (1 - cos β)/2
            ground = ghi[hr] * ALBEDO * (1.0 - math.cos(beta)) / 2.0

            total = max(0.0, beam_tilted + diff_tilted + ground)

            if orient_key == "north":
                rad_north[hr] = total
            elif orient_key == "east":
                rad_east[hr] = total
            elif orient_key == "south":
                rad_south[hr] = total
            elif orient_key == "west":
                rad_west[hr] = total
            elif orient_key == "horizontal":
                rad_horizontal[hr] = total

    return HourlyClimate(
        t_ext=t_ext,
        rh_ext=rh_ext,
        w_ext=w_ext,
        rad_north=rad_north,
        rad_east=rad_east,
        rad_south=rad_south,
        rad_west=rad_west,
        rad_horizontal=rad_horizontal,
        lat=lat,
        lon=lon,
        month_of_hour=month_of_hour,
    )


# ═══════════════════════════════════════════════════════════════════════════════════
# Internal gains scheduling
# ═══════════════════════════════════════════════════════════════════════════════════

def _hourly_internal_gain_fraction(month_of_hour: List[int], hour_of_day: int,
                                   day_of_month: int, month: int) -> float:
    """Return the fraction of the daily internal gain assigned to this hour.

    Uses ASHRAE residential weekday/weekend profiles.  Weekend = Saturday (day 6)
    and Sunday (day 0) in Python weekday() convention.
    """
    # Determine day of week (simplified: year starts on a Monday approximation)
    # This is a rough heuristic — for design-stage it's adequate.
    # We use doy modulo 7 for day-of-week.
    doy = _day_of_year(month, day_of_month)
    dow = doy % 7  # 0=Monday, ..., 5=Saturday, 6=Sunday  (nominal)
    is_weekend = dow >= 5
    fracs = _HOURLY_GAIN_FRAC_WE if is_weekend else _HOURLY_GAIN_FRAC_WD
    return fracs[hour_of_day]


# ═══════════════════════════════════════════════════════════════════════════════════
# MVHR bypass logic (ISO 52016-1 §6.4.7 free cooling)
# ═══════════════════════════════════════════════════════════════════════════════════

def _mvhr_bypass_active(t_ext: float, t_indoor: float, hrv_effective: float,
                        cooling_needed: bool) -> bool:
    """Determine whether MVHR bypass (free cooling) should be active.

    ISO 52016-1 §6.4.7: when cooling is needed and outdoor air is cooler than
    indoor but not frigid, bypass the heat exchanger to bring in cool outdoor
    air directly.  This provides free sensible cooling.

    Returns True when bypass is engaged (heat recovery turned off).
    """
    if hrv_effective <= 0:
        return False  # no MVHR to bypass
    if not cooling_needed:
        return False  # heating mode — keep heat recovery
    # Free cooling window: outdoor is cool enough to help but not so cold as to
    # cause discomfort (12–22 °C band) AND outdoor is cooler than indoor.
    if BYPASS_T_LOW <= t_ext <= BYPASS_T_HIGH and t_ext < t_indoor:
        return True
    return False


# ═══════════════════════════════════════════════════════════════════════════════════
# Hourly thermal + latent balance
# ═══════════════════════════════════════════════════════════════════════════════════

@dataclass
class HourlyResult:
    """Accumulated result of an 8760-hour simulation."""
    heating_sensible_kwh: float = 0.0
    cooling_sensible_kwh: float = 0.0
    cooling_latent_kwh: float = 0.0
    cooling_total_kwh: float = 0.0
    heating_sensible_kwh_by_month: List[float] = field(default_factory=lambda: [0.0]*12)
    cooling_sensible_kwh_by_month: List[float] = field(default_factory=lambda: [0.0]*12)
    cooling_latent_kwh_by_month: List[float] = field(default_factory=lambda: [0.0]*12)
    hours_over_25: int = 0
    total_hours: int = 0
    # Peak hourly latent cooling power [W] — for moisture-buffering validation.
    # Lower when moisture_buffer_mass_kg_per_m2 > 0 vs. 0 for the same building.
    max_hourly_latent_w: float = 0.0
    # External long-wave transmission loss (ISO 13790 §11.4.2 / PHPP Heating sheet
    # "LW radiativ" + "Korrektur LW konvektiv") accumulated over the year [kWh].
    # Mirrors the monthly engine's ``long_wave_losses_kwh`` so both methods report
    # consistent long-wave physics.
    long_wave_kwh: float = 0.0
    # Time series (8760 each) — only populated if requested
    t_indoor_ts: Optional[List[float]] = None
    rh_indoor_ts: Optional[List[float]] = None
    q_heat_ts: Optional[List[float]] = None
    q_cool_sens_ts: Optional[List[float]] = None
    q_cool_lat_ts: Optional[List[float]] = None


def run_hourly(b: E.Building, clim: E.Climate,
               collect_timeseries: bool = False) -> HourlyResult:
    """Run a full 8760-hour ISO 52016-1 hourly simulation.

    Thermal balance (lumped capacitance, ISO 52016-1 §6.4):
        C_m·dT_i/dt = H_T·(T_e−T_i) + H_V·(T_supply−T_i) + Q_solar + Q_int − Q_lw
    where T_supply = T_e (no MVHR) or T_e + η·(T_i−T_e) (with MVHR), and Q_lw is the
    external long-wave transmission correction (ISO 13790 §11.4.2 / PHPP "LW radiativ"
    + "Korrektur LW konvektiv") — the same conductances the monthly engine applies.

    Latent balance (simplified steady-state per hour):
        dehumidification_load = max(0, moisture_gains − max_removal_capacity)

    Parameters
    ----------
    b : E.Building
        Building model (same dataclass as monthly engine).
    clim : E.Climate
        Monthly-mean climate.  When ``clim.epw_file_path`` is set and points to a
        valid EPW TMY file, real hourly data is used; otherwise hourly profiles are
        synthesised from monthly means.
    collect_timeseries : bool
        If True, collect and return full 8760-hour time series.

    Returns
    -------
    HourlyResult with accumulated annual and monthly sensible/latent breakdowns.
    """
    # ── pre-compute building physics ──────────────────────────────────────────────
    tfa = max(b.treated_floor_area, 1.0)
    ht = E.h_t(b)
    hv = E.h_v(b)
    h_total = ht + hv
    c_m = b.spec_heat_capacity * tfa  # Wh/K

    # External long-wave transmission correction (ISO 13790 §11.4.2 / PHPP Heating
    # sheet "LW radiativ" + "Korrektur LW konvektiv").  Same month-independent
    # conductances the monthly engine applies via E._lw_transmission_conductances,
    # so monthly and hourly use consistent long-wave physics.  The sky temperature is
    # a monthly-mean quantity (the hourly climate synthesizer does not resolve an
    # hourly sky temp), so it is looked up per month.
    g_lw_sky, g_lw_air = E._lw_transmission_conductances(b)
    sky_temp_by_month = [E._sky_temp_for_month(clim, m) for m in range(12)]

    # Ventilation mass flow [kg/s] for latent calculations
    air_vol = b.air_volume()
    vol_flow_mech = air_vol * b.vent_design_ach / 3600.0  # m³/s
    vol_flow_infil = air_vol * b.n50 * b.infiltration_e / 3600.0  # m³/s

    # Setpoints
    t_heat = b.indoor_temp_heating
    t_cool = b.indoor_temp_cooling
    ig = b.internal_gains_cooling or b.internal_gains  # W/m², heat gain per m² TFA

    # MVHR parameters
    hrv_eta = min(max(b.hrv_effective, 0.0), 1.0)

    # Indoor humidity setpoint (50 % RH at cooling setpoint → w ≈ 0.010 kg_v/kg_da)
    w_indoor_set = humidity_ratio(t_cool, 0.50)

    # ── pre-compute per-window solar parameters ──────────────────────────────────
    # Each entry: (a_glass, g_eff, monthly_geo[12], f_sh_movable, orientation)
    # monthly_geo is the per-month geometric shading product (f_horizon·f_overhang·f_reveal).
    # When auto-shading is active, it varies by month; otherwise it's constant.
    window_params: List[Tuple[float, float, List[float], float, str]] = []
    for w in b.windows:
        a_glass = w.area * (1.0 - w.frame_fraction)
        g_eff = w.g_value * E.F_W  # total solar transmittance × angular factor
        if w._monthly_shading is not None and len(w._monthly_shading) == 12:
            monthly_geo = list(w._monthly_shading)  # auto-shading, already geometric-only
        else:
            f_sh_geo_const = w.shading_horizon * w.shading_overhang * w.shading_reveal
            monthly_geo = [f_sh_geo_const] * 12
        f_sh_movable = w.shading_factor
        window_params.append((a_glass, g_eff, monthly_geo, f_sh_movable, w.orientation))

    # ── pre-compute opaque solar parameters ──────────────────────────────────────
    opaque_solar_params: List[Tuple[float, float, float, str]] = []
    for c in b.opaque_components:
        if c.boundary == "exterior" and c.orientation:
            area_u = c.area * c.u_value
            abs_eff = c.absorptivity * E.R_SE
            opaque_solar_params.append((area_u, abs_eff, 0.0, c.orientation))

    # ── resolve hourly climate: real EPW TMY or synthesised from monthly means ───
    epw_path = getattr(clim, 'epw_file_path', None)
    hc = None
    if epw_path:
        hc = hourly_climate_from_epw(epw_path)
    if hc is None:
        hc = synthesise_hourly_climate(clim)

    # ── initial conditions ───────────────────────────────────────────────────────
    t_indoor = clim.ext_temp[0]  # start at January mean outdoor temperature
    w_indoor = hc.w_ext[0]       # start at outdoor humidity ratio (conservative)

    # Time series buffers (only if requested)
    ts_len = 8760
    t_indoor_ts = [0.0] * ts_len if collect_timeseries else None
    rh_indoor_ts = [0.0] * ts_len if collect_timeseries else None
    q_heat_ts = [0.0] * ts_len if collect_timeseries else None
    q_cool_sens_ts = [0.0] * ts_len if collect_timeseries else None
    q_cool_lat_ts = [0.0] * ts_len if collect_timeseries else None

    # Accumulators
    result = HourlyResult()
    total_hours = 8760
    result.total_hours = total_hours

    # ── hourly loop (8760 steps) ─────────────────────────────────────────────────
    for hr in range(total_hours):
        t_ext = hc.t_ext[hr]
        w_ext = hc.w_ext[hr]
        m = hc.month_of_hour[hr]

        # Day and hour indices for schedules
        # Compute day within month from the hour index
        days_before = sum(_days_in_month(p) for p in range(m))
        day_of_year = days_before + (hr - sum(_days_in_month(p) * 24 for p in range(m))) // 24 + 1
        day_of_month = (hr - sum(_days_in_month(p) * 24 for p in range(m))) // 24 + 1
        hour_of_day = hr % 24

        # ── solar gains (hourly, W) ───────────────────────────────────────────
        q_solar = 0.0
        # Window solar
        month_idx = hc.month_of_hour[hr]
        for a_glass, g_eff, monthly_geo, f_sh_movable, orient in window_params:
            irr_keys = {"north": hc.rad_north, "east": hc.rad_east,
                        "south": hc.rad_south, "west": hc.rad_west,
                        "horizontal": hc.rad_horizontal}
            i_wm2 = irr_keys.get(orient, [0.0]*8760)[hr]
            # Movable shading: daytime active, nighttime open
            sf = f_sh_movable if 7 <= hour_of_day <= 19 else 1.0
            f_sh_geo = monthly_geo[month_idx] if 0 <= month_idx < len(monthly_geo) else 1.0
            q_solar += a_glass * g_eff * f_sh_geo * sf * i_wm2

        # Opaque sol-air solar (roof colour, walls)
        for area_u, abs_eff, _, orient in opaque_solar_params:
            irr_keys = {"north": hc.rad_north, "east": hc.rad_east,
                        "south": hc.rad_south, "west": hc.rad_west,
                        "horizontal": hc.rad_horizontal}
            i_wm2 = irr_keys.get(orient, [0.0]*8760)[hr]
            q_solar += area_u * abs_eff * i_wm2

        # ── internal gains (hourly, W) ────────────────────────────────────────
        frac = _hourly_internal_gain_fraction(hc.month_of_hour, hour_of_day,
                                               day_of_month, m)
        q_int = ig * tfa * frac * 24.0  # W (frac × 24 gives hourly multiplier)

        # ── ventilation supply temperature with MVHR ──────────────────────────
        cooling_needed = t_indoor > t_cool
        bypass = _mvhr_bypass_active(t_ext, t_indoor, hrv_eta, cooling_needed)
        if bypass:
            t_supply = t_ext  # bypass heat exchanger entirely
            eta_eff = 0.0
        else:
            eta_eff = hrv_eta
            t_supply = t_ext + eta_eff * (t_indoor - t_ext)

        # ── sensible thermal balance (ISO 52016-1 §6.4, free-float ideal control) ─
        # Standard simplified hourly approach:
        #   1. Compute free-float temperature (no HVAC) for this hour.
        #   2. If T_free < T_heat: supply exactly enough heat to reach setpoint.
        #      Energy = C_m · (T_heat − T_free) [Wh].
        #   3. If T_free > T_cool: remove exactly enough sensible heat to reach setpoint.
        #      Energy = C_m · (T_free − T_cool) [Wh].
        #   4. Otherwise: no HVAC needed; T = T_free.
        #
        # This "ideal perfect control" model is the ISO 52016-1 §6.4.2 convention.
        # The C_m · ΔT energy genuinely goes into raising (or is extracted from) the
        # thermal mass; it is not an artifact.
        q_loss_trans = ht * (t_indoor - t_ext)     # W
        q_loss_vent = hv * (t_indoor - t_supply)   # W
        # Long-wave transmission correction: radiative loss to the cold sky vault
        # plus the convective correction (ISO 13790 §11.4.2 / PHPP "LW radiativ" +
        # "Korrektur LW konvektiv").  Sky temperature is the monthly-mean value.
        q_loss_lw = (g_lw_sky * (t_indoor - sky_temp_by_month[m])
                     + g_lw_air * (t_indoor - t_ext))  # W
        q_net_free_w = q_solar + q_int - q_loss_trans - q_loss_vent - q_loss_lw  # W
        dT_free = q_net_free_w / max(c_m, 1.0)                       # K/h
        t_free = t_indoor + dT_free

        q_heat_sens = 0.0
        q_cool_sens = 0.0

        if t_free < t_heat:
            # Heating needed: bring temperature up to setpoint
            q_heat_sens = c_m * (t_heat - t_free)  # Wh → equivalent W for 1 h step
            t_indoor = t_heat
        elif t_free > t_cool:
            # Sensible cooling needed: bring temperature down to setpoint
            q_cool_sens = c_m * (t_free - t_cool)  # Wh → equivalent W for 1 h step
            t_indoor = t_cool
        else:
            # Free-floating: no HVAC needed
            t_indoor = t_free

        # ── latent humidity balance (ISO 52016-1 Annex G moisture buffering) ──
        # Moisture gains [kg_v/s]:
        #   1. Occupancy: base rate scaled by TFA and hourly fraction
        #   2. Infiltration: outdoor air brings moisture in
        #   3. Mechanical ventilation: outdoor air brings moisture in
        moisture_gen = (_MOISTURE_BASE_RATE * tfa * frac * 24.0) / 3600.0  # kg_v/s

        # Infiltration moisture exchange
        rho_air = P_ATM / (R_AIR * (t_ext + 273.15))  # kg_da/m³ of outdoor air
        m_infil = vol_flow_infil * rho_air  # kg_da/s
        moisture_infil = m_infil * (w_ext - w_indoor)  # kg_v/s, positive = gain

        # Mechanical ventilation moisture exchange
        # With bypass: full outdoor humidity
        # With MVHR: enthalpy recovery (partial moisture transfer)
        if bypass:
            w_supply = w_ext
        else:
            # Sensible-only heat recovery (standard MVHR): no moisture recovery
            # Enthalpy exchangers recover moisture too, but most PH-certified
            # MVHR units are sensible-only.
            w_supply = w_ext

        m_mech = vol_flow_mech * rho_air  # kg_da/s
        moisture_mech = m_mech * (w_supply - w_indoor)  # kg_v/s

        # Total moisture balance [kg_v/s]
        moisture_net = moisture_gen + moisture_infil + moisture_mech

        # ── effective moisture mass (ISO 52016-1 Annex G) ──────────────────────
        # The zone's moisture capacity has two components:
        #   1. m_da_zone: the actual dry air mass in the zone [kg_da]
        #   2. m_buf:      moisture buffering from building materials [kg_da eq.]
        #
        # Materials (gypsum, wood, concrete) absorb/desorb moisture as indoor
        # humidity changes, effectively increasing the zone's moisture capacity.
        # When moisture_buffer_mass_kg_per_m2 = 0 (default), m_eff = m_da_zone
        # and the model reduces to the original steady-state air-only balance.
        rho_indoor = P_ATM / (R_AIR * (t_indoor + 273.15))
        m_da_zone = air_vol * rho_indoor  # kg_da, actual dry air mass
        m_buf = b.moisture_buffer_mass_kg_per_m2 * tfa  # kg_da eq. from materials
        m_eff = m_da_zone + m_buf  # kg_da eq., total effective moisture mass

        # Free-floating humidity evolution (before dehumidification).
        # ISO 52016-1 Annex G: dw_int/dt = moisture_net / m_eff.
        w_indoor_free = w_indoor + moisture_net * 3600.0 / m_eff

        # Dehumidification (latent cooling) when indoor humidity exceeds setpoint
        q_cool_lat = 0.0
        if w_indoor_free > w_indoor_set and cooling_needed:
            # The dehumidification coil removes moisture from the air fraction
            # only — it cannot directly extract moisture absorbed in materials.
            # However, the resulting change in w_indoor is distributed across
            # the total effective mass (air + buffer).
            #
            #   removal_rate = dw_excess · m_da_zone / dt     (air-side capacity)
            #   w_indoor_new  = w_free − removal_rate · dt / m_eff
            #
            # Without buffering (m_eff = m_da_zone): w reaches setpoint in one
            # hour — backward compatible with the original model.
            #
            # With buffering (m_eff > m_da_zone): the coil removes moisture at a
            # rate limited by the air fraction; w approaches setpoint
            # asymptotically over multiple hours.  The per-hour dehumidification
            # rate is lower, reducing peak latent loads (ISO 52016-1 Annex G).
            dw_excess = w_indoor_free - w_indoor_set  # kg_v/kg_da
            moisture_removal = dw_excess * m_da_zone / 3600.0  # kg_v/s, air-limited
            moisture_removal = max(0.0, moisture_removal)
            q_cool_lat = moisture_removal * H_FG  # W
            w_indoor = w_indoor_free - moisture_removal * 3600.0 / m_eff
        else:
            # Free-floating humidity: evolve naturally
            w_indoor = w_indoor_free

        # Clamp indoor humidity to physically plausible range
        w_indoor = max(0.001, min(0.030, w_indoor))

        # ── accumulate ────────────────────────────────────────────────────────
        q_heat_kwh = q_heat_sens / 1000.0   # W → kWh for this hour
        q_cool_sens_kwh = q_cool_sens / 1000.0
        q_cool_lat_kwh = q_cool_lat / 1000.0

        result.heating_sensible_kwh += q_heat_kwh
        result.cooling_sensible_kwh += q_cool_sens_kwh
        result.cooling_latent_kwh += q_cool_lat_kwh
        result.cooling_total_kwh += q_cool_sens_kwh + q_cool_lat_kwh
        result.long_wave_kwh += q_loss_lw / 1000.0  # W → kWh for this hour
        result.heating_sensible_kwh_by_month[m] += q_heat_kwh
        result.cooling_sensible_kwh_by_month[m] += q_cool_sens_kwh
        result.cooling_latent_kwh_by_month[m] += q_cool_lat_kwh

        # Track peak hourly latent power (for moisture-buffering validation)
        if q_cool_lat > result.max_hourly_latent_w:
            result.max_hourly_latent_w = q_cool_lat

        if t_indoor > 25.0:
            result.hours_over_25 += 1

        # Time series
        if collect_timeseries:
            t_indoor_ts[hr] = t_indoor
            rh_indoor_ts[hr] = relative_humidity_from_w(t_indoor, w_indoor)
            q_heat_ts[hr] = q_heat_sens
            q_cool_sens_ts[hr] = q_cool_sens
            q_cool_lat_ts[hr] = q_cool_lat

    # ── attach time series if requested ──────────────────────────────────────────
    if collect_timeseries:
        result.t_indoor_ts = t_indoor_ts
        result.rh_indoor_ts = rh_indoor_ts
        result.q_heat_ts = q_heat_ts
        result.q_cool_sens_ts = q_cool_sens_ts
        result.q_cool_lat_ts = q_cool_lat_ts

    return result


# ═══════════════════════════════════════════════════════════════════════════════════
# Public entry point — API-compatible with monthly engine
# ═══════════════════════════════════════════════════════════════════════════════════

def _hourly_model_limitations() -> List[str]:
    """Known modeling limits of the ISO 52016-1 hourly engine (engine_hourly.py).

    Deterministic, cache-friendly list an AI agent can act on. The hourly method
    resolves diurnal dynamics and latent cooling, but still makes these
    simplifications (ISO 52016-1 §6.4 lumped-capacitance hourly method).
    """
    return [
        "Single thermal zone only; no inter-zone coupling, buffer spaces, or zoning.",
        "Single-node lumped-capacitance thermal model (C_m·dT/dt), not a multi-node RC network or full 5R1C surface model.",
        "Hourly climate is synthesized from monthly means (sinusoidal temperature + Collares-Pereira-Rabl solar) unless a real EPW TMY file is supplied via Climate.epw_file_path.",
        "Latent cooling uses a simplified steady-state psychrometric balance per hour; MVHR is sensible-only (no moisture or enthalpy recovery).",
        "Shading factors are user inputs or simple overhang/reveal geometry, not derived from full site massing or neighboring obstruction.",
        "Ground coupling uses the same simplified ISO 13370 steady-state + fixed-attenuation model as the monthly engine.",
    ]


def calculate_hourly(b: E.Building, clim: E.Climate,
                     collect_timeseries: bool = False) -> dict:
    """Run the full 8760-hour ISO 52016-1 engine and return the same KPI dict
    shape as the monthly `engine.calculate()` for backward compatibility.

    Adds hourly-specific fields: sensible/latent cooling split, hourly overheating
    from actual simulated indoor temperatures.

    ISO 52016-1 hourly method (lumped capacitance, §6.4).

    Parameters
    ----------
    b : E.Building
    clim : E.Climate
    collect_timeseries : bool
        If True, include full 8760-element time series in the result.

    Returns
    -------
    dict with the same top-level keys as engine.calculate(), plus additional
    hourly-specific fields.
    """
    tfa = max(b.treated_floor_area, 1.0)

    # External long-wave transmission conductances (ISO 13790 §11.4.2 / PHPP
    # "LW radiativ" + "Korrektur LW konvektiv") — used for the monthly-series
    # report and the top-level conductance keys, matching the monthly engine.
    g_lw_sky, g_lw_air = E._lw_transmission_conductances(b)

    # Run the hourly simulation
    hr = run_hourly(b, clim, collect_timeseries=collect_timeseries)

    # ── compute monthly-series from hourly accumulators ───────────────────────────
    monthly = []
    for m in range(12):
        ndays = _days_in_month(m)
        # Compute monthly transmission and ventilation losses for reporting
        # (approximated from monthly method for consistency in output shape)
        t_e = clim.ext_temp[m]
        ht = E.h_t(b)
        hv = E.h_v(b)
        gt_h = 0.024 * (b.indoor_temp_heating - t_e) * ndays
        q_t = ht * gt_h
        q_v = hv * gt_h
        # Long-wave transmission loss for the month (ISO 13790 §11.4.2 / PHPP
        # "LW radiativ" + "Korrektur LW konvektiv") — reported for parity with the
        # monthly engine's monthly series.
        t_sky = E._sky_temp_for_month(clim, m)
        gt_sky = 0.024 * (b.indoor_temp_heating - t_sky) * ndays
        q_lw = g_lw_sky * gt_sky + g_lw_air * gt_h

        # Solar gains from the hourly sum
        q_s_month = 0.0
        # We approximate monthly solar from the hourly data by summing
        # the window + opaque contributions scaled from monthly irradiation
        q_s = E._solar_month(b, clim, m)
        q_op = E._opaque_solar_month(b, clim, m)
        q_i = b.internal_gains * tfa * ndays * 24 / 1000.0

        monthly.append({
            "month": E.MONTHS[m],
            "transmission_losses_kwh": round(q_t, 2),
            "ventilation_losses_kwh": round(q_v, 2),
            "long_wave_losses_kwh": round(q_lw, 2),
            "solar_gains_kwh": round(q_s + q_op, 2),
            "internal_gains_kwh": round(q_i, 2),
            "heating_demand_kwh": round(hr.heating_sensible_kwh_by_month[m], 2),
            "cooling_demand_kwh": round(hr.cooling_sensible_kwh_by_month[m]
                                        + hr.cooling_latent_kwh_by_month[m], 2),
            "cooling_sensible_kwh": round(hr.cooling_sensible_kwh_by_month[m], 2),
            "cooling_latent_kwh": round(hr.cooling_latent_kwh_by_month[m], 2),
        })

    # ── annual KPIs ──────────────────────────────────────────────────────────────
    annual_heat = hr.heating_sensible_kwh
    annual_cool_sensible = hr.cooling_sensible_kwh
    annual_cool_latent = hr.cooling_latent_kwh
    annual_cool_total = hr.cooling_total_kwh

    shd = annual_heat / tfa
    scd_sensible = annual_cool_sensible / tfa
    scd_latent = annual_cool_latent / tfa
    scd_total = annual_cool_total / tfa

    # Peak heating load (from monthly method design-day — hourly doesn't change this)
    h_total = E.h_t(b) + E.h_v(b)
    t_design = clim.heating_design_temp if clim.heating_design_temp is not None else min(clim.ext_temp)
    cold_m = min(range(12), key=lambda i: clim.ext_temp[i])
    design_solar_w = E._solar_month(b, clim, cold_m) * 1000.0 / (E.HOURS[cold_m])
    internal_w = b.internal_gains * tfa
    p_load_w = max(h_total * (b.indoor_temp_heating - t_design) - design_solar_w - internal_w, 0.0)
    heating_load = p_load_w / tfa

    # Overheating frequency from hourly simulation (% of hours > 25 °C)
    overheating = 100.0 * hr.hours_over_25 / max(hr.total_hours, 1)

    # PER (same simplified model as monthly engine, with MSO-T2/T3/T4/T5 support)
    pv_monthly, pv_annual_kwh, pv_gen_kwh_m2a = E._compute_monthly_pv(b, clim)
    st_monthly, st_annual_kwh, st_kwh_m2a = E._compute_solar_thermal_contribution(b, clim, tfa)
    dhw_aux = E._compute_dhw_auxiliary(b, tfa)
    dhw_net_kwh_m2a = max(b.dhw_demand + dhw_aux["total_dhw_losses_kwh_m2a"] - st_kwh_m2a, 0.0)
    per = E._primary_energy(b, shd, scd_total, dhw_net_kwh_m2a, pv_gen_kwh_m2a)

    # Certification
    heating_ok = shd <= E.HEATING_DEMAND_MAX or heating_load <= E.HEATING_LOAD_MAX
    cooling_ok = scd_total <= E.COOLING_DEMAND_MAX
    airtight_ok = b.n50 <= E.N50_MAX
    overheating_ok = overheating <= E.OVERHEATING_MAX_PCT
    demand_side_ok = heating_ok and cooling_ok and airtight_ok
    per_ok = per["per_demand_kwh_m2a"] <= E.PER_CLASSIC_MAX
    passive_house = demand_side_ok and per_ok

    result = {
        "treated_floor_area": tfa,
        "h_t_w_per_k": round(ht, 3),
        "h_v_w_per_k": round(hv, 3),
        "long_wave_conductance_sky_w_per_k": round(g_lw_sky, 3),
        "long_wave_conductance_air_w_per_k": round(g_lw_air, 3),
        "long_wave_losses_kwh": round(hr.long_wave_kwh, 1),
        "time_constant_h": round(b.spec_heat_capacity * tfa / max(h_total, 0.01), 1),
        "mean_envelope_u": round(E.mean_envelope_u(b), 4),
        "heating_demand_kwh": round(annual_heat, 1),
        "cooling_demand_kwh": round(annual_cool_total, 1),
        "specific_heating_demand_kwh_m2": round(shd, 2),
        "specific_cooling_demand_kwh_m2": round(scd_total, 2),
        "specific_cooling_sensible_kwh_m2": round(scd_sensible, 2),
        "specific_cooling_latent_kwh_m2": round(scd_latent, 2),
        "heating_load_w_m2": round(heating_load, 2),
        "overheating_frequency_pct": round(overheating, 1),
        "monthly": monthly,
        "primary_energy": per,
        "systems": {
            "pv_generation_kwh_m2a": round(pv_gen_kwh_m2a, 2),
            "pv_annual_kwh": round(pv_annual_kwh, 1),
            "pv_monthly_kwh": [round(v, 1) for v in pv_monthly],
            "solar_thermal_kwh_m2a": round(st_kwh_m2a, 2),
            "solar_thermal_annual_kwh": round(st_annual_kwh, 1),
            "solar_thermal_monthly_kwh": [round(v, 1) for v in st_monthly],
            "dhw_net_kwh_m2a": round(dhw_net_kwh_m2a, 2),
            "dhw_storage_loss_kwh_m2a": dhw_aux["storage_loss_kwh_m2a"],
            "dhw_circulation_loss_kwh_m2a": dhw_aux["circulation_loss_kwh_m2a"],
            "dhw_aux_losses_total_kwh_m2a": dhw_aux["total_dhw_losses_kwh_m2a"],
            "dhw_storage_ua_w_k": dhw_aux["ua_used_w_k"],
            "compact_unit_active": b.compact_unit is not None,
        },
        "model_limitations": _hourly_model_limitations(),
        "certification": {
            "heating_ok": heating_ok,
            "cooling_ok": cooling_ok,
            "airtightness_ok": airtight_ok,
            "overheating_ok": overheating_ok,
            "per_ok": per_ok,
            "per_class": per["per_class"],
            "passive_house_demand_side": demand_side_ok,
            "passive_house": passive_house,
            "note": "Design-stage estimate — not a certification. "
                    + ("Hourly profiles from EPW TMY file; "
                       if (getattr(clim, 'epw_file_path', None)
                           and os.path.exists(clim.epw_file_path))
                       else "Hourly profiles are synthesised from monthly means "
                            "(sinusoidal temperature + CPR solar disaggregation); ")
                    + "Latent cooling is a simplified psychrometric balance. "
                    + "Not certified PHPP outputs. See engine_hourly.py for derivation.",
        },
        # Hourly-specific metadata
        "method": "hourly",
        "hours_simulated": hr.total_hours,
        "cooling_latent_kwh": round(annual_cool_latent, 1),
        "cooling_sensible_kwh": round(annual_cool_sensible, 1),
        "max_hourly_latent_w": round(hr.max_hourly_latent_w, 1),
    }

    if collect_timeseries and hr.t_indoor_ts is not None:
        result["timeseries"] = {
            "t_indoor_c": [round(v, 2) for v in hr.t_indoor_ts],
            "rh_indoor": [round(v, 3) for v in (hr.rh_indoor_ts or [])],
        }

    return result
