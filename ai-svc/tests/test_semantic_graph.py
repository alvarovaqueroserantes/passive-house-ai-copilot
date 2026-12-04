"""Security and persistence contracts for the optional RDF semantic graph."""
from __future__ import annotations

import gzip
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import claim_binding, evidence
from app.cognition import bindings, project_history, semantic_graph, temporal
from app.cognition.bindings import BY_NAMED_RANGE, WorkbookBinding


def test_snapshot_is_compressed_versioned_and_owner_project_scoped():
    sha = "a" * 64
    bindings.bind(sha, WorkbookBinding(
        concept_id="heating_demand", coordinate="Verification!I36",
        named_range="Output_Heizwaerme_Monatsverfahren",
        binding_method=BY_NAMED_RANGE, confidence=1.0))

    result = semantic_graph.binding_status(
        owner_id="alice", project_id="house-1", workbook_sha=sha,
        concept_id="phpp.heating_demand")
    snapshot = semantic_graph.latest_snapshot(
        owner_id="alice", project_id="house-1", source_type="workbook", source_id=sha)

    assert snapshot is not None
    assert snapshot.validation_status == "conforms"
    assert snapshot.ontology_version == "1.0.0"
    assert result["bindings"][0]["coordinate"] == "Verification!I36"
    raw = gzip.decompress((semantic_graph._graph_dir() / f"{snapshot.snapshot_id}.nq.gz").read_bytes())
    assert b"phpp:WorkbookBinding" not in raw  # N-Quads are serialized as namespace-expanded IRIs.
    assert b"WorkbookBinding" in raw
    with pytest.raises(semantic_graph.SemanticGraphError, match="owner/project scope"):
        semantic_graph._metadata(snapshot.snapshot_id, owner_id="mallory", project_id="house-1")


def test_concurrent_duplicate_snapshot_writes_use_distinct_temporary_files(monkeypatch):
    barrier = threading.Barrier(2)
    real_replace = semantic_graph.os.replace

    def synchronize_replacements(source, target):
        barrier.wait(timeout=10)
        return real_replace(source, target)

    monkeypatch.setattr(semantic_graph.os, "replace", synchronize_replacements)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(
            semantic_graph._persist_snapshot,
            owner_id="alice", project_id="house-1",
            source_type="project_context", source_id="house-1",
            source_hash="a" * 64, data_graph=semantic_graph.Graph(),
        ) for _ in range(2)]
        snapshots = [future.result(timeout=20) for future in futures]

    assert snapshots[0].snapshot_id == snapshots[1].snapshot_id
    assert (semantic_graph._graph_dir() / f"{snapshots[0].snapshot_id}.nq.gz").is_file()


def test_only_recorded_project_facts_in_the_current_owner_and_project_are_materialized():
    assert project_history.record_block(
        scope="house-1", label="decisions_log", value="Keep the south facade unchanged.",
        owner="alice")
    assert project_history.record_block(
        scope="house-2", label="decisions_log", value="Different project decision.",
        owner="alice")
    assert project_history.record_block(
        scope="house-1", label="decisions_log", value="Another person's decision.",
        owner="mallory")

    result = semantic_graph.project_context(owner_id="alice", project_id="house-1")
    values = {row["value"] for row in result["records"]}

    assert values == {"Keep the south facade unchanged."}
    assert all(row["author"] == "alice" and row["project_id"] == "house-1"
               for row in result["records"])
    assert all(row["approval_state"] for row in result["records"])


# ── Phase C2 — project_context APPROVAL VISIBILITY ───────────────────────────
#
# The policy `_is_admissible_project_fact` documents: `rejected` never surfaces,
# `candidate_external` (the owner's own unreviewed note) DOES surface and carries
# its `approval_state` all the way to the minted record, and there is no added
# `project_verified`-or-better requirement (no human promotion surface exists
# yet). These three tests pin that policy from the outside, as the caller sees it.

def test_rejected_project_fact_is_never_admitted_into_the_snapshot():
    """Break-on-purpose guardrail: a struck-down fact must never re-enter.

    Proved capable of failing, not just capable of passing: during development
    the `is_not_rejected` clause was temporarily deleted from
    `semantic_graph._is_admissible_project_fact`, this test was re-run and
    observed to fail (the struck-down value reappeared in `result["records"]`),
    and the clause was then restored and this test re-confirmed green. That is
    what makes this a guard rather than an assertion that cannot fail.
    """
    fact_id = project_history.record_block(
        scope="house-rejected", label="decisions_log",
        value="Struck-down candidate note.", owner="alice")
    assert fact_id
    temporal.promote(fact_id, to="rejected", owner="alice", reviewed_by="alice",
                     project_id="house-rejected")

    result = semantic_graph.project_context(owner_id="alice", project_id="house-rejected")

    values = {row["value"] for row in result["records"]}
    states = {row["approval_state"] for row in result["records"]}
    assert "Struck-down candidate note." not in values
    assert "rejected" not in states


def test_owners_candidate_external_fact_surfaces_with_its_approval_state_visible():
    """An unreviewed note DOES surface, honestly labelled as a candidate.

    Refusing every `candidate_external` fact would refuse nearly everything a
    project has ever recorded, since there is no human promotion surface for
    facts yet. What must never happen instead is silently treating it as
    verified, so `approval_state` has to ride along to the minted evidence ref
    the frontend badge actually reads — not just the internal record dict.
    """
    fact_id = project_history.record_block(
        scope="house-candidate", label="decisions_log",
        value="Unreviewed candidate decision.", owner="alice")
    assert fact_id

    result = semantic_graph.project_context(owner_id="alice", project_id="house-candidate")

    matches = [row for row in result["records"]
              if row["value"] == "Unreviewed candidate decision."]
    assert matches, "the owner's own candidate_external note must surface"
    assert matches[0]["approval_state"] == "candidate_external"

    ref = evidence.project_context_ref(
        str(matches[0]["record_id"]), label="decision",
        value=matches[0]["value"], source_owner="alice",
        project_id="house-candidate", author=matches[0]["author"],
        valid_from=matches[0]["valid_from"], valid_to=matches[0]["valid_to"],
        recorded_at=matches[0]["recorded_at"],
        approval_state=matches[0]["approval_state"],
        source_episode=matches[0]["source_episode"])
    assert ref.to_dict()["approval_state"] == "candidate_external"


def test_another_owner_or_project_scope_sees_neither_candidate_nor_rejected_facts():
    candidate_id = project_history.record_block(
        scope="house-scope", label="decisions_log",
        value="Scoped candidate note.", owner="alice")
    assert candidate_id
    rejected_id = project_history.record_block(
        scope="house-scope", label="assumptions",
        value="Scoped rejected note.", owner="alice")
    assert rejected_id
    temporal.promote(rejected_id, to="rejected", owner="alice", reviewed_by="alice",
                     project_id="house-scope")

    other_owner = semantic_graph.project_context(owner_id="mallory", project_id="house-scope")
    other_project = semantic_graph.project_context(owner_id="alice", project_id="house-other")

    assert other_owner["records"] == []
    assert other_project["records"] == []


def test_close_releases_the_snapshot_metadata_connection():
    semantic_graph.latest_snapshot(
        owner_id="alice", project_id="house-1", source_type="project_context",
        source_id="house-1")
    semantic_graph.close()
    assert semantic_graph._conn is None


def test_project_context_citation_requires_owner_project_and_temporal_provenance():
    with pytest.raises(ValueError, match="author must match"):
        evidence.project_context_ref(
            "fact-1", label="decision", value="yes", source_owner="alice",
            project_id="house-1", author="mallory", valid_from="2026-01-01",
            valid_to=None, recorded_at="2026-01-02", approval_state="approved",
            source_episode="episode-1")

    ref = evidence.project_context_ref(
        "fact-1", label="decision", value="yes", source_owner="alice",
        project_id="house-1", author="alice", valid_from="2026-01-01T00:00:00Z",
        valid_to=None, recorded_at="2026-01-02T00:00:00Z",
        approval_state="project_verified", source_episode="episode-1")
    result = claim_binding.bind_result("query_semantic_graph", evidence.result({}, [ref]), {
        "owner": "alice", "project_id": "house-1"})
    carried = {result["evidence"][0]["ref_id"]: result["evidence"][0]}

    assert result["evidence"][0]["lane"] == "project_context"
    assert claim_binding.filter_carried(carried, {
        "owner": "alice", "project_id": "house-1"})
    assert not claim_binding.filter_carried(carried, {
        "owner": "alice", "project_id": "house-2"})
    assert not claim_binding.filter_carried(carried, {
        "owner": "mallory", "project_id": "house-1"})

    rejected = dict(carried[result["evidence"][0]["ref_id"]])
    rejected["approval_state"] = "rejected"
    assert not claim_binding.filter_carried({rejected["ref_id"]: rejected}, {
        "owner": "alice", "project_id": "house-1"})


def test_typed_query_api_rejects_unlisted_query_shapes_and_keeps_relations_noncausal():
    with pytest.raises(semantic_graph.SemanticGraphError, match="unsupported query type"):
        semantic_graph.query_typed("SELECT * WHERE {}", owner_id="alice")

    result = semantic_graph.query_typed(
        "related_concepts", owner_id="alice", concept_id="phpp.shading")
    assert result["relations"]
    assert "non-causal" in result["authority_note"]
    assert not any("caus" in edge["meaning"].lower() and "no causality" not in edge["meaning"].lower()
                   for edge in result["relations"])
