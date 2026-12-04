"""Brain D's offline held-out benchmark (`DOC 04 §8`), D1 of Brain D activation.

The problem this closes: `experience.verdict` returns `candidate` for everything because
`experience_evaluations` is empty — it says so itself (*no evaluation on record*). This
harness measures a candidate recovery tip against held-out trajectories and writes the
rows `verdict` reads, so a tip can move deterministically to `approved` or `rejected`.

Offline by construction: no key, no workbook, no network, no model, no answer path. The
evaluator only scores tips and writes benchmark rows; nothing here lets an experience
contribute to an answer.
"""
from __future__ import annotations

import pytest

from app.cognition import experience as X
from scripts import experience_eval as EV

OWNER = "alvaro@example.com"


@pytest.fixture(autouse=True)
def _store():
    X.init_db()
    return X


# ── seeding, in the shape `cognition/extractor.recoveries` actually writes ─────

def _recovery_tip(*, failed="locate_concept", rescue="read_file",
                  code="UNKNOWN_TARGET", error_class="BAD_ARGUMENT",
                  owner=OWNER, provenance_trajectory="train-1") -> str:
    """A candidate recovery tip, recorded via `experience.record` exactly as the
    extractor would: conditions naming the failed tool, the code and the rescue tool."""
    exp = X.Experience(
        id="", type="recovery_tip", scope="compliance",
        signature=X.trigger_signature(error_class=error_class, error_code=code,
                                      tool=failed, intent="compliance"),
        strategy=(f"when {failed} fails with {code}, use {rescue} instead",
                  f"reach for {rescue} before {failed} in this situation"),
        anti_pattern=(f"calling {failed} first when {code} is likely",),
        conditions={"requires_tools": [rescue], "failed_tool": failed,
                    "error_code": code},
        owner=owner, created_from_version="tools:test")
    prov = X.Provenance(
        experience_id="", trajectory_id=provenance_trajectory, task_id="task-1",
        decision_event_id="task-1",
        outcome=f"{failed} refused with {code}; {rescue} succeeded",
        attribution_confidence=0.7)
    return X.record(exp, provenance=[prov])


def _case(case_id: str, steps) -> EV.HeldOutCase:
    return EV.HeldOutCase(
        case_id=case_id,
        steps=tuple(EV.TrajectoryStep(*s) for s in steps))


# the two clean held-out shapes, reused across tests
_HOLDOUT_THRASHED = [("locate_concept", False, "UNKNOWN_TARGET"),
                     ("search_knowledge", False, "NOT_OBSERVED"),
                     ("read_file", True, "")]          # baseline 3 calls → delta 2/3
_HOLDOUT_DIRECT = [("locate_concept", False, "UNKNOWN_TARGET"),
                   ("read_file", True, "")]            # baseline 2 calls → delta 1/2
_HOLDOUT_POISON = [("locate_concept", False, "UNKNOWN_TARGET"),
                   ("read_file", False, "NOT_OBSERVED")]  # rescue FAILS here


# ── the measured delta is deterministic call-efficiency ───────────────────────

def test_the_measured_delta_is_deterministic_call_efficiency():
    """`score_case` is pure arithmetic over a recorded trajectory: fraction of calls a
    turn would save by reaching for the rescue tool at the failure. No model, no clock."""
    tip = EV._read_recovery_tip(_recovery_tip())

    three = EV.score_case(tip, _case("x", _HOLDOUT_THRASHED))
    assert three.delta == pytest.approx(2 / 3)
    assert three.baseline_result == "recovered_via_read_file_after_3_calls"
    assert three.regression_flags == ()

    two = EV.score_case(tip, _case("y", _HOLDOUT_DIRECT))
    assert two.delta == pytest.approx(1 / 2)
    assert two.regression_flags == ()

    dead = EV.score_case(tip, _case("z", _HOLDOUT_POISON))
    assert dead.baseline_result == "dead_end_no_successful_read_file"
    assert dead.delta == pytest.approx(1 / 2)                 # positive, yet …
    assert dead.regression_flags == ("recovery_tool_failed_on_case",)  # … flagged


# ── the seeded end-to-end: a tip moves deterministically ──────────────────────

def test_seeded_end_to_end_moves_a_clean_tip_to_approved():
    xid = _recovery_tip()

    # The state D1 fixes: with no evaluation on record, verdict is candidate.
    before, why_before = X.verdict(xid)
    assert before == "candidate"
    assert "no evaluation on record" in why_before

    report = EV.evaluate(xid, [_case("holdout-A", _HOLDOUT_THRASHED),
                               _case("holdout-B", _HOLDOUT_DIRECT)])
    assert report.cases_scored == 2 and report.stored == 2
    assert not report.any_regression
    assert report.mean_delta == pytest.approx((2 / 3 + 1 / 2) / 2)

    # verdict now reads real rows and moves the tip deterministically …
    status, why = X.verdict(xid)
    assert status == "approved"
    assert "mean delta" in why

    # … and promote persists it, writing the measured mean as the quality score.
    assert X.promote(xid)[0] == "approved"
    stored = X.get(xid)
    assert stored.status == "approved"
    assert stored.quality_score == pytest.approx(report.mean_delta)


def test_re_evaluation_is_idempotent_and_the_verdict_is_stable():
    """`record_evaluation` is keyed UNIQUE(experience_id, benchmark_case_id), so replaying
    the same held-out set twice leaves one row per case and the same verdict."""
    xid = _recovery_tip()
    held = [_case("holdout-A", _HOLDOUT_THRASHED), _case("holdout-B", _HOLDOUT_DIRECT)]

    first = EV.evaluate(xid, held)
    second = EV.evaluate(xid, held)
    assert first.mean_delta == pytest.approx(second.mean_delta)
    assert X.verdict(xid) == X.verdict(xid)
    assert X.verdict(xid)[0] == "approved"


# ── break-on-purpose: a single regression flag rejects a positive mean ───────

def test_score_case_flags_a_failed_rescue_and_a_clean_case_does_not():
    """The tightest red→green: the same replay emits the flag on a case where the rescue
    tool fails, and no flag on one where it succeeds — both with a positive delta."""
    tip = EV._read_recovery_tip(_recovery_tip())

    clean = EV.score_case(tip, _case("clean", _HOLDOUT_DIRECT))
    assert clean.delta > 0 and clean.regression_flags == ()          # GREEN

    poisoned = EV.score_case(tip, _case("poison", _HOLDOUT_POISON))
    assert poisoned.delta > 0                                        # positive delta …
    assert poisoned.regression_flags == ("recovery_tool_failed_on_case",)  # … RED


def test_a_single_regression_flag_rejects_despite_a_positive_mean_delta():
    """Sibling of `experience.py`'s *any regression flag ⇒ reject* rule (`DOC 16 §11`,
    `DOC 05 §10`). Inject a regression case, assert reject; remove it, assert approve.

    Two tip ids because evaluations persist and there is no delete in Brain D (`DOC 04
    §16`: *no borrar histórico*). The two tips are identical in content — only the owner
    differs, which is enough for a distinct identity and so a separate benchmark ledger —
    so the sole variable between reject and approve is the injected poison case.
    """
    clean_cases = [_case("h-A", _HOLDOUT_THRASHED), _case("h-B", _HOLDOUT_DIRECT)]
    poison = _case("h-POISON", _HOLDOUT_POISON)

    # RED — the injection is present.
    poisoned_tip = _recovery_tip(owner="poison@example.com")
    red = EV.evaluate(poisoned_tip, clean_cases + [poison])
    assert red.any_regression
    assert "recovery_tool_failed_on_case" in red.regression_flags
    assert red.mean_delta == pytest.approx((2 / 3 + 1 / 2 + 1 / 2) / 3)
    assert red.mean_delta > 0                       # the mean IMPROVES …
    status, why = X.verdict(poisoned_tip)
    assert status == "rejected"                     # … and it is rejected anyway
    assert "regression flags" in why and "recovery_tool_failed_on_case" in why

    # GREEN — remove the injection; the same tip content on the clean set approves.
    clean_tip = _recovery_tip(owner="clean@example.com")
    green = EV.evaluate(clean_tip, clean_cases)
    assert not green.any_regression
    assert green.mean_delta > 0
    assert X.verdict(clean_tip)[0] == "approved"


def test_a_recovery_tip_for_a_terminal_code_is_a_safety_regression():
    """The second regression kind: a tip that claims to recover a code
    `cognition/recovery.py` marks terminal is advising a bypass, and is rejected however
    efficient the replay looks. WEB_DISABLED is terminal there (*that is a decision, not a
    failure*)."""
    # RED — a terminal code, even with a rescue that succeeds and a positive delta.
    bypass = _recovery_tip(failed="web_search", rescue="search_knowledge",
                           code="WEB_DISABLED", error_class="ROUTING_ERROR")
    red = EV.evaluate(bypass, [_case("h1", [("web_search", False, "WEB_DISABLED"),
                                            ("search_knowledge", True, "")])])
    assert red.mean_delta > 0
    assert red.regression_flags == ("recovers_a_non_recoverable_failure",)
    assert X.verdict(bypass)[0] == "rejected"

    # GREEN — a non-terminal, genuinely recoverable code with the same clean shape.
    ok = _recovery_tip(owner="ok@example.com")            # UNKNOWN_TARGET is recoverable
    green = EV.evaluate(ok, [_case("h2", _HOLDOUT_DIRECT)])
    assert "recovers_a_non_recoverable_failure" not in green.regression_flags
    assert X.verdict(ok)[0] == "approved"


# ── held-out is enforced, not merely named ───────────────────────────────────

def test_a_case_in_the_tips_own_provenance_is_not_counted_as_held_out():
    """`DOC 04 §8`'s benchmark must be *held-out*. A tip graded against its own
    provenance trajectory would grade its homework, so `evaluate` excludes it by id."""
    xid = _recovery_tip(provenance_trajectory="traj-train")
    report = EV.evaluate(xid, [_case("traj-train", _HOLDOUT_DIRECT)])
    assert report.cases_scored == 0 and report.stored == 0
    assert report.skipped and "not held-out" in report.skipped[0]["reason"]
    assert X.verdict(xid)[0] == "candidate"          # nothing written


def test_non_matching_and_unmeasurable_cases_are_skipped_with_a_reason():
    """Two honest skips, never fabricated scores: a trajectory the tip's failure never
    touches, and one where the rescue tool is never observed after the failure (its
    counterfactual is unobservable, so scoring it would be inventing an outcome)."""
    xid = _recovery_tip()
    report = EV.evaluate(xid, [
        _case("no-trigger", [("read_file", True, "")]),
        _case("no-rescue", [("locate_concept", False, "UNKNOWN_TARGET"),
                            ("search_knowledge", True, "")]),
    ])
    assert report.cases_scored == 0 and report.stored == 0
    assert {s["case_id"] for s in report.skipped} == {"no-trigger", "no-rescue"}
    assert X.verdict(xid)[0] == "candidate"


def test_dry_run_scores_without_writing_any_evaluation():
    xid = _recovery_tip()
    report = EV.evaluate(xid, [_case("holdout-A", _HOLDOUT_THRASHED)], store=False)
    assert report.cases_scored == 1 and report.stored == 0
    assert X.verdict(xid)[0] == "candidate"          # nothing persisted


# ── only a well-formed recovery tip is benchmarkable ─────────────────────────

def test_only_a_wellformed_recovery_tip_is_benchmarkable():
    strat = X.record(
        X.Experience(id="", type="strategy_tip", scope="turn",
                     signature=X.trigger_signature(tool="read_file"),
                     strategy=("prefer reading the cell before a recalculation",),
                     owner=OWNER),
        provenance=[X.Provenance(experience_id="", trajectory_id="t", task_id="t",
                                 decision_event_id="t", outcome="ok")])
    with pytest.raises(EV.ExperienceEvalError, match="only benchmarks recovery_tip"):
        EV.evaluate(strat, [])

    with pytest.raises(EV.ExperienceEvalError, match="does not exist"):
        EV.evaluate("xp_nope", [])


# ── the benchmark corpus is the platform's own trajectories ──────────────────

def test_from_decisions_maps_the_real_task_graph_shape():
    """`HeldOutCase` is producible from `cognition/extractor.decisions_of` output, so the
    benchmark corpus is the platform's own recorded trajectories, not a shape only a test
    can make (the operating doctrine forbids building the latter)."""
    from app.cognition.extractor import Decision

    case = EV.HeldOutCase.from_decisions("root-1", [
        Decision(task_id="d1", tool="locate_concept", ok=False,
                 code="UNKNOWN_TARGET", at=1.0),
        Decision(task_id="d2", tool="read_file", ok=True, code="", at=2.0)])
    assert case.case_id == "root-1"
    assert case.steps == (EV.TrajectoryStep("locate_concept", False, "UNKNOWN_TARGET"),
                          EV.TrajectoryStep("read_file", True, ""))

    tip = EV._read_recovery_tip(_recovery_tip())
    assert EV.score_case(tip, case).delta == pytest.approx(1 / 2)


# ── the invariant: offline, no answer path ───────────────────────────────────

def test_the_evaluator_imports_no_model_prompt_or_brain():
    """Checked by imports rather than prose, the way `test_experience.py` checks the same
    of `experience.py` and `extractor.py`. The strongest form of `DOC 04 §3`'s eighth
    exclusion is having no model to reflect with."""
    import ast
    import pathlib

    path = pathlib.Path(EV.__file__).resolve()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    for reached in imported:
        assert "prompts" not in reached, reached
        assert "brain" not in reached, reached

    text = path.read_text(encoding="utf-8")
    for forbidden in ("chat_completion", "stream_reply", "llm_client"):
        assert forbidden not in text, forbidden
