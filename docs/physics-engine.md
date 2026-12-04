# Physics engine (ISO 52016-1, Python)

## 1. Purpose and status

**This engine is not the source of the numbers the copilot reports.** The platform grounds its answers on the customer's own PHPP workbook: a lever is written into a copy, LibreOffice recalculates the customer's own formulas, and the KPI is read back out of their cells — see [phpp-graph.md](phpp-graph.md). That path never consults this module.

`ai-svc/app/engine.py` is a separate, self-contained ISO 52016-1 (EN ISO 13790 lineage) model. It exists so a design can be computed from a *dict* — no workbook, no LibreOffice, no license — and it serves the import, validation, reporting and certification-pack paths.

**Who imports `app/engine.py`** (production code, measured):

| Module | Why |
|---|---|
| `app/data.py` | `climate_to_engine()`; `engine.MONTHS` as the monthly column order |
| `app/phpp_importer.py` | maps an extracted workbook to a `Building` dict; `build_and_calculate()` |
| `app/error_scanner.py` | runs the model so certification rules have KPIs to judge |
| `app/shading.py` | reads `Window` geometry, writes `_monthly_shading` |
| `app/uncertainty.py` | Monte-Carlo propagation over the deterministic result |
| `app/certification_pack.py` | consumes the result dict; uses `engine.MONTHS` / `engine.DAYS` |
| `app/engine_hourly.py` | the 8760 method — shares the same dataclasses |

**Live HTTP routes** reaching `engine.calculate()`: `POST /calculate` (`?uncertainty=true` switches to `uncertainty.calculate_with_uncertainty`), `POST /report`, `POST /certification/generate-pack`, and `POST /scan-errors` when the request carries a `building` dict *and* a `climate_uid`. See [api.md](api.md).

**No agent tool runs this engine.** None of the 28 tools in `app/tool_schemas.py` calls `engine.calculate`. The closest, `audit_file`, calls `error_scanner.scan_file(path)` with no `climate_uid`, so the workbook is imported and the rule scan runs but the energy model does not. `app/phpp_parity.py` has no production caller either; only its tests exercise it.

Every output carries *"Design-stage estimate — not a certification"*, and both `calculate()` and `calculate_hourly()` return a deterministic `model_limitations` list naming the levers the method cannot move.

---

## 2. The model

Plain dataclasses in `app/engine.py`. `building_from_dict()` is the single builder every caller uses, so a route and the importer cannot drift. It applies **no physical defaults** — an absent key becomes 0.0, which is deliberately nonsensical rather than plausibly wrong.

### `Climate`

| Field | Unit | Notes |
|---|---|---|
| `id`, `name`, `country` | — | provenance; `country` selects the PER-factor fallback |
| `ext_temp` | °C | 12 monthly means |
| `rad_north/east/south/west/horizontal` | kWh/(m²·month) | monthly irradiation per orientation |
| `heating_design_temp` | °C | design-day temperature; `min(ext_temp)` when absent |
| `lat`, `lon` | ° | solar geometry, hemisphere detection |
| `sky_temp` | °C | monthly mean; Swinbank estimate when absent |
| `epw_file_path` | path | when set, the hourly method reads real TMY instead of synthesising |
| `per_factors` | — | `per_factor_1..5` from the Body E climate record |

### `Building` — envelope and balance

| Field | Unit | Default |
|---|---|---|
| `treated_floor_area` | m² | — |
| `n50` | h⁻¹ | — |
| `net_volume` / `clear_height` | m³ / m | 0.0 / 2.5 (volume falls back to TFA × height) |
| `indoor_temp_heating` / `indoor_temp_cooling` | °C | 20.0 / 25.0 |
| `internal_gains` / `internal_gains_cooling` | W/m² | 2.1 / falls back to `internal_gains` |
| `spec_heat_capacity` | Wh/(m²·K) | 84.0 |
| `infiltration_e` | — | 0.07 (infiltration share of n50) |
| `vent_design_ach` / `night_vent_ach` | h⁻¹ | 0.4 / 0.0 |
| `hrv_effective` | 0–1 | 0.0 |
| `floor_width` / `floor_depth` | m | None → square-footprint perimeter |
| `ground_model` | `GroundModel` | None → engine ISO 13370 defaults |
| `moisture_buffer_mass_kg_per_m2` | kg/m² | 0.0 (hourly latent balance only) |

**Systems (simplified, PER only):** `dhw_demand` 15.0 and `household_electricity` 15.0 kWh/(m²·a); `heating_spf` 2.5, `dhw_spf` 2.3, `cooling_seer` 2.5 (dimensionless); `pv_kwp` kWp with `pv_orientation`, or the flat `pv_generation` kWh/(m²·a); `solar_thermal_m2` m²; `dhw_storage_volume_l` l, `dhw_storage_ua_w_k` W/K, `dhw_circulation_loss_w` W; `compact_unit` (`CompactUnit`), whose COP/SEER override the standalone SPF fields.

**Elements.** `OpaqueComponent` — `area` m², `u_value` W/(m²·K), `boundary` (`exterior` | `ground` | `unconditioned`), optional `reduction_factor`, optional `orientation` + `absorptivity` (0.6) for the sol-air gain, `sky_view_reduction` (1.0) for the long-wave exchange. `Window` — `area` m², `u_installed` W/(m²·K), `g_value`, `frame_fraction`, `orientation`, four shading factors (`shading_factor` movable, `shading_horizon`, `shading_overhang`, `shading_reveal`), optional `shading_factor_summer`, optional `u_frame` / `frame_area` / `frame_shading`, optional `irradiation_override` (12 values). `ThermalBridge` — `psi` W/(m·K) × `length` m × `reduction_factor`. `PointThermalBridge` — `chi` W/K × `count`.

**Structure.** `calculate(b, clim, method="monthly")` pre-computes auto-shading (`_ensure_auto_shading`) and the two month-independent long-wave conductances, loops 12 months, then finishes with the design-day load, overheating, PV / solar-thermal / DHW auxiliaries, PER and the certification verdict. `method="hourly"` delegates the whole call to `engine_hourly.calculate_hourly`.

---

## 3. The monthly balance

Constants: `CP_RHO_AIR = 0.34` Wh/(m³·K), `TAU_0 = 16.0` h, `F_W = 0.85`, `H_RE = 5.0` and `H_CONV_E = 15.0` W/(m²·K) with `EMISSIVITY_EXT = 0.9` giving `H_EXT = 19.5` W/(m²·K), `R_SE = 0.04` and `R_SI_FLOOR = 0.17` m²K/W, `GROUND_LAMBDA = 2.0` W/(m·K).

### Transmission and ventilation — `h_t()`, `h_v()`, `_effective_reduction()`

```
H_T = Σ_opaque A·U·f_x + Σ_win A·U_w·f_x + Σ_ψ ψ·L·f_x + Σ_χ χ·n          [W/K]

f_x (opaque) = explicit reduction_factor, else
               1.0  exterior | ground_reduction_factor()  ground | 0.5  unconditioned
f_x (window) = reduction_factor, default 1.0   (no automatic ground path)

n_mech = vent_design_ach·(1 − clamp(hrv_effective, 0, 1))
n_infil = n50 · infiltration_e
H_V = 0.34 · V · (n_mech + n_infil)      V = net_volume, else TFA · clear_height
```

### Dynamics, degree hours, losses and gains

```
C_m = spec_heat_capacity · TFA  [Wh/K]      τ = C_m/(H_T+H_V)  [h]      a = 1 + τ/16

Gt_h(m) = 0.024·(T_i,heat − T_e(m))·days(m)                    [kKh]
Q_T = H_T·Gt_h        Q_V = H_V·Gt_h                           [kWh]
Q_L(m) = Q_T + Q_V + Q_lw(m) + Σ_ground Q_periodic(m)
Q_G(m) = Q_solar(m) + Q_opaque(m) + internal_gains·TFA·hours(m)/1000
```

`0.024` is 24 h × 10⁻³ kW/W, so W/K × kKh yields kWh.

### Long-wave correction — `_lw_transmission_conductances()`, `_sky_temp_for_month()`

Two month-independent conductances, accumulated per exterior surface with area `A`, U-value `U` and sky-view factor `f_sky` (`_sky_view_factor()`: 1.0 horizontal, 0.5 vertical, 0.0 unset, times `sky_view_reduction`; windows use the glazing area and `shading_factor`):

```
h_r = ε·f_sky·H_RE          h_c = H_CONV_E + ε·(1 − f_sky)·H_RE
D   = 1 + (h_r + h_c)·(1/U − R_SE)
G_sky += (h_r/D)·A          G_air += (h_c/D − U)·A
Q_lw(m) = G_sky·0.024·(T_i − T_sky(m))·days + G_air·Gt_h(m)
T_sky   = stored value, else Swinbank (1963): 0.0552·(T_air+273.15)^1.5 − 273.15
```

### Solar gains — `_solar_month()`, `_opaque_solar_month()`, `_solair_reduction()`

```
Q_solar(m) = Σ_win A·(1 − frame_fraction)·g·f_sh(m)·0.85·I(orientation, m)

r(U) = (1/H_EXT)/(1/U − R_SE + 1/H_EXT)              inward-conduction fraction
Q_opaque(m) = Σ_elem  A·α·sky_view_reduction·r(U)·I(orientation, m)
            + Σ_frame A_f·0.25·r(U_frame)·f_frame·I(orientation, m)
```

`f_sh(m)` is `Window.effective_shading_monthly()`: the auto-computed per-month geometric product when `shading.auto_shade_windows()` has populated `_monthly_shading`, else `f_horizon·f_overhang·f_reveal`, times the movable factor. `_seasonal_movable()` selects `shading_factor_summer` for May–Sep (northern hemisphere) or Nov–Mar (southern) when set. The opaque term is short-wave only — the long-wave loss lives in the correction above; only elements with `boundary == "exterior"` and an explicit `orientation` contribute, and a frame term is added only for windows carrying a `u_frame`.

### Utilisation factors and demand — `_gain_util()`, `_loss_util()`

EN ISO 13790 Annex C, verbatim, with `γ = Q_G/Q_L`:

```
η_gain(γ,a)   = 1 for γ ≤ 0;  a/(a+1) for γ = 1;  (1 − γ^a)/(1 − γ^(a+1)) otherwise
η_loss(γ_c,a) = 1 for γ_c ≤ 0; a/(a+1) for γ_c = 1; (1 − γ_c^−a)/(1 − γ_c^−(a+1)) otherwise

Q_H(m) = max(Q_L − η_gain·Q_G, 0)          γ = 0 and Q_H = 0 when Q_L ≤ 0
Gt_c(m) = 0.024·(T_i,cool − T_e(m))·days   Q_L_c = (H_T+H_V)·Gt_c   (may be negative)
Q_G_c   = Q_solar + Q_opaque + ihg_cooling·TFA·hours/1000
Q_C(m)  = max(Q_G_c − η_loss·Q_L_c, 0)
SHD = Σ Q_H / TFA        SCD = Σ Q_C / TFA                       [kWh/(m²·a)]
```

A negative `Q_L_c` (net ingress, `T_e > T_i,cool`) gives `γ_c < 0`, hence `η_loss = 1`, hence `Q_C = Q_G_c + |Q_L_c|` — all the ingress plus the gains must be removed. That is the sign handling; no branch is needed.

### Ground coupling — `ground_reduction_factor()`, `u_slab_iso_13370()`, `_periodic_ground_heat_flow()`

```
B'  = A/(0.5·P)
d_t = w + λ_g·(R_si + 1/U_construction + R_se)         w = 0.3, R_si = 0.17, R_se = 0.04
      + λ_g·R'_edge·min(D/(0.5·B'), 1)                 when edge insulation is given
d_t <  B' :  U_slab = (2λ_g/(πB' + d_t))·ln(πB'/d_t + 1)
d_t >= B' :  U_slab = λ_g/(0.457·B' + d_t)
f_g = clamp(U_slab/U_construction, 0.05, 1.0)
```

`P` comes from `GroundModel.exposed_perimeter_m`, else `Building.exposed_perimeter()`: `2·(floor_width + floor_depth)` when both are set, else the square-footprint estimate `4·√A`.

The seasonal term (ISO 13370 §8) is **simplified in two named places**: it reuses the steady `U_slab` as the periodic transmittance, and the amplitude attenuation is the fixed constant `0.70` rather than ISO 13370 eq. (22)–(23).

```
δ = √(λ_g·T_year/(π·ρc)) ≈ 3.17 m at the defaults
m_lag = 7.5 months (northern hemisphere), 1.5 (southern)
T_g(m) = T_mean + 0.70·ΔT_annual·cos(2π(m − m_lag)/12)     ΔT = (max − min)/2
Q_per(m) = A·U_slab·(T_g(m) − T_mean)·hours(m)/1000
```

It returns 0 when the annual swing is below 0.5 K. Full 3D ground heat transfer is not modelled.

### Heating load — `_design_solar_w()`

```
P_solar,design = Σ_win A·(1 − frame_fraction)·g·f_sh·0.85·I_design(orientation)
I_design = 5 W/m² north/east/west, 10 W/m² south/horizontal
P_load = max(H·(T_i,heat − T_design) − P_solar,design − internal_gains·TFA, 0)   [W]
heating_load_w_m2 = P_load / TFA
```

The design radiation is a cold-overcast-day value, not the coldest-month average. The hourly path computes the same load from the coldest month's average solar instead, so the two methods differ on this KPI by construction.

### PER / primary energy — `_primary_energy()`, `_resolve_per_factors()`

```
heat_final = SHD/heating_cop     dhw_final = DHW_net/dhw_cop
cool_final = SCD/cooling_seer    household = household_electricity
PER_demand = heat_final·f_heat + dhw_final·f_dhw + (household + cool_final)·f_elec
PER_gen    = PV · 1.0
```

`f_heat` / `f_dhw` are the electricity factor when the respective COP > 1.5, else the gas factor. Factors resolve in three tiers, reported as `per_factors_used.source`: the climate record's `per_factor_1/3/4`, then `PER_FACTOR_COUNTRY_DEFAULTS` by ISO country code (30 countries), then the representative constants 1.7 / 1.3 / 0.2. `DHW_net = max(dhw_demand + storage + circulation losses − solar thermal, 0)` from `_compute_dhw_auxiliary()` and `_compute_solar_thermal_contribution()`. PV is `pv_kwp · I(pv_orientation, m) · 0.80` per month when `pv_kwp > 0`, else the flat `pv_generation`.

Classes: Premium ≤ 30 with generation ≥ 120, Plus ≤ 45 with ≥ 60, Classic ≤ 60, otherwise `"—"`. The demand-side verdict is `SHD ≤ 15 or load ≤ 10`, `SCD ≤ 15`, `n50 ≤ 0.6`, `overheating ≤ 10 %`. This is a transparent simplification of PHPP's load-matching PER methodology, not a substitute for it.

---

## 4. Overheating and the hourly path

**Monthly proxy — `_overheating_frequency()`.**

```
T_ff(m) = T_e(m) + (Q_solar + Q_internal)·1000/(H·hours(m))
frac(m) = clamp((T_ff(m) − 25)/2, 0, 1)
overheating_pct = 100·Σ days(m)·frac(m)/365
```

**Representative-day estimate — `_overheating_frequency_hourly()`.** Selected by `_use_hourly_overheating()` when the design is actively managing overheating: any window with `shading_factor < 0.85` (or a summer factor below it), `spec_heat_capacity > 90`, `vent_design_ach > 0.45`, or `night_vent_ach > 0`. It simulates **one representative day per month — 288 hourly steps, not 8760**: sinusoidal outdoor temperature (8 K diurnal range, peak 15:00), monthly solar disaggregated by **Collares-Pereira-Rabl (1979)**, geometric shading applied before disaggregation and movable shading only during 07:00–19:00, a single-node `C_m·dT` update, and passive cooling (`SUMMER_WINDOW_ACH = 4.0` h⁻¹ above 25 °C when outside is cooler; `vent_design_ach + night_vent_ach` outside daylight hours). The result is the share of simulated hours above 25 °C.

**Full 8760 method — `app/engine_hourly.py`.** `calculate_hourly()` returns the same top-level dict shape as the monthly method plus a sensible/latent cooling split, `method`, `hours_simulated` and `max_hourly_latent_w`.

- *Climate:* `hourly_climate_from_epw()` when `Climate.epw_file_path` resolves, else `synthesise_hourly_climate()` — sinusoidal temperature, CPR solar disaggregation, and outdoor RH inferred from a 70 % monthly mean held at constant dewpoint over the diurnal cycle.
- *Solar decomposition from EPW:* Spencer (1971) declination and equation of time, Duffie & Beckman incidence angle, and an **isotropic-sky** model — beam `DNI·max(0, cosθ)`, diffuse `DHI·(1 + cos β)/2`, ground-reflected `GHI·0.2·(1 − cos β)/2` — evaluated per hour for the five canonical planes.
- *Thermal balance* (`run_hourly`), ideal perfect control per ISO 52016-1 §6.4: take the free-float temperature from `C_m·dT = Q_solar + Q_int − H_T·(T_i − T_e) − H_V·(T_i − T_supply) − Q_lw`, then supply exactly `C_m·(T_set − T_free)` of heating or extract `C_m·(T_free − T_cool)` of sensible cooling. `T_supply = T_e + η·(T_i − T_e)`, with `_mvhr_bypass_active()` disabling recovery for free cooling when cooling is needed, `12 °C ≤ T_e ≤ 22 °C` and `T_e < T_i`.
- *Internal gains* follow ASHRAE residential weekday/weekend 24-hour fraction profiles.
- *Latent balance:* a per-hour psychrometric balance over occupancy moisture (3.0 g/(h·m²) base, same diurnal profile), infiltration and mechanical ventilation. The effective moisture mass is the zone dry-air mass plus `moisture_buffer_mass_kg_per_m2 · TFA` (ISO 52016-1 Annex G), so buffering lowers the peak dehumidification rate. MVHR is sensible-only — no moisture recovery on either branch.
- *Overheating* is the true count of simulated hours above 25 °C over 8760. *Long-wave* reuses `engine._lw_transmission_conductances()` and the monthly sky temperature, so both methods carry the same long-wave physics.
- The monthly series it reports is **reconstructed for output-shape parity**: heating and cooling come from the hourly accumulators, while the transmission, ventilation, long-wave and solar columns are recomputed with the monthly formulas.

---

## 5. Climate data

`app/data.py` loads `body_e_extracted_data/` once at startup through the parsers in `data/load_body_e_extract.py`. Measured on this checkout: **1,009 climate records** (`body_e_extracted_data/climate/climate_datasets.csv`), 1,441 components, 6,388 buildings — see [data.md](data.md).

`Store.get_climate(uid)` dispatches on the uid prefix: `EPW:` parses the indexed file via `epw.parse_epw()`, `ERA5:lat,lon` snaps to the reanalysis grid via `era5.lookup()`, anything else is a Body E record keyed `country:id`. `Store.resolve_phpp_climate()` maps a raw PHPP station uid (e.g. `NL0003c-De Bilt`) onto that key. `data.climate_to_engine()` builds the `Climate` dataclass, sets `heating_design_temp = min(ext_temp)`, and passes `per_factors` through.

`Store.nearest_climate(lat, lon)` is a three-tier fallback — PostGIS-accelerated when `db.USE_POSTGRES`, a haversine scan otherwise: a Body E station within 50 km, else an EPW station within 100 km, else the nearest Body E station, else the nearest EPW station, else ERA5, which is global and therefore always answers.

`app/epw.py` reads latitude, longitude and time zone from the EPW header, then produces either a monthly PHPP-shaped dict (`parse_epw`) or the raw 8760 vectors (`parse_epw_hourly`). Monthly irradiation on the five planes is transposed with Klein mean-day declinations (Spencer 1971), a beam tilt factor, an isotropic diffuse view factor and a ground-reflected term at albedo 0.2; sky temperature uses Swinbank. `epw.build_index()` scans the directory named by `PLATFORM_EPW_DIR`, defaulting to `data/epw/`. `app/era5.py` reads a pre-computed 0.25° monthly climatology from `data/era5/era5_climatology.npz` and reuses the same transposition. **Neither `data/epw/` nor `data/era5/` is present in this checkout**, so the EPW index is empty and the ERA5 tier is unavailable until those assets are supplied; the Body E tier is fully populated.

`app/geocode.py` resolves a Body E certified building's city + country to coordinates by matching against climate-station names, mapping vehicle-registration country codes to ISO-3166-1 alpha-2. A building it cannot match gets no coordinates and drops out of proximity searches.

---

## 6. Components and constructions

The engine takes **assembly** U-values, not layer build-ups: `OpaqueComponent.u_value` is the nominal construction U, attenuated to `U_slab` by ISO 13370 when the boundary is `ground`. Windows carry the installed `u_installed` (Uw) and `g_value` with a `frame_fraction`; the glazed area `A·(1 − frame_fraction)` drives solar gains while the full `area` drives transmission. A separate `u_frame` (plus optional `frame_area` and `frame_shading`) enables the frame sol-air term, and is added only when supplied because a generic window has its frame lumped into `u_installed`.

`app/shading.py` turns massing geometry into physics: `auto_shade_windows()` fills each window's `_monthly_shading` with the per-month product `f_horizon·f_overhang·f_reveal` derived from `overhang_depth` / `overhang_height` / `reveal_depth` and the site latitude, using Cooper (1969) declination, Duffie & Beckman solar position, and profile-angle shadow fractions sampled over daylight hours. Windows without `auto_shading` or without geometry keep their manual factors.

`app/junction_catalog.py` loads `data/junction_catalog.json` — **28 entries across 6 parametric junction types** (`vertical`, `floor_ceiling`, `base`, `parapet`, `corner`, `lifting_lug`) with 83 certified-product mappings. Linear entries become `ThermalBridge` (ψ · L), point entries `PointThermalBridge` (χ · n). Entries flagged *indicative* use conservative engineering defaults and are not FEM-verified.

`app/component_select.py` is **not an engine input path.** It operates on the customer's workbook — listing the options a validated cell legally accepts, refusing a non-member spelling, writing the pick through `resolve_input`, and proving a witness cell moved. It belongs to [phpp-graph.md](phpp-graph.md). The Body E certified-component datasets behind both worlds are described in [data.md](data.md).

---

## 7. Import and parity

`app/phpp_importer.py` opens a PHPP 10 `.xlsx`/`.xlsm` with openpyxl (`data_only=True`), extracts the workbook's INPUT named ranges (PHPP 10 defines roughly 2,215 across ~42 sheets), and maps them to a `Building` dict that `engine.building_from_dict()` accepts. Dedicated extractors cover the assembly and component catalogues, opaque components, windows (including the per-type thermal summary), thermal bridges, ventilation detail, ground detail and the systems block; a variant column can be selected explicitly or taken from `Varianten_aktive`. `extract()` returns `{building, meta}` — or `{error, detail, meta}`, never an exception — with `named_ranges_found/total` and `validation_warnings` in `meta`. `build_and_calculate()` runs the engine on the result; `validate_import()` adds the workbook's own `Output_*` KPIs for comparison.

`app/phpp_bridge.py` is the single anti-corruption layer over the `phpp-graph` sub-project: the only module under `app/` that imports `phpp.*`, raising `RecalcUnavailable` / `BrainUnavailable` rather than letting a missing LibreOffice or a missing brain break an import. `app/phpp_intelligent_extractor.py` was a version-agnostic alternative that reconnoitred sheet structure and mapped detected columns semantically instead of relying on named ranges. It had no caller anywhere — not under `app/`, not in a test — and was deleted on 2026-09-08 (W4.14).

`app/phpp_parity.py` compares the workbook's recalculated `Output_*` values against `engine.calculate()`. Its framing is deliberately tiered and it never blends the tiers into one number.

| Tier | Label | Band in code | Verdict emitted |
|---|---|---|---|
| 0 | `identity` | none | `identity` (expected ≈ 0 %) |
| 1 | `closed-form` | ±5.0 % (`_CLOSED_FORM_BAND_PCT`) | `within-band` / `outside-band` |
| 2 | `monthly-balance` | ±15.0 % (`_MONTHLY_BAND_PCT`) | `within-band` / `outside-band` |
| 3 | `system-dependent` | none | `structural-divergence-expected` |

`_KPI_TIER`: `n50` and `treated_floor_area` are tier 0; `specific_heating_demand_kwh_m2`, `heating_load_w_m2` and `specific_cooling_demand_kwh_m2` are tier 2; `per_demand_kwh_m2a`, `per_primary_kwh_m2a` and `overheating_frequency_pct` are tier 3. No KPI currently maps to tier 1.

What the module's own note asserts, and what it does not: **exact-value self-consistency** (LibreOffice recalc versus the cached Excel `Output_*` values) is ≤ 0.1 % and is verified on a **sampled ~200 cells**, not on the whole workbook — that, and only that, is what ±0.1 % refers to. **Engine-versus-workbook fidelity is the tiered band above, not a single figure**, and tier-3 KPIs are expected to diverge structurally from certified PHPP outputs. A missing key on either side is skipped, a zero workbook reference is skipped, `n_comparable` reports how many comparisons were actually made, and `overall_status` is always the string `"tiered-band"`.

---

## 8. Validation

| Suite | Tests | What it constrains |
|---|---|---|
| `ai-svc/tests/test_engine.py` | 51 | closed-form `H_T`/`H_V`, the PHPP long-wave and sol-air forms, monotonicities (setpoint, HRV, south vs north, sky temperature), ISO 13370 slab cases, seasonal shading, compact unit, PV, DHW, deterministic `model_limitations` |
| `ai-svc/tests/test_hourly.py` | 59 | 8760 shape, psychrometric identities, latent split and moisture buffering, monthly-vs-hourly agreement bands, EPW ingestion and fallback |
| `ai-svc/tests/test_bestest.py` | 9 | ASHRAE 140 / BESTEST cases 600, 900, 610 at ±15 % heating / ±20 % cooling against monthly-method reference values, plus heavy < light and hemisphere reversal |
| `ai-svc/tests/test_golden_vector.py` | 2 | the cross-language fixture |
| `ai-svc/tests/test_perimeter.py` | 9 | ISO 13370 exposed perimeter |
| `ai-svc/tests/test_junctions.py` | 21 | ψ and χ contributions to `H_T` |
| `ai-svc/tests/test_shading.py` | 30 | overhang / reveal / horizon factors and solar geometry |
| `ai-svc/tests/test_uncertainty.py` | 6 | Monte-Carlo bands |
| `ai-svc/tests/test_phpp_parity.py` | 12 | the tier table and skip behaviour |
| `ai-svc/tests/test_phpp_import.py` | 60 | workbook extraction into the `Building` model |
| `ai-svc/tests/test_climate_resolution.py` | 12 | station selection and uid dispatch |

**Golden vectors.** `ai-svc/tests/fixtures/golden_vector.json` is the fixture: one `Building` + `Climate` with expected `h_t` 59.667 W/K, `h_v` 10.37 W/K, SHD 26.86, SCD 13.27 kWh/(m²·a), heating load 18.38 W/m², overheating 37.0 %, PER demand 63.9 kWh/(m²·a), at a stated tolerance of **±1 %**. `test_golden_vector.py` freezes the Python engine against it. The constants were originally reconciled with a Rust port of the engine, since removed; that ±1 % was engine-to-engine parity, not PHPP parity.

**The test freezes the Python side, and once claimed more.** `test_golden_vector.py`'s second test was called `test_golden_vector_rust_engine_agrees` and its docstring claimed *"a pass here confirms bidirectional parity"* — while calling `E.calculate` and comparing against literals. It is now `test_golden_vector_python_engine_holds_the_cross_language_constants`, which is what it does: a regression freeze on the Python engine's numbers. The Rust port it was once reconciled against has since been removed.

**Consistency checks over an imported model.** `app/error_scanner.py` runs **37 rules** over a `Building` dict, labelled in five categories — A missing/default values, B physically implausible values, C certification failures, D modelling errors, E formula and integrity errors — and skips category C when no engine result is supplied. The rule count and the category labels are independent lists, so do not read "37 in five categories" as a partition. `scan_file()` adds a formula-integrity scan of the workbook itself; `diff_workbooks()` imports two files and diffs them to extract correction patterns.

**Uncertainty.** `uncertainty.calculate_with_uncertainty()` runs the deterministic engine once, then `n_samples` (default 1,000) perturbed samples at fixed seed 42. Nine tolerance priors — `wall_u`, `roof_u`, `floor_u`, `window_u` at CV 0.10; `window_g`, `hrv_effective` at 0.05; `n50`, `spec_heat_capacity` at 0.15; `psi` at 0.20 — are sampled independently as `value·(1 + ε)`, `ε ~ N(0, tol²)`, clamped to physical bounds. It reports P10/P50/P90 for the tracked KPIs under an added `uncertainty` key.

**Data quality.** `data_quality.validate_all()` runs at startup and behind `GET /data/quality`, applying `data.FIELD_BOUNDS` plus component-spec bounds (`UW`, `Ug`, `g`, `τvis`, `UD`) to the Body E extract and logging each out-of-range record, so extraction drift is visible rather than silent.

---

## 9. Removed adjacent work

- **`ai-svc/training/train_pinn.py`** — a surrogate trainer for a 14-input / 5-output MLP with masked multi-task loss, deleted 2026-09-08 (W4.14). It could not run: it imported `app.pinn_surrogate` for its feature and model definitions, and that module was never in the tree. No weights were tracked either. A surrogate of *this* engine would in any case not be a surrogate of a customer's workbook, which is what the platform grounds on.

---

## 10. Where to change things

**Add a climate source.** Write a parser returning the monthly dict shape `{id, name, country, lat, lon, monthly: {Text_Jan…, radN_Jan…, radS_…, radHoriz_…}}` — mirror `app/epw.py` or `app/era5.py`. Register a uid prefix in `Store.get_climate()`, add the stations to `Store._geo` so `nearest_climate()` can rank them, and decide the source's distance tier. Nothing in `engine.py` changes: `data.climate_to_engine()` is the only bridge, and a source without `per_factors` correctly falls through to the country defaults. Extend `tests/test_climate_resolution.py`.

**Change a physics term.** Edit the named function, not the monthly loop: `h_t` / `h_v` / `_effective_reduction` for conductances; `_solar_month` / `_opaque_solar_month` / `_solair_reduction` for gains; `_gain_util` / `_loss_util` for utilisation; `ground_reduction_factor` / `u_slab_iso_13370` / `_periodic_ground_heat_flow` for the ground; `_lw_transmission_conductances` for the long-wave correction; `_design_solar_w` for the load; `_primary_energy` / `_resolve_per_factors` for PER. If the change alters what the method can resolve, update `_monthly_model_limitations()` — an agent reads that list to decide which levers not to attempt. Adding a `Building` or `Window` field means adding it in **both** `building_from_dict()` and the matching Pydantic model in `app/main.py`, or the route silently drops it. `engine_hourly.py` reuses `E.h_t`, `E.h_v`, `E._lw_transmission_conductances`, `E._solar_month`, `E._opaque_solar_month` and `E._primary_energy`, so a change there propagates to the 8760 path — but its own inline sol-air term (`area·U·α·R_SE·I` in `run_hourly`) is a separate approximation and must be changed deliberately.

**Re-validate.** Run `tests/test_engine.py` and `tests/test_hourly.py` first, then `tests/test_golden_vector.py`. A golden-vector change is a **contract change**: update `ai-svc/tests/fixtures/golden_vector.json` deliberately rather than loosening the ±1 % tolerance. `tests/test_bestest.py` is the direction-and-magnitude guard against ASHRAE 140 — its tolerances encode the known systematic bias of a quasi-steady-state monthly method against hourly reference tools, so a failure there means the bias moved. Then run the full backend gate; see [development.md](development.md).
