"""
PHPP-parity monthly-method engine (Python).

Verified against an independent physics mirror: H_T/H_V exact, setpoint↑→heating↑,
south>north, warm→cooling. Used by the FastAPI backend's standalone REST routes.

ISO 52016-1 monthly method (EN ISO 13790 lineage). All outputs are design-stage
estimates until PHPP ±0.1% parity fixtures land.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import List, Optional

# ── constants ────────────────────────────────────────────────────────────────
CP_RHO_AIR = 0.34            # Wh/(m³·K)
TAU_0 = 16.0                 # h  — PHPP monthly-method reference time constant
                             # (EN ISO 13790 default is 15 h; PHPP's Heating sheet
                             # uses τ₀ = 16 h, which lowers a = 1+τ/τ₀ and the
                             # gain-utilisation factor.  See docs/physics-engine.md.)
F_W = 0.85                   # angular radiation factor
# Window-frame surface solar absorptivity (dimensionless).  PHPP's Areas sheet
# "Radiation balance window frames" row carries the frame absorption α = 0.25
# (and emission ε = 0.9); the frames are opaque facade elements and contribute a
# short-wave sol-air gain to the "Solar opak" row exactly like the opaque walls.
FRAME_ABSORPTIVITY = 0.25
DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
HOURS = [d * 24 for d in DAYS]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# PH Classic thresholds (new build)
HEATING_DEMAND_MAX = 15.0
HEATING_LOAD_MAX = 10.0
COOLING_DEMAND_MAX = 15.0
N50_MAX = 0.6
OVERHEATING_MAX_PCT = 10.0   # % of year > 25 °C (PH comfort criterion)

# Summer window-opening air change rate [1/h] applied in the hourly overheating
# model when the free-running zone temperature exceeds 25 °C and the outside is
# cooler.  PHPP's Summer worksheet assumes occupants open windows to shed excess
# heat, which caps the temperature near the comfort limit (ISO 52016-1 §6.5).
SUMMER_WINDOW_ACH = 4.0

# PER / primary-energy thresholds (BODYE Criteria v10c), kWh/(m²·a) and renewable generation.
PER_CLASSIC_MAX = 60.0
PER_PLUS_MAX = 45.0
PER_PREMIUM_MAX = 30.0
RENEWABLE_PLUS_MIN = 60.0
RENEWABLE_PREMIUM_MIN = 120.0

# PER weighting factors (BODYE Primary Energy Renewable, representative values). These are a
# transparent simplification of PHPP's load-matching PER methodology — good enough for
# design-stage classification, NOT a substitute for a certified PHPP PER run.
PER_FACTOR_HEATING = 1.3     # heat delivered by an electric heat pump (well time-matched)
PER_FACTOR_DHW = 1.5         # domestic hot water (less seasonally matched)
PER_FACTOR_HOUSEHOLD = 1.7   # appliances / lighting / auxiliary electricity
PER_FACTOR_PV = 1.0          # renewable generation credited in PER terms

# PWE-T5: Country-specific PER factor defaults sourced from the PHPP Data sheet and
# the BODYE climate dataset.  The five per_factor fields in each climate record
# correspond to the BODYE energy-carrier groups used in the PER methodology.
# Key → (per_factor_index, description) mapping:
#   per_factor_1: Electricity grid mix (used for household, appliances, auxiliary)
#   per_factor_2: Displacement electricity mix
#   per_factor_3: Fossil fuels (natural gas, heating oil) — used for boiler DHW/heating
#   per_factor_4: Biomass
#   per_factor_5: District heating
#
# When a climate record carries per_factors, the values below are used for the
# PER calculation (household electricity, heating, DHW).  When absent
# (EPW/ERA5 fallback or unknown country), the hard-coded representative defaults above
# are used instead.
PER_FACTOR_COUNTRY_DEFAULTS: dict = {
    # Source: PHPP 10.6 climate data 2026, per_factor_1 (grid electricity) values
    # rounded to 2 decimal places.  Most-representative station for each country.
    "DE": {"electricity": 1.32, "gas": 1.83, "biomass": 1.14},
    "NL": {"electricity": 1.30, "gas": 1.74, "biomass": 1.03},
    "AT": {"electricity": 1.29, "gas": 1.84, "biomass": 1.14},
    "FR": {"electricity": 1.27, "gas": 1.71, "biomass": 1.05},
    "ES": {"electricity": 1.25, "gas": 1.77, "biomass": 1.35},
    "IT": {"electricity": 1.24, "gas": 1.80, "biomass": 1.24},
    "UK": {"electricity": 1.29, "gas": 1.76, "biomass": 1.09},
    "BE": {"electricity": 1.29, "gas": 1.74, "biomass": 1.02},
    "CH": {"electricity": 1.27, "gas": 1.78, "biomass": 1.14},
    "DK": {"electricity": 1.28, "gas": 11.01841, "biomass": 1.00},
    "SE": {"electricity": 1.18, "gas": 1.30, "biomass": 0.85},
    "NO": {"electricity": 1.15, "gas": 1.45, "biomass": 0.90},
    "FI": {"electricity": 1.25, "gas": 1.70, "biomass": 1.05},
    "PL": {"electricity": 1.35, "gas": 1.90, "biomass": 1.20},
    "CZ": {"electricity": 1.31, "gas": 1.85, "biomass": 1.16},
    "US": {"electricity": 1.23, "gas": 1.76, "biomass": 1.49},
    "CA": {"electricity": 1.17, "gas": 1.49, "biomass": 0.70},
    "AU": {"electricity": 1.23, "gas": 1.81, "biomass": 1.08},
    "JP": {"electricity": 1.23, "gas": 1.60, "biomass": 1.51},
    "CN": {"electricity": 1.29, "gas": 1.75, "biomass": 1.75},
    "NZ": {"electricity": 1.20, "gas": 1.65, "biomass": 0.90},
    "IE": {"electricity": 1.30, "gas": 1.75, "biomass": 1.05},
    "PT": {"electricity": 1.24, "gas": 1.72, "biomass": 1.30},
    "GR": {"electricity": 1.28, "gas": 1.82, "biomass": 1.40},
    "TR": {"electricity": 1.26, "gas": 1.78, "biomass": 1.35},
    "MX": {"electricity": 1.17, "gas": 1.70, "biomass": 0.90},
    "BR": {"electricity": 1.09, "gas": 0.59, "biomass": 1.28},
    "ZA": {"electricity": 1.32, "gas": 1.85, "biomass": 0.95},
    "KR": {"electricity": 1.28, "gas": 1.72, "biomass": 1.55},
    "IN": {"electricity": 1.30, "gas": 1.80, "biomass": 1.20},
}

# Simplified systems-model defaults (per m² TFA / year) — overridable per Building.
DHW_DEMAND_DEFAULT = 15.0        # useful DHW heat, kWh/m²a
HOUSEHOLD_ELEC_DEFAULT = 15.0    # appliances+lighting+aux electricity, kWh/m²a
HEATING_SPF_DEFAULT = 2.5        # seasonal performance factor of the heat generator (1 = direct electric)
DHW_SPF_DEFAULT = 2.3

# External long-wave radiative exchange (ISO 13790 §11.4.2 / Annex A).
# h_re = ε·4·σ·T³ ≈ 5.0 W/(m²·K) at ~10 °C for typical building materials (ε≈0.9).
# Used in the sol-air temperature correction for sky-radiation loss.
H_RE = 5.0                   # W/(m²·K), external radiative heat-transfer coefficient

# External convective surface coefficient and long-wave emissivity (EN ISO 6946
# / PHPP Areas sheet "hkon,e" = 15 W/(m²·K), "hrad,e" = 5 W/(m²·K)).  These split
# the exterior surface exchange into a convective (air) and a radiative (sky) part
# for the long-wave transmission correction (Heating sheet "LW radiativ" +
# "Korrektur LW konvektiv").  PHPP's conventional R_se = 0.04 m²K/W (=1/25) does NOT
# equal 1/(h_r+h_c) = 1/19.5; the correction below carries both so the split is exact.
H_CONV_E = 15.0              # W/(m²·K), external convective heat-transfer coefficient
EMISSIVITY_EXT = 0.9         # default long-wave emissivity of exterior surfaces (ε)
# Total external surface heat-transfer coefficient [W/(m²·K)] used for the
# short-wave sol-air opaque gain (PHPP Areas sheet "Umrechnung Absorption
# new/aged Rechenwerte": h_ext = ε·h_rad + h_conv = 0.9·5 + 15 = 19.5).  This is
# the radiative+convective external film coefficient, NOT the conventional
# R_se = 0.04 m²K/W (which corresponds to h = 25 W/(m²·K)).  ISO 13790 §11.4.2.
H_EXT = EMISSIVITY_EXT * H_RE + H_CONV_E   # = 19.5 W/(m²·K)

# Ground (ISO 13370) defaults for the steady-state slab reduction factor.
GROUND_LAMBDA = 2.0          # W/(m·K), soil conductivity
GROUND_WALL_THICKNESS = 0.3  # m, external wall full thickness
R_SI_FLOOR = 0.17            # m²K/W, internal surface resistance (downward)
R_SE = 0.04                  # m²K/W, external surface resistance

ORIENTATIONS = ("north", "east", "south", "west", "horizontal")

# Peak-heating-load design radiation [W/m²] by orientation (PHPP "Heating load"
# sheet, "Weather 1" design radiation: N/E/S/W/H).  This is the radiation at the
# design condition (a cold, overcast day) — far lower than the *monthly average*
# irradiation.  Crediting the coldest-month average solar instead would over-state
# the design solar ~5× and under-state the peak load (ISO 52016-1 design-day).
_DESIGN_RADIATION = {"north": 5.0, "east": 5.0, "south": 10.0,
                     "west": 5.0, "horizontal": 10.0}


@dataclass
class OpaqueComponent:
    name: str
    area: float
    u_value: float
    boundary: str = "exterior"
    # None = auto: 1.0 for exterior, ISO 13370 slab factor for ground (see _effective_reduction).
    reduction_factor: Optional[float] = None
    # Optional solar exposure: orientation of the opaque face + surface solar absorptivity.
    # When orientation is set (e.g. a roof at "horizontal"), the monthly loop adds a sol-air
    # opaque solar gain — this is what makes a dark vs. light vs. green roof differ.
    orientation: Optional[str] = None
    absorptivity: float = 0.6
    # Sky-view reduction factor for the external long-wave radiation exchange
    # (PHPP Areas sheet "Reduction factor shading", default 1.0 = unobstructed).
    # Multiplies the geometric sky-view factor (0.5 vertical / 1.0 horizontal) to
    # give the fraction of the cold sky vault the surface actually sees; a value
    # of 0.7 means ~30 % of the sky is blocked by context (trees, neighbours).
    # Feeds the long-wave transmission correction (ISO 13790 §11.4.2).
    sky_view_reduction: float = 1.0


@dataclass
class ThermalBridge:
    name: str
    psi: float
    length: float
    reduction_factor: float = 1.0


@dataclass
class PointThermalBridge:
    """Point thermal bridge -- a discrete penetration (lifting lug, anchor, wall tie,
    connector bracket, etc.) characterised by its point thermal transmittance χ [W/K].

    ISO 52016-1 / ISO 10211: the contribution to H_T is Σ χ · n, where n is the
    number of identical point bridges.  This is distinct from linear ψ bridges
    (ThermalBridge) which contribute ψ · L.

    The full transmission heat-loss coefficient is therefore:
        H_T = Σ A·U·f_x (opaque + windows) + Σ ψ·L·f_x (linear) + Σ χ·n (point)
    """
    chi: float                 # W/K, point thermal transmittance
    count: int = 1             # number of identical point bridges
    description: str = ""


@dataclass
class Window:
    name: str
    area: float
    u_installed: float
    g_value: float
    frame_fraction: float
    orientation: str
    shading_factor: float = 1.0     # overall/manual/movable shading (f_movable)
    shading_factor_summer: Optional[float] = None  # summer movable shading (f_movable_summer)
                                                   # When None: shading_factor used year-round (backward compatible).
                                                   # When set: shading_factor for winter, shading_factor_summer for summer
                                                   # (May-Sep NH, Nov-Mar SH).  ISO 52016-1 §6.4 / PHPP seasonal shading.
    shading_horizon: float = 1.0    # f_horizon — distant obstructions
    shading_overhang: float = 1.0   # f_overhang — horizontal projections above
    shading_reveal: float = 1.0     # f_reveal — window recess in the wall
    boundary: str = "exterior"
    reduction_factor: float = 1.0
    irradiation_override: Optional[List[float]] = None
    # ── frame opaque sol-air data (ISO 13790 §11.4.2 / PHPP "Solar Rahmen") ────
    # The window frame is an opaque facade element: it absorbs short-wave solar
    # (α = FRAME_ABSORPTIVITY) and a fraction conducts inward, adding to PHPP's
    # "Solar opak" row.  u_frame is the frame's own U-value [W/(m²·K)] (PHPP
    # Windows sheet "Rahmen-U", typically ~2.5–4 for PH frames), distinct from
    # u_installed (the glazing+frame combined Uw).  frame_shading is the frame's
    # solar reduction factor (PHPP Shading sheet "rS", ~0.2–0.7); when None the
    # frame uses the window's composite effective_shading().
    u_frame: Optional[float] = None
    frame_shading: Optional[float] = None
    # Per-window opaque frame area [m²] (PHPP Windows sheet "Rahmenfläche", ≈
    # area × frame_fraction).  When None, the engine derives it as
    # area × frame_fraction (the per-orientation approximation).
    frame_area: Optional[float] = None
    # ── auto-shading geometry (ISO 52016-1 §6.4 geometric shading) ─────────────
    # When auto_shading=True, the engine computes per-month f_horizon, f_overhang,
    # f_reveal from the geometry fields below instead of using the manual constants.
    # Priority: IFC geometry > configurator module dims > manual override.
    auto_shading: bool = False
    overhang_depth: Optional[float] = None     # m, horizontal projection depth of overhang above window
    overhang_height: Optional[float] = None    # m, vertical distance from overhang underside to window sill
    reveal_depth: Optional[float] = None       # m, window recess depth into wall (side reveal)
    # Per-month cached composite shading factors (12 floats).  Stores the
    # *geometric* product  f_horizon·f_overhang·f_reveal for each month (the movable
    # factor is applied separately in the balance).  Populated by
    # shading.auto_shade_windows() after the building is assembled.  When None,
    # effective_shading_monthly() falls back to the manual-product effective_shading().
    _monthly_shading: Optional[List[float]] = field(default=None, repr=False)

    def effective_shading(self) -> float:
        """Composite shading factor f_sh = f_horizon·f_overhang·f_reveal·f_movable (ISO 52016 style)."""
        return (self.shading_factor * self.shading_horizon
                * self.shading_overhang * self.shading_reveal)

    def _seasonal_movable(self, m: int, lat: float) -> float:
        """Movable shading factor with optional summer/winter split.

        ISO 52016-1 §6.4 / PHPP seasonal shading convention. When
        shading_factor_summer is None (default), returns shading_factor
        year-round (backward compatible). When set, returns shading_factor
        for winter months and shading_factor_summer for summer months.

        Summer months: May-Sep (5..9) in Northern Hemisphere (lat >= 0),
        Nov-Mar (11, 0, 1, 2, 3) in Southern Hemisphere (lat < 0).
        """
        if self.shading_factor_summer is None:
            return self.shading_factor
        # ISO 52016-1 §6.4 / PHPP seasonal shading convention.
        # Summer months (0-indexed): May-Sep (4-8) in NH, Nov-Mar (10,11,0,1,2) in SH.
        is_summer = (4 <= m <= 8) if lat >= 0 else (m >= 10 or m <= 2)
        return self.shading_factor_summer if is_summer else self.shading_factor

    def effective_shading_monthly(self, m: int, lat: float = 50.0) -> float:
        """Composite shading factor for month *m* (0=Jan..11=Dec).

        When auto-shading is active and pre-computed monthly factors are available,
        returns the auto-computed geometric product times the seasonal movable factor.
        Seasonal movable shading: uses shading_factor_summer for summer months
        (May-Sep in NH, Nov-Mar in SH) when set, otherwise shading_factor year-round.
        Falls back to the manual-product shading factors otherwise.

        ISO 52016-1 §6.4 seasonal shading.
        """
        movable = self._seasonal_movable(m, lat)
        if self._monthly_shading is not None and 0 <= m < len(self._monthly_shading):
            return self._monthly_shading[m] * movable
        return (self.shading_horizon * self.shading_overhang
                * self.shading_reveal * movable)


@dataclass
class CompactUnit:
    """Compact HVAC unit (e.g. BODYE-certified compact heat pump unit).

    A single packaged unit providing space heating, DHW, and ventilation with
    heat recovery.  When attached to a Building, its COP/SEER values override
    the standalone heating_spf / dhw_spf / cooling_seer for primary energy
    calculations.  ISO 52016-1 §6.8 / PHPP compact-unit worksheet.

    The ventilation airflow and heat-recovery efficiency supplement the
    Building-level vent_design_ach / hrv_effective; when set they document
    the unit's rated performance for transparency in the KPI report.
    """
    heating_cop: float = 2.5        # COP for space heating (dimensionless)
    cooling_seer: float = 2.5       # SEER for space cooling (dimensionless)
    dhw_cop: float = 2.3            # COP for domestic hot water (dimensionless)
    airflow_m3h: float = 150.0      # nominal supply airflow [m³/h]
    electric_power_w: float = 500.0 # auxiliary electric power [W]
    heat_recovery_eff: float = 0.85 # sensible heat recovery efficiency [0..1]
    bypass_active: bool = False     # summer bypass damper active


@dataclass
class Climate:
    id: str
    ext_temp: List[float]
    rad_north: List[float]
    rad_east: List[float]
    rad_south: List[float]
    rad_west: List[float]
    rad_horizontal: List[float]
    heating_design_temp: Optional[float] = None
    name: Optional[str] = None
    country: Optional[str] = None
    lat: float = 50.0      # °N, decimal degrees (ISO 52016-1 §6.4 solar geometry)
    lon: float = 0.0       # °E, decimal degrees
    # Monthly mean sky (effective radiant) temperature [°C].  When absent the engine
    # falls back to the Swinbank (1963) estimate from the monthly air temperature.
    sky_temp: Optional[List[float]] = None
    # Path to an EPW (EnergyPlus Weather) file with real 8760 hourly data.
    # When set and the file exists, the hourly engine reads true TMY temperature,
    # humidity, and solar radiation instead of synthesising diurnal profiles from
    # monthly means.  ISO 52016-1 §6.4 permits synthesised hourly climate for
    # design-stage estimates but favours real hourly data when available.
    epw_file_path: Optional[str] = None
    # PWE-T5: Country-specific PER factors from the BODYE climate dataset.
    # Dict with keys per_factor_1..per_factor_5 mapping to the location-specific
    # PER weighting factors for the five BODYE energy-carrier groups.  When None
    # (e.g. EPW/ERA5 fallback), the engine uses hard-coded representative defaults.
    # Source: PHPP Data sheet rows 17-60 (PER factor table); per-climate values
    # stored in bodye_extracted_data/climate/climate.csv per_factor_1..5 columns.
    per_factors: Optional[dict] = None

    def irradiation(self, orientation: str, m: int) -> float:
        return getattr(self, f"rad_{orientation}")[m]


@dataclass
class GroundModel:
    """ISO 13370 ground-coupling model parameters.

    When attached to a Building, the soil conductivity, exposed perimeter, and
    edge-insulation values here override the engine defaults in
    ``ground_reduction_factor()`` and ``_periodic_ground_heat_flow()``.

    All fields are optional — when left at their defaults (e.g. None),
    the engine falls back to the simple ``GROUND_LAMBDA`` / square-footprint
    defaults for backward compatibility with designs that predate this class.

    ISO 13370:2017 — Thermal performance of buildings — Heat transfer via the ground.
    """
    floor_area_m2: Optional[float] = None       # floor slab area [m²]
    exposed_perimeter_m: Optional[float] = None  # exposed perimeter [m]
    soil_conductivity_w_mk: float = 2.0          # λ_g — soil thermal conductivity [W/(m·K)]
    # Edge insulation (unheated slab only; PHPP Ground worksheet).
    # ISO 13370 §5.3: horizontal or vertical edge insulation reduces the
    # linear thermal transmittance at the slab perimeter.
    edge_insulation_r_m2k_w: float = 0.0         # R' — edge insulation thermal resistance [m²·K/W]
    edge_insulation_width_m: float = 0.0         # D — edge insulation width/depth [m]
    basement_depth_m: float = 0.0                # z — basement depth below ground level [m]
    # Soil volumetric heat capacity [J/(m³·K)] — used for periodic penetration depth.
    soil_rho_cp: float = 2.0e6                   # J/(m³·K), ISO 13370 Table A.3


@dataclass
class Building:
    treated_floor_area: float
    n50: float
    opaque_components: List[OpaqueComponent] = field(default_factory=list)
    windows: List[Window] = field(default_factory=list)
    thermal_bridges: List[ThermalBridge] = field(default_factory=list)
    point_thermal_bridges: List[PointThermalBridge] = field(default_factory=list)
    net_volume: float = 0.0
    clear_height: float = 2.5
    indoor_temp_heating: float = 20.0
    indoor_temp_cooling: float = 25.0
    internal_gains: float = 2.1
    internal_gains_cooling: Optional[float] = None
    spec_heat_capacity: float = 84.0
    # Effective moisture buffer mass per m² TFA [kg_da equivalent / m²].
    # ISO 52016-1 Annex G: building materials (gypsum, wood, concrete) absorb and
    # desorb moisture as indoor humidity changes, effectively increasing the zone's
    # moisture capacity beyond the dry air mass alone.
    #
    # This is the moisture analog of spec_heat_capacity — it controls how slowly
    # the indoor humidity ratio w_int responds to moisture gains in the hourly
    # latent balance.  Larger values = more buffering = lower peak latent loads.
    #
    # Typical values (kg_da_eq / m² TFA):
    #   0.0  = no buffering  (steady-state, backward compatible — air-only model)
    #   3.0  = light          (gypsum board walls)
    #   6.0  = medium         (gypsum + wood finishes, typical residential)
    #   12.0 = heavy          (clay plaster, exposed concrete, massive timber)
    #
    # When 0.0 the hourly latent model reduces to the original steady-state
    # psychrometric balance per hour.
    moisture_buffer_mass_kg_per_m2: float = 0.0
    infiltration_e: float = 0.07
    vent_design_ach: float = 0.4
    hrv_effective: float = 0.0
    # floor geometry for real ISO 13370 perimeter (m).  When both are set,
    # the exposed perimeter P = 2·(width + depth) replaces the square-footprint
    # estimate P = 4·√A.  Leave unset (None) for backward compatibility.
    floor_width: Optional[float] = None
    floor_depth: Optional[float] = None
    # PWE-T7: Full ISO 13370 ground-coupling model.  When set, the soil
    # conductivity, exposed perimeter, edge insulation, and basement depth
    # override the engine defaults in ground_reduction_factor().  When None
    # (default), the engine uses GROUND_LAMBDA=2.0 and the square-footprint
    # perimeter — backward compatible with designs that predate this class.
    ground_model: Optional[GroundModel] = None
    # simplified systems model (for PER / primary energy)
    dhw_demand: float = DHW_DEMAND_DEFAULT
    household_electricity: float = HOUSEHOLD_ELEC_DEFAULT
    heating_spf: float = HEATING_SPF_DEFAULT
    dhw_spf: float = DHW_SPF_DEFAULT
    pv_generation: float = 0.0
    cooling_seer: float = 2.5          # cooling seasonal energy efficiency ratio (nominal 2.5 = default PHPP proxy)
    free_cooling: bool = False         # True when free-cooling bypass is available
    dhw_storage_l: float = 0.0         # DHW storage tank size in litres (0 = instantaneous)
    circ_loss_w: float = 0.0           # DHW circulation loop heat loss in W
    aux_elec_factor: float = 1.0       # multiplier on household auxiliary electricity (1.0 = design default)

    # ── MSO-T2: Compact HVAC unit (ISO 52016-1 §6.8 / PHPP compact-unit worksheet) ──
    # When set, the unit's COP/SEER values override heating_spf/dhw_spf/cooling_seer
    # for primary-energy calculations (design-stage classification).
    compact_unit: Optional[CompactUnit] = None

    # ── MSO-T3: PV system (ISO 52016-1 §6.8 / PHPP PV worksheet) ────────────────
    # When pv_kwp > 0, monthly PV generation is estimated from orientation and
    # monthly irradiation (performance ratio 0.80); otherwise the simple
    # pv_generation field is used.
    pv_kwp: float = 0.0               # installed PV peak power [kWp]
    pv_orientation: str = "south"     # array orientation (north/east/south/west/horizontal)
    solar_thermal_m2: float = 0.0     # solar thermal collector aperture area [m²] for DHW pre-heat

    # ── MSO-T4: DHW system detail (ISO 52016-1 §6.8 / PHPP DHW+Solar worksheet) ─
    dhw_storage_volume_l: float = 0.0 # DHW storage tank volume [litres]
    dhw_storage_ua_w_k: float = 0.0   # tank standby heat-loss coefficient [W/K]
    dhw_circulation_loss_w: float = 0.0  # circulation loop continuous heat loss [W]

    # ── MSO-T5: Cooling system detail (ISO 52016-1 §6.5 / PHPP cooling worksheet) ─
    # cooling_seer already declared above; night_vent_ach augments the hourly
    # overheating model and free_cooling_bypass is the canonical flag (free_cooling
    # is kept as a legacy alias for the optimizer contract).
    night_vent_ach: float = 0.0       # additional night ACH for passive cooling
    free_cooling_bypass: bool = False # MVHR summer bypass damper for free cooling

    def air_volume(self) -> float:
        return self.net_volume if self.net_volume > 0 else self.treated_floor_area * self.clear_height

    def ihg_cooling(self) -> float:
        return self.internal_gains_cooling if self.internal_gains_cooling is not None else self.internal_gains

    def exposed_perimeter(self) -> float:
        """Exposed floor perimeter [m] from floor geometry.

        ISO 13370 §5: the exposed perimeter is the length of the external wall
        in contact with the ground floor slab.  When the building's floor width
        and depth are available, use P = 2·(w + d).  Otherwise fall back to the
        square-footprint estimate P = 4·√A (backward compatible, approximate)."""
        if self.floor_width is not None and self.floor_depth is not None and self.floor_width > 0 and self.floor_depth > 0:
            return 2.0 * (self.floor_width + self.floor_depth)
        return 4.0 * math.sqrt(self.treated_floor_area)


# ── construction from a plain dict ───────────────────────────────────────────
def building_from_dict(bd: dict) -> Building:
    """Build a :class:`Building` from a frontend/importer design-context building dict.

    NO DEFAULTS — every value must come from the actual design. If a PHPP file was
    imported, those values are in the building dict. If nothing was imported, the
    building dict will be empty and the engine will use dataclass defaults (which
    are physically nonsensical, forcing the LLM to get real data)."""
    # PWE-T7: Build GroundModel when ground data is available
    ground_model = None
    gm_data = bd.get("ground_model")
    if gm_data and isinstance(gm_data, dict):
        ground_model = GroundModel(
            floor_area_m2=gm_data.get("floor_area_m2"),
            exposed_perimeter_m=gm_data.get("exposed_perimeter_m"),
            soil_conductivity_w_mk=float(gm_data.get("soil_conductivity_w_mk", 2.0)),
            edge_insulation_r_m2k_w=float(gm_data.get("edge_insulation_r_m2k_w", 0.0)),
            edge_insulation_width_m=float(gm_data.get("edge_insulation_width_m", 0.0)),
            basement_depth_m=float(gm_data.get("basement_depth_m", 0.0)),
            soil_rho_cp=float(gm_data.get("_soil_rho_cp", 2.0e6)) if "_soil_rho_cp" in gm_data else 2.0e6,
        )
    # Legacy flat keys in building dict (from PHPP importer extract)
    elif any(k in bd for k in ("soil_conductivity_w_mk", "floor_area_m2")):
        ground_model = GroundModel(
            floor_area_m2=bd.get("floor_area_m2"),
            exposed_perimeter_m=bd.get("exposed_perimeter_m"),
            soil_conductivity_w_mk=float(bd.get("soil_conductivity_w_mk", 2.0)),
            edge_insulation_r_m2k_w=float(bd.get("edge_insulation_r_m2k_w", 0.0)),
            edge_insulation_width_m=float(bd.get("edge_insulation_width_m", 0.0)),
            basement_depth_m=float(bd.get("basement_depth_m", 0.0)),
            soil_rho_cp=float(bd.get("_soil_rho_cp", 2.0e6)) if "_soil_rho_cp" in bd else 2.0e6,
        )

    return Building(
        treated_floor_area=bd.get("treated_floor_area", 0.0),
        n50=bd.get("n50", 0.0),
        net_volume=bd.get("net_volume", 0.0),
        clear_height=bd.get("clear_height", 0.0),
        indoor_temp_heating=bd.get("indoor_temp_heating", 0.0),
        indoor_temp_cooling=bd.get("indoor_temp_cooling", 0.0),
        internal_gains=bd.get("internal_gains", 0.0),
        spec_heat_capacity=bd.get("spec_heat_capacity", 0.0),
        infiltration_e=bd.get("infiltration_e", 0.0),
        vent_design_ach=bd.get("vent_design_ach", 0.0),
        hrv_effective=bd.get("hrv_effective", 0.0),
        dhw_demand=bd.get("dhw_demand", 0.0),
        household_electricity=bd.get("household_electricity", 0.0),
        heating_spf=bd.get("heating_spf", 0.0),
        dhw_spf=bd.get("dhw_spf", 0.0),
        pv_generation=bd.get("pv_generation", 0.0),
        floor_width=bd.get("floor_width"),
        floor_depth=bd.get("floor_depth"),
        ground_model=ground_model,
        opaque_components=[OpaqueComponent(
            name=o["name"], area=o["area"], u_value=o["u_value"],
            boundary=o.get("boundary", "exterior"),
            reduction_factor=o.get("reduction_factor"),  # None → ISO 13370 auto for ground
            orientation=o.get("orientation"),
            absorptivity=o.get("absorptivity", 0.6),
            sky_view_reduction=o.get("sky_view_reduction", 1.0),
        ) for o in bd.get("opaque_components", [])],
        windows=[Window(
            name=w["name"], area=w["area"], u_installed=w["u_installed"],
            g_value=w["g_value"], frame_fraction=w["frame_fraction"],
            orientation=w["orientation"], shading_factor=w.get("shading_factor", 1.0),
            shading_factor_summer=w.get("shading_factor_summer"),
            shading_horizon=w.get("shading_horizon", 1.0),
            shading_overhang=w.get("shading_overhang", 1.0),
            shading_reveal=w.get("shading_reveal", 1.0),
            boundary=w.get("boundary", "exterior"),
            reduction_factor=w.get("reduction_factor", 1.0),
            # Frame opaque sol-air data (ISO 13790 §11.4.2 / PHPP "Solar Rahmen")
            u_frame=w.get("u_frame"),
            frame_shading=w.get("frame_shading"),
            frame_area=w.get("frame_area"),
            # Auto-shading geometry (E8) — passed through from configurator / IFC
            auto_shading=w.get("auto_shading", False),
            overhang_depth=w.get("overhang_depth"),
            overhang_height=w.get("overhang_height"),
            reveal_depth=w.get("reveal_depth"),
            # Monthly shading vector — set by shading_profile override or optimizer
            _monthly_shading=w.get("_monthly_shading"),
        ) for w in bd.get("windows", [])],
        thermal_bridges=[ThermalBridge(
            name=t["name"], psi=t["psi"], length=t["length"],
            reduction_factor=t.get("reduction_factor", 1.0),
        ) for t in bd.get("thermal_bridges", [])],
        point_thermal_bridges=[PointThermalBridge(
            chi=p["chi"], count=p.get("count", 1),
            description=p.get("description", ""),
        ) for p in bd.get("point_thermal_bridges", [])],
    )


# ── physics ────────────────────────────────────────────────────────────────
def ground_reduction_factor(b: Building, comp: OpaqueComponent) -> float:
    """ISO 13370 steady-state slab-on-ground reduction factor.

    Returns U_slab / U_construction (clamped to (0, 1]): how much the ground path
    attenuates the construction's nominal U relative to an exterior element.

    When the Building has a ``ground_model`` (PWE-T7), its soil conductivity,
    exposed perimeter, and edge-insulation values override the engine defaults.
    When ``ground_model`` is None, falls back to ``GROUND_LAMBDA`` and the
    square-footprint perimeter estimate for backward compatibility.

    ISO 13370 §5 — slab-on-ground U-value.

    The characteristic dimension B' = A / (0.5·P) and the equivalent thickness
    d_t = w + λ_g·(R_si + R_f + R_se) drive the two-regime formulation:

    - d_t <  B' :   U = (2λ / (πB' + d_t)) · ln(πB' / d_t + 1)   (uninsulated / lightly insulated)
    - d_t >= B' :   U = λ / (0.457·B' + d_t)                     (well insulated)

    Edge insulation (ISO 13370 §5.3) adds an equivalent thickness Δd = λ_g·R'
    to d_t when the insulation width D is sufficient relative to B'.
    """
    gm = b.ground_model
    a = gm.floor_area_m2 if (gm is not None and gm.floor_area_m2 is not None and gm.floor_area_m2 > 0) else (
        comp.area if comp.area > 0 else b.treated_floor_area)
    if a <= 0 or comp.u_value <= 0:
        return 1.0

    # Exposed perimeter: GroundModel > floor geometry > square-footprint estimate
    if gm is not None and gm.exposed_perimeter_m is not None and gm.exposed_perimeter_m > 0:
        perimeter = gm.exposed_perimeter_m
    else:
        perimeter = b.exposed_perimeter()
    if perimeter <= 0:
        return 1.0

    # Soil conductivity: GroundModel > engine default
    lambda_g = gm.soil_conductivity_w_mk if gm is not None else GROUND_LAMBDA
    if lambda_g <= 0:
        return 1.0

    u_slab = u_slab_iso_13370(
        area=a,
        perimeter=perimeter,
        u_construction=comp.u_value,
        soil_conductivity=lambda_g,
        wall_thickness=GROUND_WALL_THICKNESS,
        r_si=R_SI_FLOOR,
        r_se=R_SE,
        edge_insulation_r=gm.edge_insulation_r_m2k_w if gm is not None else 0.0,
        edge_insulation_width=gm.edge_insulation_width_m if gm is not None else 0.0,
    )
    return max(min(u_slab / comp.u_value, 1.0), 0.05)


def u_slab_iso_13370(
    area: float,
    perimeter: float,
    u_construction: float,
    soil_conductivity: float = GROUND_LAMBDA,
    wall_thickness: float = GROUND_WALL_THICKNESS,
    r_si: float = R_SI_FLOOR,
    r_se: float = R_SE,
    edge_insulation_r: float = 0.0,
    edge_insulation_width: float = 0.0,
) -> float:
    """Compute the ISO 13370 slab-on-ground U-value directly [W/(m²·K)].

    Implements the full two-regime ISO 13370:2017 §5 formulation:

    - B' = A / (0.5·P) — characteristic dimension of the floor
    - d_t = w + λ_g·(R_si + 1/U_construction + R_se) — equivalent thickness
    - d_t <  B' : U = (2λ / (πB' + d_t)) · ln(πB'/d_t + 1)
    - d_t >= B' : U = λ / (0.457·B' + d_t)

    Edge insulation (§5.3): adds Δd = λ_g·R'_edge, scaled by the ratio of the
    insulation width D to the characteristic half-width 0.5·B'.

    Parameters
    ----------
    area : float
        Floor slab area A [m²].
    perimeter : float
        Exposed perimeter P [m].
    u_construction : float
        Nominal U-value of the floor construction [W/(m²·K)].
    soil_conductivity : float
        Soil thermal conductivity λ_g [W/(m·K)], default 2.0.
    wall_thickness : float
        External wall full thickness w [m], default 0.3.
    r_si : float
        Internal surface resistance [m²·K/W], default 0.17 (downward).
    r_se : float
        External surface resistance [m²·K/W], default 0.04.
    edge_insulation_r : float
        Edge insulation thermal resistance R' [m²·K/W], default 0.
    edge_insulation_width : float
        Edge insulation width/depth D [m], default 0.

    Returns
    -------
    float
        U_slab [W/(m²·K)], the steady-state thermal transmittance of the
        slab-on-ground construction.
    """
    if area <= 0 or perimeter <= 0 or u_construction <= 0:
        return u_construction

    b_prime = area / (0.5 * perimeter)
    r_f = 1.0 / u_construction
    d_t = wall_thickness + soil_conductivity * (r_si + r_f + r_se)

    # Edge insulation correction (ISO 13370 §5.3)
    if edge_insulation_r > 0 and edge_insulation_width > 0:
        eff_r = edge_insulation_r * min(edge_insulation_width / (0.5 * b_prime), 1.0)
        d_t += soil_conductivity * eff_r

    if d_t < b_prime:
        # Uninsulated or lightly insulated slab — ISO 13370 eq. (5)
        arg = math.pi * b_prime / d_t + 1.0
        if arg <= 1.0:
            return u_construction  # fallback: no ground attenuation
        u_slab = (2.0 * soil_conductivity / (math.pi * b_prime + d_t)) * math.log(arg)
    else:
        # Well-insulated slab — ISO 13370 eq. (6)
        u_slab = soil_conductivity / (0.457 * b_prime + d_t)

    return max(u_slab, 0.001)


# ── ISO 13370 §8 periodic (seasonal) ground heat flow ─────────────────────────

# Soil volumetric heat capacity [J/(m³·K)] — ISO 13370 Table A.3, clay/silt typical.
SOIL_RHO_CP = 2.0e6       # J/(m³·K)
# Annual period in seconds: 365.25 days × 24 h × 3600 s.
PERIOD_S = 365.25 * 24.0 * 3600.0
# Periodic penetration depth δ = sqrt(λ·T / (π·ρc)) [m] — ISO 13370 eq. (21).
# For λ = 2.0 W/(m·K), ρc = 2.0×10⁶ J/(m³·K): δ ≈ 3.17 m.
def _penetration_depth(lambda_g: float = GROUND_LAMBDA, rho_cp: float = SOIL_RHO_CP) -> float:
    """Periodic penetration depth [m] per ISO 13370 eq. (21)."""
    return math.sqrt(lambda_g * PERIOD_S / (math.pi * rho_cp))


_PENETRATION_DELTA = _penetration_depth()

# Phase lag: ground temperature peaks ~1 month after the external air.
# Month index 0 = Jan → m_lag ≈ 7.5 (mid-August) in Northern Hemisphere.
# For Southern Hemisphere (lat < 0) we shift by 6 months.
_PERIODIC_PHASE_LAG_NH = 7.5   # months from year start


def _periodic_ground_heat_flow(b: Building, clim: Climate, m: int,
                                ground_component: 'OpaqueComponent',
                                u_slab: float) -> float:
    """Periodic ground heat flow for month *m* [kWh] per ISO 13370 §8.

    The steady-state term (already accounted via H_T with f_g) uses the
    annual-mean ground temperature.  This function returns the *deviation*
    driven by the seasonal temperature wave penetrating the ground:

        Q_per(m) = A · U_slab · ΔT_g · cos(2π(m − m_lag)/12) · hours

    where ΔT_g is the annual external-temperature amplitude attenuated through
    the ground layer, and m_lag is the phase shift (~1 month after peak air
    temperature).

    Returns a signed value [kWh]: positive = more heat LOSS to ground (reducing
    net demand in months when ground is warmer than the annual mean), negative =
    less heat loss (increasing net demand when ground is colder).

    Simplified: uses the steady U_slab for the periodic transmittance, which is
    a good approximation for well-insulated slabs (d_t ≫ B' → U_per ≈ U_slab).
    ISO 13370 eq. (24)–(26) provide the exact multidimensional U_per when needed.
    """
    if u_slab <= 0:
        return 0.0

    # Soil properties: GroundModel overrides when present
    gm = b.ground_model
    lambda_g = gm.soil_conductivity_w_mk if gm is not None else GROUND_LAMBDA
    rho_cp = gm.soil_rho_cp if gm is not None else SOIL_RHO_CP

    # Annual mean external temperature
    t_mean = sum(clim.ext_temp) / 12.0
    t_max = max(clim.ext_temp)
    t_min = min(clim.ext_temp)
    delta_t_annual = (t_max - t_min) / 2.0

    if delta_t_annual < 0.5:
        return 0.0  # negligible annual swing — no periodic effect

    # Phase lag: NH peaks ~August (month 7.5), SH peaks ~February (shift by 6).
    lat = getattr(clim, "lat", 50.0)
    m_lag = _PERIODIC_PHASE_LAG_NH if lat >= 0 else _PERIODIC_PHASE_LAG_NH - 6.0

    # Attenuation factor: the ground temperature amplitude decays with the
    # periodic penetration depth δ and the slab's equivalent thickness.
    # For a well-insulated slab, the insulation layer dominates — the
    # amplitude at the slab underside is roughly ΔT_air · exp(−d_t_eff / δ).
    # We use a conservative fixed attenuation ≈ 0.7 for typical residential slabs.
    # ISO 13370 eq. (22)–(23) give the exact attenuation when B' is known.
    attenuation = 0.70

    # Ground temperature at the slab underside for this month
    t_g_m = t_mean + attenuation * delta_t_annual * math.cos(
        2.0 * math.pi * (m - m_lag) / 12.0)

    # Periodic deviation from annual mean
    # Floor area: GroundModel > component area > TFA
    area = ground_component.area if ground_component.area > 0 else b.treated_floor_area
    if gm is not None and gm.floor_area_m2 is not None and gm.floor_area_m2 > 0:
        area = gm.floor_area_m2
    q_per = area * u_slab * (t_g_m - t_mean) * HOURS[m] / 1000.0

    return q_per


def _effective_reduction(b: Building, comp: OpaqueComponent) -> float:
    """Resolve a component's temperature reduction factor.

    Explicit value wins; otherwise 1.0 for exterior and the ISO 13370 slab factor for
    ground-coupled elements (replacing the old hand-set 0.5).
    """
    if comp.reduction_factor is not None:
        return comp.reduction_factor
    if comp.boundary == "ground":
        return ground_reduction_factor(b, comp)
    if comp.boundary == "unconditioned":
        return 0.5
    return 1.0


def h_t(b: Building) -> float:
    o = sum(c.area * c.u_value * _effective_reduction(b, c) for c in b.opaque_components)
    w = sum(win.area * win.u_installed * (win.reduction_factor if win.reduction_factor is not None else 1.0)
            for win in b.windows)
    tb = sum(t.psi * t.length * (t.reduction_factor if t.reduction_factor is not None else 1.0)
             for t in b.thermal_bridges)
    pt = sum(p.chi * p.count for p in b.point_thermal_bridges)  # ISO 52016-1 / ISO 10211 point bridges
    return o + w + tb + pt


def h_v(b: Building) -> float:
    mech = b.vent_design_ach * (1.0 - min(max(b.hrv_effective, 0.0), 1.0))
    infil = b.n50 * b.infiltration_e
    return CP_RHO_AIR * b.air_volume() * (mech + infil)


def mean_envelope_u(b: Building) -> float:
    au = sum(c.area * c.u_value for c in b.opaque_components) + sum(w.area * w.u_installed for w in b.windows)
    a = sum(c.area for c in b.opaque_components) + sum(w.area for w in b.windows)
    return au / a if a > 0 else 0.0


def _gain_util(gamma: float, a: float) -> float:
    if gamma <= 0:
        return 1.0
    if abs(gamma - 1.0) < 1e-9:
        return a / (a + 1.0)
    return (1.0 - gamma ** a) / (1.0 - gamma ** (a + 1.0))


def _loss_util(gamma_c: float, a: float) -> float:
    if gamma_c <= 0:
        return 1.0
    if abs(gamma_c - 1.0) < 1e-9:
        return a / (a + 1.0)
    return (1.0 - gamma_c ** (-a)) / (1.0 - gamma_c ** (-(a + 1.0)))


def _solar_month(b: Building, clim: Climate, m: int) -> float:
    total = 0.0
    for w in b.windows:
        a_glass = w.area * (1.0 - w.frame_fraction)
        i_s = w.irradiation_override[m] if w.irradiation_override else clim.irradiation(w.orientation, m)
        total += a_glass * w.g_value * w.effective_shading_monthly(m, clim.lat) * F_W * i_s
    return total


def _design_solar_w(b: Building) -> float:
    """Peak-heating-load design solar gain [W].

    PHPP's "Heating load" sheet credits the solar heat power PS at the *design*
    radiation (Weather 1, a cold overcast day: N/E/W 5 W/m², S/H 10 W/m²) rather
    than the coldest-month average irradiation, which includes sunny periods and
    over-states the design gain ~5×.  ISO 52016-1 design-day convention.
    """
    total = 0.0
    for w in b.windows:
        a_glass = w.area * (1.0 - w.frame_fraction)
        rad = _DESIGN_RADIATION.get(w.orientation, 5.0)
        total += a_glass * w.g_value * w.effective_shading() * F_W * rad
    return total


def _sky_view_factor(orientation: Optional[str]) -> float:
    """Fraction of the sky hemisphere visible to an external opaque surface.

    ISO 13790 §11.4.2: the long-wave radiative exchange with the sky vault is
    proportional to the sky view factor.  Horizontal surfaces (roof) see the full
    sky; vertical walls see roughly half sky / half ground (ground ≈ air temp, so the
    ground half contributes no net long-wave exchange).
    """
    if orientation == "horizontal":
        return 1.0
    if orientation in ("north", "east", "south", "west"):
        return 0.5
    return 0.0


def _sky_temp_for_month(clim: Climate, m: int) -> float:
    """Sky (effective radiant) temperature for month *m* [°C].

    Returns the stored value when available; otherwise estimates it from the monthly
    mean air temperature via the Swinbank (1963) clear-sky formula:
        T_sky = 0.0552 · (T_air + 273.15)^1.5 − 273.15   [°C]
    """
    if clim.sky_temp is not None and len(clim.sky_temp) > m and clim.sky_temp[m] is not None:
        return float(clim.sky_temp[m])
    t_k = clim.ext_temp[m] + 273.15
    return 0.0552 * (t_k ** 1.5) - 273.15


def _lw_transmission_conductances(b: Building) -> tuple:
    """External long-wave transmission correction conductances (G_sky, G_air) [W/K].

    PHPP's Heating sheet adds a long-wave transmission correction on top of the
    standard Σ A·U·f·Gt transmission losses — two rows, "LW radiativ" (radiative
    loss to the cold sky) and "Korrektur LW konvektiv" (the convective correction
    that follows from the surface cooling), net ≈ +535 kWh/a for the reference
    design.  This is the ISO 13790 §11.4.2 external long-wave exchange, and the
    governing form PHPP implements (Areas sheet cols BT/BU, "Korrektur Leitwert
    Himmel" / "Korrektur Leitwert Luft") is, per exterior surface with area A,
    U-value U, and sky-view factor f_sky:

        h_r  = ε · f_sky · h_rad0                    radiative coeff to sky   [W/(m²·K)]
        h_c  = h_conv0 + ε · (1 − f_sky) · h_rad0    convective coeff to air  [W/(m²·K)]
        G_sky += h_r / (1 + (h_r+h_c)·(1/U − R_se)) · A
        G_air += ( h_c / (1 + (h_r+h_c)·(1/U − R_se)) − U ) · A

    with h_rad0 = 5 W/(m²·K), h_conv0 = 15 W/(m²·K), ε = 0.9, R_se = 0.04 m²K/W.
    The monthly loss is then Q_lw = G_sky · Gt_sky + G_air · Gt_exterior, where
    Gt_sky = 0.024·(T_i − T_sky)·days and Gt_exterior = 0.024·(T_i − T_e)·days
    (both in kKh, so the product is kWh).

    Verified against the reference workbook: opaque walls (f_sky = 0.35) + roof
    (f_sky = 0.7) reproduce PHPP's opaque G_sky = 5.70 W/K and G_air = −5.83 W/K;
    the residual (G_sky 8.25, G_air −9.73) is the window frame contribution.
    """
    g_sky = g_air = 0.0

    def _add(u: float, area: float, f_sky: float) -> None:
        nonlocal g_sky, g_air
        if u <= 0.0 or area <= 0.0 or f_sky <= 0.0:
            return
        h_r = EMISSIVITY_EXT * f_sky * H_RE
        h_c = H_CONV_E + EMISSIVITY_EXT * (1.0 - f_sky) * H_RE
        denom = 1.0 + (h_r + h_c) * (1.0 / u - R_SE)
        if denom <= 0.0:
            return
        g_sky += h_r / denom * area
        g_air += (h_c / denom - u) * area

    for c in b.opaque_components:
        if c.boundary != "exterior" or not c.orientation:
            continue
        f_sky = _sky_view_factor(c.orientation) * c.sky_view_reduction
        _add(c.u_value, c.area, f_sky)

    for w in b.windows:
        # PHPP applies the long-wave exchange to the window's *frame* (opaque,
        # high-ε) with the frame U (≈3 W/(m²·K)); the engine only carries the
        # installed U_w and rough-opening area.  Using the glazing (light) area as
        # the basis reproduces PHPP's window G_sky within ~5 % — the lower U_w
        # offsets the larger area.  The sky-view reduction is the window's
        # extracted geometric shading (Window.shading_factor ≈ PHPP rS).
        f_sky = _sky_view_factor(w.orientation) * min(max(w.shading_factor, 0.0), 1.0)
        _add(w.u_installed, w.area * (1.0 - w.frame_fraction), f_sky)

    return g_sky, g_air


def _solair_reduction(u_value: float) -> float:
    """Inward-conduction fraction of an exterior surface's absorbed solar [–].

    PHPP's opaque short-wave sol-air gain is (ISO 13790 §11.4.2, PHPP Areas sheet
    "Umrechnung Absorption new/aged Rechenwerte"):

        Q_op = A · α · f_sky · [ (1/h_ext) / (1/U − R_se + 1/h_ext) ] · I

    The bracketed term is the fraction of the absorbed irradiance that conducts
    inward through the construction.  With h_ext = ε·h_rad + h_conv = 19.5 W/(m²·K)
    (not the conventional R_se ↔ h = 25 W/(m²·K)), and f_sky the sky-view/shading
    reduction, this is what distinguishes PHPP's "Solar opak" from the simpler
    U·α·R_se·I form.  When h_ext = 1/R_se the bracketed term reduces to U·R_se —
    the engine's previous (over-counting) approximation.
    """
    if u_value <= 0.0:
        return 0.0
    denom = 1.0 / u_value - R_SE + 1.0 / H_EXT
    if denom <= 0.0:
        return 0.0
    return (1.0 / H_EXT) / denom


def _opaque_solar_month(b: Building, clim: Climate, m: int) -> float:
    """Opaque sol-air solar gain (kWh) for the month — short-wave absorption only.

    PHPP's "solar gains — opaque" row (Heating sheet, "Solar opak") is a *positive*
    short-wave sol-air term that sums THREE opaque contributions:

        Q_op = Σ_elem A·α·f_sky·[1/h_ext/(1/U − R_se + 1/h_ext)]·I_elem      (walls/roof)
             + Σ_frame A_f·α_f·[1/h_ext/(1/U_f − R_se + 1/h_ext)]·rS·I_frame (window frames)
             + Σ_bridge (thermal-bridge "Solar WB", omitted — ≈ 2 kWh/a residual)

    (ISO 13790 §11.4.2 sol-air short-wave component; the (T_e − T_i) part is already
    in the transmission losses and the long-wave sky-exchange is *not* subtracted in
    PHPP's opaque-gain row — it lives in the LW transmission correction.)  Earlier
    versions added a net-negative long-wave sky-loss term and omitted the frames;
    both are corrected here to match PHPP's positive "Solar opak" convention.

    The cardinal facade irradiation I_elem reproduces PHPP's anisotropic per-azimuth
    transposition to within ~0.02 % for the reference building (the azimuth offsets
    cancel over the four wall groups), so no anisotropic model is required.

    h_re / sky temperature remain available (``_sky_temp_for_month``) if a future
    full sol-air temperature treatment is desired, but they are not consumed here.
    """
    total = 0.0
    # (1) opaque envelope elements — walls and roof (floor is ground, skipped)
    for c in b.opaque_components:
        if c.boundary != "exterior" or not c.orientation:
            continue
        f_sky = c.sky_view_reduction  # PHPP "Reduction factor shading" (short-wave too)
        q_sw = (c.area * c.absorptivity * f_sky * _solair_reduction(c.u_value)
                * clim.irradiation(c.orientation, m))
        total += q_sw

    # (2) window frames — opaque facade elements with their own U and shading.
    # Only modelled when the frame is a *distinct* component (u_frame set): a PHPP
    # workbook always carries the frame U (Windows sheet "Rahmen-U"), so its frame
    # sol-air gain is counted.  A generic window whose frame U is unknown has its
    # frame lumped into u_installed/g, so no separate frame term is added.
    for w in b.windows:
        if w.u_frame is None:
            continue
        u_frame = w.u_frame
        frame_area = w.frame_area if w.frame_area is not None else w.area * w.frame_fraction
        if frame_area <= 0.0:
            continue
        # PHPP applies the frame's reduction factor "rS" (Shading sheet) to the
        # frame solar; fall back to the window's composite shading when unset.
        f_frame = (w.frame_shading if w.frame_shading is not None
                   else w.effective_shading())
        q_frame = (frame_area * FRAME_ABSORPTIVITY * _solair_reduction(u_frame)
                   * f_frame * clim.irradiation(w.orientation, m))
        total += q_frame

    return total


def _ensure_auto_shading(b: Building, clim: Climate) -> None:
    """Pre-compute auto-shading factors when any window requests them.

    Called transparently by ``calculate()`` before the energy balance.  Windows
    with ``auto_shading=True`` and ``_monthly_shading is None`` get their per-month
    geometric shading factors populated from overhang/reveal geometry and the site
    latitude.  Idempotent (skips already-computed windows).
    """
    if not b.windows:
        return
    if not any(w.auto_shading and w._monthly_shading is None for w in b.windows):
        return
    # Lazy import to avoid circular dependency (shading imports engine)
    from . import shading
    shading.auto_shade_windows(b, clim)


# ── MSO-T3: PV generation (ISO 52016-1 §6.8 simplified PV model) ─────────────
# Performance ratio defaults (PHPP PV worksheet typical range).
_PV_PERFORMANCE_RATIO = 0.80       # system PR (inverter, temperature, soiling, mismatch)
_SOLAR_THERMAL_EFFICIENCY = 0.55  # typical flat-plate collector efficiency


def _compute_monthly_pv(b: Building, clim: Climate) -> tuple:
    """Estimate monthly PV generation from system specification.

    ISO 52016-1 §6.8 simplified PV model:
        E_PV(m) = P_kWp * I_tilted(m) * PR

    where PR is the system performance ratio (inverter, wiring, temperature,
    soiling, mismatch losses — default 0.80 per PHPP PV worksheet).

    Returns (monthly_kwh[12], annual_total_kwh, annual_kwh_per_m2_tfa).
    When pv_kwp == 0, falls back to b.pv_generation (kWh/m²a) for backward compatibility.
    """
    tfa = max(b.treated_floor_area, 1.0)
    if b.pv_kwp <= 0:
        # No PV system specified — use manual pv_generation field
        annual_total = b.pv_generation * tfa
        monthly = [annual_total / 12.0] * 12 if annual_total > 0 else [0.0] * 12
        return monthly, annual_total, b.pv_generation

    monthly_kwh = [0.0] * 12
    for m in range(12):
        i_tilted = clim.irradiation(b.pv_orientation, m)   # kWh/m²/month
        monthly_kwh[m] = b.pv_kwp * i_tilted * _PV_PERFORMANCE_RATIO  # kWh

    annual_total = sum(monthly_kwh)
    annual_kwh_m2a = annual_total / tfa
    return monthly_kwh, annual_total, annual_kwh_m2a


def _compute_dhw_auxiliary(b: Building, tfa: float) -> dict:
    """Compute DHW storage + circulation losses, and solar thermal contribution.

    ISO 52016-1 §6.8 / PHPP DHW+Solar worksheet simplified annual model.

    Storage loss  = UA * (T_tank - T_amb) * 8760 / 1000   [kWh/a]
    Circulation loss = P_circ * 8760 / 1000                 [kWh/a]
    Solar thermal gain = A_coll * I_annual * eta_coll      [kWh/a]

    Returns a dict with per-kWh-m²-TFA values for use in _primary_energy().
    """
    T_TANK = 60.0            # °C, typical DHW storage setpoint
    T_AMB = b.indoor_temp_heating  # tank assumed in heated envelope
    delta_t = max(T_TANK - T_AMB, 5.0)

    # Storage standby loss (use task field dhw_storage_ua_w_k; fall back to
    # computing a rough estimate from dhw_storage_l if UA is not given).
    ua = b.dhw_storage_ua_w_k
    if ua <= 0 and (b.dhw_storage_volume_l > 0 or b.dhw_storage_l > 0):
        vol_l = b.dhw_storage_volume_l if b.dhw_storage_volume_l > 0 else b.dhw_storage_l
        # Rough estimate: typical well-insulated DHW cylinder UA ≈ 0.15 * V^0.5 [W/K]
        # (derived from EN 15332 / PHPP typical values for class B-C cylinders)
        ua = 0.15 * math.sqrt(vol_l)

    annual_storage_loss_kwh = ua * delta_t * 8760.0 / 1000.0 if ua > 0 else 0.0

    # Circulation loss (use task field, fall back to legacy circ_loss_w).
    circ_w = b.dhw_circulation_loss_w if b.dhw_circulation_loss_w > 0 else b.circ_loss_w
    annual_circ_loss_kwh = circ_w * 8760.0 / 1000.0

    total_dhw_losses_kwh_m2a = (annual_storage_loss_kwh + annual_circ_loss_kwh) / max(tfa, 1.0)

    return {
        "storage_loss_kwh_m2a": round(annual_storage_loss_kwh / max(tfa, 1.0), 2),
        "circulation_loss_kwh_m2a": round(annual_circ_loss_kwh / max(tfa, 1.0), 2),
        "total_dhw_losses_kwh_m2a": round(total_dhw_losses_kwh_m2a, 2),
        "ua_used_w_k": round(ua, 3),
    }


def _compute_solar_thermal_contribution(b: Building, clim: Climate, tfa: float) -> tuple:
    """Estimate annual solar thermal contribution for DHW pre-heat.

    ISO 52016-1 §6.8 solar thermal model:
        Q_st(m) = A_coll * I(orientation, m) * eta_coll   [kWh/month]

    Uses south-facing irradiation by default (typical for DHW collectors).
    Returns (monthly_kwh[12], annual_total_kwh, annual_kwh_per_m2_tfa).
    """
    if b.solar_thermal_m2 <= 0:
        return [0.0] * 12, 0.0, 0.0

    monthly_kwh = [0.0] * 12
    for m in range(12):
        i_coll = clim.irradiation(b.pv_orientation, m)  # same orientation as PV
        monthly_kwh[m] = b.solar_thermal_m2 * i_coll * _SOLAR_THERMAL_EFFICIENCY

    annual_total = sum(monthly_kwh)
    annual_kwh_m2a = annual_total / max(tfa, 1.0)
    return monthly_kwh, annual_total, annual_kwh_m2a


def _monthly_model_limitations() -> List[str]:
    """Known modeling limits of the ISO 52016-1 monthly method (engine.py).

    Deterministic, cache-friendly list an AI agent can act on: each entry names a
    lever this method cannot move, so the copilot should not attempt to tune it.
    No randomness, timestamps, or per-run state — the list is identical on every
    call. Grounded in the code: single-zone balance (§6.1), 12-step monthly loop
    + overheating proxy (`_overheating_frequency*`, §6.5), user-input/geometric
    shading (`effective_shading`, `shading.py`, §6.3), sensible-only cooling
    (monthly `q_c`, §6.6), ISO 13370 steady-state + fixed-attenuation periodic
    ground term (`_periodic_ground_heat_flow`, §6.2), and lumped `spec_heat_capacity`
    (c_m = spec_heat_capacity · TFA).
    """
    return [
        "Single thermal zone only; no inter-zone coupling, buffer spaces, or zoning — per-room optimization is not supported.",
        "Monthly quasi-steady-state balance (12 steps) cannot resolve hourly temperature dynamics; overheating is a proxy, not a true 8760-hour simulation (use method='hourly').",
        "Shading factors are user inputs or simple overhang/reveal geometry, not derived from full site massing, neighboring buildings, or terrain obstruction.",
        "Cooling is sensible-only; latent/dehumidification load is not modeled in the monthly method (use method='hourly' for a latent balance).",
        "Ground coupling is a simplified ISO 13370 steady-state model with a square-footprint perimeter default and a fixed-attenuation seasonal term, not full 3D ground heat transfer.",
        "Thermal mass is a single lumped spec_heat_capacity; no phase-change materials or distributed multi-node thermal mass.",
    ]


def calculate(b: Building, clim: Climate, method: str = "monthly",
              **kwargs) -> dict:
    """ISO 52016-1 energy balance — monthly or hourly method.

    Parameters
    ----------
    b : Building
        Building model (envelope, windows, systems).
    clim : Climate
        Monthly-mean climate data (12-element arrays).
    method : str
        "monthly" — ISO 52016-1 quasi-steady-state monthly method (default, fast).
        "hourly"  — ISO 52016-1 hourly lumped-capacitance method with latent cooling
                    (8760 steps; synthesised hourly profiles from monthly means).
    **kwargs
        Additional arguments forwarded to the hourly engine (e.g. collect_timeseries).

    Returns
    -------
    dict with KPI results, monthly series, and certification verdict.
    """
    # ── auto-shading: pre-compute per-month geometric shading from massing ──────
    # ISO 52016-1 §6.4.  When any window has auto_shading=True and hasn't been
    # pre-computed yet, derive f_horizon, f_overhang, f_reveal from geometry.
    # This runs once per building+climate pair; results are cached on the Window
    # dataclasses so repeated calculate() calls are cheap.
    _ensure_auto_shading(b, clim)

    if method == "hourly":
        from . import engine_hourly
        return engine_hourly.calculate_hourly(b, clim, **kwargs)

    tfa = b.treated_floor_area
    ht = h_t(b)
    hv = h_v(b)
    h = ht + hv
    c_m = b.spec_heat_capacity * tfa
    tau = c_m / h if h > 0 else 0.0
    a = 1.0 + tau / TAU_0

    # External long-wave transmission correction (ISO 13790 §11.4.2 / PHPP Heating
    # sheet "LW radiativ" + "Korrektur LW konvektiv").  Two month-independent
    # conductances: G_sky (radiative loss to the cold sky, driven by T_i − T_sky)
    # and G_air (convective correction, driven by T_i − T_e).
    g_lw_sky, g_lw_air = _lw_transmission_conductances(b)

    monthly = []
    annual_heat = annual_cool = annual_lw = 0.0
    for m in range(12):
        t_e = clim.ext_temp[m]
        gt_h = 0.024 * (b.indoor_temp_heating - t_e) * DAYS[m]
        q_t = ht * gt_h
        q_v = hv * gt_h
        q_l = q_t + q_v
        # Long-wave transmission correction: radiative exchange with the sky vault
        # (sky colder than air ⇒ extra loss) plus the convective correction.
        t_sky = _sky_temp_for_month(clim, m)
        gt_sky = 0.024 * (b.indoor_temp_heating - t_sky) * DAYS[m]
        q_lw = g_lw_sky * gt_sky + g_lw_air * gt_h
        q_l += q_lw
        # Periodic (seasonal) ground heat flow — ISO 13370 §8
        # Redistributes ground loss across months: less loss in winter
        # (ground is warmer than air), more in summer (ground is cooler).
        for c in b.opaque_components:
            if c.boundary == "ground":
                f_g = _effective_reduction(b, c)
                u_slab = c.u_value * f_g
                q_l += _periodic_ground_heat_flow(b, clim, m, c, u_slab)
        q_s = _solar_month(b, clim, m)
        q_op = _opaque_solar_month(b, clim, m)  # sol-air opaque solar gain (roof colour etc.)
        q_i = b.internal_gains * tfa * HOURS[m] / 1000.0
        q_g = q_s + q_op + q_i
        if q_l > 0:
            gamma = q_g / q_l
            eta_h = _gain_util(gamma, a)
            q_h = max(q_l - eta_h * q_g, 0.0)
        else:
            gamma = eta_h = q_h = 0.0

        gt_c = 0.024 * (b.indoor_temp_cooling - t_e) * DAYS[m]
        q_l_c = h * gt_c
        q_i_c = b.ihg_cooling() * tfa * HOURS[m] / 1000.0
        q_g_c = q_s + q_op + q_i_c
        gamma_c = q_g_c / q_l_c if abs(q_l_c) > 1e-9 else 0.0
        eta_c = _loss_util(gamma_c, a)
        q_c = max(q_g_c - eta_c * q_l_c, 0.0)

        annual_heat += q_h
        annual_cool += q_c
        annual_lw += q_lw
        monthly.append({
            "month": MONTHS[m],
            "transmission_losses_kwh": round(q_t, 2),
            "ventilation_losses_kwh": round(q_v, 2),
            "long_wave_losses_kwh": round(q_lw, 2),
            "solar_gains_kwh": round(q_s + q_op, 2),
            "internal_gains_kwh": round(q_i, 2),
            "heating_demand_kwh": round(q_h, 2),
            "cooling_demand_kwh": round(q_c, 2),
        })

    t_design = clim.heating_design_temp if clim.heating_design_temp is not None else min(clim.ext_temp)
    design_solar_w = _design_solar_w(b)  # PHPP design-radiation solar (not coldest-month average)
    internal_w = b.internal_gains * tfa
    p_load_w = max(h * (b.indoor_temp_heating - t_design) - design_solar_w - internal_w, 0.0)
    heating_load = p_load_w / tfa if tfa > 0 else 0.0

    shd = annual_heat / tfa if tfa > 0 else 0.0
    scd = annual_cool / tfa if tfa > 0 else 0.0
    heating_ok = shd <= HEATING_DEMAND_MAX or heating_load <= HEATING_LOAD_MAX
    cooling_ok = scd <= COOLING_DEMAND_MAX
    airtight_ok = b.n50 <= N50_MAX

    overheating = (
        _overheating_frequency_hourly(b, clim, monthly, h, c_m)
        if _use_hourly_overheating(b)
        else _overheating_frequency(b, clim, monthly, h))
    overheating_ok = overheating <= OVERHEATING_MAX_PCT

    # ── MSO-T3: PV generation (ISO 52016-1 §6.8) ─────────────────────────────────
    pv_monthly, pv_annual_kwh, pv_gen_kwh_m2a = _compute_monthly_pv(b, clim)

    # ── MSO-T3/T4: solar thermal contribution + DHW auxiliary losses ──────────────
    st_monthly, st_annual_kwh, st_kwh_m2a = _compute_solar_thermal_contribution(b, clim, tfa)
    dhw_aux = _compute_dhw_auxiliary(b, tfa)

    # Net DHW energy needed (useful demand + storage/circulation losses − solar thermal)
    dhw_net_kwh_m2a = max(b.dhw_demand + dhw_aux["total_dhw_losses_kwh_m2a"] - st_kwh_m2a, 0.0)

    per = _primary_energy(b, shd, scd, dhw_net_kwh_m2a, pv_gen_kwh_m2a, clim=clim)
    demand_side_ok = heating_ok and cooling_ok and airtight_ok
    per_ok = per["per_demand_kwh_m2a"] <= PER_CLASSIC_MAX
    passive_house = demand_side_ok and per_ok

    return {
        "treated_floor_area": tfa,
        "h_t_w_per_k": round(ht, 3),
        "h_v_w_per_k": round(hv, 3),
        "long_wave_conductance_sky_w_per_k": round(g_lw_sky, 3),
        "long_wave_conductance_air_w_per_k": round(g_lw_air, 3),
        "long_wave_losses_kwh": round(annual_lw, 1),
        "time_constant_h": round(tau, 1),
        "mean_envelope_u": round(mean_envelope_u(b), 4),
        "heating_demand_kwh": round(annual_heat, 1),
        "cooling_demand_kwh": round(annual_cool, 1),
        "specific_heating_demand_kwh_m2": round(shd, 2),
        "specific_cooling_demand_kwh_m2": round(scd, 2),
        "heating_load_w_m2": round(heating_load, 2),
        "overheating_frequency_pct": round(overheating, 1),
        "monthly": monthly,
        "primary_energy": per,
        # ── MSO-T3/T4/T5: mechanical systems outputs ──────────────────────────────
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
        "model_limitations": _monthly_model_limitations(),
        "certification": {
            "heating_ok": heating_ok,
            "cooling_ok": cooling_ok,
            "airtightness_ok": airtight_ok,
            "overheating_ok": overheating_ok,
            "per_ok": per_ok,
            "per_class": per["per_class"],
            "passive_house_demand_side": demand_side_ok,
            "passive_house": passive_house,
            "note": "Design-stage estimate — not a certification. PER uses a transparent "
                    "simplified systems model and overheating is a monthly-method estimate "
                    "(see engine.py), not certified PHPP outputs.",
        },
    }


def _overheating_frequency(b: Building, clim: Climate, monthly: list, h: float) -> float:
    """Documented monthly-method estimate of the overheating frequency (% of the year > 25 °C).

    The monthly method cannot resolve hourly temperatures, so this is a transparent proxy:
    for each month we estimate the free-floating mean indoor temperature
    T_ff = T_e + (Q_solar + Q_internal) / (H · hours), and count the share of the year in
    which T_ff exceeds the 25 °C comfort threshold, ramped over a 2 K band. Not a substitute
    for PHPP's certified overheating frequency.
    """
    if h <= 0:
        return 0.0
    days_over = 0.0
    for m, row in enumerate(monthly):
        gains_wh = (row["solar_gains_kwh"] + row["internal_gains_kwh"]) * 1000.0
        t_ff = clim.ext_temp[m] + gains_wh / (h * HOURS[m])
        frac = max(0.0, min((t_ff - 25.0) / 2.0, 1.0))
        days_over += DAYS[m] * frac
    return 100.0 * days_over / 365.0


def _overheating_frequency_hourly(b: Building, clim: Climate, monthly: list,
                                   h: float, c_m: float) -> float:
    """PHPP Summer-worksheet-style hourly overheating estimate.

    Splits monthly radiation into hourly values via Collares-Pereira-Rabl, runs
    thermal dynamics at 1h resolution. Captures shading (per-window, per-hour),
    thermal mass (spec_heat_capacity), and night ventilation (vent_design_ach) —
    which the monthly proxy cannot model. Returns overheating frequency as
    % of year > 25 °C.

    Shading model (G7 fix, ISO 52016-1 §6.4):
    - Geometric shading (f_horizon × f_overhang × f_reveal) is applied to the
      monthly window solar gain BEFORE hourly disaggregation — these factors are
      constant across all hours.
    - Movable shading (f_movable = Window.shading_factor) is applied per-window
      and per-hour during daytime (07:00–19:00) only, modelling operational
      blinds/curtains that can be opened at night.
    - Opaque sol-air solar gain receives no window shading.

    ALL windows contribute — the old code read only windows[0].shading_factor and
    double-counted the movable factor (it was already baked into solar_gains_kwh
    via effective_shading())."""
    if h <= 0 or c_m <= 0:
        return _overheating_frequency(b, clim, monthly, h)

    tfa = max(b.treated_floor_area, 1.0)
    hours_above = 0
    total_hours = 0

    lat = clim.lat
    for m_idx in range(12):
        t_ext_mean = clim.ext_temp[m_idx]
        # Simple diurnal range: 8 K for most climates
        diurnal = 8.0

        # sinusoidal outdoor temp peaking at 15:00
        hourly_t = [t_ext_mean + 0.5 * diurnal * math.sin(math.pi * (hr - 6.0) / 12.0)
                    for hr in range(24)]

        # ── per-window geometric solar gains (ISO 52016-1 §6.4) ──────────────────
        # Geometric shading = f_horizon × f_overhang × f_reveal  (per-month when
        # auto-shading is active; constant manual values otherwise).
        # The movable factor (shading_factor) is applied per-hour below.
        window_geo_kwh: list[tuple[float, float]] = []  # (geometric_kwh, movable_factor)
        for w in b.windows:
            a_glass = w.area * (1.0 - w.frame_fraction)
            i_s = (w.irradiation_override[m_idx] if w.irradiation_override
                   else clim.irradiation(w.orientation, m_idx))
            unshaded = a_glass * w.g_value * F_W * i_s
            # Use auto-shading geometric factor when available, else manual product
            if w._monthly_shading is not None and 0 <= m_idx < len(w._monthly_shading):
                geo_factor = w._monthly_shading[m_idx]
            else:
                geo_factor = w.shading_horizon * w.shading_overhang * w.shading_reveal
            geometric = unshaded * geo_factor
            window_geo_kwh.append((geometric, w._seasonal_movable(m_idx, clim.lat)))

        # Opaque sol-air solar gain (kWh) — no window shading applied.
        # Short-wave absorption only, matching PHPP's positive "Solar opak" convention
        # (the long-wave sky-loss term is omitted — see _opaque_solar_month).
        opaque_solar_kwh = _opaque_solar_month(b, clim, m_idx)

        g_geometric = sum(g for g, _ in window_geo_kwh) + opaque_solar_kwh

        # ── Collares-Pereira-Rabl hourly disaggregation ──────────────────────────
        doy = 15 + 30 * m_idx
        dec = math.radians(23.45 * math.sin(2 * math.pi * (284 + doy) / 365.0))
        lat_rad = math.radians(lat)
        ws = math.acos(max(-1.0, min(1.0, -math.tan(lat_rad) * math.tan(dec))))
        a_cpr = 0.409 + 0.5016 * math.sin(ws - 1.047)
        b_cpr = 0.6609 - 0.4767 * math.sin(ws - 1.047)

        # CPR r_t values (dimensionless fractions, sum ≈ 1 over 24 h)
        cpr_vals: list[float] = []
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
            cpr_vals.append(r)
            rad_sum += r

        # Hourly fractions (0..1, sum to 1) — same distribution for all windows
        if rad_sum > 0 and g_geometric > 0:
            hourly_frac = [r / rad_sum for r in cpr_vals]
        else:
            hourly_frac = [0.0] * 24

        # ── internal gains (W) ───────────────────────────────────────────────────
        ig = b.internal_gains_cooling or b.internal_gains
        q_internal = ig * tfa

        # ── loss coefficients ────────────────────────────────────────────────────
        h_t_per_k = h
        vol = b.net_volume if b.net_volume > 0 else tfa * b.clear_height
        h_v_per_k = CP_RHO_AIR * vol * b.vent_design_ach
        h_total = h_t_per_k + h_v_per_k

        # ── hourly thermal simulation ────────────────────────────────────────────
        t_indoor = t_ext_mean
        for hr in range(24):
            t_ext = hourly_t[hr]

            # Solar gain with per-window movable shading (daytime only, ISO 52016-1)
            q_solar = 0.0
            if g_geometric > 0 and hourly_frac[hr] > 0:
                # g_geometric is the *monthly* solar gain (kWh/month); divide by the
                # days in the month to get the representative *daily* gain before the
                # Collares-Pereira-Rabl hourly disaggregation.  Omitting this made the
                # hourly gain ~30× too large (a full month of sun in one hour), which
                # inflated the overheating frequency (V1/G9 fix).
                hour_scale = g_geometric * 1000.0 * hourly_frac[hr] / DAYS[m_idx]  # Wh for this hour
                # Window contributions: geometric × temporal movable shading
                for geo_kwh, movable in window_geo_kwh:
                    sf_hr = movable if 7 <= hr <= 19 else 1.0
                    q_solar += hour_scale * (geo_kwh / g_geometric) * sf_hr
                # Opaque contribution: no window shading
                if opaque_solar_kwh > 0:
                    q_solar += hour_scale * (opaque_solar_kwh / g_geometric)

            q_loss = h_total * (t_indoor - t_ext)
            q_gain = q_solar + q_internal
            t_indoor += (q_gain - q_loss) / c_m

            # Passive cooling: summer window-opening when the zone overheats, plus
            # night ventilation (outside daytime hours) when T_ext < T_indoor.
            # PHPP's Summer sheet assumes occupants open windows when the free-running
            # temperature exceeds 25 °C, shedding the excess heat and capping the
            # temperature near the comfort limit (ISO 52016-1 §6.5).
            if t_indoor > 25.0 and t_ext < t_indoor:
                cool_ach = SUMMER_WINDOW_ACH  # window opening (free cooling)
            elif not (7 <= hr <= 19) and t_ext < t_indoor:
                cool_ach = b.vent_design_ach + b.night_vent_ach
            else:
                cool_ach = 0.0
            if cool_ach > 0:
                cool_factor = cool_ach / max(b.vent_design_ach, 0.4)
                t_indoor -= h_total * cool_factor * (t_indoor - t_ext) / c_m

            if t_indoor > 25.0:
                hours_above += 1
            total_hours += 1

    return 100.0 * hours_above / max(total_hours, 1)


def _use_hourly_overheating(b: Building) -> bool:
    """Return True when the user/copilot is actively managing overheating — i.e.,
    when shading or thermal-mass parameters differ from defaults. The hourly
    method captures their effect; the monthly proxy cannot.

    Checks ALL windows (not just windows[0]) — a multi-facade building with one
    shaded orientation should still trigger the hourly path (G7 fix).
    """
    if not b.windows:
        return False
    any_low_shading = any(
        w.shading_factor < 0.85 or
        (w.shading_factor_summer is not None and w.shading_factor_summer < 0.85)
        for w in b.windows
    )
    return (any_low_shading                 # any window has shading below default
            or b.spec_heat_capacity > 90    # thermal mass above standard
            or b.vent_design_ach > 0.45     # night ventilation boosted
            or b.night_vent_ach > 0)        # MSO-T5: passive cooling night-flush active


def _resolve_per_factors(clim: Optional[Climate] = None) -> dict:
    """Resolve country-specific PER factors from climate data or fallback defaults.

    PWE-T5: When the climate record carries per_factors (from the BODYE climate dataset),
    use them for accurate country-specific PER computation.  Falls back through the
    PER_FACTOR_COUNTRY_DEFAULTS lookup by country code, then to the hard-coded
    representative values.  This ensures Plus/Premium targeting uses the correct
    country-specific grid-carbon and fuel factors.

    Returns a dict with keys 'electricity', 'gas', 'biomass' used in _primary_energy().
    """
    if clim is not None and clim.per_factors:
        pf = clim.per_factors
        # Climate dataset stores 5 PER factor values:
        #   per_factor_1: electricity grid mix (used for household, appliances)
        #   per_factor_2: displacement electricity
        #   per_factor_3: fossil fuels (gas, oil) — used for boiler/SCOPs
        #   per_factor_4: biomass
        #   per_factor_5: district heating
        elec = pf.get("per_factor_1")
        gas = pf.get("per_factor_3")
        biomass = pf.get("per_factor_4")
        if elec is not None and gas is not None:
            return {"electricity": float(elec), "gas": float(gas),
                    "biomass": float(biomass) if biomass is not None else float(gas) * 0.6}

    # Fallback: lookup country from climate metadata
    if clim is not None and clim.country:
        cc = str(clim.country).upper().strip()
        if cc in PER_FACTOR_COUNTRY_DEFAULTS:
            return dict(PER_FACTOR_COUNTRY_DEFAULTS[cc])

    # Ultimate fallback: hard-coded representative defaults
    return {
        "electricity": PER_FACTOR_HOUSEHOLD,  # 1.7
        "gas": PER_FACTOR_HEATING,            # 1.3
        "biomass": 0.2,                       # PHPP biomass default
    }


def _primary_energy(b: Building, shd: float, scd: float,
                    dhw_net_kwh_m2a: Optional[float] = None,
                    pv_gen_kwh_m2a: Optional[float] = None,
                    clim: Optional[Climate] = None) -> dict:
    """Transparent simplified PER / primary-energy model (kWh/m²·a).

    Final energy per end-use → PER via representative BODYE PER factors. Space heating and
    DHW are delivered by a heat generator with a seasonal performance factor (SPF);
    cooling and household electricity are treated as electricity. PV generation is
    credited in PER terms. This classifies Classic/Plus/Premium at design stage; it is
    NOT a substitute for a certified PHPP PER calculation.

    When the Building has a ``compact_unit`` (MSO-T2), its COP/SEER values override
    the standalone heating_spf / dhw_spf / cooling_seer fields.  When
    ``dhw_net_kwh_m2a`` is provided (MSO-T4), it replaces the simple ``dhw_demand``
    with the full DHW energy including storage/circulation losses net of solar thermal.
    When ``pv_gen_kwh_m2a`` is provided (MSO-T3), it replaces the manual
    ``pv_generation`` field with the computed PV yield.

    PWE-T5: When ``clim`` is provided and carries per_factors, country-specific PER
    weighting is used instead of the hard-coded representative values.  This means
    Plus/Premium targeting evaluates against the correct national grid-carbon intensity.
    """
    # ── Resolve effective COP/SEER: compact_unit overrides standalone fields ────
    cu = b.compact_unit
    heating_cop = cu.heating_cop if cu is not None else b.heating_spf
    dhw_cop = cu.dhw_cop if cu is not None else b.dhw_spf
    cooling_seer = cu.cooling_seer if cu is not None else b.cooling_seer

    # DHW demand: full model (MSO-T4) when provided, else simple dhw_demand field
    effective_dhw = dhw_net_kwh_m2a if dhw_net_kwh_m2a is not None else b.dhw_demand

    # PV generation: computed model (MSO-T3) when provided, else manual pv_generation
    effective_pv = pv_gen_kwh_m2a if pv_gen_kwh_m2a is not None else b.pv_generation

    # PWE-T5: Resolve country-specific PER factors from climate
    per_f = _resolve_per_factors(clim)

    heat_final = shd / heating_cop if heating_cop > 0 else shd
    dhw_final = effective_dhw / dhw_cop if dhw_cop > 0 else effective_dhw
    cool_final = scd / cooling_seer if cooling_seer > 0 else scd
    household = b.household_electricity

    # PER demand: electricity-driven heating uses the electricity factor;
    # gas/biomass would use their respective factors.  For heat pumps with SPF > 1,
    # PER_FACTOR_HEATING represents the electricity footprint; for boilers (SPF < 1.5),
    # the gas/bio factor applies.  We use a blended approach: when heating_spf > 1.5,
    # the heat source is likely a heat pump → electricity factor; otherwise gas.
    if heating_cop > 1.5:
        heat_per_factor = per_f["electricity"]
    else:
        heat_per_factor = per_f["gas"]

    # DHW: similar logic — heat pump DHW → electricity; boiler → gas
    if dhw_cop > 1.5:
        dhw_per_factor = per_f["electricity"]
    else:
        dhw_per_factor = per_f["gas"]

    per_demand = (heat_final * heat_per_factor
                  + dhw_final * dhw_per_factor
                  + (household + cool_final) * per_f["electricity"])
    per_generation = effective_pv * PER_FACTOR_PV

    # Class logic (BODYE Criteria v10c), on PER demand + renewable generation.
    if per_demand <= PER_PREMIUM_MAX and per_generation >= RENEWABLE_PREMIUM_MIN:
        per_class = "Premium"
    elif per_demand <= PER_PLUS_MAX and per_generation >= RENEWABLE_PLUS_MIN:
        per_class = "Plus"
    elif per_demand <= PER_CLASSIC_MAX:
        per_class = "Classic"
    else:
        per_class = "—"

    return {
        "per_demand_kwh_m2a": round(per_demand, 1),
        "per_generation_kwh_m2a": round(per_generation, 1),
        "heating_final_kwh_m2a": round(heat_final, 1),
        "dhw_final_kwh_m2a": round(dhw_final, 1),
        "cooling_final_kwh_m2a": round(cool_final, 1),
        "household_kwh_m2a": round(household, 1),
        "pv_generation_kwh_m2a": round(effective_pv, 1),
        "heating_cop_used": round(heating_cop, 2),
        "dhw_cop_used": round(dhw_cop, 2),
        "cooling_seer_used": round(cooling_seer, 2),
        "per_class": per_class,
        "per_factors_used": {
            "electricity": round(per_f["electricity"], 2),
            "gas": round(per_f["gas"], 2),
            "biomass": round(per_f["biomass"], 2),
            "source": ("climate_data" if (clim is not None and clim.per_factors)
                       else "country_defaults" if (clim is not None and clim.country
                            and str(clim.country).upper().strip() in PER_FACTOR_COUNTRY_DEFAULTS)
                       else "representative_defaults"),
        },
    }
