"""J3 — `DOC 18 §13`: retrieval, research, Brain C ingestion, Brain D triage, context.

WHAT J3 IS, GIVEN THAT ITS GATE CANNOT BE RUN HERE

The gate is *mejora verificable en los benchmarks Retrieval, Research, Temporal y
Memory*. Four measurements, and every one of them needs the key and real traffic.
So J3 does not switch five decisions on. It declares them, and the thing worth
checking here is that **each one describes a rule this platform already runs** rather
than a rule somebody would like it to run — because a policy whose deterministic
fallback does not exist is a policy that fails open on the day the provider does.

THE TWO ASYMMETRIES WORTH READING

`context.keep_class` allows three classes and the rule reaches **two**. That gap is
not an omission; it is the measurable value of the decision, and a fake third branch
would hide it.

`temporal.contradiction_cause` allows four causes and `DOC 02 §9` lists five. The
missing one is `TEMPORAL_UPDATE`, which is the conflation that document warns
against. It is derived out rather than typed out, and the exhaustion below proves the
derivation matches the classifier instead of trusting that it does.
"""
from __future__ import annotations

import itertools

import pytest

from app.cognition import experience as X
from app.cognition import extractor as E
from app.cognition import task_graph as G
from app.cognition import temporal, turn_tasks
from app.decision_models import (POLICIES, RULES, DecisionError,
                                 RuleDecisionModel, acting_policies, policy)
from app.decision_models import rules_adapter as RA
from app.decision_models.schemas import BooleanQuestion, ChoiceQuestion

J3 = ("retrieval.passage_support", "research.deep_read",
      "temporal.contradiction_cause", "experience.deep_reflection",
      "context.keep_class")

OWNER = "alvaro@example.com"


@pytest.fixture(autouse=True)
def _stores():
    G.init_db()
    X.init_db()
    return None


# ── every one of the five has a rule, and the rule resolves ────────────────


@pytest.mark.parametrize("decision_id", J3)
def test_each_j3_decision_names_a_rule_that_exists(decision_id):
    """`DOC 18 §20`'s fallback chain starts at a deterministic rule.

    Resolved by import rather than matched as a string: a rule that moved must fail
    here and not on the day the provider is unreachable.
    """
    import importlib

    assert decision_id in RULES, f"{decision_id} has no rule"
    module_path, _, attribute = RULES[decision_id].rpartition(".")
    module = importlib.import_module(module_path)
    assert callable(getattr(module, attribute)), RULES[decision_id]


@pytest.mark.parametrize("decision_id", J3)
def test_nothing_in_j3_is_permitted_to_act(decision_id):
    """J3 is declared, not switched on — its gate is four measurements away."""
    assert not policy(decision_id).can_act_automatically
    assert acting_policies() == ()


def test_only_the_offline_triage_reaches_production():
    """The honest statement of what this phase changed: nothing an answer can see.

    One of the five has a caller — `extractor._shadow_triage`, which runs offline
    and returns nothing — and the wiring rule this plan carries is that a phase
    without a real caller is a half-feature. The other **four** have none, because
    each would need its own call site in a path an answer runs through, and none of
    them can produce a number until the key exists.

    Asserted from the other side, over the whole of `app/`, so wiring one of these
    into a live path cannot happen quietly — it has to come with a measurement and
    a red test here first.

    PARSED, NOT SEARCHED. The first version matched text and reported `temporal.py`
    as a caller, because its own docstring explains why the contradiction classifier
    was split *for* `temporal.contradiction_cause`. That is the eighth prose match of
    this programme, and the lesson has not changed: a decision id is asked by being
    a **string literal** passed to a question, and a mention in prose is a mention.
    """
    import ast
    import pathlib

    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    callers: dict[str, list[str]] = {}
    for path in sorted(app.rglob("*.py")):
        if path.parent.name == "decision_models":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        literals = {n.value for n in ast.walk(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        for decision_id in J3:
            if decision_id in literals:
                callers.setdefault(decision_id, []).append(path.name)
    assert callers == {"experience.deep_reflection": ["extractor.py"]}, (
        f"{callers} — a J3 decision reached production beyond the offline triage. "
        "Its gate is *mejora verificable* in four benchmark families and none of "
        "them has been run.")


# ── §7.9: the causes, exhausted rather than trusted ────────────────────────


def test_the_allowed_causes_are_exactly_the_ones_the_classifier_can_return():
    """Sixteen inputs, four outputs, and `DOC 02 §9`'s fifth cause never appears.

    `allowed_options` is derived by filtering `TEMPORAL_UPDATE` out, which is a claim
    about the classifier made in a different file. This exhausts the classifier and
    compares, so the derivation is checked rather than asserted — the same move J0
    made after inventing three options `event_memory.route` could not return.
    """
    reachable = {temporal.contradiction_cause(
        same_scope=a, subject_ambiguous=b, same_authority_class=c, both_numeric=d)
        for a, b, c, d in itertools.product((True, False), repeat=4)}
    assert reachable == set(policy("temporal.contradiction_cause").allowed_options)
    assert "TEMPORAL_UPDATE" not in reachable, (
        "`DOC 02 §9` warns against calling a later value replacing an earlier one a "
        "contradiction; it is a supersession, and the classifier must not emit it")
    assert "TEMPORAL_UPDATE" in temporal.CONTRADICTION_CAUSES, (
        "the cause left the vocabulary, so the filter above now removes nothing and "
        "this test passes for the wrong reason")


def test_the_contradiction_state_cannot_carry_a_facts_contents():
    """`DOC 18 §14` in its strongest form: four booleans and nowhere to put a value."""
    rule = policy("temporal.contradiction_cause")
    assert set(rule.required_features) == {
        "same_scope", "subject_ambiguous", "same_authority_class", "both_numeric"}
    state = {f: True for f in rule.required_features}
    from app.decision_models import project
    assert all(isinstance(v, bool) for v in project(rule, state).values())


def test_the_projection_and_the_row_classifier_agree():
    """`_classify` is now the projector and `contradiction_cause` the judgement.

    Split in this phase, so the two must still agree on a real pair of facts or the
    refactor changed Brain C's behaviour while looking like a tidy-up.
    """
    now = 1_700_000_000.0

    def _fact(value, episode, *, scope="project", authority="manufacturer_primary"):
        return temporal.Fact(
            id="", subject_entity_id="w1", predicate="has_u_value",
            object_value=value, scope=scope, owner=OWNER, project_id="p1",
            authority_class=authority, observed_at=now, valid_from=now,
            source_episode_id=episode)

    a, b = _fact(0.8, "e1"), _fact(0.9, "e2")
    assert temporal._classify(a, b, subject_ambiguous=False) == "NUMERICAL_CONFLICT"
    # And the projection is what carries each distinction: change one row and the
    # cause changes, which is the only way to show `_classify` still reduces rather
    # than ignores.
    assert temporal._classify(a, _fact(0.9, "e2", scope="owner"),
                              subject_ambiguous=False) == "SCOPE_DISAGREEMENT"
    assert temporal._classify(a, _fact(0.9, "e2", authority="forum_community"),
                              subject_ambiguous=False) == "SOURCE_DISAGREEMENT"
    assert temporal.contradiction_cause(
        same_scope=True, subject_ambiguous=False, same_authority_class=True,
        both_numeric=True) == "NUMERICAL_CONFLICT"


# ── §7.10: the triage agrees with the extractor it gates ───────────────────


def _trajectory(steps, conversation="c1") -> str:
    root = turn_tasks.open_turn(conversation_id=conversation, owner=OWNER,
                                message="find a psi supplier")
    for tool, ok, code in steps:
        turn_tasks.record_operation(root, tool=tool, ok=ok,
                                    conversation_id=conversation, owner=OWNER,
                                    refs=("ref-1",) if ok else (), detail=code)
    turn_tasks.close_turn(root, usage={})
    return root


def _features(root: str) -> dict:
    """What a caller would project from a finished trajectory."""
    steps = E.decisions_of(root)
    failures = [s for s in steps if not s.ok and s.tool]
    rescued = any(
        any(later.ok and later.tool and later.tool != step.tool
            for later in steps[steps.index(step) + 1:])
        for step in failures)
    return {"has_failure": bool(failures),
            "recovered_by_a_different_tool": rescued}


@pytest.mark.parametrize("steps,expected", [
    ((("web_search", False, "WEB_DISABLED"),
      ("inspect_thermal_bridges", True, "ok")), True),
    ((("web_search", False, "TOOL_TIMEOUT"), ("web_search", True, "ok")), False),
    ((("web_search", False, "WEB_UNAVAILABLE"),), False),
    ((("read_cell", True, "ok"),), False),
])
def test_the_triage_and_the_extractor_reach_the_same_verdict(steps, expected):
    """`DOC 18 §7.10` reserves deep reflection for a subset — and the subset must be
    the one the extractor would actually find something in.

    Two independent implementations compared over the four trajectory shapes the
    extractor distinguishes: a recovery, a retry, a dead end and a clean turn. The
    triage is a boolean over projected features; `recoveries` walks the graph. If
    the extractor learns to record retries and the triage does not, this goes red,
    which is the coupling that matters.
    """
    root = _trajectory(steps, conversation=f"c-{hash(steps) & 0xffff}")
    found = bool(E.recoveries(root))
    assert found is expected
    assert RA.worth_deep_reflection(**_features(root)) is found


# ── §7.5: the score kind is not decoration ─────────────────────────────────


def test_an_unrecognised_score_kind_does_not_support_anything():
    """The trap the grounding gate was inert on for a year.

    An RRF fused score arrives as a number like any other, and rank-1 of any
    prefetch is exactly 0.5 however irrelevant it is. `rag.py` settled this: an
    unmeasurable score is not evidence of grounding. The same rule holds per passage.
    """
    assert RA.passage_supports(0.5, "rrf") is False
    assert RA.passage_supports(99.0, "") is False


def test_the_two_kinds_are_compared_against_their_own_thresholds():
    from app.settings import settings

    assert RA.passage_supports(settings.RAG_GROUNDED_SCORE, "rerank") is True
    assert RA.passage_supports(settings.RAG_GROUNDED_SCORE - 1.0, "rerank") is False
    assert RA.passage_supports(settings.RAG_GROUNDED_SCORE_COSINE, "cosine") is True
    assert RA.passage_supports(
        settings.RAG_GROUNDED_SCORE_COSINE - 0.1, "cosine") is False


# ── §7.8: three conditions, and each one must matter on its own ────────────


def test_each_deep_read_condition_can_refuse_by_itself():
    """A three-condition rule where one condition is dead is a one-condition rule."""
    import time

    base = dict(source_class="manufacturer_primary", content_state="snippet",
                question_class="SPECIFICATION", retrieved_at=time.time())
    assert RA.worth_deep_reading(**base) is True
    assert RA.worth_deep_reading(**{**base, "content_state": "unavailable"}) is False
    assert RA.worth_deep_reading(**{**base, "source_class": "forum_community"}) is False
    assert RA.worth_deep_reading(**{**base, "retrieved_at": 0.0}) is False


def test_freshness_is_computed_and_never_asked():
    """`DOC 18 §8.1`: dates and time windows stay in code.

    The policy requires the timestamp, not a verdict — so the staleness is computed
    by `research.is_stale` on both paths and a model is never handed a conclusion it
    could disagree with.
    """
    rule = policy("research.deep_read")
    assert "retrieved_at" in rule.required_features
    assert not any("stale" in f or "fresh" in f for f in rule.required_features)


# ── §7.13: the option the rule cannot reach ────────────────────────────────


def test_the_rule_reaches_two_of_the_three_keep_classes():
    """And the third is the reason the decision is worth making at all."""
    options = set(policy("context.keep_class").allowed_options)
    reachable = {RA.keep_class(fitted_budget=v) for v in (True, False)}
    assert reachable == {"useful", "optional"}
    assert options - reachable == {"irrelevant"}, (
        "`irrelevant` is a judgement about meaning rather than size, and nothing in "
        "this platform can currently make it — that gap is the measurable value of "
        "`DOC 18 §7.13` and it must stay visible")


def test_must_keep_is_not_a_class_the_model_can_choose():
    """System 0 owns the never-drop list, so the question never contains those items."""
    assert "must_keep" not in policy("context.keep_class").allowed_options


# ── the twelve still behave as one contract ────────────────────────────────


def test_every_policy_has_a_distinct_benchmark_slice():
    """`DOC 18 §11`'s families are how a gate reads per slice rather than on an
    average, and two decisions sharing a slice make one of them invisible."""
    slices = [p.benchmark_slice for p in POLICIES]
    assert len(set(slices)) == len(slices), sorted(slices)


def test_every_slice_is_filed_under_a_family_the_document_actually_has():
    """The check that found four misfiled slices from J0 and J2.

    `DOC 18 §11` names its nine families — Intent, Agent routing, Tool routing,
    Retrieval, Evidence, Research, Memory, Supervisor, Risk — and the letters had
    been handed out in the order the policies were written instead. `agent.route`
    was under Retrieval, `tool.shortlist` under Research, `operator.choice` under
    Agent routing and `evidence.retrieval_route` under Tool routing. Nothing was
    wrong in a way a test could see, which is exactly why the letters drifted: a
    slice name is a string until somebody groups a benchmark by it.
    """
    from app.decision_models.policies import BENCHMARK_FAMILIES, UNMAPPED_DECISIONS

    for rule in POLICIES:
        prefix = rule.benchmark_slice.split(".")[0]
        if rule.decision_id in UNMAPPED_DECISIONS:
            assert prefix == "unmapped", (
                f"{rule.decision_id} is on the unmapped list and filed under "
                f"{prefix!r}; the point of the list is that it does not hide")
            continue
        assert prefix in BENCHMARK_FAMILIES, (
            f"{rule.decision_id} is filed under {prefix!r}, which is not one of "
            f"`DOC 18 §11`'s families {sorted(BENCHMARK_FAMILIES)}")
        assert prefix != "unmapped"


def test_the_unused_families_are_the_ones_whose_phases_are_not_built():
    """The strongest evidence the mapping is right, and it is not an assertion.

    At J3 three families had no policy — Evidence, Supervisor and Risk — which were
    precisely J4, J5 and `§7.12`. Each drop since has been a phase landing: J4
    filled Evidence, J5 filled Supervisor, and J5 also filled **Risk**, whose
    section `DOC 18 §13` assigns to no phase at all. **All nine are used now**, and
    a mapping that tracked the phase boundary through three moves is a mapping
    rather than a coincidence.
    """
    from app.decision_models.policies import BENCHMARK_FAMILIES

    used = {p.benchmark_slice.split(".")[0] for p in POLICIES} - {"unmapped"}
    unused = set(BENCHMARK_FAMILIES) - used
    assert unused == set(), (
        f"{sorted(unused)} are unused. **All nine are filled since J5**, which is "
        "the end state this check was tracking toward: it held at three unused "
        "(J4, J5, `§7.12`), then two, then none, and each drop was a phase landing. "
        "A family going empty again means a slice moved, not that a phase was "
        "un-shipped.")


def test_the_two_unmapped_decisions_are_named_and_no_more():
    """`§11` has no family for a cognition-budget choice or for Brain C ingestion.

    Naming them is the honest outcome; filing them under the nearest letter would
    put them in a slice measuring something else, which turns a per-slice gate back
    into the average `§12` forbids.
    """
    from app.decision_models.policies import UNMAPPED_DECISIONS

    unmapped = {p.decision_id for p in POLICIES
                if p.benchmark_slice.startswith("unmapped.")}
    assert unmapped == set(UNMAPPED_DECISIONS) == {
        "model.tier", "temporal.contradiction_cause"}


def test_the_rule_model_answers_all_twelve():
    """A decision the adapter cannot answer has no fallback, whatever `§20` says."""
    model = RuleDecisionModel()
    for rule in POLICIES:
        handler = getattr(model, f"_{rule.decision_id.replace('.', '_')}", None)
        assert handler is not None, rule.decision_id


def test_an_ungoverned_decision_is_still_refused():
    with pytest.raises(DecisionError):
        RuleDecisionModel().evaluate({}, [BooleanQuestion("context.invented", "x")])


def test_a_j3_choice_cannot_be_widened_by_the_caller():
    """`ChoiceQuestion` validates against the policy's own options."""
    rule = policy("temporal.contradiction_cause")
    question = ChoiceQuestion(rule.decision_id, rule.allowed_options)
    with pytest.raises(DecisionError):
        question.validate_value("TEMPORAL_UPDATE")


# ── the production caller, and what it must not do ────────────────────────


def test_the_extractor_shadows_the_triage_and_discards_it():
    """The wiring rule this plan carries: no phase is done without a real caller.

    And the constraint that makes the caller safe: the result is neither returned
    nor assigned, so a turn cannot consult it. Same construction as J1's decision
    shadow and the context shadow, for the same reason — a recorder whose answer can
    be read is one commit away from being read, and reading this one would gate the
    extractor on a decision whose gate has not been run.
    """
    import ast
    import inspect

    fn = ast.parse(inspect.getsource(E._shadow_triage).strip()).body[0]
    assert getattr(fn.returns, "value", None) is None
    assert not any(isinstance(n, ast.Return) and n.value is not None
                   for n in ast.walk(fn))
    assert not [n for n in ast.walk(fn)
                if isinstance(n, ast.Assign)
                and isinstance(n.value, ast.Call)
                and getattr(n.value.func, "id", "") == "shadow_turn"], (
        "the shadow's result is assigned, so the extractor could consult it")


def test_extraction_is_unchanged_by_a_broken_triage(monkeypatch):
    """A shadow that can break the thing it observes is worse than no shadow."""
    root = _trajectory((("web_search", False, "WEB_DISABLED"),
                        ("inspect_thermal_bridges", True, "ok")), conversation="c-x")
    before = E.extract(owner=OWNER, store=False)
    assert before.learnings, "nothing to extract, so this asserts about an empty run"

    # The inner call, not the wrapper: the guard lives INSIDE `_shadow_triage`, the
    # same shape `turn_tasks._shadow_decisions` uses, so replacing the wrapper tests
    # nothing except that a raise raises. What must survive is the provider or the
    # store failing underneath it.
    import app.decision_models as DM
    monkeypatch.setattr(DM, "shadow_turn",
                        lambda **k: (_ for _ in ()).throw(RuntimeError("down")))
    after = E.extract(owner=OWNER, store=False)
    assert [l.signature for l in after.learnings] == \
           [l.signature for l in before.learnings]
    assert after.trajectories == before.trajectories
    assert root


def test_no_shadow_host_is_on_the_answer_path():
    """Four of the five J3 decisions still have no call site, which is the honest
    state: each needs its own place in a path an answer runs through.

    What this pins is the **property**, not the count. No host can cost a reader
    the answer they are waiting on: after the turn is persisted (J1), in the offline
    extractor (J3), in the offline claim verifier (J4), at a long job's checkpoint
    (J5 — a worker's wall time, not a reader's). A fifth host is fine; a host inside
    `brain.stream_reply` is not, and that is the one this refuses.
    """
    import ast
    import pathlib

    app = pathlib.Path(__file__).resolve().parents[1] / "app"
    hosts: dict[str, list[str]] = {}
    for path in sorted(app.rglob("*.py")):
        if path.parent.name == "decision_models":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and \
                    getattr(node.func, "id", "") == "shadow_turn":
                hosts.setdefault(path.name, []).append("shadow_turn")
    assert set(hosts) == {"turn_tasks.py", "extractor.py", "claims.py",
                          "supervisor.py"}, sorted(hosts)


def test_the_extractor_actually_calls_the_triage_once_per_finished_trajectory(
        monkeypatch):
    """The caller, asserted as behaviour rather than as a string in a file.

    `test_only_the_offline_triage_reaches_production` parses `app/` for the decision
    id and **survived deleting the call**, because the id is a literal inside
    `_shadow_triage` whether or not anything invokes it. A wiring rule checked by
    grep is a wiring rule that passes on a dead function.
    """
    seen: list[str] = []
    monkeypatch.setattr(E, "_shadow_triage",
                        lambda turn_id, steps: seen.append(turn_id))

    a = _trajectory((("web_search", False, "WEB_DISABLED"),
                     ("inspect_thermal_bridges", True, "ok")), conversation="c-call-1")
    b = _trajectory((("read_cell", True, "ok"),), conversation="c-call-2")
    E.extract(owner=OWNER, store=False)
    assert set(seen) >= {a, b}, (
        f"the extractor walked the trajectories and shadowed {seen}; the triage has "
        "no caller, which is the half-feature this plan's wiring rule forbids")
