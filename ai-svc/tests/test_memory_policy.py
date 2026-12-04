"""Memory types with owners, and the three refusals that make the router real.

`DOC 09 §0`: *Platform tendrá **tipos de memoria**, no "una memoria"* — with an explicit
owner per type. The document's own preamble says what that is for: *evitar instalar
cuatro memorias solapadas*. Four stores that each accept anything is how one project
fact ends up in three places with three answers.

Offline: no key, no workbook, no network, no Mem0.
"""
from __future__ import annotations

import pytest

from app.cognition import memory_policy as P


def _candidate(**kw) -> P.Candidate:
    base = dict(text="n50 target is 0.45 1/h", write_class="DECISION",
                owner="alvaro@example.com", salience=("user_confirmed",),
                provenance="conversation:c1", project_id="p1")
    base.update(kw)
    return P.Candidate(**base)


# ── the taxonomy and its owners ─────────────────────────────────────────────

def test_the_five_memory_types_are_the_documents():
    assert P.MEMORY_TYPES == ("working", "episodic", "semantic", "experience",
                              "procedural")


def test_every_type_has_an_owner_named():
    """`DOC 09 §0`'s *dueño explícito por tipo*, as a mapping rather than a hope."""
    assert set(P.OWNERS) == set(P.MEMORY_TYPES)
    for kind, module in P.OWNERS.items():
        assert module.startswith("app."), (kind, module)


def test_the_nine_write_classes_are_the_documents():
    assert P.WRITE_CLASSES == (
        "FACTUAL_PROJECT", "FACTUAL_EXTERNAL", "DECISION", "ASSUMPTION", "PREFERENCE",
        "OPEN_QUESTION", "EXPERIENCE", "SKILL_CANDIDATE", "TRANSIENT")


def test_every_class_maps_to_a_type_except_the_one_that_must_not():
    for name in P.WRITE_CLASSES:
        kind = P.memory_type(name)
        if name == "TRANSIENT":
            assert kind is None
        else:
            assert kind in P.MEMORY_TYPES, name


def test_an_unknown_write_class_is_refused():
    with pytest.raises(P.MemoryPolicyError, match="not a write class"):
        P.memory_type("VIBES")


# ── the three refusals ──────────────────────────────────────────────────────

def test_transient_never_reaches_long_term():
    """`DOC 09 §6`, by name rather than by a threshold."""
    kind, why = P.classify(_candidate(write_class="TRANSIENT"))
    assert kind is None
    assert "TRANSIENT" in why
    assert P.owner_module("TRANSIENT") is None
    with pytest.raises(P.MemoryPolicyError, match="never reaches long term"):
        P.store_for("TRANSIENT")


def test_no_salience_no_write():
    """`DOC 09 §7`: *no guardar cada frase.* A candidate that affects no decision,
    repeats nothing, was not confirmed, changes no condition, resolves nothing,
    recovers nothing and marks nothing is a sentence."""
    kind, why = P.classify(_candidate(salience=()))
    assert kind is None
    assert "salience" in why


def test_the_seven_salience_criteria_are_the_documents_and_a_typo_is_caught():
    assert len(P.SALIENCE) == 7
    with pytest.raises(P.MemoryPolicyError, match="not salience criteria"):
        P.classify(_candidate(salience=("seems_important",)))


def test_no_provenance_no_write():
    """`DOC 09 §13` puts ownership and approvals in the relational store: a memory
    nobody can attribute cannot be revoked when its project is deleted."""
    kind, why = P.classify(_candidate(provenance=""))
    assert kind is None
    assert "provenance" in why


def test_a_candidate_with_no_owner_is_refused_rather_than_stored_globally():
    with pytest.raises(P.MemoryPolicyError, match="cannot be scoped"):
        P.classify(_candidate(owner=""))


def test_an_empty_candidate_says_nothing():
    kind, _ = P.classify(_candidate(text="   ", value=None))
    assert kind is None


# ── a class with no store is a refusal, not a drop ──────────────────────────

def test_an_experience_candidate_routes_to_brain_d():
    """F7 wrote this test as a refusal that named F8, because discarding an experience
    quietly would have made that phase look smaller than it is. F8 built the store, so
    the refusal is retired and the route is asserted instead — which is how a handoff
    reads as kept rather than as forgotten.
    """
    kind, why = P.classify(_candidate(write_class="EXPERIENCE"))
    assert kind == "experience"
    assert "experience" in why
    assert P.store_for("EXPERIENCE").__name__ == "app.cognition.experience"
    assert P.store_for("SKILL_CANDIDATE").__name__ == "app.cognition.experience"
    assert P.UNOWNED_TYPES == frozenset(), (
        "every memory type has a store now; if this grows again, the refusal below "
        "has to name the phase that will remove it")


def test_a_type_with_no_store_would_still_refuse_rather_than_drop():
    """The mechanism outlives the case that needed it. `UNOWNED_TYPES` is empty today,
    and a type added tomorrow must fail loudly rather than classify cleanly and route
    nowhere."""
    original = P.UNOWNED_TYPES
    P.UNOWNED_TYPES = frozenset({"experience"})
    try:
        with pytest.raises(P.MemoryPolicyError, match="no store yet"):
            P.store_for("EXPERIENCE")
    finally:
        P.UNOWNED_TYPES = original


def test_the_classes_whose_owners_exist_resolve_to_a_real_module():
    for name in ("FACTUAL_PROJECT", "FACTUAL_EXTERNAL", "DECISION", "ASSUMPTION",
                 "PREFERENCE", "OPEN_QUESTION"):
        module = P.store_for(name)
        assert module.__name__.startswith("app.cognition."), name


def test_project_facts_and_decisions_go_to_brain_c():
    """Which is F5's store, and it is the same module for both because episodic and
    semantic memory are kinds rather than stores."""
    assert P.owner_module("FACTUAL_PROJECT") == "app.cognition.temporal"
    assert P.owner_module("DECISION") == "app.cognition.temporal"


# ── what global consolidation must never carry (`DOC 09 §15`) ──────────────

def test_client_pii_blocks_globalisation():
    for text in ("contact is jane.doe@example.com",
                 "call the client on +34 612 345 678"):
        blocked = P.global_blockers(_candidate(text=text))
        assert "client_pii" in blocked, text
        assert not P.may_globalise(_candidate(text=text))


def test_a_project_identifying_coordinate_blocks_globalisation():
    """`DOC 09 §15`: *workbook coordinates + values que identifiquen proyecto.*"""
    blocked = P.global_blockers(_candidate(text="Ventilation!X42 holds the target"))
    assert "project_identifying_coordinates" in blocked
    # A bare cell only counts when a value travels with it — a sentence mentioning
    # `K42` with no number is not a project fingerprint.
    assert "project_identifying_coordinates" not in P.global_blockers(
        _candidate(text="see K42", value=None))
    assert "project_identifying_coordinates" in P.global_blockers(
        _candidate(text="see K42", value=0.45))


def test_proprietary_text_and_commercial_facts_block_globalisation():
    assert "proprietary_document_text" in P.global_blockers(
        _candidate(metadata={"licence": "bodye-restricted"}))
    assert "confidential_commercial" in P.global_blockers(
        _candidate(write_class="FACTUAL_EXTERNAL",
                   metadata={"commercial_confidential": True}))


def test_an_abstraction_of_strategy_is_not_blocked():
    """`DOC 09 §15`'s last line: Brain D globalises *abstracciones de estrategia*, not
    private content. This is the shape that must pass."""
    assert P.may_globalise(_candidate(
        text="read the cell before paying for a recalculation",
        write_class="EXPERIENCE", salience=("reusable_failure_recovery",)))


def test_an_empty_blocker_list_is_not_a_promotion():
    """The filter sits in front of promotion and does not replace it: global promotion
    is never autonomous (`DOC 02 §10`)."""
    import inspect
    source = inspect.getsource(P.may_globalise)
    assert "Never promotes" in source
    assert "promote" not in source.replace("Never promotes", "")


# ── garbage collection (`DOC 09 §14`) ──────────────────────────────────────

def test_only_raw_transient_memory_may_simply_expire():
    """*No borrar knowledge history por TTL ciego.*"""
    assert P.gc_action("raw_transient") == "expire"
    assert P.gc_action("superseded_fact") == "keep_lineage"
    assert P.gc_action("obsolete_skill") == "retire_keep_provenance"
    assert P.gc_action("cached_embedding") == "rebuildable"
    assert P.gc_action("duplicate_summary") == "merge"
    assert sum(1 for v in P.GC_POLICY.values() if v == "expire") == 1


def test_an_unlisted_kind_has_no_policy_rather_than_a_default():
    """A default of `expire` is the blind TTL the document forbids, so there is no
    default at all."""
    with pytest.raises(P.MemoryPolicyError, match="no garbage-collection policy"):
        P.gc_action("whatever_arrives_next")


# ── what is deliberately absent ────────────────────────────────────────────

def test_mem0_lightmem_and_structmem_are_not_imported():
    """`DOC 09 §16`: benchmark first. `§12`: the choice must show `quality gain >
    operational complexity + memory cost` on the platform's own corpus. `§13`: they may be
    adapters, never the authority on ownership.

    Three libraries in the lock file for a lab that cannot run on the development
    machine would be the opposite of all three.
    """
    import pathlib
    lock = pathlib.Path(__file__).resolve().parents[1] / "requirements.lock.txt"
    text = lock.read_text(encoding="utf-8").lower()
    for name in ("mem0", "lightmem", "structmem"):
        assert name not in text, f"{name} entered the lock file before the bake-off"
