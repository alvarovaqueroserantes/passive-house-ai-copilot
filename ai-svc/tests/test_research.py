"""Research missions, against `DOC 06`'s own rules and this machine's own limit.

    *No toda consulta web merece una misión.* — `DOC 06 §0`

The development machine has no `BRAVE_SEARCH_API_KEY`, so every egress refuses. That
makes the gold missions of `DOC 06 §18` machine B's to measure, and it makes two of the
document's requirements testable here for real rather than with a double:

  * a mission that cannot search **at all** must refuse to start, because an empty
    report wearing a mission's shape is worse than a clear refusal;
  * a mission that cannot read a *source* must report a coverage gap with a reason,
    because `DOC 06 §10` ends a mission on its coverage contract.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import time

import pytest

from app.cognition import research as R

DAY = 86400.0
ALVARO, CLIENT = "alvaro@example.com", "other@example.com"

ANCHOR = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                  unit="W/(m²K)", value_source="caller")


@pytest.fixture(autouse=True)
def _store():
    R.init_db()
    return R


def _mission(kind="supplier", **kw) -> R.Mission:
    kw.setdefault("anchors", [ANCHOR] if kind in ("supplier", "product") else [])
    return R.plan(objective="certified windows for the Madrid project", kind=kind,
                  owner=ALVARO, project_id="p1", geography="ES/PT", **kw)


def _claim(mission, klass, value, url, source_class, digest, *, age_days=0,
           predicate="HAS_DECLARED_VALUE", subject="Window A") -> R.Claim:
    qid = next(q.id for q in mission.questions if q.klass == klass)
    return R.Claim(
        id=f"c_{digest}_{value}", question_id=qid, subject=subject,
        predicate=predicate, value=value, unit="W/(m²K)", source_url=url,
        retrieved_at=time.time() - age_days * DAY, source_class=source_class,
        content_hash=digest, quote="declared value")


def _finding(mission, klass, url, source_class, digest, *,
             content_state="snippet", age_days=0) -> R.Finding:
    qid = next(q.id for q in mission.questions if q.klass == klass)
    return R.Finding(
        id=f"f_{digest}", question_id=qid, url=url, title="t", snippet="s",
        source_class=source_class, content_state=content_state,
        retrieved_at=time.time() - age_days * DAY, content_hash=digest)


# ── the two operations `DOC 06 §0` separates ────────────────────────────────

def test_the_bounded_crawl_still_exists_and_is_a_different_operation():
    """`DOC 06 §17` keeps `web_search` and `web_open`, and the deployed crawl is the
    right tool for *read this supplier's site*. A mission takes an objective; the
    crawl takes a URL. Nothing was replaced."""
    from app import job_types, jobs_runner

    assert jobs_runner.JOB_WEB_RESEARCH in job_types.known()
    assert jobs_runner.JOB_RESEARCH_MISSION in job_types.known()
    from app import toolkit
    for name in ("web_search", "web_open", "web_research",
                 "start_research_mission"):
        assert name in toolkit.EXECUTORS, name


# ── workbook-first is a refusal (`DOC 06 §3`) ──────────────────────────────

def test_a_supplier_mission_without_a_workbook_anchor_is_refused():
    """The anti-pattern the document writes out in full: *user says "better window" →
    search best windows globally*."""
    with pytest.raises(R.MissionError, match="workbook anchor"):
        R.plan(objective="find better windows", kind="supplier", owner=ALVARO)


def test_an_anchor_with_no_coordinate_is_refused_as_a_paraphrase():
    """A concept name with no address names the component without saying what the file
    requires of it, which is the same failure one step later."""
    with pytest.raises(R.MissionError, match="workbook coordinate"):
        R.plan(objective="x", kind="product", owner=ALVARO,
               anchors=[R.Anchor(concept_id="phpp.windows")])


def test_a_regulation_mission_needs_no_anchor():
    """*What does the standard require* is not a question about one file."""
    mission = _mission(kind="regulation")
    assert [q.klass for q in mission.questions][:2] == ["AUTHORITY", "SPECIFICATION"]


def test_the_constraint_carries_the_files_own_number_and_reads_as_words():
    mission = _mission()
    discovery = next(q for q in mission.questions if q.klass == "DISCOVERY")
    assert "0.85 W/(m²K)" in discovery.text
    # The concept's canonical name, from F4's registry — `phpp.windows` is an
    # identifier and a query built out of identifiers finds nothing.
    assert "phpp." not in discovery.text
    assert "Windows" in discovery.text or "window" in discovery.text.lower()


def test_where_a_target_came_from_is_carried_not_flattened():
    """This repository's own doctrine, applied to a research constraint: a limit from
    `toolkit._PH_CRITERIA` is published as `limit_source: "bodye_constant"` and an answer
    may never flatten that. A caller-typed 0.58 for 0.85 finds plausible wrong
    suppliers."""
    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    anchors = R.report(mission.id, owner=ALVARO)["anchors"]
    assert anchors[0]["value_source"] == "caller"


def test_a_value_with_no_unit_is_refused():
    """A number without its unit is the failure `pure.op_arithmetic` refuses by
    name."""
    with pytest.raises(R.MissionError, match="value and its unit|must be"):
        R.resolve_anchors(concepts=["heating_demand"], workbook_sha="s",
                          targets={"heating_demand": 15})


def test_a_value_source_for_a_value_that_does_not_exist_is_refused():
    with pytest.raises(R.MissionError, match="source for nothing"):
        R.plan(objective="x", kind="technical", owner=ALVARO,
               anchors=[R.Anchor(concept_id="phpp.roof", coordinate="A1",
                                 value_source="workbook")])


# ── question decomposition (`DOC 06 §4`) ───────────────────────────────────

def test_the_eight_question_classes_are_the_documents():
    assert R.QUESTION_CLASSES == (
        "DISCOVERY", "SPECIFICATION", "AUTHORITY", "AVAILABILITY", "COMPATIBILITY",
        "PRICE_OR_COMMERCIAL", "COUNTEREVIDENCE", "FRESHNESS")


def test_every_mission_kind_carries_a_counterevidence_question():
    """`DOC 06 §4` requires one for high-impact missions. A mission that only looks
    for agreement finds it, so every kind here has one and it is not optional."""
    for kind in R.MISSION_KINDS:
        mission = _mission(kind=kind, high_impact=True)
        counter = [q for q in mission.questions if q.klass == "COUNTEREVIDENCE"]
        assert len(counter) == 1, kind
        assert not counter[0].optional, kind


def test_a_question_says_what_counts_as_an_answer():
    """`DOC 06 §10`'s checklist has `[✓] product discovered` beside `[✓] relevant
    property extracted`. Those are not the same kind of answer: discovery is answered
    by finding sources, a specification only by a value."""
    mission = _mission()
    by_class = {q.klass: q for q in mission.questions}
    assert by_class["DISCOVERY"].satisfied_by == "sources"
    assert by_class["SPECIFICATION"].satisfied_by == "claims"
    assert by_class["SPECIFICATION"].requires_primary_source


def test_an_unknown_mission_kind_is_refused():
    with pytest.raises(R.MissionError, match="not a mission kind"):
        R.plan(objective="x", kind="vibes", owner=ALVARO)


# ── the acquisition contract (`DOC 06 §6`) ─────────────────────────────────

def test_a_snippet_is_never_full_however_long_it_is():
    """`DOC 06 §6` in as many words: *no inferir `full_content` por longitud del
    snippet*. The deployed `WebResult` has no `content_state` at all, so a caller
    wanting to quote could only look at the length."""
    class Row:
        title = "Product X datasheet"
        snippet = "x" * 8000
        content_hash = None
        class url:
            canonical = "https://m.example/x.pdf"

    acquired = R.result_from_provider(Row(), provider="brave")
    assert acquired.content_state == "snippet"
    assert acquired.requires_fetch is True
    assert acquired.quotable is False


def test_full_without_content_is_refused_and_so_is_content_without_full():
    with pytest.raises(R.MissionError, match="no content"):
        R.SearchResult(url="u", title="t", snippet="s", provider="p",
                       retrieved_at=1.0, content_state="full")
    with pytest.raises(R.MissionError, match="say `full`"):
        R.SearchResult(url="u", title="t", snippet="s", provider="p",
                       retrieved_at=1.0, content_state="snippet", content="body")


def test_only_a_fetch_reaches_full():
    base = R.SearchResult(url="u", title="t", snippet="s", provider="p",
                          retrieved_at=1.0)
    full = R.fetched(base, content="lambda = 0.032", content_hash="h1")
    assert full.quotable and full.content_state == "full"
    assert R.unavailable(base).content_state == "unavailable"
    with pytest.raises(R.MissionError, match="empty body"):
        R.fetched(base, content="   ", content_hash="h")


def test_a_quote_with_no_content_hash_is_refused():
    """The only reason to keep a quote is to re-audit it after the page changes."""
    with pytest.raises(R.MissionError, match="re-audited"):
        R.Claim(id="c", question_id="q", subject="s", predicate="HAS_DECLARED_VALUE",
                value=1, source_url="u", retrieved_at=1.0, quote="a claim")


# ── source classes (`DOC 06 §5`) ───────────────────────────────────────────

def test_an_unrecognised_domain_is_the_class_that_cannot_satisfy_a_primary_question():
    """Guessing upwards would let a blog satisfy the question that exists to demand a
    datasheet."""
    assert R.classify_source("https://someblog.example/windows") == "secondary_article"
    assert R.classify_source("https://passivehouse.com/x") == "certification_authority"
    assert R.classify_source("https://www.boe.es/x") == "official_registry"


def test_a_declared_class_is_still_validated():
    assert R.classify_source("https://x.example", declared="manufacturer_primary") \
        == "manufacturer_primary"
    with pytest.raises(R.MissionError, match="not a source class"):
        R.classify_source("https://x.example", declared="the_vibes")


# ── cross-validation: six states, three axes (`DOC 06 §9`) ─────────────────

def test_the_six_states_are_the_documents():
    assert set(R.CROSS_VALIDATION_STATES) == {
        "SUPPORTED_BY_ONE_SOURCE", "CORROBORATED", "CONTRADICTED", "STALE",
        "PRIMARY_SOURCE_AVAILABLE", "SECONDARY_ONLY"}


def test_corroboration_survives_a_contradiction():
    """The real case: a manufacturer and its datasheet agree, a forum disputes them.
    `agreement` can hold one name and picks `CONTRADICTED`, which throws the
    corroboration away — so the counts are carried beside it."""
    mission = _mission()
    claims = [
        _claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
               "manufacturer_primary", "h1"),
        _claim(mission, "SPECIFICATION", 0.78, "https://d.example/a",
               "technical_datasheet", "h2"),
        _claim(mission, "SPECIFICATION", 0.90, "https://forum.example/a",
               "forum_community", "h3"),
    ]
    v = R.classify(claims[0], claims)
    assert v.agreement == "CONTRADICTED"
    assert v.corroborating == 2 and v.contradicting == 1
    assert v.sourcing == "PRIMARY_SOURCE_AVAILABLE"
    assert v.states() == {"CONTRADICTED", "PRIMARY_SOURCE_AVAILABLE"}


def test_two_urls_for_one_document_are_not_corroboration():
    """Distinct content hashes, the same rule `temporal.independent_sources` uses:
    the appearance of corroboration is worse than its absence."""
    mission = _mission()
    claims = [
        _claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
               "manufacturer_primary", "same"),
        _claim(mission, "SPECIFICATION", 0.78, "https://mirror.example/a.pdf",
               "manufacturer_primary", "same"),
    ]
    assert R.classify(claims[0], claims).agreement == "SUPPORTED_BY_ONE_SOURCE"


def test_only_secondary_sources_say_so():
    mission = _mission()
    claims = [_claim(mission, "SPECIFICATION", 0.78, "https://blog.example/a",
                     "secondary_article", "h1")]
    v = R.classify(claims[0], claims)
    assert v.sourcing == "SECONDARY_ONLY"
    assert "SECONDARY_ONLY" in v.states()


# ── freshness by class, never a universal TTL (`DOC 06 §15`) ───────────────

def test_a_standard_does_not_go_stale_on_a_schedule():
    """`DOC 06 §15`: standards are version/event driven. Guessing a TTL would mark a
    current criterion stale on its first birthday."""
    assert R.FRESHNESS_DAYS[R.freshness_class("AUTHORITY")] is None
    assert not R.is_stale(retrieved_at=time.time() - 5000 * DAY,
                          question_class="AUTHORITY")


def test_availability_goes_stale_quickly_and_a_specification_does_not():
    old = time.time() - 60 * DAY
    assert R.is_stale(retrieved_at=old, question_class="AVAILABILITY")
    assert not R.is_stale(retrieved_at=old, question_class="SPECIFICATION")


def test_a_missions_own_freshness_contract_overrides_the_class():
    old = time.time() - 60 * DAY
    assert R.is_stale(retrieved_at=old, question_class="SPECIFICATION",
                      freshness_days=30)


# ── coverage ends the mission, not a URL count (`DOC 06 §10`) ──────────────

def test_a_discovery_question_is_met_by_finding_sources():
    mission = _mission()
    findings = [
        _finding(mission, "DISCOVERY", "https://a.example/1", "secondary_article", "h1"),
        _finding(mission, "DISCOVERY", "https://b.example/2", "secondary_article", "h2"),
    ]
    records = {r.klass: r for r in R.coverage(mission, findings=findings)}
    assert records["DISCOVERY"].state == "met"
    assert records["DISCOVERY"].mark == "[✓]"
    assert records["DISCOVERY"].independent_sources == 2


def test_a_specification_question_found_but_not_read_says_exactly_that():
    """The honest state of a mission with no claim extractor: sources found, no value
    extracted. `DOC 06 §10`'s *útil y explícitamente incompleto*."""
    mission = _mission()
    findings = [_finding(mission, "SPECIFICATION", "https://m.example/a.pdf",
                         "manufacturer_primary", "h1", content_state="full")]
    records = {r.klass: r for r in R.coverage(mission, findings=findings)}
    spec = records["SPECIFICATION"]
    assert spec.state == "missing"
    assert "no value extracted" in spec.reason
    assert "EXTRACT_CLAIMS" in spec.reason


def test_a_source_that_could_not_be_read_is_a_different_gap_from_finding_nothing():
    mission = _mission()
    found_nothing = R.coverage(mission)
    could_not_look = R.coverage(mission, unreachable=["https://a.example/1"])
    assert "no source answered" in found_nothing[0].reason
    assert "could not be read" in could_not_look[0].reason


def test_a_primary_source_requirement_is_not_satisfied_by_reporting():
    mission = _mission()
    claims = [_claim(mission, "AUTHORITY", "BODYE", "https://blog.example/a",
                     "secondary_article", "h1", predicate="IS_CERTIFIED_BY"),
              _claim(mission, "AUTHORITY", "BODYE", "https://news.example/a",
                     "secondary_article", "h2", predicate="IS_CERTIFIED_BY")]
    records = {r.klass: r for r in R.coverage(mission, claims)}
    assert records["AUTHORITY"].state == "partial"
    assert "no primary source" in records["AUTHORITY"].reason


def test_one_source_does_not_satisfy_a_two_source_contract():
    mission = _mission()
    claims = [_claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
                     "manufacturer_primary", "h1")]
    records = {r.klass: r for r in R.coverage(mission, claims)}
    assert records["SPECIFICATION"].state == "partial"
    assert "the contract asks for 2" in records["SPECIFICATION"].reason


def test_a_gap_with_no_reason_cannot_be_constructed():
    """A gap the user cannot read is a gap nobody can act on."""
    with pytest.raises(R.MissionError, match="no reason"):
        R.CoverageRecord(question_id="q", klass="DISCOVERY", state="missing")
    # ...and `met` needs none.
    assert R.CoverageRecord(question_id="q", klass="DISCOVERY", state="met").mark \
        == "[✓]"


def test_an_optional_question_does_not_block_completion():
    """Availability and price are optional: a mission can be useful without them, and
    a contract nothing can satisfy never finishes."""
    mission = _mission()
    claims = [_claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
                     "manufacturer_primary", "h1"),
              _claim(mission, "SPECIFICATION", 0.78, "https://d.example/a",
                     "technical_datasheet", "h2"),
              _claim(mission, "AUTHORITY", "BODYE", "https://passivehouse.com/db",
                     "certification_authority", "h3", predicate="IS_CERTIFIED_BY"),
              _claim(mission, "AUTHORITY", "BODYE", "https://passiv.de/db",
                     "certification_authority", "h4", predicate="IS_CERTIFIED_BY")]
    findings = [
        _finding(mission, "DISCOVERY", "https://a.example/1", "secondary_article", "h5"),
        _finding(mission, "DISCOVERY", "https://b.example/2", "secondary_article", "h6"),
        _finding(mission, "COMPATIBILITY", "https://a.example/3", "secondary_article", "h7"),
        _finding(mission, "COMPATIBILITY", "https://b.example/4", "secondary_article", "h8"),
        _finding(mission, "COUNTEREVIDENCE", "https://c.example/5", "secondary_article", "h9"),
        _finding(mission, "COUNTEREVIDENCE", "https://d.example/6", "secondary_article", "h10"),
    ]
    records = R.coverage(mission, claims, findings=findings)
    state, why = R.outcome(mission, records)
    assert state == "complete", [(r.klass, r.state, r.reason) for r in records]
    # Availability was never answered and the mission is still complete.
    assert {r.klass: r.state for r in records}["AVAILABILITY"] == "missing"


def test_a_mission_that_met_nothing_is_partial_and_not_failed():
    """`partial` is terminal on purpose. A mission that ran and found little is
    finished and incomplete, which is not the same as failed."""
    mission = _mission()
    state, why = R.outcome(mission, R.coverage(mission))
    assert state == "partial"
    assert "no required question was met" in why


def test_a_mission_with_no_required_questions_run_is_failed():
    mission = _mission()
    assert R.outcome(mission, ())[0] == "failed"


def test_a_contradiction_keeps_the_question_open_when_the_contract_asks():
    mission = _mission()
    claims = [
        R.Claim(**{**_claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
                            "manufacturer_primary", "h1").__dict__,
                   "validation": "CONTRADICTED"}),
        R.Claim(**{**_claim(mission, "SPECIFICATION", 0.90, "https://forum.example/a",
                            "forum_community", "h2").__dict__,
                   "validation": "CONTRADICTED"}),
    ]
    records = {r.klass: r for r in R.coverage(mission, claims)}
    assert "disputed" in records["SPECIFICATION"].reason
    # …and not when the mission turned the check off.
    relaxed = _mission(contradiction_check=False)
    relaxed_claims = [R.Claim(**{**c.__dict__,
                                 "question_id": next(q.id for q in relaxed.questions
                                                     if q.klass == "SPECIFICATION")})
                      for c in claims]
    assert "disputed" not in {r.klass: r for r in R.coverage(
        relaxed, relaxed_claims)}["SPECIFICATION"].reason


# ── into Brain C as candidates (`DOC 06 §8`, `§13`) ────────────────────────

def test_a_claim_enters_brain_c_as_a_candidate_and_never_as_approved():
    from app.cognition import temporal as T

    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    claim = _claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
                   "manufacturer_primary", "h1")
    published = R.publish(mission, [claim])
    assert published[0]["published"] is True

    facts = T.search(owner=ALVARO, project_id="p1")
    assert len(facts) == 1
    assert facts[0].approval_state == "candidate_external"
    assert facts[0].authority_class == "manufacturer_primary"


def test_the_citable_source_is_the_page_and_not_the_missions_summary():
    """`DOC 06 §13`: *no citar el resumen de Research Agent cuando existe la fuente
    primaria subyacente.*"""
    from app.cognition import temporal as T

    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    claim = _claim(mission, "SPECIFICATION", 0.78, "https://m.example/a.pdf",
                   "manufacturer_primary", "h1")
    fact_id = R.publish(mission, [claim])[0]["fact_id"]
    ref = T.source_ref(fact_id, owner=ALVARO, project_id="p1")
    assert ref["source_uri"] == "https://m.example/a.pdf"
    assert ref["content_hash"] == "h1"
    # The mission is in the episode's audit trail, not in the citation.
    R.record_claim(mission.id, claim, brain_c_fact_id=fact_id)
    assert R.report(mission.id, owner=ALVARO)["claims"][0]["cite"] == \
        "https://m.example/a.pdf"


def test_a_predicate_outside_the_closed_set_is_reported_rather_than_coined():
    """A claim's predicate comes from extraction, which is a model's judgement.
    `DOC 02 §2.2` permits a learned vocabulary layer only after curation, so a coined
    predicate must not become stable schema — and the mission found something it
    cannot express, which is a finding about the vocabulary."""
    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    claim = R.Claim(**{**_claim(mission, "SPECIFICATION", 1, "https://m.example/a",
                                "manufacturer_primary", "h1").__dict__,
                       "predicate": "HAS_VIBE"})
    result = R.publish(mission, [claim])[0]
    assert result["published"] is False
    # F6's own refusal, by its own words. Breaking this check on purpose showed the
    # claim was still refused — by `temporal.assert_fact`, which validates the same
    # predicate registry one layer down. Two layers refusing is defence in depth and
    # this assertion was reading the wrong one, which is a test that cannot fail for
    # the reason it claims.
    assert "not in CLAIM_PREDICATES" in result["reason"]
    assert "HAS_VIBE" in result["reason"]


def test_the_temporal_store_refuses_a_coined_predicate_too():
    """The layer below, asserted separately so neither test stands in for the other."""
    from app.cognition import temporal as T

    ep = T.ingest_episode(T.Episode(
        id="", owner=ALVARO, project_id="p1", source_type="web_page",
        source_uri="https://x.example", content_hash="h", captured_at=time.time(),
        source_class="manufacturer_primary"))
    subject = T.upsert_entity(T.Entity(id="", type="Product", name="W", owner=ALVARO,
                                       scope="project", project_id="p1"))
    with pytest.raises(T.TemporalError, match="prescribed predicate"):
        T.assert_fact(T.Fact(
            id="", subject_entity_id=subject, predicate="HAS_VIBE", object_value=1,
            valid_from=time.time(), observed_at=time.time(), source_episode_id=ep,
            owner=ALVARO, project_id="p1", scope="project",
            authority_class="manufacturer_primary"))


def test_an_import_seeds_the_concept_bindings_a_mission_needs():
    """The half F4 left out, and the half this phase nearly left untested.

    F4 built `workbook_bindings` and `seed_from_named_ranges` and **nothing in
    production called the second one**, so every concept's Brain A facet was empty on
    a real file — which made a supplier mission impossible to plan, because
    `DOC 06 §3` refuses one with no anchor. Breaking the seeding on purpose left every
    F6 test green, which is how this test came to exist.
    """
    from app import phpp_graph_store as store
    from app.cognition import bindings

    store._seed_concept_bindings(
        "file-abc", {"content_sha256": "sha-xyz"},
        ["Output_Heizwaerme_Monatsverfahren", "Nothing_Anybody_Declared"])

    bound = bindings.bindings_for("sha-xyz", "phpp.heating_demand")
    assert [b.coordinate for b in bound] == ["Output_Heizwaerme_Monatsverfahren"]
    assert bound[0].binding_method == bindings.BY_NAMED_RANGE

    # Keyed on the storage key, so two byte-identical uploads share one set of
    # bindings exactly as they share one graph artifact.
    assert bindings.bindings_for("file-abc", "phpp.heating_demand") == ()

    anchors = R.resolve_anchors(concepts=["heating_demand"], workbook_sha="sha-xyz",
                                targets={"heating_demand": (15, "kWh/(m²a)")})
    assert anchors and anchors[0].coordinate == "Output_Heizwaerme_Monatsverfahren"
    # …and the mission that was impossible before it can now be planned.
    assert R.plan(objective="insulation to reach the target", kind="product",
                  owner=ALVARO, anchors=anchors).questions


def test_seeding_can_never_fail_an_import():
    """A workbook whose concepts do not bind has fewer answerable questions. A
    workbook that would not import because a binding table refused a row is a customer
    who cannot use the product."""
    from app import phpp_graph_store as store

    store._seed_concept_bindings("f", None, ["x"])          # meta=None
    store._seed_concept_bindings("f", {}, [None, 1, "x"])   # junk names
    store._seed_concept_bindings("f", {"content_sha256": ""}, [])


def test_every_claim_predicate_is_prescribed_in_the_temporal_registry():
    """Two lists that mean the same thing drift; these are derived from one."""
    from app.cognition import temporal as T

    for predicate in R.CLAIM_PREDICATES:
        assert predicate in T._predicates(), predicate


def test_a_claim_with_no_content_hash_is_not_published():
    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    claim = R.Claim(id="c", question_id=mission.questions[0].id, subject="s",
                    predicate="HAS_DECLARED_VALUE", value=1,
                    source_url="https://x.example", retrieved_at=time.time(),
                    source_class="manufacturer_primary")
    result = R.publish(mission, [claim])[0]
    assert result["published"] is False and "re-audited" in result["reason"]


# ── the machine's own limit, as a test ─────────────────────────────────────

def test_a_mission_refuses_to_run_with_no_search_provider():
    """Real here rather than with a double: this machine has no
    `BRAVE_SEARCH_API_KEY`, so `configured_provider()` returns `None`.

    Refused rather than reported as empty coverage. An empty report wearing a
    mission's shape tells the user the mission ran.
    """
    from app import web_search

    assert web_search.configured_provider() is None, (
        "this test asserts the behaviour of an unconfigured machine; with a key "
        "configured it should be skipped, not silently inverted")
    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    with pytest.raises(R.MissionError, match="not configured"):
        R.run(mission)


def test_a_source_that_cannot_be_read_becomes_a_coverage_gap_not_a_crash(monkeypatch):
    """The other half, which needs a double: a mission that *can* search but cannot
    read a primary source reports the gap. `DOC 06 §10` ends a mission on coverage."""
    from app import web_search

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return [_row("https://m.example/a.pdf")]

    def _row(url):
        class Row:
            title = "datasheet"
            snippet = "declared values"
            content_hash = None
            class url_obj:
                pass
        Row.url = type("U", (), {"canonical": url})
        return Row

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(web_search, "open_web_url",
                        lambda *a, **k: (_ for _ in ()).throw(
                            web_search.WebSearchError("robots.txt disallows")))

    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    result = R.run(mission)

    assert result["state"] == "partial"
    assert result["unreachable"], "an unread primary source must be recorded"
    assert any("robots" in e.get("error", "") for e in result["errors"])
    marks = {c["class"]: c["state"] for c in result["coverage"]}
    assert marks["SPECIFICATION"] in ("missing", "partial")
    # And the mission is finished, readable, and says why.
    report = R.report(mission.id, owner=ALVARO)
    assert report["state"] == "partial" and report["summary"]


def test_a_mission_report_is_owner_scoped():
    mission = _mission()
    R.save(mission, anchors=[ANCHOR])
    assert R.report(mission.id, owner=ALVARO) is not None
    assert R.report(mission.id, owner=CLIENT) is None
    with pytest.raises(R.MissionError, match="cross tenants"):
        R.report(mission.id, owner="")
    with pytest.raises(R.MissionError, match="cross tenants"):
        R.findings_of(mission.id, owner="")


def test_the_source_budget_stops_the_mission(monkeypatch):
    from app import web_search

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return [type("R", (), {"title": "t", "snippet": "s", "content_hash": None,
                                   "url": type("U", (), {"canonical": f"https://x{i}.example"})})
                    for i in range(4)]

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    mission = _mission(max_sources=2)
    R.save(mission, anchors=[ANCHOR])
    result = R.run(mission, fetch_primary=False)
    assert result["searched"] == 2
    assert any("budget" in e.get("error", "") for e in result["errors"])


# ── the executor, which is how a turn reaches a mission ────────────────────

def test_the_tool_refuses_outside_research_mode():
    from app import toolkit

    result = toolkit.start_research_mission(
        {"objective": "certified windows", "kind": "supplier"}, {"web_mode": "off"})
    assert result["info"]["code"] == "WEB_DISABLED"


def test_the_tool_refuses_an_argument_it_does_not_own():
    """The workbook, its coordinates and the project come from the conversation.
    `DOC 06 §3`: a caller-supplied coordinate is a caller's claim about the file."""
    from app import toolkit

    for extra in ({"coordinate": "Fenster!K42"}, {"project_id": "someone-elses"},
                  {"workbook_sha": "abc"}):
        result = toolkit.start_research_mission(
            {"objective": "x", "kind": "supplier", **extra}, {"web_mode": "research"})
        assert result["info"]["code"] == "VALUE_INVALID", extra
        assert "accepts only" in result["error"]


def test_the_tool_refuses_without_a_conversation_it_can_attribute():
    """A mission with no owned conversation has no project, so no workbook, so no
    anchor — and `save_web_knowledge`'s context rule applies to every egress path."""
    from app import toolkit

    result = toolkit.start_research_mission(
        {"objective": "certified windows", "kind": "supplier"},
        {"web_mode": "research", "owner": ALVARO, "conversation_id": ""})
    assert result["error"]
    assert result["info"]["code"] in ("NOT_OBSERVED", "OWNER_SCOPE", "VALUE_INVALID",
                                      "WEB_UNAVAILABLE")


def test_the_tool_surfaces_the_missions_own_refusal(monkeypatch):
    """A refused plan is a refusal the model can act on: it names the missing anchor
    rather than failing as an opaque server error."""
    from app import job_types, toolkit, web_knowledge

    monkeypatch.setattr(web_knowledge, "validate_context",
                        lambda **kw: None)

    def _raise(*a, **k):
        raise R.MissionError("a supplier mission needs at least one workbook anchor")

    monkeypatch.setattr(job_types, "start", _raise)
    result = toolkit.start_research_mission(
        {"objective": "find better windows", "kind": "supplier"},
        {"web_mode": "research", "owner": ALVARO, "conversation_id": "c1"})
    assert result["info"]["code"] == "VALUE_INVALID"
    assert "workbook anchor" in result["error"]


def test_the_tool_mints_no_evidence():
    """It returns a job handle. `DOC 06 §13` lets a mission *report* carry web
    EvidenceRefs, and the handle is not the report — a ref for a mission that has not
    run yet would be citable before anything was read."""
    from app import toolkit
    import inspect

    source = inspect.getsource(toolkit.start_research_mission)
    assert "evidence.result(" in source
    # The second argument is the ref list, and it is empty.
    assert "}, [])" in source
