"""
Data-quality validation for the BODYE extract.

Runs on startup (and optionally via ``GET /data/quality``) to detect out-of-range
values before they poison analytics.  Emits WARNING-level log messages and returns
validated vs. failed counts per field.

Design notes (see docs/data.md):
- BUILDING_FIELD_BOUNDS in the shared loader (re-exported by data.py) owns cleaning.
  This module applies the same bounds but with explicit logging per out-of-range
  record so operators can spot systemic extraction drift.
- Component-spec bounds are derived from the BODYE certification criteria:
  https://passivehouse.com/downloads/03_certification_criteria_transparent_components_en.pdf
"""

from __future__ import annotations

import logging
from typing import Any

from .data import FIELD_BOUNDS, Store

logger = logging.getLogger("arx.data_quality")

# ── Component-spec bounds ─────────────────────────────────────────────────────
# Each entry: (spec_key, lo, hi, unit_label)
# Applied only to component categories that carry the field.
COMPONENT_SPEC_BOUNDS: dict[str, tuple[float, float, str]] = {
    "UW": (0.05, 5.0, "W/(m²K)"),          # window total U-value
    "Ug": (0.05, 5.0, "W/(m²K)"),          # glazing centre-pane U-value
    "g":  (0.1, 0.9, None),                     # solar heat gain coefficient
    "τvis": (0.1, 0.95, None),             # visible transmittance  (τvis)
    "UD": (0.05, 5.0, "W/(m²K)"),          # door U-value
}

# Types that are expected to carry each spec key — avoids false positives when a
# field happens to share a name across unrelated component categories.
SPEC_KEY_CATEGORIES: dict[str, set[str]] = {
    "UW": {"window"},
    "Ug": {"glazing"},
    "g":  {"glazing"},
    "τvis": {"glazing"},                    # τvis
    "UD": {"door"},
}

# ── Validation helpers ────────────────────────────────────────────────────────


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _try_num(v: Any) -> float | None:
    """Parse *v* as a float, tolerating trailing unit strings like ``'0.80 W/(m2K)'``."""
    if _is_number(v):
        return float(v)
    if isinstance(v, str):
        # Try a clean float parse first, then strip trailing non-numeric text.
        try:
            return float(v)
        except ValueError:
            import re
            m = re.match(r'^([+-]?\d+(?:\.\d+)?)', v.strip())
            if m:
                try:
                    return float(m.group(1))
                except ValueError:
                    pass
    return None


def _clamp_msg(name: str, value: float, lo: float, hi: float, unit: str | None,
               identifier: str) -> str | None:
    """Return a log message if *value* is outside [lo, hi], else None."""
    if lo <= value <= hi:
        return None
    unit_suffix = f" {unit}" if unit else ""
    return (
        f"{name} = {value}{unit_suffix} "
        f"outside expected range [{lo}, {hi}]{unit_suffix} ({identifier})"
    )


def validate_components(store: Store) -> dict:
    """Check component spec values against COMPONENT_SPEC_BOUNDS.

    Returns a dict keyed by spec field with ``{checked, ok, failed, failures: [...]}``.
    Failures are logged at WARNING level.
    """
    results: dict[str, dict] = {}

    for spec_key, (lo, hi, unit) in COMPONENT_SPEC_BOUNDS.items():
        allowed_types = SPEC_KEY_CATEGORIES.get(spec_key, set())
        checked = 0
        ok = 0
        missing = 0
        failures: list[str] = []

        for comp in store.components:
            ctype = comp.get("type", "")
            if allowed_types and ctype not in allowed_types:
                continue
            specs = comp.get("specs", {}) or {}
            val = specs.get(spec_key)
            if val is None or (isinstance(val, str) and val.strip().lower() in {"", "-", "n/a"}):
                missing += 1
                continue
            checked += 1
            v = _try_num(val)
            if v is not None:
                msg = _clamp_msg(
                    spec_key, v, lo, hi, unit,
                    f"pk={comp.get('pk')} name={comp.get('name')} type={ctype}",
                )
                if msg:
                    logger.warning(msg)
                    failures.append(msg)
                else:
                    ok += 1
            else:
                # truly non-numeric
                msg = (
                    f"{spec_key} = {val!r} is non-numeric "
                    f"(pk={comp.get('pk')} name={comp.get('name')} type={ctype})"
                )
                logger.warning(msg)
                failures.append(msg)

        results[spec_key] = {"checked": checked, "ok": ok,
                             "failed": len(failures), "failures": failures, "missing": missing}

    return results


def validate_buildings(store: Store) -> dict:
    """Validate building numeric fields against FIELD_BOUNDS (the single source of truth).

    Returns a dict keyed by field name with ``{checked, ok, failed, failures: [...]}``.
    Failures are logged at WARNING level.

    Also checks for negative values in counts/areas/percentages.
    """
    results: dict[str, dict] = {}

    # ── FIELD_BOUNDS checks ──
    for field, (lo, hi) in {**FIELD_BOUNDS, "area_m2": (10, 5000), "units": (0, 5000)}.items():
        checked = 0
        ok = 0
        failures: list[str] = []

        for b in store.buildings:
            val = b.get(field)
            quality = (b.get("data_quality") or {}).get(field, {})
            if quality.get("status") == "excluded":
                # Excluded from answers/aggregates does NOT mean silently passed.
                checked += 1
                msg = f"{field} = {quality.get('raw')!r} excluded: {quality.get('reason')} (id={b.get('id')})"
                failures.append(msg)
                logger.warning(msg)
                continue
            if val is None:
                continue
            checked += 1
            if _is_number(val):
                v = float(val)
                msg = _clamp_msg(
                    field, v, lo, hi, None,
                    f"id={b.get('id')} city={b.get('city')} country={b.get('country')}",
                )
                if msg:
                    logger.warning(msg)
                    failures.append(msg)
                else:
                    ok += 1
            else:
                msg = (
                    f"{field} = {val!r} is non-numeric "
                    f"(id={b.get('id')} city={b.get('city')})"
                )
                logger.warning(msg)
                failures.append(msg)

        results[field] = {"checked": checked, "ok": ok,
                          "failed": len(failures), "failures": failures}

    return results


def validate_all(store: Store | None = None) -> dict:
    """Run all data-quality checks and return a summary.

    Invoked at startup and available via ``GET /data/quality``.
    """
    if store is None:
        from .data import get_store
        store = get_store()

    comp_results = validate_components(store)
    building_results = validate_buildings(store)

    # Aggregate totals
    def _totals(results: dict) -> dict:
        total_checked = sum(r["checked"] for r in results.values())
        total_failed = sum(r["failed"] for r in results.values())
        return {
            "fields_checked": len(results),
            "records_checked": total_checked,
            "records_failed": total_failed,
        }

    logger.info(
        "Data-quality check complete: components %d fields / %d records / %d failures; "
        "buildings %d fields / %d records / %d failures",
        len(comp_results),
        sum(r["checked"] for r in comp_results.values()),
        sum(r["failed"] for r in comp_results.values()),
        len(building_results),
        sum(r["checked"] for r in building_results.values()),
        sum(r["failed"] for r in building_results.values()),
    )

    return {
        "components": {"summary": _totals(comp_results), "by_field": comp_results},
        "buildings": {"summary": _totals(building_results), "by_field": building_results},
    }
