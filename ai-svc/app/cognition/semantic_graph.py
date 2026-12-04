"""Owner-scoped RDF snapshots and typed, read-only semantic graph queries.

Only curated concept metadata, workbook bindings, and explicitly recorded project
context are materialized here. Formula DAGs, corpus chunks, and arbitrary user
triples stay in their existing stores and authority lanes.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from rdflib import Dataset, Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import XSD

from .. import conversations as _conversations
from .. import sqlite_store
from ..settings import settings
from . import concepts, ontology_runtime

PHPP = ontology_runtime.PHPP
PROV = Namespace("http://www.w3.org/ns/prov#")

QUERY_TYPES = ("concept_profile", "related_concepts", "binding_status",
               "project_context")
SOURCE_TYPES = ("workbook", "project_context")
MAPPING_VERSION = "semantic-source-mapping/1"

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None
_conn_path: Optional[str] = None
_SCHEMA = """
CREATE TABLE IF NOT EXISTS semantic_graph_snapshots (
    snapshot_id        TEXT PRIMARY KEY,
    owner_id           TEXT NOT NULL,
    project_id         TEXT NOT NULL DEFAULT '',
    source_type        TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    source_hash        TEXT NOT NULL,
    ontology_version   TEXT NOT NULL,
    mapping_version    TEXT NOT NULL,
    graph_hash         TEXT NOT NULL,
    validation_status  TEXT NOT NULL,
    validation_report  TEXT NOT NULL DEFAULT '',
    snapshot_path      TEXT NOT NULL,
    created_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_semantic_snapshot_scope
    ON semantic_graph_snapshots(owner_id, project_id, source_type, source_id, created_at);
"""


class SemanticGraphError(ValueError):
    """A typed semantic graph query or snapshot cannot be safely completed."""


@dataclass(frozen=True)
class SnapshotInfo:
    snapshot_id: str
    owner_id: str
    project_id: str
    source_type: str
    source_id: str
    source_hash: str
    ontology_version: str
    mapping_version: str
    graph_hash: str
    validation_status: str
    snapshot_path: str
    created_at: float


def _db_path() -> str:
    return str(Path(settings.DB_PATH).resolve())


def _graph_dir() -> Path:
    return Path(_db_path()).parent / "semantic_graphs"


def _connect() -> sqlite3.Connection:
    global _conn, _conn_path
    path = _db_path()
    if _conn is not None and _conn_path == path:
        return _conn
    if _conn is not None:
        _conn.close()
        _conn = None
    _conversations.guard_production_db(path)
    conn = sqlite_store.connect(
        path, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL", foreign_keys=False,
    )
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn, _conn_path = conn, path
    return conn


def close() -> None:
    global _conn, _conn_path
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None
            _conn_path = None


def _stable_graph_hash(graph: Graph) -> str:
    rows = sorted(f"{s.n3()} {p.n3()} {o.n3()} ." for s, p, o in graph)
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def _timestamp(value: float) -> Literal:
    dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
    return Literal(dt.isoformat().replace("+00:00", "Z"), datatype=XSD.dateTime)


def _combined(ontology: Graph, source: Graph) -> Graph:
    result = Graph()
    for triple in ontology:
        result.add(triple)
    for triple in source:
        result.add(triple)
    return result


def _dataset(ontology: Graph, source: Graph, snapshot_id: str,
             graph_hash: str, owner_id: str) -> Dataset:
    dataset = Dataset()
    ontology_name = URIRef(
        f"urn:arx:semantic:snapshot:{snapshot_id}:ontology")
    source_name = _source_graph_iri(snapshot_id)
    for triple in ontology:
        dataset.graph(ontology_name).add(triple)
    for triple in source:
        dataset.graph(source_name).add(triple)
    snapshot = URIRef(f"urn:arx:semantic:snapshot:{snapshot_id}")
    actor_digest = hashlib.sha256(owner_id.encode("utf-8")).hexdigest()
    actor = URIRef(f"urn:arx:owner:{actor_digest}")
    dataset.graph(source_name).add((snapshot, RDF.type, PHPP.SemanticGraphSnapshot))
    dataset.graph(source_name).add((snapshot, PROV.wasAttributedTo, actor))
    dataset.graph(source_name).add((snapshot, PROV.generatedAtTime, _timestamp(time.time())))
    dataset.graph(source_name).add((snapshot, PHPP.graphHash,
                                    Literal(graph_hash, datatype=XSD.string)))
    return dataset


def _source_graph_iri(snapshot_id: str) -> URIRef:
    return URIRef(f"urn:arx:semantic:snapshot:{snapshot_id}:source")


def _persist_snapshot(*, owner_id: str, project_id: str, source_type: str,
                      source_id: str, source_hash: str, data_graph: Graph,
                      mapping_version: str = MAPPING_VERSION,
                      now: Optional[float] = None) -> SnapshotInfo:
    """Validate and atomically persist one typed source graph as compressed N-Quads."""
    if not owner_id:
        raise SemanticGraphError("a semantic snapshot without an owner cannot be scoped")
    if source_type not in SOURCE_TYPES:
        raise SemanticGraphError(f"unsupported semantic snapshot source: {source_type}")
    if not source_id or not source_hash:
        raise SemanticGraphError("a semantic snapshot requires a source id and hash")
    ontology = ontology_runtime.load_graph()
    ontology_version = ontology_runtime.ontology_version(ontology)
    graph_hash = _stable_graph_hash(data_graph)
    identity = "|".join((owner_id, project_id or "", source_type, source_id,
                         source_hash, ontology_version, mapping_version, graph_hash))
    snapshot_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    conforms, report = ontology_runtime.validate_graph(_combined(ontology, data_graph))
    if not conforms:
        raise SemanticGraphError(f"SHACL rejected {source_type} snapshot: {report}")

    dataset = _dataset(ontology, data_graph, snapshot_id, graph_hash, owner_id)
    raw = dataset.serialize(format="nquads", encoding="utf-8")
    compressed = gzip.compress(raw, mtime=0)
    graph_dir = _graph_dir()
    graph_dir.mkdir(parents=True, exist_ok=True)
    relative_path = f"semantic_graphs/{snapshot_id}.nq.gz"
    target = graph_dir / f"{snapshot_id}.nq.gz"
    # Multiple requests for the same owner/project can build the same immutable
    # snapshot concurrently in this process. Give each writer its own temporary
    # path before atomically replacing the shared content-addressed target.
    temp = graph_dir / f".{snapshot_id}.{uuid.uuid4().hex}.tmp"
    try:
        temp.write_bytes(compressed)
        os.replace(temp, target)
    finally:
        if temp.exists():
            temp.unlink()

    created_at = time.time() if now is None else float(now)
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO semantic_graph_snapshots
               (snapshot_id, owner_id, project_id, source_type, source_id,
                source_hash, ontology_version, mapping_version, graph_hash,
                validation_status, validation_report, snapshot_path, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (snapshot_id, owner_id, project_id or "", source_type, source_id,
             source_hash, ontology_version, mapping_version, graph_hash,
             "conforms", report, relative_path, created_at),
        )
        conn.commit()
    return SnapshotInfo(
        snapshot_id=snapshot_id, owner_id=owner_id, project_id=project_id or "",
        source_type=source_type, source_id=source_id, source_hash=source_hash,
        ontology_version=ontology_version, mapping_version=mapping_version,
        graph_hash=graph_hash, validation_status="conforms",
        snapshot_path=relative_path, created_at=created_at,
    )


def _metadata(snapshot_id: str, *, owner_id: str,
              project_id: str) -> sqlite3.Row:
    if not owner_id:
        raise SemanticGraphError("a semantic graph read without an owner is refused")
    with _lock:
        row = _connect().execute(
            """SELECT * FROM semantic_graph_snapshots
               WHERE snapshot_id = ? AND owner_id = ? AND project_id = ?""",
            (snapshot_id, owner_id, project_id or ""),
        ).fetchone()
    if row is None:
        raise SemanticGraphError("semantic snapshot is unavailable in this owner/project scope")
    return row


def _load_dataset(row: sqlite3.Row, *, snapshot_id: str) -> Dataset:
    root = _graph_dir().resolve()
    path = (Path(settings.DB_PATH).resolve().parent / row["snapshot_path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise SemanticGraphError("semantic snapshot file is missing or outside its store")
    dataset = Dataset()
    try:
        dataset.parse(data=gzip.decompress(path.read_bytes()), format="nquads")
    except (OSError, EOFError, ValueError) as exc:
        raise SemanticGraphError("semantic snapshot could not be read") from exc
    return dataset


def latest_snapshot(*, owner_id: str, project_id: str,
                    source_type: str, source_id: str) -> Optional[SnapshotInfo]:
    if not owner_id:
        raise SemanticGraphError("a semantic graph read without an owner is refused")
    with _lock:
        row = _connect().execute(
            """SELECT * FROM semantic_graph_snapshots
               WHERE owner_id = ? AND project_id = ? AND source_type = ? AND source_id = ?
               ORDER BY created_at DESC LIMIT 1""",
            (owner_id, project_id or "", source_type, source_id),
        ).fetchone()
    return None if row is None else _row_info(row)


def _row_info(row: sqlite3.Row) -> SnapshotInfo:
    return SnapshotInfo(
        snapshot_id=row["snapshot_id"], owner_id=row["owner_id"],
        project_id=row["project_id"], source_type=row["source_type"],
        source_id=row["source_id"], source_hash=row["source_hash"],
        ontology_version=row["ontology_version"],
        mapping_version=row["mapping_version"], graph_hash=row["graph_hash"],
        validation_status=row["validation_status"],
        snapshot_path=row["snapshot_path"], created_at=float(row["created_at"]),
    )


def _concept_uri(concept_id: str) -> URIRef:
    concept = concepts.get(concept_id)
    return URIRef(str(PHPP) + concept.id.split(".", 1)[1])


def concept_profile(concept_id: str) -> dict[str, Any]:
    """Return curated vocabulary metadata; the result is navigation, not evidence."""
    concept = concepts.get(concept_id)
    return {
        "concept_id": concept.id,
        "canonical_name": concept.canonical_name,
        "type": concept.type,
        "unit_family": concept.unit_family,
        "workbook_aliases": list(concept.aliases),
        "corpus_terms": list(concept.corpus_terms),
        "user_terms": list(concept.user_terms),
        "related_concepts": list(concept.relates_to),
        "note": concept.note,
        "authority_note": "Curated vocabulary supports retrieval. It is not factual evidence.",
    }


def related_concepts(concept_id: str, *, limit: int = 25) -> list[dict[str, Any]]:
    graph = ontology_runtime.load_graph()
    query = """PREFIX phpp: <https://example.com/ontology/phpp/>
    SELECT ?target ?name ?meaning ?ordinal WHERE {
      ?concept phpp:hasAssociation ?association .
      ?association phpp:targetConcept ?target ;
                   phpp:meaning ?meaning ; phpp:ordinal ?ordinal .
      ?target phpp:canonicalName ?name .
    } ORDER BY ?ordinal LIMIT %d""" % max(1, min(int(limit), 25))
    rows = graph.query(query, initBindings={"concept": _concept_uri(concept_id)})
    # Pin the concept as a typed initial binding in the query pattern itself.
    # The query text remains static except for the bounded integer limit.
    results = []
    for target, name, meaning, ordinal in rows:
        results.append({"concept_id": f"phpp.{str(target).rsplit('/', 1)[-1]}",
                        "canonical_name": str(name), "meaning": str(meaning),
                        "ordinal": int(ordinal)})
    return results


def _binding_graph(workbook_sha: str) -> Graph:
    from . import bindings

    graph = Graph()
    workbook_uri = URIRef("urn:arx:workbook:" + hashlib.sha256(
        workbook_sha.encode("utf-8")).hexdigest())
    for index, binding in enumerate(bindings.bindings_for_workbook(workbook_sha)):
        material = "|".join((workbook_sha, binding.concept_id,
                             binding.coordinate, binding.named_range or "", str(index)))
        row = URIRef("urn:arx:binding:" + hashlib.sha256(
            material.encode("utf-8")).hexdigest())
        graph.add((row, RDF.type, PHPP.WorkbookBinding))
        graph.add((row, PHPP.boundConcept, _concept_uri(binding.concept_id)))
        graph.add((row, PHPP.coordinate,
                   Literal(binding.coordinate, datatype=XSD.string)))
        graph.add((row, PHPP.workbookSha,
                   Literal(workbook_sha, datatype=XSD.string)))
        graph.add((row, PHPP.bindingMethod,
                   Literal(binding.binding_method, datatype=XSD.string)))
        graph.add((row, PHPP.confidence,
                   Literal(str(binding.confidence), datatype=XSD.decimal)))
        graph.add((row, PHPP.bindingRole,
                   Literal(binding.role, datatype=XSD.string)))
        if binding.named_range:
            graph.add((row, PHPP.bindingNamedRange,
                       Literal(binding.named_range, datatype=XSD.string)))
        if binding.reviewed_by:
            graph.add((row, PHPP.reviewedBy,
                       Literal(binding.reviewed_by, datatype=XSD.string)))
        graph.add((workbook_uri, PROV.hadMember, row))
    return graph


def build_workbook_snapshot(*, owner_id: str, project_id: str,
                            workbook_sha: str) -> SnapshotInfo:
    if not workbook_sha:
        raise SemanticGraphError("workbook bindings require a content hash")
    graph = _binding_graph(workbook_sha)
    return _persist_snapshot(
        owner_id=owner_id, project_id=project_id, source_type="workbook",
        source_id=workbook_sha, source_hash=workbook_sha, data_graph=graph)


def _date_value(value: Optional[float]) -> Optional[Literal]:
    return _timestamp(value) if value is not None else None


#: Brain C, Phase C2 — project-context APPROVAL VISIBILITY policy.
#:
#: A fact clears this gate only if it is (a) this owner's own record, (b) scoped
#: to this project, (c) an explicitly recorded ``RECORDS_*`` block, and (d)
#: carries a real value. Approval state then decides exactly one thing, and it
#: is a refusal, not a promotion requirement:
#:
#:   * ``rejected`` is EXCLUDED, unconditionally. A rejected fact is a record its
#:     own owner or a reviewer has struck down; letting it back in as "project
#:     context" would resurface a struck-down claim with nothing to mark that it
#:     was struck down, which is worse than never having recorded it. This is
#:     the one clause ``tests/test_semantic_graph.py`` breaks on purpose (removes
#:     it, watches the guard go red, restores it) so that its absence is a wired
#:     regression the gate catches rather than a silent one.
#:   * ``candidate_external`` (the owner's own recorded, unreviewed note) is
#:     ADMITTED. There is deliberately NO ``project_verified``-or-better
#:     requirement here: Brain C has no human promotion surface for facts yet
#:     (that is deferred), so requiring review would refuse nearly everything a
#:     project has ever recorded. What must never happen instead is presenting a
#:     candidate as if it were verified — so its ``approval_state`` rides all the
#:     way onto the minted record (the ``PHPP.approvalState`` triple below, then
#:     ``project_context()``'s row, then ``evidence.project_context_ref``), which
#:     is what lets the frontend badge render "candidate" rather than "verified".
#:   * ``project_verified`` and ``approved_global`` are admitted the same as any
#:     other non-rejected state; nothing here ranks them.
def _is_admissible_project_fact(fact: Any, *, owner_id: str, project_id: str) -> bool:
    """True only for this owner's own, in-scope, recorded, non-rejected fact.

    See the policy note above this function for what each clause is for and,
    especially, why ``rejected`` is the only approval state excluded here.
    """
    is_this_owners_own_record = (fact.owner == owner_id
                                 and fact.project_id == project_id)
    is_an_explicitly_recorded_project_block = (
        fact.scope == "project" and fact.predicate.startswith("RECORDS_"))
    has_a_real_value = fact.object_value is not None
    # THE approval-state exclusion, and the only one. A candidate_external fact
    # passes this clause on purpose — see the policy note above.
    is_not_rejected = fact.approval_state != "rejected"
    return (is_this_owners_own_record and is_an_explicitly_recorded_project_block
            and has_a_real_value and is_not_rejected)


def build_project_context_snapshot(*, owner_id: str, project_id: str,
                                   facts: Iterable[Any]) -> SnapshotInfo:
    """Materialize only explicitly recorded, non-rejected ``RECORDS_*`` project facts.

    ``_is_admissible_project_fact`` is the exact admission policy. In short: a
    ``candidate_external`` fact (the owner's own unreviewed note) IS admitted,
    with its ``approval_state`` carried through so a reader can render it as a
    candidate rather than mistake it for verified information; a ``rejected``
    fact is NEVER admitted, unconditionally.
    """
    if not owner_id or not project_id:
        raise SemanticGraphError("project context requires authenticated owner and project")
    selected = [fact for fact in facts
               if _is_admissible_project_fact(fact, owner_id=owner_id, project_id=project_id)]
    selected.sort(key=lambda f: (float(f.valid_from), str(f.id)))
    identity_rows = [{
        "id": f.id, "predicate": f.predicate, "value": f.object_value,
        "valid_from": f.valid_from, "valid_to": f.valid_to,
        "observed_at": f.observed_at, "episode": f.source_episode_id,
        "approval": f.approval_state,
    } for f in selected]
    source_hash = hashlib.sha256(json.dumps(identity_rows, sort_keys=True,
                                           ensure_ascii=False, default=str,
                                           separators=(",", ":")).encode("utf-8")).hexdigest()
    graph = Graph()
    actor = URIRef("urn:arx:owner:" + hashlib.sha256(
        owner_id.encode("utf-8")).hexdigest())
    project_key = hashlib.sha256(project_id.encode("utf-8")).hexdigest()
    for fact in selected:
        fact_uri = URIRef("urn:arx:project-context:" + hashlib.sha256(
            f"{owner_id}|{project_id}|{fact.id}".encode("utf-8")).hexdigest())
        value = fact.object_value
        value_text = value if isinstance(value, str) else json.dumps(
            value, ensure_ascii=False, sort_keys=True, default=str)
        graph.add((fact_uri, RDF.type, PHPP.ProjectContextRecord))
        graph.add((fact_uri, PHPP.projectIdentifier,
                   Literal(project_id, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.recordValue,
                   Literal(value_text, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.recordPredicate,
                   Literal(fact.predicate, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.authorIdentifier,
                   Literal(owner_id, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.sourceFact,
                   Literal(fact.id, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.sourceEpisode,
                   Literal(fact.source_episode_id, datatype=XSD.string)))
        graph.add((fact_uri, PHPP.validFrom, _timestamp(fact.valid_from)))
        valid_to = _date_value(fact.valid_to)
        if valid_to is not None:
            graph.add((fact_uri, PHPP.validTo, valid_to))
        graph.add((fact_uri, PHPP.recordedAt, _timestamp(fact.observed_at)))
        # This triple is the channel: it is how a `candidate_external` note stays
        # visibly a candidate all the way to the frontend badge, rather than
        # reading as verified once it leaves this module. See the policy note on
        # `_is_admissible_project_fact` above. Never drop it.
        graph.add((fact_uri, PHPP.approvalState,
                   Literal(fact.approval_state, datatype=XSD.string)))
        graph.add((fact_uri, PROV.wasAttributedTo, actor))
        graph.add((fact_uri, PROV.wasDerivedFrom,
                   URIRef("urn:arx:knowledge-episode:" + fact.source_episode_id)))
        graph.add((URIRef(f"urn:arx:project:{project_key}"), PROV.hadMember,
                   fact_uri))
    return _persist_snapshot(
        owner_id=owner_id, project_id=project_id, source_type="project_context",
        source_id=project_id, source_hash=source_hash, data_graph=graph,
        mapping_version="temporal-project-facts/1")


_BINDING_QUERY = """PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX phpp: <https://example.com/ontology/phpp/>
SELECT ?coordinate ?namedRange ?method ?role ?confidence WHERE {{
  GRAPH <{source_graph}> {{
    ?binding rdf:type phpp:WorkbookBinding ;
             phpp:boundConcept <{concept}> ;
             phpp:coordinate ?coordinate ;
             phpp:bindingMethod ?method ;
             phpp:confidence ?confidence .
    OPTIONAL {{ ?binding phpp:bindingNamedRange ?namedRange }}
    OPTIONAL {{ ?binding phpp:bindingRole ?role }}
  }}
}} ORDER BY DESC(?confidence) STR(?coordinate) LIMIT {limit}"""

_PROJECT_QUERY = """PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX phpp: <https://example.com/ontology/phpp/>
SELECT ?record ?predicate ?value ?validFrom ?validTo ?recordedAt ?approval ?factId ?episode WHERE {{
  GRAPH <{source_graph}> {{
    ?record rdf:type phpp:ProjectContextRecord ;
            phpp:recordPredicate ?predicate ;
            phpp:recordValue ?value ;
            phpp:validFrom ?validFrom ;
            phpp:recordedAt ?recordedAt ;
            phpp:approvalState ?approval ;
            phpp:sourceFact ?factId ;
            phpp:sourceEpisode ?episode .
    OPTIONAL {{ ?record phpp:validTo ?validTo }}
  }}
}} ORDER BY DESC(?validFrom) STR(?predicate) LIMIT {limit}"""


def binding_status(*, owner_id: str, project_id: str, workbook_sha: str,
                   concept_id: str, limit: int = 8) -> dict[str, Any]:
    snapshot = build_workbook_snapshot(
        owner_id=owner_id, project_id=project_id, workbook_sha=workbook_sha)
    row = _metadata(snapshot.snapshot_id, owner_id=owner_id, project_id=project_id)
    dataset = _load_dataset(row, snapshot_id=snapshot.snapshot_id)
    query = _BINDING_QUERY.format(
        source_graph=str(_source_graph_iri(snapshot.snapshot_id)),
        concept=str(_concept_uri(concept_id)), limit=max(1, min(int(limit), 8)))
    bindings_rows = [{"coordinate": str(r.coordinate),
                      "named_range": str(r.namedRange) if r.namedRange else None,
                      "method": str(r.method), "role": str(r.role) if r.role else "",
                      "confidence": float(r.confidence)}
                     for r in dataset.query(query)]
    return {"concept_id": concepts.get(concept_id).id,
            "bindings": bindings_rows,
            "binding_count": len(bindings_rows),
            "snapshot_id": snapshot.snapshot_id,
            "authority_note": "Binding locations are not measurements; values still require the workbook evidence lane."}


def project_context(*, owner_id: str, project_id: str,
                    limit: int = 12) -> dict[str, Any]:
    """Read only this owner's explicitly recorded project history, via a snapshot."""
    if not owner_id or not project_id:
        raise SemanticGraphError("project context is unavailable without a project scope")
    from . import temporal

    # Ask for each closed memory predicate separately so unrelated project facts do
    # not consume the page before they can be filtered into the Brain C lane.
    from .. import memory

    predicates = [f"RECORDS_{label.upper()}" for label in memory.BLOCK_LABELS]
    predicates.append("RECORDS_NOTE")
    by_id = {}
    for predicate in predicates:
        for fact in temporal.search(owner=owner_id, predicate=predicate,
                                    project_id=project_id, include_history=True,
                                    limit=max(1, min(int(limit), 50))):
            by_id[fact.id] = fact
    facts = tuple(by_id.values())
    snapshot = build_project_context_snapshot(
        owner_id=owner_id, project_id=project_id, facts=facts)
    row = _metadata(snapshot.snapshot_id, owner_id=owner_id, project_id=project_id)
    dataset = _load_dataset(row, snapshot_id=snapshot.snapshot_id)
    query = _PROJECT_QUERY.format(
        source_graph=str(_source_graph_iri(snapshot.snapshot_id)),
        limit=max(1, min(int(limit), 25)))
    records = []
    for r in dataset.query(query):
        records.append({
            "record_id": str(r.factId),
            "predicate": str(r.predicate), "value": str(r.value),
            "valid_from": str(r.validFrom),
            "valid_to": str(r.validTo) if r.validTo else None,
            "recorded_at": str(r.recordedAt), "approval_state": str(r.approval),
            "source_episode": str(r.episode), "author": owner_id,
            "project_id": project_id,
        })
    return {"records": records, "snapshot_id": snapshot.snapshot_id,
            "source_hash": snapshot.source_hash,
            "note": "Recorded project context, not independently verified technical evidence."}


def query_typed(query_type: str, *, owner_id: str, project_id: str = "",
                concept_id: str = "", workbook_sha: str = "",
                limit: int = 12) -> dict[str, Any]:
    """Execute one fixed, read-only query shape; arbitrary SPARQL is never accepted."""
    if query_type not in QUERY_TYPES:
        raise SemanticGraphError(f"unsupported query type {query_type!r}")
    if query_type == "concept_profile":
        return concept_profile(concept_id)
    if query_type == "related_concepts":
        concept = concepts.get(concept_id)
        return {"concept_id": concept.id,
                "relations": related_concepts(concept.id, limit=limit),
                "authority_note": "These directed retrieval associations are non-causal and are not evidence."}
    if query_type == "binding_status":
        if not workbook_sha:
            raise SemanticGraphError("no authorized workbook is loaded for binding status")
        return binding_status(owner_id=owner_id, project_id=project_id,
                              workbook_sha=workbook_sha, concept_id=concept_id,
                              limit=limit)
    result = project_context(owner_id=owner_id, project_id=project_id, limit=limit)
    result["query_type"] = "project_context"
    return result
