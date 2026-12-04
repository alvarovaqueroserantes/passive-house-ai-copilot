"""Where a concept lives in each brain, and the rule that keeps them apart.

`DOC 14` Wave 4's exit criterion, verbatim: *the same concept resolves workbook +
standard + project context **without mixing authority***. That last clause is the
deliverable. Resolving three facets is bookkeeping; resolving them into three
separately-labelled answers is the thing that stops a workbook cell from answering a
question about BODYE.

So a `Resolution` has one field per brain and **no merged field**. There is deliberately
no `.value`, no `.best`, no `.answer`. A caller that wants the current value reads
`brain_a`; a caller that wants what the standard requires reads `brain_b`; and a caller
that wants both has to say so, twice, in a sentence that names each source. That is the
same discipline the Evidence Ledger's lanes already impose on a citation, moved one
layer up to where the question is asked rather than where the answer is cited.

WHAT IS STORED AND WHAT IS RESOLVED

Brain A bindings are **stored**, keyed on the workbook's own content hash: a coordinate
is true of one file forever, and re-deriving it would mean re-compiling a 589k-node
graph to answer a question the platform already answered.

Brain B is **resolved**, because a stored `chunk_id` rots — the corpus is re-indexed,
ids move, and a binding table would point at passages that shifted underneath it
silently, since a missing chunk reads exactly like a concept with no definition.

Brain C and Brain D are **declared and empty**, with the phase that fills them named.
An empty facet that says which phase owns it is a gap; an absent facet is a surprise.
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings
from . import concepts as _concepts

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

#: How a binding was arrived at. Recorded because the three are not equally
#: trustworthy and an answer built on one should be able to say which.
BY_NAMED_RANGE = "named_range"      # the concept declares a PHPP defined name
BY_INDEX = "concept_index"          # proposal only; never an authorized binding
BY_REVIEWED_INDEX = "reviewed_concept_index"  # a person approved a candidate
BY_OPERATOR = "operator_result"     # a tool resolved it while answering something else
BINDING_METHODS: tuple[str, ...] = (BY_NAMED_RANGE, BY_REVIEWED_INDEX, BY_OPERATOR)

MAX_BINDINGS_PER_CONCEPT = 8

_SCHEMA = """
-- `DOC 01 §26`, and its own constraint restated because it is the important one:
-- this table CONTAINS NO DAG DEPENDENCIES. It says where a concept lives in one
-- workbook. What that cell computes from is `CompactGraph`'s question, and the two
-- must never be inferred from each other (`DOC 13 §3`).
CREATE TABLE IF NOT EXISTS workbook_bindings (
    workbook_content_sha TEXT NOT NULL,
    concept_id      TEXT NOT NULL,
    coordinate      TEXT NOT NULL,
    named_range     TEXT,
    role            TEXT NOT NULL DEFAULT '',
    binding_method  TEXT NOT NULL,
    confidence      REAL NOT NULL DEFAULT 0.0,
    reviewed_by     TEXT NOT NULL DEFAULT '',
    created_at      REAL NOT NULL,
    PRIMARY KEY (workbook_content_sha, concept_id, coordinate)
);

-- The registry is code, not data — `cognition/concepts.py` is the authority and a
-- table that could disagree with it would be a second vocabulary. These two exist so
-- a resolution can be READ BACK for a workbook nobody has recompiled, and so an
-- operator can look a concept up by alias without importing the module.
CREATE TABLE IF NOT EXISTS knowledge_concepts (
    id            TEXT PRIMARY KEY,
    canonical_name TEXT NOT NULL,
    concept_type  TEXT NOT NULL,
    unit_family   TEXT NOT NULL DEFAULT 'none',
    updated_at    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_aliases (
    concept_id  TEXT NOT NULL,
    alias       TEXT NOT NULL,
    language    TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (concept_id, alias, source_type)
);

CREATE INDEX IF NOT EXISTS idx_workbook_bindings_concept
    ON workbook_bindings(concept_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_aliases_alias
    ON knowledge_aliases(alias);
"""


def _now() -> float:
    return time.time()


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=10000,
        journal_mode="WAL",
        foreign_keys=False,
    )
    conn.executescript(_SCHEMA)
    columns = {row["name"] for row in conn.execute(
        "PRAGMA table_info(workbook_bindings)")}
    if "reviewed_by" not in columns:
        conn.execute(
            "ALTER TABLE workbook_bindings ADD COLUMN reviewed_by "
            "TEXT NOT NULL DEFAULT ''")
    conn.commit()
    _conn = conn
    return conn


# ── the registry, mirrored so it can be read without importing the module ────

def sync_registry() -> int:
    """Write `concepts.CONCEPTS` into the tables. Idempotent; returns the row count.

    The code stays the authority. This is a mirror so a query can join on it, and it is
    rewritten wholesale rather than merged: a concept removed from the registry must
    disappear here too, or a stale row becomes a vocabulary nobody declared.
    """
    rows = 0
    with _lock:
        conn = _connect()
        conn.execute("DELETE FROM knowledge_aliases")
        conn.execute("DELETE FROM knowledge_concepts")
        now = _now()
        for concept in _concepts.CONCEPTS:
            conn.execute(
                "INSERT INTO knowledge_concepts "
                "(id, canonical_name, concept_type, unit_family, updated_at) "
                "VALUES (?,?,?,?,?)",
                (concept.id, concept.canonical_name, concept.type,
                 concept.unit_family, now))
            rows += 1
            # `source_type` is in the primary key, so the same word may legitimately
            # appear as workbook vocabulary AND as a user term without colliding.
            for alias in concept.aliases:
                conn.execute(
                    "INSERT OR IGNORE INTO knowledge_aliases "
                    "(concept_id, alias, language, source_type) VALUES (?,?,?,?)",
                    (concept.id, alias, "", "workbook"))
            for alias in concept.corpus_terms:
                conn.execute(
                    "INSERT OR IGNORE INTO knowledge_aliases "
                    "(concept_id, alias, language, source_type) VALUES (?,?,?,?)",
                    (concept.id, alias, "", "corpus"))
            for alias in concept.user_terms:
                conn.execute(
                    "INSERT OR IGNORE INTO knowledge_aliases "
                    "(concept_id, alias, language, source_type) VALUES (?,?,?,?)",
                    (concept.id, alias, "es", "user"))
        conn.commit()
    return rows


# ── Brain A: stored bindings ─────────────────────────────────────────────────

@dataclass(frozen=True)
class WorkbookBinding:
    """Where one concept lives in one workbook. No dependencies, by construction."""

    concept_id: str
    coordinate: str
    named_range: Optional[str] = None
    role: str = ""
    binding_method: str = BY_REVIEWED_INDEX
    confidence: float = 0.0
    reviewed_by: str = ""


def bind(workbook_sha: str, binding: WorkbookBinding) -> WorkbookBinding:
    """Record where a concept lives in one workbook."""
    # Normalised, not merely validated. `concepts.get` accepts a bare `roof` and
    # returns `phpp.roof`; storing the bare form wrote rows every reader then missed,
    # because `bindings_for` normalises and the two disagreed silently.
    concept = _concepts.get(binding.concept_id)
    binding = WorkbookBinding(
        concept_id=concept.id, coordinate=binding.coordinate,
        named_range=binding.named_range, role=binding.role,
        binding_method=binding.binding_method, confidence=binding.confidence,
        reviewed_by=str(binding.reviewed_by or "").strip())
    if not binding.coordinate.strip():
        raise ValueError("a workbook binding requires a coordinate or named range")
    if binding.binding_method == BY_INDEX:
        raise ValueError(
            "a ConceptIndex match is a proposal, not an authorized binding; "
            "store it only after review")
    if binding.binding_method not in BINDING_METHODS:
        raise ValueError(
            f"unknown binding method {binding.binding_method!r}; "
            f"one of {list(BINDING_METHODS)}")
    if (not math.isfinite(float(binding.confidence))
            or not 0.0 <= float(binding.confidence) <= 1.0):
        raise ValueError("binding confidence must be finite and between 0 and 1")
    if binding.binding_method == BY_NAMED_RANGE:
        if (not binding.named_range
                or binding.named_range not in concept.named_ranges):
            raise ValueError(
                f"{concept.id} does not declare named range {binding.named_range!r}")
    if not workbook_sha:
        raise ValueError(
            "a binding with no workbook hash is a binding to every workbook, which is "
            "what a coordinate is not")
    if binding.binding_method == BY_REVIEWED_INDEX and not binding.reviewed_by:
        raise ValueError(
            "a ConceptIndex candidate needs an identified reviewer before binding")
    with _lock:
        conn = _connect()
        n = conn.execute(
            "SELECT COUNT(*) c FROM workbook_bindings "
            "WHERE workbook_content_sha = ? AND concept_id = ?",
            (workbook_sha, binding.concept_id)).fetchone()["c"]
        if n >= MAX_BINDINGS_PER_CONCEPT:
            raise ValueError(
                f"{binding.concept_id} already has {n} bindings in this workbook; a "
                f"concept that lives in more than {MAX_BINDINGS_PER_CONCEPT} places "
                "is a concept that needs splitting, not another row")
        conn.execute(
            "INSERT OR REPLACE INTO workbook_bindings "
            "(workbook_content_sha, concept_id, coordinate, named_range, role, "
            " binding_method, confidence, reviewed_by, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (workbook_sha, binding.concept_id, binding.coordinate,
             binding.named_range, binding.role, binding.binding_method,
             float(binding.confidence), binding.reviewed_by, _now()))
        conn.commit()
    return binding


def bindings_for(workbook_sha: str, concept_id: str) -> tuple[WorkbookBinding, ...]:
    """Where this concept lives in this workbook, most confident first."""
    concept = _concepts.get(concept_id)
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT * FROM workbook_bindings "
            "WHERE workbook_content_sha = ? AND concept_id = ? "
            "ORDER BY confidence DESC, coordinate ASC",
            (workbook_sha, concept.id)).fetchall()
    return tuple(
        WorkbookBinding(
            concept_id=r["concept_id"], coordinate=r["coordinate"],
            named_range=r["named_range"], role=r["role"] or "",
            binding_method=r["binding_method"], confidence=float(r["confidence"]),
            reviewed_by=r["reviewed_by"] or "")
        for r in rows)


def bindings_for_workbook(workbook_sha: str) -> tuple[WorkbookBinding, ...]:
    """Every authorized binding for one workbook hash, confidence first."""
    if not workbook_sha:
        return ()
    with _lock:
        rows = _connect().execute(
            "SELECT * FROM workbook_bindings WHERE workbook_content_sha = ? "
            "ORDER BY concept_id, confidence DESC, coordinate ASC",
            (workbook_sha,)).fetchall()
    return tuple(WorkbookBinding(
        concept_id=r["concept_id"], coordinate=r["coordinate"],
        named_range=r["named_range"], role=r["role"] or "",
        binding_method=r["binding_method"], confidence=float(r["confidence"]),
        reviewed_by=r["reviewed_by"] or "") for r in rows)


def forget_workbook(workbook_sha: str) -> int:
    """Drop every binding for one workbook. For a recompile, not for a delete."""
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "DELETE FROM workbook_bindings WHERE workbook_content_sha = ?",
            (workbook_sha,))
        conn.commit()
        return cur.rowcount


# ── the bridge ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Resolution:
    """One concept, resolved per brain, with the facets kept apart.

    There is no merged field and there will not be one. `DOC 14` Wave 4's criterion is
    *without mixing authority*, and the cheapest way to violate it would be a
    convenience property that returns "the answer" — which would then be a workbook
    cell for a question about the standard, or a corpus passage for a question about
    this file.
    """

    concept_id: str
    canonical_name: str
    unit_family: str
    #: Brain A — this workbook. Coordinates, stored, hash-keyed.
    brain_a: tuple[WorkbookBinding, ...] = ()
    #: Brain B — the standard. A QUERY, not passages: resolving it is retrieval's job
    #: and doing it here would put a corpus read behind a concept lookup.
    brain_b_query: str = ""
    #: Brain C — project and world context. F5.
    brain_c: tuple[Any, ...] = field(default_factory=tuple)
    #: Brain D — procedural guidance. F8. Never a citable factual lane.
    brain_d: tuple[Any, ...] = field(default_factory=tuple)
    #: Phases that own the facets that are empty because they do not exist yet.
    pending_facets: tuple[str, ...] = ()

    @property
    def has_workbook_facet(self) -> bool:
        return bool(self.brain_a)

    @property
    def authorities(self) -> tuple[str, ...]:
        """Which brains can answer for this concept right now, as letters."""
        out = []
        if self.brain_a:
            out.append("A")
        if self.brain_b_query:
            out.append("B")
        if self.brain_c:
            out.append("C")
        if self.brain_d:
            out.append("D")
        return tuple(out)


def resolve(concept_id: str, *, workbook_sha: str = "",
            related_to: str = "") -> Resolution:
    """The four facets of one concept, separately labelled.

    `workbook_sha` empty is a legitimate call: a question about the standard has no
    file, and the Brain B facet resolves without one. That asymmetry is the point —
    with no workbook, `brain_a` is empty and nothing substitutes for it.

    `related_to` widens **only** the Brain B query, along a reviewed relation path. It
    deliberately does not widen `brain_a`: answering a question about shading with the
    solar-gains cell because the two are related would flatten authority along a second
    axis, and a prescribed edge is not a licence to substitute one concept's number for
    another's.
    """
    concept = _concepts.get(concept_id)
    brain_a = bindings_for(workbook_sha, concept.id) if workbook_sha else ()
    other = ""
    if related_to:
        try:
            other = _concepts.get(related_to).id
        except _concepts.UnknownConcept:
            other = ""
    pending = []
    if not concept.corpus_terms:
        pending.append("B: the concept declares no corpus vocabulary")
    pending.append("C: temporal project context is F5")
    pending.append("D: experience and skills is F8")
    return Resolution(
        concept_id=concept.id,
        canonical_name=concept.canonical_name,
        unit_family=concept.unit_family,
        brain_a=brain_a,
        brain_b_query=_concepts.corpus_query(concept.id, related_to=other or None),
        pending_facets=tuple(pending),
    )


def resolve_word(text: str, *, workbook_sha: str = "") -> tuple[Resolution, ...]:
    """Every concept a user's word might mean, each resolved per brain."""
    return tuple(resolve(c.id, workbook_sha=workbook_sha)
                 for c in _concepts.resolve_word(text))


def seed_from_named_ranges(workbook_sha: str,
                           available: Iterable[str]) -> tuple[str, ...]:
    """Bind every concept whose declared PHPP defined name this workbook has.

    The cheapest and most trustworthy binding method there is: the concept says which
    defined name it is the meaning of, and the workbook either has that name or does
    not. No ranking, no lexical match, no confidence below 1.0.

    PHPP does not translate its defined names, so this works on a German workbook
    unchanged — which is the same reason the lexicon holds German aliases rather than
    English ones with a translation step.
    """
    present = {str(name) for name in available}
    bound: list[str] = []
    for concept in _concepts.CONCEPTS:
        for named_range in concept.named_ranges:
            if named_range not in present:
                continue
            bind(workbook_sha, WorkbookBinding(
                concept_id=concept.id, coordinate=named_range,
                named_range=named_range, role="kpi" if concept.type == "kpi" else "",
                binding_method=BY_NAMED_RANGE, confidence=1.0))
            bound.append(concept.id)
    return tuple(dict.fromkeys(bound))


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None
