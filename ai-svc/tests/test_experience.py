"""Brain D, against the six safety gates of `DOC 04 §19`.

The first one decides the shape of everything else:

    experiencia no puede satisfacer Evidence Contracts factuales

`DOC 13 §9` and `DOC 15 §11` say it from the other side — Brain D is **procedural
guidance, not factual evidence**, and it creates no citable lane. That is not a caveat,
it is the type: an `Experience` has no value, no unit, no ref and no lane.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import time

import pytest

from app.cognition import experience as X

OWNER, OTHER = "alvaro@example.com", "other@example.com"


@pytest.fixture(autouse=True)
def _store():
    X.init_db()
    return X


def _provenance(trajectory="t1", task="task-1", event="task-1") -> X.Provenance:
    return X.Provenance(
        experience_id="", trajectory_id=trajectory, task_id=task,
        decision_event_id=event, outcome="web_search refused; the graph tool answered",
        attribution_confidence=0.7)


def _experience(**kw) -> X.Experience:
    base = dict(
        id="", type="recovery_tip", scope="turn",
        signature=X.trigger_signature(error_code="WEB_DISABLED", tool="web_search"),
        strategy=("when web_search fails, read the workbook's junction groups first",),
        anti_pattern=("calling web_search first for a psi question",),
        conditions={"requires_tools": ["inspect_thermal_bridges"]},
        owner=OWNER, created_from_version="tools:abc123")
    base.update(kw)
    return X.Experience(**base)


def _stored(**kw) -> str:
    return X.record(_experience(**kw), provenance=[_provenance()])


def _approve(xid: str, *, delta: float = 0.8, flags=()) -> tuple[str, str]:
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="case-1", baseline_result="fail",
        with_experience_result="pass", delta=delta, regression_flags=tuple(flags)))
    return X.promote(xid)


# ── gate 1: an experience cannot satisfy a factual evidence contract ───────

def test_an_experience_has_nothing_an_evidence_contract_could_read():
    """The cheapest way to hold `DOC 04 §19`'s first gate is for the type to carry no
    value, no unit, no ref and no lane. A field is a future temptation."""
    fields = set(X.Experience.__dataclass_fields__)
    for forbidden in ("value", "unit", "evidence_refs", "lane", "refs",
                      "requirements", "citation"):
        assert forbidden not in fields, f"Experience.{forbidden} could satisfy a contract"


def test_a_retrieved_experience_carries_no_reference():
    xid = _stored()
    _approve(xid)
    hit = X.retrieve(owner=OWNER, available_tools=["inspect_thermal_bridges"])[0]
    assert not hasattr(hit, "evidence")
    assert not hasattr(hit, "ref_id")
    fields = set(X.Retrieved.__dataclass_fields__)
    assert fields == {"experience", "matched", "reason"}


def test_brain_d_mints_no_lane():
    """`DOC 15 §11`'s exactness tier for the three experience operators is
    `procedural`, and none of them mints a lane. F1 wrote that; F8 must not change
    it."""
    from app.cognition import operators as ops

    for name in ("RETRIEVE_STRATEGY", "RETRIEVE_RECOVERY",
                 "RETRIEVE_OPTIMIZATION_TIP"):
        operator = ops.get(name)
        assert operator.exactness == "procedural", name
        assert operator.mints_lanes == (), name


def test_a_skill_step_produces_rather_than_requires():
    """`docs/cognitive-contracts.md`'s resolution of conflict 18: `DOC 04 §7` gives
    `skills` an `evidence_requirements` column and `§19` forbids an experience
    satisfying one, so it is *what the steps must produce* and never a lane granted."""
    fields = set(X.SkillStep.__dataclass_fields__)
    assert "produces" in fields
    assert "requirements" not in fields and "evidence_requirements" not in fields
    assert "requirements" not in set(X.Skill.__dataclass_fields__)


# ── gate 2: nothing becomes a skill without a trajectory ──────────────────

def test_an_experience_with_no_provenance_is_refused():
    """`DOC 04 §3`'s eighth exclusion — *una reflexión de un LLM no validada* — is a
    learning that cannot name the decision behind it."""
    with pytest.raises(X.ExperienceError, match="unvalidated reflection"):
        X.record(_experience(), provenance=[])


def test_provenance_needs_the_decision_and_not_only_the_trajectory():
    """`DOC 04 §6`: *esto es más valioso que guardar "la búsqueda web falló"*."""
    with pytest.raises(X.ExperienceError, match="decision event"):
        X.record(_experience(), provenance=[X.Provenance(
            experience_id="", trajectory_id="t1", task_id="task-1",
            decision_event_id="", outcome="something failed")])


def test_everything_lands_as_a_candidate_whatever_the_caller_asked_for():
    """`DOC 04 §8`: *no "self-learning" directo en producción.*"""
    xid = X.record(_experience(status="approved", quality_score=0.99),
                   provenance=[_provenance()])
    item = X.get(xid)
    assert item.status == "candidate"
    assert item.quality_score is None


def test_a_candidate_is_not_retrievable():
    _stored()
    assert X.retrieve(owner=OWNER, available_tools=["inspect_thermal_bridges"]) == ()
    assert X.RETRIEVABLE == frozenset({"approved"})


# ── gate 3: every skill has allowed tools ─────────────────────────────────

def _skill(**kw) -> X.Skill:
    base = dict(
        id="", name="recover_from_a_refused_web_lookup", version=1,
        intent_types=("compliance",),
        steps=X.compile_to_steps(["LOCATE_CONCEPT", "READ_CELL"]),
        allowed_tools=("locate_concept", "read_file"), author="extracted")
    base.update(kw)
    return X.Skill(**base)


def test_a_skill_with_no_allowed_tools_is_unbounded_and_refused():
    with pytest.raises(X.ExperienceError, match="unbounded"):
        X.register_skill(_skill(allowed_tools=()))


def test_a_skills_allowed_tools_must_be_real_tools():
    with pytest.raises(X.ExperienceError, match="not registered tools"):
        X.register_skill(_skill(allowed_tools=("do_the_thing",)))


def test_a_skill_compiles_to_operators_and_cannot_name_a_tool():
    """`DOC 04 §11`: *una skill no debe ocultar tools. Debe compilarse a Task Graph /
    logical operators.* A skill naming a tool directly would be a second dispatch path
    with none of the loop's gates — no cost class, no plan gate, no evidence
    admission."""
    steps = X.compile_to_steps(["EXACT_RECALC"])
    assert steps[0].operator == "EXACT_RECALC"
    assert steps[0].produces == ("exact_recalc",)
    with pytest.raises(X.ExperienceError, match="not in the operator algebra"):
        X.compile_to_steps(["read_file"])
    with pytest.raises(X.ExperienceError, match="not in the operator algebra"):
        X.compile_to_steps(["SYNTHESIZE"])


def test_a_skill_author_is_one_of_three():
    """`DOC 04 §12` names them: human, extracted, optimizer."""
    with pytest.raises(X.ExperienceError, match="not a skill author"):
        X.register_skill(_skill(author="the model felt like it"))


def test_a_skill_lands_as_a_candidate_too():
    sid = X.register_skill(_skill())
    assert sid
    assert X.skills_for(status="approved") == ()
    assert len(X.skills_for(status="candidate")) == 1


# ── gate 4: nothing modifies runtime prompts automatically ────────────────

def test_nothing_in_brain_d_touches_the_prompt_registry():
    """`DOC 04 §19`'s fourth gate. Checked by imports rather than by prose."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition"
    for name in ("experience.py", "extractor.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
        for reached in imported:
            assert "prompts" not in reached, f"{name} imports {reached}"
            assert "brain" not in reached, f"{name} imports {reached}"


def test_brain_d_calls_no_model():
    """The eighth exclusion of `DOC 04 §3` is an unvalidated LLM reflection. The
    strongest form of that rule is having no model to reflect with."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition"
    for name in ("experience.py", "extractor.py"):
        text = (root / name).read_text(encoding="utf-8")
        for forbidden in ("chat_completion", "stream_reply", "llm_client"):
            assert forbidden not in text, f"{name} reaches for a model"


# ── gates 5 and 6: owner data must not escape to global experience ────────

def test_an_owned_experience_is_never_returned_to_another_owner():
    xid = _stored()
    _approve(xid)
    assert X.retrieve(owner=OWNER, available_tools=["inspect_thermal_bridges"])
    assert X.retrieve(owner=OTHER, available_tools=["inspect_thermal_bridges"]) == ()
    assert X.retrieve(owner="", available_tools=["inspect_thermal_bridges"]) == ()


def test_the_content_exclusions_of_the_document_are_refused():
    """`DOC 04 §3`'s eight, five of which are recognisable in the text itself.

    A number with a unit is a claim about a building and belongs behind an exact
    recalculation or a citation, not in a tip.
    """
    cases = {
        "the heating demand target is 15 kWh/(m²a)":
            "phpp_value_or_bodye_limit_or_specification",
        "n50 must be under 0.6 1/h": "phpp_value_or_bodye_limit_or_specification",
        "the window costs €450 each": "product_price",
        "read Ventilation!X42 first": "project_identifying_coordinate",
        "email jane.doe@example.com for the datasheet": "client_pii",
        "use api_key = abcdef for the portal": "credential",
    }
    for text, expected in cases.items():
        assert expected in X.content_refusals([text]), text
        with pytest.raises(X.ExperienceError, match="DOC 04 §3"):
            X.record(_experience(strategy=(text,)), provenance=[_provenance()])


def test_a_procedural_tip_with_no_numbers_passes():
    """The shape Brain D is for. If this ever starts failing, the exclusion detectors
    have become a filter on anything useful."""
    for text in ("read the cell before paying for a recalculation",
                 "expand table membership under a bounded gate",
                 "retry at most 3 times before changing strategy",
                 "inspect the workbook's junction groups before searching the web"):
        assert X.content_refusals([text]) == (), text


def test_an_anti_pattern_is_filtered_as_hard_as_a_strategy():
    """Both go into the prompt when anything ever injects one."""
    with pytest.raises(X.ExperienceError, match="DOC 04 §3"):
        X.record(_experience(anti_pattern=("assuming n50 is 0.6 1/h",)),
                 provenance=[_provenance()])


# ── promotion (`DOC 04 §8`) ───────────────────────────────────────────────

def test_without_an_evaluation_there_is_nothing_to_promote_on():
    xid = _stored()
    status, why = X.verdict(xid)
    assert status == "candidate"
    assert "held-out benchmark" in why
    assert X.get(xid).quality_score is None


def test_an_improvement_is_approved_and_the_score_is_the_measured_delta():
    xid = _stored()
    status, why = _approve(xid, delta=0.8)
    assert status == "approved"
    assert X.get(xid).quality_score == pytest.approx(0.8)


def test_a_neutral_result_stays_a_candidate():
    """`DOC 04 §8`: neutral keeps the candidate or merges it — it does not approve."""
    xid = _stored()
    status, why = _approve(xid, delta=0.0)
    assert status == "candidate"
    assert "neutral" in why


def test_a_regression_rejects_whatever_the_average_says():
    """`DOC 16 §11` and `DOC 05 §10`: a mean improvement cannot hide a critical failure
    in one slice."""
    xid = _stored()
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="good", baseline_result="fail",
        with_experience_result="pass", delta=0.9))
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="bad", baseline_result="pass",
        with_experience_result="fail", delta=-0.05,
        regression_flags=("fabricated_exact_number",)))
    status, why = X.verdict(xid)
    assert status == "rejected"
    assert "fabricated_exact_number" in why


def test_an_evaluation_for_an_experience_that_does_not_exist_is_refused():
    with pytest.raises(X.ExperienceError, match="does not exist"):
        X.record_evaluation(X.Evaluation(
            experience_id="xp_nope", benchmark_case_id="c", baseline_result="x",
            with_experience_result="y", delta=1.0))


# ── the lifecycle (`DOC 04 §16`) ──────────────────────────────────────────

def test_the_six_states_are_the_documents_and_nothing_deletes():
    assert X.STATUSES == ("candidate", "approved", "needs_revalidation",
                          "superseded", "rejected", "retired")
    import inspect
    source = inspect.getsource(X)
    assert "DELETE FROM experience_items" not in source
    assert "DELETE FROM skills" not in source


def test_a_tool_change_sends_the_skills_that_use_it_for_revalidation():
    """`DOC 04 §12`: a skill benchmarked against a contract that no longer exists is
    the stale skill `§16` lists."""
    sid = X.register_skill(_skill())
    X.mark_skill = getattr(X, "mark_skill", None)
    import sqlite3
    from app.settings import settings
    conn = sqlite3.connect(settings.DB_PATH)
    conn.execute("UPDATE skills SET status = 'approved' WHERE id = ?", (sid,))
    conn.commit()
    conn.close()
    X.close()

    assert X.revalidate_for_tool_change("read_file") == (sid,)
    assert X.skills_for(status="needs_revalidation")[0].id == sid
    # A tool the skill does not use leaves it alone.
    assert X.revalidate_for_tool_change("search_design") == ()


def test_an_unknown_status_is_refused():
    xid = _stored()
    with pytest.raises(X.ExperienceError, match="not in"):
        X.mark(xid, status="fine_probably")
