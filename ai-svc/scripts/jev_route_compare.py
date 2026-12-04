"""J2's end-to-end route comparison, as a command. Rule vs the Jev-wired route.

WHY THIS FILE EXISTS

`DOC 18 §13` J2's gate is *routing de bajo riesgo* with **end-to-end success no baja y
coste/latencia mejoran materialmente** — a comparison over real traffic, not a code
change. `cognition.turn_tasks.select_route` is the wiring that lets the provider pick a
route when a promotion is active; this is the harness that GRADES that wiring before it
is trusted on the live answer path (which is `brain.py`'s, a human checkpoint, and
deliberately not wired here).

It runs a set of turns through BOTH answers:

  * the deterministic rule (`cognition.planner.route`), and
  * the Jev-wired route (`turn_tasks.select_route`, the exact function production runs),

and reports how often they agree, how often the provider would take a different route
from the rule, and — when the provider actually ran — its latency (the rule's is ~0).
The wired route reflects the CURRENT `PLATFORM_JEV_ROUTING` flag and any active promotion, so
with the flag off or nothing promoted it equals the rule and the harness says so.

    # offline: no key, no network, no money — the provider column is a stand-in
    cd ai-svc && .venv/bin/python scripts/jev_route_compare.py --dry-run

    # live: spends real money against the provider (PLATFORM_JEV_LIVE=1 + a real key)
    cd ai-svc && PLATFORM_JEV_LIVE=1 .venv/bin/python scripts/jev_route_compare.py --live

THE HARNESS IS TESTED OFFLINE

`tests/test_jev_route_compare.py` exercises every function here against constructed
answers with no key and no network — the discipline `CLAUDE.md` records for the agent
evaluation and the J1 live probe: a live-only harness nobody can run offline is one
whose failure modes are found in production, and a run without a key must verify the
harness rather than silently pass. `--dry-run` is what that test drives.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.cognition import planner, turn_tasks

#: Turn states to compare on — the boundary cases of `planner.route`'s ordered tests,
#: not a random sample: the orderings are where a keyword classifier and a model are
#: most likely to differ, and easy cases report a flattering agreement that says
#: nothing. `tests/test_jev_route_compare.py` asserts these reach every route.
PROBE_STATES: tuple[tuple[str, dict], ...] = (
    ("no workbook, plain question",
     {"has_workbook": False, "intent_signals": {}}),
    ("no workbook, web asked for",
     {"has_workbook": False, "intent_signals": {"web_requested": True}}),
    ("workbook, nothing special",
     {"has_workbook": True, "intent_signals": {}}),
    ("workbook, optimisation",
     {"has_workbook": True, "intent_signals": {"optimization": True}}),
    ("workbook, certification",
     {"has_workbook": True, "intent_signals": {"certification_intent": True}}),
    ("workbook, supplier research",
     {"has_workbook": True, "intent_signals": {"supplier_research": True}}),
    ("the ordering that matters: optimisation outranks certification",
     {"has_workbook": True, "intent_signals": {"optimization": True,
                                               "certification_intent": True}}),
    ("the other ordering: research outranks certification",
     {"has_workbook": True, "intent_signals": {"certification_intent": True,
                                               "web_requested": True}}),
)


@dataclass(frozen=True)
class JevAnswer:
    """One provider answer for a turn state, or the note that it did not answer.

    `route`/`confidence` are `None` exactly when the provider failed — `DOC 18 §20`
    makes a non-answer a first-class outcome, not a hole. `latency_ms` is kept either
    way, because a slow failure is still a cost.
    """

    route: Optional[str]
    confidence: Optional[float]
    latency_ms: float = 0.0
    error: str = ""


@dataclass(frozen=True)
class RouteRow:
    """One turn compared: the rule's route, the provider's, and what production picks."""

    label: str
    rule_route: str
    jev_route: Optional[str]
    jev_confidence: Optional[float]
    wired_route: str
    winner: str
    #: provider vs rule; `None` when the provider did not answer.
    agreed: Optional[bool]
    latency_ms: Optional[float]
    error: str = ""


@dataclass
class Report:
    """The aggregate J2 asks for. Agreement two ways, plus provider cost when live."""

    n: int
    answered: int
    unavailable: int
    #: provider route == rule route, over answered turns.
    provider_agreement: Optional[float]
    #: final wired route == rule route, over all turns. 1.0 with the flag off or nothing
    #: promoted — which is the honest "the wiring changed nothing" reading.
    wired_agreement: float
    #: turns where the provider actually WON the route under the current flag/promotion.
    wired_changed: int
    mean_latency_ms: Optional[float]
    p95_latency_ms: Optional[float]
    rows: list[dict] = field(default_factory=list)


def compare_one(label: str, state: dict, *, jev: Optional[JevAnswer]) -> RouteRow:
    """Compare one turn. The wired route is `turn_tasks.select_route` — production's own.

    This is the load-bearing line: the harness does not re-implement the selection, it
    calls the exact function the recorder calls, so what it grades is what runs.
    """
    rule_route = planner.route(state.get("intent_signals"),
                               has_workbook=bool(state.get("has_workbook")))
    jev_route = jev.route if jev else None
    jev_confidence = jev.confidence if jev else None
    wired_route, winner = turn_tasks.select_route(
        rule_route=rule_route, jev_route=jev_route, jev_confidence=jev_confidence)
    return RouteRow(
        label=label, rule_route=rule_route, jev_route=jev_route,
        jev_confidence=jev_confidence, wired_route=wired_route, winner=winner,
        agreed=(jev_route == rule_route) if jev_route is not None else None,
        latency_ms=(jev.latency_ms if jev else None),
        error=(jev.error if jev else ""))


def run(states: Sequence[tuple[str, dict]],
        *, jev_source: Callable[[str, dict], Optional[JevAnswer]]) -> Report:
    """Run every state through both answers and aggregate. Never raises on a bad answer."""
    rows = [compare_one(label, state, jev=jev_source(label, state))
            for label, state in states]
    return aggregate(rows)


def aggregate(rows: Sequence[RouteRow]) -> Report:
    """The report. Agreement is over ANSWERED turns; a non-answer is not a disagreement."""
    answered = [r for r in rows if r.jev_route is not None and not r.error]
    latencies = sorted(r.latency_ms for r in answered if r.latency_ms is not None)
    return Report(
        n=len(rows),
        answered=len(answered),
        unavailable=len(rows) - len(answered),
        provider_agreement=(sum(1 for r in answered if r.agreed) / len(answered)
                            if answered else None),
        wired_agreement=(sum(1 for r in rows if r.wired_route == r.rule_route)
                         / len(rows) if rows else 1.0),
        wired_changed=sum(1 for r in rows if r.winner == "jev"),
        mean_latency_ms=(sum(latencies) / len(latencies) if latencies else None),
        p95_latency_ms=(latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))]
                        if latencies else None),
        rows=[asdict(r) for r in rows])


# ── the two sources: a stand-in for dry-run, the provider for live ─────────────


def mirror_source(label: str, state: dict) -> JevAnswer:
    """The offline stand-in: the provider column equals the rule, at confidence 1.0.

    No provider is contacted. It makes `--dry-run` a real end-to-end pass of the
    plumbing — rule computed, `select_route` consulted, report aggregated — while being
    honest that the provider said nothing. Disagreement and the promotion path are
    exercised by the offline test with injected answers, not invented here.
    """
    rule_route = planner.route(state.get("intent_signals"),
                               has_workbook=bool(state.get("has_workbook")))
    return JevAnswer(route=rule_route, confidence=1.0, latency_ms=0.0)


def live_source() -> Callable[[str, dict], JevAnswer]:
    """Construct the provider once and answer each state through it. Live only.

    Uses `shadow.compare`, which answers with the rule first so a provider failure costs
    nothing, then records nothing here — this is a probe, not the shadow store.
    """
    from app.decision_models import ChoiceQuestion, policy
    from app.decision_models import shadow as sh
    from app.decision_models.jev_adapter import JevDecisionModel

    model = JevDecisionModel()
    question = ChoiceQuestion("turn.route", policy("turn.route").allowed_options)

    def source(label: str, state: dict) -> JevAnswer:
        comparison = sh.compare(question, state, model=model)
        if comparison.error or comparison.jev_value is None:
            return JevAnswer(route=None, confidence=None,
                             latency_ms=comparison.latency_ms,
                             error=comparison.error or "no answer")
        return JevAnswer(route=comparison.jev_value,
                         confidence=comparison.jev_confidence,
                         latency_ms=comparison.latency_ms)

    return source


def _live() -> bool:
    """Whether this run may spend money: `PLATFORM_JEV_LIVE=1` and a key that is not a mock.

    The same shape as `tests/test_jev_live._live` and `test_agent_eval._live`, and for
    the same reason: a gate that bills somebody because a placeholder looked like a
    secret is a gate that gets turned off.
    """
    if (os.environ.get("PLATFORM_JEV_LIVE") or "").strip() != "1":
        return False
    key = (os.environ.get("TYPESAFE_API_KEY") or "").strip()
    return bool(key) and not key.lower().removeprefix("sk-").startswith(
        ("test", "mock", "fake", "dummy"))


def format_report(report: Report, *, live: bool) -> str:
    """One human-readable block. Numbers only — no prose the machine cannot check."""
    from app.settings import settings

    lines = [
        f"turn.route comparison — {'LIVE' if live else 'DRY-RUN (provider stand-in)'}",
        f"  PLATFORM_JEV_ROUTING={settings.JEV_ROUTING}   states={report.n}   "
        f"answered={report.answered}   unavailable={report.unavailable}",
        f"  provider_agreement_with_rule={report.provider_agreement}",
        f"  wired_agreement_with_rule={report.wired_agreement}   "
        f"provider_won_the_route={report.wired_changed}",
        f"  latency_ms mean={report.mean_latency_ms} p95={report.p95_latency_ms}   "
        f"provider_calls={report.n if live else 0}",
    ]
    for row in report.rows:
        lines.append(
            f"    {row['label']:<52} rule={row['rule_route']:<12} "
            f"jev={str(row['jev_route']):<12} conf={row['jev_confidence']} "
            f"-> {row['wired_route']:<12} ({row['winner']})")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="offline: no provider, the provider column is a stand-in")
    mode.add_argument("--live", action="store_true",
                      help="spend real money: PLATFORM_JEV_LIVE=1 and a real TYPESAFE_API_KEY")
    parser.add_argument("--record", type=Path, default=None,
                        help="write the full report JSON to this path")
    args = parser.parse_args(argv)

    live = bool(args.live)
    if live and not _live():
        print("refused: --live needs PLATFORM_JEV_LIVE=1 and a real TYPESAFE_API_KEY "
              "(a mock key is not accepted). Use --dry-run offline.")
        return 2

    source = live_source() if live else mirror_source
    started = time.time()
    report = run(PROBE_STATES, jev_source=source)
    print(format_report(report, live=live))

    if args.record is not None:
        payload: dict[str, Any] = {"ran_at": started, "live": live,
                                   "report": asdict(report)}
        try:
            args.record.write_text(json.dumps(payload, indent=2, default=str),
                                   encoding="utf-8")
        except OSError as exc:  # a read-only checkout is not a failure of the measurement
            print(f"(could not write {args.record}: {exc})")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via main() in the test
    raise SystemExit(main())
