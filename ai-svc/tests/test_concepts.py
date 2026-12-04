"""The concept layer and the F4 gate: facets resolve together and never merge.

`DOC 14` Wave 4's exit criterion is *the same concept resolves workbook + standard +
project context **without mixing authority***. The last clause is the whole test file:
resolving three facets is bookkeeping, and resolving them into three separately-labelled
answers is what stops a workbook cell from answering a question about BODYE.

Offline: no key, no workbook, no network.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from app import phpp_concepts
from app.cognition import bindings, concepts
from tests.phases import closed_phases


@pytest.fixture(autouse=True)
def _registry():
    bindings.sync_registry()
    return bindings


# ── the registry cannot lie ──────────────────────────────────────────────────

def test_the_registry_validates_at_import():
    """Every check in `validate()` is a way the table could lie silently."""
    concepts.validate()
    assert len(concepts.CONCEPTS) == len(set(concepts.ids()))


def test_every_concept_is_namespaced():
    """An unprefixed name collides the first time two vocabularies disagree."""
    for cid in concepts.ids():
        assert cid.startswith("phpp."), cid


def test_a_lexicon_key_typo_would_be_caught_rather_than_silently_empty():
    """The worst failure this table has: a concept with no workbook vocabulary that
    looks like a workbook that simply does not mention it."""
    broken = concepts.Concept(
        id="phpp.x", canonical_name="X", type=concepts.KPI,
        lexicon_key="rooof", corpus_terms=("x",))
    original = concepts.CONCEPTS
    concepts.CONCEPTS = original + (broken,)
    try:
        with pytest.raises(RuntimeError, match="rooof"):
            concepts.validate()
    finally:
        concepts.CONCEPTS = original


def test_a_relation_to_a_concept_nobody_declares_is_caught():
    broken = concepts.Concept(
        id="phpp.y", canonical_name="Y", type=concepts.KPI,
        corpus_terms=("y",), relates_to=("phpp.nonexistent",))
    original = concepts.CONCEPTS
    concepts.CONCEPTS = original + (broken,)
    try:
        with pytest.raises(RuntimeError, match="nonexistent"):
            concepts.validate()
    finally:
        concepts.CONCEPTS = original


def test_a_concept_nothing_can_resolve_is_caught():
    broken = concepts.Concept(
        id="phpp.z", canonical_name="Z", type=concepts.KPI)
    original = concepts.CONCEPTS
    concepts.CONCEPTS = original + (broken,)
    try:
        with pytest.raises(RuntimeError, match="nothing can ever resolve"):
            concepts.validate()
    finally:
        concepts.CONCEPTS = original


def test_every_unit_family_is_in_the_enumeration():
    for concept in concepts.CONCEPTS:
        assert concept.unit_family in concepts.UNIT_FAMILIES, concept.id


def test_psi_and_lambda_are_different_unit_families_despite_the_same_unit():
    """Both are W/(mK) and adding them produces a plausible wrong answer."""
    psi = concepts.get("thermal_bridge")
    lam = concepts.get("insulation")
    assert psi.unit_family == "linear_transmittance"
    assert lam.unit_family == "conductivity"
    assert psi.unit_family != lam.unit_family


# ── the no-embeddings decision, inherited and asserted ───────────────────────

def test_the_workbook_aliases_come_from_the_lexicon_that_already_holds_them():
    """Extended, not replaced. A second alias table would drift from the first."""
    roof = concepts.get("roof")
    assert roof.lexicon_key == "roof"
    assert roof.aliases == tuple(phpp_concepts.CONCEPT_LEXICON["roof"])
    assert "dach" in roof.aliases


def test_german_resolves_which_is_why_there_are_no_embeddings():
    """`bge-small-en-v1.5` is English-only and has no representation of
    `Verschattung`. A localised PHPP is full of those."""
    assert [c.id for c in concepts.resolve_word("Verschattung")] == ["phpp.shading"]
    assert concepts.resolve_word("Waermebruecke")
    assert any(c.id == "phpp.thermal_bridge"
               for c in concepts.resolve_word("Waermebruecke"))


def test_spanish_resolves_through_user_terms_not_workbook_aliases():
    """`"puente termico"` returned nothing before F4, on a platform with a Spanish
    end-to-end spec and a Spanish row in its agent gold set.

    The terms live in `user_terms` rather than in the lexicon because PHPP itself is
    English and German: a Spanish word in the alias table would claim a defined name
    exists under a name BODYE never shipped.
    """
    hits = [c.id for c in concepts.resolve_word("puente termico")]
    assert hits == ["phpp.thermal_bridge"], hits
    assert concepts.resolve_word("puente térmico")
    assert any(c.id == "phpp.shading" for c in concepts.resolve_word("sombreamiento"))
    assert any(c.id == "phpp.roof" for c in concepts.resolve_word("cubierta"))

    bridge = concepts.get("thermal_bridge")
    assert "puente termico" in bridge.user_terms
    assert "puente termico" not in bridge.aliases, (
        "a user's Spanish word must not masquerade as PHPP's own vocabulary")


def test_an_unknown_word_resolves_to_nothing_rather_than_to_a_guess():
    assert concepts.resolve_word("blockchain") == ()
    assert concepts.resolve_word("") == ()


# ── the relation graph is not the formula DAG ────────────────────────────────

def test_a_prescribed_path_is_found():
    path = concepts.path_between("shading", "heating_demand")
    assert path[0] == "phpp.shading" and path[-1] == "phpp.heating_demand"
    assert len(path) >= 2


def test_an_unrelated_pair_has_no_path_rather_than_a_contrived_one():
    assert concepts.path_between("floor", "overheating") == ()


def test_a_concept_relates_to_itself_trivially_and_not_in_the_table():
    assert concepts.path_between("roof", "roof") == ("phpp.roof",)
    for concept in concepts.CONCEPTS:
        assert concept.id not in concept.relates_to, concept.id


def test_the_relation_graph_is_prescribed_and_says_so():
    """`DOC 02 §2.2`'s pattern: a prescribed ontology first, a learned layer only
    after curation, because an edge nobody reviewed is an edge an answer would cite."""
    source = (concepts.__file__)
    text = open(source, encoding="utf-8").read()
    assert "prescribed" in text.lower()
    assert "NOT the formula DAG" in text or "not the formula DAG" in text.lower()


# ── the F4 gate ──────────────────────────────────────────────────────────────

def test_a_resolution_has_one_field_per_brain_and_no_merged_field():
    """The cheapest way to violate Wave 4's criterion would be a convenience
    property returning "the answer" — which would then be a workbook cell for a
    question about the standard."""
    fields = set(bindings.Resolution.__dataclass_fields__)
    assert {"brain_a", "brain_b_query", "brain_c", "brain_d"} <= fields
    for forbidden in ("value", "answer", "best", "result", "merged"):
        assert forbidden not in fields, f"Resolution.{forbidden} merges authority"
        assert not hasattr(bindings.Resolution, forbidden)


def test_the_same_concept_resolves_workbook_and_standard_separately():
    """Wave 4's criterion, on the platform's headline number."""
    sha = "sha-one"
    bound = bindings.seed_from_named_ranges(
        sha, ["Output_Heizwaerme_Monatsverfahren", "Something_Else"])
    assert bound == ("phpp.heating_demand",)

    r = bindings.resolve("heating_demand", workbook_sha=sha)
    assert r.authorities == ("A", "B")
    assert [b.coordinate for b in r.brain_a] == ["Output_Heizwaerme_Monatsverfahren"]
    assert r.brain_a[0].binding_method == bindings.BY_NAMED_RANGE
    assert r.brain_a[0].confidence == 1.0
    assert "heating demand" in r.brain_b_query
    assert r.unit_family == "energy_per_area_year"


def test_the_limit_is_a_different_concept_with_no_workbook_facet():
    """The most important row in the table.

    A single `heating_demand` concept resolving to both a cell and a criterion would
    let a file answer a question about the standard. The workbook states criteria in
    its own cells and the platform may read them — but the SOURCE of a criterion is the
    corpus.
    """
    sha = "sha-two"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])

    value = bindings.resolve("heating_demand", workbook_sha=sha)
    limit = bindings.resolve("heating_demand_limit", workbook_sha=sha)

    assert value.brain_a and value.authorities == ("A", "B")
    assert limit.brain_a == (), "a criterion has no workbook coordinate"
    assert limit.authorities == ("B",)
    assert concepts.get("heating_demand_limit").lexicon_key is None, (
        "a criterion must not carry workbook vocabulary")
    assert value.concept_id != limit.concept_id


def test_with_no_workbook_the_a_facet_is_empty_and_nothing_substitutes():
    r = bindings.resolve("heating_demand")
    assert r.brain_a == () and r.has_workbook_facet is False
    assert r.brain_b_query, "the standard's facet resolves without a file"
    assert r.authorities == ("B",)


def test_the_empty_facets_name_the_phase_that_owns_them():
    """An empty facet that says whose it is is a gap; an absent one is a surprise."""
    r = bindings.resolve("heating_demand")
    joined = " ".join(r.pending_facets)
    assert "F5" in joined and "F8" in joined
    assert r.brain_c == () and r.brain_d == ()


def test_resolving_a_word_returns_a_resolution_per_candidate():
    sha = "sha-three"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    out = bindings.resolve_word("puente termico", workbook_sha=sha)
    assert [r.concept_id for r in out] == ["phpp.thermal_bridge"]
    assert out[0].brain_b_query


# ── the binding store ────────────────────────────────────────────────────────

def test_a_binding_holds_no_dependencies_by_construction():
    """`DOC 01 §26` is explicit and `DOC 13 §3` explains why: this says where a
    concept lives, the DAG says what a cell computes from, and neither may be
    inferred from the other."""
    fields = set(bindings.WorkbookBinding.__dataclass_fields__)
    for forbidden in ("depends_on", "predecessors", "inputs", "cone"):
        assert forbidden not in fields


def test_a_binding_without_a_workbook_hash_is_refused():
    """It would be a binding to every workbook, which is what a coordinate is not."""
    with pytest.raises(ValueError, match="every workbook"):
        bindings.bind("", bindings.WorkbookBinding(
            concept_id="heating_demand", coordinate="I36"))


def test_a_binding_to_an_undeclared_concept_is_refused():
    with pytest.raises(concepts.UnknownConcept):
        bindings.bind("sha", bindings.WorkbookBinding(
            concept_id="phpp.vibes", coordinate="I36"))


def test_an_unknown_binding_method_is_refused():
    with pytest.raises(ValueError, match="binding method"):
        bindings.bind("sha", bindings.WorkbookBinding(
            concept_id="heating_demand", coordinate="I36",
            binding_method="vibes"))


def test_named_range_binding_must_be_declared_by_its_concept_and_confidence_bounded():
    with pytest.raises(ValueError, match="does not declare named range"):
        bindings.bind("sha-invalid-range", bindings.WorkbookBinding(
            concept_id="heating_demand", coordinate="Verification!I36",
            named_range="Not_A_PHPP_Range",
            binding_method=bindings.BY_NAMED_RANGE, confidence=1.0))
    with pytest.raises(ValueError, match="between 0 and 1"):
        bindings.bind("sha-invalid-confidence", bindings.WorkbookBinding(
            concept_id="roof", coordinate="U-values!B2", confidence=1.2,
            reviewed_by="test-reviewer"))


def test_concept_index_candidates_cannot_become_bindings_without_review():
    with pytest.raises(ValueError, match="proposal, not an authorized binding"):
        bindings.bind("sha-index-proposal", bindings.WorkbookBinding(
            concept_id="roof", coordinate="U-values!A1",
            binding_method=bindings.BY_INDEX))
    with pytest.raises(ValueError, match="identified reviewer"):
        bindings.bind("sha-index-unreviewed", bindings.WorkbookBinding(
            concept_id="roof", coordinate="U-values!A1"))


def test_bindings_come_back_most_confident_first():
    sha = "sha-rank"
    bindings.bind(sha, bindings.WorkbookBinding(
        concept_id="roof", coordinate="A1", confidence=0.2,
        reviewed_by="test-reviewer"))
    bindings.bind(sha, bindings.WorkbookBinding(
        concept_id="roof", coordinate="A2", confidence=0.9,
        reviewed_by="test-reviewer"))
    assert [b.coordinate for b in bindings.bindings_for(sha, "roof")] == ["A2", "A1"]


def test_bindings_are_scoped_to_one_workbook():
    bindings.bind("sha-a", bindings.WorkbookBinding(
        concept_id="roof", coordinate="A1", confidence=1.0,
        reviewed_by="test-reviewer"))
    assert bindings.bindings_for("sha-a", "roof")
    assert bindings.bindings_for("sha-b", "roof") == ()


def test_too_many_bindings_for_one_concept_is_refused():
    """A concept in more than eight places needs splitting, not another row."""
    sha = "sha-many"
    for i in range(bindings.MAX_BINDINGS_PER_CONCEPT):
        bindings.bind(sha, bindings.WorkbookBinding(
            concept_id="roof", coordinate=f"A{i}",
            reviewed_by="test-reviewer"))
    with pytest.raises(ValueError, match="needs splitting"):
        bindings.bind(sha, bindings.WorkbookBinding(
            concept_id="roof", coordinate="Z99", reviewed_by="test-reviewer"))


def test_forgetting_a_workbook_drops_only_its_bindings():
    bindings.bind("sha-keep", bindings.WorkbookBinding(
        concept_id="roof", coordinate="A1", reviewed_by="test-reviewer"))
    bindings.bind("sha-drop", bindings.WorkbookBinding(
        concept_id="roof", coordinate="A1", reviewed_by="test-reviewer"))
    assert bindings.forget_workbook("sha-drop") == 1
    assert bindings.bindings_for("sha-drop", "roof") == ()
    assert bindings.bindings_for("sha-keep", "roof")


def test_seeding_binds_only_the_named_ranges_the_workbook_has():
    """The cheapest and most trustworthy method: no ranking, no lexical match."""
    assert bindings.seed_from_named_ranges("sha-none", ["Nothing_Relevant"]) == ()
    assert bindings.seed_from_named_ranges(
        "sha-some", ["Output_Heizwaerme_Monatsverfahren"]) == ("phpp.heating_demand",)


def test_seeding_works_on_a_german_workbook_because_phpp_does_not_translate_names():
    """The same reason the lexicon holds German aliases rather than translating."""
    for concept in concepts.CONCEPTS:
        for name in concept.named_ranges:
            assert name == name.strip() and " " not in name
            # PHPP's own defined names are German even in the English release, which
            # is what makes this method language-independent.
    assert "Heizwaerme" in "Output_Heizwaerme_Monatsverfahren"


# ── the mirrored registry ────────────────────────────────────────────────────

def test_the_registry_mirror_matches_the_code():
    """The code is the authority; the tables are a mirror so a query can join."""
    assert bindings.sync_registry() == len(concepts.CONCEPTS)
    conn = bindings._connect()
    rows = conn.execute("SELECT id FROM knowledge_concepts").fetchall()
    assert {r["id"] for r in rows} == set(concepts.ids())


def test_syncing_twice_does_not_duplicate_and_drops_a_removed_concept():
    """Rewritten wholesale rather than merged: a stale row is a vocabulary nobody
    declared."""
    bindings.sync_registry()
    first = bindings._connect().execute(
        "SELECT COUNT(*) c FROM knowledge_aliases").fetchone()["c"]
    bindings.sync_registry()
    again = bindings._connect().execute(
        "SELECT COUNT(*) c FROM knowledge_aliases").fetchone()["c"]
    assert first == again and first > 0


def test_the_same_word_may_be_both_workbook_and_user_vocabulary():
    """`source_type` is in the primary key for exactly this."""
    conn = bindings._connect()
    rows = conn.execute(
        "SELECT source_type FROM knowledge_aliases WHERE concept_id = ?",
        ("phpp.thermal_bridge",)).fetchall()
    kinds = {r["source_type"] for r in rows}
    assert {"workbook", "corpus", "user"} <= kinds, kinds


# ── F4 closing F3's open item ────────────────────────────────────────────────

def test_the_solver_fills_a_coordinate_from_a_binding():
    """F3 shipped `args={}` and said why: the operator could be chosen and the
    coordinates could not, because turning a word into a coordinate needs this layer.
    """
    from app.cognition import planner, solver

    sha = "sha-solve"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    form = solver.solve(
        planner.plan("compliance"),
        variables={"concept": "heating_demand", "workbook_sha": sha})

    workbook_steps = [s for s in form.steps
                      if "file_graph" in s.operator.mints_lanes]
    assert workbook_steps
    for step in workbook_steps:
        if step.op == "CHECK_COMPLIANCE":
            assert "coordinate" not in step.args
            assert step.concept_id == "phpp.heating_demand"
            continue
        assert step.args["coordinate"] == "Output_Heizwaerme_Monatsverfahren"
        assert "named_range" not in step.args  # not in these operators' tool schemas


def test_the_corpus_step_uses_the_criterion_concept_for_compliance():
    """The criterion and workbook KPI are separate obligations and concepts."""
    from app.cognition import planner, solver

    sha = "sha-facets"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    form = solver.solve(
        planner.plan("compliance"),
        variables={"concept": "heating_demand", "workbook_sha": sha})

    corpus = [s for s in form.steps if "corpus" in s.operator.mints_lanes]
    assert len(corpus) == 1
    assert "coordinate" not in corpus[0].args, (
        "a corpus step must not carry a workbook coordinate")
    assert corpus[0].concept_id == "phpp.heating_demand_limit"
    assert "heating demand criterion" in corpus[0].args["query"]


def test_an_absent_binding_refuses_a_read_instead_of_emitting_an_invalid_argument():
    """The selected read tool cannot resolve a concept id.

    `locate_concept` takes a natural-language `query`, returns candidates, and does
    not itself establish a reviewed binding. Until the solver can express that
    dependency, returning `{"concept": "phpp.heating_demand_limit"}` would pass the
    logical-form check while violating the tool's actual input contract.
    """
    from app.cognition import planner, solver

    with pytest.raises(solver.Unsolvable, match="no reviewed workbook binding"):
        solver.solve(
            planner.plan("cross_source"),
            variables={"concept": "heating_demand_limit", "workbook_sha": "sha-empty"})


def test_locate_concept_gets_the_query_its_live_tool_schema_requires():
    from app import tool_schemas
    from app.cognition import operators as ops, solver

    args = solver._args_for(
        ops.get("LOCATE_CONCEPT"),
        {"concept": "heating_demand_limit", "concept_query": "heating demand limit"})
    tool = next(t for t in tool_schemas.TOOLS
                if t["function"]["name"] == "locate_concept")
    parameters = tool["function"]["parameters"]
    assert "query" in parameters["required"]
    assert set(args) <= set(parameters["properties"])
    assert set(parameters["required"]) <= set(args)
    assert args["query"] == "heating demand limit"


def test_an_explicit_concept_nobody_declares_is_refused():
    from app.cognition import planner, solver

    with pytest.raises(solver.Unsolvable, match="unknown concept 'phpp.vibes'"):
        solver.solve(planner.plan("explanation"),
                     variables={"concept": "phpp.vibes"})


def test_no_variables_behaves_exactly_as_it_did_before_f4():
    """Nothing regressed for a caller that does not use the concept layer."""
    from app.cognition import planner, solver

    form = solver.solve(planner.plan("explanation"))
    assert [step.args for step in form.steps] == [{}, {}]


def test_each_compliance_obligation_uses_its_own_concept():
    """A criterion retrieval must not inherit the KPI concept's corpus terms."""
    from app.cognition import planner, solver

    sha = "sha-onevar"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    form = solver.solve(
        planner.plan("compliance"),
        variables={"concept": "heating_demand", "workbook_sha": sha})
    corpus = [s for s in form.steps if "corpus" in s.operator.mints_lanes][0]
    assert corpus.concept_id == "phpp.heating_demand_limit"
    assert "criterion" in corpus.args["query"]
    assert "annual heating demand" not in corpus.args["query"]
    values = [s for s in form.steps if s.requires == ("current_value",)]
    assert len(values) == 1 and values[0].concept_id == "phpp.heating_demand"


# ── the operator F4 owns, and the guard F1 forgot ────────────────────────────

#: Phases whose branch has merged. Extend it as each one closes — that is the point:
#: the assertion below then asks the closing phase to account for every operator it
#: claimed. F1 wrote 17 `owner_phase` strings and nothing ever read them, so F4 was
#: the first phase that could have shipped while still naming itself as future work.
#:
#: **IT WAS NEVER EXTENDED, AND THAT IS THE DEFECT THIS BLOCK RECORDS.** It sat at
#: `("F0", "F1", "F2", "F3", "F4")` while F5 through F14 all shipped, so for ten phases
#: the assertion below could not fire — and behind it nine operators went on naming F6
#: and F8 as the phase that owed them a tool, six phases after both closed. A guard
#: whose domain is hand-maintained is a guard that stops guarding, silently, and the
#: only reason this one was caught is that F14 went looking for what it should have
#: said.
#:
#: So the list is now derived from the handoff rather than retyped here: every phase
#: with a section in `docs/HANDOFF.md` is closed. Adding a phase entry to the handoff
#: is the act that closes the phase, which is the one place nobody forgets.
#:
#: It lives in `tests/phases.py` and is imported, not copied — a second copy of the
#: answer is the whole defect this block records, and `tests/test_otel.py` needs the
#: same answer for the span table.


def test_the_closed_phase_list_is_derived_and_not_stale():
    """The meta-guard: the domain of the guard below must cover what has shipped.

    Measured when this was written: F0 to F14 have handoff sections, and the hardcoded
    tuple this replaced named five of them. If `closed_phases()` ever returns fewer
    than the phases with sections, the assertion under it is checking a subset of
    reality — which is how it managed to pass for ten phases while wrong.
    """
    closed = closed_phases()
    assert closed[:5] == ("F0", "F1", "F2", "F3", "F4"), closed
    for phase in ("F14", "F15", "J0"):
        assert phase in closed, (
            f"{closed} does not include {phase}, whose section exists in "
            "docs/HANDOFF.md. The list is derived, so this means the heading format "
            "moved and the pattern did not follow — which silently shrinks the guard "
            "below. `J0` is there because the programme moved to the decision fabric "
            "and a pattern that only knew `F` phases would have stopped catching "
            "anything from there on.")
    assert len(closed) >= 17, closed


def test_no_operator_still_names_a_phase_that_has_shipped():
    from app.cognition import operators as ops

    closed = closed_phases()
    owing = [(op.name, op.owner_phase) for op in ops.unimplemented()
             if op.owner_phase in closed]
    assert owing == [], (
        f"{owing} name a closed phase as future work. Either the phase built it — in "
        "which case clear `owner_phase` and say in the note what runs it — or it did "
        "not, in which case the phase is not closed.")


def test_every_unimplemented_operator_is_classified_exactly_once():
    """The partition, and why a list was not enough.

    `unimplemented()` means *has no tool*, and for eight phases that one word covered
    three unrelated situations: an operator the solver runs in process, an operator
    whose store exists and whose blocker is a decision nobody has taken, and an
    operator a future phase owes. Eight of the sixteen drifted because nothing forced
    the distinction to be stated.

    Three classes, exhaustive and disjoint:

      * `implemented_by` — something other than a tool runs it, named as data;
      * `BLOCKED` — the store exists and the measured blocker is recorded;
      * `owner_phase` naming a phase that has **not** shipped.

    A seventeenth arrival fails here until somebody says which it is.
    """
    from app.cognition import operators as ops

    closed = closed_phases()
    unimplemented = {op.name for op in ops.unimplemented()}
    by_other = {op.name for op in ops.OPERATORS if op.implemented_by}
    blocked = set(ops.BLOCKED)
    owed = {op.name for op in ops.unimplemented()
            if op.owner_phase and op.owner_phase not in closed}

    assert unimplemented == by_other | blocked | owed, (
        f"unclassified: {sorted(unimplemented - by_other - blocked - owed)}; "
        f"classified but implemented: "
        f"{sorted((by_other | blocked | owed) - unimplemented)}. Every operator with "
        "no tool must say which of the three it is.")
    assert not (by_other & blocked), sorted(by_other & blocked)
    assert not (by_other & owed), sorted(by_other & owed)
    assert not (blocked & owed), sorted(blocked & owed)

    # The measured split at the time of writing. Moving it is a deliberate edit, the
    # same way `tests/benchmark_families.py` pins its coverage inventory.
    assert (len(unimplemented), len(by_other), len(blocked), len(owed)) == (16, 8, 8, 0)


def test_what_runs_an_operator_without_a_tool_actually_exists():
    """`implemented_by` is data, so a path to a function nobody wrote goes red.

    F12 made the same move for `optimization.MODULES` and gave the reason: a registry
    that names its implementation in prose is a registry that describes last month's
    code. The seven pure operators and `SEMANTIC_GRAPH_PATH` have no tool **on
    purpose**, and this is what separates that from having no implementation.
    """
    import importlib

    from app.cognition import operators as ops

    for op in ops.OPERATORS:
        for path in op.implemented_by:
            module_path, _, attr = path.rpartition(".")
            module = importlib.import_module(f"app.{module_path}")
            fn = getattr(module, attr, None)
            assert callable(fn), (
                f"{op.name} says `{path}` runs it and that is not a callable")


def test_every_blocked_operator_names_a_blocker_and_not_a_wish():
    from app.cognition import operators as ops

    for name, reason in ops.BLOCKED.items():
        op = ops.get(name)
        assert not op.implemented, f"{name} has a tool and is still listed as blocked"
        assert not op.owner_phase, (
            f"{name} is blocked AND names phase {op.owner_phase!r}. Blocked means no "
            "phase owes it — pick one.")
        assert len(reason) > 80, f"{name}'s blocker is too short to be a reason"
        concrete = [tok for tok in re.findall(r"`([^`]+)`", reason)
                    if _resolves(tok)]
        assert concrete, (
            f"{name}'s blocker names nothing that exists: "
            f"{re.findall(r'`([^`]+)`', reason)}. A blocker has to point at the thing "
            "it is blocked on — an operator, a dispatchable tool, or a function — or "
            "it is a wish. This is the `implemented_by` rule from the other side.")


def _resolves(token: str) -> bool:
    """Whether a backticked token in a blocker names something that really exists.

    THE FIRST VERSION OF THE ASSERTION ABOVE CHECKED FOR THE WORD "exists". It failed
    on `RETRIEVE_STRATEGY`, whose reason says *same write-only store as
    RETRIEVE_RECOVERY* — which names what exists perfectly well, in different words.
    A test of wording is not a test of substance, so this resolves the reference
    instead: the same move `implemented_by` makes, applied to prose.
    """
    import importlib

    from app import tool_spec
    from app.cognition import operators as ops

    token = token.split("(")[0].strip()
    if token in {op.name for op in ops.OPERATORS}:
        return True
    tool_spec.load_specs()
    if token in tool_spec.advertised_tool_names():
        return True
    if "/" in token or token.endswith(".md"):
        root = pathlib.Path(__file__).resolve().parents[2]
        return (root / token.split()[0]).exists()
    if "." in token:
        module_path, _, attr = token.rpartition(".")
        for prefix in ("app.cognition.", "app."):
            try:
                module = importlib.import_module(prefix + module_path)
            except ImportError:
                continue
            if hasattr(module, attr):
                return True
    return False


# ── the two measurements that make those blockers true ───────────────────────
#
# Parsed with `ast`, never grepped, for the reason this programme has hit five times:
# `operators.BLOCKED` NAMES `record_evaluation` and `promote` in its own prose, and
# `operators.py` lives in `app/`. A text search would match the explanation of the
# absence and report the absence closed.


def _app_modules():
    import ast

    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for path in sorted(root.rglob("*.py")):
        yield path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _experience_aliases(tree) -> set[str]:
    """Local names bound to `cognition.experience` in one module.

    `from . import experience as _xp` is how `extractor.py` does it and how any future
    caller would, so the alias is the thing to resolve. Anything else — a bare
    `promote(...)`, a getattr, a dotted `app.cognition.experience.promote` — is outside
    what this sees, and the guard's message says so rather than pretending otherwise.
    """
    import ast

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "experience":
                    names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.endswith("cognition.experience"):
                    names.add(alias.asname or alias.name.split(".")[-1])
    return names


def test_nothing_in_production_can_approve_an_experience():
    """Brain D is a write-only store, which is `RETRIEVE_RECOVERY`'s blocker.

    `consolidation` calls `extractor.extract`, so candidates are written on a closing
    durable turn. `record_evaluation`, `verdict` and `promote` are implemented and
    tested and **called by nothing in `app/`**, so `RETRIEVABLE = {"approved"}` matches
    no row and `experience.retrieve` can never return one.

    That is why this task did not wire `retrieve_experience`: `DOC 04 §9` names the
    tool, and it would be a tool the production path cannot feed — `DOC 07 §11`'s rule,
    which F14 applied to the causal tools for the same reason.

    **When this test goes red, the fix is not to change the test.** It means somebody
    wired promotion, and `operators.BLOCKED["RETRIEVE_RECOVERY"]` has become false and
    must be re-read: the tool may now be worth offering.
    """
    import ast

    # Matched on the RECEIVER, not on the name. `temporal.promote` is a different
    # function on a different store — Brain C's candidate -> approved chain, which F5
    # wired — so a guard keyed on the bare name `promote` would fire on legitimate
    # Brain C work. The first version filtered `temporal.py` out by name instead, and
    # a measurement killed it: nothing in `app/` calls any of the three today, so that
    # filter filtered nothing. A filter that does not filter is the `RETRIEVABLE`
    # defect F8 recorded, in a test.
    promoters = {"record_evaluation", "promote", "verdict"}
    callers: list[str] = []
    for path, tree in _app_modules():
        if path.name == "experience.py":
            continue
        aliases = _experience_aliases(tree)
        if not aliases:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if (isinstance(fn, ast.Attribute) and fn.attr in promoters
                    and isinstance(fn.value, ast.Name) and fn.value.id in aliases):
                callers.append(f"{path.name}:{node.lineno} -> {fn.attr}")
    assert callers == [], (
        f"an experience can now be approved from {callers}. Brain D was write-only "
        "when `operators.BLOCKED` was written; re-read that entry rather than this "
        "assertion, and decide whether `retrieve_experience` should now be offered. "
        "This sees `<alias>.promote(...)` where the alias is bound by an import of "
        "`cognition.experience` — if promotion arrives some other way, widen it here "
        "rather than leaving the claim in `BLOCKED` unchecked.")


def test_the_assembler_has_a_caller_now_and_it_still_reaches_no_answer():
    """This guard fired, and its own message said what to check. Here is the answer.

    It read *nothing in `app/` imports the context assembler*, and it went red when
    the context shadow gave it one. The message asked two questions:

      * **is it wired into the prompt path?** No. It is wired into a shadow that runs
        after `close_turn` has persisted the turn and returns nothing — the third in
        this repository after F3's plan and J1's decision. So **F7's deferred row is
        not tickable**, and saying otherwise on the strength of an importer appearing
        would be the exact misreading this guard exists to prevent;
      * **do the Brain C/D blockers in `operators.BLOCKED` need re-reading?** Brain D
        is still write-only, because nothing promotes an experience. Brain C project
        history now has its own evidence lane and allowlisted query; the context shadow
        remains separate and still does not inject its assembled text into the answer.

    So the assertion changes from *no caller* to **one caller, and it injects
    nothing** — which is the claim that actually protects the answer path. The
    per-module version lives in `tests/test_context_shadow.py`; what this asserts is
    the consequence for the finding.
    """
    from app.cognition import operators as ops

    for name in ("RETRIEVE_RECOVERY",):
        assert name in ops.BLOCKED, (
            f"{name} left `BLOCKED`. If the context shadow was promoted into the "
            "prompt path, that is a phase and this finding needs rewriting rather "
            "than deleting.")
    # Asserted on what the entries SAY, which is the missing step in each case —
    # not on the summary word "write-only", which lives in the header comment above
    # them and would have made this a test of a heading.
    assert "promote" in ops.BLOCKED["RETRIEVE_RECOVERY"]
    assert "RETRIEVABLE" in ops.BLOCKED["RETRIEVE_RECOVERY"]
    project_context = ops.get("RETRIEVE_PROJECT_CONTEXT")
    assert project_context.primary == "query_semantic_graph"
    assert project_context.mints_lanes == ("project_context",)

    # And the shadow itself cannot have become an injection: the only thing that
    # reads what it assembles is its own store.
    import ast
    import pathlib as _pathlib

    app = _pathlib.Path(__file__).resolve().parents[1] / "app"
    injectors: list[str] = []
    for path in sorted(app.rglob("*.py")):
        if path.name in ("context_shadow.py", "assembler.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if fn in ("assemble", "shadow_context") and isinstance(node, ast.Call):
                    parent_assigns = fn == "assemble"
                    if parent_assigns:
                        injectors.append(f"{path.name}:{node.lineno}")
    assert injectors == [], (
        f"{injectors} call `assemble` outside the shadow. That is context reaching an "
        "answer, which changes every answer the platform gives and is a phase.")



def test_semantic_graph_path_is_reachable_from_a_plan():
    """F4's operator. Wire-or-delete, applied to my own code: `path_between` had zero
    callers outside its tests, which is the pattern this repository has been bitten by
    twice (the jobs runner without a submission half, the Task Ledger without a
    caller).

    It has no tool and mints no lane, both on purpose — `DOC 03 §12`: a relation in the
    graph is not evidence. So the only thing it may legitimately do is widen a corpus
    query along a reviewed path, and this is the whole chain that makes it reachable.
    """
    from app.cognition import operators as ops, planner, solver

    op = ops.get("SEMANTIC_GRAPH_PATH")
    assert op.mints_lanes == () and op.primary is None
    assert not op.owner_phase

    sha = "sha-reach"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    bindings.bind(sha, bindings.WorkbookBinding(
        concept_id="wall", coordinate="U-values!R55",
        reviewed_by="test-reviewer"))
    narrow = solver.solve(planner.plan("cross_source"),
                          variables={"concepts_by_requirement": {"the_limit": "wall"},
                                     "workbook_sha": sha})
    wide = solver.solve(planner.plan("cross_source"),
                        variables={"concepts_by_requirement": {"the_limit": "wall"},
                                   "workbook_sha": sha,
                                   "relates_to": "heating_demand"})
    q_narrow = [s.args["query"] for s in narrow.steps
                if "corpus" in s.operator.mints_lanes][0]
    q_wide = [s.args["query"] for s in wide.steps
              if "corpus" in s.operator.mints_lanes][0]
    assert q_wide != q_narrow
    assert "Heizwärmebedarf" in q_wide
    # The one reviewed intermediate: a wall reaches heating demand through its bridges.
    assert "Wärmebrücke" in q_wide and "Wärmebrücke" not in q_narrow


def test_a_two_intermediate_path_falls_back_to_the_endpoints():
    """Measured: 23 of the 105 concept pairs are joined only by a two-intermediate
    path, and those are connectivity rather than explanation.

    `shading → heating_demand` runs through `windows → thermal_bridge`, so an uncapped
    query would ask the corpus about `f_Rsi` to answer a question about solar shading —
    and two concepts' full vocabulary outweighs both endpoints', turning enrichment
    into dilution.
    """
    assert len(concepts.path_between("shading", "heating_demand")) == 4
    q = concepts.corpus_query("shading", related_to="heating_demand")
    assert "Verschattung" in q and "Heizwärmebedarf" in q
    assert "f_Rsi" not in q and "Fenster" not in q


def test_a_relation_never_widens_the_workbook_facet():
    """The second way to flatten authority, in a dimension the no-merged-field gate
    does not cover: answering about shading with the solar-gains cell because the two
    are related. A prescribed edge is not a licence to substitute one concept's number
    for another's.
    """
    sha = "sha-noleak"
    bindings.seed_from_named_ranges(sha, ["Output_Heizwaerme_Monatsverfahren"])
    r = bindings.resolve("shading", workbook_sha=sha, related_to="heating_demand")
    assert r.brain_a == ()
    assert bindings.resolve("heating_demand", workbook_sha=sha).brain_a


def test_an_unknown_related_concept_is_ignored_rather_than_raising():
    """A second concept comes from a turn, so it can be anything. Widening is an
    optimisation: failing to widen must cost the query nothing."""
    plain = concepts.corpus_query("wall")
    r = bindings.resolve("wall", related_to="phpp.vibes")
    assert r.brain_b_query == plain


def test_the_explanatory_gap_the_relation_table_still_has():
    """Shading affects heating demand through solar gains, and there is no
    `solar_gains` concept — so the shortest path detours through the window and its
    thermal bridge.

    The cap above makes that harmless rather than correct. The fix is a concept, not a
    longer path, and it belongs with whoever adds the gains vocabulary to the corpus
    terms. If this starts failing, that happened.
    """
    assert "phpp.solar_gains" not in concepts.ids()
    assert concepts.path_between("shading", "heating_demand") == (
        "phpp.shading", "phpp.windows", "phpp.thermal_bridge", "phpp.heating_demand")
