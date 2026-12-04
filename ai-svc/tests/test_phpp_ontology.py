from rdflib import Graph, Literal, RDF, URIRef
from rdflib.namespace import XSD

from app.cognition import concepts, ontology_runtime
from app.cognition.ontology_runtime import PHPP


def test_turtle_is_the_canonical_registry_and_round_trips_to_python():
    graph = ontology_runtime.load_graph()
    records = ontology_runtime.concept_records(graph)

    assert ontology_runtime.ontology_version(graph) == "1.0.0"
    assert len(records) == 15
    assert {row["id"] for row in records} == set(concepts.ids())
    assert len({row["id"] for row in records}) == len(records)
    for row in records:
        adapted = concepts.get(row["id"])
        assert adapted.canonical_name == row["canonical_name"]
        assert adapted.type == row["type"]
        assert adapted.unit_family == row["unit_family"]
        assert adapted.corpus_terms == row["corpus_terms"]
        assert adapted.named_ranges == row["named_ranges"]
        assert adapted.user_terms == row["user_terms"]
        assert adapted.relates_to == row["relates_to"]


def test_shacl_validates_the_canonical_vocabulary():
    conforms, report = ontology_runtime.validate_graph()
    assert conforms, report


def test_workbook_aliases_and_spanish_user_terms_are_distinct():
    graph = ontology_runtime.load_graph()
    shading = PHPP.shading
    assert Literal("verschattung", lang="de") in set(
        graph.objects(shading, PHPP.workbookAlias))
    assert Literal("sombreamiento", lang="es") in set(
        graph.objects(shading, PHPP.userTerm))
    assert Literal("sombreamiento", lang="es") not in set(
        graph.objects(shading, PHPP.workbookAlias))


def test_relation_nodes_keep_direction_and_explicit_noncausal_meaning():
    graph = ontology_runtime.load_graph()
    relations = list(graph.objects(PHPP.shading, PHPP.hasAssociation))
    assert relations
    assert not list(graph.triples((None, PHPP.causes, None)))
    assert URIRef(str(PHPP) + "relatedTo") not in set(graph.predicates())
    for relation in relations:
        meaning = str(graph.value(relation, PHPP.meaning)).lower()
        assert "directed from" in meaning
        assert "no causality" in meaning
        assert "no evidence" in meaning


def test_shacl_rejects_a_relation_target_that_is_not_a_declared_concept():
    graph = ontology_runtime.load_graph()
    relation = next(graph.objects(PHPP.shading, PHPP.hasAssociation))
    graph.remove((relation, PHPP.targetConcept, None))
    graph.add((relation, PHPP.targetConcept, PHPP.not_a_concept))

    conforms, report = ontology_runtime.validate_graph(graph)
    assert not conforms
    assert "targetConcept" in report


def test_shacl_requires_an_identified_reviewer_for_lexical_bindings():
    graph = Graph()
    binding = URIRef("urn:test:binding")
    graph.add((binding, RDF.type, PHPP.WorkbookBinding))
    graph.add((binding, PHPP.boundConcept, PHPP.heating_demand))
    graph.add((binding, PHPP.coordinate, Literal("Verification!I36", datatype=XSD.string)))
    graph.add((binding, PHPP.workbookSha, Literal("a" * 64, datatype=XSD.string)))
    graph.add((binding, PHPP.bindingMethod,
               Literal("reviewed_concept_index", datatype=XSD.string)))
    graph.add((binding, PHPP.confidence, Literal("0.9", datatype=XSD.decimal)))

    conforms, report = ontology_runtime.validate_graph(graph)
    assert not conforms
    assert "reviewedBy" in report
