"""
Client-facing report generator.

Produces a plain-language Markdown summary of a design + its results — the founders'
"automate client communication" ask. Deterministic and template-based (no LLM
dependency, so it always works); the copilot can also call it as a tool and then add
narrative around it.
"""
from __future__ import annotations

from typing import Optional


def _row(label: str, value: str, limit: str, ok: Optional[bool]) -> str:
    mark = "" if ok is None else (" ✅" if ok else " ⚠️")
    return f"| {label} | **{value}**{mark} | {limit} |"


def generate(result: dict, *, project: str = "Platform modular home",
             location: Optional[str] = None, cost: Optional[dict] = None,
             rainwater: Optional[dict] = None) -> str:
    c = result.get("certification", {})
    per = result.get("primary_energy", {})
    loc = location or (result.get("climate") or {}).get("name") or "the selected location"
    country = (result.get("climate") or {}).get("country", "")
    cls = c.get("per_class", "—")

    headline = (
        f"meets the **Passive House {cls}** standard"
        if c.get("passive_house") and cls != "—"
        else "does not yet meet the Passive House standard"
    )

    lines = [
        f"# {project} — energy performance summary",
        "",
        f"For **{loc}{', ' + country if country else ''}**, this design **{headline}** "
        "(design-stage estimate from the platform's ISO 52016-1 engine).",
        "",
        "## How it performs against the Passive House criteria",
        "",
        "| Criterion | Result | Passive House limit |",
        "|---|---|---|",
        _row("Space heating demand", f"{result['specific_heating_demand_kwh_m2']:.1f} kWh/m²·a",
             "≤ 15", c.get("heating_ok")),
        _row("Space cooling demand", f"{result['specific_cooling_demand_kwh_m2']:.1f} kWh/m²·a",
             "≤ 15", c.get("cooling_ok")),
        _row("Heating load", f"{result['heating_load_w_m2']:.1f} W/m²", "alt. ≤ 10", None),
        _row("Primary energy (PER)", f"{per.get('per_demand_kwh_m2a', 0):.0f} kWh/m²·a",
             "Classic ≤ 60", c.get("per_ok")),
        _row("Airtightness n50", f"{result.get('_n50', '—')}", "≤ 0.6", c.get("airtightness_ok")),
        _row("Summer overheating", f"{result.get('overheating_frequency_pct', 0):.0f} % of year > 25 °C",
             "≤ 10 %", c.get("overheating_ok")),
        "",
        "## What this means",
        "",
    ]

    tips = []
    if not c.get("heating_ok"):
        tips.append("- **Heating** is above target — improve insulation (lower wall/roof U-values), "
                    "add MVHR heat recovery, or increase south-facing glazing.")
    if not c.get("cooling_ok") or not c.get("overheating_ok"):
        tips.append("- **Summer comfort** needs attention — add external shading, a lighter/green roof, "
                    "or reduce west/east glazing.")
    if not c.get("per_ok"):
        tips.append("- **Primary energy** is high — add solar PV and/or a more efficient heat pump to "
                    "reach a Passive House class.")
    if not tips:
        tips.append("- This configuration is well-balanced. Solar PV can lift it to the **Plus** or "
                    "**Premium** class.")
    lines += tips

    if rainwater and rainwater.get("harvestable_m3_per_year"):
        lines += ["", "## Water & stormwater",
                  f"- Roof rainwater harvest potential: **{rainwater['harvestable_m3_per_year']:.0f} m³/year** "
                  f"(≈ {rainwater.get('roof_area_m2', 0):.0f} m² roof at "
                  f"{rainwater.get('annual_rainfall_mm', 0):.0f} mm). Reusing it for WCs/irrigation cuts "
                  "mains demand and eases stormwater load on the sewer. _Indicative; rainfall assumed._"]

    if cost:
        lines += ["", "## Indicative cost",
                  f"- Option uplift: **€{cost.get('uplift_eur_per_m2', 0):.0f}/m²** "
                  f"(≈ €{cost.get('uplift_eur_total', 0):,.0f} total). "
                  f"_{cost.get('note', '')}_"]

    lines += [
        "",
        "---",
        "_Design-stage estimate, not a certification. Formal Passive House certification requires a "
        "certifier review plus on-site airtightness (blower-door) and ventilation commissioning. "
        "PER and overheating are simplified estimates._",
    ]
    return "\n".join(lines)
