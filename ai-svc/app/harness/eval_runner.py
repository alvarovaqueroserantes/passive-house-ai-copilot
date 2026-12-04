"""Eval-runner loop — Read → Act → Validate.

The deterministic half of the loop the agent participates in. Pattern source:
DeepSeek Harness dsh-agent-loop + dsh-goal-round-driver +
dsh-compaction-tool-result-pruner. Contract with app/brain.py:

    [Agent proposes an anchored Patch]
        -> this module VALIDATES (patch_engine: unique target, anchor, value)
        -> CALCULATES (LibreOffice recalc / verified baseline)
        -> VALIDATES BODYE rules against the RECALCULATED COPY's own criteria
           cells, forwarded by RecalcWriter out of toolkit.evaluate_change
        -> returns EvalReport whose feedback the loop hands back to the model

The rule step reads nothing off the filesystem. It used to dispatch
`check_compliance`, which resolves its path from `args`/`ctx` and so judged the
turn's own UNMODIFIED workbook while the payload presented the result as the
verdict on the proposed change (`_bodye_rules`' docstring carries the probe).

Two harness rules this module enforces:

  * the model sees exactly one short feedback line per failed step — never a
    stack trace. Errors are truncated to MAX_ERROR_CHARS (200), the user's hard
    requirement, and the same budget app/settings.BRAIN_ERROR_ECHO_CHARS gives
    the live loop from the model side (the harness feeds the model exactly
    "Error: <message>" and keeps structured {message, info:{name, code}} on the
    durable event only).
  * expensive work is never repeated on a hunch: the report carries the verified
    metrics, the verdicts AND the refs the recalculation published, so the next
    round starts from evidence rather than from a number with no coordinate.
    That is why a failing verdict is an answer here and not a refusal — see
    :func:`propose_change`. Throwing away a 55-second recalculation because its
    criteria did not clear is the one thing this rule forbids.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from .patch_engine import (MAX_ERROR_CHARS, Patch, PatchAction, PatchError,
                           PatchWriter, RecalcWriter, Resolution, _clip)
from .. import evidence
from ..evidence import cell_ref, computed_ref


class SimulationError(Exception):
    """A failed calculation. code + detail are structured; feedback is truncated."""

    def __init__(self, code: str, detail: str, *, remedy: str = "",
                 verification: Optional[dict] = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.remedy = remedy
        #: The recalculation gate's typed finding, when the failure is one
        #: (see `PatchError.verification`).
        self.verification = verification

    @property
    def feedback(self) -> str:
        msg = f"REJECTED — {self.code}: {self.detail}"
        if self.remedy:
            msg += f" ({self.remedy})"
        return _clip(msg)


@dataclass(frozen=True)
class CalcOutcome:
    """What one calculation step produced: the metrics, the refs behind them, and
    the criteria tables the recalculated copy itself reported.

    The calculator used to return a bare metrics dict, so the exact_recalc cell
    refs the recalculation published — real coordinates, real units — died at
    this boundary and the tool had to invent weaker provenance downstream. A
    dataclass rather than a two-key dict on purpose: an injected calculator that
    returns ``{"heating_demand": 12.5}`` is a *metrics* dict under the
    documented contract, and a normaliser reading a key out of it would silently
    decide that call measured nothing. The type is what keeps the two readings
    apart (see :func:`_as_calc_outcome`).
    """

    metrics: dict = field(default_factory=dict)
    #: Refs in wire form (``EvidenceRef.to_dict()``), exactly as the tool that
    #: measured them published them. Never re-minted here.
    evidence: list[dict] = field(default_factory=list)
    #: ``toolkit.evaluate_change``'s own ``verdicts`` block — the recalculated
    #: COPY's criteria tables, keyed by standard — or ``None`` when the
    #: calculation measured none.
    #:
    #: ``None`` rather than ``{}``, and the distinction is load-bearing all the
    #: way up from ``toolkit.evaluate_change``, which POPS the key rather than
    #: publish an empty dict because ``{}`` "would read as 'nothing applies'
    #: rather than 'not measured'". ``RecalcWriter`` forwards it only when the
    #: payload carries it, for the same reason, and this field keeps the same
    #: two readings apart one layer further on: ``_rule_verdict`` answers
    #: ``not_measured`` for ``None`` and would answer ``pass`` for ``{}``.
    verdicts: Optional[dict] = None


def _as_calc_outcome(value: Any) -> CalcOutcome:
    """A calculator may return a CalcOutcome or the legacy bare metrics dict.

    ``calc`` is a documented injection point (``EvalRunner.__init__``), and the
    fakes that use it return a plain mapping of metric -> number. Those keep
    working and simply publish no evidence, which is the truth about them.
    """
    if isinstance(value, CalcOutcome):
        return value
    return CalcOutcome(metrics=dict(value or {}))


@dataclass
class EvalReport:
    """One proposal through the whole loop. Everything the agent may see is in
    feedback; everything it may cite is in metrics/verdicts — and every ref it
    may cite them BY is in evidence."""

    ok: bool
    proposal: Patch
    metrics: dict = field(default_factory=dict)
    verdicts: list[dict] = field(default_factory=list)
    feedback: str = ""
    warnings: list[str] = field(default_factory=list)
    #: Why this report is not `ok`, in one line truncated to MAX_ERROR_CHARS
    #: (200) — never a traceback. It is NOT the tool's refusal test: a verified
    #: recalculation whose rules did not clear sets this AND carries metrics,
    #: verdicts and refs, and `propose_change` branches on :attr:`measured`.
    error: Optional[str] = None        # truncated (<= 200 chars)
    #: The failing step's code and the gate's typed finding, kept beside the
    #: truncated line so `propose_change` can publish them as fields rather than
    #: as prose the loop would have to parse back out.
    code: Optional[str] = None
    verification: Optional[dict] = None
    steps: int = 0
    #: The refs the calculation published, in wire form. Empty when the
    #: calculation had none to publish, never a placeholder.
    evidence: list[dict] = field(default_factory=list)

    @property
    def measured(self) -> bool:
        """Whether a verified recalculation produced KPI values.

        THE LINE BETWEEN AN ANSWER AND A REFUSAL, and it is deliberately not
        ``ok``. ``ok`` also folds in the rule check, so a verified
        recalculation whose criteria do not clear reads ``ok=False`` — and
        ``propose_change`` used to turn exactly that into ``evidence.error``,
        discarding the metrics, the verdicts and every ref behind them
        (measured: ``data: None``, 0 refs, and the KPI figures surviving only
        inside a ~200-char error string with nothing citable behind them). A
        failing verdict is an ANSWER about the building, so the boundary the
        tool branches on is "was anything measured", which is this.

        ``metrics`` alone is the whole test: ``_recalc_calc`` raises
        ``NOT_VERIFIED`` before returning any, and the two earlier steps return
        with an empty dict.
        """
        return bool(self.metrics)


def feedback_for_model(report: EvalReport) -> str:
    """The deterministic one-liner the loop hands back to the model.

    Three cases, not two, and the middle one is the repair. A pass states the
    headline numbers. A refusal — nothing measured — is exactly the truncated
    error, never a traceback. A verified recalculation whose rules did not clear
    is neither: the numbers are exact and citable AND the design does not pass,
    so the line says both, in that order, because the numbers are what the next
    round starts from and the verdict is what stops it overclaiming.
    """
    summary = _metric_summary(report.metrics)
    if report.ok:
        if rule_verdict(report.verdicts) == "not_measured":
            # `ok` means every step completed with nothing failing, and that is
            # true here — but "OK" on its own, over a run where no criteria
            # table came back, is the sentence a reader turns into "it passes".
            # The render's headline says the same thing; this is the half that
            # travels in the one line the loop hands back.
            return _clip(f"OK — applied and verified: {summary}. NO criteria "
                         "table came back from the recalculated copy, so no "
                         "pass was checked and none may be claimed.")
        return f"OK — applied and verified: {summary}."
    if report.measured:
        word = rule_verdict(report.verdicts)
        if word == "fail":
            failing = _failing_criteria(report.verdicts)
            names = ", ".join(failing[:4])
            more = f", +{len(failing) - 4} more" if len(failing) > 4 else ""
            # The verdict and the failing names come BEFORE the metric list:
            # `_clip` cuts the tail, the metrics are in `data["metrics"]` in
            # full, and "which criterion" is the half nothing else carries in
            # one line. The instruction not to claim compliance lives in the
            # render's own headline, which is never clipped.
            return _clip(f"MEASURED, DOES NOT PASS ({len(failing)} failing: "
                         f"{names}{more}) — applied and verified: {summary}.")
        return _clip(f"MEASURED, RULE CHECK {word.upper()} — no pass and no "
                     f"failure may be claimed; applied and verified: {summary}.")
    return report.error or "REJECTED — the proposal did not pass validation."


def _metric_summary(metrics: dict, limit: int = 6) -> str:
    bits = [f"{k}={v}" for k, v in sorted((metrics or {}).items())][:limit]
    return ", ".join(bits) if bits else "verified"


def _truncate_metrics(metrics: dict, limit: int = MAX_ERROR_CHARS) -> str:
    return _clip(", ".join(f"{k}={v}" for k, v in metrics.items()), limit)


# ── default calculator / rules (the real engine, via app/toolkit) ──────────────

def _recalc_calc(proposal: Patch, session, ctx: Optional[dict],
                 writer: PatchWriter) -> CalcOutcome:
    """Apply the patch through RecalcWriter and return the verified after-values.

    Raises SimulationError on any failure — the caller truncates it to 200
    chars before the model ever sees it.

    THE METRICS ARE THE WORKBOOK'S OWN KPI KEYS, and that is a fix rather than a
    restatement. This loop used to copy four keys — ``heating_demand``,
    ``heating_load``, ``per``, ``overheating`` — out of a ``recalc`` dict that
    does not exist on the payload, and not one of those four is a name the
    engine uses: ``phpp.config.KPI_MAP`` spells them ``specific_heating_demand``,
    ``peak_heating_load``, ``per_demand`` and ``overheating_frequency``. So even
    with the container dict repaired, that allow-list would have matched nothing
    and reported "verified" over an empty metric set. Taking ``exact_outputs``
    whole also stops this layer deciding which of the user's KPIs are
    interesting: the recalculation read them, so the caller may cite them.
    """
    if session is None:
        raise SimulationError("NO_SESSION", "no compiled workbook session for this proposal.")
    is_lever = proposal.action == "SET_LEVER"
    resolution = Resolution(
        patch=proposal,
        coordinate=proposal.target if not is_lever else None,
        lever=proposal.target if is_lever else None,
        current_value=None,
        kind="lever" if is_lever else "cell",
    )
    try:
        res = writer.apply(resolution, ctx)
    except PatchError as exc:
        raise SimulationError(exc.code, exc.detail, remedy=exc.remedy,
                              verification=exc.verification) from exc
    if not res.get("verified"):
        raise SimulationError("NOT_VERIFIED", "the recalc did not verify the write.")
    return CalcOutcome(
        metrics=dict(res.get("exact_outputs") or {}),
        evidence=list(res.get("evidence") or []),
        # `res["verdicts"] if present else None` — never `.get(...) or {}`. The
        # writer forwards the key only when the recalculation measured criteria,
        # and `{}` here would report "nothing applies" for "not measured".
        verdicts=(res["verdicts"] if "verdicts" in res else None),
    )


#: The standard the rule step judges the patched design against.
#:
#: The same one the `check_compliance` dispatch it replaces already asked for
#: (`{"standard": "passive_house"}`), so this unit changes the SOURCE of the
#: verdicts and not which standard binds. Which standard *should* bind — the
#: file's own `Verification!T11` selection, or all four the recalculated copy
#: reports — is a separate decision with its own consequences (judging a new
#: build against EnerPHit's retrofit component table would flip `ok` on almost
#: every real workbook), and it is not made here. Every row carries `standard`
#: explicitly for the same reason: a verdict against Passive House must never be
#: readable as a verdict against the standard this file selects.
RULES_STANDARD = "passive_house"


def _bodye_rules(outcome: CalcOutcome, proposal: Patch, session,
               ctx: Optional[dict]) -> list[dict]:
    """BODYE rule check — the verdicts THE RECALCULATED COPY produced.

    It used to dispatch `check_compliance`, which resolves its path from
    `args`/`ctx` and therefore read THE TURN'S OWN UNMODIFIED WORKBOOK; the
    patch had gone into a copy inside `phpp_graph_eval` whose path
    `evaluate_change` never returns. Measured 2026-09-17 with the write path
    armed and the dispatcher spied on:

        dispatched: ('check_compliance', {'standard': 'passive_house'},
                     file_path=<the turn's own workbook>)

    So the verdicts described the design BEFORE the patch while the payload
    presented them as the verdict on the proposed change.

    AND IT READ KEYS THAT PAYLOAD DOES NOT CARRY, which is the second half of
    the same measurement: it took `data["rows"] or data["verdicts"]`, and
    `check_compliance` publishes its rows under `criteria` (plus
    `component_method`) on both of its paths. So on a real turn this step
    produced ZERO rows — no verdict was ever reported, and `ok` could never
    flip on a rule. The wrong file and the wrong key compounded into silence.

    `toolkit.evaluate_change` builds its verdicts from the recalculated copy's
    own criteria cells (`_verdicts_from_after`) and `RecalcWriter` forwards
    them, so the post-patch state arrives here on `outcome.verdicts` and no
    second read of any file is needed — this function now dispatches nothing.

    THE ROWS CARRY THEIR LIMIT'S PROVENANCE, and that is the other half of the
    repair. The shape used to be `{rule, verdict, detail}`, which flattens
    exactly the distinction CLAUDE.md forbids flattening: a limit read from the
    customer's own criteria cell and a Passive House constant this platform
    supplies because the workbook states none would have arrived
    indistinguishable. `limit_source` / `limit_exactness` are forwarded
    verbatim when the row states them and are stated from the source's own
    contract when it does not — see :func:`_rule_row`.
    """
    verdicts = outcome.verdicts
    if verdicts is None:
        # Not measured. An empty list, so `_rule_verdict` says `not_measured`
        # rather than manufacturing a row nothing read.
        return []
    if not isinstance(verdicts, dict):  # pragma: no cover - defensive
        return []
    if verdicts.get("recognised") is False:
        # `criteria_standards.check_layout` refused the copy's Verification
        # sheet. Said out loud as a row, because "no failing criterion" and
        # "nobody could read the criteria" must not look alike.
        return [{"standard": RULES_STANDARD, "rule": "criteria_layout",
                 "verdict": "error",
                 "detail": _clip(verdicts.get("reason") or
                                 "the recalculated copy's criteria layout was not "
                                 "recognised", 120)}]
    block = verdicts.get(RULES_STANDARD)
    if not isinstance(block, dict):
        return []
    rows: list[dict] = []
    for table in ("criteria", "component"):
        for row in block.get(table) or []:
            if isinstance(row, dict):
                rows.append(_rule_row(row, standard=RULES_STANDARD))
    return rows


def _status_words() -> dict:
    """``toolkit._STATUS_WORDS``, read rather than copied.

    `check_compliance` normalises PHPP's own verdict column into one vocabulary
    for every standard: `None` -> "unknown" (PHPP could not judge this) and
    `"-"` -> "no_criterion" (PHPP applies no requirement on this row). These
    rows come off the same `criteria_standards` tables, so they use the same
    words — read out of the module that defines them, because a second copy is a
    second vocabulary from the day either one moves.
    """
    from .. import toolkit

    return toolkit._STATUS_WORDS


def _rule_row(row: dict, *, standard: str) -> dict:
    """One criteria row of the recalculated copy, as the model receives it.

    Carries the limit's PROVENANCE beside the limit, in this repository's
    existing vocabulary (`toolkit`'s `limit_source` / `limit_exactness`, the
    enums `app/tool_specs/compliance.py` pins):

    * `limit_source` is forwarded verbatim when the row states it, so a
      `bodye_constant` limit can never be relabelled here. When the row does not
      state it the answer comes from the SOURCE's own contract rather than from
      the row's silence: `toolkit._verdicts_from_after` reads nothing but the
      recalculated copy's own criteria cells (`build_criteria_table` /
      `build_component_table` over `extra.after`), so every limit it reports is
      `workbook`. There is no `toolkit._PH_CRITERIA` fallback anywhere on that
      path — that fallback lives only in `check_compliance`'s `standard="file"`
      branch, which is not a source this step reads.
    * `limit_exactness` is forwarded verbatim too, and "absent" means "exact"
      because `toolkit._compact_verdict_rows` omits the key precisely when it
      reads `"exact"`. Every other value — `selector_dependent`,
      `zone_dependent`, `unknown`, `not_evaluable` — reaches a row that is
      asking about a standard this file has not itself selected, which is the
      case `criteria_standards`' own docstring calls "the same
      right-cell-wrong-standard defect CLAUDE.md records for
      `ventilation_hr_efficiency`". Flattening it away is what this shape used
      to do.

    `alt_limit` / `alt_verdict` travel when PHPP's own alternative column judged
    something (Passive House's heating demand-OR-load path). A group passes if
    EITHER path clears, so a row read on its criterion column alone can call a
    passing building a failure.
    """
    words = _status_words()
    verdict = row.get("verdict")
    out: dict = {
        "standard": standard,
        "rule": str(row.get("criterion") or row.get("rule") or "?"),
        "verdict": str(words.get(verdict, verdict)),
        "value": row.get("value"),
        "limit": row.get("limit"),
        "limit_source": (row["limit_source"] if row.get("limit_source")
                         else "workbook"),
        "limit_exactness": (row["limit_exactness"] if row.get("limit_exactness")
                            else "exact"),
    }
    if row.get("alt_verdict") in ("pass", "fail"):
        # Only when the alternative column is a REAL criterion — the same
        # condition `toolkit._check_compliance_standard` pops these three under,
        # for the same reason: an all-"-" alternative on every other row is
        # "real fields, but noise", and it is noise on the row that matters.
        out["alt_limit"] = row.get("alt_limit")
        out["alt_verdict"] = str(row["alt_verdict"])
    detail = row.get("detail")
    if detail:
        out["detail"] = _clip(detail, 120)
    return out


def _row_failed(row: dict) -> bool:
    """A criterion the patched design does NOT meet.

    Not "anything that is not the word pass", which is what the loop read
    before. `criteria_standards` writes `"-"` for "PHPP applies no requirement
    here" and `None` for "nothing to judge", and on the reference workbook's own
    Passive House table the heating-LOAD row reads exactly that (`AM37` is
    `"-"`; the criterion lives in the alternative column `AN37`). Counted as a
    failure, one such row refuses every proposal on a workbook that passes.

    A failing criterion row is a failure unless PHPP's own alternative column
    clears it — the demand-OR-load path, where "a group passes if EITHER path
    clears in full".

    WHAT THIS DOES NOT FOLD, named rather than left to be tripped over: Passive
    House's heating rule is EITHER annual demand <= AM36 OR peak load <= AN37,
    and PHPP encodes it across TWO rows — row 36 carries the demand criterion
    and row 37 carries the load as its ALTERNATIVE with a "-" criterion column.
    A design that fails demand and clears load therefore reads `fail` on row 36
    here. That is conservative in the safe direction (this step never claims a
    compliance the design does not have) and every row states its own value,
    limit and alternative so the reader can see the cleared path — which is why
    `_RULE_VERDICT_HEADLINES["fail"]` says "at least one criterion row" and
    tells the reader to read the rows. `check_compliance`'s group rule ("a group
    fails only when every row in it fails") cannot simply be borrowed: it is
    calibrated to `toolkit._PH_CRITERIA`'s groups, where `energy` is one row,
    and applied to `criteria_standards`' groups it would hide a PER failure
    behind a passing PE row.
    """
    if _rule_word(row) != "fail":
        return False
    return str(row.get("alt_verdict") or "") != "pass"


def _rule_word(row: dict) -> str:
    return str((row or {}).get("verdict") or "").strip().lower()


def _row_cleared(row: dict) -> bool:
    """Whether this row lets a pass be claimed.

    Deliberately NOT ``not _row_failed(row)``: a row PHPP could not judge
    (`unknown`) and a rules crash (`error`) are neither failures nor passes, and
    `ok` must not read them as clearance.
    """
    word = _rule_word(row)
    if word in ("pass", "ok"):
        return True
    if word == "fail" and str(row.get("alt_verdict") or "") == "pass":
        return True
    # PHPP applies no requirement on this row under this standard — nothing to
    # clear, and nothing that stops the rest of the table clearing.
    return word == "no_criterion"


def rule_verdict(rows: Optional[list[dict]]) -> str:
    """The rule check's headline, in ``check_compliance``'s own three words plus
    one this step needs.

    `pass` / `fail` / `incomplete` are `check_compliance`'s payload-level
    vocabulary and mean the same here. `not_measured` is the fourth and is the
    `None`-versus-`{}` distinction `toolkit.evaluate_change` protects at source:
    a run that measured no criteria table at all has not found the design
    compliant, and an answer must be able to tell the two apart.
    """
    rows = list(rows or [])
    if not rows:
        return "not_measured"
    if any(_row_failed(r) for r in rows):
        return "fail"
    if all(_row_cleared(r) for r in rows):
        return "pass"
    return "incomplete"


def _failing_criteria(rows: Optional[list[dict]]) -> list[str]:
    """``standard:criterion`` for every row that failed, in table order."""
    return [f"{r.get('standard') or '?'}:{r.get('rule') or '?'}"
            for r in (rows or []) if _row_failed(r)]


# ── the runner ─────────────────────────────────────────────────────────────────

class EvalRunner:
    """Read → Act → Validate, with an injectable calculator and rules.

    calc and rules are callables so tests and the integration phase can swap
    the real LibreOffice path for fakes:
        calc(proposal, session, ctx, writer) -> CalcOutcome | metrics dict
        rules(outcome, proposal, session, ctx) -> verdicts list

    `rules` takes the CalcOutcome, not the bare metrics dict it used to take.
    The rule step's whole input is now what the calculation produced — the
    criteria tables the recalculated copy itself reported — and a signature that
    handed it only the KPI values is a signature that could not reach them, which
    is why the old implementation went back to the filesystem and read the
    unmodified workbook instead. Existing four-argument fakes are unaffected:
    the argument moved in type, not in position.
    """

    def __init__(
        self,
        *,
        calc: Optional[Callable] = None,
        rules: Optional[Callable] = None,
        writer: Optional[PatchWriter] = None,
        max_steps: int = 3,
        deadline_s: Optional[float] = None,
    ) -> None:
        self._calc = calc or _recalc_calc
        self._rules = rules or _bodye_rules
        self._writer = writer or RecalcWriter()
        self.max_steps = max(1, max_steps)
        self.deadline_s = deadline_s

    def run(
        self,
        proposal: Patch,
        session=None,
        *,
        ctx: Optional[dict] = None,
        observed: Optional[set[str]] = None,
    ) -> EvalReport:
        """Run one proposal through validate → calculate → validate rules."""
        started = time.monotonic()
        deadline = started + self.deadline_s if self.deadline_s else None

        # STEP 1 — validate the patch (never applies anything).
        try:
            from .patch_engine import validate_patch

            validate_patch(proposal, session, observed=observed)
        except PatchError as exc:
            report = EvalReport(ok=False, proposal=proposal, error=exc.feedback, steps=1)
            report.feedback = feedback_for_model(report)
            return report

        # STEP 2 — calculate (LibreOffice recalc / verified baseline).
        try:
            outcome = _as_calc_outcome(self._calc(proposal, session, ctx, self._writer))
            metrics = outcome.metrics
        except SimulationError as exc:
            report = EvalReport(ok=False, proposal=proposal, error=exc.feedback, steps=2,
                                code=exc.code, verification=exc.verification)
            report.feedback = feedback_for_model(report)
            return report
        except Exception as exc:  # noqa: BLE001 — never leak a traceback to the model
            report = EvalReport(
                ok=False, proposal=proposal,
                error=SimulationError("CALC_FAILED", f"{type(exc).__name__}: {_clip(exc)}").feedback,
                steps=2,
            )
            report.feedback = feedback_for_model(report)
            return report

        # STEP 3 — validate rules against the recalculated state. Which it now
        # is: the rules read `outcome`, so the criteria tables they judge are
        # the ones the recalculated COPY reported, not a second read of the
        # turn's own unmodified workbook (`_bodye_rules`).
        verdicts: list[dict] = []
        try:
            verdicts = list(self._rules(outcome, proposal, session, ctx) or [])
        except Exception as exc:  # noqa: BLE001
            # The TYPE, then the message — the same shape the CALC_FAILED branch
            # above uses. `_clip(exc)` alone printed `str(exc)`, and
            # `str(KeyError("criteria"))` is `"'criteria'"`: a bare quoted word
            # with no statement of what went wrong, handed to a model that then
            # has to guess whether the rules failed or the building did.
            verdicts = [{"rule": "rules", "verdict": "error",
                         "detail": _clip(f"{type(exc).__name__}: {exc}", 120)}]

        # `_row_cleared`, not `verdict not in ("pass", ...)`: three different
        # states used to collapse into "failure" — a row PHPP applies no
        # criterion to, a row it could not judge, and a criterion cleared by
        # PHPP's own alternative column. On the reference workbook's own Passive
        # House table the heating-LOAD row is the first of those, so the old
        # rule refused proposals on a workbook that passes.
        failed = [v for v in verdicts if not _row_cleared(v)]
        ok = not failed and bool(metrics)
        if ok:
            error = None
        elif failed:
            names = ", ".join(_failing_criteria(verdicts)) or \
                ", ".join(str(v.get("rule") or "?") for v in failed[:4])
            error = _clip(f"{_truncate_metrics(metrics)} — rule check "
                          f"{rule_verdict(verdicts)}: {names}", MAX_ERROR_CHARS)
        else:
            # `not ok` with NOTHING in `failed` is the empty-metrics case, and
            # this branch used to be `failed[0]` — an IndexError raised inside
            # the step whose whole contract is that the model sees one short
            # line and never a traceback. It escaped `run` entirely and reached
            # `toolkit.dispatch`'s generic handler as "propose_change failed:
            # list index out of range". Found by reverting the KPI-key fix and
            # watching this guard go red for the wrong reason.
            error = SimulationError(
                "NO_METRICS",
                "the calculation reported no KPI, so there is nothing to verify.",
            ).feedback
        report = EvalReport(
            ok=ok,
            proposal=proposal,
            metrics=metrics,
            verdicts=verdicts,
            evidence=list(outcome.evidence),
            error=error,
            steps=3,
        )
        report.feedback = feedback_for_model(report)
        return report

    def iterate(
        self,
        proposals: Iterable[Patch],
        session=None,
        *,
        ctx: Optional[dict] = None,
        observed: Optional[set[str]] = None,
    ) -> Iterable[EvalReport]:
        """Run proposals until one passes or the list ends — the agent-facing
        loop. brain.py owns the round budget; this yields one report per
        proposal and never decides when to stop."""
        for proposal in proposals:
            report = self.run(proposal, session, ctx=ctx, observed=observed)
            yield report
            if report.ok:
                return




# ── the propose_change tool adapter (F4) ──────────────────────────────────────

PROPOSE_CHANGE_SCHEMA: dict = {
    "type": "function",
    "function": {
        "name": "propose_change",
        "description": (
            "Propose ONE anchored design change and get it validated, calculated "
            "and rule-checked in a single call. The patch must name exactly one "
            "writable target; expect_old (optional) anchors the write to the "
            "target's CURRENT value, and the target must have been read this turn. "
            "The response reports the verified metrics and verdicts — or a refusal "
            "truncated to 200 chars. It is NOT the default route to a what-if "
            "number: evaluate_change is, and this tool runs it underneath. Reach "
            "for this one only when you have already READ the target cell this "
            "turn and want the write refused unless the cell still holds "
            "expect_old. More than one lever, or a cell you have not read, goes "
            "to evaluate_change."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": sorted(PatchAction.__args__),
                    "description": "UPDATE_NODE / SET_CELL / SET_LEVER / REPLACE_COMPONENT.",
                },
                "target": {
                    "type": "string",
                    "description": "Node id, coordinate (Sheet!A1), named range or lever name.",
                },
                "attr": {"type": "string",
                         "description": "Default 'value' (thickness, u_value, lambda, ...)."},
                "value": {"description": "The new value (number or component name)."},
                "expect_old": {"description": "Optional anchor: the value the target must currently hold."},
                "reason": {"type": "string", "description": "Why the change is proposed."},
            },
            "required": ["action", "target", "value"],
        },
    },
}


def _session_from_ctx(ctx: Optional[dict]):
    """The compiled BrainSession the turn is grounded on, or None."""
    if not ctx:
        return None
    path = ctx.get("file_path") or ctx.get("phpp_path")
    if not path or not Path(path).exists():
        return None
    from .. import phpp_brain

    return phpp_brain.get_session(str(path), ctx.get("file_id"))


def propose_change(args: dict, ctx: Optional[dict] = None) -> dict:
    """Tool adapter: build a Patch from args and run it through the EvalRunner.

    Returns the toolkit contract {"data": ..., "evidence": [...]} whenever a
    verified recalculation produced KPI values, and an evidence.error — message
    truncated to 200 chars, never a traceback — only when nothing was measured.

    A FAILING VERDICT IS AN ANSWER, NOT AN ERROR, and this used to be the other
    way round. Measured 2026-09-17 on the armed write path: one failing rule and
    the tool returned `data: None`, ZERO refs, and the KPI figures surviving
    only inside a ~200-char error string with nothing citable behind them. So the
    most useful outcome this tool can produce — "I recalculated your workbook
    exactly, here are the numbers, and it does not pass" — was the one it threw
    away, on a platform whose whole purpose is grounded numbers.

    The shape is the one this repository already uses for an honest terminal
    state rather than a new one: `toolkit._no_changes_applied` is "a
    SUCCESS-shaped return" for a what-if that wrote nothing, and
    `search_design`'s `failed`/`running` states are a successful payload with a
    `state`, deliberately "not a tool failure". Here the payload carries
    `ok: false` beside `rule_verdict`, the metrics, the verdicts and every ref
    the recalculation published.
    """
    try:
        action = str(args.get("action") or "").strip()
        if action not in PatchAction.__args__:
            raise PatchError(
                "VALUE_INVALID",
                f"action must be one of {sorted(PatchAction.__args__)}.",
            )
        target = str(args.get("target") or "").strip()
        if not target:
            raise PatchError("UNKNOWN_TARGET", "target must name a cell, named range or lever.")
        value = args.get("value")
        if value is None or value == "":
            raise PatchError("VALUE_INVALID", "value is required.")
        observed = (ctx or {}).get("_observed") if ctx else None
        patch = Patch(
            action=action,
            target=target,
            attr=str(args.get("attr") or "value"),
            value=value,
            expect_old=args.get("expect_old"),
            reason=str(args.get("reason") or ""),
            file_path=args.get("file_path"),
        )
        # A bare UPDATE_NODE target that is not a coordinate is a lever name in
        # this platform (e.g. wall_u) — route it through the verified lever
        # writer so the patch shape from the design spec keeps working.
        if action == "UPDATE_NODE" and "!" not in target:
            patch = Patch(
                action="SET_LEVER", target=target, attr="value", value=value,
                expect_old=args.get("expect_old"), reason=patch.reason,
                file_path=patch.file_path,
            )
        session = _session_from_ctx(ctx)
        # The doctrine is read-before-write: with no observation at all the
        # gate refuses (FS_NOT_OBSERVED analog), naming the target and remedy.
        report = EvalRunner().run(patch, session, ctx=ctx, observed=observed or set())
    except PatchError as exc:
        return evidence.error(exc.feedback, guidance=exc.remedy or None)
    except SimulationError as exc:
        return evidence.error(exc.feedback)
    if not report.measured:
        # Nothing was measured: a refused patch, a write that did not verify, or
        # a recalculation that reported no KPI. There is no number to carry, so
        # the refusal is the whole answer.
        #
        # ITS CODE GOES WITH IT, when the calculation step had one in the shared
        # vocabulary. This returned the line alone, so `failure_code()` read None
        # and a RECALC_UNVERIFIED from `evaluate_change` reached the turn as an
        # unclassified refusal. Codes outside `evidence.ERROR_CODES`
        # (NOT_VERIFIED, NO_SESSION, CALC_FAILED, NO_METRICS) stay uncoded: they
        # name steps of this runner, not failures anything downstream groups by.
        refusal = evidence.error(
            report.error or "REJECTED",
            code=report.code if report.code in evidence.ERROR_CODES else None)
        if report.verification:
            refusal["verification"] = dict(report.verification)
        return refusal
    from .. import toolkit

    data = {
        # THE DISCLAIMER FIRST, for the reason `_render_evaluate_change` records:
        # the budget composer trims from the tail. This tool recalculates the
        # user's own workbook and now reports criteria verdicts off the
        # recalculated copy, which is exactly the payload CLAUDE.md's
        # "never present an estimate as certified" rule is about.
        "disclaimer": toolkit.DISCLAIMER,
        "ok": report.ok,
        # The rule check's own headline, separate from `ok` because `ok` folds in
        # every step. `fail` here means "measured, exact, and does not pass";
        # `not_measured` means no criteria table came back at all. Those are
        # different sentences and an answer must not flatten them.
        "rule_verdict": rule_verdict(report.verdicts),
        "feedback": report.feedback,
        "patch": patch.to_dict(),
        "metrics": report.metrics,
        "verdicts": report.verdicts,
        # The legend for `limit_source`, forwarded from the one place that
        # writes it. Without it the payload hands the model the vocabulary and
        # not what it means — and it is the sentence that stops a workbook cell
        # being cited as the ORIGIN of a BODYE criterion.
        "limits_source": toolkit.LIMITS_SOURCE,
        "steps": report.steps,
    }
    # O3 — a `computed` ref must name inputs somebody can OPEN.
    #
    # These refs used to pass `inputs=[patch.target]`, and `patch.target` is a
    # coordinate ("Verification!I36") or a lever name ("wall_u") — never a
    # ref id. Measured against the documented checker, every metric this tool
    # published came back as `missing: ['<target>']`: a derived number naming an
    # input nobody can resolve, which reads as traceable and is not.
    #
    # `query_passivhaus_metric` was fixed by minting NO ref, because it has no
    # provenance — it computes over numbers the caller typed. This tool is the
    # other case: it writes a lever into a copy of the user's own workbook and
    # LibreOffice recalculates it, so there IS a real fact to point at.
    #
    # W6.3 CARRIES THAT FURTHER, and it is the repair that earlier one could not
    # make. The real fact was not merely unpublished, it was UNREACHABLE:
    # `RecalcWriter.apply` read `toolkit.evaluate_change`'s return as a flat
    # dict, so the exact_recalc cell refs that call publishes — the lever as
    # written in, each KPI as read back, with the workbook's own coordinate,
    # value and unit — were dropped at the writer boundary and this layer had
    # nothing but a metric name to point at. Now they arrive, and they are
    # published verbatim. Two consequences, both deliberate:
    #
    #   * the metrics are quoted by exact_recalc CELL refs with coordinates,
    #     not by `computed` refs standing in for them, which is the accurate
    #     sentence about a number LibreOffice read out of `Verification!I36`;
    #   * the ids are byte-identical to the ones `evaluate_change` publishes for
    #     the same change, because they are the same refs — so the two tools'
    #     evidence for one measurement is one fact and dedupes in the ledger.
    #
    # ONE `computed` ref remains and it is not a duplicate of them: the causal
    # attribution — "this KPI set is what recalculating after THIS write
    # produced" — which is this tool's own claim and no cell states it. It is
    # one ref rather than one per metric on purpose: `brain._tool_message`
    # shows at most `PLATFORM_BRAIN_TOOL_MAX_REFS` (40) ids, a real workbook already
    # spends most of that on KPI, element-U and verdict refs, and a second id
    # per number carrying the same value with weaker provenance would evict
    # real ones to say nothing new.
    recalc_refs = list(report.evidence)
    is_coordinate = "!" in patch.target
    write_coordinate = (patch.target if is_coordinate
                        else f"lever:{patch.target.strip()}")
    # `lever:<name>` is the spelling `toolkit.evaluate_change` already publishes
    # for a lever write — a lever is not a coordinate and must not be dressed as
    # one. A target carrying a sheet is the literal coordinate the patch engine
    # resolved to exactly one writable cell.
    published_write = next(
        (r for r in recalc_refs
         if r.get("kind") == "cell" and r.get("coordinate") == write_coordinate),
        None)
    minted: list = []
    if published_write is not None:
        # The id of the ref the recalculation itself published. `computed_ref`
        # takes an id string or an object, and an id already on this result is
        # the strongest of the two: nothing here can mint a write ref that
        # disagrees with the one the write actually produced.
        write_ref = published_write["ref_id"]
    else:
        # A calculation that measured something and published no refs — an
        # injected `calc` under `EvalRunner(calc=...)`. Naming the write is
        # still true and is all there is to name. `exact=True` for the same
        # reason `evaluate_change` marks its lever refs so: this line is only
        # reached when the recalculation verified.
        write_ref = cell_ref(
            write_coordinate,
            label=(f"{patch.target} set to {patch.value}"
                   + (f" ({patch.attr})" if patch.attr and patch.attr != "value" else "")),
            value=patch.value,
            sheet=patch.target.split("!")[0] if is_coordinate else None,
            exact=True,
        )
        minted = [write_ref]
    out = evidence.result(data, [
        *minted,
        computed_ref(
            "verified_recalc",
            label="the KPIs this workbook produced when recalculated after this patch",
            inputs=[write_ref], value=report.metrics),
    ])
    # The recalculation's own refs lead, because they are the measurement and
    # the attribution above only points at it. Forwarded as dicts: they arrive
    # already `to_dict()`-shaped from the tool that minted them, and rebuilding
    # EvidenceRef objects here only to serialise them again would be a second,
    # drifting copy of that mapping.
    out["evidence"] = [*recalc_refs, *out["evidence"]]
    return out

__all__ = ["CalcOutcome", "EvalReport", "EvalRunner", "SimulationError",
           "feedback_for_model", "rule_verdict", "RULES_STANDARD",
           "MAX_ERROR_CHARS", "propose_change", "PROPOSE_CHANGE_SCHEMA"]
