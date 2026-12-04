"""The extractor, and `DOC 04 §18` D3's question: does the *right* tip come back?

`DOC 04 §5`'s pipeline, and its rule: **never block the interactive answer waiting for
experience to be extracted.** D2 is *extractor offline read-only — generate candidate
tips without injecting them*, which is what this is.

`DOC 04 §6`'s worked example is the test this file keeps returning to, because it is
deterministic end to end:

    Decision D14: called web_search before inspect_thermal_bridges
    Outcome:      the tool layer refused external PSI research
    Learning:     for supplier PSI research, inspect the junction groups first

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import experience as X
from app.cognition import extractor as E
from app.cognition import task_graph as G
from app.cognition import turn_tasks

OWNER, OTHER = "alvaro@example.com", "other@example.com"


@pytest.fixture(autouse=True)
def _stores():
    G.init_db()
    X.init_db()
    return E


def _trajectory(conversation="c1", *, owner=OWNER, message="find a psi supplier",
                steps=(("web_search", False, "WEB_DISABLED"),
                       ("inspect_thermal_bridges", True, "ok")),
                close=True) -> str:
    root = turn_tasks.open_turn(conversation_id=conversation, owner=owner,
                                message=message)
    assert root
    for tool, ok, code in steps:
        turn_tasks.record_operation(root, tool=tool, ok=ok,
                                    conversation_id=conversation, owner=owner,
                                    refs=("ref-1",) if ok else (), detail=code)
    if close:
        turn_tasks.close_turn(root, usage={})
    return root


# ── decisions come off the graph, not out of a model ──────────────────────

def test_a_tool_call_is_a_decision_point():
    """`DOC 04 §4`: Brain D learns about *decisiones de ejecución reales*, which is why
    it builds on the task graph rather than on conversational text."""
    root = _trajectory()
    decisions = E.decisions_of(root)
    assert [d.tool for d in decisions] == ["web_search", "inspect_thermal_bridges"]
    assert [d.ok for d in decisions] == [False, True]
    assert decisions[0].code == "WEB_DISABLED"


def test_the_worked_example_of_the_document_extracts_itself():
    root = _trajectory()
    learnings = E.recoveries(root, intent="psi_supplier")
    assert len(learnings) == 1
    learning = learnings[0]
    assert learning.type == "recovery_tip"
    assert "inspect_thermal_bridges" in learning.strategy[0]
    assert "web_search" in learning.anti_pattern[0]
    assert learning.conditions["requires_tools"] == ["inspect_thermal_bridges"]
    assert learning.provenance[0].trajectory_id == root


def test_the_learning_carries_the_failure_it_came_from():
    """`DOC 04 §14`'s taxonomy exists to *buscar experiencia por fallo real*."""
    root = _trajectory()
    facets = X.signature_facets(E.recoveries(root)[0].signature)
    assert facets["error_code"] == "WEB_DISABLED"
    assert facets["tool"] == "web_search"
    assert facets["error_class"] in X.ERROR_CLASSES


def test_a_retry_of_the_same_tool_is_not_a_recovery():
    """The loop already owns retries, and a tip that says *try again* is advice nobody
    needs."""
    root = _trajectory(steps=(("web_search", False, "TOOL_TIMEOUT"),
                              ("web_search", True, "ok")))
    assert E.recoveries(root) == ()


def test_a_dead_end_produces_no_learning():
    """A failure with nothing after it contains no strategy to record. The extractor
    reports nothing rather than inventing advice about what might have worked."""
    root = _trajectory(steps=(("web_search", False, "WEB_UNAVAILABLE"),))
    assert E.recoveries(root) == ()


def test_a_turn_still_running_is_not_extracted():
    """`DOC 04 §5` extracts from a **completed** trajectory."""
    _trajectory(conversation="c-open", close=False)
    out = E.extract(owner=OWNER, store=False)
    assert out.learnings == ()
    assert any("still" in s.get("reason", "") for s in out.skipped)


# ── the learnings are content-free by construction ────────────────────────

def test_an_extracted_learning_never_trips_the_exclusions():
    """It names tools and error codes, so `DOC 04 §3`'s five text exclusions cannot
    arise. If a future extractor starts quoting a result, this goes red."""
    root = _trajectory()
    for learning in E.recoveries(root):
        assert X.content_refusals(learning.strategy + learning.anti_pattern) == ()


def test_extraction_stores_candidates_and_injects_nothing():
    """D2: *generar candidate tips sin inyectarlos.*"""
    _trajectory()
    out = E.extract(owner=OWNER)
    assert out.stored
    item = X.get(out.stored[0])
    assert item.status == "candidate"
    assert X.retrieve(owner=OWNER,
                      available_tools=["inspect_thermal_bridges"]) == ()


def test_the_four_classes_it_does_not_extract_each_say_what_they_would_need():
    """`DOC 14` W8's initial activation is *sólo recovery skills*. The other four of
    `DOC 04 §2` are named rather than silently missing."""
    assert set(E.NOT_EXTRACTED) == {
        "strategy_tip", "optimization_tip", "safety_constraint_learned",
        "research_heuristic"}
    for name, why in E.NOT_EXTRACTED.items():
        assert "needs" in why, name
    assert E.extract(owner=OWNER, store=False).not_extracted == E.NOT_EXTRACTED


# ── deduplication and idempotence (`DOC 04 §5`) ───────────────────────────

def test_the_same_learning_from_two_trajectories_is_one_experience():
    _trajectory("c1")
    _trajectory("c2")
    out = E.extract(owner=OWNER)
    assert len(out.learnings) == 1, "merged by signature and strategy"
    assert len(out.stored) == 1
    assert X.get(out.stored[0]).successes == 2
    assert len(X.provenance_of(out.stored[0])) == 2


def test_re_extraction_does_not_grow_the_table_or_reset_a_status():
    """The extractor rides the consolidation job, which runs on a schedule. A random
    id would add a row per pass — `DOC 09 §11`'s `write_amplification` in a second
    store — and a plain replace would demote an approved experience back to candidate
    and throw away the benchmark that promoted it.
    """
    _trajectory("c1")
    xid = E.extract(owner=OWNER).stored[0]
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="case-1", baseline_result="fail",
        with_experience_result="pass", delta=0.8))
    assert X.promote(xid)[0] == "approved"

    again = E.extract(owner=OWNER)
    assert again.stored == (xid,)
    item = X.get(xid)
    assert item.status == "approved"
    assert item.quality_score == pytest.approx(0.8)
    assert item.successes == 1, "one trajectory, however many passes"


def test_the_identity_is_what_the_learning_says():
    a = X.identity(X.Experience(id="", type="recovery_tip", scope="turn",
                                signature="s", strategy=("do x",), owner=OWNER))
    b = X.identity(X.Experience(id="", type="recovery_tip", scope="turn",
                                signature="s", strategy=("do x",), owner=OWNER))
    c = X.identity(X.Experience(id="", type="recovery_tip", scope="turn",
                                signature="s", strategy=("do y",), owner=OWNER))
    assert a == b and a != c


def test_another_owners_trajectories_are_not_extracted():
    _trajectory("c-theirs", owner=OTHER)
    assert E.extract(owner=OWNER, store=False).learnings == ()
    with pytest.raises(ValueError, match="cross tenants"):
        G.turns(owner="")


# ── D3: does the right tip come back? ─────────────────────────────────────

def _two_approved() -> dict[str, str]:
    """Two approved recovery tips for two different failures."""
    ids: dict[str, str] = {}
    for conversation, failed, code, rescue in (
            ("c-web", "web_search", "WEB_DISABLED", "inspect_thermal_bridges"),
            ("c-file", "read_file", "NO_WORKBOOK", "search_knowledge")):
        _trajectory(conversation, steps=((failed, False, code), (rescue, True, "ok")))
    for xid in E.extract(owner=OWNER).stored:
        X.record_evaluation(X.Evaluation(
            experience_id=xid, benchmark_case_id=f"case-{xid}",
            baseline_result="fail", with_experience_result="pass", delta=0.5))
        X.promote(xid)
        facets = X.signature_facets(X.get(xid).signature)
        ids[facets["error_code"]] = xid
    return ids


def test_the_tip_for_this_failure_comes_back_and_the_other_does_not():
    """`DOC 04 §18` D3, and `DOC 16 §11`'s warning: measuring *retrieval found a
    similar tip* is not enough. The retrieval says which dimensions matched, which is
    the only way to check the first of that rule's three conditions — that the tip
    applies to the context.
    """
    ids = _two_approved()
    signature = X.trigger_signature(error_code="WEB_DISABLED", tool="web_search")
    hits = X.retrieve(signature=signature, owner=OWNER,
                      available_tools=["inspect_thermal_bridges", "search_knowledge"])
    assert [h.experience.id for h in hits] == [ids["WEB_DISABLED"]]
    assert "error_signature" in hits[0].matched


def test_a_tip_whose_tool_is_unavailable_is_not_returned():
    """However relevant it reads. A tip that needs a tool this turn does not have
    cannot be followed."""
    ids = _two_approved()
    signature = X.trigger_signature(error_code="WEB_DISABLED", tool="web_search")
    assert X.retrieve(signature=signature, owner=OWNER,
                      available_tools=["read_file"]) == ()


def test_at_most_three_tips_however_many_are_asked_for():
    """`DOC 04 §10`: *no volcar 50 tips al prompt.* The ceiling is in the module so a
    caller cannot widen it.

    Five approved tips, not two: with two the assertion held whatever the cap did, so
    breaking the cap on purpose left it green. A test that cannot fail is not a test.
    """
    tools = []
    for index in range(5):
        rescue = f"rescue_tool_{index}"
        tools.append(rescue)
        _trajectory(f"c{index}", steps=((f"failing_tool_{index}", False,
                                         f"CODE_{index}"), (rescue, True, "ok")))
    for xid in E.extract(owner=OWNER).stored:
        X.record_evaluation(X.Evaluation(
            experience_id=xid, benchmark_case_id=f"case-{xid}",
            baseline_result="fail", with_experience_result="pass", delta=0.5))
        X.promote(xid)

    # Counted in the store, not through the function under test: `len(retrieve(...))
    # == 5 - 2` was the first version, and `5 - 2` is 3, so the cap satisfied the
    # precondition and the assertion proved nothing. The same defect it was written to
    # fix, one line later.
    import sqlite3
    from app.settings import settings
    conn = sqlite3.connect(settings.DB_PATH)
    approved = conn.execute(
        "SELECT COUNT(*) FROM experience_items WHERE status = 'approved'").fetchone()[0]
    conn.close()
    X.close()
    assert approved == 5, f"{approved} approved tips — the cap needs more than three"

    assert X.MAX_INJECTED == 3
    hits = X.retrieve(owner=OWNER, limit=50, available_tools=tools)
    assert len(hits) == X.MAX_INJECTED


def test_the_ranking_is_not_a_weighted_sum():
    """`DOC 04 §9` lists eight dimensions and no weights, and
    `docs/cognitive-contracts.md §15` recorded the weights as undesigned. Eight numbers
    nobody has measured would decide every retrieval while looking like arithmetic."""
    import ast
    import inspect

    source = inspect.getsource(X.retrieve)
    # The docstring explains the rule by naming what it refuses, so a substring search
    # over the whole function finds the explanation and calls it the defect. Third time
    # this exact mistake in this programme: check the code, assert on the prose
    # separately.
    assert "not by a weighted sum" in source, "the reason must stay written down"

    fn = ast.parse(source.lstrip()).body[0]
    if (fn.body and isinstance(fn.body[0], ast.Expr)
            and isinstance(fn.body[0].value, ast.Constant)):
        fn.body = fn.body[1:]
    code = "\n".join(ast.unparse(node) for node in fn.body)
    assert "weight" not in code.lower(), "the ranking grew a weight"
    # What it does instead: count the matched dimensions and sort.
    assert "len(set(matched))" in code and "sort" in code


def test_the_repeat_failure_rate_reports_its_denominator_and_its_blind_spot():
    """`DOC 04 §15`'s essential metric. A rate over two occurrences is noise, and a
    caller that cannot see the denominator cannot tell."""
    _trajectory("c1")
    _trajectory("c2")
    xid = E.extract(owner=OWNER).stored[0]
    rate = X.repeat_failure_rate(X.get(xid).signature)
    assert rate["occurrences"] == 2
    assert rate["window_days"] == 30.0
    assert "blind_to" in rate


# ── it rides the consolidation job (`DOC 04 §5`, `§13`) ───────────────────

def test_the_extractor_runs_inside_the_consolidation_job():
    """`DOC 04 §5` wants an offline background job and `§13` says the curator keeps it
    there. F7's job is already scheduled by six triggers, so Brain D needs no second
    worker and no resident process."""
    from app.cognition import consolidation as C

    C.init_db()
    _trajectory()
    result = C.consolidate(owner=OWNER, trigger="daily_maintenance")
    assert any(d.get("kind") == "experience" for d in result.details)


def test_a_failing_extractor_does_not_cost_the_brain_c_passes(monkeypatch):
    from app.cognition import consolidation as C

    C.init_db()
    monkeypatch.setattr(E, "extract",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    result = C.consolidate(owner=OWNER, trigger="daily_maintenance")
    assert any("extraction failed" in d.get("reason", "") for d in result.details)
