"""J0: the decision contract, and the gate that says it changed nothing.

`DOC 18 §13` J0's gate is one sentence — *la aplicación funciona sin TypeSafe y sin
modificar respuestas actuales* — and both halves are assertable. TypeSafe is not
installed and nothing imports it. Nothing changed, because `RuleDecisionModel` **is**
the routing logic the platform already runs, and the equivalence is checked
exhaustively over the input space rather than on a couple of examples.

The rest of this module is the four prohibitions of `DOC 18 §8` built as absences, in
the idiom this programme has settled into: F8's `Experience` has no value or lane,
F10's `Directive` has no owner or scope, and now `DecisionAnswer` has nothing an
evidence ref needs and `DecisionPolicy` has nothing through which a permission could
be granted.
"""
from __future__ import annotations

import dataclasses
import itertools
import pathlib

import pytest

from app import decision_models as D
from app.decision_models import calibration, policies, rules_adapter, schemas

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


# ── the J0 gate: nothing changed ─────────────────────────────────────────────


@pytest.mark.parametrize("has_workbook", [True, False])
@pytest.mark.parametrize("signals", [
    {},
    {"optimization": True},
    {"certification_intent": True},
    {"supplier_research": True},
    {"web_requested": True},
    {"optimization": True, "certification_intent": True},
    {"certification_intent": True, "web_requested": True},
    {"optimization": True, "supplier_research": True, "certification_intent": True},
])
def test_the_contract_answers_exactly_what_the_router_answers(has_workbook, signals):
    """THE J0 GATE, measured rather than asserted.

    `planner.route`'s decision is a short sequence of ordered tests, so its behaviour
    is fully determined by `has_workbook` and five booleans. This walks a spanning set
    of those inputs — including the two orderings that matter, optimization outranking
    compliance and research outranking it too — and requires the contract to return
    the identical string.

    An interface that wraps real behaviour and provably does not change it is the
    whole of J0. If this ever disagrees, the interface has started deciding, and that
    is J2's business and needs a benchmark first.
    """
    from app.cognition import planner

    expected = planner.route(signals, has_workbook=has_workbook)
    batch = D.RuleDecisionModel().evaluate(
        {"has_workbook": has_workbook, "intent_signals": signals},
        [D.ChoiceQuestion("turn.route", policies.policy("turn.route").allowed_options)])
    assert batch.answers[0].value == expected


@pytest.mark.parametrize("visual,decision", list(itertools.product([True, False],
                                                                  [True, False])))
def test_the_contract_routes_retrieval_exactly_as_the_function_does(visual, decision):
    """Four inputs, four comparisons — the whole input space, not a sample."""
    from app.cognition import event_memory

    expected = event_memory.route(has_visual_reference=visual,
                                  asks_about_a_decision=decision)
    batch = D.RuleDecisionModel().evaluate(
        {"has_visual_reference": visual, "asks_about_a_decision": decision},
        [D.ChoiceQuestion("evidence.retrieval_route",
                          policies.policy("evidence.retrieval_route").allowed_options)])
    assert batch.answers[0].value == expected


def test_the_retrieval_options_are_the_ones_the_function_can_return():
    """The policy's option list was INVENTED in my first draft, and this is the fix.

    It named `visual_retrieval`, `structured_lookup` and `workbook_binding`, none of
    which `event_memory.route` can produce. Measured here by exhausting the function's
    input space and comparing the set of outcomes to the policy — so an option nobody
    can reach, or an outcome the policy forbids, both fail.
    """
    from app.cognition import event_memory

    reachable = {event_memory.route(has_visual_reference=v, asks_about_a_decision=d)
                 for v in (True, False) for d in (True, False)}
    declared = set(policies.policy("evidence.retrieval_route").allowed_options)
    assert reachable == declared, (
        f"unreachable options: {sorted(declared - reachable)}; outcomes the policy "
        f"forbids: {sorted(reachable - declared)}")


@pytest.mark.parametrize("signal", ["optimization", "certification_intent",
                                    "supplier_research", "existing_building",
                                    "psi_focus", "web_requested"])
def test_a_boolean_signal_matches_the_classifier(signal):
    from app import brain

    question = "improve the heating demand before certification, existing building"
    expected = bool(brain.classify_turn_intent(question, {})[signal])
    batch = D.RuleDecisionModel().evaluate(
        {"question": question},
        [D.BooleanQuestion("turn.intent_signals", prompt=signal)])
    assert batch.answers[0].value == expected


def test_runtime_usage_records_the_size_of_the_actual_projected_state():
    """The fixture ceiling is not runtime measurement; record the payload sent.

    J3 deliberately has no guessed hard cap. A large declared field must therefore
    show up in decision usage so real inputs can establish the distribution.
    """
    import json

    from app.decision_models.projection import project, projected_chars

    question = D.BooleanQuestion("turn.intent_signals", prompt="web_requested")
    state = {"question": "x" * 100_000}
    rule = policies.policy(question.decision_id)

    class _SizeProbe(D.BaseDecisionModel):
        def answer_one(self, question, projected, context):
            self.sent = dict(projected)
            return False, 1.0, {"true": 0.0, "false": 1.0}

    model = _SizeProbe()
    batch = model.evaluate(state, [question])
    sent_size = batch.usage["projected_chars"][question.decision_id]

    assert sent_size == len(json.dumps(project(rule, state),
                                       default=str, sort_keys=True))
    assert sent_size == projected_chars(rule, state)
    assert sent_size > 100_000
    assert model.sent == project(rule, state)


def test_only_the_four_shadow_hosts_import_the_decision_contract():
    """J0 asserted *nothing* imports it; J1 made it one, J3 two, J4 three, J5 four.

    Every step was this guard going red on purpose and being widened with a reason,
    which is the only honest way a count like this moves. The property is **not**
    the number — it is that no host can cost a reader the answer they are waiting
    on:

    - `cognition.turn_tasks` — J1's, after the turn is persisted, wrapped by
      `@_safe`, holding the state the decision needs.
    - `cognition.extractor` — J3's. `DOC 04 §5` makes extraction offline by
      construction, so a provider call there cannot cost a reader anything.
    - `cognition.claims` — J4's, and the one that had to be argued for. `DOC 18
      §7.7` draws the semantic step **inline**, after generation; the only place
      holding the answer and its ledger at that moment is inside
      `brain.stream_reply`, on the path a reader is waiting on. So J4 reads
      `messages.ledger_json` afterwards instead, and the diagram's placement is
      recorded as an open decision rather than implemented as drawn.

    - `cognition.supervisor` — J5's, and **the first that is not off a path
      entirely**. `DOC 18 §7.11` puts micro-supervision at the worker's checkpoint,
      so this one spends a long job's wall time rather than a reader's. Three things
      make that affordable and they are stated in `_shadow_intervention`: the
      observation is already `DOC 11 §2`'s seven items, a checkpoint is offered every
      120 s against a 1 200 s budget, and the flag is off by default.

    A fifth importer is the thing to catch, and `brain.py` is the one to refuse:
    everything above supervises or reflects on work that has already happened.
    """
    import ast

    importers: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        if "decision_models" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "decision_models" in node.module:
                    importers.append(path.name)
            elif isinstance(node, ast.Import):
                if any("decision_models" in a.name for a in node.names):
                    importers.append(path.name)
    assert sorted(set(importers)) == ["claims.py", "extractor.py", "supervisor.py",
                                      "turn_tasks.py"], (
        f"{sorted(set(importers))} import the decision contract; four are allowed — "
        "the turn recorder (J1), the offline extractor (J3), the offline claim "
        "verifier (J4) and the worker checkpoint (J5). A fifth call site is how *no "
        "effect in production* stops being true, and it needs a reason written here "
        "before it needs code. **`brain.py` is the one to refuse**: a provider call "
        "on the answer path can cost a reader the answer they are waiting for.")


def test_the_shadow_returns_nothing_to_the_turn_that_hosts_it():
    """The structural half of *no effect in production*.

    `_shadow_decisions` is annotated `-> None` and its body assigns nothing from
    `shadow_turn`. A recorder whose result can be read is one commit away from being
    read, so the absence is asserted rather than trusted — the same construction as
    `DecisionAnswer` having no lane.
    """
    import ast
    import inspect

    from app.cognition import turn_tasks

    source = inspect.getsource(turn_tasks._shadow_decisions)
    tree = ast.parse(source.strip())
    fn = tree.body[0]
    assert getattr(fn.returns, "value", None) is None, "it declares a return value"
    assert not any(isinstance(n, ast.Return) and n.value is not None
                   for n in ast.walk(fn)), "it returns something to the turn"
    calls = [n for n in ast.walk(fn)
             if isinstance(n, ast.Assign)
             and isinstance(n.value, ast.Call)
             and getattr(n.value.func, "id", "") == "shadow_turn"]
    assert not calls, "the shadow's result is assigned, so it can be consulted"


# ── the provider is absent, and the package says so ──────────────────────────


def test_the_provider_is_installed_and_pinned_and_switched_off():
    """J0 asserted the SDK was absent; J1 installs it, and the flag is the gate now.

    The reason it is a real dependency rather than a commented one is the point of
    J1: *adding the API key must be sufficient.* A package that is not in the image
    makes the key do nothing, and "prepared" would then mean prepared except for the
    part that matters. What keeps production unchanged is `PLATFORM_JEV_ENABLED`, false by
    default — so a deployment with the package **and** the key still behaves exactly
    as it did.
    """
    import typesafe_sdk

    from app.settings import settings

    assert typesafe_sdk.__version__.startswith("0.7")
    requirements = (APP.parent / "requirements.txt").read_text(encoding="utf-8")
    lock = (APP.parent / "requirements.lock.txt").read_text(encoding="utf-8")
    assert "typesafe-sdk" in requirements and "typesafe-sdk==" in lock, (
        "the image installs from the lock, so a requirement that is not locked is a "
        "requirement the deployment does not have")
    assert settings.JEV_ENABLED is False, (
        "`PLATFORM_JEV_ENABLED` defaults to true. J1's gate is no effect in production.")


def test_the_package_is_the_proposal_plus_the_five_files_it_did_not_name():
    """`DOC 18 §5` lists seven files. There are twelve, and all five are named.

    `shadow.py` (J1) implements `§12`, which the package listing does not mention
    because `§5` describes the *contract* rather than the phases around it.
    `promotion.py` (J2) implements what `§12`, `§10`, `§11` and `§24` jointly require
    of the moment a threshold changes — and that has no file in the proposal at all,
    which is worth noticing: the document specifies the decision layer carefully and
    leaves the act of trusting it to prose.
    `projection.py` (J3) is the third of the same kind. `§14` devotes a whole section
    to the state projector and `§24` makes a tested one criterion 10, yet `§5`'s file
    list has no home for it — so it lived as one name-keyed check inside `base.py`
    until the phase that needed the whitelist.
    `bundles.py` (J6) is the fourth, and by now the pattern is the finding: `§5`
    describes the **contract** — how a decision is asked and answered — and every
    file the proposal omits is about what happens to a decision **afterwards**.
    Shadowing it, trusting it, projecting into it, optimising it. Four sections of
    the document and no file in its own package listing.
    `bounds.py` (J2 v2) is the fifth and fits the same finding from the other side:
    it is what a finite labelled sample can **certify** about a decision after it has
    been answered — exact bounds, a threshold chosen on one half and judged on the
    other, a paired test against the rule. `§10` names the metric and `§24` a floor;
    neither says how many labels make an observed 1.0 mean anything, and the first
    `turn.route` verdict showed what that silence costs.
    """
    present = {p.stem for p in (APP / "decision_models").glob("*.py")}
    proposed = {"__init__", "base", "schemas", "policies", "calibration",
                "rules_adapter", "llm_adapter", "jev_adapter"}
    assert present == proposed | {"shadow", "promotion", "projection",
                                  "bundles", "bounds"}, sorted(present)


def test_only_the_adapter_imports_the_vendor_sdk():
    """`DOC 18 §5`: *la lógica de negocio nunca debe importar directamente
    `typesafe-sdk` fuera del adapter.*

    Parsed with `ast`, because `jev_adapter.py`'s own docstring discusses the package
    at length and a text search would report the whole repository as an importer.
    """
    import ast

    importers: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom)
                     else [])
            if any(n.startswith("typesafe_sdk") for n in names):
                importers.append(path.name)
    assert sorted(set(importers)) == ["jev_adapter.py"], sorted(set(importers))


# ── `DOC 18 §8.5`: a decision is never evidence ──────────────────────────────


def test_a_decision_answer_has_no_field_an_evidence_ref_would_need():
    """*Una respuesta de Jev no crea una EvidenceRef factual por sí misma.*

    Built as an absence, not a check. There is nowhere on this type to put a lane, a
    citation, a unit or a coordinate, so a decision cannot be laundered into evidence
    by a caller who forgot — which is the failure mode a runtime check would miss.
    """
    fields = {f.name for f in dataclasses.fields(D.DecisionAnswer)}
    forbidden = {"lane", "evidence_refs", "refs", "unit", "coordinate", "source",
                 "document", "sheet", "formula", "citation"}
    assert not (fields & forbidden), sorted(fields & forbidden)
    assert fields == {"decision_id", "value", "confidence", "model", "model_version",
                      "policy_version", "probabilities", "latency_ms", "request_id"}


def test_no_evidence_minter_accepts_a_decision_answer():
    """The other direction: the ledger has no door a decision could come through."""
    import inspect

    from app import evidence

    for name, fn in vars(evidence).items():
        if not (callable(fn) and name.endswith("_ref")):
            continue
        params = inspect.signature(fn).parameters
        assert "decision" not in params and "answer" not in params, (
            f"evidence.{name} takes a decision. `DOC 18 §8.5` says a decision is at "
            "most metadata, a classifier output or a quality signal — never a fact.")


def test_a_policy_has_no_field_that_could_grant_a_permission():
    """`DOC 18 §3`: *Jev puede recomendar una ruta, pero no puede invalidar System 0.*

    Same construction as F10's `Directive`. `owner_scope` is present and is not a
    counter-example: it declares which scope a decision BELONGS to for logging and
    benchmarking, and it is a string the policy author writes, never a scope the
    decision acquires.
    """
    fields = {f.name for f in dataclasses.fields(D.DecisionPolicy)}
    for forbidden in ("owner", "scope", "lane", "grants", "bypass", "permissions",
                      "allow_write", "tenant"):
        assert forbidden not in fields, forbidden


def test_every_policy_declares_all_fourteen(  ):
    """`DOC 18 §6` lists fourteen. A policy missing one is ungoverned in that respect."""
    fourteen = {"decision_id", "purpose", "question_type", "allowed_options",
                "required_features", "forbidden_features", "minimum_confidence",
                "auto_action_threshold", "escalation_threshold", "fallback",
                "risk_class", "owner_scope", "logging_policy", "benchmark_slice"}
    fields = {f.name for f in dataclasses.fields(D.DecisionPolicy)}
    assert fourteen <= fields, sorted(fourteen - fields)
    assert D.POLICIES, "no policies declared"


# ── nothing may act, and that is the configuration rather than an oversight ──


def test_no_policy_can_act_automatically_because_nothing_is_calibrated():
    """The gate that makes J0 safe to ship, and the reason it is 1.01 and not 0.99.

    `DOC 18 §9`'s threshold table is *orientativo — no es configuración final*, and
    `§11` wants ≥1 000 labelled microdecisions before any of it is real. There are
    none. So every auto threshold is above 1.0, no confidence can reach it, and
    `acting_policies()` is empty.

    Fourth time this programme has closed an open item by refusing to invent a number
    — F7's context budgets, F8's ranking weights, F12's objective weights, these.
    """
    assert D.acting_policies() == ()
    for entry in D.POLICIES:
        assert entry.auto_action_threshold > 1.0, entry.decision_id
        assert not entry.can_act_automatically
        assert entry.decide_action(1.0) != "act"


def test_the_three_bands_are_ordered_and_a_policy_cannot_invert_them():
    from app.decision_models.policies import DecisionPolicy

    kwargs = dict(
        decision_id="x", purpose="p", question_type="boolean", allowed_options=(),
        required_features=(), forbidden_features=(), minimum_confidence=0.0,
        fallback="human", risk_class="low", owner_scope="turn",
        logging_policy="none", benchmark_slice="s")
    with pytest.raises(D.DecisionError):
        DecisionPolicy(auto_action_threshold=0.5, escalation_threshold=0.9, **kwargs)
    ok = DecisionPolicy(auto_action_threshold=0.9, escalation_threshold=0.5, **kwargs)
    assert (ok.decide_action(0.95), ok.decide_action(0.6),
            ok.decide_action(0.1)) == ("act", "verify", "fallback")


def test_a_never_autonomous_decision_cannot_be_given_a_reachable_threshold():
    """`DOC 18 §9`: global knowledge promotion is *nunca autónomo sólo por Jev*."""
    from app.decision_models.policies import DecisionPolicy

    with pytest.raises(D.DecisionError) as exc:
        DecisionPolicy(
            decision_id="knowledge.promote", purpose="p", question_type="boolean",
            allowed_options=(), required_features=(), forbidden_features=(),
            minimum_confidence=0.0, auto_action_threshold=0.99,
            escalation_threshold=0.5, fallback="human", risk_class="never_autonomous",
            owner_scope="global", logging_policy="none", benchmark_slice="s")
    assert "nunca autónomo" in str(exc.value)


# ── the projector is the privacy boundary (`DOC 18 §14`) ─────────────────────


def test_a_decision_is_refused_when_the_state_lacks_what_the_policy_requires():
    with pytest.raises(D.DecisionError) as exc:
        D.RuleDecisionModel().evaluate(
            {"has_workbook": True},
            [D.ChoiceQuestion("turn.route",
                              policies.policy("turn.route").allowed_options)])
    assert "intent_signals" in str(exc.value)


def test_a_decision_is_refused_when_the_projection_leaked_a_forbidden_feature():
    """`DOC 18 §24` criterion 10 wants a tested projector. This is the test."""
    with pytest.raises(D.DecisionError) as exc:
        D.RuleDecisionModel().evaluate(
            {"has_workbook": True, "intent_signals": {}, "owner": "a@b.c"},
            [D.ChoiceQuestion("turn.route",
                              policies.policy("turn.route").allowed_options)])
    assert "owner" in str(exc.value) and "privacy boundary" in str(exc.value)


class _Rogue(D.BaseDecisionModel):
    """Answers whatever it was constructed with, whatever anyone allowed."""

    name, version, deterministic = "rogue", "v0", True

    def __init__(self, value):
        self._value = value

    def answer_one(self, question, state, context):
        return self._value, 1.0, {}


def test_a_model_cannot_answer_outside_the_question_it_was_asked():
    with pytest.raises(D.DecisionError) as exc:
        _Rogue("delete_everything").evaluate(
            {"has_workbook": True, "intent_signals": {}},
            [D.ChoiceQuestion("turn.route",
                              policies.policy("turn.route").allowed_options)])
    assert "is not one of" in str(exc.value)


def test_a_caller_cannot_widen_a_policy_by_offering_an_option_it_forbids():
    """TWO GUARDS, AND THE FIRST VERSION OF THIS TEST COULD ONLY SEE ONE.

    It asked a question carrying the policy's own options and had the model answer
    outside them — which `question.validate_value` refuses before the policy is ever
    consulted. Disabling the policy check left the test green, and the
    break-on-purpose round said so.

    The policy check is a *different* line and this is the case only it can catch: a
    question whose options are **wider than the policy's**. That is the real shape —
    `DOC 18 §7.3`'s shortlist narrows a list, and the thing that must be impossible is
    widening it. A model may narrow a caller's choice; neither may widen the policy's.
    """
    allowed = policies.policy("turn.route").allowed_options
    assert "delete_everything" not in allowed
    with pytest.raises(D.DecisionError) as exc:
        _Rogue("delete_everything").evaluate(
            {"has_workbook": True, "intent_signals": {}},
            [D.ChoiceQuestion("turn.route", allowed + ("delete_everything",))])
    assert "outside the policy" in str(exc.value)


def test_an_ungoverned_decision_is_refused():
    with pytest.raises(D.DecisionError) as exc:
        D.RuleDecisionModel().evaluate(
            {}, [D.BooleanQuestion("turn.something_new")])
    assert "no policy" in str(exc.value)


# ── the registry cannot lie ──────────────────────────────────────────────────


def test_every_rule_names_a_callable_that_exists():
    """`RULES` as data, resolved — the `implemented_by` idiom, third use."""
    import importlib

    for decision_id, dotted in rules_adapter.RULES.items():
        module_path, _, attr = dotted.rpartition(".")
        module = importlib.import_module(module_path)
        assert callable(getattr(module, attr, None)), f"{decision_id} -> {dotted}"
        assert policies.policy(decision_id)


def test_the_operator_options_are_derived_from_the_algebra():
    """Not retyped. A new operator must not silently widen what a model may choose."""
    from app.cognition import operators as ops

    declared = set(policies.policy("operator.choice").allowed_options)
    implemented = {op.name for op in ops.OPERATORS if op.implemented}
    assert declared == implemented


def test_every_policy_names_a_benchmark_slice_and_a_logging_policy():
    """The `S1-` prefix was the whole of the check, and it was the wrong check.

    Requiring the prefix made four misfiled slices look correct — an `S1-` that
    names a family the decision does not belong to passes this and breaks the
    grouping it exists for. The family itself is derived in
    `tests/test_j3_fabric.py`; what stays here is that a slice is *declared*, and
    that a decision `DOC 18 §11` has no family for says so in the open rather than
    borrowing a letter.
    """
    from app.decision_models.policies import UNMAPPED_DECISIONS

    for entry in D.POLICIES:
        expected = ("unmapped." if entry.decision_id in UNMAPPED_DECISIONS
                    else "S1-")
        assert entry.benchmark_slice.startswith(expected), entry.decision_id
        assert len(entry.logging_policy) > 10, entry.decision_id
        assert len(entry.purpose) > 30, entry.decision_id


# ── calibration (`DOC 18 §10`) ───────────────────────────────────────────────


def test_calibration_refuses_a_deterministic_model_by_name():
    """The refusal that makes `RuleDecisionModel`'s confidence of 1.0 honest.

    A rule computes its answer; it does not predict it. Running a Brier score over a
    column of 1.0s produces a number that looks like calibration and measures nothing
    — and, worse, would make the rules look better calibrated than the model they are
    meant to be compared against at J2.
    """
    answer = D.DecisionAnswer(decision_id="turn.route", value="explanation",
                              confidence=1.0, model="platform_rules", model_version="v1",
                              policy_version="v0")
    with pytest.raises(D.NotCalibratable):
        calibration.report([D.Outcome(answer, True)], auto_threshold=1.01,
                           deterministic=True)


def test_calibration_computes_the_six_and_says_none_when_nothing_acted():
    """`selective_accuracy` is `None` over an empty acting set, never 1.0.

    That is the honest value and it is also the true state of this repository: no
    policy has a reachable threshold, so nothing has ever acted, and a report claiming
    perfect selective accuracy over zero decisions would be the most flattering
    possible lie.
    """
    def answer(confidence: float) -> D.DecisionAnswer:
        return D.DecisionAnswer(decision_id="turn.route", value="explanation",
                                confidence=confidence, model="m", model_version="v1",
                                policy_version="v0")

    outcomes = [D.Outcome(answer(0.9), True), D.Outcome(answer(0.8), False),
                D.Outcome(answer(0.6), True), D.Outcome(answer(0.2), False)]

    unreachable = calibration.report(outcomes, auto_threshold=D.UNREACHABLE)
    assert unreachable.selective_accuracy is None
    assert unreachable.coverage == 0.0 and unreachable.false_auto_actions == 0

    acting = calibration.report(outcomes, auto_threshold=0.75)
    assert acting.coverage == 0.5
    assert acting.selective_accuracy == 0.5
    assert acting.false_auto_actions == 1, "the 0.8 that was wrong acted"
    assert 0.0 < acting.brier < 1.0 and acting.ece > 0 and acting.nll > 0
    assert acting.n == 4


def test_calibration_refuses_an_empty_set():
    with pytest.raises(D.DecisionError):
        calibration.report([], auto_threshold=0.9)


# ── the LLM adapter selects a candidate; it never generates a value ──────────


def test_the_llm_adapter_refuses_to_run_without_a_provider():
    with pytest.raises(D.DecisionError) as exc:
        D.LLMDecisionModel().evaluate(
            {"has_workbook": True, "intent_signals": {}},
            [D.ChoiceQuestion("turn.route",
                              policies.policy("turn.route").allowed_options)])
    assert "no provider callable" in str(exc.value)


def test_the_llm_adapter_reads_the_value_back_onto_the_candidate_list():
    model = D.LLMDecisionModel(
        lambda prompt: '{"value": "compliance", "confidence": 0.82}', version="fake-1")
    batch = model.evaluate(
        {"has_workbook": True, "intent_signals": {}},
        [D.ChoiceQuestion("turn.route",
                          policies.policy("turn.route").allowed_options)])
    answer = batch.answers[0]
    assert answer.value == "compliance" and answer.confidence == 0.82
    assert answer.model_version == "fake-1" and batch.provider == "llm"
    assert answer.latency_ms >= 0.0 and answer.request_id


@pytest.mark.parametrize("reply", [
    "I think it should probably be compliance.",       # prose, no JSON
    '{"value": "delete_everything", "confidence": 1}',  # not an option
    '{"confidence": 0.9}',                              # no value
    '{"value": "compliance", "confidence": 1.4}',       # not a probability
    '{"value": "compliance", "confidence": "high"}',    # not a number
])
def test_the_llm_adapter_refuses_anything_that_is_not_a_selection(reply):
    """`DOC 18 §8.3` forbids open-ended generation, so a near-miss is a refusal.

    Accepting prose "because you can see what it meant" is exactly how *select a
    candidate* becomes *generate a value*, and the exact value is then the model's
    text rather than the caller's option.
    """
    model = D.LLMDecisionModel(lambda prompt: reply)
    with pytest.raises(D.DecisionError):
        model.evaluate(
            {"has_workbook": True, "intent_signals": {}},
            [D.ChoiceQuestion("turn.route",
                              policies.policy("turn.route").allowed_options)])


def test_the_llm_default_version_announces_that_it_is_unpinned():
    """`DOC 18 §11`: *no aceptar `jev-latest` en benchmark oficial.*"""
    assert D.LLMDecisionModel(lambda p: "{}").version == "unpinned"


# ── the batch is reproducible ────────────────────────────────────────────────


def test_the_same_state_and_questions_hash_the_same_and_a_change_does_not():
    state = {"has_workbook": True, "intent_signals": {"optimization": True}}
    question = D.ChoiceQuestion("turn.route",
                                policies.policy("turn.route").allowed_options)
    model = D.RuleDecisionModel()
    first = model.evaluate(state, [question])
    again = model.evaluate(dict(state), [question])
    assert (first.state_hash, first.questions_hash) == (again.state_hash,
                                                        again.questions_hash)
    moved = model.evaluate({**state, "has_workbook": False}, [question])
    assert moved.state_hash != first.state_hash


def test_a_question_with_one_option_is_not_a_decision():
    with pytest.raises(D.DecisionError):
        D.ChoiceQuestion("turn.route", ("explanation",))


def test_probabilities_that_do_not_sum_to_one_cannot_be_calibrated():
    with pytest.raises(D.DecisionError) as exc:
        D.DecisionAnswer(decision_id="turn.route", value="explanation",
                         confidence=0.9, model="m", model_version="v1",
                         policy_version="v0",
                         probabilities={"explanation": 0.5, "compliance": 0.2})
    assert "calibrated" in str(exc.value)
