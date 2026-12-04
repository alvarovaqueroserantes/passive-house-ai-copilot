"""Bind tool evidence to the bytes and scenario the server actually measured.

This is provenance, not an authorization mechanism: paths have already passed the
filesystem fence. Missing identity never becomes an invented baseline. The old
source constructors remain unchanged; only dispatched, identified results gain a
new ID, with their input edges and payload pointers rewritten in the same copy.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import uuid
from typing import Any

from . import uploads_store

VERSION = "material-binding-v1"
WORKBOOK_LANES = frozenset({"file_graph", "exact_recalc", "derived"})
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False,
                                     default=str).encode("utf-8")).hexdigest()


def _finite_payload(value: Any) -> Any:
    """An invalid observation must not make its valid siblings non-JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite_payload(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_finite_payload(item) for item in value]
    return value


def capture(ctx: dict, path: str | None, file_id: str | None) -> dict:
    """Snapshot trusted context before execution; no fallback hash is evidence."""
    context = ctx.get("material_context")
    if not isinstance(context, dict):
        return {}
    snapshot = {"owner": context.get("owner"), "project_id": context.get("project_id"),
                "file_id": file_id, "path": path, "calculation_id": uuid.uuid4().hex,
                "calculation_version": VERSION}
    if context.get("owner") != ctx.get("owner") or context.get("project_id") != ctx.get("project_id"):
        snapshot["error"] = "context_mismatch"
        return snapshot
    if not path or not file_id:
        snapshot["error"] = "workbook_identity_unavailable"
        return snapshot
    expected = (context.get("workbooks") or {}).get(file_id)
    if not isinstance(expected, str) or not _SHA.fullmatch(expected):
        snapshot["error"] = "workbook_identity_unavailable"
        return snapshot
    try:
        actual = uploads_store.sha256_path(path)
    except OSError:
        snapshot["error"] = "workbook_unreadable"
        return snapshot
    if actual != expected:
        snapshot["error"] = "workbook_changed"
        return snapshot
    snapshot["workbook_hash"] = actual
    return snapshot


def annotate_scenario(result: dict, *, changes: dict, applied: list,
                      partial_write: dict | None = None, namespace: bool = False) -> dict:
    """Producer-owned exact-result context, never inferred from model arguments."""
    for row in result.get("evidence") or []:
        if isinstance(row, dict) and row.get("lane") in WORKBOOK_LANES:
            row["_material_scenario"] = {
                "phase": "before" if row.get("field") == "before" else "after",
                "changes": dict(changes), "applied": list(applied),
                "partial_write": dict(partial_write or {}),
            }
    if namespace:
        # A sweep can repeat a lever under two scenarios before dispatch sees it.
        # Namespace each producer batch now so no old-ID collision can erase its
        # scenario or redirect a delta's edge to a sibling variant.
        replacements = {}
        for index, row in enumerate(result.get("evidence") or []):
            if not isinstance(row, dict) or not isinstance(row.get("ref_id"), str) or not row["ref_id"]:
                continue
            try:
                replacements[index] = row["ref_id"][0] + _digest(row)[:10]
            except (TypeError, ValueError, OverflowError):
                row.update(_finite_payload(row))
                row["material_binding_error"] = "invalid_evidence_snapshot"
        return _rekey_result(result, replacements)
    return result


def _scenario(row: dict, name: str, data: dict) -> str | None:
    if row.get("lane") == "file_graph":
        return "baseline"
    hint = row.get("_material_scenario")
    if not isinstance(hint, dict) and name == "evaluate_change":
        if (data.get("verification") or {}).get("status") == "verified" and data.get("applied"):
            hint = {"phase": "before" if row.get("field") == "before" else "after",
                    "changes": data.get("changes"), "applied": data.get("applied"),
                    "partial_write": data.get("partial_write") or {}}
    if isinstance(hint, dict) and isinstance(hint.get("changes"), dict):
        if hint.get("phase") == "before":
            return "baseline"
        if hint.get("applied"):
            return "scenario-" + _digest({k: hint.get(k) for k in ("changes", "applied", "partial_write")})
    if (name == "evaluate_change" and row.get("field") == "before"
            and (data.get("verification") or {}).get("status") == "verified"):
        return "baseline"
    # Cheap graph tools derive quantities over the unchanged uploaded workbook.
    # Recalc/multi-workbook tools cannot inherit that default.
    if row.get("lane") == "derived" and name not in {
        "evaluate_change", "sweep_changes", "propose_change", "compare_files", "search_design"
    }:
        return "baseline"
    return None


def _remap(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: _remap(item, ids) for key, item in value.items()}
    if isinstance(value, list):
        return [_remap(item, ids) for item in value]
    if isinstance(value, tuple):
        return [_remap(item, ids) for item in value]
    return ids.get(value, value) if isinstance(value, str) else value


def _rekey_result(result: dict, replacements: dict[int, str]) -> dict:
    """Keep distinct rows; rewrite a legacy pointer only when it is unambiguous.

    A legacy ID can name two values. Both readings remain available, but there is
    no evidence for choosing either as a computed input or nested payload pointer.
    Assign each row's own ID after rewriting pointers, so a map cannot collapse it.
    """
    rows = result.get("evidence") or []
    targets: dict[str, set[str]] = {}
    for index, row in enumerate(rows):
        old = row.get("ref_id") if isinstance(row, dict) else None
        if isinstance(old, str) and old:
            targets.setdefault(old, set()).add(replacements.get(index, old))
    ambiguous = {old for old, choices in targets.items() if len(choices) > 1}
    ids = {old: next(iter(choices)) for old, choices in targets.items() if len(choices) == 1}
    out = _remap(result, ids)
    for index, row in enumerate(out.get("evidence") or []):
        if not isinstance(row, dict):
            continue
        if index in replacements:
            row["ref_id"] = replacements[index]
        if any(source in ambiguous for source in (rows[index].get("inputs") or []) if isinstance(source, str)):
            row.pop("material_binding", None)
            row["material_binding_error"] = "ambiguous_evidence_input"
    return out


def bind_result(name: str, result: dict, snapshot: dict) -> dict:
    """Return one atomically rebound result; errors retain evidence but no authority."""
    if not snapshot or not isinstance(result, dict) or result.get("error"):
        return result
    out = copy.deepcopy(result)
    rows = out.get("evidence") or []
    data = out.get("data") if isinstance(out.get("data"), dict) else {}
    snapshots = [snapshot, *(snapshot.get("members") or {}).values()]
    for current in snapshots:
        if not current.get("error") and current.get("path"):
            try:
                if uploads_store.sha256_path(current["path"]) != current.get("workbook_hash"):
                    current["error"] = "workbook_changed"
            except OSError:
                current["error"] = "workbook_unreadable"
    replacements: dict[int, str] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        # Executor-supplied binding is never authority at this boundary.
        row.pop("material_binding", None)
        row.pop("material_claim", None)
        if row.get("material_binding_error") in {"ambiguous_evidence_input", "invalid_evidence_snapshot"}:
            row.pop("_material_scenario", None)
            continue
        lane = row.get("lane")
        member_id = row.pop("_material_file_id", None)
        current = (snapshot.get("members") or {}).get(member_id, snapshot)
        error = current.get("error")
        binding = {k: current.get(k) for k in ("owner", "project_id")}
        binding["tool"] = name
        if lane in WORKBOOK_LANES:
            try:
                scenario = _scenario(row, name, data)
            except (TypeError, ValueError, OverflowError):
                row.update(_finite_payload(row))
                row.pop("_material_scenario", None)
                row["material_binding_error"] = "invalid_evidence_snapshot"
                continue
            if error or scenario is None or (name == "compare_files" and not member_id):
                row["material_binding_error"] = error or "scenario_identity_unavailable"
                row.pop("_material_scenario", None)
                continue
            binding.update({k: current.get(k) for k in (
                "file_id", "workbook_hash", "calculation_id", "calculation_version")})
            binding["scenario_id"] = scenario
            if lane == "file_graph":
                binding["calculation_id"] = "cached-" + _digest({
                    "workbook_hash": current["workbook_hash"], "version": VERSION})
        elif lane == "project_context" and (
                not binding.get("owner") or not binding.get("project_id")):
            row["material_binding_error"] = "project_context_scope_unavailable"
            row.pop("_material_scenario", None)
            continue
        elif error == "context_mismatch":
            row["material_binding_error"] = error
            row.pop("_material_scenario", None)
            continue
        row.pop("_material_scenario", None)
        row["material_binding"] = binding
        old = row.get("ref_id")
        if isinstance(old, str) and old:
            payload = {k: v for k, v in row.items() if k not in {"ref_id", "carried"}}
            # Keep the existing citation grammar: kind prefix + ten hex digits.
            try:
                replacements[index] = old[0] + _digest(payload)[:10]
            except (TypeError, ValueError, OverflowError):
                row.update(_finite_payload(row))
                row.pop("material_binding", None)
                row["material_binding_error"] = "invalid_evidence_snapshot"
    return _rekey_result(out, replacements)


def filter_carried(refs: dict[str, dict], context: dict) -> dict[str, dict]:
    """Turn-local eligibility. Historical records remain unchanged for audit.

    External/private retrieved content must be freshly read through its scoped
    store, where rejection/deletion wins. Carry is not a second knowledge store.
    """
    keep: dict[str, dict] = {}
    for rid, row in refs.items():
        lane = row.get("lane")
        if lane in {"web", "supplied_doc"}:
            continue
        binding = row.get("material_binding")
        if lane in WORKBOOK_LANES:
            if not isinstance(binding, dict):
                continue
            if (binding.get("owner") != context.get("owner")
                    or binding.get("project_id") != context.get("project_id")
                    or binding.get("calculation_version") != VERSION
                    or not binding.get("workbook_hash")
                    or (context.get("workbooks") or {}).get(binding.get("file_id")) != binding.get("workbook_hash")):
                continue
        elif lane == "project_context":
            if (not isinstance(binding, dict)
                    or binding.get("owner") != context.get("owner")
                    or binding.get("project_id") != context.get("project_id")
                    or row.get("dataset") != "project_history"
                    or row.get("source_owner") != context.get("owner")
                    or row.get("project_id") != context.get("project_id")
                    or row.get("author") != context.get("owner")
                    or row.get("approval_state") == "rejected"
                    or not row.get("source_episode")
                    or not row.get("recorded_at")
                    or not row.get("valid_from")):
                continue
        elif isinstance(binding, dict) and (
            binding.get("owner") != context.get("owner") or binding.get("project_id") != context.get("project_id")
        ):
            continue
        keep[rid] = row
    # Cascading removal: a retained derived ref cannot rest on a filtered input.
    while True:
        stale = {rid for rid, row in keep.items() if row.get("kind") == "computed"
                 and any(str(source) not in keep for source in row.get("inputs") or [])}
        if not stale:
            return keep
        keep = {rid: row for rid, row in keep.items() if rid not in stale}
