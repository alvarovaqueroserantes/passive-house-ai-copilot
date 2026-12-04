"""Memory **types**, each with an owner — not one memory (`DOC 09 §0`).

    Platform tendrá **tipos de memoria**, no "una memoria".

The failure this prevents is named in the document's own preamble: *evitar instalar
cuatro memorias solapadas*. Four stores that each accept anything is how a project fact
ends up in three places with three different answers, and how a client's name reaches a
global scope because whichever store took it had no rule against it.

So this module is a **router with refusals**, and its whole value is that every branch
either names an owner or says no:

    FACTUAL_PROJECT / FACTUAL_EXTERNAL / DECISION / ASSUMPTION  -> Brain C  (F5)
    PREFERENCE / OPEN_QUESTION                                  -> memory blocks
    EXPERIENCE / SKILL_CANDIDATE                                -> Brain D  (F8, absent)
    TRANSIENT                                                   -> nowhere, ever

WHY A CLASS WITH NO STORE IS A REFUSAL AND NOT A DROP

Brain D does not exist. An `EXPERIENCE` candidate therefore has an owner named and no
store to go to, and the honest outcome is a refusal that says which phase owns it —
`routes_to` returns the owner and `store_for` raises. A router that silently discarded
them would make F8 look like a smaller phase than it is, and this repository has twice
paid for a half that was built and then closed.

WHAT IS NOT HERE

Extraction. `DOC 09 §2`'s pattern is *raw interaction → salience extraction →
structured candidate memory*, and turning a conversation into candidates is a model's
judgement. This module classifies and routes a candidate somebody else built; the two
production paths that build them today — a memory-block write (F5) and a research claim
(F6) — are both deterministic and both already route.

Mem0, LightMem and StructMem are **not imported** (`DOC 09 §16`: benchmark first,
`§12`: the choice must show `quality gain > operational complexity + memory cost` on
the platform's own corpus, and `§13`: they may be adapters, never the authority on ownership).
Three libraries in the lock file for a lab that cannot run on this machine would be the
opposite of that rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional


class MemoryPolicyError(ValueError):
    """A refused candidate, with the reason named."""


# ── the taxonomy (`DOC 09 §1`) and its owners (`DOC 09 §0`) ─────────────────

#: The five kinds of memory, and they are kinds rather than stores: two of them live in
#: the same SQLite file and one does not exist yet.
MEMORY_TYPES: tuple[str, ...] = (
    "working",      # the current turn or task
    "episodic",     # what happened, with temporal context
    "semantic",     # consolidated facts and concepts
    "experience",   # how to do a task better — Brain D
    "procedural",   # versioned skills
)

#: Type → the module that owns it. A string rather than an import, because three of
#: these would be circular and one does not exist. `OWNERS` is what makes `DOC 09 §0`'s
#: *dueño explícito por tipo* checkable instead of aspirational.
OWNERS: dict[str, str] = {
    "working": "app.cognition.task_graph",
    "episodic": "app.cognition.temporal",
    "semantic": "app.cognition.temporal",
    "experience": "app.cognition.experience",   # F8 — does not exist yet
    "procedural": "app.cognition.experience",   # F8 — does not exist yet
}

#: The types whose owner is not built. Named here so a caller gets a refusal that
#: points at a phase rather than an ImportError.
#:
#: **Empty since F8.** `cognition.experience` exists, so an `EXPERIENCE` candidate now
#: routes to a real store instead of raising. F7 wrote the refusal and named the phase
#: that would remove it; this is that phase, and the set shrinking is how the handoff
#: reads as kept rather than as forgotten.
UNOWNED_TYPES: frozenset[str] = frozenset()


# ── write policy (`DOC 09 §6`) ──────────────────────────────────────────────

#: The nine classes every candidate is sorted into, verbatim and in order.
WRITE_CLASSES: tuple[str, ...] = (
    "FACTUAL_PROJECT", "FACTUAL_EXTERNAL", "DECISION", "ASSUMPTION", "PREFERENCE",
    "OPEN_QUESTION", "EXPERIENCE", "SKILL_CANDIDATE", "TRANSIENT",
)

#: Class → memory type. `TRANSIENT` maps to nothing: `DOC 09 §6` — *`TRANSIENT` no
#: llega a long-term* — and a class that maps to a type would eventually be stored by
#: a writer that forgot the rule.
_CLASS_TYPE: dict[str, Optional[str]] = {
    "FACTUAL_PROJECT": "semantic",
    "FACTUAL_EXTERNAL": "semantic",
    "DECISION": "episodic",
    "ASSUMPTION": "episodic",
    "PREFERENCE": "working",
    "OPEN_QUESTION": "working",
    "EXPERIENCE": "experience",
    "SKILL_CANDIDATE": "procedural",
    "TRANSIENT": None,
}


# ── salience (`DOC 09 §7`) ──────────────────────────────────────────────────

#: The seven reasons to keep something. A candidate needs **at least one**, which is
#: the document's *no guardar cada frase* as a gate rather than as advice.
SALIENCE: tuple[str, ...] = (
    "affects_future_decisions",
    "repeated",
    "user_confirmed",
    "changes_a_current_condition",
    "resolves_a_contradiction",
    "reusable_failure_recovery",
    "milestone",
)


@dataclass(frozen=True)
class Candidate:
    """A structured candidate memory, before anything decides where it goes.

    `provenance` is not optional in spirit: `DOC 09 §13` puts ownership, episodes and
    approvals in the relational store, and a candidate with no origin cannot be scoped,
    approved or revoked. It is checked in `classify`, where the refusal can say why.
    """

    text: str
    write_class: str
    owner: str
    salience: tuple[str, ...] = ()
    scope: str = "project"
    project_id: Optional[str] = None
    provenance: str = ""
    subject: str = ""
    predicate: str = ""
    value: Any = None
    unit: Optional[str] = None
    confidence: float = 0.5
    metadata: dict[str, Any] = field(default_factory=dict)


def memory_type(write_class: str) -> Optional[str]:
    """Which memory type a class belongs to; `None` for `TRANSIENT`."""
    if write_class not in WRITE_CLASSES:
        raise MemoryPolicyError(
            f"{write_class!r} is not a write class; the set is {list(WRITE_CLASSES)}")
    return _CLASS_TYPE[write_class]


def owner_module(write_class: str) -> Optional[str]:
    """The module that owns this class's memory type, or `None` for `TRANSIENT`."""
    kind = memory_type(write_class)
    return None if kind is None else OWNERS[kind]


def classify(candidate: Candidate) -> tuple[Optional[str], str]:
    """Where this candidate goes, and why — or `(None, reason)` for nowhere.

    Three refusals, each from the document:

      * **`TRANSIENT` never reaches long term** (`§6`). It is the only class that is
        allowed to be dropped, and it is dropped by name rather than by a threshold.
      * **no salience, no write** (`§7`). *No guardar cada frase*: a candidate that
        affects no decision, repeats nothing, was not confirmed, changes no condition,
        resolves nothing, recovers nothing and marks nothing is a sentence.
      * **no provenance, no write** (`§13`). Ownership and approval live in the
        relational store, and a memory nobody can attribute cannot be revoked when the
        project it came from is deleted.
    """
    if not candidate.owner:
        raise MemoryPolicyError("a candidate with no owner cannot be scoped")
    kind = memory_type(candidate.write_class)
    if kind is None:
        return None, "TRANSIENT never reaches long-term memory"
    if not candidate.text.strip() and candidate.value is None:
        return None, "an empty candidate says nothing"

    unknown = [s for s in candidate.salience if s not in SALIENCE]
    if unknown:
        raise MemoryPolicyError(
            f"{unknown} are not salience criteria; the seven are {list(SALIENCE)}")
    if not candidate.salience:
        return None, (
            "no salience criterion applies, so this is a sentence rather than a "
            "memory (`DOC 09 §7`)")
    if not candidate.provenance:
        return None, (
            "no provenance, so it could not be attributed, approved or revoked "
            "(`DOC 09 §13`)")
    return kind, f"{candidate.write_class} is {kind} memory, owned by {OWNERS[kind]}"


def store_for(write_class: str):
    """The module object that owns this class, imported lazily.

    Raises for a class whose owner is not built, naming the phase. `DOC 09 §0`'s
    *dueño explícito por tipo* is only true if asking for the owner of an unbuilt type
    fails loudly: the alternative is a candidate that classifies cleanly, routes
    nowhere, and is counted as stored.
    """
    kind = memory_type(write_class)
    if kind is None:
        raise MemoryPolicyError(
            f"{write_class} has no store on purpose — it never reaches long term")
    if kind in UNOWNED_TYPES:
        raise MemoryPolicyError(
            f"{kind} memory has no store yet. A {write_class} candidate is real work "
            "with nowhere to go, and discarding it quietly would make the phase that "
            "owns it look smaller than it is.")
    import importlib
    return importlib.import_module(OWNERS[kind])


# ── security: what global consolidation must never carry (`DOC 09 §15`) ─────

#: A workbook coordinate. `DOC 09 §15` blocks *coordinates + values that identify a
#: project*, and a coordinate is the half that is mechanically recognisable: a sheet
#: name, a bang, a cell, or one of PHPP's own defined names.
_COORDINATE = re.compile(r"\b[A-Za-zÄÖÜäöüß_][\w ]{0,30}![A-Z]{1,3}\d{1,5}\b")
_CELL = re.compile(r"\b[A-Z]{1,3}\d{1,5}\b")
#: An email address or a phone-shaped run of digits: client PII at its most common.
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"(?<!\d)(?:\+\d{1,3}[ -]?)?(?:\d[ -]?){9,14}(?!\d)")

#: The four things `DOC 09 §15` names, as the reasons a block reports.
GLOBAL_BLOCKS: tuple[str, ...] = (
    "client_pii", "project_identifying_coordinates", "proprietary_document_text",
    "confidential_commercial",
)


def global_blockers(candidate: Candidate) -> tuple[str, ...]:
    """Why this candidate may not be consolidated to a global scope.

    Empty means nothing here recognised a problem, which is **not** the same as safe.
    `DOC 09 §15`'s last line is the rule that actually decides: Brain D globalises
    *abstracciones de estrategia*, not private content — so promotion stays a person's
    action (`DOC 02 §10`, `docs/cognitive-contracts.md §14`) and this is a filter in
    front of it rather than a substitute for it.
    """
    text = f"{candidate.text}\n{candidate.subject} {candidate.predicate}"
    found: list[str] = []
    if _EMAIL.search(text) or _PHONE.search(text):
        found.append("client_pii")
    if _COORDINATE.search(text) or (
            _CELL.search(text) and candidate.value is not None):
        found.append("project_identifying_coordinates")
    if candidate.metadata.get("licence") not in (None, "", "public"):
        found.append("proprietary_document_text")
    if candidate.write_class == "FACTUAL_EXTERNAL" and \
            candidate.metadata.get("commercial_confidential"):
        found.append("confidential_commercial")
    return tuple(found)


def may_globalise(candidate: Candidate) -> bool:
    """Whether a candidate *could* be proposed for global scope. Never promotes."""
    return not global_blockers(candidate)


# ── garbage collection (`DOC 09 §14`) ───────────────────────────────────────

#: The five distinctions `DOC 09 §14` insists on, because *no borrar knowledge history
#: por TTL ciego*. The value is what may happen to each, not a number of days: a
#: superseded fact is kept for its lineage however old it is, and a rebuildable cache
#: is the only thing that may simply go.
GC_POLICY: dict[str, str] = {
    "raw_transient": "expire",        # a TTL is correct here and only here
    "superseded_fact": "keep_lineage",
    "obsolete_skill": "retire_keep_provenance",
    "cached_embedding": "rebuildable",
    "duplicate_summary": "merge",
}


def gc_action(kind: str) -> str:
    if kind not in GC_POLICY:
        raise MemoryPolicyError(
            f"{kind!r} has no garbage-collection policy. Adding one is a decision: "
            "the default must never become `expire`, which is the blind TTL "
            "`DOC 09 §14` forbids.")
    return GC_POLICY[kind]
