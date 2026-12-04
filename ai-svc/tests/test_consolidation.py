"""Sleep-time consolidation: off the hot path, idempotent, and never `updated`.

`DOC 09 §3`, from LightMem: *online path = fast retrieval/append; sleep-time =
expensive consolidation.* On a host with ~1.2 GiB of headroom that is a constraint.

`DOC 09 §8`: **never `updated` without saying what happened** — so there is no such
outcome, and every pass says which of the six it produced.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import sqlite3
import time

import pytest

from app.cognition import consolidation as C
from app.cognition import memory_policy as P
from app.cognition import temporal as T

OWNER, OTHER = "alvaro@example.com", "other@example.com"
NOW = time.time()


@pytest.fixture(autouse=True)
def _stores():
    T.init_db()
    C.init_db()
    return C


def _episode(project="p1", digest="h1", klass="manufacturer_primary",
             owner=OWNER) -> str:
    return T.ingest_episode(T.Episode(
        id="", owner=owner, project_id=project, source_type="web_page",
        source_uri=f"https://x.example/{digest}", content_hash=digest,
        captured_at=NOW, source_class=klass))


def _subject(project="p1", name="Window A", owner=OWNER) -> str:
    return T.upsert_entity(T.Entity(
        id="", type="Product", name=name, owner=owner, scope="project",
        project_id=project))


def _fact(subject, episode, value, *, predicate="HAS_DECLARED_VALUE", project="p1",
          owner=OWNER, valid_from=None):
    return T.assert_fact(T.Fact(
        id="", subject_entity_id=subject, predicate=predicate, object_value=value,
        valid_from=valid_from or NOW, observed_at=valid_from or NOW,
        source_episode_id=episode, owner=owner, project_id=project, scope="project",
        authority_class="manufacturer_primary"))


def _plant_duplicate(subject, episode, value, *, project="p1", owner=OWNER,
                     fact_id="kf_planted"):
    """A second open fact saying the same thing — the shape `assert_fact` prevents.

    Planted by raw SQL on purpose: this pass exists because a write path is not the
    only way a row arrives, and a test that went through the write path could not
    produce the row the pass is for.
    """
    from app.settings import settings
    conn = sqlite3.connect(settings.DB_PATH)
    conn.execute(
        """INSERT INTO knowledge_facts
           (id, subject_entity_id, predicate, object_value_json, valid_from,
            observed_at, source_episode_id, owner, project_id, scope, confidence,
            approval_state, authority_class, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (fact_id, subject, "HAS_DECLARED_VALUE", str(value), NOW + 1, NOW + 1,
         episode, owner, project, "project", 1.0, "candidate_external",
         "manufacturer_primary", NOW + 1))
    conn.commit()
    conn.close()
    return fact_id


# ── the vocabularies ───────────────────────────────────────────────────────

def test_the_six_triggers_are_the_documents():
    assert C.TRIGGERS == (
        "conversation_closed_or_idle", "research_mission_complete",
        "project_milestone", "n_new_episodes", "daily_maintenance",
        "memory_pressure")


def test_the_six_outcomes_are_the_documents_and_there_is_no_seventh():
    assert C.OUTCOMES == ("new", "merged", "superseded", "linked", "ignored",
                          "needs_review")
    assert "updated" not in C.OUTCOMES, (
        "`DOC 09 §8`: never `updated` without saying what happened — the cheapest way "
        "to keep that rule is not to have the word")


def test_an_unknown_trigger_is_refused():
    with pytest.raises(C.ConsolidationError, match="not a consolidation trigger"):
        C.consolidate(owner=OWNER, trigger="i_felt_like_it")


# ── the cheap half is all the online path pays ─────────────────────────────

def test_counting_an_episode_is_one_upsert_and_nothing_else():
    """`DOC 09 §3`'s *fast append*: no reads of Brain C, no passes, no model."""
    import inspect
    source = inspect.getsource(C.note_episodes)
    assert "knowledge_facts" not in source
    assert "consolidate" not in source
    assert C.note_episodes(owner=OWNER, count=3) == 3
    assert C.note_episodes(owner=OWNER, count=2) == 5


def test_an_episode_landing_counts_itself():
    """The counter increments where episodes are made, so nothing has to remember."""
    before = C.note_episodes(owner=OWNER, count=0)
    _episode(digest="counted-me")
    assert C.note_episodes(owner=OWNER, count=0) == before + 1


def test_the_same_page_twice_does_not_move_a_trigger():
    """`ingest_episode` is idempotent on its content hash, and only a new episode
    counts — otherwise a re-fetch would open a consolidation window."""
    _episode(digest="same")
    after_first = C.note_episodes(owner=OWNER, count=0)
    _episode(digest="same")
    assert C.note_episodes(owner=OWNER, count=0) == after_first


def test_a_counter_with_no_owner_is_refused():
    with pytest.raises(C.ConsolidationError, match="per owner"):
        C.note_episodes(owner="")


# ── which windows have opened (`DOC 09 §5`) ────────────────────────────────

def test_no_episodes_means_no_trigger():
    assert C.due(owner=OWNER, now=NOW) == ()


def test_the_episode_threshold_cannot_fire_on_a_single_turn():
    """The trigger exists to keep `write_amplification` down, and a threshold of one
    is the job-per-turn this module rejects."""
    assert C.EPISODE_THRESHOLD > 1
    C.note_episodes(owner=OWNER, count=C.EPISODE_THRESHOLD - 1, now=NOW)
    assert "n_new_episodes" not in C.due(owner=OWNER, now=NOW)
    C.note_episodes(owner=OWNER, count=1, now=NOW)
    assert "n_new_episodes" in C.due(owner=OWNER, now=NOW)


def test_idleness_needs_both_episodes_and_quiet():
    C.note_episodes(owner=OWNER, count=1, now=NOW)
    assert "conversation_closed_or_idle" not in C.due(owner=OWNER, now=NOW)
    assert "conversation_closed_or_idle" in C.due(
        owner=OWNER, now=NOW + C.IDLE_SECONDS + 1)


def test_the_three_triggers_a_store_cannot_see_are_arguments():
    """A finished mission, a milestone and memory pressure are events, and inferring
    an event is how a trigger fires on something that merely looks like it."""
    C.note_episodes(owner=OWNER, count=1, now=NOW)
    assert "research_mission_complete" in C.due(
        owner=OWNER, now=NOW, mission_finished=True)
    assert "project_milestone" in C.due(owner=OWNER, now=NOW, milestone=True)
    assert "memory_pressure" in C.due(owner=OWNER, now=NOW, memory_pressure=True)


def test_a_run_resets_the_counter():
    C.note_episodes(owner=OWNER, count=C.EPISODE_THRESHOLD, now=NOW)
    assert "n_new_episodes" in C.due(owner=OWNER, now=NOW)
    C.consolidate(owner=OWNER, trigger="n_new_episodes")
    assert C.note_episodes(owner=OWNER, count=0) == 0
    assert "n_new_episodes" not in C.due(owner=OWNER, now=NOW)


# ── the passes ─────────────────────────────────────────────────────────────

def test_a_duplicate_open_fact_is_merged_and_the_row_survives():
    subject = _subject()
    first = _fact(subject, _episode(digest="h1"), 0.78)
    planted = _plant_duplicate(subject, _episode(digest="h2"), 0.78)
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    assert result.counts.get("merged") == 1

    history = T.history(owner=OWNER, project_id="p1", subject_entity_id=subject,
                        predicate="HAS_DECLARED_VALUE")
    kept = [f for f in history if f.is_open]
    assert len(kept) == 1, "exactly one fact may claim to be current"
    assert planted in {f.id for f in history}, "the duplicate was closed, not deleted"
    assert T.independent_sources(kept[0].id, owner=OWNER, project_id="p1") == 2


def test_a_merge_explains_its_own_closure():
    """Otherwise the next pass reports the row this one just closed — the merge
    accusing itself — and `DOC 09 §8` forbids a change with no explanation."""
    subject = _subject()
    _fact(subject, _episode(digest="h1"), 0.78)
    _plant_duplicate(subject, _episode(digest="h2"), 0.78)
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    assert result.counts.get("merged") == 1
    assert result.counts.get("needs_review", 0) == 0


def test_a_window_closed_with_no_explanation_is_reported_never_repaired():
    subject = _subject()
    from app.settings import settings
    episode = _episode(digest="h-orphan")
    conn = sqlite3.connect(settings.DB_PATH)
    conn.execute(
        """INSERT INTO knowledge_facts
           (id, subject_entity_id, predicate, object_value_json, valid_from, valid_to,
            observed_at, invalidated_at, source_episode_id, owner, project_id, scope,
            confidence, approval_state, authority_class, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("kf_orphan", subject, "HAS_PRICE", "900", NOW - 100, NOW - 50, NOW - 100,
         NOW - 50, episode, OWNER, "p1", "project", 1.0, "candidate_external",
         "manufacturer_primary", NOW - 100))
    conn.commit()
    conn.close()
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    reviews = [d for d in result.details if d["outcome"] == "needs_review"]
    assert any(d.get("fact_id") == "kf_orphan" for d in reviews)
    assert any("no supersession" in d.get("reason", "") for d in reviews)
    # …and nothing invented a successor for it.
    assert result.counts.get("superseded", 0) == 0


def test_an_unresolved_contradiction_is_reported():
    subject = _subject()
    _fact(subject, _episode(digest="h1"), 0.78)
    _fact(subject, _episode(digest="h2"), 0.90)
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    reasons = [d.get("reason", "") for d in result.details]
    assert any("unresolved contradiction" in r for r in reasons)


def test_facts_from_one_origin_are_linked_and_the_link_is_not_inferred():
    """`DOC 09 §4`, from StructMem: isolated facts lose the relations between events.

    The link is *shared episode* — a fact about where they came from, not a guess
    about what they mean. A topical grouping is `DOC 02 §2.2`'s learned layer and
    needs curation first.
    """
    subject = _subject()
    shared = _episode(digest="h-shared")
    _fact(subject, shared, 0.78)
    _fact(subject, shared, "BODYE", predicate="IS_CERTIFIED_BY")
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    links = [d for d in result.details if d["outcome"] == "linked"]
    assert len(links) == 1
    assert links[0]["episode_id"] == shared

    import inspect
    source = inspect.getsource(C._link_same_origin)
    assert "not inferred" in source.lower()


def test_a_second_run_finds_nothing_left_to_do():
    """A scheduled worker that is not idempotent writes on every pass."""
    subject = _subject()
    _fact(subject, _episode(digest="h1"), 0.78)
    _plant_duplicate(subject, _episode(digest="h2"), 0.78)
    T.close()

    first = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    second = C.consolidate(owner=OWNER, trigger="daily_maintenance", project_id="p1")
    assert first.counts.get("merged") == 1
    assert second.counts == {}


# ── scope ─────────────────────────────────────────────────────────────────

def test_no_project_means_every_project_of_this_owner():
    """The first version passed `project_id or ""` into an equality test, so an
    owner-level run filtered on the empty string, touched none of their project facts,
    and reported a clean pass."""
    for project in ("p1", "p2"):
        subject = _subject(project=project)
        _fact(subject, _episode(project=project, digest=f"h-{project}"), 0.78,
              project=project)
        _plant_duplicate(subject, _episode(project=project, digest=f"d-{project}"),
                         0.78, project=project, fact_id=f"kf_planted_{project}")
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance")
    assert result.counts.get("merged") == 2, "both projects should have been swept"


def test_one_project_only_touches_that_project():
    for project in ("p1", "p2"):
        subject = _subject(project=project)
        _fact(subject, _episode(project=project, digest=f"h-{project}"), 0.78,
              project=project)
        _plant_duplicate(subject, _episode(project=project, digest=f"d-{project}"),
                         0.78, project=project, fact_id=f"kf_planted_{project}")
    T.close()

    result = C.consolidate(owner=OWNER, trigger="project_milestone", project_id="p1")
    assert result.counts.get("merged") == 1


def test_another_owners_rows_are_never_touched():
    subject = _subject(owner=OTHER)
    _fact(subject, _episode(digest="h-theirs", owner=OTHER), 0.78, owner=OTHER)
    _plant_duplicate(subject, _episode(digest="d-theirs", owner=OTHER), 0.78,
                     owner=OTHER, fact_id="kf_theirs")
    T.close()

    result = C.consolidate(owner=OWNER, trigger="daily_maintenance")
    assert result.counts == {}
    assert C.runs(owner=OTHER) == ()


def test_a_read_with_no_owner_is_refused():
    with pytest.raises(C.ConsolidationError, match="cross tenants"):
        C.runs(owner="")
    with pytest.raises(C.ConsolidationError, match="per owner"):
        C.consolidate(owner="", trigger="daily_maintenance")


def test_runs_with_no_project_shows_every_project():
    """Same filter defect as the passes had, and it made a per-project run look like
    it had never happened."""
    C.consolidate(owner=OWNER, trigger="daily_maintenance")
    C.consolidate(owner=OWNER, trigger="project_milestone", project_id="p1")
    assert len(C.runs(owner=OWNER)) == 2
    assert [r["project_id"] for r in C.runs(owner=OWNER, project_id="p1")] == ["p1"]


# ── candidates routed through the policy ──────────────────────────────────

def test_a_candidate_with_no_salience_is_ignored_and_counted():
    result = C.consolidate(
        owner=OWNER, trigger="daily_maintenance",
        candidates=[P.Candidate(text="the user said hello", write_class="DECISION",
                                owner=OWNER, provenance="c1")])
    assert result.counts.get("ignored") == 1


def test_an_experience_candidate_routes_to_brain_d_since_f8():
    """F7 held these for review because Brain D did not exist. It does now, so the
    candidate routes — and the router still only *classifies*: it does not write to
    Brain C either. `experience.record` requires a trajectory and a decision event,
    which a policy candidate does not carry, so the extractor is what writes.
    """
    result = C.consolidate(
        owner=OWNER, trigger="daily_maintenance",
        candidates=[P.Candidate(
            text="read the cell before paying for a recalculation",
            write_class="EXPERIENCE", owner=OWNER, provenance="c1",
            salience=("reusable_failure_recovery",))])
    routed = [d for d in result.details if d["outcome"] == "new"]
    assert routed and "experience" in routed[0]["reason"]
    assert not [d for d in result.details if d["outcome"] == "needs_review"
                and "F8" in d.get("reason", "")]


def test_what_did_not_run_is_stated_rather_than_implied():
    """Summarization and experience extraction need a model. A run that silently
    omitted them would read as a complete consolidation."""
    result = C.consolidate(owner=OWNER, trigger="daily_maintenance")
    assert "need a model" in result.notes
    assert "need a model" in C.runs(owner=OWNER)[0]["notes"]


# ── the wiring: a closing turn schedules, it never consolidates ────────────

def test_a_closing_turn_does_not_run_the_passes():
    """`DOC 09 §3` puts consolidation off the online path. `close_turn` does one cheap
    read of a counter row and submits a job; it must not do the work."""
    import inspect
    from app.cognition import turn_tasks

    source = inspect.getsource(turn_tasks._maybe_consolidate)
    assert "jobs_runner.submit" in source
    assert "_consolidation.consolidate(" not in source.split("def _run")[0], (
        "the passes must run inside the submitted job, never in the caller")


@pytest.fixture
def submitted(monkeypatch):
    """Record what would be submitted, without starting the runner.

    Submitting a real job from here **segfaults**: the runner picks it up on a worker
    thread and `conversations.update_job_progress` runs on a SQLite connection this
    module's fixtures close underneath it. `tests/test_jobs_runner.py` has a `runner`
    fixture for exactly that reason, and these tests are about the *decision to
    schedule* rather than about execution — so the queue is recorded, not driven.
    """
    from app import jobs_runner

    calls: list[dict] = []

    def _record(name, fn, *, owner, **kw):
        calls.append({"name": name, "owner": owner, "fn": fn, **kw})
        return {"id": f"job-{len(calls)}", "name": name}

    monkeypatch.setattr(jobs_runner, "submit", _record)
    return calls


def test_nothing_is_scheduled_when_no_window_has_opened(submitted):
    """A job per closing turn is `write_amplification` going the wrong way for
    nothing: at that point nothing has changed enough to consolidate."""
    from app.cognition import turn_tasks

    root = turn_tasks.open_turn(conversation_id="c-quiet", owner=OWNER,
                                message="one question")
    assert root
    turn_tasks.close_turn(root, usage={})
    assert submitted == []


def test_a_job_is_scheduled_once_a_window_is_open(submitted):
    from app import jobs_runner
    from app.cognition import turn_tasks

    C.note_episodes(owner=OWNER, count=C.EPISODE_THRESHOLD)
    root = turn_tasks.open_turn(conversation_id="c-busy", owner=OWNER,
                                message="another question")
    assert root
    turn_tasks.close_turn(root, usage={})

    assert len(submitted) == 1
    assert submitted[0]["name"] == jobs_runner.JOB_CONSOLIDATE_MEMORY
    assert submitted[0]["owner"] == OWNER
    assert submitted[0]["args"]["trigger"] in C.TRIGGERS
    # And the work is in the closure, so it runs in the runner rather than here.
    result = submitted[0]["fn"]()
    assert result["trigger"] in C.TRIGGERS
    assert "need a model" in result["notes"]


def test_consolidation_is_not_startable_by_name():
    """On the `agent_turn` precedent: nothing a user asks for by name, so `POST /jobs`
    must not be able to start one."""
    from app import job_types, jobs_runner

    assert jobs_runner.JOB_CONSOLIDATE_MEMORY not in job_types.known()


def test_scheduling_can_never_cost_a_turn(monkeypatch):
    """Same rule as every entry point in `turn_tasks`: losing a consolidation is an
    observability gap, losing the turn is a defect."""
    from app.cognition import turn_tasks

    def explode(*a, **k):
        raise RuntimeError("the queue is having a day")

    monkeypatch.setattr(C, "due", explode)
    root = turn_tasks.open_turn(conversation_id="c-safe", owner=OWNER, message="q")
    assert turn_tasks.close_turn(root, usage={}) in ("grounded", "insufficient")
