"""Brain C, against the eight gates of `DOC 02 §14` and the two bugs it shipped with.

    temporal precision · no cross-tenant leakage · complete source lineage ·
    correct supersession · contradictions not destroyed · `as_of` without using
    future data · current and historical retrieval above baseline · memory and
    latency within budget

Six are asserted here. *Retrieval above baseline* needs a population and is deferred;
*memory and latency* is measured rather than asserted, because a number from this
machine is not a number from the VPS.

Offline: no key, no workbook, no network, no graph server.
"""
from __future__ import annotations

import dataclasses
import time

import pytest

from app.cognition import temporal as T

DAY = 86400.0
#: Three marks from `DOC 02 §3`'s own example, which is the one this file keeps
#: returning to: a manufacturer published a spec in May and Platform found it in September,
#: so a recommendation made in August could not have used it.
APRIL, MAY, AUGUST, SEPTEMBER = 1.0e9, 1.0e9 + 30 * DAY, 1.0e9 + 130 * DAY, 1.0e9 + 160 * DAY

ALVARO, CLIENT = "alvaro@example.com", "other@example.com"


@pytest.fixture(autouse=True)
def _store():
    T.init_db()
    return T


def _episode(owner=ALVARO, *, uri="https://m.example/v4.pdf", digest="h4",
             at=APRIL, source_class="manufacturer_primary", project="p1",
             source_type="datasheet") -> str:
    return T.ingest_episode(T.Episode(
        id="", owner=owner, project_id=project, source_type=source_type,
        source_uri=uri, content_hash=digest, captured_at=at,
        source_class=source_class))


def _entity(name="Product X", owner=ALVARO, *, project="p1", scope="project",
            type="Product") -> str:
    return T.upsert_entity(T.Entity(
        id="", type=type, name=name, owner=owner, scope=scope, project_id=project))


def _fact(subject, episode, value, *, valid_from=APRIL, observed_at=None,
          owner=ALVARO, project="p1", scope="project",
          authority="manufacturer_primary", predicate="DESCRIBES",
          approval_state="candidate_external") -> T.Fact:
    return T.Fact(
        id="", subject_entity_id=subject, predicate=predicate, object_value=value,
        valid_from=valid_from, observed_at=valid_from if observed_at is None else observed_at,
        source_episode_id=episode, owner=owner, project_id=project, scope=scope,
        authority_class=authority, approval_state=approval_state)


# ── the prescribed vocabularies are the document's, verbatim ─────────────────

def test_the_twenty_one_entity_types_are_the_prescribed_ontology():
    assert len(T.ENTITY_TYPES) == 21
    # `Concept` is among them, which is what lets F4's registry federate in as an
    # entity rather than be copied (`DOC 02 §4`).
    assert "Concept" in T.ENTITY_TYPES
    assert {"Decision", "Assumption", "ResearchFinding"} <= set(T.ENTITY_TYPES)


def test_an_unprescribed_entity_type_is_refused():
    """`DOC 02 §2.2`: a learned layer only after curation — *an LLM cannot create
    arbitrary global types and have them become stable schema*."""
    with pytest.raises(T.TemporalError, match="entity type"):
        T.upsert_entity(T.Entity(id="", type="Vibe", name="x", owner=ALVARO,
                                 scope="project"))


def test_an_unprescribed_predicate_is_refused():
    ep, subject = _episode(), _entity()
    bad = T.Fact(id="", subject_entity_id=subject, predicate="VIBES_WITH",
                 object_value=1, valid_from=APRIL, observed_at=APRIL,
                 source_episode_id=ep, owner=ALVARO, project_id="p1",
                 scope="project", authority_class="manufacturer_primary")
    with pytest.raises(T.TemporalError, match="prescribed predicate"):
        T.assert_fact(bad)


def test_the_memory_predicates_are_derived_from_the_block_labels():
    """Two lists that mean the same thing drift. These cannot."""
    from app import memory
    for label in memory.BLOCK_LABELS:
        assert f"RECORDS_{label.upper()}" in T._predicates()


# ── gate 1: temporal precision ───────────────────────────────────────────────

def test_a_fact_holds_only_inside_its_validity_window():
    ep, subject = _episode(), _entity()
    T.assert_fact(_fact(subject, ep, 0.035, valid_from=MAY))
    now = time.time()
    assert T.facts_at(owner=ALVARO, project_id="p1", as_of=MAY - DAY, known_at=now) == ()
    assert len(T.facts_at(owner=ALVARO, project_id="p1", as_of=MAY + DAY,
                          known_at=now)) == 1


# ── gate 6: `as_of` without using future data ────────────────────────────────

def test_the_bitemporal_truth_table():
    """The four readings of `DOC 02 §3`'s example, and the reason `facts_at` takes two
    arguments instead of one.

    The first version of `temporal.py` wrote the naive pair — valid window AND
    `invalidated_at > known_at` — and answered *nothing was true in August*, when what
    Platform believed in August was the April datasheet. `valid_to` is itself a datum and it
    was written at a system time: this store closed April's window in September,
    retroactively, when May's spec turned up.
    """
    subject = _entity()
    old_ep = _episode(uri="https://m.example/v4.pdf", digest="h4", at=APRIL)
    new_ep = _episode(uri="https://m.example/v5.pdf", digest="h5", at=SEPTEMBER)

    T.assert_fact(_fact(subject, old_ep, 0.035, valid_from=APRIL, observed_at=APRIL))
    T.assert_fact(_fact(subject, new_ep, 0.032, valid_from=MAY, observed_at=SEPTEMBER))

    def values(as_of, known_at):
        return [f.object_value for f in T.facts_at(
            owner=ALVARO, project_id="p1", as_of=as_of, known_at=known_at)]

    # What we believed in August: the closure was not yet known.
    assert values(AUGUST, AUGUST) == [0.035]
    # What we know now: May's spec was valid from May, retroactively.
    assert values(AUGUST, time.time()) == [0.032]
    # The closed window still applies for an `as_of` inside it.
    assert values(APRIL + 15 * DAY, time.time()) == [0.035]
    # Before anything was true.
    assert values(APRIL - 5 * DAY, time.time()) == []


def test_a_fact_discovered_later_is_invisible_to_an_earlier_audit():
    """The future-information leak, stated as the question `DOC 02 §3` asks: *what
    could Platform know when it recommended this on 10 August?*"""
    subject = _entity()
    later = _episode(uri="https://m.example/found-in-september.pdf", digest="h9",
                     at=SEPTEMBER)
    T.assert_fact(_fact(subject, later, 0.030, valid_from=APRIL,
                        observed_at=SEPTEMBER))
    assert T.facts_at(owner=ALVARO, project_id="p1", as_of=AUGUST,
                      known_at=AUGUST) == ()
    assert len(T.facts_at(owner=ALVARO, project_id="p1", as_of=AUGUST,
                          known_at=time.time())) == 1


# ── gate 2: no cross-tenant leakage, a critical floor ────────────────────────

def test_another_owner_sees_nothing():
    subject = _entity(owner=ALVARO)
    ep = _episode(owner=ALVARO)
    T.assert_fact(_fact(subject, ep, 0.035))
    now = time.time()
    assert T.facts_at(owner=CLIENT, project_id="p1", as_of=now, known_at=now) == ()
    assert T.search(owner=CLIENT, project_id="p1", include_history=True) == ()
    assert T.history(owner=CLIENT, subject_entity_id=subject,
                     predicate="DESCRIBES", project_id="p1") == ()
    assert T.contradictions(owner=CLIENT, project_id="p1") == ()


def test_one_project_never_contaminates_another():
    """`DOC 02 §10`. Two projects of the *same* owner are two contexts."""
    ep1, ep2 = _episode(project="p1"), _episode(project="p2", digest="h2")
    s1 = _entity(project="p1")
    s2 = _entity(project="p2")
    T.assert_fact(_fact(s1, ep1, 0.035, project="p1"))
    T.assert_fact(_fact(s2, ep2, 0.099, project="p2"))
    now = time.time()
    got = [f.object_value for f in T.facts_at(owner=ALVARO, project_id="p1",
                                              as_of=now, known_at=now)]
    assert got == [0.035]


def test_a_read_with_no_owner_is_refused_rather_than_broad():
    """The failure mode of an owner check is an empty string that matches nothing —
    or, worse, a query built without the clause at all."""
    for call in (lambda: T.facts_at(owner="", as_of=1.0, known_at=1.0),
                 lambda: T.search(owner=""),
                 lambda: T.history(owner="", subject_entity_id="x", predicate="y"),
                 lambda: T.contradictions(owner="")):
        with pytest.raises(T.TemporalError, match="cross tenants"):
            call()


def test_approved_global_is_the_only_crossing_and_it_is_reached_by_promotion():
    ep, subject = _episode(), _entity()
    result = T.assert_fact(_fact(subject, ep, 0.035))
    now = time.time()
    assert T.search(owner=CLIENT) == ()

    T.promote(result.fact_id, to="project_verified", owner=ALVARO,
              project_id="p1", reviewed_by=ALVARO)
    assert T.search(owner=CLIENT) == (), "a verified project fact is still the project's"

    T.promote(result.fact_id, to="approved_global", owner=ALVARO,
              project_id="p1", reviewed_by="admin@example.com")
    assert [f.object_value for f in T.search(owner=CLIENT)] == [0.035]
    approvals = T._connect().execute(
        "SELECT from_state, to_state, reviewer_id FROM knowledge_fact_approvals "
        "WHERE fact_id = ? ORDER BY id", (result.fact_id,)).fetchall()
    assert [tuple(row) for row in approvals] == [
        ("candidate_external", "project_verified", ALVARO),
        ("project_verified", "approved_global", "admin@example.com"),
    ]


def test_an_assertion_cannot_claim_a_reviewed_state_or_global_scope():
    ep, subject = _episode(), _entity()
    with pytest.raises(T.TemporalError, match="only records candidate_external"):
        T.assert_fact(_fact(subject, ep, 0.035, scope="approved_global"))
    with pytest.raises(T.TemporalError, match="only records candidate_external"):
        T.assert_fact(_fact(subject, ep, 0.035, approval_state="approved_global"))


def test_fact_provenance_and_entities_must_match_its_owner_and_project():
    subject = _entity()
    other_project_episode = _episode(project="p2", uri="https://m.example/p2.pdf")
    with pytest.raises(T.TemporalError, match="match the source episode"):
        T.assert_fact(_fact(subject, other_project_episode, 0.035))

    other_owner_subject = _entity(owner=CLIENT, project="p1")
    own_episode = _episode(uri="https://m.example/own.pdf", digest="own")
    with pytest.raises(T.TemporalError, match="match its subject and object"):
        T.assert_fact(_fact(other_owner_subject, own_episode, 0.035))


def test_invalid_legacy_global_state_is_hidden_from_other_owners():
    ep, subject = _episode(), _entity()
    fact_id = T.assert_fact(_fact(subject, ep, 0.035)).fact_id
    conn = T._connect()
    conn.execute(
        "UPDATE knowledge_facts SET scope='approved_global' WHERE id=?", (fact_id,))
    conn.commit()

    assert [row.id for row in T.search(owner=ALVARO)] == [fact_id]
    assert T.search(owner=CLIENT) == ()
    assert T.audit_facts_with_invalid_approval_scope() == (fact_id,)


def test_promotion_cannot_skip_the_review_step():
    ep, subject = _episode(), _entity()
    fid = T.assert_fact(_fact(subject, ep, 0.035)).fact_id
    with pytest.raises(T.TemporalError, match="skips a step"):
        T.promote(fid, to="approved_global", owner=ALVARO,
                  project_id="p1", reviewed_by="admin@example.com")


def test_global_approval_requires_an_independent_reviewer():
    ep, subject = _episode(), _entity()
    fid = T.assert_fact(_fact(subject, ep, 0.035)).fact_id
    T.promote(fid, to="project_verified", owner=ALVARO,
              project_id="p1", reviewed_by=ALVARO)
    with pytest.raises(T.TemporalError, match="other than the fact owner"):
        T.promote(fid, to="approved_global", owner=ALVARO,
                  project_id="p1", reviewed_by=ALVARO)
    with pytest.raises(T.TemporalError, match="identified reviewer"):
        T.promote(fid, to="approved_global", owner=ALVARO,
                  project_id="p1", reviewed_by=" ")


def test_every_read_uses_the_one_visibility_clause():
    """The clause is a tenant boundary, so a new query must not build its own.

    Checked by source rather than behaviour: a query that forgets half the predicate
    still passes every test above if no test happens to exercise the shape it forgot.
    """
    import ast
    import inspect

    source = inspect.getsource(T)
    tree = ast.parse(source)
    # Per function, because the SQL of a read is assembled across several lines and a
    # scan anchored on `conn.execute(` looks in the wrong direction.
    #
    # The `audit_*` functions are deliberately unscoped: their job is to find rows that
    # got in behind a write path, and a tenant-scoped audit cannot see the tenant it is
    # looking for.
    offenders = []
    checked = 0
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name.startswith("audit_"):
            continue
        if node.name == "assert_fact":
            # Exempt with a reason, and the reason is the opposite of a loophole: its
            # comparison must be *narrower* than visibility. It matches the same owner,
            # project and scope exactly and deliberately excludes `approved_global`,
            # because one project asserting a value must not supersede or contradict a
            # globally approved fact. `_visible` would include it.
            # `test_a_project_assertion_cannot_supersede_a_global_fact` holds that.
            continue
        body = ast.get_source_segment(source, node) or ""
        if "FROM knowledge_facts" not in body and \
                "FROM knowledge_fact_relations" not in body and \
                "FROM knowledge_fact_episodes" not in body:
            continue
        checked += 1
        if "_visible(" not in body and "_VISIBLE" not in body:
            offenders.append(node.name)
    assert checked >= 6, f"only {checked} scoped readers found — check the marker"
    assert offenders == [], (
        f"{offenders} query a scoped table without the visibility clause")


def test_an_id_keyed_call_is_owner_checked_and_not_merely_unguessable():
    """This test found the hole it now guards. `source_ref` and `corroboration` took a
    fact id and returned somebody's source URI with no owner anywhere — safe only
    because the ids are random, which is not an authorisation model. It is the shape of
    the `/memory/{scope}` incident recorded in `app/main.py`: a 200 for anybody who
    could name a scope.
    """
    ep, subject = _episode(), _entity()
    fid = T.assert_fact(_fact(subject, ep, 0.035)).fact_id

    assert T.source_ref(fid, owner=ALVARO, project_id="p1")["source_uri"]
    assert T.source_ref(fid, owner=CLIENT, project_id="p1") is None
    assert T.corroboration(fid, owner=CLIENT, project_id="p1") == ()
    assert T.independent_sources(fid, owner=CLIENT, project_id="p1") == 0

    with pytest.raises(T.TemporalError, match="does not exist"):
        T.promote(fid, to="project_verified", owner=CLIENT, project_id="p1",
                  reviewed_by=CLIENT)
    with pytest.raises(T.TemporalError, match="does not exist"):
        T.supersede_fact(fid, by=fid, at=time.time(), owner=CLIENT, project_id="p1")
    # ...and it is still there, for its owner.
    assert T.source_ref(fid, owner=ALVARO, project_id="p1") is not None


def test_a_project_assertion_cannot_supersede_a_global_fact():
    """Why `assert_fact` compares more narrowly than `_visible`.

    A globally approved fact is visible to every tenant. If the comparison for
    supersession used visibility, any project restating a different value would close
    the global fact's window — one tenant silently editing shared knowledge, which is
    `DOC 02 §10`'s contamination in the direction nobody looks.
    """
    shared_ep = _episode(uri="https://bodye.example/criteria.pdf", digest="hg",
                         source_class="certification_authority")
    subject = _entity(name="Passive House", type="Standard")
    global_fact = T.assert_fact(_fact(subject, shared_ep, 0.6,
                                      authority="certification_authority"))
    T.promote(global_fact.fact_id, to="project_verified", owner=ALVARO,
              project_id="p1", reviewed_by=ALVARO)
    T.promote(global_fact.fact_id, to="approved_global", owner=ALVARO,
              project_id="p1", reviewed_by="admin@example.com")

    # Client can see it, and asserts something different for his own project.
    assert [f.object_value for f in T.search(owner=CLIENT)] == [0.6]
    his_ep = _episode(owner=CLIENT, uri="https://his.example/note", digest="hj",
                      project="p9", source_class="forum_community")
    his_subject = _entity(name="Passive House", owner=CLIENT, project="p9",
                          type="Standard")
    result = T.assert_fact(_fact(his_subject, his_ep, 0.45, owner=CLIENT,
                                 project="p9", authority="forum_community"))

    assert result.outcome == "new", (
        "his assertion must be a new fact of his own, not a supersession of the "
        "global one")
    still = [f for f in T.search(owner=ALVARO, project_id="p1")
             if f.id == global_fact.fact_id]
    assert still and still[0].is_open, "the global fact was closed by another tenant"


# ── gate 3: complete source lineage ─────────────────────────────────────────

def test_a_fact_with_no_episode_is_refused():
    """`DOC 02 §2.1`: an episode is the evidence of origin. A fact without one is the
    one row this table may never hold, so the refusal is checked and then the audit is
    checked, because a refusal is a write path and a write path can be bypassed."""
    subject = _entity()
    bad = _fact(subject, "ep_does_not_exist", 0.035)
    with pytest.raises(T.TemporalError, match="no provenance"):
        T.assert_fact(bad)
    assert T.audit_facts_without_provenance() == ()


def test_a_fact_cannot_claim_an_authority_its_source_does_not_have():
    """The cheap lie: a forum post asserted as a manufacturer specification. It would
    then win `prefers` against the actual datasheet."""
    ep = _episode(source_class="forum_community")
    subject = _entity()
    with pytest.raises(T.TemporalError, match="cannot claim an authority"):
        T.assert_fact(_fact(subject, ep, 0.035, authority="manufacturer_primary"))
    assert T.audit_facts_claiming_absent_authority() == ()


def test_an_episode_is_idempotent_on_its_content_hash():
    """`DOC 02 §7`'s first step. A caller that re-fetches the same page must not
    inflate corroboration by doing so."""
    first = _episode(uri="https://m.example/v4.pdf", digest="h4")
    again = _episode(uri="https://m.example/v4.pdf", digest="h4")
    assert first == again
    changed = _episode(uri="https://m.example/v4.pdf", digest="h4-edited")
    assert changed != first


def test_an_episode_with_no_content_hash_is_refused():
    with pytest.raises(T.TemporalError, match="re-audited"):
        T.ingest_episode(T.Episode(
            id="", owner=ALVARO, source_type="web_page",
            source_uri="https://x.example", content_hash="", captured_at=APRIL))


def test_the_published_reference_is_a_source_ref_not_a_graph_ref():
    """`DOC 02 §8`: *output debe publicar source refs, no graph refs ciegos*. A caller
    that publishes `kf_9f3a…` has published nothing an auditor can follow."""
    ep = _episode(uri="https://m.example/v4.pdf", digest="h4")
    fid = T.assert_fact(_fact(_entity(), ep, 0.035)).fact_id
    ref = T.source_ref(fid, owner=ALVARO, project_id="p1")
    assert ref["source_uri"] == "https://m.example/v4.pdf"
    assert ref["content_hash"] == "h4"
    assert ref["source_class"] == "manufacturer_primary"


# ── gate 4: correct supersession, and nothing deleted ───────────────────────

def test_a_later_value_supersedes_and_the_old_row_survives():
    subject = _entity()
    old_ep = _episode(digest="h4", at=APRIL)
    new_ep = _episode(uri="https://m.example/v5.pdf", digest="h5", at=SEPTEMBER)
    first = T.assert_fact(_fact(subject, old_ep, 0.035, valid_from=APRIL))
    second = T.assert_fact(_fact(subject, new_ep, 0.032, valid_from=MAY,
                                 observed_at=SEPTEMBER))

    assert second.outcome == "superseded"
    assert second.cause == "TEMPORAL_UPDATE"
    assert second.related_fact_id == first.fact_id

    rows = T.history(owner=ALVARO, project_id="p1", subject_entity_id=subject,
                     predicate="DESCRIBES")
    assert [r.object_value for r in rows] == [0.035, 0.032]
    assert rows[0].valid_to == MAY and rows[0].invalidated_at is not None
    assert rows[1].is_open
    assert T.audit_destroyed_history() == ()


def test_a_temporal_update_is_not_recorded_as_a_contradiction():
    """`DOC 02 §9` lists `TEMPORAL_UPDATE` among the causes as a **warning**: it is
    what a naive system calls a contradiction and it is not one. The classifier cannot
    emit it, which is the warning obeyed rather than quoted."""
    subject = _entity()
    T.assert_fact(_fact(subject, _episode(digest="h4"), 0.035, valid_from=APRIL))
    T.assert_fact(_fact(subject, _episode(digest="h5", uri="https://m.example/v5.pdf"),
                        0.032, valid_from=MAY, observed_at=SEPTEMBER))
    assert T.contradictions(owner=ALVARO, project_id="p1") == ()


def test_history_arriving_late_is_a_closed_window_not_a_contradiction():
    """The defect a 2026-09-29 review found by reading the branch: May's datasheet is
    ingested first, April's turns up afterwards. April held from April *until May* —
    a temporal update learned out of order — and it was recorded as a contradiction
    with the method `overlapping_validity`, both rows left open, so `facts_at` for
    any date after May returned two values for one property."""
    subject = _entity()
    may = T.assert_fact(_fact(subject, _episode(uri="https://m.example/v5.pdf",
                                                digest="h5", at=MAY),
                              0.032, valid_from=MAY))
    april = T.assert_fact(_fact(subject, _episode(digest="h4", at=SEPTEMBER),
                                0.035, valid_from=APRIL, observed_at=SEPTEMBER))

    assert april.outcome == "superseded"
    assert april.cause == "TEMPORAL_UPDATE"
    assert april.related_fact_id == may.fact_id
    assert T.contradictions(owner=ALVARO, project_id="p1") == ()

    rows = T.history(owner=ALVARO, project_id="p1", subject_entity_id=subject,
                     predicate="DESCRIBES")
    assert [(r.object_value, r.valid_to) for r in rows] == [(0.035, MAY), (0.032, None)]
    assert T.audit_destroyed_history() == ()

    def values(as_of, known_at):
        return sorted(f.object_value for f in T.facts_at(
            owner=ALVARO, project_id="p1", as_of=as_of, known_at=known_at))

    now = time.time()
    assert values(AUGUST, now) == [0.032]
    assert values(APRIL + 15 * DAY, now) == [0.035]


def test_a_late_window_is_closed_from_the_moment_it_is_known():
    """Bitemporal half of the same fix. The closure is known when both facts are, on
    the `observed_at` clock `_KNOWN_AT` reads. Stamped with the wall clock instead, an
    audit taken after September — but before the row was written — would see April's
    window still open beside May's, the two-values answer by another route."""
    subject = _entity()
    T.assert_fact(_fact(subject, _episode(uri="https://m.example/v5.pdf", digest="h5",
                                          at=MAY),
                        0.032, valid_from=MAY, observed_at=MAY + DAY))
    T.assert_fact(_fact(subject, _episode(digest="h4", at=SEPTEMBER), 0.035,
                        valid_from=APRIL, observed_at=SEPTEMBER))

    def values(as_of, known_at):
        return sorted(f.object_value for f in T.facts_at(
            owner=ALVARO, project_id="p1", as_of=as_of, known_at=known_at))

    # Before April's datasheet was found it is invisible, as any late discovery is.
    assert values(APRIL + 15 * DAY, AUGUST) == []
    # From the day it was found: April's window, closed at May.
    assert values(APRIL + 15 * DAY, SEPTEMBER + DAY) == [0.035]
    assert values(AUGUST, SEPTEMBER + DAY) == [0.032]


def test_a_window_that_ended_before_the_other_began_is_not_a_contradiction():
    """The second shape that reached the contradiction branch without overlapping: a
    fact asserted with its own `valid_to`. Disjoint windows are two periods of one
    history, not two sources disagreeing about one moment."""
    subject = _entity()
    T.assert_fact(_fact(subject, _episode(digest="h5"), 0.032, valid_from=AUGUST))
    earlier = T.assert_fact(dataclasses.replace(
        _fact(subject, _episode(digest="h4", uri="https://m.example/v4.pdf"), 0.035,
              valid_from=APRIL), valid_to=MAY))
    assert earlier.outcome == "new"
    assert T.contradictions(owner=ALVARO, project_id="p1") == ()


def test_a_late_window_that_still_overlaps_is_a_contradiction():
    """The fix narrows the contradiction branch to real overlaps; it must not empty it.
    April's source says 0.035 held until August, May's says 0.032 from May: for May to
    August they disagree, and both rows are kept."""
    subject = _entity()
    may = T.assert_fact(_fact(subject, _episode(digest="h5"), 0.032, valid_from=MAY))
    april = T.assert_fact(dataclasses.replace(
        _fact(subject, _episode(digest="h4", uri="https://m.example/v4.pdf"), 0.035,
              valid_from=APRIL), valid_to=AUGUST))
    assert april.outcome == "contradicted"
    assert april.related_fact_id == may.fact_id
    assert len(T.contradictions(owner=ALVARO, project_id="p1")) == 1


def test_a_window_between_two_open_ones_ends_where_the_later_begins():
    """What a pre-fix backfill left behind: an earlier and a later window both open.
    A fact that lands between them supersedes the earlier one and is itself closed at
    the later one's start, so the current view holds exactly one value."""
    subject = _entity()
    may = T.assert_fact(_fact(subject, _episode(digest="h5"), 0.032,
                              valid_from=MAY)).fact_id
    april = T.assert_fact(_fact(subject, _episode(digest="h4",
                                                  uri="https://m.example/v4.pdf"),
                                0.035, valid_from=APRIL)).fact_id
    # Reproduce the legacy state: before this fix, April stayed open.
    conn = T._connect()
    conn.execute("UPDATE knowledge_facts SET valid_to = NULL, invalidated_at = NULL "
                 "WHERE id = ?", (april,))
    conn.execute("DELETE FROM knowledge_fact_relations WHERE other_fact_id = ?",
                 (april,))
    conn.commit()

    mid = T.assert_fact(_fact(subject, _episode(digest="h45",
                                                uri="https://m.example/v45.pdf"),
                              0.033, valid_from=APRIL + 15 * DAY))
    assert mid.outcome == "superseded" and mid.related_fact_id == april
    rows = {r.object_value: r for r in T.history(
        owner=ALVARO, project_id="p1", subject_entity_id=subject, predicate="DESCRIBES")}
    assert rows[0.035].valid_to == APRIL + 15 * DAY
    assert rows[0.033].valid_to == MAY
    assert rows[0.032].is_open and rows[0.032].id == may
    assert [f.object_value for f in T.facts_at(
        owner=ALVARO, project_id="p1", as_of=AUGUST, known_at=time.time())] == [0.032]
    assert T.audit_destroyed_history() == ()


def test_a_fact_cannot_stop_being_true_before_it_started():
    subject = _entity()
    fid = T.assert_fact(_fact(subject, _episode(), 0.035, valid_from=MAY)).fact_id
    other = T.assert_fact(_fact(_entity(name="Other"), _episode(digest="h2"),
                                0.1)).fact_id
    with pytest.raises(T.TemporalError, match="before it started"):
        T.supersede_fact(fid, by=other, at=APRIL, owner=ALVARO, project_id="p1")


def test_restating_the_same_value_attaches_evidence_instead_of_a_second_fact():
    """The second bug the smoke test found. `DOC 02 §7`'s first outcome is *same →
    attach evidence*: the existing fact gains another provenance.

    The first version inserted a new open fact, so restating a project's target three
    times left three rows all claiming to be current and `facts_at` returned the value
    twice. Corroboration is a second episode on one fact — which is also what
    `DOC 06 §1`'s `min_independent_sources` counts.
    """
    subject = _entity()
    first = T.assert_fact(_fact(subject, _episode(digest="h4"), 0.035))
    supplier = _episode(uri="https://supplier.example/x", digest="h-supplier",
                        source_class="manufacturer_primary")
    again = T.assert_fact(_fact(subject, supplier, 0.035))

    assert again.outcome == "attached"
    assert again.fact_id == first.fact_id, "nothing new should have been inserted"
    open_now = T.facts_at(owner=ALVARO, project_id="p1", as_of=time.time(),
                          known_at=time.time())
    assert len(open_now) == 1
    assert T.independent_sources(first.fact_id, owner=ALVARO, project_id="p1") == 2
    assert T.audit_facts_with_no_attesting_episode() == ()


def test_two_urls_for_one_document_are_not_two_independent_sources():
    """`independent_sources` counts content hashes, not rows. The same datasheet behind
    a mirror is one document, and counting it twice is the appearance of corroboration
    rather than corroboration."""
    subject = _entity()
    fid = T.assert_fact(_fact(subject, _episode(digest="h4"), 0.035)).fact_id
    mirror = _episode(uri="https://mirror.example/v4.pdf", digest="h4")
    T.assert_fact(_fact(subject, mirror, 0.035))
    assert len(T.corroboration(fid, owner=ALVARO, project_id="p1")) == 2
    assert T.independent_sources(fid, owner=ALVARO, project_id="p1") == 1


# ── gate 5: contradictions are not destroyed ────────────────────────────────

def test_overlapping_disagreement_keeps_both_and_names_the_cause():
    """`DOC 02 §9`'s example: the manufacturer says 0.032, the supplier page says
    0.035. The correct outcome is *conflict exists, retain both*, with the preferred
    claim decided by authority **for this kind of claim**."""
    subject = _entity()
    maker = _episode(uri="https://m.example/v5.pdf", digest="hm",
                     source_class="manufacturer_primary")
    seller = _episode(uri="https://d.example/x", digest="hd",
                      source_class="distributor")
    a = T.assert_fact(_fact(subject, maker, 0.032, valid_from=MAY))
    b = T.assert_fact(_fact(subject, seller, 0.035, valid_from=MAY,
                            authority="distributor"))

    assert b.outcome == "contradicted"
    assert b.cause == "SOURCE_DISAGREEMENT"

    both = T.facts_at(owner=ALVARO, project_id="p1", as_of=MAY + DAY,
                      known_at=time.time())
    assert sorted(f.object_value for f in both) == [0.032, 0.035]

    pairs = T.contradictions(owner=ALVARO, project_id="p1")
    assert len(pairs) == 1
    assert {pairs[0]["fact_id"], pairs[0]["other_fact_id"]} == {a.fact_id, b.fact_id}
    assert T.prefers("manufacturer_primary", "distributor",
                     claim_kind="product_specification") == "manufacturer_primary"


def test_a_numerical_conflict_between_equal_authorities_is_named_as_one():
    subject = _entity()
    one = _episode(uri="https://m.example/a", digest="ha")
    two = _episode(uri="https://m.example/b", digest="hb")
    T.assert_fact(_fact(subject, one, 0.032, valid_from=MAY))
    second = T.assert_fact(_fact(subject, two, 0.035, valid_from=MAY))
    assert second.cause == "NUMERICAL_CONFLICT"


def test_the_five_causes_are_the_documents_and_a_sixth_is_refused():
    assert set(T.CONTRADICTION_CAUSES) == {
        "TEMPORAL_UPDATE", "SOURCE_DISAGREEMENT", "SCOPE_DISAGREEMENT",
        "ENTITY_RESOLUTION_AMBIGUITY", "NUMERICAL_CONFLICT"}
    subject = _entity()
    a = T.assert_fact(_fact(subject, _episode(digest="ha"), 1)).fact_id
    b = T.assert_fact(_fact(_entity(name="Other"), _episode(digest="hb"), 2)).fact_id
    with pytest.raises(T.TemporalError, match="cause"):
        T.note_contradiction(a, b, cause="VIBES", owner=ALVARO, project_id="p1")


def test_entity_resolution_ambiguity_is_reachable_even_though_nothing_discovers_it():
    """Resolution here is exact, so no code can find an ambiguity — T3 of
    `DOC 02 §13` is where the discovery lands. The cause stays reachable through an
    explicit argument, because a cause no code can emit is a cause no test can cover
    and a later phase would find unreachable for reasons nobody wrote down."""
    subject = _entity()
    T.assert_fact(_fact(subject, _episode(digest="ha"), 0.032, valid_from=MAY))
    second = T.assert_fact(_fact(subject, _episode(digest="hb"), 0.035, valid_from=MAY),
                           subject_ambiguous=True)
    assert second.cause == "ENTITY_RESOLUTION_AMBIGUITY"


# ── source precedence is contextual, which is what `trust_tier` resolved to ──

def test_the_same_two_sources_rank_differently_for_different_claims():
    """`DOC 06 §5`: *jerarquía contextual, no score único* — the manufacturer is strong
    for its own declared dimensions and **not** for an independent comparison of its
    own performance. If this ever returns the same answer twice, `trust_tier` has
    become the single score the document refuses.
    """
    a, b = "manufacturer_primary", "certification_authority"
    assert T.prefers(a, b, claim_kind="product_specification") == a
    assert T.prefers(a, b, claim_kind="independent_performance") == b
    assert T.prefers("distributor", a, claim_kind="availability_or_price") == "distributor"


def test_two_sources_of_the_same_class_have_no_preference():
    """A real answer rather than a coin toss: two distributors disagreeing is not
    resolved by authority, and returning one of them would collapse the conflict."""
    assert T.prefers("distributor", "distributor",
                     claim_kind="product_specification") is None


def test_every_source_class_is_ranked_for_every_claim_kind():
    """A class missing from one ordering would raise at the moment two sources
    disagree, which is the worst possible time to find out."""
    for kind in T.CLAIM_KINDS:
        assert set(T._PRECEDENCE[kind]) == set(T.SOURCE_CLASSES), kind


def test_the_module_implements_the_protocol_doc_02_specifies():
    """`TemporalContextStore` is `DOC 02 §5`'s interface, and it annotated nothing.

    A Protocol nobody uses as a type is documentation that looks like a contract:
    the module can drift away from it and nothing notices. `DOC 02 §5`'s reason for
    declaring it is *so the domain never imports a graph library*, which only holds
    while the module really does answer every method in it.

    Checked by signature and not merely by name: a method that kept its name and
    lost a keyword would satisfy `hasattr` and break every caller. `history` takes
    `owner` and `subject_entity_id`; `facts_at` takes the two clocks that make
    bitemporality work, and getting that pair wrong is the bug F5 shipped and
    caught.
    """
    import inspect

    from app.cognition import temporal as T

    protocol = T.TemporalContextStore
    declared = {name for name in vars(protocol)
                if not name.startswith("_") and callable(getattr(protocol, name))}
    assert declared >= {"ingest_episode", "upsert_entity", "assert_fact",
                        "supersede_fact", "search", "history", "facts_at"}, declared

    missing, mismatched = [], []
    for name in sorted(declared):
        implementation = getattr(T, name, None)
        if implementation is None:
            missing.append(name)
            continue
        # `self` is the protocol method's first parameter and the module function's
        # is not, so compare the keyword-only names, which is where the contract is.
        want = {p for p, s in inspect.signature(getattr(protocol, name)).parameters.items()
                if s.kind is inspect.Parameter.KEYWORD_ONLY}
        have = {p for p, s in inspect.signature(implementation).parameters.items()
                if s.kind is inspect.Parameter.KEYWORD_ONLY}
        if not want <= have:
            mismatched.append(f"{name}: protocol wants {sorted(want - have)}")
    assert missing == [], f"the module does not implement {missing}"
    assert mismatched == [], mismatched
