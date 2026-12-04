"""Brain C: the temporal context graph, and the second clock that makes it one.

`DOC 02 §1` opens with the representation it wants replaced:

    Product X.lambda = 0.032

and what it wants instead — the same product with two claims, the first valid until
2026-03-14, the second superseding it, both kept. The reason is not tidiness. A store
that keeps only the latest value cannot answer *what did we believe when we advised
this*, and that question is the whole of decision audit.

THE DEFECT THIS FIXES TODAY

`app/memory.py` holds five memory blocks per project, two of which are called
`decisions_log` and `assumptions` — two of the twenty-one entity types `DOC 02 §2.2`
prescribes. `upsert_block` is `ON CONFLICT(scope, label) DO UPDATE SET value =
excluded.value`. It **overwrites**, so the previous decision is gone, which is
`DOC 02 §1`'s incorrect representation with a different subject. Brain C does not
replace that store: the block stays pinned, capped and cheap, and this store keeps the
history the overwrite throws away. Federation, not replication (`DOC 02 §4`: Brain C
*"no replica medio millón de celdas"*).

WHY TWO ARGUMENTS AND NOT ONE

`facts_at(as_of=..., known_at=...)`. A single-argument `as_of` reads as bitemporal and
is not: it answers *what was true then, according to everything we know now*, which
silently uses information that did not exist yet. That is the trap `DOC 16 §2` family E
is built around and one of the eight gates of `DOC 02 §14` — *`as_of` sin usar datos
futuros*. Two clocks, named after `DOC 02 §3`:

  * **valid time** — `valid_from` / `valid_to`: when the fact holds in the world.
  * **system time** — `observed_at` / `invalidated_at`: when Platform learned it, and when
    Platform learned it had ended.

The manufacturer published the spec on 2026-05-01 and Platform found it on 2026-09-20. A
recommendation dated 2026-08-10 could not have used it, and
`facts_at(as_of=..., known_at=2026-08-10)` is how that is provable rather than asserted.

WHAT IS DELIBERATELY NOT HERE

No graph server. `DOC 02 §13` T1 requires the first phase to work *"sin introducir un
graph server en el VPS actual"*, and that host has roughly 1.2 GiB of headroom. Edges
are rows. T5's benchmark between Graphiti, FalkorDB, Neo4j and this is an
implementation choice (`DOC 13 §11`) to be decided by measurement against the platform's own
corpus, not by this module.

No fact extraction from text. Turning a paragraph into triples is `EXTRACT_CLAIMS`, it
needs a model, and it belongs to research (F6). Everything written here is written by a
caller that already knows the subject, the predicate and the object.

No deletion, ever. `supersede_fact` closes a validity window and writes a relation;
`note_contradiction` keeps both sides. `DOC 02 §7`: *"Nunca borrar un hecho simplemente
porque llegó otro diferente."*
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Protocol

from .. import sqlite_store
from ..settings import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


class TemporalError(ValueError):
    """A refused write, with the reason named."""


# ── the prescribed vocabularies ──────────────────────────────────────────────
#
# `DOC 02 §2.2`: a learned or extension layer is permitted **only after curation** —
# *"un LLM no puede crear tipos globales arbitrarios y convertirlos automáticamente en
# schema estable"*. So these are closed sets, and widening one is an edit to this file
# that a reviewer reads.

#: The twenty-one entity types of `DOC 02 §2.2`, verbatim and in order.
ENTITY_TYPES: tuple[str, ...] = (
    "Project", "Building", "Workbook", "Organisation", "Person", "Supplier",
    "Manufacturer", "Product", "Component", "Material", "Standard", "Requirement",
    "Concept", "Metric", "ClimateDataset", "Location", "Document", "Source",
    "Decision", "Assumption", "ResearchFinding",
)

#: The episode kinds of `DOC 02 §2.1`. An episode is **the evidence of origin, never a
#: synthesis** — which is why `research_result` names the run and not its summary.
SOURCE_TYPES: tuple[str, ...] = (
    "web_page", "project_document", "email", "conversation", "user_decision",
    "research_result", "api_record", "datasheet",
)

#: `DOC 06 §5`'s eight source classes, strongest-first *for a product specification*
#: and for nothing else — see `prefers`. The document is explicit: *"jerarquía
#: contextual, no score único"*, and the same source is strong for a declared dimension
#: and weak for an independent performance comparison.
SOURCE_CLASSES: tuple[str, ...] = (
    "manufacturer_primary", "certification_authority", "official_registry",
    "technical_datasheet", "distributor", "professional_publication",
    "secondary_article", "forum_community",
)

#: The promotion chain of `DOC 02 §10`, locked in `docs/cognitive-contracts.md §10`. It
#: **refines** `web_knowledge.STATUSES` rather than replacing them: that store keeps
#: `candidate | approved | rejected` for a source, and a *fact* moves along this.
APPROVAL_STATES: tuple[str, ...] = (
    "candidate_external", "project_verified", "approved_global", "rejected",
)

#: Fact → fact, the first of the four relation axes of `docs/cognitive-contracts.md §9`.
#: `supersedes` and `contradicts` live **here and not on the edge**, so supersession is
#: one query rather than a walk.
RELATION_TYPES: tuple[str, ...] = (
    "supports", "contradicts", "refines", "supersedes", "duplicates",
)

#: `DOC 02 §9`'s five causes. Not a ranking and not a resolution: naming the cause is
#: what lets an answer say *a conflict exists* instead of quietly picking a side.
CONTRADICTION_CAUSES: tuple[str, ...] = (
    "TEMPORAL_UPDATE", "SOURCE_DISAGREEMENT", "SCOPE_DISAGREEMENT",
    "ENTITY_RESOLUTION_AMBIGUITY", "NUMERICAL_CONFLICT",
)

#: The four outcomes of `DOC 02 §7`'s incremental ingestion.
OUTCOMES: tuple[str, ...] = ("attached", "new", "superseded", "contradicted")

#: Scopes, widest isolation first. `conversation` and `project` never cross; `owner`
#: is one person's; `approved_global` is the **only** intended crossing and it is
#: reached by explicit promotion (`DOC 02 §10`).
SCOPES: tuple[str, ...] = ("conversation", "project", "owner", "approved_global")


def _memory_predicates() -> tuple[str, ...]:
    """`RECORDS_*`, derived from `memory.BLOCK_LABELS` so the two cannot drift.

    A coined label — `memory.upsert_block` allows one, and says the model may invent a
    useful one — lands on `RECORDS_NOTE` with the label in the episode metadata rather
    than minting a predicate nobody reviewed.
    """
    from .. import memory as _memory
    return tuple(f"RECORDS_{label.upper()}" for label in _memory.BLOCK_LABELS)


#: Closed predicate registry: the examples of `DOC 02 §2.3`, the three federation edges
#: of `DOC 02 §4`, and the memory predicates above.
def _predicates() -> tuple[str, ...]:
    return (
        # DOC 02 §2.3
        "USES_PRODUCT", "MANUFACTURED_BY", "APPLIES_TO", "SELECTS",
        "SETS_EXPECTATION_FOR", "DESCRIBES",
        # DOC 02 §4 — federation, which is what keeps Brain C from copying Brain A
        "IMPLEMENTED_AS", "DEFINED_BY", "CURRENT_CONTEXT",
        # the deployed caller
        *_memory_predicates(), "RECORDS_NOTE",
        # F6's research claims, derived rather than restated so the two cannot drift.
        # A claim's predicate comes from extraction, which is a model's judgement, so
        # the set stays closed for the same reason the entity types do.
        *_research_predicates(),
    )


def _research_predicates() -> tuple[str, ...]:
    from . import research as _research
    return tuple(_research.CLAIM_PREDICATES)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_episodes (
    id              TEXT PRIMARY KEY,
    owner           TEXT NOT NULL,
    project_id      TEXT,
    source_type     TEXT NOT NULL,
    source_uri      TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    captured_at     REAL NOT NULL,
    valid_from_hint REAL,
    raw_blob_ref    TEXT,
    source_class    TEXT NOT NULL,
    approval_state  TEXT NOT NULL,
    metadata_json   TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_knowledge_episode_owner
    ON knowledge_episodes(owner, project_id, captured_at);
CREATE INDEX IF NOT EXISTS idx_knowledge_episode_hash
    ON knowledge_episodes(content_hash);

CREATE TABLE IF NOT EXISTS knowledge_entities (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    name        TEXT NOT NULL,
    owner       TEXT NOT NULL,
    project_id  TEXT,
    scope       TEXT NOT NULL,
    concept_id  TEXT,
    created_at  REAL NOT NULL,
    UNIQUE(type, name, owner, project_id, scope)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_entity_lookup
    ON knowledge_entities(owner, project_id, type, name);

CREATE TABLE IF NOT EXISTS knowledge_facts (
    id                 TEXT PRIMARY KEY,
    subject_entity_id  TEXT NOT NULL REFERENCES knowledge_entities(id),
    predicate          TEXT NOT NULL,
    object_entity_id   TEXT REFERENCES knowledge_entities(id),
    object_value_json  TEXT,
    valid_from         REAL NOT NULL,
    valid_to           REAL,
    observed_at        REAL NOT NULL,
    invalidated_at     REAL,
    source_episode_id  TEXT NOT NULL REFERENCES knowledge_episodes(id),
    owner              TEXT NOT NULL,
    project_id         TEXT,
    scope              TEXT NOT NULL,
    confidence         REAL NOT NULL,
    approval_state     TEXT NOT NULL,
    authority_class    TEXT NOT NULL,
    unit               TEXT,
    created_at         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_fact_subject
    ON knowledge_facts(subject_entity_id, predicate, valid_from);
CREATE INDEX IF NOT EXISTS idx_knowledge_fact_scope
    ON knowledge_facts(owner, project_id, scope, predicate);
CREATE INDEX IF NOT EXISTS idx_knowledge_fact_episode
    ON knowledge_facts(source_episode_id);

CREATE TABLE IF NOT EXISTS knowledge_fact_episodes (
    fact_id     TEXT NOT NULL REFERENCES knowledge_facts(id),
    episode_id  TEXT NOT NULL REFERENCES knowledge_episodes(id),
    observed_at REAL NOT NULL,
    PRIMARY KEY (fact_id, episode_id)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_fact_episode_fact
    ON knowledge_fact_episodes(fact_id);

-- Approval is an attributable decision, especially for the only scope that crosses
-- owners. Keep the reviewer and transition beside the fact rather than trusting the
-- current state as if it were its own provenance.
CREATE TABLE IF NOT EXISTS knowledge_fact_approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id     TEXT NOT NULL REFERENCES knowledge_facts(id),
    from_state  TEXT NOT NULL,
    to_state    TEXT NOT NULL,
    reviewer_id TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_fact_approvals_fact
    ON knowledge_fact_approvals(fact_id, created_at);

CREATE TABLE IF NOT EXISTS knowledge_fact_relations (
    id             TEXT PRIMARY KEY,
    fact_id        TEXT NOT NULL REFERENCES knowledge_facts(id),
    relation_type  TEXT NOT NULL,
    other_fact_id  TEXT NOT NULL REFERENCES knowledge_facts(id),
    method         TEXT NOT NULL,
    score          REAL,
    cause          TEXT,
    created_at     REAL NOT NULL,
    UNIQUE(fact_id, relation_type, other_fact_id)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_relation_fact
    ON knowledge_fact_relations(fact_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_relation_other
    ON knowledge_fact_relations(other_fact_id);
"""


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    # Same file, same guard as every sibling store. A scratch probe once wrote four
    # rows into the live database because only `conversations` was guarded.
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,
        journal_mode="WAL",
        # ON here, unlike the flat stores: a fact points at an episode and at two
        # entities, and a fact whose episode does not exist is a fact with no
        # provenance — which is the one thing this table may never hold.
        foreign_keys=True,
    )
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


# ── source precedence: contextual, never a single score ──────────────────────

#: Which source class wins, **per claim kind**. `DOC 06 §5` is explicit that the same
#: source is strong for one claim and weak for another, and
#: `docs/cognitive-contracts.md §10` says there is no universal ranking. So this is a
#: table of orderings rather than a number on a row, and `trust_tier` — an open design
#: item assigned to this phase — resolves to *the source class*, with the ranking
#: living here where the claim kind is known.
CLAIM_KINDS: tuple[str, ...] = (
    "product_specification", "independent_performance", "standard_or_criterion",
    "availability_or_price",
)

_PRECEDENCE: dict[str, tuple[str, ...]] = {
    # The manufacturer declares its own product. Strongest here.
    "product_specification": (
        "manufacturer_primary", "technical_datasheet", "certification_authority",
        "official_registry", "distributor", "professional_publication",
        "secondary_article", "forum_community"),
    # `DOC 06 §5`'s own counter-example: the manufacturer is **not** the authority on
    # an independent comparison of its own performance.
    "independent_performance": (
        "certification_authority", "official_registry", "professional_publication",
        "technical_datasheet", "secondary_article", "manufacturer_primary",
        "distributor", "forum_community"),
    "standard_or_criterion": (
        "certification_authority", "official_registry", "professional_publication",
        "technical_datasheet", "manufacturer_primary", "secondary_article",
        "distributor", "forum_community"),
    # Who actually sells it knows what it costs and whether it is in stock.
    "availability_or_price": (
        "distributor", "manufacturer_primary", "official_registry",
        "technical_datasheet", "professional_publication", "secondary_article",
        "certification_authority", "forum_community"),
}


def prefers(a: str, b: str, *, claim_kind: str) -> Optional[str]:
    """Which of two source classes is preferred **for this kind of claim**.

    `None` when they are the same class, which is a real answer: two distributors
    disagreeing is not resolved by authority, and pretending otherwise is how a
    conflict gets silently collapsed.
    """
    if claim_kind not in _PRECEDENCE:
        raise TemporalError(
            f"{claim_kind!r} is not a claim kind; the set is {list(CLAIM_KINDS)}")
    order = _PRECEDENCE[claim_kind]
    for name in (a, b):
        if name not in order:
            raise TemporalError(f"{name!r} is not a source class")
    if a == b:
        return None
    return a if order.index(a) < order.index(b) else b


# ── rows ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Episode:
    """The evidence of origin (`DOC 02 §2.1`), never a synthesis.

    `raw_blob_ref` is a **reference**. The snapshot of a web page already lives in
    `web_knowledge_sources`; copying it here would give one artefact two owners and two
    revocation paths, and `DOC 02 §4` forbids Brain C replicating what another brain
    holds.
    """

    id: str
    owner: str
    source_type: str
    source_uri: str
    content_hash: str
    captured_at: float
    source_class: str = "secondary_article"
    project_id: Optional[str] = None
    valid_from_hint: Optional[float] = None
    raw_blob_ref: Optional[str] = None
    approval_state: str = "candidate_external"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Entity:
    id: str
    type: str
    name: str
    owner: str
    scope: str
    project_id: Optional[str] = None
    #: Set when this entity *is* a PHPP concept, which is the `Concept` type of
    #: `DOC 02 §2.2` and the `CURRENT_CONTEXT` edge of `DOC 02 §4`. It is how F4's
    #: registry federates in without being copied.
    concept_id: Optional[str] = None


@dataclass(frozen=True)
class Fact:
    id: str
    subject_entity_id: str
    predicate: str
    valid_from: float
    observed_at: float
    source_episode_id: str
    owner: str
    scope: str
    authority_class: str
    object_entity_id: Optional[str] = None
    object_value: Any = None
    valid_to: Optional[float] = None
    invalidated_at: Optional[float] = None
    project_id: Optional[str] = None
    confidence: float = 1.0
    approval_state: str = "candidate_external"
    unit: Optional[str] = None

    @property
    def is_open(self) -> bool:
        """No end to its validity — *currently* true, as far as this row knows."""
        return self.valid_to is None


@dataclass(frozen=True)
class Ingestion:
    """What happened to an asserted fact (`DOC 02 §7`'s four outcomes)."""

    outcome: str
    #: The fact this assertion resulted in. For `attached` it is the **existing**
    #: fact's id, because nothing was inserted: a second episode saying the same thing
    #: is corroboration of one fact, not a second fact.
    fact_id: str
    #: The fact this one closed, attached to, or disagrees with.
    related_fact_id: Optional[str] = None
    cause: Optional[str] = None


class TemporalContextStore(Protocol):
    """`DOC 02 §5`'s interface, so the domain never imports a graph library.

    Backends 2 to 4 of that section — Graphiti on Neo4j or FalkorDB, a separate
    service — are reachable without touching a caller, which is the point of writing it
    down before there is a second implementation.
    """

    def ingest_episode(self, episode: Episode) -> str: ...
    def upsert_entity(self, entity: Entity) -> str: ...
    def assert_fact(self, fact: Fact) -> Ingestion: ...
    def supersede_fact(self, fact_id: str, *, by: str, at: float,
                       owner: str) -> None: ...
    def search(self, *, owner: str, predicate: str = "", **kw) -> tuple[Fact, ...]: ...
    def history(self, *, owner: str, subject_entity_id: str,
                predicate: str) -> tuple[Fact, ...]: ...
    def facts_at(self, *, owner: str, as_of: float,
                 known_at: float) -> tuple[Fact, ...]: ...


# ── validation ───────────────────────────────────────────────────────────────

def _one_of(value: str, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise TemporalError(f"{what} {value!r} is not in {list(allowed)}")
    return value


def _json(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, sort_keys=True, default=str)


# ── writes ───────────────────────────────────────────────────────────────────

def ingest_episode(episode: Episode) -> str:
    """Record the material that originated some knowledge, and return its id.

    Idempotent on `(owner, project_id, source_uri, content_hash)`: the same page
    fetched twice is one episode, and the second fetch is not new provenance. That is
    `DOC 02 §7`'s first step — *content hash + scope* — done here rather than left to
    each caller, because a caller that forgets it silently inflates corroboration.
    """
    _one_of(episode.source_type, SOURCE_TYPES, "source_type")
    _one_of(episode.source_class, SOURCE_CLASSES, "source_class")
    _one_of(episode.approval_state, APPROVAL_STATES, "approval_state")
    if not episode.owner:
        raise TemporalError("an episode with no owner cannot be scoped")
    if not episode.content_hash:
        raise TemporalError(
            "an episode with no content hash cannot be re-audited, which is the only "
            "reason to keep the origin at all")

    with _lock:
        conn = _connect()
        existing = conn.execute(
            """SELECT id FROM knowledge_episodes
               WHERE owner = ? AND IFNULL(project_id,'') = IFNULL(?,'')
                 AND source_uri = ? AND content_hash = ?""",
            (episode.owner, episode.project_id, episode.source_uri,
             episode.content_hash)).fetchone()
        if existing is not None:
            return existing["id"]
        eid = episode.id or f"ep_{uuid.uuid4().hex[:16]}"
        conn.execute(
            """INSERT INTO knowledge_episodes
               (id, owner, project_id, source_type, source_uri, content_hash,
                captured_at, valid_from_hint, raw_blob_ref, source_class,
                approval_state, metadata_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, episode.owner, episode.project_id, episode.source_type,
             episode.source_uri, episode.content_hash,
             episode.captured_at or _now(), episode.valid_from_hint,
             episode.raw_blob_ref, episode.source_class, episode.approval_state,
             json.dumps(episode.metadata or {}, sort_keys=True, default=str)))
        conn.commit()
    # Outside the lock and after the commit: counting is F7's *fast append*
    # (`DOC 09 §3`), and it must not hold this store's connection or be able to fail
    # an ingest. Only a NEW episode counts — the idempotent path above returns early,
    # so re-fetching one page does not move a consolidation trigger.
    _note_episode(episode.owner)
    return eid


def _note_episode(owner: str) -> None:
    """Tell F7 an episode landed. Never raises, never blocks.

    Counted at the **owner** level and not per project, because that is the row the
    trigger is read from: `turn_tasks._maybe_consolidate` has the turn's owner and a
    `CognitiveTask` carries no project, and a consolidation run with no project sweeps
    every project the owner has anyway.

    The first version passed the episode's project through, so the count landed on one
    key and the trigger was read from another. Nothing was lost and nothing ever
    fired — the quietest possible failure, and the reason the counter is written where
    it is read.
    """
    try:
        from . import consolidation as _consolidation
        _consolidation.note_episodes(owner=owner)
    except Exception:  # pragma: no cover - a counter must not cost an ingest
        import logging
        logging.getLogger(__name__).debug("episode not counted", exc_info=True)


def upsert_entity(entity: Entity) -> str:
    """Create or find an entity, returning its id.

    Resolution here is **exact on `(type, name, owner, project_id, scope)`**. Alias and
    fuzzy resolution with a confidence and a manual merge record is T3 of
    `DOC 02 §13`, and it needs the merge record, the approver and the undo that
    `docs/cognitive-contracts.md §15` still lists as undesigned. An exact match cannot
    merge two different suppliers by accident; a fuzzy one without an undo can.
    """
    _one_of(entity.type, ENTITY_TYPES, "entity type")
    _one_of(entity.scope, SCOPES, "scope")
    if not entity.name.strip():
        raise TemporalError("an entity with no name cannot be found again")
    if not entity.owner:
        raise TemporalError("an entity with no owner cannot be scoped")

    with _lock:
        conn = _connect()
        row = conn.execute(
            """SELECT id FROM knowledge_entities
               WHERE type = ? AND name = ? AND owner = ?
                 AND IFNULL(project_id,'') = IFNULL(?,'') AND scope = ?""",
            (entity.type, entity.name, entity.owner, entity.project_id,
             entity.scope)).fetchone()
        if row is not None:
            return row["id"]
        eid = entity.id or f"en_{uuid.uuid4().hex[:16]}"
        conn.execute(
            """INSERT INTO knowledge_entities
               (id, type, name, owner, project_id, scope, concept_id, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (eid, entity.type, entity.name, entity.owner, entity.project_id,
             entity.scope, entity.concept_id, _now()))
        conn.commit()
        return eid


def _row_to_fact(row: sqlite3.Row) -> Fact:
    raw = row["object_value_json"]
    return Fact(
        id=row["id"], subject_entity_id=row["subject_entity_id"],
        predicate=row["predicate"], object_entity_id=row["object_entity_id"],
        object_value=None if raw is None else json.loads(raw),
        valid_from=row["valid_from"], valid_to=row["valid_to"],
        observed_at=row["observed_at"], invalidated_at=row["invalidated_at"],
        source_episode_id=row["source_episode_id"], owner=row["owner"],
        project_id=row["project_id"], scope=row["scope"],
        confidence=row["confidence"], approval_state=row["approval_state"],
        authority_class=row["authority_class"], unit=row["unit"])


#: The causes `contradiction_cause` can actually return. `TEMPORAL_UPDATE` is
#: deliberately absent — see the classifier's docstring — and deriving the reachable
#: set here rather than retyping it means a sixth cause cannot be silently unreachable.
REACHABLE_CAUSES: tuple[str, ...] = tuple(
    c for c in CONTRADICTION_CAUSES if c != "TEMPORAL_UPDATE")


def contradiction_cause(*, same_scope: bool, subject_ambiguous: bool,
                        same_authority_class: bool, both_numeric: bool) -> str:
    """`DOC 02 §9`'s causes, as a function of four facts rather than of two rows.

    Split out of `_classify` for `DOC 18 §14`: a decision model asked *why do these
    two disagree* needs the four distinctions below and **nothing else** — not the
    values, not the subject, not the owner. Making the semantic core a function of
    exactly those four means the state projector for `temporal.contradiction_cause`
    cannot leak a fact's contents, because there is nowhere to put them.

    The order is fixed and is the order `DOC 02 §9` lists.
    """
    if not same_scope:
        return "SCOPE_DISAGREEMENT"
    if subject_ambiguous:
        # Only an explicit caller can produce this today: resolution is exact, so
        # nothing here can discover an ambiguity. It stays reachable because T3 is
        # where the discovery lands, and a cause no code can emit is a cause no test
        # can cover.
        return "ENTITY_RESOLUTION_AMBIGUITY"
    if not same_authority_class:
        return "SOURCE_DISAGREEMENT"
    if both_numeric:
        return "NUMERICAL_CONFLICT"
    return "SOURCE_DISAGREEMENT"


def _classify(new: Fact, old: Fact, *, subject_ambiguous: bool) -> str:
    """Why two overlapping facts disagree (`DOC 02 §9`), in a fixed order.

    `TEMPORAL_UPDATE` is deliberately **not** reachable from here. It is what the naive
    system calls a contradiction and it is not one: a later value replacing an earlier
    one is a supersession, recorded as a `supersedes` relation by `assert_fact`. Listing
    it among the causes is `DOC 02 §9` warning against exactly that conflation, so
    keeping it out of the contradiction classifier is the warning obeyed rather than
    quoted.

    This is now the **projection**, and `contradiction_cause` is the judgement: it
    reduces two rows to the four booleans the judgement actually turns on.
    """
    def _numeric(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    return contradiction_cause(
        same_scope=new.scope == old.scope,
        subject_ambiguous=subject_ambiguous,
        same_authority_class=new.authority_class == old.authority_class,
        both_numeric=_numeric(new.object_value) and _numeric(old.object_value))


def _relate(conn: sqlite3.Connection, fact_id: str, relation_type: str,
            other_fact_id: str, *, method: str, score: Optional[float] = None,
            cause: Optional[str] = None) -> None:
    _one_of(relation_type, RELATION_TYPES, "relation_type")
    if cause is not None:
        _one_of(cause, CONTRADICTION_CAUSES, "cause")
    conn.execute(
        """INSERT OR IGNORE INTO knowledge_fact_relations
           (id, fact_id, relation_type, other_fact_id, method, score, cause, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (f"fr_{uuid.uuid4().hex[:16]}", fact_id, relation_type, other_fact_id,
         method, score, cause, _now()))


def assert_fact(fact: Fact, *, subject_ambiguous: bool = False) -> Ingestion:
    """Write a fact, and say which of `DOC 02 §7`'s four things happened to it.

    The comparison is against *comparable* facts only — same subject, same predicate,
    same owner, project and scope — because a disagreement across scopes is a different
    finding from a disagreement within one, and `DOC 02 §10` forbids one project
    contaminating another even in the shape of a contradiction.

    Nothing is ever deleted. A superseded fact keeps its row, gains a `valid_to` and an
    `invalidated_at`, and is linked by a `supersedes` relation. A contradiction keeps
    **both** rows and records the cause: `DOC 02 §9` — *"No resolver toda contradicción
    seleccionando una respuesta."*
    """
    _one_of(fact.scope, SCOPES, "scope")
    _one_of(fact.approval_state, APPROVAL_STATES, "approval_state")
    if fact.scope == "approved_global" or fact.approval_state != "candidate_external":
        raise TemporalError(
            "assert_fact only records candidate_external facts in a private scope; "
            "reviewed states and approved_global scope require promote()")
    _one_of(fact.authority_class, SOURCE_CLASSES, "authority_class")
    if fact.predicate not in _predicates():
        raise TemporalError(
            f"{fact.predicate!r} is not a prescribed predicate. `DOC 02 §2.2` permits a "
            "learned layer only after curation, so widening the set is an edit to "
            "`_predicates()` that a reviewer reads.")
    if (fact.object_entity_id is None) == (fact.object_value is None):
        raise TemporalError(
            "a fact needs exactly one object: an entity or a value, never both and "
            "never neither")
    if fact.valid_to is not None and fact.valid_to < fact.valid_from:
        raise TemporalError("valid_to precedes valid_from")

    now = _now()
    with _lock:
        conn = _connect()
        episode = conn.execute(
            "SELECT owner, project_id, source_class FROM knowledge_episodes WHERE id = ?",
            (fact.source_episode_id,)).fetchone()
        if episode is None:
            raise TemporalError(
                f"episode {fact.source_episode_id!r} does not exist — a fact with no "
                "provenance is the one row this table may never hold")
        if episode["source_class"] != fact.authority_class:
            raise TemporalError(
                f"the fact claims authority {fact.authority_class!r} and its episode is "
                f"{episode['source_class']!r}. A fact cannot claim an authority its "
                "source does not have.")
        if (episode["owner"] != fact.owner or
                (episode["project_id"] or "") != (fact.project_id or "")):
            raise TemporalError(
                "fact owner and project must match the source episode")

        entity_ids = [fact.subject_entity_id]
        if fact.object_entity_id is not None:
            entity_ids.append(fact.object_entity_id)
        placeholders = ",".join("?" for _ in entity_ids)
        entities = conn.execute(
            f"SELECT id, owner, project_id FROM knowledge_entities "
            f"WHERE id IN ({placeholders})", entity_ids).fetchall()
        if len(entities) != len(set(entity_ids)):
            raise TemporalError("fact subject or object entity does not exist")
        if any(row["owner"] != fact.owner or
               (row["project_id"] or "") != (fact.project_id or "")
               for row in entities):
            raise TemporalError(
                "fact owner and project must match its subject and object entities")

        comparable = [_row_to_fact(r) for r in conn.execute(
            """SELECT * FROM knowledge_facts
               WHERE subject_entity_id = ? AND predicate = ? AND owner = ?
                 AND IFNULL(project_id,'') = IFNULL(?,'') AND scope = ?
                 AND invalidated_at IS NULL
               ORDER BY valid_from""",
            (fact.subject_entity_id, fact.predicate, fact.owner, fact.project_id,
             fact.scope)).fetchall()]

        def same_object(other: Fact) -> bool:
            return (other.object_entity_id == fact.object_entity_id
                    and other.object_value == fact.object_value)

        # `attached` is decided BEFORE anything is inserted, because it must not insert.
        # `DOC 02 §7`'s first outcome is *same → attach evidence*: the existing fact
        # gains another provenance. The first version of this function wrote a second
        # open fact with the same value, so restating a project's target three times
        # left three rows all claiming to be current and `facts_at` returned the value
        # twice. Corroboration is a second episode on one fact, which is also what
        # `DOC 06 §1`'s `min_independent_sources` counts: episodes per fact, not facts.
        agreeing = [f for f in comparable if same_object(f) and f.is_open]
        if agreeing:
            kept = agreeing[0]
            conn.execute(
                "INSERT OR IGNORE INTO knowledge_fact_episodes"
                "(fact_id, episode_id, observed_at) VALUES (?,?,?)",
                (kept.id, fact.source_episode_id, fact.observed_at or now))
            conn.commit()
            return Ingestion("attached", kept.id, kept.id)

        fid = fact.id or f"kf_{uuid.uuid4().hex[:16]}"
        conn.execute(
            """INSERT INTO knowledge_facts
               (id, subject_entity_id, predicate, object_entity_id, object_value_json,
                valid_from, valid_to, observed_at, invalidated_at, source_episode_id,
                owner, project_id, scope, confidence, approval_state, authority_class,
                unit, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (fid, fact.subject_entity_id, fact.predicate, fact.object_entity_id,
             _json(fact.object_value), fact.valid_from, fact.valid_to,
             fact.observed_at or now, fact.invalidated_at, fact.source_episode_id,
             fact.owner, fact.project_id, fact.scope, fact.confidence,
             fact.approval_state, fact.authority_class, fact.unit, now))
        conn.execute(
            "INSERT OR IGNORE INTO knowledge_fact_episodes"
            "(fact_id, episode_id, observed_at) VALUES (?,?,?)",
            (fid, fact.source_episode_id, fact.observed_at or now))

        result: Ingestion
        disagreeing = [f for f in comparable if not same_object(f)]
        open_earlier = [f for f in disagreeing
                        if f.is_open and f.valid_from <= fact.valid_from]
        # The earliest open window that starts AFTER this one: the fact that, if this
        # assertion is history arriving late, already replaced it.
        open_later = [f for f in disagreeing
                      if f.is_open and f.valid_from > fact.valid_from]
        successor = open_later[0] if open_later else None
        if not disagreeing:
            result = Ingestion("new", fid)
        elif open_earlier and fact.valid_from > open_earlier[-1].valid_from:
            previous = open_earlier[-1]
            conn.execute(
                "UPDATE knowledge_facts SET valid_to = ?, invalidated_at = ? "
                "WHERE id = ?", (fact.valid_from, now, previous.id))
            _relate(conn, fid, "supersedes", previous.id, method="later_valid_from")
            if successor is not None and fact.valid_to is None:
                # Between two windows at once: only reachable when the earlier and
                # later facts are both still open, which is what a backfill recorded
                # before 2026-09-29 left behind. This window ends where the later
                # one starts, as below.
                _close_by_successor(conn, fid, fact, successor, now)
            result = Ingestion("superseded", fid, previous.id, "TEMPORAL_UPDATE")
        else:
            # A BACKFILL IS NOT A CONTRADICTION. Until 2026-09-29 every assertion that
            # reached this branch was recorded as `contradicts` with the method
            # `overlapping_validity`, and two shapes reached it without overlapping
            # anything:
            #
            #   * history arriving late — the April datasheet ingested after May's is
            #     already the open fact. April held from April *until May*; it is
            #     `DOC 02 §9`'s `TEMPORAL_UPDATE` in the order it was learned rather
            #     than the order it happened, and `_classify` exists to keep that out
            #     of the contradictions;
            #   * a window that was already closed — a fact asserted with its own
            #     `valid_to` that ends before the other one starts.
            #
            # So the window this fact would ACTUALLY occupy is worked out first, and
            # only a disagreement that still overlaps it is a contradiction.
            closes_at = fact.valid_to
            if successor is not None and fact.valid_to is None:
                closes_at = successor.valid_from
            window = (fact.valid_from, closes_at)
            overlapping = [f for f in disagreeing
                           if _windows_overlap(window, (f.valid_from, f.valid_to))]
            if not overlapping and successor is not None and fact.valid_to is None:
                # `superseded` names the PAIR, which is `DOC 02 §7`'s temporal update;
                # here the fact just asserted is the older window, and the relation's
                # direction (`successor supersedes fid`) is what says so.
                _close_by_successor(conn, fid, fact, successor, now)
                result = Ingestion("superseded", fid, successor.id, "TEMPORAL_UPDATE")
            elif not overlapping:
                result = Ingestion("new", fid)
            else:
                other = overlapping[-1]
                cause = _classify(fact, other, subject_ambiguous=subject_ambiguous)
                _relate(conn, fid, "contradicts", other.id,
                        method="overlapping_validity", cause=cause)
                _relate(conn, other.id, "contradicts", fid,
                        method="overlapping_validity", cause=cause)
                result = Ingestion("contradicted", fid, other.id, cause)
        conn.commit()
        return result


def _close_by_successor(conn: sqlite3.Connection, fid: str, fact: Fact,
                        successor: Fact, now: float) -> None:
    """Close a late-arriving window where the fact that replaced it begins.

    The closure is known from the moment BOTH facts were, on `observed_at`'s clock —
    the one `_KNOWN_AT` reads — so no audit taken between the two observations sees
    this window open beside its successor, and none taken before the later one sees
    it closed.
    """
    known = max(fact.observed_at or now, successor.observed_at or now)
    conn.execute(
        "UPDATE knowledge_facts SET valid_to = ?, invalidated_at = ? WHERE id = ?",
        (successor.valid_from, known, fid))
    _relate(conn, successor.id, "supersedes", fid, method="earlier_valid_from")


def _windows_overlap(a: tuple[float, Optional[float]],
                     b: tuple[float, Optional[float]]) -> bool:
    """Whether two half-open validity windows `[valid_from, valid_to)` share an instant.

    `None` is an open end. Half-open because that is how supersession writes them: the
    old window's `valid_to` IS the new one's `valid_from`, and those two must not count
    as overlapping or every temporal update would be a contradiction.
    """
    a_from, a_to = a
    b_from, b_to = b
    return ((b_to is None or a_from < b_to)
            and (a_to is None or b_from < a_to))


def supersede_fact(fact_id: str, *, by: str, at: float, owner: str,
                   project_id: Optional[str] = None) -> None:
    """Close a fact's validity window at `at`, superseded by `by`. Never deletes.

    Owner-checked for the same reason the reads are: a write keyed on an id a caller
    supplies is a write anybody who learns an id can make.
    """
    with _lock:
        conn = _connect()
        row = conn.execute(
            f"SELECT valid_from FROM knowledge_facts "
            f"WHERE id = :fact_id AND {_visible()}",
            {"fact_id": fact_id, "owner": owner, "project_id": project_id}).fetchone()
        if row is None:
            raise TemporalError(f"fact {fact_id!r} does not exist")
        if at < row["valid_from"]:
            raise TemporalError(
                "a fact cannot stop being true before it started being true")
        if conn.execute(f"SELECT 1 FROM knowledge_facts "
                        f"WHERE id = :by AND {_visible()}",
                        {"by": by, "owner": owner,
                         "project_id": project_id}).fetchone() is None:
            raise TemporalError(f"superseding fact {by!r} does not exist")
        conn.execute(
            "UPDATE knowledge_facts SET valid_to = ?, invalidated_at = ? WHERE id = ?",
            (at, _now(), fact_id))
        _relate(conn, by, "supersedes", fact_id, method="explicit")
        conn.commit()


def note_contradiction(fact_id: str, other_fact_id: str, *, cause: str, owner: str,
                       project_id: Optional[str] = None, method: str = "manual",
                       score: Optional[float] = None) -> None:
    """Record that two facts disagree, keeping both. Symmetric on purpose."""
    with _lock:
        conn = _connect()
        for a, b in ((fact_id, other_fact_id), (other_fact_id, fact_id)):
            if conn.execute(f"SELECT 1 FROM knowledge_facts "
                            f"WHERE id = :id AND {_visible()}",
                            {"id": a, "owner": owner,
                             "project_id": project_id}).fetchone() is None:
                raise TemporalError(f"fact {a!r} does not exist")
            _relate(conn, a, "contradicts", b, method=method, score=score, cause=cause)
        conn.commit()


# ── reads, and the isolation that is one clause rather than many ─────────────

#: Every read goes through this. `DOC 02 §14`'s second gate is **no cross-tenant
#: leakage** and `DOC 16 §4` makes it a critical floor that cannot be averaged away, so
#: the predicate lives in one string: a new query cannot forget half of it, and
#: `audit_visibility_clause_is_the_only_gate` asserts no read builds its own.
#:
#: `approved_global` is the one intended crossing and it is reached only by explicit
#: promotion (`DOC 02 §10`). Everything else requires the owner to match, and a
#: project-scoped fact requires the project to match as well — an owner with two
#: projects is two contexts, not one.
def _visible(alias: str = "") -> str:
    """The visibility predicate, optionally qualified for a joined query.

    A function rather than a constant with `str.replace` applied to it: rewriting SQL
    by substring is how a query ends up with half a clause, and half of this clause is
    a tenant boundary.
    """
    q = f"{alias}." if alias else ""
    return f"""(
    ({q}scope = 'approved_global' AND {q}approval_state = 'approved_global')
    OR ({q}owner = :owner AND (
        {q}scope IN ('owner','approved_global')
        OR ({q}scope IN ('project','conversation')
            AND IFNULL({q}project_id,'') = IFNULL(:project_id,''))))
)"""


_VISIBLE = _visible()

#: Valid time **as it was understood at `known_at`**, which is not the same as valid
#: time. `valid_to` is itself a datum, and it was written at a system time: this store
#: closed the old datasheet's window in September, retroactively, when the new one
#: turned up claiming validity from May.
#:
#: So a row has two readings and the system clock picks between them:
#:
#:   * the closure was **not yet known** at `known_at` — the fact was believed open,
#:     and it holds for any `as_of` at or after `valid_from`;
#:   * the closure **was known** — the window applies as recorded.
#:
#: Getting this wrong is not a subtlety, it is the whole feature inverted. The first
#: version of this module wrote the naive pair and answered *nothing was true in
#: August*, when what Platform believed in August was the April datasheet. The smoke test
#: caught it by printing the answer rather than asserting the shape.
_VALID_AT = """(
    valid_from <= :as_of
    AND (
        invalidated_at IS NULL OR invalidated_at > :known_at
        OR valid_to IS NULL OR valid_to > :as_of
    )
)"""

#: System time: did Platform know of this fact at all by `known_at`. The invalidation half
#: of the system clock lives in `_VALID_AT` above, because it changes *which window*
#: applies rather than whether the row is visible.
_KNOWN_AT = "(observed_at <= :known_at)"


def facts_at(*, owner: str, as_of: float, known_at: float,
             project_id: Optional[str] = None, predicate: str = "",
             subject_entity_id: str = "") -> tuple[Fact, ...]:
    """The facts that held at `as_of`, **as Platform understood them at `known_at`**.

    Two arguments, because one is not bitemporal. `facts_at(as_of=X)` alone answers
    *what was true at X according to everything we know now*, which is the
    future-information leak `DOC 02 §14` names and `DOC 16 §2` family E is built to
    catch. Auditing the advice of 2026-08-10 means `known_at=2026-08-10`, and then a
    datasheet discovered in September is correctly invisible.

    Passing `known_at=now()` is the *current* view and is a legitimate call. It is
    spelled out at each call site rather than defaulted, so choosing the unaudited
    reading is a decision somebody wrote down.
    """
    if not owner:
        raise TemporalError("a read with no owner would cross tenants")
    sql = [f"SELECT * FROM knowledge_facts WHERE {_VISIBLE} AND {_VALID_AT} AND {_KNOWN_AT}"]
    args: dict[str, Any] = {"owner": owner, "project_id": project_id,
                            "as_of": as_of, "known_at": known_at}
    if predicate:
        sql.append("AND predicate = :predicate")
        args["predicate"] = predicate
    if subject_entity_id:
        sql.append("AND subject_entity_id = :subject")
        args["subject"] = subject_entity_id
    sql.append("ORDER BY valid_from DESC, created_at DESC")
    with _lock:
        conn = _connect()
        return tuple(_row_to_fact(r) for r in conn.execute(" ".join(sql), args))


def search(*, owner: str, predicate: str = "", project_id: Optional[str] = None,
           subject_entity_id: str = "", as_of: Optional[float] = None,
           known_at: Optional[float] = None,
           include_history: bool = False, limit: int = 20) -> tuple[Fact, ...]:
    """`DOC 02 §8`'s `search_temporal_context`, as a store call.

    `include_history` returns closed windows too, which is what makes an answer able to
    say *this changed* rather than only *this is*. It never returns another tenant's
    row in either mode.
    """
    if not owner:
        raise TemporalError("a read with no owner would cross tenants")
    now = _now()
    if not include_history:
        return facts_at(owner=owner, as_of=now if as_of is None else as_of,
                        known_at=now if known_at is None else known_at,
                        project_id=project_id, predicate=predicate,
                        subject_entity_id=subject_entity_id)[:limit]
    sql = [f"SELECT * FROM knowledge_facts WHERE {_VISIBLE}"]
    args: dict[str, Any] = {"owner": owner, "project_id": project_id}
    if predicate:
        sql.append("AND predicate = :predicate")
        args["predicate"] = predicate
    if subject_entity_id:
        sql.append("AND subject_entity_id = :subject")
        args["subject"] = subject_entity_id
    if known_at is not None:
        sql.append("AND observed_at <= :known_at")
        args["known_at"] = known_at
    sql.append("ORDER BY valid_from DESC, created_at DESC LIMIT :limit")
    args["limit"] = limit
    with _lock:
        conn = _connect()
        return tuple(_row_to_fact(r) for r in conn.execute(" ".join(sql), args))


def history(*, owner: str, subject_entity_id: str, predicate: str,
            project_id: Optional[str] = None) -> tuple[Fact, ...]:
    """`DOC 02 §8`'s `trace_fact_history`: every window this subject and predicate had.

    Oldest first, because the point is the shape of the change — *the target moved from
    0.60 to 0.45 on 2026-08-12* — and a reversed list makes a reader reconstruct it.
    """
    if not owner:
        raise TemporalError("a read with no owner would cross tenants")
    with _lock:
        conn = _connect()
        return tuple(_row_to_fact(r) for r in conn.execute(
            f"""SELECT * FROM knowledge_facts
                WHERE {_VISIBLE} AND subject_entity_id = :subject
                  AND predicate = :predicate
                ORDER BY valid_from ASC, created_at ASC""",
            {"owner": owner, "project_id": project_id,
             "subject": subject_entity_id, "predicate": predicate}))


def contradictions(*, owner: str, project_id: Optional[str] = None,
                   limit: int = 50) -> tuple[dict[str, Any], ...]:
    """Live disagreements, with the cause named and both sides kept.

    `FIND_CONTRADICTIONS` in the operator registry. It returns the pair and the cause
    rather than a winner: `DOC 02 §9`'s correct outcome for two datasheets is *conflict
    exists, manufacturer is the higher authority for a product specification, retain
    both* — and which of those is the higher authority depends on the claim, which is
    `prefers`.
    """
    if not owner:
        raise TemporalError("a read with no owner would cross tenants")
    with _lock:
        conn = _connect()
        rows = conn.execute(
            f"""SELECT r.fact_id, r.other_fact_id, r.cause, r.method, r.created_at
                FROM knowledge_fact_relations r
                JOIN knowledge_facts f ON f.id = r.fact_id
                WHERE r.relation_type = 'contradicts' AND {_visible('f')}
                  AND f.invalidated_at IS NULL
                  AND r.fact_id < r.other_fact_id
                ORDER BY r.created_at DESC LIMIT :limit""",
            {"owner": owner, "project_id": project_id, "limit": limit}).fetchall()
        return tuple({"fact_id": r["fact_id"], "other_fact_id": r["other_fact_id"],
                      "cause": r["cause"], "method": r["method"],
                      "created_at": r["created_at"]} for r in rows)


def source_ref(fact_id: str, *, owner: str,
               project_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    """The citable origin of a fact: a **source ref, never a graph ref** (`DOC 02 §8`).

    A caller that publishes `kf_9f3a…` has published nothing an auditor can follow. The
    URI and the content hash are what let a claim be re-checked after the page changes,
    which is the reason the episode keeps a hash at all.

    `owner` is required even though a fact id is 64 bits of random hex. Unguessable is
    not an authorisation model, and this function's whole output is somebody's source
    URI — the same shape as the `/memory/{scope}` route that returned *a 200 for
    anybody who could name a scope* (`app/main.py`). A future route taking a fact id
    from a request would otherwise be a leak with no code change here.
    """
    with _lock:
        conn = _connect()
        row = conn.execute(
            f"""SELECT e.id, e.source_type, e.source_uri, e.content_hash,
                      e.captured_at, e.source_class, e.raw_blob_ref
               FROM knowledge_facts f JOIN knowledge_episodes e
                 ON e.id = f.source_episode_id
               WHERE f.id = :fact_id AND {_visible('f')}""",
            {"fact_id": fact_id, "owner": owner, "project_id": project_id}).fetchone()
        if row is None:
            return None
        return {"episode_id": row["id"], "source_type": row["source_type"],
                "source_uri": row["source_uri"], "content_hash": row["content_hash"],
                "captured_at": row["captured_at"], "source_class": row["source_class"],
                "raw_blob_ref": row["raw_blob_ref"]}


def corroboration(fact_id: str, *, owner: str,
                  project_id: Optional[str] = None) -> tuple[dict[str, Any], ...]:
    """Every episode that attests this fact, oldest first.

    `DOC 06 §1`'s `min_independent_sources` is a count of **these**, not of facts, and
    not of refs in a lane: `EvidenceRequirement.satisfied_by` counts refs in a lane, so
    two passages from one page satisfy a two-source requirement there. Here two rows
    mean two episodes, and two episodes mean two content hashes.
    """
    with _lock:
        conn = _connect()
        return tuple({
            "episode_id": r["id"], "source_uri": r["source_uri"],
            "content_hash": r["content_hash"], "source_class": r["source_class"],
            "observed_at": r["observed_at"],
        } for r in conn.execute(
            f"""SELECT e.id, e.source_uri, e.content_hash, e.source_class,
                      fe.observed_at
               FROM knowledge_fact_episodes fe
               JOIN knowledge_episodes e ON e.id = fe.episode_id
               JOIN knowledge_facts f ON f.id = fe.fact_id
               WHERE fe.fact_id = :fact_id AND {_visible('f')}
               ORDER BY fe.observed_at ASC""",
            {"fact_id": fact_id, "owner": owner, "project_id": project_id}))


def independent_sources(fact_id: str, *, owner: str,
                        project_id: Optional[str] = None) -> int:
    """How many distinct source **documents** attest this fact.

    Distinct by content hash, so the same datasheet fetched from two URLs counts once.
    That is the difference between corroboration and the appearance of it.
    """
    return len({row["content_hash"] for row in
                corroboration(fact_id, owner=owner, project_id=project_id)})


def promote(fact_id: str, *, to: str, owner: str, reviewed_by: str,
            project_id: Optional[str] = None) -> None:
    """Move a fact along `candidate_external → project_verified → approved_global`.

    One step at a time and forwards only, except to `rejected`. `DOC 02 §10` calls the
    last step *optional admin promotion*, and `docs/cognitive-contracts.md §14` records
    that global promotion is **never autonomous**. `reviewed_by` is required and saved
    with the transition; the authenticated caller must provide that identity. Global
    promotion also requires a reviewer distinct from the fact owner.
    """
    _one_of(to, APPROVAL_STATES, "approval_state")
    if not reviewed_by.strip():
        raise TemporalError("a promotion requires an identified reviewer")
    order = ("candidate_external", "project_verified", "approved_global")
    with _lock:
        conn = _connect()
        row = conn.execute(
            f"SELECT approval_state, scope FROM knowledge_facts "
            f"WHERE id = :fact_id AND {_visible()}",
            {"fact_id": fact_id, "owner": owner,
             "project_id": project_id}).fetchone()
        if row is None:
            raise TemporalError(f"fact {fact_id!r} does not exist")
        current = row["approval_state"]
        if to != "rejected":
            if current == "rejected":
                raise TemporalError("a rejected fact is not promoted, it is re-asserted")
            if order.index(to) != order.index(current) + 1:
                raise TemporalError(
                    f"{current} → {to} skips a step; the chain is "
                    f"{' → '.join(order)} and a skipped review is an unreviewed fact")
        if to == "approved_global" and reviewed_by == owner:
            raise TemporalError(
                "global approval requires a reviewer other than the fact owner")
        scope = "approved_global" if to == "approved_global" else row["scope"]
        conn.execute(
            "INSERT INTO knowledge_fact_approvals "
            "(fact_id, from_state, to_state, reviewer_id, created_at) "
            "VALUES (?,?,?,?,?)",
            (fact_id, current, to, reviewed_by, _now()))
        conn.execute(
            "UPDATE knowledge_facts SET approval_state = ?, scope = ? WHERE id = ?",
            (to, scope, fact_id))
        conn.commit()


def audit_facts_with_invalid_approval_scope() -> tuple[str, ...]:
    """Rows that could cross owners without the state required by the contract."""
    with _lock:
        conn = _connect()
        return tuple(row["id"] for row in conn.execute(
            "SELECT id FROM knowledge_facts WHERE "
            "(scope = 'approved_global' AND approval_state <> 'approved_global') "
            "OR (approval_state = 'approved_global' AND scope <> 'approved_global') "
            "ORDER BY id"))


# ── the audit half, because a write path can be bypassed ─────────────────────

def audit_facts_without_provenance() -> tuple[str, ...]:
    """Facts whose episode is gone. Should always be empty; the foreign key says so and
    a migration can turn foreign keys off."""
    with _lock:
        conn = _connect()
        return tuple(r["id"] for r in conn.execute(
            """SELECT f.id FROM knowledge_facts f
               LEFT JOIN knowledge_episodes e ON e.id = f.source_episode_id
               WHERE e.id IS NULL"""))


def audit_facts_claiming_absent_authority() -> tuple[str, ...]:
    """Facts whose `authority_class` disagrees with their episode's `source_class`.

    `assert_fact` refuses this, which is why the audit exists: the refusal is a write
    path, and a fact that got in behind it claims an authority its source never had.
    """
    with _lock:
        conn = _connect()
        return tuple(r["id"] for r in conn.execute(
            """SELECT f.id FROM knowledge_facts f
               JOIN knowledge_episodes e ON e.id = f.source_episode_id
               WHERE f.authority_class <> e.source_class"""))


def audit_facts_with_no_attesting_episode() -> tuple[str, ...]:
    """Facts absent from `knowledge_fact_episodes`.

    Every write path registers the fact's own episode there, so a row here means one
    got in another way — and `independent_sources` would report zero for a fact that
    plainly has one, which understates corroboration instead of overstating it. Still
    wrong, and quieter.
    """
    with _lock:
        conn = _connect()
        return tuple(r["id"] for r in conn.execute(
            """SELECT f.id FROM knowledge_facts f
               LEFT JOIN knowledge_fact_episodes fe ON fe.fact_id = f.id
               WHERE fe.fact_id IS NULL"""))


def audit_destroyed_history() -> tuple[str, ...]:
    """Supersession relations whose superseded fact is missing, or whose superseded
    fact is still open.

    Either shape means history was destroyed rather than closed — the first by
    deletion, the second by a `supersedes` written without closing the window, which
    leaves two facts both claiming to be current.
    """
    with _lock:
        conn = _connect()
        return tuple(r["id"] for r in conn.execute(
            """SELECT r.id FROM knowledge_fact_relations r
               LEFT JOIN knowledge_facts f ON f.id = r.other_fact_id
               WHERE r.relation_type = 'supersedes'
                 AND (f.id IS NULL OR f.valid_to IS NULL)"""))
