"""Load and validate the canonical PHPP RDF/OWL vocabulary.

The Turtle files are the source of truth. This module deliberately exports plain
records rather than depending on the Python concept adapter, which lets both
``concepts.py`` and the workbook lexicon read the same RDF without a circular import.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from rdflib import Graph, Literal, Namespace, RDF, URIRef
from rdflib.namespace import OWL, RDFS

PHPP = Namespace("https://example.com/ontology/phpp/")
ONTOLOGY_DIR = Path(__file__).with_name("ontology")
ONTOLOGY_PATH = ONTOLOGY_DIR / "phpp.ttl"
SHAPES_PATH = ONTOLOGY_DIR / "shapes.ttl"
ONTOLOGY_URI = URIRef(str(PHPP))


def load_graph(path: Path | None = None) -> Graph:
    """Parse the checked-in Turtle vocabulary into an independent RDF graph."""
    graph = Graph()
    graph.parse(path or ONTOLOGY_PATH, format="turtle")
    return graph


def ontology_version(graph: Graph | None = None) -> str:
    graph = graph or load_graph()
    value = graph.value(ONTOLOGY_URI, OWL.versionInfo)
    if not isinstance(value, Literal) or not str(value).strip():
        raise ValueError("PHPP ontology must declare owl:versionInfo")
    return str(value)


def _local(uri: Any) -> str:
    text = str(uri)
    if not text.startswith(str(PHPP)):
        raise ValueError(f"outside the PHPP ontology namespace: {text}")
    return text[len(str(PHPP)):]


def concept_records(graph: Graph | None = None) -> tuple[dict[str, Any], ...]:
    """Return concepts in stable ID order for the backwards-compatible adapter."""
    graph = graph or load_graph()
    records: list[dict[str, Any]] = []
    for subject in sorted(graph.subjects(RDF.type, PHPP.Concept), key=str):
        name = _local(subject)
        kind = graph.value(subject, PHPP.conceptType)
        unit = graph.value(subject, PHPP.unitFamily)
        canonical = graph.value(subject, PHPP.canonicalName)
        if kind is None or unit is None or canonical is None:
            raise ValueError(f"incomplete concept record: {subject}")
        key = graph.value(subject, PHPP.lexiconKey)
        note = graph.value(subject, PHPP.note)
        associations = []
        for relation in graph.objects(subject, PHPP.hasAssociation):
            if (graph.value(relation, RDF.type) != PHPP.RetrievalAssociation
                    or graph.value(relation, PHPP.sourceConcept) != subject):
                continue
            target = graph.value(relation, PHPP.targetConcept)
            ordinal = graph.value(relation, PHPP.ordinal)
            if target is None or ordinal is None:
                raise ValueError(f"incomplete directed association: {relation}")
            associations.append((int(ordinal), f"phpp.{_local(target)}"))
        records.append({
            "id": f"phpp.{name}",
            "canonical_name": str(canonical),
            "type": _local(kind).lower(),
            "unit_family": _local(unit).removeprefix("unit_"),
            "lexicon_key": str(key) if key is not None else None,
            "aliases": tuple(sorted({str(v) for v in graph.objects(subject, PHPP.workbookAlias)})),
            "corpus_terms": tuple(sorted({str(v) for v in graph.objects(subject, PHPP.corpusTerm)})),
            "named_ranges": tuple(sorted({str(v) for v in graph.objects(subject, PHPP.namedRange)})),
            "user_terms": tuple(sorted({str(v) for v in graph.objects(subject, PHPP.userTerm)})),
            "relates_to": tuple(target for _, target in sorted(associations)),
            "note": str(note) if note is not None else "",
        })
    return tuple(records)


def lexicon_from_ontology(graph: Graph | None = None) -> dict[str, tuple[str, ...]]:
    """Build the workbook-only English/German lexicon from ontology assertions."""
    graph = graph or load_graph()
    aliases: dict[str, set[str]] = {}
    for subject in graph.subjects(RDF.type, PHPP.Concept):
        key = graph.value(subject, PHPP.lexiconKey)
        if key is None:
            continue
        aliases.setdefault(str(key), set()).update(
            str(value) for value in graph.objects(subject, PHPP.workbookAlias))
    return {key: tuple(sorted(values)) for key, values in sorted(aliases.items())}


def concept_types(graph: Graph | None = None) -> tuple[str, ...]:
    graph = graph or load_graph()
    return tuple(sorted(_local(subject).lower() for subject in
                        graph.subjects(RDF.type, PHPP.ConceptType)))


def unit_families(graph: Graph | None = None) -> tuple[str, ...]:
    graph = graph or load_graph()
    return tuple(sorted(_local(subject).removeprefix("unit_") for subject in
                        graph.subjects(RDF.type, PHPP.UnitFamily)))


def validate_graph(data_graph: Graph | None = None) -> tuple[bool, str]:
    """Validate ontology data against the checked-in SHACL shapes."""
    from pyshacl import validate

    data = data_graph if data_graph is not None else load_graph()
    shapes = Graph()
    shapes.parse(SHAPES_PATH, format="turtle")
    conforms, _report, report_text = validate(
        data_graph=data,
        shacl_graph=shapes,
        inference="none",
        abort_on_first=False,
        allow_infos=False,
        allow_warnings=False,
        meta_shacl=True,
        do_owl_imports=False,
        serialize_report_graph=False,
    )
    return bool(conforms), str(report_text)
