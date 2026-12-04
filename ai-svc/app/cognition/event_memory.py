"""Event and Evidence Bundles: the alignment done at ingestion, not by the model.

`DOC 12 §0`: instead of retrieving isolated fragments — a paragraph, an image, a
spreadsheet row, a screenshot, a table, a transcript — Platform should build bundles that
align several modalities **around an entity, an event or a decision**.

`DOC 12 §7` says why that is worth a schema. A fragment retriever forces the model to
reconstruct which pieces belong together, which happened first, which document was
current and which image accompanies the decision. Every one of those is a fact known at
ingestion and guessed at retrieval, and a guess about *which document was current* is
how an answer cites a superseded datasheet.

`DOC 12 §8` is explicit that this does not contradict `DOC 01 §29`'s evidence bundles —
it specialises them to multi-modal, temporal, event-level provenance.

FOUR RULES, AND THREE OF THEM ARE ABSENCES

  * **The workbook modality is a reference, never a copy** (`§3`). A workbook evidence
    item carries a concept id, a coordinate and a workbook hash — F4's binding — and no
    cells. Copying them would give one number two homes, and the second one would not
    be behind `verified_baseline`.
  * **No binaries in the graph** (`§12`). An `EvidenceItem` has a `locator` and a
    `content_hash` and no bytes field at all. The storage split of `§12` is declared in
    `STORAGE` and the type makes the wrong half impossible.
  * **A bundle cannot launder a licence** (`§13`). Its surfacing policy is the **most
    restrictive** of its items, computed rather than declared, so mixing a public page
    with a licensed figure does not produce a publishable bundle.
  * **A visual reading is candidate derived content** (`§10`). *No convertir
    interpretación visual en exact workbook fact*, so a VLM-derived item can never
    carry `modality="workbook"` and never claims an exact lane.

WHAT THIS MACHINE CAN ACTUALLY PARSE

`MODALITY_SUPPORT` is measured rather than aspirational. The deployed
`file_processing.py` extracts text from PDF, DOCX, CSV and TXT; it *measures* an image —
width, height, format — and reads nothing inside it. There is no OCR, no VLM, no audio
and no video. So `DOC 12 §15`'s MM3 (course and video events) and MM4 (VLM extraction)
are not built, and each says what it needs.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


class EventError(ValueError):
    """A refused event or bundle, with the reason named."""


# ── the vocabularies ────────────────────────────────────────────────────────

#: `DOC 12 §3`'s seven modalities, verbatim.
MODALITIES: tuple[str, ...] = (
    "text", "image", "table", "audio", "video", "structured", "workbook",
)

#: What the deployed platform can actually do with each. Measured against
#: `app/file_processing.py`, and kept as data for the reason F6's `NOT_EXTRACTED` is:
#: a registry that claims a capability a later phase builds against is worse than an
#: empty one.
MODALITY_SUPPORT: dict[str, str] = {
    "text": "extracted — PDF, DOCX, CSV and TXT through file_processing.extract_text",
    "table": "partial — a CSV or a sheet arrives as text, so a table's structure is "
             "lost. Row and column locators need a real table parser",
    "image": "locator only — `_preview_image` measures width, height and format and "
             "reads nothing inside. No OCR, so `extracted_text` stays empty",
    "audio": "not supported — nothing transcribes",
    "video": "not supported — `DOC 12 §11`'s chapter/frame/transcript structure needs "
             "a pipeline that does not exist (MM3)",
    "structured": "partial — CSV and JSON arrive as text",
    "workbook": "by reference — a concept id, a coordinate and a workbook hash from "
                "F4's bindings. Never a copy (`DOC 12 §3`)",
}

#: `DOC 12 §6`'s eight event anchors.
ANCHORS: tuple[str, ...] = (
    "PROJECT_DECISION", "DESIGN_CHANGE", "CERTIFICATION_REVIEW", "RESEARCH_FINDING",
    "SUPPLIER_UPDATE", "SITE_OBSERVATION", "TRAINING_EVENT", "DOCUMENT_REVISION",
)

#: `DOC 12 §12`'s storage split. Declared here because the rule that matters is the
#: last line — *no duplicar binarios dentro del graph DB* — and this is the table a
#: reader checks it against.
STORAGE: dict[str, str] = {
    "original_blobs": "object/blob store — `uploads_store`, content-addressed",
    "extracted_text": "document store — the `extracted_text` column, capped",
    "embeddings": "vector store — Qdrant, and nothing here writes one yet",
    "event_entity_edges": "this store's rows, which hold ids and locators only",
    "authority_licence": "metadata — the `licence` column on every item",
}

#: Surfacing policy, most permissive first. `DOC 12 §13`: a bundle keeps the **most
#: restrictive** of its items, so mixing sources cannot produce a publishable whole.
LICENCES: tuple[str, ...] = ("public", "internal", "licensed", "confidential")

#: `DOC 12 §9`'s three routes. *No cargar imágenes en cada pregunta.*
ROUTES: tuple[str, ...] = ("text_retrieval", "event_bundle", "event_history")


def _one_of(value: str, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise EventError(f"{what} {value!r} is not in {list(allowed)}")
    return value


def most_restrictive(licences: Iterable[str]) -> str:
    """The licence a bundle inherits (`DOC 12 §13`).

    Computed and not declared: a bundle with a declared licence is a bundle somebody
    can set to `public` while it holds a licensed figure, which is exactly the
    laundering the document forbids.
    """
    seen = [l for l in licences if l]
    for name in seen:
        _one_of(name, LICENCES, "licence")
    if not seen:
        return "internal"
    return max(seen, key=LICENCES.index)


# ── the rows ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class EvidenceItem:
    """`DOC 12 §3`'s nine fields, and the field it deliberately does not have.

    There is **no `content`**. `DOC 12 §12`'s last line is *no duplicar binarios dentro
    del graph DB*, and the cheapest way to hold it is for the type to have nowhere to
    put a binary: `locator` says where the bytes are and `content_hash` says which
    bytes they were.

    A **workbook** item is a reference. `workbook_ref` carries the concept id, the
    coordinate and the hash of the file, which is F4's binding — and `__post_init__`
    refuses a workbook item that carries extracted text, because text extracted *from*
    a workbook is a copy of the number the platform is careful about.
    """

    id: str
    modality: str
    source_episode_id: str
    locator: str
    content_hash: str
    extracted_text: str = ""
    semantic_tags: tuple[str, ...] = ()
    time_anchor: Optional[float] = None
    confidence: float = 1.0
    licence: str = "internal"
    #: Set for `modality="workbook"`: `{concept_id, coordinate, workbook_sha}`.
    workbook_ref: dict[str, str] = field(default_factory=dict)
    #: True when a model produced `extracted_text` rather than a parser.
    #: `DOC 12 §10`: every VLM result is *candidate derived content*.
    derived: bool = False

    def __post_init__(self) -> None:
        _one_of(self.modality, MODALITIES, "modality")
        _one_of(self.licence, LICENCES, "licence")
        if not self.source_episode_id:
            raise EventError(
                "an evidence item with no source episode has no provenance, and "
                "`DOC 12 §14` measures `provenance_accuracy`")
        if not self.content_hash:
            raise EventError(
                "no content hash — the item could not be re-checked after the source "
                "changed, which is the only reason to keep a locator")
        if self.modality == "workbook":
            missing = {"concept_id", "coordinate", "workbook_sha"} - set(
                self.workbook_ref)
            if missing:
                raise EventError(
                    f"a workbook item needs {sorted(missing)}: `DOC 12 §3` represents "
                    "this modality by binding or reference, never by copying the "
                    "workbook")
            if self.extracted_text:
                raise EventError(
                    "a workbook item carrying extracted text is a copy of a number "
                    "that lives behind `verified_baseline`. Reference the coordinate.")
            if self.derived:
                raise EventError(
                    "a derived item cannot be a workbook item — `DOC 12 §10`: do not "
                    "turn a visual interpretation into an exact workbook fact")
        if self.derived and self.confidence >= 1.0:
            raise EventError(
                "derived content at confidence 1.0 is an interpretation wearing a "
                "measurement's clothes (`DOC 12 §10`)")


@dataclass(frozen=True)
class Event:
    """`DOC 12 §2`'s canonical event: ten fields, and the alignment lives here."""

    id: str
    anchor: str
    owner: str
    summary: str
    project_id: Optional[str] = None
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    entities: tuple[str, ...] = ()
    concepts: tuple[str, ...] = ()
    evidence_item_ids: tuple[str, ...] = ()
    related_event_ids: tuple[str, ...] = ()
    #: The episode this event was created from — F5's provenance row.
    source_episode_id: str = ""
    created_at: float = 0.0

    def __post_init__(self) -> None:
        _one_of(self.anchor, ANCHORS, "anchor")
        if not self.owner:
            raise EventError("an event with no owner cannot be scoped")
        if not self.summary.strip():
            raise EventError("an event with no summary cannot be recognised again")
        if self.ended_at is not None and self.started_at is not None and \
                self.ended_at < self.started_at:
            raise EventError("an event cannot end before it starts")


@dataclass(frozen=True)
class Bundle:
    """What a query gets back: one event and its aligned items (`DOC 12 §1`).

    `licence` is **derived** from the items, which is `DOC 12 §13` as arithmetic: a
    bundle mixing a public page with a licensed figure is a licensed bundle, and no
    caller can set it otherwise.
    """

    event: Event
    items: tuple[EvidenceItem, ...]

    @property
    def licence(self) -> str:
        return most_restrictive(i.licence for i in self.items)

    @property
    def modalities(self) -> tuple[str, ...]:
        return tuple(sorted({i.modality for i in self.items}))

    @property
    def derived_items(self) -> tuple[EvidenceItem, ...]:
        """The items a model produced. A reader is owed the distinction."""
        return tuple(i for i in self.items if i.derived)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event.id, "anchor": self.event.anchor,
            "summary": self.event.summary,
            "started_at": self.event.started_at,
            "concepts": list(self.event.concepts),
            "licence": self.licence,
            "modalities": list(self.modalities),
            "items": [{
                "id": i.id, "modality": i.modality, "locator": i.locator,
                "content_hash": i.content_hash, "licence": i.licence,
                "derived": i.derived, "confidence": i.confidence,
                "workbook_ref": dict(i.workbook_ref) or None,
                "extract": i.extracted_text[:300],
            } for i in self.items],
        }


# ── the router (`DOC 12 §9`) ───────────────────────────────────────────────

def route(*, has_visual_reference: bool = False,
          asks_about_a_decision: bool = False) -> str:
    """Which retrieval a query gets. `DOC 12 §9`, and the default is the cheap one.

    *No cargar imágenes en cada pregunta.* So `text_retrieval` is what happens unless
    something said otherwise, and a bundle is opt-in.

    The arguments are **signals the caller observed**, not text to classify. The
    platform already has one keyword intent classifier (`classify_turn_intent`) and a
    second one here would be two things to keep in step — and `DOC 05 §8` names the
    intent classifier as an optimisation target, which means it is going to change.
    """
    if asks_about_a_decision:
        return "event_history"
    if has_visual_reference:
        return "event_bundle"
    return "text_retrieval"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_events (
    id                TEXT PRIMARY KEY,
    anchor            TEXT NOT NULL,
    owner             TEXT NOT NULL,
    project_id        TEXT,
    summary           TEXT NOT NULL,
    started_at        REAL,
    ended_at          REAL,
    entities_json     TEXT NOT NULL DEFAULT '[]',
    concepts_json     TEXT NOT NULL DEFAULT '[]',
    related_json      TEXT NOT NULL DEFAULT '[]',
    source_episode_id TEXT NOT NULL DEFAULT '',
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_event_owner
    ON memory_events(owner, project_id, started_at);
CREATE INDEX IF NOT EXISTS idx_memory_event_anchor
    ON memory_events(anchor, owner);

CREATE TABLE IF NOT EXISTS memory_evidence_items (
    id                TEXT PRIMARY KEY,
    modality          TEXT NOT NULL,
    source_episode_id TEXT NOT NULL,
    locator           TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    extracted_text    TEXT NOT NULL DEFAULT '',
    semantic_tags_json TEXT NOT NULL DEFAULT '[]',
    time_anchor       REAL,
    confidence        REAL NOT NULL DEFAULT 1.0,
    licence           TEXT NOT NULL DEFAULT 'internal',
    workbook_ref_json TEXT NOT NULL DEFAULT '{}',
    derived           INTEGER NOT NULL DEFAULT 0,
    created_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_item_episode
    ON memory_evidence_items(source_episode_id);

CREATE TABLE IF NOT EXISTS memory_event_items (
    event_id TEXT NOT NULL REFERENCES memory_events(id),
    item_id  TEXT NOT NULL REFERENCES memory_evidence_items(id),
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, item_id)
);
"""

#: Extracted text is capped for the reason `memory.BLOCK_CAP` is: a store that accepts
#: a whole document becomes the document store, and `DOC 12 §12` already has one.
MAX_EXTRACT_CHARS = 4000


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL",
        # An event-to-item row pointing at nothing is a bundle that loses a member
        # silently, which is `cross_modal_alignment` failing invisibly.
        foreign_keys=True)
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def record_item(item: EvidenceItem) -> str:
    """Store one evidence item. Idempotent on its own id.

    The id defaults to a digest of modality, locator and content hash, so the same
    source parsed twice is one item — which is what makes `evidence_item_recall`
    (`DOC 12 §14`) a count of distinct evidence rather than of writes.
    """
    iid = item.id or _item_identity(item)
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO memory_evidence_items
               (id, modality, source_episode_id, locator, content_hash,
                extracted_text, semantic_tags_json, time_anchor, confidence, licence,
                workbook_ref_json, derived, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (iid, item.modality, item.source_episode_id, item.locator,
             item.content_hash, item.extracted_text[:MAX_EXTRACT_CHARS],
             json.dumps(list(item.semantic_tags)), item.time_anchor,
             item.confidence, item.licence,
             json.dumps(item.workbook_ref or {}), int(item.derived), time.time()))
        conn.commit()
    return iid


def _item_identity(item: EvidenceItem) -> str:
    import hashlib
    seed = f"{item.modality}|{item.locator}|{item.content_hash}"
    return "ei_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def record_event(event: Event, *, items: Iterable[EvidenceItem] = ()) -> str:
    """Store an event and bind its items. Items are stored first, so a bound id exists.

    An event with **no items** is refused. `DOC 12 §0`'s whole point is the alignment,
    and an event that aligns nothing is a summary — which `memory_blocks` already holds
    more cheaply.
    """
    item_list = list(items)
    if not item_list and not event.evidence_item_ids:
        raise EventError(
            "an event with no evidence items aligns nothing. `DOC 12 §0` is about "
            "bundling several modalities around a decision; a summary on its own is "
            "what `memory_blocks` is for.")

    eid = event.id or f"ev_{uuid.uuid4().hex[:16]}"
    bound = [record_item(i) for i in item_list] + list(event.evidence_item_ids)
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO memory_events
               (id, anchor, owner, project_id, summary, started_at, ended_at,
                entities_json, concepts_json, related_json, source_episode_id,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, event.anchor, event.owner, event.project_id, event.summary,
             event.started_at, event.ended_at,
             json.dumps(list(event.entities)), json.dumps(list(event.concepts)),
             json.dumps(list(event.related_event_ids)), event.source_episode_id,
             event.created_at or time.time()))
        for position, item_id in enumerate(dict.fromkeys(bound)):
            conn.execute(
                "INSERT OR REPLACE INTO memory_event_items"
                "(event_id, item_id, position) VALUES (?,?,?)",
                (eid, item_id, position))
        conn.commit()
    return eid


def _row_to_item(row: sqlite3.Row) -> EvidenceItem:
    return EvidenceItem(
        id=row["id"], modality=row["modality"],
        source_episode_id=row["source_episode_id"], locator=row["locator"],
        content_hash=row["content_hash"], extracted_text=row["extracted_text"],
        semantic_tags=tuple(json.loads(row["semantic_tags_json"] or "[]")),
        time_anchor=row["time_anchor"], confidence=row["confidence"],
        licence=row["licence"],
        workbook_ref=json.loads(row["workbook_ref_json"] or "{}"),
        derived=bool(row["derived"]))


def _row_to_event(row: sqlite3.Row, item_ids: tuple[str, ...]) -> Event:
    return Event(
        id=row["id"], anchor=row["anchor"], owner=row["owner"],
        project_id=row["project_id"], summary=row["summary"],
        started_at=row["started_at"], ended_at=row["ended_at"],
        entities=tuple(json.loads(row["entities_json"] or "[]")),
        concepts=tuple(json.loads(row["concepts_json"] or "[]")),
        evidence_item_ids=item_ids,
        related_event_ids=tuple(json.loads(row["related_json"] or "[]")),
        source_episode_id=row["source_episode_id"], created_at=row["created_at"])


def bundle(event_id: str, *, owner: str) -> Optional[Bundle]:
    """One event with its items, aligned and in order.

    Owner-scoped for the reason F5's own test found: an id is random hex and
    unguessable is not an authorisation model — and a bundle is a person's meeting
    notes, site photos and supplier correspondence in one object.
    """
    if not owner:
        raise EventError("a bundle read with no owner would cross tenants")
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT * FROM memory_events WHERE id = ? AND owner = ?",
            (event_id, owner)).fetchone()
        if row is None:
            return None
        items = conn.execute(
            """SELECT i.* FROM memory_event_items ei
               JOIN memory_evidence_items i ON i.id = ei.item_id
               WHERE ei.event_id = ? ORDER BY ei.position""",
            (event_id,)).fetchall()
    parsed = tuple(_row_to_item(r) for r in items)
    return Bundle(event=_row_to_event(row, tuple(i.id for i in parsed)), items=parsed)


def bundles_for(*, owner: str, project_id: Optional[str] = None,
                anchor: str = "", concept: str = "",
                limit: int = 5) -> tuple[Bundle, ...]:
    """Events matching a filter, most recent first, each as a whole bundle.

    Whole bundles and not item hits: `DOC 12 §7` is that the alignment is done here so
    the model does not have to guess it, and returning items would hand the guessing
    back.
    """
    if not owner:
        raise EventError("a read with no owner would cross tenants")
    if anchor:
        _one_of(anchor, ANCHORS, "anchor")
    sql = ["SELECT id, concepts_json FROM memory_events WHERE owner = ?"]
    args: list[Any] = [owner]
    if project_id is not None:
        sql.append("AND IFNULL(project_id,'') = ?")
        args.append(project_id)
    if anchor:
        sql.append("AND anchor = ?")
        args.append(anchor)
    sql.append("ORDER BY IFNULL(started_at, created_at) DESC LIMIT ?")
    args.append(max(1, int(limit)) * 4)
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()

    out: list[Bundle] = []
    for row in rows:
        if concept and concept not in json.loads(row["concepts_json"] or "[]"):
            continue
        found = bundle(row["id"], owner=owner)
        if found is not None:
            out.append(found)
        if len(out) >= limit:
            break
    return tuple(out)


def history(*, owner: str, concept: str, project_id: Optional[str] = None,
            limit: int = 20) -> tuple[dict[str, Any], ...]:
    """The event history around one concept, oldest first (`DOC 12 §9`'s third route).

    Oldest first because the question this route answers is *what happened, in what
    order* — `DOC 12 §7`'s *cuál ocurrió antes*, which a fragment retriever makes the
    model reconstruct.
    """
    found = bundles_for(owner=owner, project_id=project_id, concept=concept,
                        limit=limit)
    ordered = sorted(found, key=lambda b: b.event.started_at or b.event.created_at)
    return tuple({
        "event_id": b.event.id, "anchor": b.event.anchor,
        "summary": b.event.summary, "at": b.event.started_at or b.event.created_at,
        "licence": b.licence, "modalities": list(b.modalities),
        "items": len(b.items),
    } for b in ordered)


# ── the ingestion pipeline (`DOC 12 §5`) ───────────────────────────────────

def from_research_mission(mission_id: str, *, owner: str) -> Optional[str]:
    """Turn a finished research mission into a `RESEARCH_FINDING` event.

    `DOC 12 §4`'s sixth use case, verbatim: *research mission + selected evidence set*.
    And `§5`'s pipeline ends at Brain C's temporal graph, which is where the provenance
    comes from: each finding becomes an **episode** through `temporal.ingest_episode` —
    idempotent on owner, project, URI and hash — and then an evidence item that points
    at it.

    That is not ceremony. `DOC 12 §14` measures `provenance_accuracy`, and an evidence
    item whose origin is a URL string rather than an episode row cannot be re-audited
    after the page changes.

    Returns `None` when the mission has no findings: an event that aligns nothing is
    refused by `record_event`, and returning `None` here says *nothing to bundle*
    rather than raising at a caller that did nothing wrong.
    """
    from . import research as _research
    from . import temporal as _temporal

    report = _research.report(mission_id, owner=owner)
    if report is None:
        return None
    findings = _research.findings_of(mission_id, owner=owner)
    if not findings:
        return None

    _temporal.init_db()
    items: list[EvidenceItem] = []
    for finding in findings:
        if not finding.content_hash:
            # No hash, no re-audit. `DOC 12 §3` keeps a locator *and* a hash for a
            # reason, and F6 already refuses to publish a claim without one.
            continue
        episode_id = _temporal.ingest_episode(_temporal.Episode(
            id="", owner=owner, project_id=report.get("mission_id") and None,
            source_type="web_page", source_uri=finding.url,
            content_hash=finding.content_hash, captured_at=finding.retrieved_at,
            source_class=finding.source_class,
            approval_state="candidate_external",
            metadata={"mission_id": mission_id, "question_id": finding.question_id}))
        items.append(EvidenceItem(
            id="", modality="text", source_episode_id=episode_id,
            locator=finding.url, content_hash=finding.content_hash,
            # A snippet is a snippet: `DOC 06 §6` refuses to infer a full page from
            # one, and this carries whichever F6 recorded.
            extracted_text=finding.snippet,
            semantic_tags=(finding.source_class, finding.content_state),
            time_anchor=finding.retrieved_at,
            # Unknown licence on an external page is `internal`, not `public`:
            # `DOC 12 §13` is about not surfacing what a licence forbids, and the
            # permissive default is the one that gets that wrong.
            licence="internal",
            confidence=1.0 if finding.content_state == "full" else 0.5))
    if not items:
        return None

    return record_event(Event(
        id="", anchor="RESEARCH_FINDING", owner=owner,
        summary=f"{report['objective']} — {report['state']}: {report['summary']}"[:400],
        concepts=tuple(a.get("concept_id", "") for a in report.get("anchors", ())
                       if a.get("concept_id")),
        entities=tuple(dict.fromkeys(
            c.get("subject", "") for c in report.get("claims", ())
            if c.get("subject"))),
        started_at=min(f.retrieved_at for f in findings),
        ended_at=max(f.retrieved_at for f in findings),
        source_episode_id=items[0].source_episode_id,
    ), items=items)


def workbook_item(*, concept_id: str, coordinate: str, workbook_sha: str,
                  source_episode_id: str) -> EvidenceItem:
    """The workbook modality, by reference (`DOC 12 §3`).

    A helper rather than a note, because the shape is the rule: the item names F4's
    binding and carries no value. *Workbook modality se representa por binding/ref, no
    copiando todo el workbook* — and a number copied here would be a second home for
    something that only means anything behind `verified_baseline`.
    """
    if not (concept_id and coordinate and workbook_sha):
        raise EventError(
            "a workbook reference needs the concept, the coordinate and the file's "
            "hash — a coordinate alone does not say which file it is in")
    return EvidenceItem(
        id="", modality="workbook", source_episode_id=source_episode_id,
        locator=f"workbook://{workbook_sha}/{coordinate}",
        content_hash=workbook_sha,
        workbook_ref={"concept_id": concept_id, "coordinate": coordinate,
                      "workbook_sha": workbook_sha})
