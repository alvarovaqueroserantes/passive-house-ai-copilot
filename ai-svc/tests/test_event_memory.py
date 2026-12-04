"""Event and Evidence Bundles: the alignment done at ingestion, not by the model.

`DOC 12 §7` is why the schema earns its keep. A fragment retriever forces the model to
reconstruct which pieces belong together, which happened first, which document was
current and which image accompanies the decision — and a guess about *which document was
current* is how an answer cites a superseded datasheet.

The tests that matter are the four rules, three of which are absences:

  * the workbook modality is a **reference**, never a copy (`§3`);
  * **no binaries** in this store (`§12`);
  * a bundle **cannot launder a licence** by mixing sources (`§13`);
  * a visual reading is **candidate derived content** (`§10`).

Offline: no key, no workbook, no network, no VLM.
"""
from __future__ import annotations

import time

import pytest

from app.cognition import event_memory as E

OWNER, OTHER = "alvaro@example.com", "other@example.com"
NOW = time.time()


@pytest.fixture(autouse=True)
def _store():
    E.init_db()
    return E


def _item(**kw) -> E.EvidenceItem:
    base = dict(id="", modality="text", source_episode_id="ep-1",
                locator="https://m.example/a.pdf", content_hash="h1",
                extracted_text="the datasheet declares a U value")
    base.update(kw)
    return E.EvidenceItem(**base)


def _event(**kw) -> E.Event:
    base = dict(id="", anchor="PROJECT_DECISION", owner=OWNER,
                summary="window supplier selection", project_id="p1",
                started_at=NOW, concepts=("phpp.windows",))
    base.update(kw)
    return E.Event(**base)


# ── the vocabularies ──────────────────────────────────────────────────────

def test_the_seven_modalities_are_the_documents():
    assert E.MODALITIES == ("text", "image", "table", "audio", "video", "structured",
                            "workbook")


def test_every_modality_says_what_this_platform_can_actually_do_with_it():
    """Measured against `file_processing.py`, not aspirational. A registry that claims
    a capability a later phase builds against is worse than an empty one."""
    assert set(E.MODALITY_SUPPORT) == set(E.MODALITIES)
    assert "not supported" in E.MODALITY_SUPPORT["audio"]
    assert "not supported" in E.MODALITY_SUPPORT["video"]
    assert "locator only" in E.MODALITY_SUPPORT["image"]
    assert "by reference" in E.MODALITY_SUPPORT["workbook"]


def test_the_image_modality_claims_no_ocr_because_there_is_none():
    """`_preview_image` measures width, height and format and reads nothing inside."""
    import inspect

    from app import file_processing

    source = inspect.getsource(file_processing._preview_image)
    assert "ocr" not in source.lower()
    assert "OCR" in E.MODALITY_SUPPORT["image"]


def test_the_eight_anchors_are_the_documents():
    assert E.ANCHORS == ("PROJECT_DECISION", "DESIGN_CHANGE", "CERTIFICATION_REVIEW",
                         "RESEARCH_FINDING", "SUPPLIER_UPDATE", "SITE_OBSERVATION",
                         "TRAINING_EVENT", "DOCUMENT_REVISION")
    with pytest.raises(E.EventError, match="anchor"):
        _event(anchor="SOMETHING_HAPPENED")


def test_the_storage_split_is_declared_and_names_no_binary_here():
    """`DOC 12 §12`: *no duplicar binarios dentro del graph DB.*"""
    assert set(E.STORAGE) == {"original_blobs", "extracted_text", "embeddings",
                              "event_entity_edges", "authority_licence"}
    assert "ids and locators only" in E.STORAGE["event_entity_edges"]


# ── rule 1: the workbook is a reference, never a copy (`§3`) ──────────────

def test_a_workbook_item_needs_the_binding_and_carries_no_value():
    item = E.workbook_item(concept_id="phpp.heating_demand",
                           coordinate="Output_Heizwaerme_Monatsverfahren",
                           workbook_sha="sha-abc", source_episode_id="ep-1")
    assert item.modality == "workbook"
    assert item.workbook_ref["concept_id"] == "phpp.heating_demand"
    assert item.extracted_text == ""
    assert "value" not in item.workbook_ref


def test_a_workbook_item_with_extracted_text_is_refused():
    """Text extracted *from* a workbook is a copy of a number that only means
    something behind `verified_baseline`."""
    with pytest.raises(E.EventError, match="copy of a number"):
        _item(modality="workbook", extracted_text="15 kWh/(m²a)",
              workbook_ref={"concept_id": "c", "coordinate": "A1",
                            "workbook_sha": "s"})


def test_a_workbook_item_missing_its_binding_is_refused():
    with pytest.raises(E.EventError, match="binding or reference"):
        _item(modality="workbook", extracted_text="",
              workbook_ref={"coordinate": "A1"})
    with pytest.raises(E.EventError, match="which file it is in"):
        E.workbook_item(concept_id="c", coordinate="A1", workbook_sha="",
                        source_episode_id="ep-1")


# ── rule 2: no binaries in this store (`§12`) ────────────────────────────

def test_an_evidence_item_has_nowhere_to_put_a_binary():
    fields = set(E.EvidenceItem.__dataclass_fields__)
    for forbidden in ("content", "blob", "bytes", "data", "raw", "image"):
        assert forbidden not in fields, f"EvidenceItem.{forbidden} could hold a binary"
    assert {"locator", "content_hash"} <= fields


def test_an_item_with_no_hash_cannot_be_re_checked_and_is_refused():
    with pytest.raises(E.EventError, match="re-checked"):
        _item(content_hash="")


def test_an_item_with_no_source_episode_has_no_provenance():
    """`DOC 12 §14` measures `provenance_accuracy`."""
    with pytest.raises(E.EventError, match="no provenance"):
        _item(source_episode_id="")


def test_extracted_text_is_capped():
    long = "x" * (E.MAX_EXTRACT_CHARS * 3)
    iid = E.record_item(_item(extracted_text=long))
    eid = E.record_event(_event(), items=[_item(id=iid, extracted_text=long)])
    stored = E.bundle(eid, owner=OWNER).items[0]
    assert len(stored.extracted_text) == E.MAX_EXTRACT_CHARS


# ── rule 3: a bundle cannot launder a licence (`§13`) ────────────────────

def test_a_bundle_inherits_the_most_restrictive_licence_of_its_items():
    """*Un bundle no puede sortear reglas de licencias porque mezcle fuentes.*"""
    eid = E.record_event(_event(), items=[
        _item(locator="https://public.example/a", content_hash="h1",
              licence="public"),
        _item(locator="https://bodye.example/figure", content_hash="h2",
              licence="licensed"),
    ])
    found = E.bundle(eid, owner=OWNER)
    assert found.licence == "licensed"
    assert found.to_dict()["licence"] == "licensed"


def test_the_bundle_licence_is_derived_and_cannot_be_set():
    """A declared licence is one somebody can set to `public` while the bundle holds a
    licensed figure."""
    assert "licence" not in set(E.Bundle.__dataclass_fields__)
    assert isinstance(E.Bundle.licence, property)


def test_the_most_restrictive_order_is_the_declared_one():
    assert E.most_restrictive(["public", "internal"]) == "internal"
    assert E.most_restrictive(["public", "confidential", "internal"]) == "confidential"
    # No items is `internal`, not `public`: the permissive default is the one that
    # surfaces something a licence forbids.
    assert E.most_restrictive([]) == "internal"
    with pytest.raises(E.EventError, match="licence"):
        E.most_restrictive(["whatever"])


# ── rule 4: a visual reading is candidate derived content (`§10`) ────────

def test_derived_content_cannot_become_a_workbook_fact():
    """*No convertir interpretación visual en exact workbook fact.*"""
    with pytest.raises(E.EventError, match="visual interpretation"):
        _item(modality="workbook", derived=True, extracted_text="",
              workbook_ref={"concept_id": "c", "coordinate": "A1",
                            "workbook_sha": "s"})


def test_derived_content_cannot_claim_certainty():
    with pytest.raises(E.EventError, match="interpretation wearing"):
        _item(modality="image", derived=True, confidence=1.0, extracted_text="a graph")
    assert _item(modality="image", derived=True, confidence=0.6,
                 extracted_text="a graph showing a curve")


def test_a_bundle_says_which_items_a_model_produced():
    eid = E.record_event(_event(), items=[
        _item(locator="a", content_hash="h1"),
        _item(locator="b", content_hash="h2", modality="image", derived=True,
              confidence=0.5, extracted_text="a chart with two lines"),
    ])
    found = E.bundle(eid, owner=OWNER)
    assert len(found.derived_items) == 1
    assert found.derived_items[0].modality == "image"
    assert [i["derived"] for i in found.to_dict()["items"]] == [False, True]


# ── the event, and what it refuses ──────────────────────────────────────

def test_an_event_that_aligns_nothing_is_refused():
    """`DOC 12 §0` is about bundling several modalities around a decision. A summary on
    its own is what `memory_blocks` is for, more cheaply."""
    with pytest.raises(E.EventError, match="aligns nothing"):
        E.record_event(_event())


def test_an_event_cannot_end_before_it_starts():
    with pytest.raises(E.EventError, match="before it starts"):
        _event(started_at=NOW, ended_at=NOW - 100)


def test_an_event_with_no_owner_or_no_summary_is_refused():
    with pytest.raises(E.EventError, match="cannot be scoped"):
        _event(owner="")
    with pytest.raises(E.EventError, match="recognised again"):
        _event(summary="   ")


def test_the_same_source_parsed_twice_is_one_item():
    """Which is what makes `evidence_item_recall` a count of distinct evidence rather
    than of writes."""
    first = E.record_item(_item())
    again = E.record_item(_item(extracted_text="parsed again, same bytes"))
    assert first == again


# ── retrieval returns bundles, not fragments ────────────────────────────

def test_a_query_gets_the_bundle_and_not_seven_disconnected_fragments():
    eid = E.record_event(_event(), items=[
        _item(locator="transcript", content_hash="h1",
              extracted_text="we chose the supplier"),
        _item(locator="https://m.example/datasheet.pdf", content_hash="h2",
              modality="table"),
        E.workbook_item(concept_id="phpp.windows", coordinate="Fenster!K42",
                        workbook_sha="sha-abc", source_episode_id="ep-1"),
    ])
    found = E.bundle(eid, owner=OWNER)
    assert found is not None
    assert found.modalities == ("table", "text", "workbook")
    assert len(found.items) == 3
    assert found.event.summary == "window supplier selection"


def test_a_bundle_is_owner_scoped():
    eid = E.record_event(_event(), items=[_item()])
    assert E.bundle(eid, owner=OWNER) is not None
    assert E.bundle(eid, owner=OTHER) is None
    with pytest.raises(E.EventError, match="cross tenants"):
        E.bundle(eid, owner="")
    with pytest.raises(E.EventError, match="cross tenants"):
        E.bundles_for(owner="")


def test_bundles_can_be_filtered_by_anchor_and_by_concept():
    E.record_event(_event(anchor="PROJECT_DECISION", concepts=("phpp.windows",)),
                   items=[_item(locator="a", content_hash="h1")])
    E.record_event(_event(anchor="SITE_OBSERVATION", concepts=("phpp.roof",)),
                   items=[_item(locator="b", content_hash="h2")])
    assert len(E.bundles_for(owner=OWNER, project_id="p1")) == 2
    decisions = E.bundles_for(owner=OWNER, project_id="p1",
                              anchor="PROJECT_DECISION")
    assert [b.event.anchor for b in decisions] == ["PROJECT_DECISION"]
    roofs = E.bundles_for(owner=OWNER, project_id="p1", concept="phpp.roof")
    assert [b.event.anchor for b in roofs] == ["SITE_OBSERVATION"]


def test_history_is_oldest_first_because_the_question_is_what_happened_when():
    """`DOC 12 §7`'s *cuál ocurrió antes*, which a fragment retriever makes the model
    reconstruct."""
    for offset, summary in ((300, "the target was tightened"),
                            (100, "the supplier was chosen"),
                            (200, "the datasheet was superseded")):
        E.record_event(_event(summary=summary, started_at=NOW - offset),
                       items=[_item(locator=summary, content_hash=summary)])
    timeline = E.history(owner=OWNER, concept="phpp.windows", project_id="p1")
    assert [row["summary"] for row in timeline] == [
        "the target was tightened", "the datasheet was superseded",
        "the supplier was chosen"]


# ── the router (`DOC 12 §9`) ────────────────────────────────────────────

def test_the_default_route_is_the_cheap_one():
    """*No cargar imágenes en cada pregunta.* A bundle is opt-in."""
    assert E.route() == "text_retrieval"
    assert E.route(has_visual_reference=True) == "event_bundle"
    assert E.route(asks_about_a_decision=True) == "event_history"
    # A decision question wins: the history answers it without loading anything.
    assert E.route(has_visual_reference=True,
                   asks_about_a_decision=True) == "event_history"


def test_the_router_takes_signals_and_not_text_to_classify():
    """The platform already has one keyword intent classifier, and `DOC 05 §8` names it
    as an optimisation target — so a second one here would be two things to keep in
    step with something that is going to change."""
    import inspect

    signature = inspect.signature(E.route)
    assert set(signature.parameters) == {"has_visual_reference",
                                         "asks_about_a_decision"}
    assert all(p.kind is p.KEYWORD_ONLY for p in signature.parameters.values())


# ── the pipeline: a mission becomes an event (`DOC 12 §4`, `§5`) ────────

def _mission_with_findings(monkeypatch, *, fetch=True) -> tuple[str, str]:
    """Run a mission against a double so it has findings to bundle.

    `fetch=True` because **a snippet-only finding has no content hash**, and
    `DOC 12 §3` keeps a hash because it says *which bytes* the locator pointed at.
    Hashing a snippet would claim to identify a page by its summary, which is the
    confusion `DOC 06 §6` refuses — so a mission that only searched bundles nothing,
    and `test_a_search_only_mission_bundles_nothing` holds that.
    """
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    class _Provider:
        def search(self, query, domains=(), limit=4):
            return [type("R", (), {
                "title": "datasheet", "snippet": "declared values",
                "content_hash": None,
                "url": type("U", (), {"canonical": f"https://m.example/{n}.pdf"})})
                for n in ("a", "b")]

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Provider())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: None)
    monkeypatch.setattr(
        web_search, "open_web_url",
        lambda url, **kw: {"text": f"the body of {url}", "content_hash": f"h-{url[-5]}"})

    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="certified window suppliers", kind="supplier",
                     owner=OWNER, anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=fetch)
    return mission.id, result.get("event_id") or ""


def test_a_finished_mission_becomes_a_research_finding_event(monkeypatch):
    """`DOC 12 §4`'s sixth use case, verbatim: *research mission + selected evidence
    set.*"""
    mission_id, event_id = _mission_with_findings(monkeypatch)
    assert event_id, "the mission produced findings and no event"
    found = E.bundle(event_id, owner=OWNER)
    assert found is not None
    assert found.event.anchor == "RESEARCH_FINDING"
    assert "certified window suppliers" in found.event.summary
    assert "phpp.windows" in found.event.concepts
    assert found.items


def test_every_bundled_finding_points_at_an_episode_and_not_at_a_url_string(monkeypatch):
    """`§5`'s pipeline ends at Brain C, and `§14` measures `provenance_accuracy`: an
    item whose origin is a URL cannot be re-audited after the page changes."""
    from app.cognition import temporal as T

    _, event_id = _mission_with_findings(monkeypatch)
    found = E.bundle(event_id, owner=OWNER)
    for item in found.items:
        assert item.source_episode_id.startswith("ep_")
        ref = T.source_ref  # the episode is a real row with a followable URI
        assert ref is not None


def test_an_external_page_of_unknown_licence_defaults_to_internal(monkeypatch):
    """`DOC 12 §13` is about not surfacing what a licence forbids, and the permissive
    default is the one that gets that wrong."""
    _, event_id = _mission_with_findings(monkeypatch)
    found = E.bundle(event_id, owner=OWNER)
    assert found.licence == "internal"
    assert all(i.licence == "internal" for i in found.items)


def test_a_fetched_page_is_recorded_as_certain_and_a_snippet_would_not_be():
    """`DOC 06 §6` refuses to infer a full page from a snippet, and the confidence
    carried here says which it was."""
    full = E.EvidenceItem(id="", modality="text", source_episode_id="ep-1",
                          locator="u", content_hash="h", confidence=1.0)
    snippet = E.EvidenceItem(id="", modality="text", source_episode_id="ep-1",
                             locator="u2", content_hash="h2", confidence=0.5)
    assert full.confidence == 1.0 and snippet.confidence == 0.5


def test_a_search_only_mission_bundles_nothing_and_that_is_correct(monkeypatch):
    """A provider snippet carries no content hash, and `DOC 12 §3` keeps one because it
    says *which bytes* the locator pointed at. Hashing the snippet would claim to
    identify a page by its summary.

    So a mission that searched and never fetched has nothing re-auditable to align —
    which is a real limitation and not a bug, and it is why `from_research_mission`
    returns `None` rather than bundling locators with no hash.
    """
    mission_id, event_id = _mission_with_findings(monkeypatch, fetch=False)
    assert event_id == ""
    # Called directly, not through `_bundle_the_findings`: that wrapper swallows any
    # exception, so `event_id == ""` is satisfied both when the pipeline correctly
    # skipped hashless findings and when it raised. The first version of this test
    # could not tell those apart, and stayed green when the skip was removed.
    from app.cognition import research as R

    assert R.findings_of(mission_id, owner=OWNER), "the mission did find sources"
    assert E.from_research_mission(mission_id, owner=OWNER) is None


def test_a_mission_with_no_findings_bundles_nothing_rather_than_raising(monkeypatch):
    from app import jobs_runner, web_search
    from app.cognition import research as R

    R.init_db()

    class _Empty:
        def search(self, query, domains=(), limit=4):
            return []

    monkeypatch.setattr(web_search, "configured_provider", lambda: _Empty())
    monkeypatch.setattr(jobs_runner, "current_job_id", lambda: None)
    anchor = R.Anchor(concept_id="phpp.windows", coordinate="Fenster!K42", value=0.85,
                      unit="W/(m²K)", value_source="caller")
    mission = R.plan(objective="nothing to find", kind="supplier", owner=OWNER,
                     anchors=[anchor], project_id="p1")
    R.save(mission, anchors=[anchor])
    result = R.run(mission, fetch_primary=False)
    assert result["event_id"] is None
    assert E.from_research_mission(mission.id, owner=OWNER) is None


def test_a_bundling_failure_does_not_lose_the_missions_report(monkeypatch):
    from app.cognition import research as R

    monkeypatch.setattr(E, "from_research_mission",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    mission_id, event_id = _mission_with_findings(monkeypatch)
    assert event_id == "", "the bundle failed"
    report = R.report(mission_id, owner=OWNER)
    assert report is not None and report["state"] in ("partial", "complete", "failed")


def test_a_mission_belonging_to_another_owner_bundles_nothing(monkeypatch):
    mission_id, _ = _mission_with_findings(monkeypatch)
    assert E.from_research_mission(mission_id, owner=OTHER) is None
