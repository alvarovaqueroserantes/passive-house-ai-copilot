"""Deterministic patch engine — anchored mutations for the PHPP graph.

Pattern source: DeepSeek Harness dsh-tool-str-replace-editor +
dsh-fs-observation-policy + dsh-fs-local. The agent never returns whole
objects; it returns ONE anchored patch at a time, and the engine enforces
the three non-negotiable rules ported from the harness:

1. The target resolves to EXACTLY ONE writable cell. Zero or multiple
   matches abort with a structured code and the remedy (AMBIGUOUS_TARGET
   names the candidates, exactly like FS_AMBIGUOUS_EDIT lists match lines).
2. Writes are anchored: expect_old must equal the current value, else
   ANCHOR_MISMATCH — the FS_STALE_VERSION check, moved BEFORE the write.
3. Apply is observed, atomic per target and verified afterwards; a failure
   is a structured, 200-char-truncated error the loop can feed back to the
   model (the harness feeds the model exactly "Error: <message>" and keeps
   the structured {message, info:{name, code}} on the durable event).

The engine is write-path-agnostic: it validates against the graph session
and applies through an injected writer. RecalcWriter routes lever patches
through the platform real verified write path (app/toolkit.evaluate_change);
raw cell writes are declared integration-phase work (phpp_graph_eval.
_write_scalar + recalc.recalc_and_merge), and the engine refuses them
loudly instead of pretending.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from .. import evidence

# ── the patch vocabulary ───────────────────────────────────────────────────────

PatchAction = Literal["UPDATE_NODE", "SET_CELL", "SET_LEVER", "REPLACE_COMPONENT"]

@dataclass(frozen=True)
class Patch:
    """One anchored mutation. The agent only way to change the design.

    target    node id / coordinate / named range / lever name
    attr      which attribute changes (thickness, u_value, lambda, value, ...)
    value     the new value
    expect_old optional anchor: the value the target must currently hold.
    reason    why the change is proposed — surfaced in the ledger, never trusted.
    """

    action: PatchAction
    target: str
    attr: str = "value"
    value: Any = None
    expect_old: Any = None
    reason: str = ""
    file_path: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "target": self.target,
            "attr": self.attr,
            "value": self.value,
            "expect_old": self.expect_old,
            "reason": self.reason,
        }


# ── error taxonomy (one stable vocabulary, harness-style) ──────────────────────

ERROR_CODES = (
    "UNKNOWN_TARGET",       # nothing at this address
    "AMBIGUOUS_TARGET",     # one name, N cells — pass a single coordinate
    "UNWRITABLE_ATTR",      # attr not writable for this node kind
    "ANCHOR_MISMATCH",      # expect_old != current value (checked BEFORE write)
    "VALUE_INVALID",        # type/range violation
    "NOT_OBSERVED",         # read-before-write gate
    "WRITE_FAILED",         # the writer refused or the recalc did not verify
    "UNSUPPORTED_PATH",     # this patch class has no verified writer yet
)
# The engine's OWN codes. `PatchError.code` may also carry the upstream tool's code
# when `RecalcWriter` forwards a classified `evaluate_change` refusal
# (RECALC_UNVERIFIED, BROKEN_WRITE_SLOT, ...): every such code is already in
# `evidence.ERROR_CODES`, because `evidence.error` refused to mint it otherwise.

#: The user hard requirement: a failed simulation error, fed back to the
#: model, is truncated to this many characters (shared with eval_runner).
MAX_ERROR_CHARS = 200


def _clip(text: Any, limit: int = MAX_ERROR_CHARS) -> str:
    """Truncate a message for the model, always keeping the tail readable."""
    s = str(text).strip()
    if len(s) <= limit:
        return s
    return s[: limit - 20].rstrip() + " ... [truncated]"


class PatchError(Exception):
    """A refused patch. code + detail are the structured event; the model only
    ever sees the truncated message (harness toolErrorResult contract)."""

    def __init__(self, code: str, detail: str, *, remedy: str = "",
                 verification: Optional[dict] = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.remedy = remedy or _DEFAULT_REMEDIES.get(code, "")
        #: The recalculation gate's typed finding, forwarded verbatim from the
        #: tool that made it (`toolkit.evaluate_change`'s ``verification``).
        #: ``None`` for every refusal the engine raises on its own account.
        self.verification = verification

    @property
    def feedback(self) -> str:
        """Exactly what the loop hands back to the model — truncated to 200 chars."""
        msg = f"REJECTED — {self.code}: {self.detail}"
        if self.remedy:
            msg += f" ({self.remedy})"
        return _clip(msg)

    def to_dict(self) -> dict:
        return {"code": self.code, "message": _clip(self.detail), "remedy": self.remedy}


_DEFAULT_REMEDIES: dict[str, str] = {
    "UNKNOWN_TARGET": "check the coordinate with search_nodes or trace_cell",
    "AMBIGUOUS_TARGET": "pass a single coordinate (Sheet!A1), not a range",
    "UNWRITABLE_ATTR": "this attribute is derived, not an input — pick a writable lever",
    "ANCHOR_MISMATCH": "re-read the node, then retry with the current value as expect_old",
    "NOT_OBSERVED": "read the node first, then retry",
    "WRITE_FAILED": "the recalc did not verify — see the truncated error",
    "UNSUPPORTED_PATH": "use a supported patch class (SET_LEVER / UPDATE_NODE on a lever)",
}


# ── resolution ─────────────────────────────────────────────────────────────────

_COORD_RE = re.compile(r"^[A-Za-z0-9_.\-]+![A-Za-z$]+\$?[0-9]+(?:\:[A-Za-z$]+\$?[0-9]+)?$")

_NUMERIC_ATTRS = frozenset({"value", "thickness", "u_value", "lambda", "g_value", "n50"})
_COMPONENT_ATTRS = frozenset({"component", "glazing_component", "frame_component", "ventilation_unit_component"})

#: Default writable attributes per node kind. The real per-workbook writability
#: lives in app/phpp_graph_eval (writable_levers / _LEVER_SPECS); this set is the
#: engine conservative default and is overridable per call via writable_attrs.
DEFAULT_WRITABLE_ATTRS = frozenset(_NUMERIC_ATTRS | _COMPONENT_ATTRS)


@dataclass(frozen=True)
class Resolution:
    """One patch, fully resolved and validated — ready for the writer."""

    patch: Patch
    coordinate: Optional[str]   # single cell, when the target is a cell/range/name
    lever: Optional[str]        # lever name, when the target is a lever
    current_value: Any
    kind: str                   # "cell" | "lever" | "component"
    evidence_ref: Optional[dict] = None


def _cells_of_ref(session, ref: str) -> list[str]:
    """Resolve a named range or coordinate to a flat list of cell coordinates."""
    names = getattr(session.graph, "named_ranges", None) or {}
    target = names.get(ref, ref)
    if not isinstance(target, str):
        return []
    coords: list[str] = []
    for area in target.split(","):
        area = area.strip()
        if ":" in area:
            sheet, _, span = area.rpartition("!")
            m = re.match(r"^([A-Z]+)([0-9]+):([A-Z]+)([0-9]+)$", span.strip())
            if not m:
                continue
            c1, r1, c2, r2 = m.groups()
            for r in range(int(r1), int(r2) + 1):
                for ci in range(_col_index(c1), _col_index(c2) + 1):
                    coords.append(f"{sheet}!{_col_name(ci)}{r}")
                    if len(coords) > 512:  # defensive: never expand a sheet-wide range
                        return coords
        else:
            coords.append(area)
    return coords


def _col_index(name: str) -> int:
    n = 0
    for ch in name:
        n = n * 26 + (ord(ch.upper()) - ord("A") + 1)
    return n


def _col_name(index: int) -> str:
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(ord("A") + rem) + out
    return out


def _current_value(session, coordinate: str) -> Any:
    store = getattr(session.graph, "nodes", None)
    if store is None:
        return None
    try:
        if hasattr(store, "field"):
            return store.field(coordinate, "value")
        return (store.get(coordinate) or {}).get("value")
    except Exception:  # pragma: no cover - defensive
        return None


def _writable_lever_index(session) -> dict[str, str]:
    """lever name -> named range/coordinate it writes, for THIS workbook.
    Uses the real per-workbook catalogue when the module is importable; the
    stub tests inject their own."""
    try:
        from ..phpp_graph_eval import writable_levers

        rows = writable_levers(session) or []
        return {str(r.get("lever")): str(r.get("coordinate") or "") for r in rows if r.get("lever")}
    except Exception:  # pragma: no cover - importable in the app; tests inject
        return {}


# ── the validator ───────────────────────────────────────────────────────────────

def validate_patch(
    patch: Patch,
    session,
    *,
    writable_attrs: frozenset[str] = DEFAULT_WRITABLE_ATTRS,
    lever_index: Optional[dict[str, str]] = None,
    observed: Optional[set[str]] = None,
    require_observation: bool = True,
) -> Resolution:
    """Resolve + validate one patch. Raises PatchError with a structured code;
    never applies anything."""
    if session is None:
        raise PatchError("UNKNOWN_TARGET", "no workbook session to validate against.")
    if not patch.target or not patch.target.strip():
        raise PatchError("UNKNOWN_TARGET", "target must name a cell, named range or lever.")
    target = patch.target.strip()

    if patch.action == "SET_LEVER":
        return _validate_lever(patch, session, lever_index=lever_index,
                              observed=observed, require_observation=require_observation)

    # Everything else resolves through the graph nodes.
    store = getattr(session.graph, "nodes", None)
    if store is None:
        raise PatchError("UNKNOWN_TARGET", "this session has no graph nodes.")
    names = getattr(session.graph, "named_ranges", None) or {}
    coords = _cells_of_ref(session, target) if ("!" in target or target in names) else [target]
    coords = [c for c in coords if c in store]
    if not coords:
        raise PatchError("UNKNOWN_TARGET", f"target {target!r} resolves to nothing in the graph.")
    if len(coords) > 1:
        raise PatchError(
            "AMBIGUOUS_TARGET",
            f"target {target!r} resolves to {len(coords)} cells; a patch must name exactly one.",
        )
    coordinate = coords[0]

    if require_observation and observed is not None and coordinate not in observed:
        raise PatchError(
            "NOT_OBSERVED",
            f"node {coordinate} has not been read this turn.",
        )

    attr = patch.attr or "value"
    if attr not in writable_attrs:
        raise PatchError(
            "UNWRITABLE_ATTR",
            f"attribute {attr!r} is not writable for {coordinate}.",
        )

    _check_value(patch, attr)

    current = _current_value(session, coordinate)
    if patch.expect_old is not None and not _values_equal(patch.expect_old, current):
        raise PatchError(
            "ANCHOR_MISMATCH",
            f"anchor mismatch at {coordinate}: expected {patch.expect_old!r}, current {current!r}.",
        )

    return Resolution(
        patch=patch,
        coordinate=coordinate,
        lever=None,
        current_value=current,
        kind="cell",
        evidence_ref=evidence.cell_ref(
            coordinate, label=f"{coordinate} {attr}", value=current, sheet=coordinate.split("!")[0],
        ),
    )


def _validate_lever(patch: Patch, session, *, lever_index, observed, require_observation) -> Resolution:
    if patch.attr not in ("value",):
        raise PatchError("UNWRITABLE_ATTR", "SET_LEVER only writes the lever value.")
    idx = dict(lever_index or _writable_lever_index(session))
    coord = idx.get(patch.target.strip())
    if not coord:
        raise PatchError(
            "UNKNOWN_TARGET",
            f"lever {patch.target!r} is not writable in this workbook.",
            remedy="list writable levers first (toolkit writable_levers / find_levers).",
        )
    if require_observation and observed is not None and coord not in observed:
        raise PatchError("NOT_OBSERVED", f"lever target {coord} has not been read this turn.")
    _check_value(patch, "value")
    current = _current_value(session, coord)
    if patch.expect_old is not None and not _values_equal(patch.expect_old, current):
        raise PatchError(
            "ANCHOR_MISMATCH",
            f"anchor mismatch at lever {patch.target!r} ({coord}): expected {patch.expect_old!r}, current {current!r}.",
        )
    return Resolution(
        patch=patch, lever=patch.target.strip(), coordinate=coord, current_value=current, kind="lever",
    )


def _check_value(patch: Patch, attr: str) -> None:
    if attr in _COMPONENT_ATTRS:
        if not isinstance(patch.value, str) or not patch.value.strip():
            raise PatchError("VALUE_INVALID", f"{attr} must be a non-empty component name.")
        return
    if attr in _NUMERIC_ATTRS:
        try:
            v = float(patch.value)
        except (TypeError, ValueError):
            raise PatchError("VALUE_INVALID", f"{attr} must be a number, got {patch.value!r}.")
        if attr == "thickness" and not (0 < v <= 2.0):
            raise PatchError("VALUE_INVALID", f"thickness {v} out of bounds (0, 2.0] m.")
        if attr == "u_value" and not (0 < v <= 10):
            raise PatchError("VALUE_INVALID", f"u_value {v} out of bounds (0, 10] W/(m2K).")
        if attr == "lambda" and not (0 < v <= 1):
            raise PatchError("VALUE_INVALID", f"lambda {v} out of bounds (0, 1] W/(mK).")
        return
    raise PatchError("UNWRITABLE_ATTR", f"attribute {attr!r} is not writable.")


def _values_equal(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return str(a) == str(b)


# ── writers ─────────────────────────────────────────────────────────────────────

class PatchWriter:
    """Interface: apply a validated Resolution and report what changed."""

    def apply(self, resolution: Resolution, ctx: Optional[dict] = None) -> dict:
        raise NotImplementedError


class RecalcWriter(PatchWriter):
    """The real write path: app/toolkit.evaluate_change (lever mode).

    evaluate_change writes a copy of the workbook, recalculates it under
    LibreOffice, and returns exact after-values, certification verdicts read
    from that copy, write_details per lever and the exact_recalc cell refs for
    all of it. Raw cell writes (SET_CELL / UPDATE_NODE on an arbitrary
    coordinate) have no verified writer yet and are refused as UNSUPPORTED_PATH
    — wiring them through phpp_graph_eval._write_scalar +
    recalc.recalc_and_merge is the integration-phase unit.

    THE CONTRACT THIS READS, measured (2026-09-17) rather than assumed, because
    reading it wrong is what this class did for its whole life. A toolkit
    executor returns one of two shapes and neither is flat:

        success   evidence.result(payload, refs)
                  -> {"data": payload, "evidence": [ref dicts]}
        refusal   evidence.error(message, ...)
                  -> {"data": None, "evidence": [], "error": message, ...}

    ``error`` is the ONE key that lives at the top level; ``applied``,
    ``write_details``, ``not_writable``, ``exact_outputs``, ``verdicts`` and
    ``verification`` all live under ``data``. This writer used to read every one
    of them off the top level, so each ``.get`` returned ``None``, ``verified``
    was always False, and ``eval_runner._recalc_calc`` raised NOT_VERIFIED on
    every real call. There is no ``recalc`` key on the payload at all — that
    name belongs to the *engine's* row inside ``phpp_graph_eval``, which
    ``toolkit.evaluate_change`` consumes and does not republish. The keys
    forwarded below are spelled exactly as the payload spells them: a rename on
    the way through is where the next drift would hide.
    """

    def apply(self, resolution: Resolution, ctx: Optional[dict] = None) -> dict:
        patch = resolution.patch
        if resolution.kind != "lever":
            raise PatchError(
                "UNSUPPORTED_PATH",
                "RecalcWriter only applies SET_LEVER patches today; raw cell writes are integration-phase work.",
            )
        from .. import toolkit

        args = {"changes": {patch.target.strip(): patch.value}}
        if patch.file_path:
            args["file_path"] = patch.file_path
        res = toolkit.evaluate_change(args, ctx or {})
        if res.get("error"):
            # THE UPSTREAM'S OWN CODE, when it classified the failure. This used to
            # be `WRITE_FAILED` for everything, so a workbook whose cache does not
            # reproduce (RECALC_UNVERIFIED) left `propose_change` looking exactly
            # like a write that broke, and the turn could not see the one fact
            # it needs to withdraw that workbook's cached numbers
            # (`app/unverified_workbook.py`). `WRITE_FAILED` stays the fallback
            # for a refusal nobody coded, and the gate's finding travels with it.
            raise PatchError(toolkit.failure_code(res) or "WRITE_FAILED", str(res["error"]),
                             verification=res.get("verification"))
        data = res.get("data")
        if not isinstance(data, dict):
            raise PatchError(
                "WRITE_FAILED",
                "evaluate_change returned no payload to read (neither a result nor an error).",
            )

        applied = list(data.get("applied") or [])
        not_writable = list(data.get("not_writable") or [])
        if not applied and not_writable:
            # `_no_changes_applied` is a SUCCESS-shaped return with an empty
            # `applied` and the reasons under `not_writable` — a wrong lever, not
            # a broken workbook. It deserves the attribute code and the reasons,
            # not "the recalc did not verify".
            raise PatchError("UNWRITABLE_ATTR", f"not writable: {not_writable}")

        verification = dict(data.get("verification") or {})
        exact_outputs = dict(data.get("exact_outputs") or {})
        # `verified` here means exactly what `verified_baseline` means upstream
        # and nothing looser. `toolkit.evaluate_change` writes
        # `verification.status == "verified"` on ONE branch: the one where the
        # unmodified copy reproduced its own cached values (the engine's
        # `recalc.status == "exact"`). Every other branch either refuses with
        # RECALC_UNVERIFIED / BROKEN_WRITE_SLOT — caught above as an error — or
        # reports `no_changes_applied`. The applied lever and the non-empty KPI
        # set are required as well so that a payload claiming verification with
        # nothing measured cannot read as a measurement. A false "verified" here
        # would be far worse than the always-refuse this replaced.
        verified = bool(
            verification.get("status") == "verified" and applied and exact_outputs)
        out = {
            "write_details": data.get("write_details") or {},
            "verified": verified,
            "verification": verification,
            "applied": applied,
            "not_writable": not_writable,
            "exact_outputs": exact_outputs,
            "baseline_outputs": dict(data.get("baseline_outputs") or {}),
            "deltas": dict(data.get("deltas") or {}),
            # WHAT THIS USED TO THROW AWAY. `evaluate_change` publishes an
            # exact_recalc cell ref for the lever it wrote and one per KPI it
            # read back, each with the workbook's own coordinate, value and
            # unit. They are already `to_dict()`-shaped — the wire form — and
            # are forwarded verbatim rather than re-minted, so the two tools'
            # refs for one change are one fact and dedupe in the ledger.
            "evidence": list(res.get("evidence") or []),
        }
        # The recalculated copy's own criteria tables, keyed by standard —
        # forwarded only when the payload carries the key. `evaluate_change`
        # POPS `verdicts` when it measured none, for the reason its own comment
        # gives: an empty dict "would read as 'nothing applies' rather than 'not
        # measured'". A `data.get("verdicts") or {}` here would put that dict
        # back and flatten the distinction one layer down.
        #
        # THIS IS THE RULE STEP'S ONLY SOURCE. `eval_runner._bodye_rules` reads it
        # off `CalcOutcome.verdicts` and dispatches nothing; it used to call
        # `check_compliance`, which resolves its path from `args`/`ctx` and so
        # judged the turn's own UNMODIFIED workbook while the payload presented
        # the result as the verdict on the patch. Dropping a key here therefore
        # costs the verdicts, and turning an absent one into `{}` costs the
        # difference between "passes" and "nobody measured".
        if "verdicts" in data:
            out["verdicts"] = data["verdicts"]
        return out


# ── apply ─────────────────────────────────────────────────────────────────────

def apply_patch(
    patch: Patch,
    session,
    *,
    writer: Optional[PatchWriter] = None,
    ctx: Optional[dict] = None,
    writable_attrs: frozenset[str] = DEFAULT_WRITABLE_ATTRS,
    lever_index: Optional[dict[str, str]] = None,
    observed: Optional[set[str]] = None,
    require_observation: bool = True,
) -> dict:
    """Validate, then apply through the writer, then report before/after.

    Never partial: validation failures raise PatchError before anything runs;
    writer failures raise WRITE_FAILED with the truncated detail. Returns the
    toolkit contract {"data": ..., "evidence": [...]}.
    """
    resolution = validate_patch(
        patch, session,
        writable_attrs=writable_attrs, lever_index=lever_index,
        observed=observed, require_observation=require_observation,
    )
    w = writer or RecalcWriter()
    try:
        result = w.apply(resolution, ctx)
    except PatchError as exc:
        raise exc
    except Exception as exc:  # noqa: BLE001 — a writer crash is a structured refusal
        raise PatchError("WRITE_FAILED", f"{type(exc).__name__}: {_clip(exc)}")
    # Rule 3: apply is verified afterwards. An unverified write is a refusal,
    # not a success — the loop must never reason from a number that did not check.
    if not result.get("verified"):
        raise PatchError("WRITE_FAILED", "the recalc did not verify the write.")
    # The writer's `evidence` is a list of refs, not payload data: it belongs in
    # the result's `evidence`, not nested inside its `data`. Splatting it into
    # `data` would have hidden real exact_recalc cell refs one level below where
    # anything looks for them.
    recalc_refs = list(result.get("evidence") or [])
    data = {
        "patch": patch.to_dict(),
        "before": resolution.current_value,
        "after": patch.value,
        **{k: v for k, v in result.items() if k != "evidence"},
    }
    refs = [resolution.evidence_ref] if resolution.evidence_ref else []
    out = evidence.result(data, refs)
    # Appended as dicts, deliberately: they arrive already `to_dict()`-shaped
    # from the tool that minted them, and re-building EvidenceRef objects only
    # to serialise them again would be a second, drifting copy of that mapping.
    out["evidence"].extend(recalc_refs)
    return out


# ── batch (sequential, fail-fast, rollback documented) ────────────────────────

@dataclass
class BatchResult:
    applied: list[dict] = field(default_factory=list)
    failed: Optional[dict] = None          # {patch, error} of the first failure


def apply_batch(
    patches: list[Patch],
    session,
    *,
    writer: Optional[PatchWriter] = None,
    ctx: Optional[dict] = None,
    observed: Optional[set[str]] = None,
) -> BatchResult:
    """Apply patches in order; stop at the first refusal.

    True rollback (restore the pre-batch workbook copy) is integration-phase:
    the RecalcWriter already writes a COPY of the workbook, so a batch is
    naturally all-or-nothing on the source file. This stub is fail-fast and
    reports exactly which patch failed and why (truncated to 200 chars).
    """
    out = BatchResult()
    for patch in patches:
        try:
            res = apply_patch(patch, session, writer=writer, ctx=ctx, observed=observed)
            out.applied.append(res.get("data") or {})
        except PatchError as exc:
            out.failed = {"patch": patch.to_dict(), "error": exc.to_dict()}
            break
    return out
