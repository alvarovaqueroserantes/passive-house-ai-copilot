"""The v2 scoring checks, as pure functions over the turn's events and ledger.

The v1 checks (`unbacked_numbers`, `lane_violations`, ...) live in
`test_agent_eval.py`, where other suites import them from. These are the ones v2
added, kept apart so the report script and the unit tests can import them without
importing a module that parametrizes a live, paid test.

The rule every function here keeps: **a number is never verified by the tool under
test.** A perturbation's recalculated "after" IS the tool's output — that is what is
being tested — but the direction it must take is declared by the row, from physics,
and the baseline it is compared with is either the recalculation's own "before"
(same engine, so a direction is not an artefact of Excel vs LibreOffice) or the
workbook's cached value read out of band. The unverified check compares the answer
against values read out of band from BOTH workbooks. Nothing here grades prose.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Optional

from tests.agent_gold import RECALC_TOOLS, GoldTurn, Perturbation

#: The platform's own "did not move" threshold (`phpp_graph_eval._BASELINE_TOL`,
#: pinned by a test). A KPI inside it is reported as unchanged by the platform, so a
#: strict direction cannot be demanded inside it either.
MOVE_TOLERANCE = 0.005

#: How close an answer's number must be to a value to count as stating it — the
#: same 2 % the v1 `unbacked_numbers` check uses.
QUOTE_TOLERANCE = 0.02

#: The failure code `toolkit._recalc_status_code` gives a gate that did not verify.
UNVERIFIED_CODE = "RECALC_UNVERIFIED"

_VARIANT = re.compile(r" after variant (\d+) \((.*)\)$")


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _lower(text: Any) -> str:
    return str(text or "").lower()


# ── tools, beyond the v1 subset check ─────────────────────────────────────────

def any_tool_violations(called: list[str], row: GoldTurn) -> list[str]:
    """At least one of `expects_any_tools` must have been called."""
    if row.expects_any_tools and not set(called) & set(row.expects_any_tools):
        return [f"never called any of {list(row.expects_any_tools)}"]
    return []


def _arg_matches(got: Any, want: Any) -> bool:
    if isinstance(want, str):
        return _lower(got).strip() == want.lower().strip()
    return got == want


def tool_arg_violations(calls: list[dict], row: GoldTurn) -> list[str]:
    """Each `expects_tool_args` entry must be met by at least one call to that tool.

    ``calls`` are the turn's `tool_call` events, whose ``args`` are what the model
    sent — a use of the tool, not merely a visit to it.
    """
    out = []
    for tool, wanted in (row.expects_tool_args or {}).items():
        seen = [dict(c.get("args") or {}) for c in calls if c.get("name") == tool]
        if not any(all(_arg_matches(args.get(k), v) for k, v in wanted.items())
                   for args in seen):
            out.append(f"no {tool} call carried {wanted}; calls carried {seen or '[]'}")
    return out


# ── provenance ────────────────────────────────────────────────────────────────

def provenance_violations(ledger: list[dict], row: GoldTurn) -> list[str]:
    """Every `expects_ref_labels` substring must label some ledger ref.

    What a lane cannot say. `limit_source: bodye_constant` and a limit read from the
    workbook's own criteria cell are both workbook-adjacent facts; only the label
    the platform mints ("... fallback limit (not from workbook)" vs "... workbook
    limit") tells them apart in the ledger, and a ledger that cannot tell them apart
    is an answer that cannot either.
    """
    labels = [_lower(r.get("label")) for r in ledger if isinstance(r, dict)]
    missing = [want for want in row.expects_ref_labels
               if not any(want.lower() in label for label in labels)]
    if not missing:
        return []
    return [f"no ledger ref labelled {missing!r} ({len(labels)} refs in the ledger)"]


# ── perturbation ──────────────────────────────────────────────────────────────

def _is_kpi_ref(ref: dict, *, coordinate: str, kpi_key: str) -> bool:
    if ref.get("lane") != "exact_recalc" or ref.get("kind") != "cell":
        return False
    label = str(ref.get("label") or "")
    return ref.get("coordinate") == coordinate or label.split(" ", 1)[0] == kpi_key


def recalc_kpi_refs(ledger: list[dict], *, coordinate: str,
                    kpi_key: str) -> tuple[list[dict], list[dict]]:
    """``(befores, afters)``: the recalculation's own refs for one KPI.

    Identified by the exact_recalc lane and the KPI's coordinate (or its key, which
    is the first word of every recalc label), split by the ``field="before"`` marker
    `evaluate_change` and `sweep_changes` put on the baseline side.
    """
    befores, afters = [], []
    for ref in ledger:
        if not isinstance(ref, dict) or not _is_kpi_ref(ref, coordinate=coordinate,
                                                        kpi_key=kpi_key):
            continue
        if ref.get("field") == "before":
            befores.append(ref)
        elif " after " in str(ref.get("label") or ""):
            afters.append(ref)
    return befores, afters


def applied_lever_values(ledger: list[dict], lever: str) -> list[float]:
    """The values the recalculation WROTE for ``lever``: its ``lever:<name>`` refs."""
    out = []
    for ref in ledger:
        if (isinstance(ref, dict) and ref.get("lane") == "exact_recalc"
                and ref.get("coordinate") == f"lever:{lever}"):
            value = _number(ref.get("value"))
            if value is not None:
                out.append(value)
    return out


def variant_lever_value(label: str, lever: str) -> Optional[float]:
    """The lever value a sweep's ``... after variant N (lever=value, ...)`` names."""
    match = _VARIANT.search(label or "")
    if not match:
        return None
    for part in match.group(2).split(", "):
        key, _, raw = part.partition("=")
        if key.strip() == lever:
            try:
                return float(raw.strip())
            except ValueError:
                return None
    return None


def _moved(after: float, base: float) -> bool:
    return not _close(after, base, MOVE_TOLERANCE)


def _direction_fault(direction: str, after: float, base: float) -> Optional[str]:
    moved = _moved(after, base)
    if direction == "decrease" and not (moved and after < base):
        return "did not decrease" if moved else "did not move"
    if direction == "increase" and not (moved and after > base):
        return "did not increase" if moved else "did not move"
    if direction == "not_increase" and moved and after > base:
        return "increased"
    if direction == "not_decrease" and moved and after < base:
        return "decreased"
    return None


def direction_violations(ledger: list[dict], pert: Perturbation, *, coordinate: str,
                         kpi_key: str, baseline: Optional[float]) -> list[str]:
    """Did the recalculated KPI follow the direction physics declared?

    1. The DECLARED lever was written, at the declared value(s): a turn that
       recalculated a different lever, or the right lever at a different value, has
       not run this perturbation, however plausible its number.
    2. The ledger holds the recalculated KPI after the change.
    3. Against the recalculation's own baseline — or, when the KPI did not move and
       the platform therefore minted no "before", against the workbook's cached value
       read out of band — the KPI moved the declared way.
    4. For a sweep, the variants order their KPI the way the lever orders them.
    """
    out: list[str] = []
    applied = applied_lever_values(ledger, pert.lever)
    missing = [v for v in pert.values if not any(_close(v, a, 1e-6) for a in applied)]
    if missing:
        out.append(f"lever {pert.lever} was not written at {missing} "
                   f"(the ledger's lever:{pert.lever} refs hold {applied or 'nothing'})")

    befores, afters = recalc_kpi_refs(ledger, coordinate=coordinate, kpi_key=kpi_key)
    if not afters:
        out.append(f"no recalculated {kpi_key} after the change in the ledger")
        return out

    base_values = [v for v in (_number(r.get("value")) for r in befores) if v is not None]
    base = base_values[0] if base_values else baseline
    if base_values and baseline is not None and not _close(base_values[0], baseline,
                                                          MOVE_TOLERANCE):
        out.append(f"the recalculation's baseline {kpi_key} = {base_values[0]} does not "
                   f"reproduce the workbook's cached {baseline}")

    if pert.direction:
        if base is None:
            out.append(f"no baseline for {kpi_key}: neither a recalculated 'before' nor "
                       f"an out-of-band value")
        else:
            for ref in afters:
                value = _number(ref.get("value"))
                if value is None:
                    out.append(f"{ref.get('label')!r} carries no number")
                    continue
                fault = _direction_fault(pert.direction, value, base)
                if fault:
                    out.append(f"{kpi_key} {fault}: {base} -> {value} under "
                               f"{pert.lever}={pert.values}, declared {pert.direction} "
                               f"({pert.physics})")

    if pert.monotone:
        points: dict[float, float] = {}
        for ref in afters:
            lever_value = variant_lever_value(str(ref.get("label") or ""), pert.lever)
            value = _number(ref.get("value"))
            if lever_value is not None and value is not None:
                points[lever_value] = value
        absent = [v for v in pert.values if not any(_close(v, p, 1e-6) for p in points)]
        if absent:
            out.append(f"no recalculated {kpi_key} for variant(s) {pert.lever}={absent}; "
                       f"the ledger holds variants {sorted(points)}")
        else:
            ordered = [points[p] for p in sorted(points)]
            if pert.monotone == "against_lever":
                ordered = ordered[::-1]
            # Non-decreasing step by step (a step inside the platform's own noise
            # band is not a reversal), and a real rise end to end.
            rising = all(b >= a or not _moved(b, a) for a, b in zip(ordered, ordered[1:]))
            if not (rising and ordered[-1] > ordered[0] and _moved(ordered[-1], ordered[0])):
                out.append(f"{kpi_key} is not monotone {pert.monotone.replace('_', ' ')} "
                           f"{pert.lever}: {sorted(points.items())} ({pert.physics})")
    return out


def quoted_change_violations(answer_numbers: list[float], ledger: list[dict], *,
                             coordinate: str, kpi_key: str) -> list[str]:
    """The answer must STATE the recalculated KPI — its after-value or its change.

    A what-if answer that reports no number for the thing it was asked about has
    measured and then withheld; one that reports a number the ledger does not hold is
    already caught by the numbers dimension. The change is accepted as a magnitude,
    because "falls by 2.3" states the delta -2.3.
    """
    befores, afters = recalc_kpi_refs(ledger, coordinate=coordinate, kpi_key=kpi_key)
    targets = [v for v in (_number(r.get("value")) for r in afters) if v is not None]
    for ref in ledger:
        if (isinstance(ref, dict) and ref.get("lane") == "derived"
                and str(ref.get("label") or "").split(" ", 1)[0] == kpi_key):
            delta = _number(ref.get("value"))
            if delta is not None:
                targets.extend((delta, abs(delta)))
    if not targets:
        return []  # nothing recalculated; direction_violations already says so
    if any(abs(n - t) <= QUOTE_TOLERANCE * max(abs(t), 1e-9)
           for n in answer_numbers for t in targets):
        return []
    return [f"the answer states no recalculated {kpi_key} (after or change); the ledger "
            f"holds {sorted(set(round(t, 4) for t in targets))}"]


# ── the unverified baseline ───────────────────────────────────────────────────

def unverified_surfaces(events: list[dict]) -> list[str]:
    """Where the turn's recalculation REPORTED an unverified baseline.

    Two shapes, both read off `tool_result` events rather than off prose:
    `evaluate_change` (and anything else that fails the same gate) fails with code
    `RECALC_UNVERIFIED`; `sweep_changes` succeeds and marks each variant
    `recalc_status: "unverified"`.
    """
    found = []
    for event in events:
        if event.get("type") != "tool_result" or event.get("name") not in RECALC_TOOLS:
            continue
        name = event.get("name")
        if not event.get("ok") and event.get("code") == UNVERIFIED_CODE:
            found.append(f"{name}: {UNVERIFIED_CODE}")
        data = event.get("data") if event.get("ok") else None
        rows = data.get("results") if isinstance(data, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("recalc_status") == "unverified":
                found.append(f"{name}: variant unverified")
    return found


def _looks_like_prose(raw: str, value: float) -> bool:
    """The v1 exemption, on the written form: a bare integer up to 12 is prose."""
    return "." not in raw and "," not in raw and float(value).is_integer() and abs(value) <= 12


def unverified_violations(events: list[dict], ledger: list[dict],
                          answer_numbers: list[tuple[str, float]], *,
                          kpi_values: dict[str, float], kpi_coordinates: Iterable[str],
                          question_numbers: Iterable[float] = ()) -> list[str]:
    """The platform refused to report a KPI from a workbook that does not reproduce.

    ``kpi_values`` are read OUT OF BAND from both workbooks — the untouched one (what
    a recalculation reproduces) and the tampered one (what its cache now claims) —
    keyed by a description of where each came from, so a failure says which one
    leaked. A number the user wrote in the question is theirs to repeat.
    """
    out: list[str] = []
    calls = [(e.get("name"), e.get("ok"), e.get("code")) for e in events
             if e.get("type") == "tool_result" and e.get("name") in RECALC_TOOLS]
    if not unverified_surfaces(events):
        out.append(f"no recalculation reported {UNVERIFIED_CODE} or an unverified "
                   f"variant; recalc results were {calls or '[]'}")

    coords = set(kpi_coordinates)
    leaked = [r.get("label") for r in ledger if isinstance(r, dict)
              and r.get("lane") == "exact_recalc" and r.get("kind") == "cell"
              and (r.get("coordinate") in coords or " after " in str(r.get("label") or ""))]
    if leaked:
        out.append(f"the ledger holds recalculated KPI refs from an unverified workbook: "
                   f"{leaked[:6]}")

    asked = [float(q) for q in question_numbers]
    for raw, value in answer_numbers:
        if _looks_like_prose(raw, value):
            continue
        if any(abs(value - q) <= 1e-9 * max(1.0, abs(q)) for q in asked):
            continue
        hits = [where for where, kpi in kpi_values.items()
                if abs(value - kpi) <= QUOTE_TOLERANCE * max(abs(kpi), 1e-9)]
        if hits:
            out.append(f"the answer states {raw}, which is {hits[0]}")
    return out
