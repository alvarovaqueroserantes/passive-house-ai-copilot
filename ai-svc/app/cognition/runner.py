"""Execute validated evidence plans through the platform's existing dispatcher."""
from __future__ import annotations

import json
from typing import Any, Callable

from . import logical_form, planner, solver

Dispatch = Callable[[str, dict, dict], dict]


def execute(intent: str, *, variables: dict[str, Any], context: dict,
            dispatch: Dispatch) -> dict[str, Any]:
    """Solve then execute one supported plan; stop on the first failed step.

    Evidence remains in the original tool lane. This coordinator only composes
    results and never converts relations, plans, or model proposals into evidence.
    """
    if intent == "research":
        raise solver.Unsolvable(
            "research plans remain on the existing web workflow until independent-source "
            "corroboration is part of the plan contract")
    if intent == "optimization":
        changes = variables.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise solver.Unsolvable(
                "optimization requires an explicit, non-empty changes map; no "
                "intervention will be inferred")
    plan = planner.plan(intent)
    form = solver.solve(plan, variables=variables)
    requirements = {item.name: item for item in plan.requirements}
    logical_form.validate(form, requirements=tuple(
        plan.requirement(name) for name in plan.unmet))

    results: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    cached: dict[str, dict[str, Any]] = {}
    failure: str | None = None

    for step in form.steps:
        tool_name = step.operator.primary
        if not tool_name:
            raise solver.Unsolvable(
                f"{step.op} has no dispatcher-backed tool and cannot run in this plan")
        cache_key = tool_name + "|" + json.dumps(
            step.args, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        prior = cached.get(cache_key)
        if prior is None:
            result = dispatch(tool_name, dict(step.args), context)
            cached[cache_key] = result
            status = "executed"
        else:
            result = prior
            status = "reused"
        step_data = {
            "step_id": step.id, "requirement": list(step.requires),
            "concept_id": step.concept_id, "tool": tool_name, "status": status,
            "required_lanes": sorted({
                lane for name in step.requires
                for lane in requirements[name].allowed_lanes
            }),
            "data": result.get("data"),
        }
        if result.get("error"):
            failure = str(result["error"])
            step_data["error"] = failure
            results.append(step_data)
            break
        results.append(step_data)
        for row in result.get("evidence") or []:
            if not isinstance(row, dict):
                continue
            ref_id = str(row.get("ref_id") or "")
            if ref_id and ref_id not in seen_refs:
                seen_refs.add(ref_id)
                evidence_rows.append(row)

    lanes = {str(row.get("lane")) for row in evidence_rows if row.get("lane")}
    final_plan = planner.replan(plan, admitted_lanes=lanes)
    return {
        "data": {
            "intent": intent,
            "contract_complete": final_plan.complete and failure is None,
            "unmet": list(final_plan.unmet),
            "steps": results,
            "note": ("Numbers are citable only when the returned evidence ref says so. "
                     "Workbook values, BODYE criteria, and exact what-if values retain "
                     "their source lanes."),
        },
        "evidence": evidence_rows,
        **({"error": failure} if failure else {}),
    }
