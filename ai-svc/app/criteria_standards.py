"""The BODYE criteria and EnerPHit component-method tables AS THE WORKBOOK HOLDS
THEM — not a BODYE constant this platform invents.

Motivation: conversation 787d964f7cff, turn 3 — "check it against the EnerPHit
component method instead of Classic." `check_compliance`
only ever read the ACTIVE limit column (K) beside each KPI, which follows whichever
standard `Verification!T11` is currently set to (this file: "30-BODYE Low Energy
Building"), so the agent had no EnerPHit number anywhere in the file and answered
from the corpus, then from memory — wrong roof/door limits, invented post-package
U-values.

The fix is not a table of BODYE numbers: PHPP already carries the complete criteria
matrix for all four standards (`Verification!AL:AT`, rows 36-56) and the complete
EnerPHit building-component table for all seven climate zones (`AM:AS`, rows 61-78).
This module knows WHICH cells those are and HOW PHPP's own selection / masking /
rounding rules combine them — every NUMBER still comes from the caller's `values`
dict (a coordinate -> value map read off the loaded graph or off a recalculated
copy). No BODYE figure is a Python literal here.

Full derivation, cell by cell: docs/phpp-graph.md. The design this module encodes
is "read the tables, no recalc". `ai-svc/tests/fixtures/enerphit-cells.json` is the
source the row/column layout below was checked against.

Guardrails this module exists to hold the line on:
  * under the EnerPHit COMPONENT method (T11 = "21-...") BODYE applies NO
    heating-demand or heating-load criterion — `Verification!AO36`/`AO39` are the
    literal string "-" by design (the §1.3 "mask", `AG36 = AD11=21`). A caller must
    never print "limit 25 kWh/(m²a), verdict fail" for a component-method check;
    `build_criteria_table(..., include_heating=False)` is how that row is left out.
  * several limit cells (the cooling/PE/PER columns of every standard) are
    FUNCTIONS OF THE DESIGN through `Verification!Z43` (the ACTIVE n50 limit) and
    are only equal to "the EnerPHit number" under a stated condition — see
    `exactness_predicate`. Serving one of them as `limit_source: workbook` without
    checking the predicate first is the same right-cell-wrong-standard defect
    CLAUDE.md records for `ventilation_hr_efficiency`.
  * PHPP's own PER-by-class array (`AY55`/`AZ55`/`BA55` for EnerPHit,
    `AV55`/`AW55`/`AX55` for Passive House) is read directly rather than the
    class-selected `AO55`/`AM55`, because `AO55 = INDEX($AY$55:$BA$55,1,AC14)`
    silently follows whatever class `Verification!T14` happens to hold on THIS
    file — a caller asking "what's the EnerPHit Classic limit" wants `AY55`, not
    a number that changes if someone else's turn touches T14.
"""
from __future__ import annotations

import re
from typing import Any, Optional

# ── the selector (Verification!T11) and the cells that decode it ─────────────

SELECTOR_CELL = "Verification!T11"
SELECTOR_LABEL_CELL = "Verification!T10"
NEW_BUILD_CELL = "Verification!T9"
STANDARD_INDEX_CELL = "Verification!AC11"        # 1 PH, 2 EnerPHit, 3 LEB, 4 Other
METHOD_CODE_CELL = "Verification!AD11"            # 10/21/22/30/40
COMPONENT_METHOD_FLAG_CELL = "Verification!AA18"  # =AD11=21
NEW_BUILD_INDEX_CELL = "Verification!AC9"         # =VALUE(LEFT(T9,1)); 1 = new build

ZONE_CELL = "Climate!D13"

#: The four §1.3 path-1 cells: the EXACTNESS predicate for every selector-dependent
#: limit (cooling+dehum., PE, PER). "exact iff Z43==AO43 or (NOT AB30 AND AE16)" —
#: the rule a tool can apply without recomputing anything (docs/phpp-graph.md).
ACTIVE_N50_LIMIT_CELL = "Verification!Z43"
ENERPHIT_N50_LIMIT_CELL = "Verification!AO43"
MECHANICAL_COOLING_FLAG_CELL = "Verification!AB30"
STANDARD_PE_CRITERION_FLAG_CELL = "Verification!AE16"

#: Layout value-verification — cells whose TEXT proves this is the Verification
#: sheet's criteria block this module expects, checked before any number is
#: trusted (spec: "value-verify the layout ... if a check fails, return a
#: structured 'layout not recognised' instead of guessing").
_LAYOUT_CHECKS: dict[str, str] = {
    SELECTOR_LABEL_CELL: "Planned energy standard",
    "Verification!E59": "EnerPHit",
}

_STANDARD_NAME_BY_INDEX = {
    1: "passive_house", 2: "enerphit", 3: "bodye_low_energy_building", 4: "other",
}

STANDARDS: tuple[str, ...] = ("passive_house", "enerphit", "bodye_low_energy_building", "other")

#: Criterion / alternative column letters per standard, row 36-56 (docs §2).
_STANDARD_COLUMNS: dict[str, tuple[str, str]] = {
    "passive_house": ("AM", "AN"),
    "enerphit": ("AO", "AP"),
    "bodye_low_energy_building": ("AQ", "AR"),
    "other": ("AS", "AT"),
}

#: Row 36 only: the zone-indexed energy-demand-method base (`AV36:BB36`, zones
#: 1..7), selector-independent — read this instead of `AO36`, which PHPP masks to
#: "-" under the component method (§1.3's "mask, not a path").
_ZONE_ARRAY_ROW36_COLUMNS = ("AV", "AW", "AX", "AY", "AZ", "BA", "BB")

#: Row 55 (PER) by class: Classic / Plus / Premium, EnerPHit and Passive House.
#: "never AO55" — see module docstring.
_PER_CLASS_COLUMNS = {
    "enerphit": ("AY", "AZ", "BA"),
    "passive_house": ("AV", "AW", "AX"),
}
_PER_ROW = 55


def _vc(col: str, row: int) -> str:
    return f"Verification!{col}{row}"


# ── the criteria matrix (Verification rows 36-56) ─────────────────────────────

CRITERIA_ROWS: tuple[dict[str, Any], ...] = (
    {"key": "specific_heating_demand", "row": 36, "label": "Heating demand",
     "unit": "kWh/(m²a)", "compare": "<=", "digits": 0, "group": "heating"},
    {"key": "peak_heating_load", "row": 37, "label": "Heating load",
     "unit": "W/m²", "compare": "<=", "digits": 0, "group": "heating"},
    {"key": "cooling_demand", "row": 39, "label": "Cooling & dehum. demand",
     "unit": "kWh/(m²a)", "compare": "<=", "digits": 0, "group": "cooling"},
    {"key": "overheating_frequency", "row": 40, "label": "Frequency of overheating (>25°C)",
     "unit": "%", "compare": "<=", "digits": 0, "group": "comfort"},
    {"key": "humidity_frequency", "row": 41, "label": "Frequency of excess humidity (>12 g/kg)",
     "unit": "%", "compare": "<=", "digits": 0, "group": "comfort"},
    {"key": "airtightness_n50", "row": 43, "label": "Pressurisation test result n50",
     "unit": "1/h", "compare": "<=", "digits": 1, "group": "airtightness"},
    {"key": "primary_energy", "row": 53, "label": "PE demand",
     "unit": "kWh/(m²a)", "compare": "<=", "digits": 0, "group": "energy"},
    {"key": "per_demand", "row": 55, "label": "PER demand",
     "unit": "kWh/(m²a)", "compare": "<=", "digits": 0, "group": "energy"},
)

#: Rows the component method (T11 = "21-...", `Verification!AD11=21`) applies NO
#: criterion to — the §1.3 "mask, not a path" (`AG36 = AD11=21`; `AO36`/`AO39` read
#: "-"). `build_criteria_table(..., include_heating=False)` drops these.
NO_CRITERION_UNDER_COMPONENT_METHOD: frozenset[str] = frozenset(
    {"specific_heating_demand", "peak_heating_load"})

#: Rows whose limit is selector-DEPENDENT (§1.3 path 1: `Z43` -> the allowable
#: dehumidification demand -> the cooling/PE/PER limits of every standard) and
#: must carry `exactness_predicate`'s verdict before being served as `workbook`.
_PATH1_CRITERIA: frozenset[str] = frozenset({"cooling_demand", "primary_energy", "per_demand"})


# ── the EnerPHit building-component table (Verification rows 61-78) ──────────
#
# Zone-resolved (`Z{r} = INDEX(AM{r}:AS{r}, 1, zone)`) and, per §3, selector-
# INDEPENDENT for every row except 64-69 (path 4) and 78 (path 3) — see `gate`.
# Labels are PHPP's own (the workbook's own column G); row 72's is
# quoted verbatim because it is what a citing answer needs to match.

COMPONENT_ROWS: tuple[dict[str, Any], ...] = (
    {"key": "envelope_to_exterior_air", "row": 61,
     "label": "Building envelope to exterior air (U)", "compare": "<=", "digits": 2},
    {"key": "envelope_to_ground", "row": 62, "unit": "kWh/(m²a)",
     "label": "Building envelope towards ground (heat loss)", "compare": "<=", "digits": 2},
    {"key": "wall_interior_insulation_to_exterior_air", "row": 63,
     "label": "Wall w/ interior insulation to exterior air (U)", "compare": "<=", "digits": 2},
    {"key": "envelope_to_zone_x", "row": 64, "gate": "path4",
     "label": "Envelope to temperature zone X (U)", "compare": "<=", "digits": 2},
    {"key": "envelope_to_zone_y", "row": 65, "gate": "path4",
     "label": "Envelope to temperature zone Y (U)", "compare": "<=", "digits": 2},
    {"key": "envelope_to_zone_z", "row": 66, "gate": "path4",
     "label": "Envelope to temperature zone Z (U)", "compare": "<=", "digits": 2},
    {"key": "wall_interior_insulation_to_zone_x", "row": 67, "gate": "path4",
     "label": "Wall w/ interior insulation to zone X (U)", "compare": "<=", "digits": 2},
    {"key": "wall_interior_insulation_to_zone_y", "row": 68, "gate": "path4",
     "label": "Wall w/ interior insulation to zone Y (U)", "compare": "<=", "digits": 2},
    {"key": "wall_interior_insulation_to_zone_z", "row": 69, "gate": "path4",
     "label": "Wall w/ interior insulation to zone Z (U)", "compare": "<=", "digits": 2},
    {"key": "flat_roof_sri", "row": 70,
     "label": "Flat roof (SRI)", "compare": ">=", "digits": 0},
    {"key": "inclined_vertical_surface_sri", "row": 71,
     "label": "Inclined and vertical external surface (SRI)", "compare": ">=", "digits": 0},
    {"key": "windows_uw_installed_vertical", "row": 72,
     "label": "Windows/Entrance doors (UW/D,installed)", "compare": "<=", "digits": 2},
    {"key": "windows_uw_installed_inclined", "row": 73,
     "label": "Windows (UW,installed, inclined <=60°)", "compare": "<=", "digits": 2},
    {"key": "windows_uw_installed_horizontal", "row": 74,
     "label": "Windows (UW,installed, horizontal <=30°)", "compare": "<=", "digits": 2},
    {"key": "glazing_g_value", "row": 75,
     "label": "Glazing (g-value)", "compare": ">=", "digits": 2},
    {"key": "glazing_solar_protection", "row": 76, "unit": "kWh/(m²a)",
     "label": "Glazing/sun protection (max. solar load)", "compare": "<=", "digits": 0},
    {"key": "ventilation_heat_recovery", "row": 77, "unit": "%",
     "label": "Ventilation (effective heat recovery efficiency)", "compare": ">=", "digits": 0},
    {"key": "ventilation_humidity_recovery", "row": 78, "unit": "%", "gate": "path3",
     "label": "Ventilation (humidity recovery efficiency)", "compare": ">=", "digits": 0},
)

#: Zones where the §1.3 path-3/path-4 gates can actually flip a component-row
#: limit (`Climate!R60 < Verification!N28` and `Areas!AC19:AC21` set, for rows
#: 64-69; `9.12 < Climate!AM44 <= 15` on an `AC11=1` file, for row 78). This module
#: does not read `R60`/`AM44`/`AC19:AC21` (a further four coordinates for a
#: condition that, per the doc, only bites in hot/very-hot climates) — it flags
#: the zone as a caveat instead of chasing the full predicate. Zones 1-5 are exact
#: regardless (the doc's own statement); 6-7 are reported `limit_exactness:
#: "zone_dependent"` rather than silently assumed exact.
_PATH34_CAVEAT_ZONES = frozenset({6, 7})


# ── selector / zone / layout ───────────────────────────────────────────────────

def resolve_selector(values: dict[str, Any]) -> dict[str, Any]:
    """What THIS file's `Verification!T11` currently says, decoded the way PHPP
    itself decodes it (`AC11`/`AD11`/`AA18`/`AC9` — all plain `LEFT`/`VALUE`
    formulas, not this module's opinion)."""
    ac11 = values.get(STANDARD_INDEX_CELL)
    ac9 = values.get(NEW_BUILD_INDEX_CELL)
    aa18 = values.get(COMPONENT_METHOD_FLAG_CELL)
    standard_name = None
    if isinstance(ac11, (int, float)) and not isinstance(ac11, bool):
        standard_name = _STANDARD_NAME_BY_INDEX.get(int(ac11))
    return {
        "cell": SELECTOR_CELL,
        "value": values.get(SELECTOR_CELL),
        "standard_index": ac11,
        "standard_name": standard_name,
        "method_code": values.get(METHOD_CODE_CELL),
        "is_component_method": bool(aa18) if isinstance(aa18, bool) else None,
        "new_build_cell": NEW_BUILD_CELL,
        "new_build_value": values.get(NEW_BUILD_CELL),
        "is_new_build": (ac9 == 1) if isinstance(ac9, (int, float)) and not isinstance(ac9, bool) else None,
    }


_ZONE_RE = re.compile(r"^\s*(\d)")


def resolve_zone(values: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The climate zone (`Climate!D13`, `"<digit>: <name>"`) — computed by PHPP
    from the weather station, never chosen (docs §4). ``None`` when the cell is
    not the expected ``"N: Name"`` shape (e.g. no climate data set loaded, where
    PHPP itself falls back to the literal text ``"N/A"``, `Data!B376`)."""
    raw = values.get(ZONE_CELL)
    if not isinstance(raw, str):
        return None
    m = _ZONE_RE.match(raw)
    if not m:
        return None
    name = raw.split(":", 1)[1].strip() if ":" in raw else None
    return {"cell": ZONE_CELL, "raw": raw, "zone": int(m.group(1)), "name": name}


def check_layout(values: dict[str, Any], *, language: str = "") -> dict[str, Any]:
    """Value-verify that ``values`` came off a Verification sheet shaped the way
    every formula below assumes, BEFORE any number from it is trusted.

    Two cells, both label text a formula-driven layout cannot spoof by accident:
    ``T10`` ("Planned energy standard" — the selector's own label) and ``E59``
    (the EnerPHit component-method section header). A file that fails this is not
    guessed at further — the caller gets ``recognised: False`` and a reason.

    Item 7 (C1 repair round): ``values`` is not always the persisted graph — it
    is also `evaluate_change`/`sweep_changes`' recalculated ``extra.after``,
    where a coordinate the engine could not read back is simply ABSENT
    (`extra_unreadable`; the engine does not yet distinguish a genuinely blank
    cell from an errored one). A probe cell that is ``None`` here reads
    identically to one that is blank on the workbook right now — never call
    that "the model is broken" on the strength of one absent probe cell alone.
    """
    localized = str(language or "").upper() not in ("", "EN", "ENGLISH")
    problems = []
    for cell, expected in _LAYOUT_CHECKS.items():
        actual = values.get(cell)
        matches_expected = isinstance(actual, str) and expected.lower() in actual.lower()
        # PHPP keeps the structural selector and EnerPHit section at these
        # coordinates while translating UI labels. For a known localized file,
        # require the same typed anchor cells but do not require English prose.
        matches_localized = localized and isinstance(actual, str) and bool(actual.strip())
        if not matches_expected and not matches_localized:
            if actual is None:
                problems.append(f"{cell} is empty or errored — the recalc cannot "
                                f"tell which — expected text containing {expected!r}")
            else:
                problems.append(f"{cell} reads {actual!r}, expected text containing {expected!r}")
    if problems:
        return {"recognised": False, "reason": "; ".join(problems)}
    return {"recognised": True, "reason": None}


def exactness_predicate(values: dict[str, Any]) -> dict[str, Any]:
    """Is the selector-dependent path-1 block (cooling+dehum., PE, PER limits of
    every standard) exact for a standard OTHER than the one this file currently
    selects? (docs/phpp-graph.md) Exact iff
    ``Verification!Z43 == AO43`` (the active n50 limit is already EnerPHit's) OR
    (``NOT AB30`` [no mechanical cooling] ``AND AE16`` [the standard, not
    project-specific, PE/PER criterion]).

    When neither holds, the cells this predicate guards must not be served as
    `limit_source: workbook` for a standard the file has not itself selected —
    the ``certification_standard`` lever, on a retrofit file, is the exact path
    (docs §5(b)); this predicate is what tells a caller it is needed.
    """
    z43 = values.get(ACTIVE_N50_LIMIT_CELL)
    ao43 = values.get(ENERPHIT_N50_LIMIT_CELL)
    ab30 = values.get(MECHANICAL_COOLING_FLAG_CELL)
    ae16 = values.get(STANDARD_PE_CRITERION_FLAG_CELL)

    same_n50_limit = (isinstance(z43, (int, float)) and not isinstance(z43, bool)
                       and isinstance(ao43, (int, float)) and not isinstance(ao43, bool)
                       and z43 == ao43)
    no_cooling_standard_criterion = (ab30 is False) and (ae16 is True)
    exact = bool(same_n50_limit or no_cooling_standard_criterion)

    if exact:
        reason = ("Verification!Z43 == AO43 (the active n50 limit is already EnerPHit's)"
                   if same_n50_limit else
                   "no mechanical cooling and the standard PE/PER criterion "
                   "(Verification!AB30=False, AE16=True) — every gated term is 0 or \"-\"")
    else:
        reason = ("neither Z43==AO43 nor (no mechanical cooling and the standard PE/PER "
                   "criterion) holds on this file, so the cooling/PE/PER limits read for a "
                   "standard other than the one Verification!T11 selects are NOT exact — "
                   "switch the file with the certification_standard lever (a retrofit file "
                   "only) and recalculate for an exact number, or report these as "
                   "not available without a recalc")
    return {
        "exact": exact,
        "reason": reason,
        "cells": {"Verification!Z43": z43, "Verification!AO43": ao43,
                  "Verification!AB30": ab30, "Verification!AE16": ae16},
    }


# ── coordinates a caller must fetch ────────────────────────────────────────────

def required_coords() -> list[str]:
    """Every ``Sheet!A1`` coordinate this module needs to build every standard's
    table — the list a caller hands to ``evaluate_designs``/``evaluate_design``'s
    ``extra_coords`` (B2a's hook) or reads straight off ``session.graph.nodes``.
    Fixed and file-agnostic: it names cells by PHPP's own fixed row/column layout,
    never a value, so the same list works for check_compliance's read of the
    cached graph and evaluate_change/sweep_changes' read of a recalculated copy.
    """
    coords: list[str] = [
        SELECTOR_CELL, SELECTOR_LABEL_CELL, NEW_BUILD_CELL, STANDARD_INDEX_CELL,
        METHOD_CODE_CELL, COMPONENT_METHOD_FLAG_CELL, NEW_BUILD_INDEX_CELL,
        ZONE_CELL, ACTIVE_N50_LIMIT_CELL, ENERPHIT_N50_LIMIT_CELL,
        MECHANICAL_COOLING_FLAG_CELL, STANDARD_PE_CRITERION_FLAG_CELL,
        "Verification!E59",
    ]
    for row_def in CRITERIA_ROWS:
        r = row_def["row"]
        coords += [_vc("I", r), _vc("K", r)]
        for crit_col, alt_col in _STANDARD_COLUMNS.values():
            coords += [_vc(crit_col, r), _vc(alt_col, r)]
    for col in _ZONE_ARRAY_ROW36_COLUMNS:
        coords.append(_vc(col, 36))
    for cols in _PER_CLASS_COLUMNS.values():
        for col in cols:
            coords.append(_vc(col, _PER_ROW))
    for row_def in COMPONENT_ROWS:
        r = row_def["row"]
        coords += [_vc("I", r), _vc("Z", r), _vc("K", r)]
    seen: set[str] = set()
    out: list[str] = []
    for c in coords:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


# ── verdict arithmetic — PHPP's own rounding, never the model's ──────────────

def _round(value: Any, digits: int) -> Optional[float]:
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


#: criterion key -> PHPP's own rounding digits (CRITERIA_ROWS and COMPONENT_ROWS
#: combined). Repair round finding #1: `check_compliance`'s payload printed
#: `80.98774080038167` where PHPP itself prints `81` — this is how the toolkit's
#: DISPLAY layer rounds without a second, drifting copy of every row's `digits`.
#: Never used to change a VERDICT (`_verdict` already rounds internally); only
#: to shrink what a caller shows, so it is applied by the caller, not here.
_DIGITS_BY_KEY: dict[str, int] = {rd["key"]: rd["digits"] for rd in CRITERIA_ROWS}
_DIGITS_BY_KEY.update({rd["key"]: rd["digits"] for rd in COMPONENT_ROWS})


def digits_for(key: str) -> Optional[int]:
    """PHPP's own rounding digits for criterion ``key`` (``None`` if unknown)."""
    return _DIGITS_BY_KEY.get(key)


def judge(key: str, value: Any, limit: Any, compare: str = "<=") -> tuple[Optional[str], Optional[float]]:
    """``(verdict, margin)`` for one criterion under PHPP's OWN rule — the
    rounded comparison ``ROUND(I,d) <=/>= ROUND(K,d)`` with the row's own
    digits — and a margin on the SAME rounded numbers, so its sign always agrees
    with the verdict (a 30.4 against a 30 limit is a pass with margin 0.0 in
    PHPP, not a fail by -0.4). One rule for every path of ``check_compliance``:
    the Lote C review measured the ``file`` path judging ``value <= cap`` raw
    while the standard paths used this rule, and the same KPI against the same
    limit came back ``fail`` on one and ``pass`` on the other. An unknown
    ``key`` falls back to one decimal, the coarsest digits any row carries.
    """
    digits = digits_for(key)
    d = 1 if digits is None else digits
    verdict = _verdict(value, limit, compare, d)
    if verdict not in ("pass", "fail"):
        return verdict, None
    v, lim = _round(value, d), _round(limit, d)
    margin = (v - lim) if compare == ">=" else (lim - v)
    return verdict, round(margin, max(d, 1))


def _verdict(value: Any, limit: Any, compare: str, digits: int) -> Optional[str]:
    """"pass"/"fail" under PHPP's own ``ROUND(I,d) <=/>= K`` rule; "-" when the
    limit itself is PHPP's "no criterion applies" marker; ``None`` when the value
    is not a number (nothing to judge, never assumed compliant).

    Repair round (non-blocking finding #3): the LIMIT is rounded too —
    ``K{r} = ROUND(Z{r}, d)`` (docs §3.1), so comparing a rounded value against a
    raw limit cell was never PHPP's own rule. This is the general ``d`` PHPP uses
    for every row's own unit (0/1/2 by CRITERIA_ROWS/COMPONENT_ROWS); row 62's
    own `K62` is the one documented PHPP-internal exception (`ROUND(Z62, 1)`
    where every other row here rounds to `digits`) and this module does not
    chase it — "only bites near a boundary" (docs §3.1), never far from one.
    """
    if limit is None or limit == "" or isinstance(limit, bool):
        return None
    if isinstance(limit, str):
        return "-" if limit.strip() in ("", "-") else None
    v = _round(value, digits)
    lim = _round(limit, digits)
    if v is None or lim is None:
        return None
    return "pass" if (v >= lim if compare == ">=" else v <= lim) else "fail"


def _per_limit(values: dict[str, Any], standard: str) -> tuple[Any, str, Optional[dict], Optional[dict]]:
    """The PER limit (row 55) for ``standard`` — by class (`AY55`/`AZ55`/`BA55` for
    EnerPHit, `AV55`/`AW55`/`AX55` for Passive House; a LEB file has no class, so
    the plain `AQ55`), never the class-selected `AM55`/`AO55` (module docstring).
    Returns ``(classic_limit, classic_cell, by_class_or_None, cells_or_None)``.
    """
    cols = _PER_CLASS_COLUMNS.get(standard)
    if cols is None:
        crit_col, _ = _STANDARD_COLUMNS[standard]
        cell = _vc(crit_col, _PER_ROW)
        return values.get(cell), cell, None, None
    labels = ("classic", "plus", "premium")
    cells = {label: _vc(col, _PER_ROW) for label, col in zip(labels, cols)}
    by_class = {label: values.get(cell) for label, cell in cells.items()}
    return by_class["classic"], cells["classic"], by_class, cells


def build_criteria_table(values: dict[str, Any], standard: str, *,
                          include_heating: bool = True,
                          exactness: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """The criteria-matrix rows (36-56) for ONE standard, read out of ``values``.

    ``standard`` is one of :data:`STANDARDS` ("enerphit" reads the ENERGY-DEMAND
    method columns, `AO`/`AP` — see ``build_component_table`` for the component
    method's table). ``include_heating=False`` drops the two rows the component
    method applies no criterion to (module docstring) — the caller decides that,
    because it depends on which METHOD is being checked, not on the standard name
    alone (an "enerphit" energy-demand check keeps them; an "enerphit_component"
    composite view does not).
    """
    if standard not in _STANDARD_COLUMNS:
        raise ValueError(f"unknown standard {standard!r}: one of {STANDARDS}")
    exactness = exactness or exactness_predicate(values)
    zone = resolve_zone(values)
    zone_digit = zone["zone"] if zone else None

    rows: list[dict[str, Any]] = []
    for row_def in CRITERIA_ROWS:
        key, r = row_def["key"], row_def["row"]
        if not include_heating and key in NO_CRITERION_UNDER_COMPONENT_METHOD:
            continue
        value = values.get(_vc("I", r))
        by_class = class_cells = None
        limit_exactness, limit_reason = "exact", None

        if key == "per_demand":
            limit, limit_cell, by_class, class_cells = _per_limit(values, standard)
            if key in _PATH1_CRITERIA and not exactness["exact"]:
                limit_exactness, limit_reason = "selector_dependent", exactness["reason"]
        elif key == "specific_heating_demand" and standard == "enerphit":
            # The AG36 mask: AO36 reads "-" whenever THIS file's own T11 happens to
            # be the component method, whatever standard the caller asked to check.
            # The zone-indexed base (AV36:BB36) is selector-independent and correct
            # regardless of what T11 says (§1.3, "a mask, not a path").
            limit_cell = _vc(_ZONE_ARRAY_ROW36_COLUMNS[zone_digit - 1], 36) if zone_digit else None
            limit = values.get(limit_cell) if limit_cell else None
            if zone_digit is None:
                limit_exactness, limit_reason = "unknown", "the climate zone could not be resolved (Climate!D13)"
            else:
                limit_reason = ("read from the zone-indexed energy-demand-method table "
                                 "(Verification!AV36:BB36, selector-independent) rather than "
                                 "Verification!AO36, which PHPP masks to \"-\" whenever this "
                                 "file's own selector is set to the component method")
        else:
            crit_col, _alt_col = _STANDARD_COLUMNS[standard]
            limit_cell = _vc(crit_col, r)
            limit = values.get(limit_cell)
            if key in _PATH1_CRITERIA and not exactness["exact"]:
                limit_exactness, limit_reason = "selector_dependent", exactness["reason"]

        # The ALTERNATIVE column (AN/AP/AR/AT) — read plainly, never assumed.
        # docs §2: heating demand-OR-load is a Passive House thing (AN37 = 10);
        # EnerPHit's own alternative (AP37) is "-" on every file this module has
        # seen, and the spec is explicit that a caller must read it rather than
        # copy Passive House's rule onto EnerPHit. Row 36's own alternative
        # (AN36/AP36/...) carries no zone-array counterpart — it is either "-" or
        # blank on every standard, so the plain cell is exact regardless of the
        # AG36 mask that row 36's PRIMARY limit has to route around.
        _, alt_col = _STANDARD_COLUMNS[standard]
        alt_limit_cell = _vc(alt_col, r)
        alt_limit = values.get(alt_limit_cell)
        alt_verdict = _verdict(value, alt_limit, row_def["compare"], row_def["digits"])

        verdict = _verdict(value, limit, row_def["compare"], row_def["digits"])
        row: dict[str, Any] = {
            "criterion": key, "label": row_def["label"], "unit": row_def.get("unit"),
            "value": value, "value_cell": _vc("I", r),
            "limit": limit, "limit_cell": limit_cell,
            "comparator": row_def["compare"], "verdict": verdict,
            "alt_limit": alt_limit, "alt_limit_cell": alt_limit_cell,
            "alt_verdict": alt_verdict,
            "group": row_def["group"], "limit_exactness": limit_exactness,
            "digits": row_def["digits"],
        }
        if limit_reason:
            row["limit_exactness_reason"] = limit_reason
        if by_class:
            row["per_class"] = by_class
            row["per_class_cells"] = class_cells
        rows.append(row)
    return rows


def build_component_table(values: dict[str, Any]) -> list[dict[str, Any]]:
    """The EnerPHit building-component table (rows 61-78), zone-resolved and —
    per §3 — selector-independent except rows 64-69/78 in zones 6-7 (see
    ``_PATH34_CAVEAT_ZONES``). Always reads the zone-indexed `Z{r}` column, never
    the masked `K{r}` (which is "-" unless THIS file's own selector already says
    "21-...") — that mask is exactly what a component-method check must see past.
    """
    zone = resolve_zone(values)
    zone_digit = zone["zone"] if zone else None

    rows: list[dict[str, Any]] = []
    for row_def in COMPONENT_ROWS:
        r = row_def["row"]
        value = values.get(_vc("I", r))
        limit = values.get(_vc("Z", r))
        verdict = _verdict(value, limit, row_def["compare"], row_def["digits"])
        limit_exactness, reason = "exact", None
        if row_def.get("gate") in ("path3", "path4") and zone_digit in _PATH34_CAVEAT_ZONES:
            limit_exactness = "zone_dependent"
            reason = (f"zone {zone_digit}: PHPP's own formula "
                      f"(Verification!AG64 for rows 64-69, Climate!AC58 for row 78) can "
                      f"further gate this limit on Climate!R60/AM44 and Areas!AC19:AC21, "
                      f"which this check does not evaluate — confirm Verification!Z{r} "
                      f"directly on the file before relying on it")
        # §6 caveat (non-blocking finding #2): Verification!Z75 (glazing g-value)
        # reads 0 on every file this module has seen because Windows!MB29's own
        # SUMIF keys on a label ("Total or average value for all windows.") and
        # matches nothing — a limit of 0 is not a real requirement (it is a
        # broken lookup, not "any g-value passes"), so this is served as "no
        # requirement evaluable" rather than a spurious pass.
        if row_def["key"] == "glazing_g_value" and limit == 0 and not isinstance(limit, bool):
            verdict = None
            limit_exactness = "not_evaluable"
            reason = ("Verification!Z75 reads 0 because Windows!MB29's SUMIF keys on "
                      "a label (\"Total or average value for all windows.\"), not an "
                      "orientation, and matches nothing on this file — not a real "
                      "requirement met; see docs/phpp-graph.md")
        rows.append({
            "criterion": row_def["key"], "label": row_def["label"], "unit": row_def.get("unit"),
            "value": value, "value_cell": _vc("I", r),
            "limit": limit, "limit_cell": _vc("Z", r),
            "comparator": row_def["compare"], "verdict": verdict,
            "limit_exactness": limit_exactness, "digits": row_def["digits"],
            **({"limit_exactness_reason": reason} if reason else {}),
        })
    return rows
