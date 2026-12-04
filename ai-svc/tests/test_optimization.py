"""The optimisation lab: contracts, identity, and eight things no mean can hide.

The tests that matter are the refusals, because `DOC 05`'s whole risk is an optimiser
that improves an average while breaking a slice — `§10`: *una mejora media no puede
ocultar un fallo crítico en un slice.*

And one finding shapes the phase: **seven of `DOC 05 §2`'s nine LM modules are
deterministic in this tree today.** That is why the lab can exist — a deterministic
component is a reproducible baseline, which is the left-hand side every comparison here
needs, and `§5` forbids optimising and evaluating on the same conversations.

Offline: no key, no workbook, no network, no DSPy.
"""
from __future__ import annotations

import pytest

from app.cognition import optimization as O


@pytest.fixture(autouse=True)
def _store():
    O.init_db()
    return O


def _bundles() -> tuple[str, str]:
    base = O.save_bundle(O.bundle_now(bundle_id="baseline-1"))
    candidate = O.save_bundle(O.Bundle(
        id="candidate-2", components={"prompt.intent": "abc123def456"},
        parent=base, created_by="gepa"))
    return base, candidate


def _experiment(**kw) -> O.Experiment:
    base, candidate = kw.pop("bundles", None) or _bundles()
    params = dict(id="", component="IntentClassifier", baseline_bundle=base,
                  candidate_bundle=candidate, dataset_version="ds-1")
    params.update(kw)
    return O.Experiment(**params)


# ── the nine modules, and what each is today ──────────────────────────────

def test_the_nine_modules_are_the_documents():
    assert [m.name for m in O.MODULES] == [
        "IntentClassifier", "TaskDecomposer", "EvidenceGapProposer",
        "LogicalFormGenerator", "ResearchQuestionGenerator", "ClaimExtractor",
        "ContradictionAnalyzer", "AnswerSynthesizer", "ExperienceExtractor"]


def test_every_module_has_the_five_things_the_document_asks_for():
    """`DOC 05 §2`: inputs, outputs, constraints, metric suite, version.
    `docs/cognitive-contracts.md §15` recorded that **none of the nine had its inputs
    or outputs written anywhere**, which is the open item this closes."""
    for m in O.MODULES:
        assert m.inputs, m.name
        assert m.outputs, m.name
        assert m.constraints, m.name
        assert m.metrics, m.name
        assert m.implementation in O.IMPLEMENTATIONS, m.name
        assert m.where, m.name


def test_seven_of_the_nine_are_deterministic_today():
    """Pinned, because it is the fact the phase rests on: a deterministic component is
    a reproducible baseline. If this moves, a module gained or lost an implementation
    and the lab's left-hand side changed with it."""
    counts = {kind: sum(1 for m in O.MODULES if m.implementation == kind)
              for kind in O.IMPLEMENTATIONS}
    assert counts == {"deterministic": 7, "model": 1, "absent": 1}
    assert O.module("AnswerSynthesizer").implementation == "model"
    assert O.module("ClaimExtractor").implementation == "absent"


def test_every_named_implementation_actually_exists():
    """A registry pointing at a function nobody wrote would have the lab tuning a
    prompt that does not exist.

    Checked against `implemented_by`, which is data. The first version parsed `where`,
    which is prose, and broke on a `+` — a registry whose claim can only be checked by
    string surgery is a registry nothing checks.
    """
    import importlib

    checked = 0
    for m in O.MODULES:
        if m.implementation == "absent":
            assert m.implemented_by == (), m.name
            continue
        assert m.implemented_by, f"{m.name} claims an implementation and names none"
        for path in m.implemented_by:
            module_path, _, attribute = path.rpartition(".")
            mod = importlib.import_module(f"app.{module_path}")
            assert hasattr(mod, attribute), f"{m.name} → {path}"
            checked += 1
    assert checked >= 9, f"only {checked} implementations checked"


def test_the_optimisation_targets_are_staged_in_the_documents_order():
    """`DOC 05 §8`: A query rewrite is low risk and starts; E full planner only after
    broad benchmarks."""
    targets = {m.target: m.name for m in O.MODULES if m.target}
    assert targets["A"] == "IntentClassifier"
    assert targets["B"] == "EvidenceGapProposer"
    assert targets["C"] == "ResearchQuestionGenerator"
    assert targets["D"] == "TaskDecomposer"
    assert targets["E"] == "LogicalFormGenerator"
    assert set(targets) == set(O.TARGET_ORDER)


def test_an_unknown_module_is_refused():
    with pytest.raises(O.LabError, match="nine modules"):
        O.module("VibeChecker")


# ── `DOC 05 §3`'s three tiers, and no default ────────────────────────────

def test_the_three_tiers_are_the_documents():
    assert "textual instructions" in O.OPTIMIZABLE
    assert "tool schemas" in O.ENGINEERING_ONLY
    assert set(O.NEVER_AUTOMATIC) == {
        "calculation code", "BODYE criteria", "security", "tenant limits",
        "the logic that turns a result into citable evidence"}
    assert O.tier("BODYE criteria") == "never_automatic"
    assert O.tier("owner isolation") == "engineering_only"
    assert O.tier("decomposition rubric") == "optimizable"


def test_something_unlisted_has_no_tier_rather_than_a_permissive_default():
    """A new surface is a decision about whether an optimiser may touch it, and the
    default must never be *yes*."""
    with pytest.raises(O.LabError, match="three tiers"):
        O.tier("the recalculation semaphore")


def test_the_tiers_do_not_overlap():
    assert not (set(O.OPTIMIZABLE) & set(O.ENGINEERING_ONLY))
    assert not (set(O.OPTIMIZABLE) & set(O.NEVER_AUTOMATIC))
    assert not (set(O.ENGINEERING_ONLY) & set(O.NEVER_AUTOMATIC))


# ── datasets and the split rule (`DOC 05 §5`) ────────────────────────────

def test_the_twelve_dataset_families_are_the_documents():
    assert len(O.DATASET_FAMILIES) == 12
    assert "hard_negative" in O.DATASET_FAMILIES
    assert "security_refusal" in O.DATASET_FAMILIES


def test_the_split_is_a_hash_and_not_a_caller_s_choice():
    """`DOC 05 §5`: *nunca optimizar y evaluar sobre exactamente las mismas
    conversaciones.* A split a caller chooses is one somebody moves when a candidate is
    close."""
    import inspect

    signature = inspect.signature(O.split_for)
    assert list(signature.parameters) == ["conversation_id"]
    assert O.split_for("conv-42") == O.split_for("conv-42")
    with pytest.raises(O.LabError, match="reproducibly"):
        O.split_for("")


def test_the_split_is_roughly_sixty_twenty_twenty():
    from collections import Counter

    counts = Counter(O.split_for(f"conv-{i}") for i in range(2000))
    assert 0.55 < counts["train"] / 2000 < 0.65
    assert 0.15 < counts["dev"] / 2000 < 0.25
    assert 0.15 < counts["held_out"] / 2000 < 0.25


def test_the_three_replay_modes_are_ordered_by_cost():
    assert O.REPLAY_MODES == ("frozen_tool", "deterministic_live",
                              "full_integration")
    assert "recorded" in O.REPLAY_COST["frozen_tool"]
    assert "no egress" in O.REPLAY_COST["deterministic_live"]
    assert "finalists" in O.REPLAY_COST["full_integration"]


# ── the objective vector is Pareto, not a sum (`DOC 05 §6`) ──────────────

def test_the_vector_is_the_documents_five_and_five():
    assert len(O.MAXIMIZE) == 5 and len(O.MINIMIZE) == 5
    assert "citation_integrity" in O.MAXIMIZE
    assert "unnecessary_recalc" in O.MINIMIZE
    assert "answer_score" not in set(O.MAXIMIZE) | set(O.MINIMIZE), (
        "`DOC 05 §6`: Platform must not optimise `answer_score` alone — and it is not on "
        "the vector at all")


def test_domination_needs_at_least_as_good_everywhere():
    better = {"task_success": 0.9, "token_cost": 50.0}
    worse = {"task_success": 0.8, "token_cost": 60.0}
    trade = {"task_success": 0.95, "token_cost": 200.0}
    assert O.dominates(better, worse)
    assert not O.dominates(worse, better)
    assert not O.dominates(trade, better), "a trade is not a domination"
    assert not O.dominates(better, better), "equal is not better"


def test_the_pareto_front_keeps_the_trades_and_drops_the_dominated():
    front = O.pareto_front({
        "accurate": {"task_success": 0.9, "token_cost": 100.0},
        "cheap": {"task_success": 0.8, "token_cost": 50.0},
        "neither": {"task_success": 0.7, "token_cost": 200.0},
    })
    assert front == ("accurate", "cheap")


def test_there_are_no_weights_anywhere():
    """Ten unmeasured weights would decide every promotion while looking like
    arithmetic — the same refusal F8 made about its eight ranking dimensions."""
    import ast
    import inspect

    for fn in (O.dominates, O.pareto_front):
        source = inspect.getsource(fn)
        tree = ast.parse(source.lstrip()).body[0]
        if (tree.body and isinstance(tree.body[0], ast.Expr)
                and isinstance(tree.body[0].value, ast.Constant)):
            tree.body = tree.body[1:]
        code = "\n".join(ast.unparse(n) for n in tree.body)
        assert "weight" not in code.lower(), fn.__name__


# ── the bundle: identity, and rollback by id (`DOC 05 §4`, `§11`) ────────

def test_a_bundle_holds_digests_and_never_text():
    """*No guardar "prompt actual" sin identidad* — and the converse: a bundle that
    held the prompt would be a second prompt registry."""
    with pytest.raises(O.LabError, match="looks like text"):
        O.Bundle(id="b", components={"prompt.x": "You are Platform.\nAnswer with…"})
    with pytest.raises(O.LabError, match="no digest"):
        O.Bundle(id="b", components={"prompt.x": ""})


def test_a_bundle_with_no_id_is_the_thing_the_document_forbids():
    with pytest.raises(O.LabError, match="forbids"):
        O.Bundle(id="  ", components={"prompt.x": "abc"})


def test_the_live_bundle_reads_production_and_not_the_frozen_baseline():
    """F0 froze a snapshot; this reads what is live. A lab comparing against the frozen
    file would compare against a snapshot rather than against production, and the two
    diverge the moment anything ships."""
    import inspect

    source = inspect.getsource(O.bundle_now)
    assert "tests.baseline" not in source and "baseline_f0" not in source

    live = O.bundle_now()
    from app import prompts

    for section in prompts.SECTIONS:
        assert f"prompt.{section.name}" in live.components
    assert "tool_catalogue" in live.components
    assert live.created_by == "measured"


def test_the_live_bundle_records_all_three_models():
    """`DOC 05 §4`'s example carries one `model:`. The deployed loop routes between
    three, and a candidate evaluated on the fast model is not a candidate evaluated on
    the reasoning one."""
    model = O.bundle_now().model
    for role in ("default", "fast", "reasoning"):
        assert f"{role}=" in model


def test_the_bundle_fingerprint_moves_when_a_component_moves():
    a = O.Bundle(id="a", components={"prompt.x": "111111111111"})
    b = O.Bundle(id="b", components={"prompt.x": "222222222222"})
    assert a.fingerprint != b.fingerprint
    assert a.fingerprint == O.Bundle(id="c",
                                     components={"prompt.x": "111111111111"}).fingerprint


def test_a_lineage_is_walkable_and_a_missing_parent_is_refused():
    """`DOC 05 §11`: rollback is changing a bundle id, so a lineage pointing at nothing
    cannot be rolled back along."""
    base = O.save_bundle(O.Bundle(id="v1", components={"prompt.x": "aaa"}))
    second = O.save_bundle(O.Bundle(id="v2", components={"prompt.x": "bbb"},
                                    parent=base))
    third = O.save_bundle(O.Bundle(id="v3", components={"prompt.x": "ccc"},
                                   parent=second))
    assert O.lineage(third) == ("v3", "v2", "v1")
    with pytest.raises(O.LabError, match="not a bundle on record"):
        O.save_bundle(O.Bundle(id="v9", components={"prompt.x": "ddd"},
                               parent="never-existed"))


def test_a_diff_names_what_changed_between_two_bundles():
    O.save_bundle(O.Bundle(id="v1", components={"prompt.a": "aaa", "prompt.b": "bbb"}))
    O.save_bundle(O.Bundle(id="v2", components={"prompt.a": "aaa", "prompt.b": "zzz"}))
    changed = O.diff_bundles("v1", "v2")
    assert changed == {"prompt.b": ("bbb", "zzz")}


def test_only_the_documents_authors_can_create_a_bundle():
    with pytest.raises(O.LabError, match="not a bundle author"):
        O.Bundle(id="b", components={"prompt.x": "abc"}, created_by="the model")


# ── the eight blocking regressions (`DOC 05 §10`) ────────────────────────

def test_the_eight_regression_gates_are_the_documents():
    assert set(O.REGRESSION_GATES) == {
        "workbook_number_integrity", "citation_integrity", "owner_security",
        "refusal_correctness", "multilingual_floor", "bodye_retrieval_floor",
        "exact_recalc_required_cases", "cost_budget"}
    for name, where in O.REGRESSION_GATES.items():
        assert where.strip(), name


def test_the_two_gates_with_no_owner_say_so():
    """The same honesty F9's `VERIFIER_CHECKS` required: an inventory that claims an
    owner it does not have is worse than one that admits the gap."""
    assert "no single test owns" in O.REGRESSION_GATES["exact_recalc_required_cases"]
    assert "not enforced" in O.REGRESSION_GATES["cost_budget"]


def test_a_fired_regression_blocks_whatever_the_mean_says():
    allowed, why = O.verdict(_experiment(
        regressions=("citation_integrity",), status="held_out_evaluated",
        metrics={"task_success": 0.5, "token_cost": -100.0}))
    assert not allowed
    assert "citation_integrity" in why


def test_a_worse_slice_blocks_an_improved_average():
    """`DOC 05 §10`: *una mejora media no puede ocultar un fallo crítico en un
    slice.*"""
    allowed, why = O.verdict(_experiment(
        status="held_out_evaluated",
        metrics={"task_success": 0.4, "token_cost": -50.0},
        slices={"multilingual": {"task_success": -0.2}}))
    assert not allowed
    assert "a slice got worse" in why
    assert "multilingual" in why


def test_a_worse_slice_on_a_minimise_metric_blocks_too():
    allowed, why = O.verdict(_experiment(
        status="held_out_evaluated", metrics={"task_success": 0.3},
        slices={"compliance": {"unnecessary_recalc": 0.5}}))
    assert not allowed
    assert "compliance" in why


def test_promotion_needs_a_held_out_evaluation():
    """`DOC 05 §5` promotes on held-out and `§11` puts the held-out regression before
    the canary."""
    allowed, why = O.verdict(_experiment(
        status="dev_evaluated", metrics={"task_success": 0.3}))
    assert not allowed
    assert "held-out" in why


def test_a_trade_is_not_an_improvement():
    """`DOC 05 §6` keeps a Pareto front rather than collapsing to one reward, so a
    candidate buying latency with citation integrity does not pass."""
    allowed, why = O.verdict(_experiment(
        status="held_out_evaluated",
        metrics={"citation_integrity": -0.1, "latency": -200.0}))
    assert not allowed
    assert "does not dominate" in why


def test_a_genuine_improvement_passes():
    allowed, why = O.verdict(_experiment(
        status="held_out_evaluated",
        metrics={"task_success": 0.1, "token_cost": -5.0},
        slices={"compliance": {"task_success": 0.2}}))
    assert allowed
    assert "dominant" in why


def test_an_experiment_whose_metric_is_off_the_vector_is_refused():
    with pytest.raises(O.LabError, match="objective vector"):
        _experiment(metrics={"answer_score": 0.9})


def test_an_experiment_comparing_a_bundle_with_itself_measures_nothing():
    base, _ = _bundles()
    with pytest.raises(O.LabError, match="measures nothing"):
        O.Experiment(id="", component="IntentClassifier", baseline_bundle=base,
                     candidate_bundle=base, dataset_version="ds-1")


def test_an_experiment_naming_an_unsaved_bundle_is_refused():
    """`DOC 05 §11`'s rollback is changing a bundle id, so an experiment whose bundles
    are not on record cannot be rolled back along."""
    base, _ = _bundles()
    with pytest.raises(O.LabError, match="not on record"):
        O.record_experiment(O.Experiment(
            id="", component="IntentClassifier", baseline_bundle=base,
            candidate_bundle="never-saved", dataset_version="ds-1"))


# ── promotion needs a person (`DOC 05 §11`) ──────────────────────────────

def test_an_experiment_always_lands_as_proposed():
    """No self-promotion: `DOC 05 §0` forbids direct self-modification."""
    eid = O.record_experiment(_experiment(status="promoted"))
    assert O.get_experiment(eid).status == "proposed"
    assert O.get_experiment(eid).approved_by is None


def test_the_evaluation_steps_cannot_reach_canary_or_promoted():
    eid = O.record_experiment(_experiment())
    assert O.advance(eid, to="dev_evaluated") == "dev_evaluated"
    assert O.advance(eid, to="held_out_evaluated") == "held_out_evaluated"
    for target in ("canary", "promoted"):
        with pytest.raises(O.LabError, match="human approval"):
            O.advance(eid, to=target)


def test_approval_needs_a_name():
    """An unattributed promotion is the autonomous one `DOC 05 §11` exists to
    prevent."""
    eid = O.record_experiment(_experiment(
        metrics={"task_success": 0.1, "token_cost": -1.0}))
    O.advance(eid, to="held_out_evaluated")
    with pytest.raises(O.LabError, match="needs a name"):
        O.approve(eid, by="   ")


def test_approval_re_reads_the_verdict_rather_than_trusting_an_earlier_one():
    """A gate that only runs once is the gate a candidate walks past."""
    eid = O.record_experiment(_experiment(
        regressions=("owner_security",),
        metrics={"task_success": 0.9, "token_cost": -50.0}))
    O.advance(eid, to="held_out_evaluated")
    status, why = O.approve(eid, by="alvaro")
    assert status == "held_out_evaluated", "it must not have been promoted"
    assert why.startswith("refused:")
    assert "owner_security" in why


def test_an_approved_candidate_records_who_approved_it():
    eid = O.record_experiment(_experiment(
        metrics={"task_success": 0.1, "token_cost": -1.0}))
    O.advance(eid, to="held_out_evaluated")
    status, why = O.approve(eid, by="alvaro", to="canary")
    assert status == "canary"
    assert O.get_experiment(eid).approved_by == "alvaro"


# ── reflective feedback, not `reward = 0` (`DOC 05 §7`) ─────────────────

def test_the_feedback_names_the_component_and_refuses_the_untouchable():
    """`DOC 05 §7`'s example ends *propose a planner instruction change; do not change
    tool implementation*, which is why this is prose and not a score."""
    feedback = O.reflective_feedback(
        _experiment(regressions=("citation_integrity",),
                    status="held_out_evaluated"),
        trajectory_summary="retrieved the corpus but never invoked evaluate_change")
    assert "IntentClassifier" in feedback
    assert "brain.classify_turn_intent" in feedback
    assert "never invoked evaluate_change" in feedback
    assert "citation_integrity" in feedback
    for untouchable in O.NEVER_AUTOMATIC:
        assert untouchable in feedback
    assert "reward" not in feedback.lower()


# ── the eight human-feedback labels (`DOC 05 §13`) ─────────────────────

def test_thumbs_up_down_is_not_enough():
    assert len(O.FEEDBACK_LABELS) == 8
    assert "wrong_workbook_reasoning" in O.FEEDBACK_LABELS
    assert "unnecessary_recalc" in O.FEEDBACK_LABELS
    assert "unsafe_change" in O.FEEDBACK_LABELS
    assert "thumbs_up" not in O.FEEDBACK_LABELS


# ── what is deliberately absent ────────────────────────────────────────

def test_dspy_and_gepa_are_not_installed():
    """`DOC 05 §19` cites them as sources. `§17`'s O3 is the spike, and installing an
    optimiser before the datasets and evaluators exist would make the dependency real
    and the measurement fictional — the same rule F7 applied to Mem0."""
    import pathlib

    lock = pathlib.Path(__file__).resolve().parents[1] / "requirements.lock.txt"
    text = lock.read_text(encoding="utf-8").lower()
    for name in ("dspy", "gepa"):
        assert name not in text, f"{name} entered the lock file before O2 was done"


def test_the_lab_never_writes_a_prompt():
    """`DOC 05 §0`: no direct self-modification. `§11`: rollback is changing a bundle
    id, not editing the previous prompt."""
    import ast
    import pathlib

    path = (pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition" /
            "optimization.py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported += [a.name for a in node.names]
    # `prompts` is read for its digests inside `bundle_now` and never assigned to.
    source = path.read_text(encoding="utf-8")
    assert "prompts.SECTIONS" in source
    for forbidden in ("prompts.SECTIONS =", "prompts.SECTIONS[", "section.text =",
                      "setattr(prompts"):
        assert forbidden not in source, forbidden


def test_nothing_here_runs_in_a_turn():
    """`DOC 05 §0`: not on the hot path of `/ask`."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for name in ("brain.py", "main.py", "async_turns.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "cognition.optimization" not in text
        assert "cognition import optimization" not in text


def test_the_experiment_reader_returns_what_was_recorded():
    """`experiments()` had no caller and no test — F12 built the reader and nothing
    read it, which is the shape `DOC 05 §14`'s row exists to avoid.

    It is not production's to call: like `consolidation.runs` and
    `supervisor.interventions` it exists for a person or for a machine B session
    asking *what has this lab actually done*. That makes a test the only thing
    standing between it and rot.
    """
    O.init_db()
    for name in ("bx-base", "bx-cand"):
        O.save_bundle(O.Bundle(id=name, components={"prompt.x": "abc123"},
                                   created_by="human"))
    O.record_experiment(O.Experiment(
        id="ex-reader", component="IntentClassifier", baseline_bundle="bx-base",
        candidate_bundle="bx-cand", dataset_version="v1",
        metrics={"task_success": 0.01}))

    found = O.experiments(component="IntentClassifier")
    assert [e.id for e in found] == ["ex-reader"]
    assert found[0].metrics == {"task_success": 0.01}
    assert O.experiments(component="AnswerSynthesizer") == (), (
        "the component filter is the whole point of the reader; without it a "
        "caller gets every experiment the lab has ever run"
    )
