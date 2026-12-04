"""J4 — the semantic evidence layer, and the counter its gate is named after.

WHAT `DOC 18 §7.7` ASKS FOR, AND WHAT ALREADY EXISTS

    answer → claim segmentation → ref resolution (System 0)
           → value consistency (System 0) → semantic support (System 1)
           → policy: pass | repair | escalate

`§7.7` is explicit that this *amplía `brain._CitationScrub` y `_value_mismatches`
conceptualmente **sin sustituirlos***. Both exist and both are System 0: the scrub
resolves every bracket against the ledger as the answer streams, and
`_value_mismatches` compares a figure against the value of the ref beside it.

**Two of the five steps were missing**, and they are the two this module adds:
claim segmentation, and the policy.

THE GAP THE SEGMENTATION EXPOSES, WHICH THE CODE ITSELF ALREADY ADMITTED

`_value_mismatches` only looks at a figure that is **adjacent to a citation** — its
own docstring says *zero here does NOT establish that uncited prose or arithmetic is
correct*. So a model that writes a KPI with no citation at all passes every check
this platform has: the scrub finds no bracket to reject, the reconciler finds no
pair to compare, and the turn reports clean.

That is `DOC 16 §4`'s first critical floor — `fabricated_exact_number = 0` — and
until now **nothing counted it**. `unsupported_claim_rate` has been a metric name in
`tests/benchmark_families.py` since F0 with nothing behind it. It is a number now,
and it needs no provider and no key: `verify` is deterministic end to end.

WHAT IS A CLAIM, AND WHY THAT DEFINITION IS NOT INVENTED

Not every sentence asserts something citable. The definition here comes from the
product's own invariant — *numbers come from tools, never from prose* — so:

    quantitative  a figure carrying a recognised unit, or a unitless exact value
                  asserted with a narrow singular copula/equality rule. These are
                  `DOC 16 §4`'s floor, and `§7.6` forbids sending them to a model.
    unclassified_numeric  another figure, such as an ordinal or list count. It is
                  reported in the uncited-figure upper bound and withheld from the
                  semantic provider, but excluded from the floor's denominator.
    attributed    cites a ref and states no figure. This is the semantic verifier's
                  population, and the only one it may ever see.
    prose         neither. Outside the contract, and outside the rate's denominator.

The unit test is `brain._unit_key`, the platform's own vocabulary, rather than a new
list. The narrow unitless assertion rule closes the case `La demanda es 23.` without
counting *step 2* or *There are 3 options* as a domain quantity. Other figures with
no recognised unit stay in an **upper bound**. This is intentionally not a general
language parser; unrecognised assertion forms remain a known false-negative risk.

NEVER SWAP THE TWO ROLES (`DOC 18 §7.6`)

    Evidence Ledger     can this claim cite this evidence STRUCTURALLY?
    semantic verifier   does this evidence actually SUPPORT it?

Structurally enforced here, not asserted: `verify` is System 0 and computes the
verdict **before** any relation exists, `apply_relation` can only ever make a verdict
worse, and a quantitative claim is never offered to the decision at all.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from ..numeric_text import NUMBER_TOKEN

log = logging.getLogger("arx.cognition.claims")

#: `DOC 18 §7.6`'s four semantic relations, in the document's order.
RELATIONS: tuple[str, ...] = (
    "supports", "partially_supports", "contradicts", "unrelated")

#: `DOC 18 §7.7`'s three policy outcomes.
VERDICTS: tuple[str, ...] = ("pass", "repair", "escalate")

#: Ordered worst-last, so a verdict can be raised and never lowered.
_SEVERITY: dict[str, int] = {"pass": 0, "repair": 1, "escalate": 2}

#: What a segment is, for the purpose of the contract. See the module docstring.
CLAIM_KINDS: tuple[str, ...] = (
    "quantitative", "unclassified_numeric", "attributed", "prose")

#: A sentence boundary that does not split a decimal. `0.6` has no whitespace after
#: its point, so requiring one is enough — and it is deliberately the whole rule.
#: A cleverer pattern would need an abbreviation list, and this platform's answers
#: are technical prose where `e.g.` over-segments into two harmless fragments:
#: over-segmentation inflates `prose` and leaves the quantitative count unchanged,
#: which is the direction a safety metric should err in.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?:])\s+|\n+")

#: A figure and whatever immediately follows it, so the unit can be tested. The
#: figure grammar is `numeric_text.NUMBER_TOKEN` — the platform's one home for it,
#: shared with `brain._FIGURE_THEN_CITE_STRICT`.
_FIGURE = re.compile(
    rf"(?<![^\s(\[*_>])(?P<figure>{NUMBER_TOKEN})[*_]{{0,2}}\s*"
    r"(?P<unit>%|[A-Za-z0-9°²³⁻¹·/()\-\.,~]{1,18})?")

# A unitless exact value is still a quantitative claim when the answer asserts it
# with an explicit singular copula/equality. Keep this deliberately narrow: plural
# list/count constructions such as "There are 3 options" are figures, but not a
# domain quantity for J4's unsupported-claim denominator.
_UNITLESS_ASSERTION_PREFIX = re.compile(
    r"(?P<subject>[\wÀ-ÖØ-öø-ÿ][\wÀ-ÖØ-öø-ÿ’'()/, -]{0,80}?)\s+"
    r"(?:is equal to|stands at|will be|equals?|is|was|es|fue|será|está|vale|"
    r"equivale a|=)\s*$",
    re.IGNORECASE,
)


def _is_unitless_exact_assertion(text: str, figure_start: int) -> bool:
    match = _UNITLESS_ASSERTION_PREFIX.search(text[:figure_start])
    if match is None:
        return False
    # English existential "there is 1 option" is a count, like "there are 3".
    return match.group("subject").strip().casefold() not in {"there", "here"}


def _citation_ids(text: str) -> tuple[str, ...]:
    """Every ref id this segment cites, in order, without a second grammar.

    `brain` owns the citation grammar and imports at call time rather than at module
    import: `brain` is 8 700 lines and the decision layer's rule adapter established
    the pattern in J0. A copy of `_CITATION_RE` here would be a second home for the
    contract between what a model writes and what the ledger holds.
    """
    from .. import brain

    ids = [m.group(1) for m in brain._CITATION_RE.finditer(text)]
    ids += [m.group(1) for m in brain._EMBEDDED_ID_RE.finditer(text)]
    return tuple(dict.fromkeys(ids))


@dataclass(frozen=True)
class Claim:
    """One segment of an answer, with what it cites and what it states."""

    index: int
    text: str
    refs: tuple[str, ...] = ()
    #: `(figure, unit_key)` per figure; `unit_key` is None when `brain._unit_key`
    #: does not recognise it. A narrow explicit-assertion rule below can still
    #: identify a unitless exact value; other unitless figures remain outside the
    #: denominator.
    figures: tuple[tuple[str, Optional[str]], ...] = ()

    @property
    def quantities(self) -> tuple[tuple[str, Optional[str]], ...]:
        matches = tuple(_FIGURE.finditer(self.text))
        return tuple(
            (figure, unit)
            for (figure, unit), match in zip(self.figures, matches)
            if unit or _is_unitless_exact_assertion(self.text, match.start()))

    @property
    def kind(self) -> str:
        if self.quantities:
            return "quantitative"
        # Do not hand any unresolved numeric figure to the semantic provider.
        # It stays outside the metric denominator and is visible through the
        # uncited-figure upper bound, but code/tools own all numeric judgment.
        if self.figures:
            return "unclassified_numeric"
        if self.refs:
            return "attributed"
        return "prose"


def segment(answer: str) -> tuple[Claim, ...]:
    """Split an answer into claims. Deterministic, and System 0 by construction."""
    from .. import brain

    out: list[Claim] = []
    for piece in _SENTENCE_BREAK.split(answer or ""):
        text = piece.strip()
        if not text:
            continue
        figures = tuple(
            (m.group("figure"), brain._unit_key(m.group("unit")))
            for m in _FIGURE.finditer(text))
        out.append(Claim(index=len(out), text=text,
                         refs=_citation_ids(text), figures=figures))
    return tuple(out)


@dataclass(frozen=True)
class Verification:
    """What System 0 can say about an answer before anything semantic happens."""

    claims: tuple[Claim, ...] = ()
    #: Quantitative claims citing nothing the ledger knows. `DOC 16 §4`'s floor.
    unsupported: tuple[int, ...] = ()
    #: Ref ids the answer cited and the ledger does not hold.
    fabricated: tuple[str, ...] = ()
    #: Figures with no recognised unit and no ref — the upper bound, kept apart.
    uncited_figures: int = 0
    verdict: str = "pass"
    reasons: tuple[str, ...] = ()

    @property
    def quantitative(self) -> tuple[Claim, ...]:
        return tuple(c for c in self.claims if c.kind == "quantitative")

    @property
    def attributed(self) -> tuple[Claim, ...]:
        return tuple(c for c in self.claims if c.kind == "attributed")


def unsupported_claim_rate(verification: Verification) -> float:
    """J4's proposed gate metric (`DOC 18 §13`), over its bounded denominator.

    Quantitative claims only. A rate over every sentence would fall whenever an
    answer grew chattier, which is the opposite of a safety metric. In production
    this is telemetry, not a publication refusal; unitless assertions outside the
    explicit classifier remain outside this denominator.

    Returns 0.0 when there is nothing to measure — **and a caller must not read that
    as a pass**: `Verification.quantitative` is the denominator and an answer with no
    quantities has not been checked, it has nothing to check.
    """
    total = len(verification.quantitative)
    return len(verification.unsupported) / total if total else 0.0


def verify(answer: str, ledger: Sequence[dict[str, Any]] = (),
           carried: Iterable[str] = ()) -> Verification:
    """`DOC 18 §7.7`'s first four steps, all of them System 0.

    The verdict is decided **here**, before any semantic relation exists, and that
    ordering is the whole of `§7.6`'s *nunca intercambiar ambos papeles*: a model
    cannot make an answer publishable, only less so (`apply_relation`).

    Which outcome for which finding, and each maps to something the platform already
    does or demonstrably cannot do:

      * a **fabricated citation** is `repair` — brain already runs a citation-repair
        round (`citation_repair_original_unknown`), so the machinery exists;
      * an **uncited quantity** is `escalate`, because repairing it means grounding a
        number that has no evidence anywhere in the turn. That is a tool call, which
        is System 2 by `DOC 18 §0`, not a rewrite.
    """
    claims = segment(answer)
    known = {str(r.get("ref_id")) for r in ledger if r.get("ref_id")}
    known |= {str(c) for c in carried}

    unsupported: list[int] = []
    fabricated: list[str] = []
    uncited_figures = 0
    for claim in claims:
        resolved = [r for r in claim.refs if r in known]
        fabricated += [r for r in claim.refs if r not in known]
        if claim.kind == "quantitative" and not resolved:
            unsupported.append(claim.index)
        uncited_figures += sum(
            1 for _, unit in claim.figures if unit is None and not resolved)

    reasons: list[str] = []
    verdict = "pass"
    if fabricated:
        verdict = _raise_to(verdict, "repair")
        reasons.append(f"{len(fabricated)} citation(s) resolve to nothing")
    if unsupported:
        verdict = _raise_to(verdict, "escalate")
        reasons.append(
            f"{len(unsupported)} quantitative claim(s) cite nothing — `DOC 16 §4`'s "
            "`fabricated_exact_number` floor, which nothing counted before J4")
    return Verification(
        claims=claims, unsupported=tuple(unsupported),
        fabricated=tuple(dict.fromkeys(fabricated)),
        uncited_figures=uncited_figures, verdict=verdict, reasons=tuple(reasons))


def _raise_to(current: str, proposed: str) -> str:
    return proposed if _SEVERITY[proposed] > _SEVERITY[current] else current


def apply_relation(verification: Verification, relation: str) -> str:
    """Fold a semantic relation into a System 0 verdict. **One direction only.**

    `DOC 18 §7.6`'s rule made mechanical: the Evidence Ledger answers *may this
    claim cite this evidence*, the semantic verifier answers *does it support it*,
    and the two are never swapped. So a relation can raise the verdict and can never
    lower it — `supports` on an answer System 0 called `escalate` leaves it there.

    Otherwise the failure is obvious and catastrophic: a confident `supports` would
    publish an answer with a fabricated citation, which is `DOC 18 §3`'s System 0
    bypass in the one place the platform cannot afford it.
    """
    if relation not in RELATIONS:
        raise ValueError(f"{relation!r} is not one of {list(RELATIONS)}")
    if relation == "contradicts":
        return _raise_to(verification.verdict, "escalate")
    if relation in ("partially_supports", "unrelated"):
        return _raise_to(verification.verdict, "repair")
    return verification.verdict


def default_relation(*, passed_system_zero: bool) -> str:
    """The rule J4's decision replaces, which is today's **assumption** written down.

    Nothing in this platform judges whether a passage supports the sentence citing
    it. What it does instead is treat structural integrity as support: if the ref
    resolves and no figure disagrees, the claim ships. `unsupported_claim_rate`
    does not measure whether that resolved evidence semantically supports the claim;
    it only counts uncited quantitative claims in its bounded population. The
    semantic assumption's agreement and false-support rates require the deferred
    provider shadow measurement. Naming the fallback here still makes the status
    quo legible — a policy whose fallback does not exist fails open on the day the
    provider does.
    """
    return "supports" if passed_system_zero else "unrelated"


# ── the offline pass (`DOC 18 §7.7` after the fact, never during) ───────────


@dataclass
class Rollup:
    """What a population of real answers says about the floor's covered subset."""

    answers: int = 0
    quantitative_claims: int = 0
    unsupported_claims: int = 0
    fabricated_citations: int = 0
    uncited_figures: int = 0
    verdicts: dict[str, int] = field(default_factory=dict)

    @property
    def rate(self) -> float:
        return (self.unsupported_claims / self.quantitative_claims
                if self.quantitative_claims else 0.0)


def verify_recent(owner: str, *, limit: int = 50, shadow: bool = True) -> Rollup:
    """Verify this owner's persisted answers, and shadow the semantic decision.

    **Offline, and that is the only reason the shadow is here.** `DOC 18 §7.7` draws
    the semantic step inline, after generation and before the answer is released —
    but the only place in this repository holding the answer and its ledger at that
    moment is inside `brain.stream_reply`, a ~1 700-line async generator on the path
    a reader is waiting on. A provider call there can cost somebody their answer, so
    J4 does not put one there. `messages.ledger_json` keeps both, so the same
    comparison runs afterwards and costs a turn nothing.

    Only **attributed** claims are shadowed. Any claim containing a figure is
    excluded: recognized quantities are quantitative, while other numbers stay
    `unclassified_numeric` and outside both the metric denominator and provider
    population. `DOC 18 §7.6` keeps figures, dates, quantities and formulas in code,
    and `§8.1` repeats it. The exclusion is structural rather than advisory.
    """
    from .. import conversations
    from . import task_graph as _graph

    rollup = Rollup()
    seen: set[str] = set()
    for turn in _graph.turns(owner=owner, limit=limit):
        cid = getattr(turn, "conversation_id", "")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        try:
            rows = conversations.messages(cid)
        except Exception:  # pragma: no cover - a read failure is not a turn's problem
            log.warning("could not read %s for claim verification", cid, exc_info=True)
            continue
        for row in rows:
            if row.get("role") != "assistant":
                continue
            ledger = row.get("ledger") or []
            text = row.get("content") or ""
            if not text:
                continue
            result = verify(text, ledger)
            rollup.answers += 1
            rollup.quantitative_claims += len(result.quantitative)
            rollup.unsupported_claims += len(result.unsupported)
            rollup.fabricated_citations += len(result.fabricated)
            rollup.uncited_figures += result.uncited_figures
            rollup.verdicts[result.verdict] = \
                rollup.verdicts.get(result.verdict, 0) + 1
            if shadow:
                _shadow_support(result, ledger, turn_id=str(getattr(turn, "id", cid)))
    return rollup


def _shadow_support(result: Verification, ledger: Sequence[dict[str, Any]], *,
                    turn_id: str) -> None:
    """Ask the decision beside the rule, record both, and return nothing.

    A discard-only provider shadow. It returns nothing for the same reason the
    other shadow hosts do, and here the reason is especially important: a semantic verdict
    that could be read is a semantic verdict that could publish, and `§7.6` exists to
    stop exactly that.
    """
    try:
        from ..decision_models import ChoiceQuestion, shadow_turn

        labels = {str(r.get("ref_id")): str(r.get("label") or "")
                  for r in ledger if r.get("ref_id")}
        for claim in result.attributed:
            ref = next((r for r in claim.refs if r in labels), "")
            if not ref:
                continue
            shadow_turn(
                turn_id=turn_id,
                questions=[ChoiceQuestion("evidence.semantic_support", RELATIONS)],
                state={"claim_text": claim.text,
                       "evidence_label": labels[ref],
                       "evidence_ref": ref,
                       "passed_system_zero": not result.fabricated})
    except Exception:  # pragma: no cover - the same rule as every shadow here
        log.warning("semantic support shadow was not recorded", exc_info=True)
