"""The smallest change set that meets a standard, measured rather than guessed.

WHAT THIS IS
============

The one thing this platform could not do: *search* for a design. It could answer
"what does THIS change do" exactly and refuse to invent anything; it could not
answer "what should I change".

WHY IT IS A JOB AND NOT A TOOL CALL
-----------------------------------

MEASURED: one exact evaluation is 30-56 s. The agent turn's deadline is 600 s with
60 s reserved for writing the answer, and the loop is capped at 12 rounds. A
search that measured ten designs would consume the whole turn and produce no
answer.

So it runs on ``jobs_runner``'s workbook lane — which already serialises on the
workbook's content key, which is exactly the contention a search would otherwise
create — and its progress is a row a later turn can read. ``job_types.py``'s own
docstring said a second job type "adds a line"; this is that line.

THE RULE THAT PRESERVES WHAT THE PLATFORM IS
--------------------------------------------

**A surrogate number is never reported.** Tiers 0 and 1 below decide only what to
MEASURE; every number that reaches a human came out of LibreOffice recalculating
the customer's own formulas, behind ``verified_baseline``. That is the
"never present an estimate as certified" guardrail applied structurally instead of
with a disclaimer, and it is why this module can exist without weakening the
product.

THE THREE TIERS
---------------

**Tier 0 — the graph. Free, exact, already built.** ``collapsed_table_impact``
answers "does this lever reach this KPI" from the workbook's own formula graph
with no recalculation at all. A lever that cannot reach the binding criterion is
dropped before a second of LibreOffice is spent. Nobody else has this.

**Tier 1 — a per-file response surface. Cheap, honest, and NOT a PINN.**

Do not resurrect the general surrogate. MEASURED 2026-09-01: ``data/models/`` does
not exist in either working tree, ``*.pt`` is gitignored, and
``git log --diff-filter=A -- "data/models/*"`` is empty — the weights were never
tracked. And it would not help: it was trained against ``app/engine.py``, the
ISO 52016-1 Python engine, which is a *different system* from the customer's PHPP
workbook.

Instead each surviving lever is measured ONCE on THIS file, at a probe step, and
the result is a first-order slope: ``dKPI/dlever`` for this building. It is wrong
about interactions, and :func:`propose` says so in its own output rather than
leaving the reader to discover it.

**Tier 2 — the exact recalculation. Authoritative.** The proposal the model
produces is measured for real before it is reported, and if the measurement says
the target is not met the search adds the next lever and measures again.

WHAT IT DOES NOT SEARCH OVER, AND WHY EACH IS EXCLUDED
------------------------------------------------------

Of the 23 levers, 19 are writable. Four of those are not design changes and
:data:`EXCLUDED` names each with its reason. Two of them matter especially:

* ``certification_standard`` writes ``Verification!T11``. Changing the standard
  you are judged against is not meeting it, and a search that discovered this
  lever would "solve" every problem in one move by relabelling the building.
* ``new_build_or_retrofit`` is a certification-pathway claim that already requires
  ``confirm_relabel: true`` precisely because it is not a design change.

And of the fifteen that remain, the envelope offers THREE ways to change one
thing — ``<role>_u``, ``<role>_insulation_lambda`` and
``<role>_insulation_thickness_mm``. The search uses THICKNESS, and that is a
judgement worth recording: a target U-value is solved by changing thickness
anyway, and this repository has a measured case where solving for U produced
175 -> 600 mm of the same mineral wool. Millimetres are what a builder prices and
what "the smallest change" means to them.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .settings import settings as _settings

log = logging.getLogger(__name__)

__all__ = [
    "SearchError", "EXCLUDED", "SEARCH_LEVERS", "PROBE_DELTAS",
    "PROBE_FLOOR", "PROBE_STEPS", "Baseline",
    "Candidate", "SearchResult", "search",
]


class SearchError(RuntimeError):
    """The search could not run. No design is proposed."""


#: Writable levers this search will not touch, each with the reason a reader
#: needs. Kept as prose rather than a bare tuple: the first two are the ones a
#: careless optimiser would reach for FIRST, because they make any target
#: reachable in one move without changing the building at all.
EXCLUDED: dict[str, str] = {
    "certification_standard":
        "writes Verification!T11 — the standard the workbook is judged against. "
        "Changing it is not meeting it, and an optimiser that found this lever "
        "would 'solve' every brief by relabelling the building.",
    "new_build_or_retrofit":
        "a certification-pathway claim, not a design change. It already requires "
        "confirm_relabel:true for exactly that reason, and a search must not be "
        "the thing that confirms it.",
    "climate_dataset":
        "moves the building to another weather station. A legitimate question — "
        "'what if we built this elsewhere' — and not a change to this design.",
    "summer_temp_increase_k":
        "a climate assumption, not something anyone builds.",
}

#: What the search may change, as a DELTA ON THE CURRENT VALUE — never as the
#: value itself.
#:
#: THE FIRST VERSION OF THIS TABLE WAS A SET OF ABSOLUTE VALUES AND IT WAS WRONG
#: IN THE WAY THIS PLATFORM EXISTS TO REFUSE. Every one of these levers takes an
#: absolute: `lever_spec` says "Set the pressure-test air change rate (n50)" and
#: "Set the wall insulation layer's thickness in mm — add insulation of the SAME
#: material (e.g. 175 -> 300 mm)". So the old table would have written
#:
#:     n50 = -0.1                        a NEGATIVE air change rate
#:     wall_insulation_thickness_mm = 50  REMOVING 125 mm from a 175 mm wall
#:     window_area_scale = -0.05          negative glazing dimensions
#:
#: and then reported the exact recalculation of whatever came back. A true number
#: on a false cause — the same family as the `wall_u: 0.022` defect CLAUDE.md
#: records, where the engine solved 175 -> 600 mm while three answers said the
#: change was a material swap.
#:
#: So the search READS each lever's current value from the workbook's own write
#: catalogue and probes `current + delta`. A lever whose current value cannot be
#: read is PRUNED with that reason — never probed from a guess.
#:
#: The delta is the measurement's resolution, not a proposal: big enough that the
#: KPI moves further than the recalculation's own noise (the verification gate's
#: tolerance is 0.5% relative), small enough to stay inside a first-order model.
PROBE_DELTAS: dict[str, float] = {
    "wall_insulation_thickness_mm": 50.0,    # add 50 mm of the same material
    "roof_insulation_thickness_mm": 50.0,
    "floor_insulation_thickness_mm": 50.0,
    "n50": -0.1,                             # tighten by 0.1 h-1
    "overhang_depth_m": 0.3,                 # 300 mm more overhang
    "window_area_scale": -0.05,              # 5% less glazing
}

#: The value below which a probe is physically meaningless, per lever. A delta
#: that would cross it is CLAMPED to it and the clamp is recorded — a search that
#: silently probed an impossible building would measure a number nobody can build.
PROBE_FLOOR: dict[str, float] = {
    "wall_insulation_thickness_mm": 1.0,
    "roof_insulation_thickness_mm": 1.0,
    "floor_insulation_thickness_mm": 1.0,
    "n50": 0.05,           # PHPP's own certified floor is 0.6; 0.05 is the physics
    "overhang_depth_m": 0.0,
    "window_area_scale": 0.1,
}

#: `window_area_scale` is a SCALE, so its "current" is 1.0 by definition rather
#: than something to read off a cell — the workbook's dimensions ARE the baseline.
PROBE_IMPLICIT_CURRENT: dict[str, float] = {"window_area_scale": 1.0}

#: The wall clock a single search may spend, in seconds — CHECKED BETWEEN CALLS,
#: which is the honest description and not the one this comment first carried.
#:
#: What it does: a call count bounds how many recalculations START, not how long
#: the search runs, so twelve calls at the measured 30-56 s each is ~11 minutes of
#: work with no upper bound on the total. This stops the search at the top of the
#: next loop once the clock is past, so the true ceiling is `max_seconds` PLUS the
#: batch already in flight.
#:
#: What it does NOT do, and what this comment claimed: cut a hung recalculation.
#: It cannot — `evaluate(...)` is a blocking call and nothing here interrupts it.
#: Nor is that needed: `phpp-graph/phpp/recalc.py:315` already bounds a single
#: LibreOffice recalc with `subprocess.run(..., timeout=600)`, so the unbounded
#: hang this text warned about does not exist. The real value is that a search
#: which keeps FINDING work cannot run for an hour on the workbook lane.
#:
#: The search STOPS rather than failing: everything already measured is exact and
#: is reported, with a note saying the clock is why there is no more.
MAX_SEARCH_SECONDS: float = _settings.SEARCH_MAX_SECONDS


@dataclass
class Baseline:
    """What a lever currently is on THIS workbook — or why it has no single value.

    `current_for` used to return a bare ``Optional[float]`` and the prune text was
    one fixed sentence: *"this workbook's current value could not be read"*. Two
    measurements showed that sentence was often simply untrue, and each in a way
    that mattered:

    * `overhang_depth_m` on the reference file was pruned with it, and the sentence
      was false in both halves: the catalogue reports the FIRST cell of a column
      range (`Shading!AF23`), which is empty, and so is every other cell of
      `AF23:AF174` — measured, 0 populated of 152. So the value WAS read, and the
      workbook simply does not express the lever.

      The first fix for this turned that blank into `0.0`, which was worse: a
      column lever writes the POPULATED rows, and with none populated the writer
      applies it to exactly one — measured, "Shading!AF23:AF174 (1 rows)" on a
      file with 23 windows. The search would have reported "+300 mm of overhang"
      for 300 mm on one window. The prune is correct; only the REASON was wrong,
      and a reason that names what is actually true is the whole point of this
      class.

    * An insulation lever on a building with two different wall assemblies has no
      single current value, and the writer writes ONE absolute into every row. A
      probe advertised as "+50 mm" would read the first assembly's 175, write 225
      to both, and THIN a 300 mm wall by 75 mm — then report the exact
      recalculation of it. That is the `wall_u: 0.022` shape one level down, and a
      bare `float` return had no way to say it.

    So a baseline is a value OR a reason, and the reason reaches the reader.
    """

    value: Optional[float] = None
    reason: str = ""

    @staticmethod
    def of(x: "float | int | Baseline | None") -> "Baseline":
        """Accept a plain number, so a test may still inject `lambda l: 175.0`.

        THE REASON HAS TO BE TRUE OF THE INPUT. The first version tested
        `isinstance(x, (int, float))`, so `numpy.float32(175.0)`, `Decimal("175")`
        and the string `"175"` all came back as "no current value was returned for
        it" — a value WAS returned, and the prune text then told the reader
        something false about their workbook. And `float("nan")` sailed through as
        a VALUE: the clamp is `want < floor`, which is `False` for NaN, and
        `want == cur` is `False` too, so a NaN baseline reached
        `evaluate_designs` as `{"wall_insulation_thickness_mm": nan}`.

        So: anything that can become a float does, and a non-finite result is
        refused by name rather than by silence.
        """
        if isinstance(x, Baseline):
            return x
        if x is None:
            return Baseline(None, "no current value was returned for it")
        # `bool` first: `True` is an `int` in Python and a thickness of `True` is
        # not 1 mm.
        if isinstance(x, bool):
            return Baseline(None, "its current value came back as a true/false "
                                  "flag, which is not a quantity")
        try:
            v = float(x)
        except (TypeError, ValueError):
            return Baseline(None, f"its current value is {type(x).__name__}, not a "
                                  "number this search can step from")
        if v != v or v in (float("inf"), float("-inf")):
            return Baseline(None, "its current value is not a finite number, so "
                                  "there is nothing to step from")
        return Baseline(v)

#: Kept as a name because the tool schema and two tests refer to the vocabulary,
#: but it is now DERIVED so the two cannot drift.
PROBE_STEPS = PROBE_DELTAS

#: The component levers, which are not continuous and are probed differently: the
#: search asks the workbook for its own certified options and measures the BEST
#: one by the attribute that matters, rather than stepping a number.
COMPONENT_LEVERS: tuple[str, ...] = (
    "glazing_component", "window_frame_component", "ventilation_unit_component",
)

SEARCH_LEVERS: tuple[str, ...] = tuple(PROBE_DELTAS) + COMPONENT_LEVERS


@dataclass
class Candidate:
    """One lever, measured once, with what that measurement bought."""
    lever: str
    value: Any
    #: KPI -> the exact after-value this probe produced.
    outputs: dict[str, float] = field(default_factory=dict)
    #: KPI -> after minus baseline, from the SAME recalculation.
    deltas: dict[str, float] = field(default_factory=dict)
    #: What the write actually did, cell by cell.
    write_details: dict[str, str] = field(default_factory=dict)
    applied: list[str] = field(default_factory=list)
    not_writable: list[dict] = field(default_factory=list)
    #: `recalc.status` — "exact", "unverified", "failed". The platform refuses to
    #: report a KPI it could not verify, and a SEARCH must refuse to build on one.
    recalc_status: str = ""
    #: `recalc.partial_write` — a component write that had to leave a slot alone.
    #: The `Variants!G614` class: the measurement is real and it is the
    #: measurement of the written slots, which is not the design that was asked for.
    partial_write: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class SearchResult:
    kpi: str
    #: WHICH STANDARD THE LIMIT CAME FROM — a LABEL, and deliberately not a
    #: verdict. A review found this threaded through three layers and consulted by
    #: nothing, which is a fair reading of the code and the wrong conclusion to
    #: leave unanswered: the honest fix is to say what it does rather than to make
    #: it do more.
    #:
    #: It does NOT compute compliance. `evaluate_designs` returns KPIs, not
    #: verdicts; the per-standard verdicts live one layer up in
    #: `toolkit.evaluate_change` / `check_compliance`, which read the workbook's
    #: OWN criteria tables. A search that recomputed them would be a second
    #: implementation of the one thing this platform must never get wrong.
    #:
    #: What it earns: the answer can say "under 15 kWh/(m2a), the Passive House
    #: limit" instead of a bare number, and a finished job can be matched back to
    #: the question that started it. `check_compliance` is what names the limit;
    #: this carries the name alongside it.
    standard: str
    baseline: dict[str, float] = field(default_factory=dict)
    limit: Optional[float] = None
    probes: list[Candidate] = field(default_factory=list)
    #: The change sets measured EXACTLY, in the order they were tried.
    attempts: list[dict] = field(default_factory=list)
    #: The first attempt whose exact recalculation met the target, if any.
    winner: Optional[dict] = None
    pruned: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0

    def as_dict(self) -> dict:
        """The finished search. ORDER IS LOAD-BEARING — see `method` below.

        `method` used to sit LAST, and `jobs_runner` echoes a job's output to the
        model through a character budget. Measured on a stub whose rows carry only
        the six fields the search reads — a FLOOR, not a typical case — the output
        was 7,036 characters against a 4,000 budget, so 3,036 went over the side:
        `pruned` (the per-lever honesty), `notes` (the clamp records) and `method`
        itself, the sentence this payload places in the DATA precisely so the
        verification claim is made where the model reads rather than in a docstring
        nothing reads. The one field whose whole purpose is to be seen was the one
        guaranteed to be cut.

        So the honest fields come first and the bulky evidence arrays last. The
        echo also no longer cuts mid-object — see `jobs_runner._fit_output` — but
        an order that survives truncation is the cheaper half of that guarantee.
        """
        return {
            # SAID IN THE PAYLOAD, not only in a docstring: every number below came
            # out of LibreOffice recalculating the customer's own formulas. The
            # first-order model chose what to measure and nothing else. FIRST, so
            # no budget can drop it.
            "method": (
                "Each lever was measured once on this workbook; the first-order "
                "model those measurements give was used only to choose what to "
                "try next. Every number reported here is an exact recalculation "
                "of your own file, verified against its own cached values."
            ),
            "kpi": self.kpi,
            "standard": self.standard,
            "baseline": dict(self.baseline),
            "limit": self.limit,
            "met": self.winner is not None,
            "winner": self.winner,
            # The honest, small fields BEFORE the bulky evidence arrays: what the
            # search refused to measure and why, and what it had to clamp. A
            # reader who sees only the head of this object still sees those.
            "pruned": dict(self.pruned),
            "notes": list(self.notes),
            "attempts": list(self.attempts),
            "probes": [
                # `recalc_status` and `partial_write` ARE REPORTED, and that is the
                # whole reason the fields exist. They were assigned at the probe
                # site and read by nothing: a probe measured through a component
                # slot the writer had to leave alone appeared here with
                # `error: ""` and no flag of any kind, ranked as a clean
                # measurement, and drove the first-order model that chooses what
                # to try next. The field's own comment says that measurement "is
                # not the design that was asked for" — and then said it nowhere a
                # reader could see.
                {"lever": c.lever, "value": c.value, "deltas": c.deltas,
                 "applied": c.applied, "error": c.error,
                 "recalc_status": c.recalc_status,
                 "partial_write": c.partial_write}
                for c in self.probes
            ],
            "elapsed_s": round(self.elapsed_s, 1),
        }


# ── tier 0: the graph, free ───────────────────────────────────────────────────

def _reaches(session: Any, lever: str, kpi_coord: str) -> Optional[bool]:
    """Does this lever's cell reach the KPI? ``None`` when the graph cannot say.

    ``None`` is a real answer and is treated as "keep it": the compiled graph
    carries no cell-to-collapsed-range membership edges (CLAUDE.md's broadest
    known live bug), so a False here is not proof of no influence. Pruning on an
    uncertain negative would drop a lever that works.
    """
    try:
        from . import phpp_graph_eval as pge
        fn = getattr(pge, "collapsed_table_impact", None)
        if fn is None:
            return None
        return bool(fn(session, lever, kpi_coord))
    except Exception:  # noqa: BLE001 — tier 0 is an optimisation, never a gate
        return None


# ── the search ────────────────────────────────────────────────────────────────

def search(
    *,
    source_path: str | Path,
    kpi: str,
    limit: float,
    evaluate: Callable[[list[dict]], list[dict]],
    baseline: Optional[dict[str, float]] = None,
    standard: str = "file",
    levers: Optional[tuple[str, ...]] = None,
    max_levers: int = 3,
    max_exact_calls: int = 12,
    max_seconds: float = MAX_SEARCH_SECONDS,
    on_progress: Optional[Callable[[str], None]] = None,
    options_for: Optional[Callable[[str], list[Any]]] = None,
    current_for: Optional[Callable[[str], "float | Baseline | None"]] = None,
) -> SearchResult:
    """Find the smallest change set that brings ``kpi`` to ``limit`` or below.

    ``evaluate`` is injected rather than imported: it is
    ``phpp_graph_eval.evaluate_designs`` in production, and a deterministic stub
    in the tests. That is not a testing convenience — it is what lets the SEARCH
    be tested without LibreOffice, so its arithmetic is covered by the fast suite
    and not only by the 80-minute gate.

    ``max_exact_calls`` bounds how many recalculations START; ``max_seconds``
    bounds the CLOCK, checked between calls — so the true ceiling is
    ``max_seconds`` plus the batch already running, and neither can interrupt a
    call in flight. A single recalculation is separately bounded at 600 s by
    ``recalc.recalc_with_libreoffice``, which is what actually stops a hang.
    Whichever ceiling is reached first stops the search, and the stop is a NOTE on
    a real result rather than an error: everything measured before it is exact.
    """
    started = time.monotonic()
    result = SearchResult(kpi=kpi, standard=standard, limit=limit)
    say = on_progress or (lambda _m: None)

    chosen = tuple(levers) if levers else SEARCH_LEVERS
    for name, why in EXCLUDED.items():
        if name in chosen:
            raise SearchError(
                f"{name} is not a design lever and this search will not touch it: {why}")

    # ── tier 1: one measurement per lever, on THIS file ──────────────────────
    continuous = [l for l in chosen if l in PROBE_DELTAS]
    components = [l for l in chosen if l in COMPONENT_LEVERS]

    # The probe VALUE, per lever: current + delta, floored, never guessed.
    variants: list[dict] = []
    probe_values: dict[str, float] = {}
    for l in continuous:
        implicit = PROBE_IMPLICIT_CURRENT.get(l)
        base = (Baseline(implicit) if implicit is not None
                else Baseline.of(current_for(l)) if current_for
                else Baseline(None, "no reader for this workbook's current values"))
        if base.value is None:
            # The reason comes from the READER, which is the only layer that knows
            # WHY — unreadable, blank, or several assemblies that disagree. It used
            # to be one fixed sentence here, and that sentence was false on the
            # reference workbook for the cheapest lever in the table.
            result.pruned[l] = (
                base.reason
                or "this workbook's current value for it could not be read") + (
                ", and a probe from a guessed baseline would measure a building "
                "nobody asked about — an absolute value written where a change "
                "was meant")
            continue
        cur = base.value
        want = float(cur) + PROBE_DELTAS[l]
        # Belt and braces on the arithmetic, not only on the input: every
        # comparison below (`want < floor`, `want == cur`) is False for NaN, so a
        # non-finite value would pass the clamp AND the no-op check and be written.
        if want != want or want in (float("inf"), float("-inf")):
            result.pruned[l] = (
                f"stepping from {cur:g} gave a value that is not a finite number, "
                "so there is nothing buildable to measure")
            continue
        floor = PROBE_FLOOR.get(l)
        if floor is not None and want < floor:
            want = floor
            result.notes.append(
                f"{l}: the probe was clamped to {floor:g}; {cur:g} "
                f"{PROBE_DELTAS[l]:+g} would have been below what is buildable")
        if want == float(cur):
            result.pruned[l] = (
                f"already at {cur:g}, and the probe would not change it")
            continue
        probe_values[l] = want
        variants.append({l: want})
    for l in components:
        opts = list(options_for(l) if options_for else [])
        if not opts:
            result.pruned[l] = ("the workbook offers no certified options for this "
                                "lever, so there is nothing to choose between")
            continue
        # ONE option per component lever, and it is the workbook's own first
        # choice — `list_component_options` ranks by U-value, so the head of that
        # list is the best available by the attribute that drives the envelope.
        # Measuring all 84 glazings would be 84 recalculations, which is a
        # different product.
        variants.append({l: opts[0]})

    if not variants:
        # RETURNED, not raised, when the reasons are already known. Every lever
        # pruned above named WHY — "this workbook offers no certified glazings" is
        # a fact about the file a reader wants. A `SearchError` here would replace
        # all of them with "nothing can be probed", which is the shape of refusal
        # this platform spends its comments arguing against.
        result.baseline = dict(baseline or {})
        result.notes.append(
            "nothing in this search's vocabulary could be probed on this "
            "workbook; the reason for each lever is above.")
        result.elapsed_s = time.monotonic() - started
        return result

    say(f"measuring {len(variants)} levers, one step each")
    calls = 0
    probe_rows: list[dict] = []
    for i in range(0, len(variants), 3):
        if calls >= max_exact_calls:
            result.notes.append(
                f"stopped probing at {calls} recalculations, the ceiling for one "
                "search; the levers below were measured and the rest were not")
            break
        if time.monotonic() - started >= max_seconds:
            result.notes.append(
                f"stopped probing after {time.monotonic() - started:.0f} s, this "
                f"search's wall-clock ceiling ({max_seconds:.0f} s); the levers "
                "below were measured and the rest were not")
            break
        batch = variants[i:i + 3]
        probe_rows.extend(evaluate(batch))
        calls += 1
        say(f"measured {min(i + 3, len(variants))} of {len(variants)}")

    for spec, row in zip(variants, probe_rows):
        lever = next(iter(spec))
        c = Candidate(lever=lever, value=spec[lever])
        # THE ROW'S REAL SHAPE. `evaluate_designs` returns
        # {changes, writes, exact_outputs, baseline_outputs, deltas, recalc,
        #  applied, not_writable, source} — and `partial_outputs` when broken.
        #
        # The first version read `error`, `write_details`, `verification` and
        # `verdicts`. NONE of them exist on this row: they are added a layer up by
        # `toolkit`, which this job does not call. The tests passed because the
        # stub supplied all four — a test that supplies the input production never
        # supplies, which is the failure this repository names and which this
        # module committed twice in one batch.
        recalc = dict(row.get("recalc") or {})
        c.recalc_status = str(recalc.get("status") or "")
        c.partial_write = dict(recalc.get("partial_write") or {})
        # ANY status but `exact` is an error, and this used to be a list of the
        # two failures somebody remembered. `evaluate_designs` also emits
        # `broken_by_change` (phpp_graph_eval.py:3358) and can carry the
        # verification gate's own statuses through `recalc = dict(gate)`.
        #
        # Measured before this line changed: a probe row with
        # `recalc: {"status": "broken_by_change", "reason": "the model broke: 3
        # KPIs went unreadable"}` produced `pruned: {"n50": "the recalculation
        # reported no specific_heating_demand"}` — a sentence that says the
        # recalculation was fine and the KPI was missing, when what happened is
        # that the write BROKE THE MODEL. The reason, the broken KPIs and the
        # unreadable cells were all discarded.
        #
        # Deny-by-enumeration is the shape this repository has a name for; the
        # allow-list is one word long and it is `exact`.
        if c.recalc_status and c.recalc_status != "exact":
            c.error = str(recalc.get("reason") or
                          f"the recalculation came back {c.recalc_status}")
            broken = recalc.get("broken_kpis")
            if broken:
                c.error += f" (broken KPIs: {broken})"
        c.outputs = dict(row.get("exact_outputs") or {})
        c.deltas = dict(row.get("deltas") or {})
        c.applied = list(row.get("applied") or [])
        c.not_writable = list(row.get("not_writable") or [])
        c.write_details = {k: (v or {}).get("detail") or ""
                           for k, v in (row.get("writes") or {}).items()}
        if baseline is None and row.get("baseline_outputs"):
            baseline = dict(row["baseline_outputs"])
        result.probes.append(c)

    result.baseline = dict(baseline or {})
    start_value = result.baseline.get(kpi)
    if start_value is None:
        raise SearchError(
            f"the baseline carries no {kpi!r}, so there is nothing to search "
            "towards. This is a refusal and not a zero: a target measured from a "
            "missing number would be arithmetic on an absence.")

    if start_value <= limit:
        result.notes.append(
            f"{kpi} is already {start_value} against a limit of {limit}; nothing "
            "needs to change.")
        result.winner = {"changes": {}, "outputs": dict(result.baseline),
                         "already_met": True}
        result.elapsed_s = time.monotonic() - started
        return result

    gap = start_value - limit

    # ── rank by measured effect, and say what did not move ───────────────────
    useful: list[tuple[float, Candidate]] = []
    for c in result.probes:
        if c.error:
            result.pruned[c.lever] = f"the measurement failed: {c.error}"
            continue
        if not c.applied:
            result.pruned[c.lever] = (
                "the write did not take on this workbook: "
                + "; ".join(str(n.get("action") or n.get("lever"))
                            for n in c.not_writable)[:200])
            continue
        d = c.deltas.get(kpi)
        if d is None:
            result.pruned[c.lever] = f"the recalculation reported no {kpi}"
            continue
        if d >= 0:
            result.pruned[c.lever] = (
                f"moved {kpi} by {d:+.3g}, which is the wrong direction or none at "
                "all — measured on this file, not assumed")
            continue
        useful.append((d, c))

    if not useful:
        result.notes.append(
            "no lever in this search's vocabulary moved this KPI on this workbook. "
            "That is a measurement, not a failure to try: every one was applied and "
            "recalculated.")
        result.elapsed_s = time.monotonic() - started
        return result

    # Most effect first. The first-order model is exactly this: each lever's
    # measured delta, assumed additive — which it is not, and which is why every
    # candidate below is verified exactly before it is reported.
    useful.sort(key=lambda t: t[0])

    # ── tier 2: propose, then MEASURE, then widen ────────────────────────────
    for n in range(1, min(max_levers, len(useful)) + 1):
        if calls >= max_exact_calls:
            result.notes.append(
                f"stopped at the {max_exact_calls}-recalculation ceiling with "
                f"{n - 1} lever(s) tried")
            break
        if time.monotonic() - started >= max_seconds:
            result.notes.append(
                f"stopped after {time.monotonic() - started:.0f} s, this search's "
                f"wall-clock ceiling ({max_seconds:.0f} s), with {n - 1} "
                "lever(s) tried; what is reported was measured exactly")
            break
        picked = useful[:n]
        predicted = sum(d for d, _c in picked)
        changes: dict[str, Any] = {}
        for _d, c in picked:
            changes[c.lever] = c.value

        say(f"trying {n} lever(s): {', '.join(changes)}")
        rows = evaluate([changes])
        calls += 1
        row = rows[0] if rows else {}
        after = (row.get("exact_outputs") or {}).get(kpi)
        recalc = dict(row.get("recalc") or {})
        status = str(recalc.get("status") or "")
        partial = dict(recalc.get("partial_write") or {})
        attempt = {
            "changes": dict(changes),
            "predicted_delta": round(predicted, 4),
            "measured_delta": (row.get("deltas") or {}).get(kpi),
            "outputs": dict(row.get("exact_outputs") or {}),
            "write_details": {k: (v or {}).get("detail") or ""
                              for k, v in (row.get("writes") or {}).items()},
            "recalc_status": status,
            "partial_write": partial,
            "error": ("" if status == "exact"
                      else str(recalc.get("reason") or status or "")),
        }
        # The honesty this whole design rests on, stated per attempt: what the
        # first-order model said, and what the workbook actually did.
        md = attempt["measured_delta"]
        if md is not None and predicted:
            attempt["model_error_pct"] = round(abs(md - predicted) / abs(predicted) * 100, 1)
        result.attempts.append(attempt)

        # A WINNER IS VERIFIED, OR IT IS NOT A WINNER.
        #
        # The platform refuses to report a KPI whose baseline it could not
        # reproduce; a search that named a design on an `unverified` recalculation
        # would be doing exactly that, one layer up, under a `method` line that
        # says "verified against its own cached values". And a `partial_write` is
        # the `Variants!G614` class: the number is real and it is the number for
        # the slots that took, which is not the design anyone asked for.
        if after is not None and after <= limit:
            if status != "exact":
                result.notes.append(
                    f"{n} lever(s) reached {after:.4g}, but the recalculation was "
                    f"{status or 'not verified'} — so it is not reported as a "
                    "design. A target met on a number the workbook could not "
                    "confirm is not met.")
            elif partial:
                result.notes.append(
                    f"{n} lever(s) reached {after:.4g}, but the write was partial "
                    f"({', '.join(sorted(partial))} left unchanged) — the number is "
                    "real and it is the number for the slots that took, which is "
                    "not the design that was asked for.")
            else:
                result.winner = attempt
                break
        if after is not None:
            say(f"{n} lever(s) reached {after:.4g}, still above {limit:.4g}")

    if result.winner is None and result.attempts:
        best = min((a for a in result.attempts
                    if (a["outputs"] or {}).get(kpi) is not None),
                   key=lambda a: a["outputs"][kpi], default=None)
        if best is not None:
            result.notes.append(
                f"no change set inside {max_levers} levers met {limit:.4g}; the "
                f"closest measured {best['outputs'][kpi]:.4g}, a gap of "
                f"{best['outputs'][kpi] - limit:+.3g}.")
    result.notes.append(
        f"{calls} exact recalculations, {gap:.4g} to close from {start_value:.4g}.")
    result.elapsed_s = time.monotonic() - started
    return result
