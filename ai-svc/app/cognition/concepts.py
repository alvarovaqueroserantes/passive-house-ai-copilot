"""Typed compatibility adapter over the canonical PHPP RDF/OWL vocabulary.

The versioned Turtle file owns concept identities, unit families, multilingual terms,
workbook names, and directed retrieval associations. Existing Python consumers keep
their stable ``Concept`` API; importing a second concept registry is not supported.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import phpp_concepts
from . import ontology_runtime as _ontology

#: Concept ids remain namespaced because the platform holds multiple vocabularies.
NAMESPACE = "phpp"
ConceptType = str
KPI = "kpi"
ASSEMBLY = "assembly"
SYSTEM = "system"
PROPERTY = "property"
CRITERION = "criterion"
CONCEPT_TYPES: tuple[str, ...] = _ontology.concept_types()
UNIT_FAMILIES: tuple[str, ...] = _ontology.unit_families()


@dataclass(frozen=True)
class Concept:
    """One domain concept, and the distinct source facets that can resolve it."""

    id: str
    canonical_name: str
    type: ConceptType
    unit_family: str = "none"
    lexicon_key: Optional[str] = None
    corpus_terms: tuple[str, ...] = ()
    named_ranges: tuple[str, ...] = ()
    user_terms: tuple[str, ...] = ()
    relates_to: tuple[str, ...] = field(default_factory=tuple)
    note: str = ""

    @property
    def aliases(self) -> tuple[str, ...]:
        """English/German PHPP workbook vocabulary, not user-language terms."""
        if not self.lexicon_key:
            return ()
        return tuple(phpp_concepts.CONCEPT_LEXICON.get(self.lexicon_key, ()))


def _cid(name: str) -> str:
    return f"{NAMESPACE}.{name}"


CONCEPTS: tuple[Concept, ...] = tuple(
    Concept(
        id=row["id"], canonical_name=row["canonical_name"], type=row["type"],
        unit_family=row["unit_family"], lexicon_key=row["lexicon_key"],
        corpus_terms=row["corpus_terms"], named_ranges=row["named_ranges"],
        user_terms=row["user_terms"], relates_to=row["relates_to"], note=row["note"],
    )
    for row in _ontology.concept_records()
)
_BY_ID = {c.id: c for c in CONCEPTS}
_BY_LEXICON: dict[str, list[Concept]] = {}
for _c in CONCEPTS:
    if _c.lexicon_key:
        _BY_LEXICON.setdefault(_c.lexicon_key, []).append(_c)
del _c


class UnknownConcept(KeyError):
    """A concept id nothing declares."""


def get(concept_id: str) -> Concept:
    key = str(concept_id).strip()
    if key in _BY_ID:
        return _BY_ID[key]
    # A bare name is accepted and namespaced, because a plan written by hand will say
    # `heating_demand` and refusing that would be pedantry rather than safety.
    prefixed = _cid(key)
    if prefixed in _BY_ID:
        return _BY_ID[prefixed]
    raise UnknownConcept(
        f"no concept {concept_id!r}; the vocabulary is {sorted(_BY_ID)}")


def ids() -> tuple[str, ...]:
    return tuple(c.id for c in CONCEPTS)


def resolve_word(text: str) -> tuple[Concept, ...]:
    """Concepts a user's word might mean, via the lexicon that already expands words.

    Reuses `phpp_concepts.expand_query` rather than matching here: that function owns
    umlaut folding, tokenisation and the alias table, and a second matcher would drift
    from it in the direction of whichever one got fixed last.
    """
    _base, expanded = phpp_concepts.expand_query(text or "")
    if not expanded:
        return ()
    hits: list[Concept] = []
    for key, concepts in _BY_LEXICON.items():
        alias_tokens = phpp_concepts._NORMALIZED_LEXICON.get(key, frozenset())
        if alias_tokens & expanded:
            hits.extend(concepts)
    # Also match on the canonical name and the corpus terms, so a question phrased in
    # the standard's language finds the concept even when the workbook's does not.
    for concept in CONCEPTS:
        if concept in hits:
            continue
        surfaces = ((concept.canonical_name,) + concept.corpus_terms
                    + concept.user_terms)
        tokens: set[str] = set()
        for surface in surfaces:
            tokens.update(phpp_concepts.tokenize(surface))
        if tokens & expanded:
            hits.append(concept)
    return tuple(dict.fromkeys(hits))


def path_between(start: str, end: str, *, max_depth: int = 3) -> tuple[str, ...]:
    """The shortest prescribed relation path between two concepts, or empty.

    This is `SEMANTIC_GRAPH_PATH`'s data, and it is deliberately a **prescribed**
    graph: `relates_to` is hand-curated, exactly as `DOC 02 §2.2` prescribes an
    ontology before permitting a learned extension. A derived layer — two concepts
    bound into one dependency cone, say — is a later decision, because an edge nobody
    reviewed is an edge an answer would cite.

    It is also NOT the formula DAG, and the distinction is the whole of `DOC 13 §3`:
    this says two concepts are related in the domain, the DAG says one cell appears in
    another's computation. Never infer one from the other.
    """
    origin, target = get(start).id, get(end).id
    if origin == target:
        return (origin,)
    seen = {origin}
    frontier: list[tuple[str, ...]] = [(origin,)]
    for _ in range(max_depth):
        nxt: list[tuple[str, ...]] = []
        for path in frontier:
            for neighbour in get(path[-1]).relates_to:
                if neighbour == target:
                    return path + (neighbour,)
                if neighbour in seen or neighbour not in _BY_ID:
                    continue
                seen.add(neighbour)
                nxt.append(path + (neighbour,))
        if not nxt:
            break
        frontier = nxt
    return ()


def corpus_query(concept_id: str, *, related_to: Optional[str] = None) -> str:
    """The Brain B query for one concept, optionally spanning a prescribed relation.

    A query rather than a stored passage id, because a stored id rots: the corpus is
    re-indexed, ids move, and a binding table would point at passages that shifted
    underneath it — silently, since a missing chunk reads the same as a concept with no
    definition.

    `related_to` is what makes `path_between` reachable from the answer path, and it is
    the only use of a semantic path this phase permits. A question spanning two
    concepts — *how does shading affect heating demand* — retrieves better when the
    query carries the vocabulary of the concepts **between** them, which a query for
    either endpoint alone does not contain. The path is reviewed, so the added terms
    are reviewed; and a query mints nothing, so enriching one cannot flatten authority
    the way substituting a neighbour's workbook cell would.

    The endpoints' own terms stay first, and **at most one intermediate is used**. That
    cap is a measurement, not a taste: over the 15 concepts, 23 of the 105 pairs are
    joined only by a two-intermediate path, and those paths are connectivity rather
    than explanation. `shading → heating_demand` resolves through
    `windows → thermal_bridge`, so an uncapped query asks the corpus about `f_Rsi` to
    answer a question about solar shading. Two concepts' full vocabulary is also enough
    to outweigh both endpoints', which turns enrichment into dilution.

    Beyond one hop the endpoints alone are the honest query: the concepts are related,
    and this table does not know how.
    """
    concept = get(concept_id)
    terms = list(concept.corpus_terms or (concept.canonical_name,))
    if not related_to:
        return " ".join(terms)

    other = get(related_to)
    terms += list(other.corpus_terms or (other.canonical_name,))
    # `max_depth=2` is one edge in each direction: start, one middle, end.
    for middle in path_between(concept.id, other.id, max_depth=2)[1:-1]:
        terms += list(get(middle).corpus_terms or ())
    seen: set[str] = set()
    return " ".join(t for t in terms if not (t in seen or seen.add(t)))


def validate() -> None:
    """Refuse a registry that cannot be trusted. Called at import.

    Every check here is a way the table could lie: a duplicate id, a relation to a
    concept nobody declares, a unit family outside the enumeration, or an alias key
    the lexicon does not have. The last one matters most — a concept whose
    `lexicon_key` is a typo silently has no workbook vocabulary, and the failure looks
    like the workbook simply not mentioning it.
    """
    # Computed from CONCEPTS rather than compared against `_BY_ID`: that index is
    # built once at import, so comparing lengths reports "duplicate" for any concept
    # added afterwards — which is every concept a test adds to check another rule, and
    # it masked three of them.
    seen_ids: set[str] = set()
    known = {c.id for c in CONCEPTS}
    for concept in CONCEPTS:
        if concept.id in seen_ids:
            raise RuntimeError(f"duplicate concept id {concept.id!r} in CONCEPTS")
        seen_ids.add(concept.id)
    for concept in CONCEPTS:
        if not concept.id.startswith(f"{NAMESPACE}."):
            raise RuntimeError(f"{concept.id} is not namespaced")
        if concept.type not in CONCEPT_TYPES:
            raise RuntimeError(f"{concept.id}: unknown type {concept.type!r}")
        if concept.unit_family not in UNIT_FAMILIES:
            raise RuntimeError(
                f"{concept.id}: unknown unit family {concept.unit_family!r}")
        if concept.lexicon_key and concept.lexicon_key not in \
                phpp_concepts.CONCEPT_LEXICON:
            raise RuntimeError(
                f"{concept.id}: lexicon_key {concept.lexicon_key!r} is not in "
                "phpp_concepts.CONCEPT_LEXICON — it would silently have no workbook "
                "vocabulary")
        for other in concept.relates_to:
            if other not in known:
                raise RuntimeError(f"{concept.id} relates to unknown {other!r}")
            if other == concept.id:
                raise RuntimeError(f"{concept.id} relates to itself")
        if not concept.corpus_terms and not concept.lexicon_key \
                and not concept.user_terms:
            raise RuntimeError(
                f"{concept.id} has neither corpus terms nor workbook vocabulary, so "
                "nothing can ever resolve it")


validate()
