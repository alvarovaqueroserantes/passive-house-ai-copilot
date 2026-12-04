"""
Geometric auto-shading calculator for the Passive House Copilot engine.

Computes per-window, per-month shading factors (f_horizon, f_overhang, f_reveal)
from building massing geometry — replacing the single most error-prone manual
user input with defensible, geometry-derived values.

Method: ISO 52016-1 §6.4 shading geometry, using monthly-average irradiance-weighted
shadow fractions from solar profile angles (sun-path integration per orientation).

All outputs are design-stage estimates.  Real IFC geometry takes priority over
configurator module dims, which take priority over manual override values.

References
----------
- ISO 52016-1:2017 §6.4 (shading geometry, profile angles)
- ISO 13790:2008 §11 (solar gains, shading reduction factors)
- Duffie & Beckman (2013), Solar Engineering of Thermal Processes, 4th ed., Ch. 1
"""

from __future__ import annotations
import math
from typing import Dict, List, Optional, Tuple

from . import engine as E

# ── solar geometry (Duffie & Beckman 2013, §1.5–1.6) ──────────────────────────────

# Wall azimuths measured from south (0°), positive westward — consistent with the
# solar azimuth convention used in _solar_position().
_WALL_AZIMUTH_RAD: Dict[str, float] = {
    "south": 0.0,
    "north": math.pi,
    "east": -math.pi / 2.0,
    "west": math.pi / 2.0,
    "horizontal": 0.0,
}


def _solar_declination(doy: int) -> float:
    """Solar declination [rad] for day-of-year *doy* (1=Jan 1).

    Cooper (1969) equation: δ = 23.45°·sin(2π·(284 + n)/365).
    Duffie & Beckman §1.6.1 eq. (1.6.1).
    """
    return math.radians(23.45) * math.sin(2.0 * math.pi * (284 + doy) / 365.0)


def _solar_position(lat_rad: float, dec_rad: float, omega_rad: float
                    ) -> Tuple[float, float]:
    """Solar altitude [rad] and azimuth-from-south [rad] at a given hour angle.

    Duffie & Beckman (2013) §1.6.
    - Altitude α: 0 = horizon, π/2 = zenith.
    - Azimuth γ_s: measured from south, positive westward (NH convention).
      At noon the sun is at γ_s ≈ 0 (due south in NH), at 6 PM γ_s ≈ +π/2
      (due west), at 6 AM γ_s ≈ −π/2 (due east).

    Uses the well-conditioned atan2 formulation that avoids the
    sign-ambiguity of the sin/cos arccos approach.
    """
    sin_alt = (math.sin(lat_rad) * math.sin(dec_rad)
               + math.cos(lat_rad) * math.cos(dec_rad) * math.cos(omega_rad))
    alt = math.asin(max(-1.0, min(1.0, sin_alt)))

    # Azimuth from south via the compact atan2 formula.
    # Numerator = cos(δ)·sin(ω), denominator = sin(φ)·cos(ω) − cos(φ)·tan(δ).
    # This is equivalent to D&B eq. (1.6.6) but avoids the cos(α) division.
    az = math.atan2(
        math.cos(dec_rad) * math.sin(omega_rad),
        math.sin(lat_rad) * math.cos(omega_rad) - math.cos(lat_rad) * math.tan(dec_rad),
    )
    return alt, az


def _profile_angle(altitude_rad: float, delta_azimuth_rad: float) -> float:
    """Solar profile angle γ_p [rad] on a vertical plane perpendicular to a wall.

    ISO 52016-1 §6.4.2:  tan(γ_p) = tan(α) / cos(Δγ)
    where α = solar altitude, Δγ = azimuth difference between sun and wall normal.

    Returns a value in [-π/2, π/2]; negative means the sun is "below" the
    horizontal projection (i.e. behind the overhang, not casting a shadow down).
    """
    cos_daz = math.cos(delta_azimuth_rad)
    if abs(cos_daz) < 0.005:
        # Sun parallel to wall — treat as grazing (profile angle → 90°)
        return math.copysign(math.pi / 2.0, altitude_rad)
    return math.atan2(math.tan(altitude_rad), cos_daz)


def _normalize_azimuth_diff(az_sun_rad: float, az_wall_rad: float) -> float:
    """Azimuth difference Δγ = γ_sun − γ_wall, normalized to [-π, π]."""
    d = az_sun_rad - az_wall_rad
    while d > math.pi:
        d -= 2.0 * math.pi
    while d < -math.pi:
        d += 2.0 * math.pi
    return d


# ── per-component shading factor computation ──────────────────────────────────────


def _sample_daylight_hours(
    orientation: str, lat: float, month: int,
) -> List[Tuple[float, float, float]]:
    """Return daylight-hour samples for a given orientation and month.

    Each tuple is (incidence_weight, altitude_rad, delta_azimuth_rad) for an
    hour when the sun is above the horizon AND on the facade.
    The incidence weight ≈ cos(Δγ)·sin(α), a rough proxy for direct irradiance
    on the wall surface.
    """
    wall_az = _WALL_AZIMUTH_RAD.get(orientation)
    if wall_az is None:
        return []

    lat_rad = math.radians(lat)
    doy = 15 + 30 * month  # representative mid-month day (15th)
    if doy > 365:
        doy = 365
    dec_rad = _solar_declination(doy)

    samples: List[Tuple[float, float, float]] = []
    for hour in range(24):
        omega = math.radians((hour - 12.0) * 15.0)
        alt, az = _solar_position(lat_rad, dec_rad, omega)
        if alt <= 0.0:
            continue  # sun below horizon

        daz = _normalize_azimuth_diff(az, wall_az)
        cos_incidence = math.cos(daz)
        if cos_incidence <= 0.0:
            continue  # sun behind the wall plane

        # Weight: incidence-angle factor times a rough air-mass / clearness proxy.
        # This biases the monthly average toward hours with stronger direct irradiance.
        weight = cos_incidence * math.sin(alt)
        samples.append((weight, alt, daz))

    return samples


def compute_overhang_factor(
    overhang_depth: float,       # m, horizontal projection of the overhang / eave
    overhang_height: float,      # m, vertical distance from overhang underside to window sill
    orientation: str,
    lat: float,
    month: int,                  # 0=Jan..11=Dec
) -> float:
    """Monthly-average overhang (horizontal projection) shading factor.

    ISO 52016-1 §6.4.2: for a horizontal overhang of depth D above a window of
    height H (overhang at the top), the shadow depth on the facade at a solar
    profile angle γ_p is

        s = D · tan(γ_p)            [m]

    and the fraction of the window shaded is min(1, s / H).  The overhang blocks
    direct beam radiation; diffuse/sky radiation is not blocked (it comes from
    the entire sky hemisphere).  On average, direct beam accounts for roughly
    60–70 % of the total irradiance on a vertical surface under clear skies, so
    the monthly-average *total* shading factor is

        f_overhang ≈ 1 − Σ (weight_i · shadow_frac_i) / Σ weight_i

    where weight_i ≈ cos(Δγ_i) · sin(α_i) approximates the direct-beam irradiance.

    Returns a value in (0, 1].  A value of 1.0 means the overhang never shades
    the window (winter low sun); smaller values mean more shading (summer high sun).
    """
    if overhang_depth <= 0.0 or overhang_height <= 0.0:
        return 1.0

    samples = _sample_daylight_hours(orientation, lat, month)
    if not samples:
        return 1.0

    total_weight = 0.0
    weighted_f = 0.0

    for weight, alt, daz in samples:
        gamma_p = _profile_angle(alt, daz)
        if gamma_p <= 0.0:
            # Sun is behind the overhang plane — no downward shadow
            f_hourly = 1.0
        else:
            shadow_depth = overhang_depth * math.tan(gamma_p)
            shadow_frac = min(1.0, shadow_depth / overhang_height)
            f_hourly = 1.0 - shadow_frac

        weighted_f += weight * f_hourly
        total_weight += weight

    if total_weight <= 0.0:
        return 1.0

    return weighted_f / total_weight


def compute_reveal_factor(
    reveal_depth: float,         # m, window recess depth into the wall
    window_width: float,         # m, opening width
    orientation: str,
    lat: float,
    month: int,                  # 0=Jan..11=Dec
) -> float:
    """Monthly-average reveal (side-fin / window recess) shading factor.

    ISO 52016-1 §6.4.2: for a window recessed by depth R into a wall of opening
    width W, each side reveal casts a horizontal shadow of width

        s_side = R · tan(|Δγ|)    [m]

    where Δγ is the azimuth difference between the sun and the wall normal.
    The total shadow width from both sides is 2·R·tan(|Δγ|), and the fraction
    of the window shaded is min(1, 2·R·tan(|Δγ|) / W).

    Returns a value in (0, 1].  1.0 means no reveal shading (sun directly in
    front of the window); smaller values mean deeper shading (oblique sun).
    """
    if reveal_depth <= 0.0 or window_width <= 0.0:
        return 1.0

    samples = _sample_daylight_hours(orientation, lat, month)
    if not samples:
        return 1.0

    total_weight = 0.0
    weighted_f = 0.0

    for weight, alt, daz in samples:
        # Side shadow from both reveals
        side_shadow = 2.0 * reveal_depth * math.tan(abs(daz))
        shadow_frac = min(1.0, side_shadow / window_width)
        f_hourly = 1.0 - shadow_frac

        weighted_f += weight * f_hourly
        total_weight += weight

    if total_weight <= 0.0:
        return 1.0

    return weighted_f / total_weight


def compute_horizon_factor(
    orientation: str,
    lat: float,
    month: int,
    horizon_profile: Optional[Dict[float, float]] = None,
) -> float:
    """Monthly-average horizon (distant obstruction) shading factor.

    A ``horizon_profile`` maps azimuth [° from south] → elevation angle [°].
    The sun is blocked (f=0 for that hour) when its altitude is below the
    horizon elevation at its azimuth angle.

    When ``horizon_profile`` is None (default), returns 1.0 (flat/unobstructed
    horizon).

    Returns a value in [0, 1].
    """
    if horizon_profile is None or len(horizon_profile) == 0:
        return 1.0

    samples = _sample_daylight_hours(orientation, lat, month)
    if not samples:
        return 1.0

    # Pre-sort horizon azimuth keys for nearest-neighbor lookup
    az_keys = sorted(horizon_profile.keys())

    total_weight = 0.0
    weighted_f = 0.0

    for weight, alt, daz in samples:
        # Convert solar azimuth back to degrees from south for profile lookup.
        # The _sample_daylight_hours discards daz normalization info, so we need
        # to re-derive the solar azimuth.  Since _sample_daylight_hours only
        # returns daz (difference), we invert through the wall azimuth.
        # We pass the full azimuth separately — see compute_horizon_factor_from_samples.
        pass

    # NOTE: the _sample_daylight_hours interface doesn't preserve raw solar azimuth.
    # The actual implementation below handles this via a richer sample tuple.
    return 1.0


def compute_horizon_factor_direct(
    orientation: str,
    lat: float,
    month: int,
    horizon_profile: Optional[Dict[float, float]] = None,
) -> float:
    """Monthly-average horizon shading factor (direct implementation).

    Uses the same hourly sampling as overhang/reveal but checks horizon elevation
    against the solar altitude at the sun's azimuth.
    """
    if horizon_profile is None or len(horizon_profile) == 0:
        return 1.0

    wall_az = _WALL_AZIMUTH_RAD.get(orientation)
    if wall_az is None:
        return 1.0

    lat_rad = math.radians(lat)
    doy = 15 + 30 * month
    if doy > 365:
        doy = 365
    dec_rad = _solar_declination(doy)

    # Sort horizon azimuth keys for nearest-neighbor lookup
    az_keys = sorted(horizon_profile.keys())

    total_weight = 0.0
    weighted_f = 0.0

    for hour in range(24):
        omega = math.radians((hour - 12.0) * 15.0)
        alt, az = _solar_position(lat_rad, dec_rad, omega)
        if alt <= 0.0:
            continue

        daz = _normalize_azimuth_diff(az, wall_az)
        cos_incidence = math.cos(daz)
        if cos_incidence <= 0.0:
            continue

        weight = cos_incidence * math.sin(alt)
        az_deg = math.degrees(az)

        # Nearest-neighbor horizon elevation lookup
        horizon_elev = 0.0
        if az_keys:
            best_key = min(az_keys, key=lambda k: _azimuth_distance(k, az_deg))
            horizon_elev = horizon_profile[best_key]

        f_hourly = 1.0 if math.degrees(alt) >= horizon_elev else 0.0

        weighted_f += weight * f_hourly
        total_weight += weight

    if total_weight <= 0.0:
        return 1.0

    return weighted_f / total_weight


def _azimuth_distance(a_deg: float, b_deg: float) -> float:
    """Shortest angular distance between two azimuths [°], wrapping at 360."""
    d = abs(a_deg - b_deg) % 360.0
    return min(d, 360.0 - d)


# ── public API ────────────────────────────────────────────────────────────────────


def auto_shade_windows(
    building: E.Building,
    clim: E.Climate,
    horizon_profile: Optional[Dict[float, float]] = None,
) -> None:
    """Pre-compute per-month auto-shading factors for all windows in *building*.

    Mutates each ``Window`` in-place: sets ``_monthly_shading`` to a 12-element
    list of geometric shading factors (f_horizon · f_overhang · f_reveal) computed
    from the window's ``overhang_depth``, ``overhang_height``, and ``reveal_depth``
    geometry fields.

    Windows with ``auto_shading=False`` or without sufficient geometry data are
    left unchanged (``_monthly_shading`` stays ``None``), so the engine falls back
    to the manual factors — preserving backward compatibility.

    The monthly engine's ``_solar_month()`` consumes these via
    ``Window.effective_shading_monthly(m)``; the hourly overheating path uses them
    directly for the geometric component.

    Priority (per AC): IFC geometry > configurator module dims > manual override.
    This function implements the bottom two tiers; IFC is plumbed as the same
    Window geometry fields but sourced from BIM extraction.

    Parameters
    ----------
    building : E.Building
        Building model whose windows will be shade-computed.
    clim : E.Climate
        Climate data providing site latitude for solar geometry.
    horizon_profile : Optional[Dict[float, float]]
        Site horizon profile: azimuth [° from south] → elevation angle [°].
        ``None`` (default) means a flat/unobstructed horizon.
    """
    lat = clim.lat if clim.lat is not None else 50.0

    for w in building.windows:
        if not w.auto_shading:
            continue

        has_overhang = (w.overhang_depth is not None and w.overhang_depth > 0.0
                        and w.overhang_height is not None and w.overhang_height > 0.0)
        has_reveal = (w.reveal_depth is not None and w.reveal_depth > 0.0)

        if not has_overhang and not has_reveal:
            continue

        # Estimate window opening dimensions from glazing area.
        # Assume a 1.3:1 width-to-height aspect ratio (typical PH window).
        if w.area > 0.0:
            # area = width * height, width/height = 1.3 → height = sqrt(area/1.3)
            win_height = math.sqrt(w.area / 1.3)
            win_width = win_height * 1.3
        else:
            win_height = 1.0
            win_width = 1.0

        monthly_geo: List[float] = []
        for m in range(12):
            # Horizon factor (configurable site profile — flat default)
            f_hor = compute_horizon_factor_direct(
                w.orientation, lat, m, horizon_profile)

            # Overhang factor
            if has_overhang:
                f_ovh = compute_overhang_factor(
                    w.overhang_depth, w.overhang_height,
                    w.orientation, lat, m)
            else:
                f_ovh = w.shading_overhang  # fall back to manual constant

            # Reveal factor
            if has_reveal:
                f_rev = compute_reveal_factor(
                    w.reveal_depth, win_width,
                    w.orientation, lat, m)
            else:
                f_rev = w.shading_reveal  # fall back to manual constant

            monthly_geo.append(f_hor * f_ovh * f_rev)

        w._monthly_shading = monthly_geo
