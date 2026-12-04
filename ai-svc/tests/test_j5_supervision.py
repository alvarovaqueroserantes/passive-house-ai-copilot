"""J5 — `DOC 18 §7.11` micro-supervision, and `§7.12`, which no phase owned.

WHAT J5 ADDS THAT THE OTHER J PHASES DID NOT

A second axis. Every policy until now was gated on **confidence**: how sure is the
answerer. `§7.11` gates on confidence *and* on what the action would do —

    clear + low-risk  → automatic supervisor action
    uncertain         → System 2 supervisor
    high-risk         → System 2 / human checkpoint

— and the risk is the one that caps. `DecisionPolicy.risk_class` cannot express it,
because it prices a whole decision and here the price is **per option**: `CONTINUE`
costs nothing and `ABORT` ends work the owner asked for, inside the same choice.

`§7.12` IS IN NO PHASE, AND THAT IS WHY IT IS HERE

J1 takes `§7.1`, J2 `§7.2`–`§7.4`, J3 `§7.5`/`§7.8`–`§7.10`/`§7.13`, J4 `§7.6`–`§7.7`,
J5 `§7.11`. `§7.12` appears in no row of `§13`'s phase table, and its benchmark
family — `S1-I Risk` — was the last of the nine with no policy. An orphaned section
is not one that does not matter; it is one nobody comes back to.
"""
from __future__ import annotations

import pytest

from app.cognition import risk as R
from app.cognition import supervisor as S
from app.decision_models import POLICIES, RULES, RuleDecisionModel, acting_policies, policy
from app.decision_models.schemas import ChoiceQuestion

J5 = ("supervisor.intervention", "tool.risk_class")


@pytest.fixture(autouse=True)
def _store():
    S.init_db()
    return None


def _observation(**kw) -> S.Observation:
    base = dict(objective="find a certified window", seconds_left=600.0,
                expensive_calls_left=3, sources_seen=0, primary_sources=0)
    base.update(kw)
    return S.Observation(**base)


# ── the option set, derived from what stops a worker ───────────────────────


def test_a_model_may_never_propose_stopping_a_worker():
    """`DOC 18 §7.11`'s last line: *nunca permitir que System 1 mate o modifique
    trabajo irreversible fuera de las políticas de System 0.*

    Structural, not advisory — the three stopping interventions are **not options**.
    Same move as `context.keep_class` having no `must_keep` in J3: a model that can
    return `ABORT` is a model that can return it wrongly, and the failure mode is a
    customer's twenty-minute design search ended on a guess.
    """
    assert set(S.steerable()) == {"CONTINUE", "REDIRECT", "NARROW_SCOPE", "ADD_CHECK"}
    for stopper in ("PAUSE", "ABORT", "REQUEST_HUMAN"):
        assert stopper not in S.steerable()
        assert stopper not in policy("supervisor.intervention").allowed_options


def test_the_option_set_is_derived_and_not_a_list():
    """An eighth intervention must classify itself.

    `steerable` reads `Directive.stops_the_worker` rather than holding names, so
    this proves the derivation by asking the same question a different way.
    """
    stopping = {name for name in S.INTERVENTIONS
                if S.Directive(job_id="p", intervention=name,
                               reason="probe").stops_the_worker}
    assert set(S.steerable()) == set(S.INTERVENTIONS) - stopping
    assert stopping, "if nothing stops a worker the derivation is vacuous"


@pytest.mark.parametrize("observation,expected", [
    (dict(expensive_calls_made=("sweep_changes", "sweep_changes")), "NARROW_SCOPE"),
    (dict(seconds_left=30.0), "ADD_CHECK"),
    (dict(contradictions=2), "ADD_CHECK"),
    (dict(sources_seen=6, primary_sources=0), "REDIRECT"),
    (dict(), "CONTINUE"),
])
def test_the_rule_reaches_every_option_the_policy_allows(observation, expected):
    """The other half of the derivation: the four are not just *permitted*, they are
    what `DOC 11 §10`'s rules actually produce. A policy offering an option its
    fallback can never return is J0's invented-options mistake."""
    directive = S.decide(_observation(**observation), job_id="j1")
    assert directive.intervention == expected
    assert directive.intervention in S.steerable()


def test_every_reachable_option_is_exercised_by_the_cases_above():
    """A parametrised list is only exhaustive if somebody checks that it is."""
    reached = set()
    for observation in (dict(expensive_calls_made=("a", "a")), dict(seconds_left=30.0),
                        dict(contradictions=2), dict(sources_seen=6), dict()):
        reached.add(S.decide(_observation(**observation), job_id="j1").intervention)
    assert reached == set(S.steerable())


# ── the second axis: risk caps confidence ──────────────────────────────────


def test_risk_caps_the_confidence_band_and_not_the_other_way_round():
    """A high-risk intervention at any confidence is a human checkpoint.

    `§7.11`'s prohibition is about what the action DOES. If confidence could buy an
    automatic `ABORT` at 0.999, the prohibition would be advice.
    """
    assert S.band("ABORT", "act") == "human"
    assert S.band("PAUSE", "act") == "human"
    assert S.band("REQUEST_HUMAN", "act") == "human"


@pytest.mark.parametrize("intervention,action,expected", [
    ("CONTINUE", "act", "automatic"),        # clear + low-risk
    ("ADD_CHECK", "act", "automatic"),
    ("CONTINUE", "verify", "system2"),       # uncertain
    ("CONTINUE", "fallback", "system2"),
    ("REDIRECT", "act", "system2"),          # medium risk, however clear
    ("NARROW_SCOPE", "act", "system2"),
    ("ABORT", "fallback", "human"),          # high risk, however unsure
])
def test_each_band_clause_holds_on_its_own(intervention, action, expected):
    """One case per clause of `§7.11`, so a clause that stopped mattering shows up
    as a duplicate rather than hiding behind another."""
    assert S.band(intervention, action) == expected


def test_an_unpriced_intervention_refuses_rather_than_defaulting():
    """A default would be the cheapest band, which is the one mistake the table
    exists to prevent."""
    with pytest.raises(S.SupervisorError):
        S.band("ESCALATE_TO_LEGAL", "act")


def test_every_intervention_has_a_risk_class():
    assert set(S.INTERVENTION_RISK) == set(S.INTERVENTIONS)


def test_the_bands_are_the_documents_three():
    assert S.BANDS == ("automatic", "system2", "human")
    assert {S.band(i, a) for i in S.INTERVENTIONS
            for a in ("act", "verify", "fallback")} == set(S.BANDS)


# ── `DOC 18 §7.12`: risk is not authorization ──────────────────────────────


@pytest.mark.parametrize("tool,expected", [
    ("read_file", "read_only"),
    ("evaluate_change", "write_workbook"),
    ("sweep_changes", "write_workbook"),
    ("web_search", "external_side_effect"),
    ("audit_file", "high_cost"),
])
def test_the_risk_class_is_read_off_tables_that_already_existed(tool, expected):
    """No new vocabulary. `brain.writes_workbook`, `brain.WEB_TOOLS` and
    `tool_schemas.cost_class` have priced these calls since before this layer."""
    assert R.classify(tool) == expected


def test_a_semantic_estimate_may_only_raise_a_class():
    """*Jev semantic risk ≠ authorization.*

    Raising is useful: a model may notice a call is more consequential than its
    table entry suggests. Lowering would turn an estimate into a permission, which
    is the one thing `§7.12` forbids.
    """
    assert R.raise_to("read_only", "write_workbook") == "write_workbook"
    assert R.raise_to("write_workbook", "read_only") == "write_workbook"
    assert R.raise_to("high_cost", "publish_global_knowledge") == \
        "publish_global_knowledge"


def test_an_unknown_class_is_refused_in_either_position():
    with pytest.raises(ValueError):
        R.raise_to("read_only", "probably_fine")
    with pytest.raises(ValueError):
        R.raise_to("probably_fine", "read_only")


def test_the_class_nothing_reaches_is_reported_rather_than_trimmed():
    """`publish_global_knowledge` is in `§7.12`'s list and no tool can be classified
    into it, because nothing promotes a fact to `approved_global` — `DOC 02 §10`
    makes that a person's action and `DOC 18 §9` makes it never autonomous.

    Kept in the vocabulary on purpose: the day a promotion tool is added it must be
    impossible for it to arrive classified as a read.
    """
    assert R.unreachable_classes() == ("publish_global_knowledge",)
    assert "publish_global_knowledge" in R.RISK_CLASSES


def test_the_module_offers_no_way_to_authorize_anything():
    """The shape of `cognition/risk.py`, asserted rather than described.

    Ownership, `fs_policy`, plan mode, the schemas and the write allowlists decide
    whether a call may happen. A second opinion living next door is how a caller
    ends up consulting the wrong one — so the one function shaped like an
    authorization refuses by construction.
    """
    with pytest.raises(NotImplementedError) as excinfo:
        R.confirmation_required("evaluate_change")
    assert "not authorization" in str(excinfo.value)

    import inspect
    returning = [name for name, fn in inspect.getmembers(R, inspect.isfunction)
                 if fn.__module__ == R.__name__
                 and inspect.signature(fn).return_annotation is bool]
    assert returning == [], (
        f"{returning} return a bool from the risk module, which is the shape of a "
        "permission — `§7.12` keeps that decision deterministic and elsewhere")


# ── the wiring, and what it must not do ────────────────────────────────────


def test_the_checkpoint_shadows_the_intervention_and_discards_it():
    import ast
    import inspect

    fn = ast.parse(inspect.getsource(S._shadow_intervention).strip()).body[0]
    assert getattr(fn.returns, "value", None) is None
    assert not any(isinstance(n, ast.Return) and n.value is not None
                   for n in ast.walk(fn))
    assert not [n for n in ast.walk(fn)
                if isinstance(n, ast.Assign)
                and isinstance(n.value, ast.Call)
                and getattr(n.value.func, "id", "") == "shadow_turn"], (
        "the shadow's result is assigned, so a checkpoint could consult it")


def test_the_checkpoint_actually_calls_the_shadow(monkeypatch):
    """Asserted as behaviour. A wiring guard checked by grep passes on a dead
    function — J3 and J4 each learned that the hard way."""
    seen: list[str] = []
    monkeypatch.setattr(S, "_shadow_intervention",
                        lambda observation, *, job_id: seen.append(job_id))
    S.supervise(job_id="j-call", trigger="after_n_minutes",
                observation=_observation())
    assert seen == ["j-call"]


def test_a_broken_shadow_never_stops_a_worker(monkeypatch):
    """The strongest of the five shadow constraints: this one runs on a worker's
    path, so a failure here would end a job somebody is waiting for."""
    from app import decision_models as DM

    monkeypatch.setattr(DM, "shadow_turn",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError("down")))
    state = S.supervise(job_id="j-safe", trigger="after_n_minutes",
                        observation=_observation())
    assert state.applied == []


def test_the_rule_still_fires_with_the_shadow_in_place():
    """The shadow must not displace `DOC 11 §10`. A directive is still queued."""
    S.supervise(job_id="j-rule", trigger="after_n_minutes",
                observation=_observation(sources_seen=6))
    rows = S.interventions("j-rule")
    assert rows and rows[0]["intervention"] == "REDIRECT"
    assert rows[0]["rule"] == "no_primary_source"


# ── the contract, unchanged ────────────────────────────────────────────────


@pytest.mark.parametrize("decision_id", J5)
def test_nothing_in_j5_is_permitted_to_act(decision_id):
    assert not policy(decision_id).can_act_automatically
    assert acting_policies() == ()


@pytest.mark.parametrize("decision_id", J5)
def test_each_j5_decision_names_a_rule_that_resolves(decision_id):
    import importlib

    module_path, _, attribute = RULES[decision_id].rpartition(".")
    assert callable(getattr(importlib.import_module(module_path), attribute))


def test_the_projected_observation_is_enough_to_rebuild_the_rules_answer():
    """The projector's point, working backwards.

    `supervisor.decide` needs an `Observation`; the projection is seven scalars.
    The rule adapter rebuilds one from exactly those, so if the seven were not
    enough this would not be constructible — and the policy would be wrong.
    """
    rule = policy("supervisor.intervention")
    state = {"objective": "find a window", "repeated_call": False,
             "seconds_left": 30.0, "expensive_calls_left": 3,
             "contradictions": 0, "primary_sources": 0, "sources_seen": 0}
    assert set(state) == set(rule.required_features)
    batch = RuleDecisionModel().evaluate(
        state, [ChoiceQuestion("supervisor.intervention", rule.allowed_options)])
    assert batch.answers[0].value == "ADD_CHECK"


def test_all_nine_benchmark_families_are_now_used():
    """The check that tracked the phase boundary through three moves, at its end."""
    from app.decision_models.policies import BENCHMARK_FAMILIES

    used = {p.benchmark_slice.split(".")[0] for p in POLICIES} - {"unmapped"}
    assert used == set(BENCHMARK_FAMILIES)
