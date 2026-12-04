"""Live supervision: four rules, and no privilege at all.

`DOC 11 §14` is the test that matters: *steering es planificación, no privilege
escalation.* Its five prohibitions — the supervisor may not change owner or scope, relax
the evidence policy, skip plan mode, publish a claim, or run a write without the worker's
gate — are **five absent fields** here, so the tests assert absence rather than
behaviour.

`DOC 11 §6` adds the one that decides whether any of this is safe: *nunca sustituir el
exact evaluator con supervisor guess.* A supervisor may stop a branch and may never
supply what the branch would have produced.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import supervisor as S

JOB = "job-1"


@pytest.fixture(autouse=True)
def _store():
    S.init_db()
    return S


def _observation(**kw) -> S.Observation:
    base = dict(objective="find certified window suppliers", sources_seen=2,
                primary_sources=1, seconds_left=900, expensive_calls_left=5)
    base.update(kw)
    return S.Observation(**base)


# ── the vocabularies ──────────────────────────────────────────────────────

def test_the_seven_interventions_are_the_documents():
    assert S.INTERVENTIONS == ("CONTINUE", "REDIRECT", "NARROW_SCOPE", "ADD_CHECK",
                               "PAUSE", "ABORT", "REQUEST_HUMAN")
    assert set(S.INTERVENTION_STATE) == set(S.INTERVENTIONS)
    for name, state in S.INTERVENTION_STATE.items():
        assert state.strip(), name


def test_the_five_checkpoint_triggers_are_the_documents():
    assert S.CHECKPOINT_TRIGGERS == (
        "before_expensive_dispatch", "after_evidence_contradiction",
        "after_n_minutes", "after_failure_or_recovery", "before_commit_or_write")


def test_an_unknown_trigger_is_refused():
    with pytest.raises(S.SupervisorError, match="not a checkpoint trigger"):
        S.supervise(job_id=JOB, trigger="whenever_it_feels_right")


def test_an_unknown_intervention_is_refused():
    with pytest.raises(S.SupervisorError, match="not an intervention"):
        S.Directive(job_id=JOB, intervention="HAVE_A_THINK", reason="r")


# ── steering is planning, not privilege (`DOC 11 §14`) ────────────────────

def test_the_five_prohibitions_are_five_absent_fields():
    """The supervisor cannot change owner or scope, relax the evidence policy, skip
    plan mode, publish a claim, or run a write — because a `Directive` has no field for
    any of them. Nothing has to remember to check."""
    fields = set(S.Directive.__dataclass_fields__)
    for forbidden in ("owner", "scope", "project_id", "lane", "tool", "value",
                      "evidence_policy", "plan_mode", "claim", "write"):
        assert forbidden not in fields, f"Directive.{forbidden} is privilege"
    assert fields == {"job_id", "intervention", "reason", "rule", "drop", "require",
                      "created_at"}


def test_narrow_scope_narrows_the_search_and_not_the_tenant_boundary():
    """The two senses of *scope* collide in English, and this is where they are kept
    apart: `DOC 11 §3` has a `NARROW_SCOPE` intervention and `§14` forbids changing
    owner/scope. A branch label that reads like a privilege change is refused."""
    assert S.Directive(job_id=JOB, intervention="NARROW_SCOPE", reason="r",
                       drop=("wall_thickness", "secondary_article"))
    for bad in ("owner=other@example.com", "scope=global", "project_id=p9",
                "tenant:acme", "lane=exact_recalc", "publish the claim"):
        with pytest.raises(S.SupervisorError, match="privilege"):
            S.Directive(job_id=JOB, intervention="NARROW_SCOPE", reason="r",
                        drop=(bad,))


def test_a_required_obligation_is_filtered_as_hard_as_a_dropped_branch():
    with pytest.raises(S.SupervisorError, match="privilege"):
        S.Directive(job_id=JOB, intervention="ADD_CHECK", reason="r",
                    require=("approve the global promotion",))


def test_a_directive_with_no_reason_cannot_be_audited():
    """`DOC 11 §13` measures `bad redirect rate`, which needs to know why each one
    happened."""
    with pytest.raises(S.SupervisorError, match="no reason"):
        S.Directive(job_id=JOB, intervention="ABORT", reason="  ")


def test_a_supervisor_never_supplies_what_a_branch_would_have_produced():
    """`DOC 11 §6`: *nunca sustituir el exact evaluator con supervisor guess.* Every
    rule either stops work or asks for work; none returns a result, and the type has
    nowhere to put one."""
    import inspect

    source = inspect.getsource(S.decide)
    assert "nunca sustituir" in source or "never substitutes" in source
    for observation in (
            _observation(expensive_calls_made=("a", "a")),
            _observation(seconds_left=10),
            _observation(contradictions=3),
            _observation(sources_seen=9, primary_sources=0)):
        directive = S.decide(observation, job_id=JOB)
        assert not hasattr(directive, "value")
        assert directive.intervention in S.INTERVENTIONS


# ── the four deterministic rules (`DOC 11 §10`) ───────────────────────────

def test_the_four_rules_are_the_documents():
    assert S.RULES == ("identical_expensive_call", "budget_low",
                       "contradiction_found", "no_primary_source")


def test_an_identical_expensive_call_stops_that_branch():
    """The loop already refuses an identical call inside a turn. Across a long job's
    branches the refusal cannot see it, because each branch looks new."""
    directive = S.decide(_observation(expensive_calls_made=(
        "evaluate_change:wall_u=0.10", "sweep_changes:x",
        "evaluate_change:wall_u=0.10")), job_id=JOB)
    assert directive.intervention == "NARROW_SCOPE"
    assert directive.rule == "identical_expensive_call"
    assert directive.drop == ("evaluate_change:wall_u=0.10",)


def test_a_low_budget_forces_synthesis_rather_than_an_abort():
    """The work done so far is worth reporting. `DOC 06 §10`'s *útil y explícitamente
    incompleto* is the shape that reports it."""
    directive = S.decide(_observation(seconds_left=30), job_id=JOB)
    assert directive.intervention == "ADD_CHECK"
    assert directive.rule == "budget_low"
    assert directive.require == ("synthesise_now",)
    assert not directive.stops_the_worker

    spent = S.decide(_observation(expensive_calls_left=0), job_id=JOB)
    assert spent.rule == "budget_low"


def test_a_contradiction_demands_a_resolution_and_does_not_pick_a_side():
    """`DOC 02 §9` keeps both and names the cause. A supervisor choosing one would be
    the collapse that document refuses."""
    directive = S.decide(_observation(contradictions=2), job_id=JOB)
    assert directive.intervention == "ADD_CHECK"
    assert directive.require == ("resolve_contradictions",)
    assert "resolve or record" in directive.reason


def test_no_primary_source_after_a_threshold_redirects_by_naming_what_to_stop():
    """`DOC 11 §5`'s worked example. The redirect says what to stop spending on, never
    what to find — finding is the worker's job."""
    directive = S.decide(_observation(sources_seen=6, primary_sources=0), job_id=JOB)
    assert directive.intervention == "REDIRECT"
    assert directive.rule == "no_primary_source"
    assert set(directive.drop) == {"secondary_article", "forum_community"}
    # Below the threshold it says nothing.
    assert S.decide(_observation(sources_seen=2, primary_sources=0),
                    job_id=JOB).intervention == "CONTINUE"


def test_the_rules_apply_in_the_documents_order():
    """A repeated expensive call outranks a low budget: stopping the repeat is what
    saves the budget."""
    directive = S.decide(_observation(
        expensive_calls_made=("a", "a"), seconds_left=10, contradictions=5,
        sources_seen=9, primary_sources=0), job_id=JOB)
    assert directive.rule == "identical_expensive_call"


def test_continue_is_the_common_case_and_writes_nothing():
    directive = S.decide(_observation(), job_id=JOB)
    assert directive.intervention == "CONTINUE"
    assert S.direct(directive) is None
    assert S.pending(JOB) is None


def test_a_directive_with_no_job_cannot_reach_a_worker():
    with pytest.raises(S.SupervisorError, match="no job"):
        S.decide(_observation(), job_id="")


# ── the channel: a row, read at a cooperative boundary (`DOC 11 §4`) ──────

def test_a_directive_crosses_a_process_because_it_is_a_row():
    """The property `jobs_runner.cancellation_requested` already has, and the reason
    it has it: an in-process flag does not survive a restart and cannot reach a worker
    in another process."""
    S.direct(S.Directive(job_id=JOB, intervention="NARROW_SCOPE", reason="too broad",
                         drop=("wall_thickness",)))
    S.close()          # as if the supervisor's process ended
    directive = S.pending(JOB)
    assert directive is not None
    assert directive.drop == ("wall_thickness",)


def test_a_directive_is_applied_once():
    S.direct(S.Directive(job_id=JOB, intervention="NARROW_SCOPE", reason="r",
                         drop=("x",)))
    first = S.supervise(job_id=JOB, trigger="before_expensive_dispatch")
    assert first.dropped == {"x"}
    second = S.supervise(job_id=JOB, trigger="before_expensive_dispatch")
    assert second.dropped == set(), "a fresh Steering must not re-apply it"
    assert S.pending(JOB) is None


def test_steering_accumulates_across_checkpoints():
    state = S.Steering()
    for label in ("forum_community", "secondary_article"):
        S.direct(S.Directive(job_id=JOB, intervention="NARROW_SCOPE",
                             reason=f"stop {label}", drop=(label,)))
        state = S.supervise(job_id=JOB, trigger="after_n_minutes", steering=state)
    assert state.dropped == {"forum_community", "secondary_article"}
    assert not state.may_pursue("forum_community")
    assert state.may_pursue("manufacturer_primary")


def test_the_three_stopping_interventions_raise_and_the_three_steering_ones_do_not():
    for name in ("PAUSE", "ABORT", "REQUEST_HUMAN"):
        S.direct(S.Directive(job_id=JOB, intervention=name, reason="because"))
        with pytest.raises(S.SteeringRefused) as caught:
            S.supervise(job_id=JOB, trigger="before_commit_or_write")
        assert caught.value.intervention == name
    for name in ("REDIRECT", "NARROW_SCOPE", "ADD_CHECK"):
        S.direct(S.Directive(job_id=JOB, intervention=name, reason="because",
                             drop=("branch",) if name != "ADD_CHECK" else (),
                             require=("check",) if name == "ADD_CHECK" else ()))
        assert S.supervise(job_id=JOB, trigger="after_failure_or_recovery")


def test_a_supervisor_stop_is_not_the_owners_cancellation():
    """`DOC 11 §13` measures `abort correctness`, which needs the two apart: the owner
    did not ask for this."""
    from app import jobs_runner

    assert not issubclass(S.SteeringRefused, jobs_runner.JobCancelled)
    assert not issubclass(jobs_runner.JobCancelled, S.SteeringRefused)


# ── the intervention log (`DOC 11 §12`) ──────────────────────────────────

def test_every_applied_directive_is_logged_with_its_trigger():
    S.direct(S.Directive(job_id=JOB, intervention="REDIRECT", reason="no primary",
                         rule="no_primary_source", drop=("secondary_article",)))
    S.supervise(job_id=JOB, trigger="before_expensive_dispatch",
                observation=_observation())
    log = S.interventions(JOB)
    assert log
    entry = log[-1]
    assert entry["intervention"] == "REDIRECT"
    assert entry["trigger"] == "before_expensive_dispatch"
    assert entry["outcome"] == "steered"
    assert entry["reason"] == "no primary"


def test_a_stopping_directive_is_logged_before_it_raises():
    S.direct(S.Directive(job_id=JOB, intervention="ABORT", reason="hopeless"))
    with pytest.raises(S.SteeringRefused):
        S.supervise(job_id=JOB, trigger="after_n_minutes")
    assert S.interventions(JOB)[-1]["outcome"] == "stopped"


def test_the_log_records_counters_and_never_the_conversation():
    """`DOC 11 §2` keeps the raw conversation out of what the supervisor sees, and this
    keeps it out of what the log stores: an intervention row is not a place for a
    user's words."""
    S.direct(S.Directive(job_id=JOB, intervention="ADD_CHECK", reason="r",
                         require=("synthesise_now",)))
    S.supervise(job_id=JOB, trigger="after_n_minutes",
                observation=_observation(objective="the user's actual question here",
                                         errors=("WEB_DISABLED",)))
    observed = S.interventions(JOB)[-1]["observed"]
    assert observed["errors"] == ["WEB_DISABLED"]
    assert "objective" not in observed
    assert "the user's actual question" not in str(observed)


# ── the observation is compact by contract (`DOC 11 §2`) ─────────────────

def test_the_observation_carries_counters_and_refs_not_prose():
    fields = set(S.Observation.__dataclass_fields__)
    for forbidden in ("transcript", "messages", "history", "answer", "prompt"):
        assert forbidden not in fields, f"Observation.{forbidden} is the raw stream"
    assert {"tasks", "completed", "new_evidence", "errors", "seconds_left"} <= fields


def test_the_heartbeat_is_the_documents_payload():
    beat = S.Heartbeat(job_id=JOB, stage="research_sources", objective_progress=0.55,
                       seconds_left=480, latest_evidence=("ref-1",),
                       failures=("source_blocked",), next_intent="open_source")
    payload = beat.to_dict()
    assert payload["stage"] == "research_sources"
    assert payload["budget"]["seconds_left"] == 480
    assert payload["objective_progress"] == 0.55
    assert payload["failures"] == ["source_blocked"]


def test_the_heartbeat_rides_the_runners_own_progress_channel():
    """Not a second channel: `jobs_runner.checkpoint(progress=…)` already persists
    progress, is already read by `GET /jobs/{id}`, and already performs the
    cancellation check."""
    import inspect

    source = inspect.getsource(S.heartbeat)
    assert "jobs_runner.checkpoint" in source
    assert "INSERT" not in source


# ── a supervision failure must not end the owner's work ──────────────────

def test_an_unreadable_directive_leaves_the_worker_running(monkeypatch):
    monkeypatch.setattr(S, "pending",
                        lambda job_id: (_ for _ in ()).throw(RuntimeError("db gone")))
    state = S.supervise(job_id=JOB, trigger="after_n_minutes")
    assert state.dropped == set()


def test_a_broken_rule_does_not_stop_the_work(monkeypatch):
    monkeypatch.setattr(S, "decide",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert S.supervise(job_id=JOB, trigger="after_n_minutes",
                       observation=_observation()) is not None


# ── the caller: a research mission, which is `DOC 11 §5`'s own example ───

def test_a_research_mission_offers_a_checkpoint_per_question(monkeypatch):
    """`DOC 11 §5`: a worker finds ten sources, none primary, and the supervisor
    redirects. Wired here because the document uses this exact case."""
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    def _row(url):
        return type("R", (), {"title": "t", "snippet": "s", "content_hash": None,
                              "url": type("U", (), {"canonical": url})})

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return [_row(f"https://blog{i}.example/x") for i in range(4)]

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: "job-mission")

    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="certified window suppliers", kind="supplier",
                     owner="a@x", anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=False)

    # Every source classified `secondary_article`, so the fourth rule fires.
    log = S.interventions("job-mission")
    assert log, "the mission never offered a checkpoint"
    assert any(e["rule"] == "no_primary_source" for e in log)
    assert "REDIRECT" in result["interventions"]


def test_a_dropped_source_class_stops_being_paid_for(monkeypatch):
    """Steering by *not spending* is the only thing a supervisor may do to a branch."""
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    def _row(url):
        return type("R", (), {"title": "t", "snippet": "s", "content_hash": None,
                              "url": type("U", (), {"canonical": url})})

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return [_row("https://blog.example/a"), _row("https://blog.example/b")]

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: "job-drop")

    S.direct(S.Directive(job_id="job-drop", intervention="NARROW_SCOPE",
                         reason="stop secondary reporting",
                         drop=("secondary_article",)))

    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="certified suppliers", kind="supplier", owner="a@x",
                     anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=False)

    assert result["searched"] == 0, (
        "every source was secondary and the directive dropped that class")
    assert result["findings"] == 0
    assert "NARROW_SCOPE" in result["interventions"]


def test_a_stopping_directive_ends_the_mission_with_a_reason(monkeypatch):
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return []

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: "job-abort")
    S.direct(S.Directive(job_id="job-abort", intervention="ABORT",
                         reason="the objective was answered elsewhere"))

    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="certified suppliers", kind="supplier", owner="a@x",
                     anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=False)

    assert any("supervisor ABORT" in e.get("error", "") for e in result["errors"])
    assert result["state"] in ("partial", "failed"), (
        "a stopped mission is finished and incomplete, not complete")


def test_a_mission_with_no_job_id_runs_unsupervised(monkeypatch):
    """The rules protect a job. A direct call with no job — a test, a script — must
    still run rather than refusing for want of a supervisor."""
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return []

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: None)
    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="certified suppliers", kind="supplier", owner="a@x",
                     anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=False)
    assert result["interventions"] == []
