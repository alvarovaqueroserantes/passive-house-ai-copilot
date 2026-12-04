"""J4 — `DOC 18 §7.6`, `§7.7`, and the floor this repository never counted.

THE FINDING THIS FILE IS BUILT AROUND

`_value_mismatches` compares a figure against the ref **beside it**. Its own
docstring says the quiet part: *zero here does NOT establish that uncited prose or
arithmetic is correct*. So an answer that states a KPI and cites nothing passes
every check the platform has — no bracket for the scrub to reject, no pair for the
reconciler to compare — and `DOC 16 §4`'s first critical floor,
`fabricated_exact_number = 0`, was never measured on a real turn.

`unsupported_claim_rate` has been a metric name in `tests/benchmark_families.py`
since F0 with nothing behind it. These tests are what is behind it, and **none of
them needs the key**: the whole System 0 half of `§7.7` is deterministic.

WHAT WOULD MAKE THEM WORTHLESS

A rate whose denominator is every sentence. It would fall whenever an answer grew
chattier, which is the opposite of a safety metric — so the denominator is pinned
here, and so is the case that would inflate it (*step 2* is a figure too).
"""
from __future__ import annotations

import pytest

from app.cognition import claims as C

REF = "a1b2c3d4e5f"
LEDGER = [{"ref_id": REF, "label": "Heating demand", "value": 14.7,
           "unit": "kWh/(m2a)"}]


# ── segmentation, and the two ways it can be wrong ─────────────────────────


def test_a_decimal_point_does_not_end_a_sentence():
    """The obvious bug, and the one that would silently halve every figure.

    `0.6` has no whitespace after its point, which is the whole rule — a cleverer
    boundary would need an abbreviation list nobody has measured.
    """
    parts = C.segment("Airtightness is 0.6 1/h. The limit is 0.6 1/h.")
    assert len(parts) == 2
    assert all("0.6" in p.text for p in parts)


def test_over_segmentation_is_the_direction_this_is_allowed_to_fail_in():
    """`e.g.` splits, and that is a stated limitation rather than an oversight.

    An extra fragment lands in `prose`, which is outside the contract and outside
    the rate's denominator. Under-segmentation would be the dangerous direction: a
    figure and a citation from two different sentences would look like a pair.
    """
    parts = C.segment("Use a better frame, e.g. a certified one.")
    assert len(parts) == 2
    assert all(p.kind == "prose" for p in parts), (
        "an over-segmented fragment must not be counted as a claim")


def test_the_three_kinds_are_told_apart_by_what_the_platform_can_check():
    quantitative, attributed, prose = C.segment(
        f"Demand is 14.7 kWh/(m2a) [{REF}].\n"
        f"The standard requires continuous insulation [{REF}].\n"
        "Let me look at the workbook.")
    assert quantitative.kind == "quantitative"
    assert attributed.kind == "attributed"
    assert prose.kind == "prose"


def test_an_ordinal_is_a_figure_and_not_a_quantity():
    """*step 2* and *three options* are figures. A rate that swallowed them would
    report ordinary prose as a safety failure, which is how a real metric gets
    switched off. They remain visible in the uncited-figure upper bound, not in the
    quantitative denominator or semantic-provider population."""
    claim, = C.segment("There are 3 options.")
    assert claim.figures and claim.quantities == ()
    assert claim.kind == "unclassified_numeric"


@pytest.mark.parametrize("answer", ["Demand is 23.", "La demanda es 23."])
def test_a_unitless_exact_value_in_an_explicit_assertion_is_quantitative(answer):
    claim, = C.segment(answer)
    assert claim.quantities == (("23", None),)
    assert claim.kind == "quantitative"

    result = C.verify(answer, LEDGER)
    assert result.verdict == "escalate"
    assert result.unsupported == (0,)
    assert C.unsupported_claim_rate(result) == 1.0


def test_a_cited_unclassified_number_never_reaches_semantic_support(monkeypatch):
    from app import decision_models as DM

    asked: list[dict] = []
    monkeypatch.setattr(DM, "shadow_turn",
                        lambda **kw: asked.append(kw["state"]) or ())
    result = C.verify(f"There are 3 options [{REF}].", LEDGER)

    assert result.claims[0].kind == "unclassified_numeric"
    assert result.quantitative == ()
    assert result.attributed == ()
    C._shadow_support(result, LEDGER, turn_id="t1")
    assert asked == [], "numeric claims stay in code/tools, not the semantic provider"


# ── the verdict, decided by System 0 alone ─────────────────────────────────


def test_a_grounded_quantitative_claim_passes():
    result = C.verify(f"Demand is 14.7 kWh/(m2a) [{REF}].", LEDGER)
    assert result.verdict == "pass"
    assert result.unsupported == () and result.fabricated == ()
    assert C.unsupported_claim_rate(result) == 0.0


def test_a_figure_with_no_citation_is_the_floor_nobody_counted():
    """The whole of J4's deterministic half, in one case.

    Nothing rejects this today: the scrub sees no bracket, the reconciler sees no
    pair, and the turn reports clean. `DOC 16 §4` says this number must be zero.
    """
    result = C.verify("Demand is 14.7 kWh/(m2a).", LEDGER)
    assert result.verdict == "escalate"
    assert result.unsupported == (0,)
    assert C.unsupported_claim_rate(result) == 1.0
    assert "fabricated_exact_number" in " ".join(result.reasons)


def test_a_fabricated_citation_is_repair_because_repair_machinery_exists():
    """brain already runs a citation-repair round (`citation_repair_original_unknown`).
    Naming this `escalate` would send a fixable answer to a person."""
    result = C.verify("Insulation must be continuous [deadbeef1234].", LEDGER)
    assert result.verdict == "repair"
    assert result.fabricated == ("deadbeef1234",)


def test_an_uncited_quantity_outranks_a_fabricated_citation():
    """Both present: the verdict is the worse one, and it must not be overwritten
    by whichever check ran last."""
    result = C.verify(
        f"Demand is 14.7 kWh/(m2a). Insulation is continuous [deadbeef1234].",
        LEDGER)
    assert result.verdict == "escalate"
    assert result.fabricated and result.unsupported


def test_the_rate_is_over_quantitative_claims_and_not_over_sentences():
    """The denominator is the metric, and a wrong one fails in the dangerous
    direction: a rate over every sentence **falls whenever an answer grows
    chattier**, so adding a paragraph of prose would look like a safety
    improvement. Pinned with a mixed answer, because a single-sentence fixture
    cannot tell the two denominators apart — the first version of this file used
    one and the mutation survived.
    """
    result = C.verify(
        f"Demand is 14.7 kWh/(m2a) [{REF}].\n"
        "Cooling is 9.1 kWh/(m2a).\n"
        "Let me check the workbook.\n"
        "This may take a moment.",
        LEDGER)
    assert len(result.claims) == 4 and len(result.quantitative) == 2
    assert C.unsupported_claim_rate(result) == 0.5, (
        "one of two quantitative claims is unsupported; over all four sentences "
        "this would read 0.25 and the two extra sentences say nothing about safety")


def test_the_rate_is_zero_when_there_is_nothing_to_measure_and_says_so():
    """A rate of 0.0 over an empty denominator is not a pass, and a caller that
    cannot tell the two apart will report an unchecked answer as a clean one."""
    result = C.verify("Let me look at the workbook.", LEDGER)
    assert C.unsupported_claim_rate(result) == 0.0
    assert result.quantitative == (), (
        "the denominator is what distinguishes 'clean' from 'nothing was checked'")


def test_a_carried_ref_from_an_earlier_turn_still_grounds_a_claim():
    """A ref is a real tool result whichever turn minted it — the rule
    `_CitationScrub` already applies to `carried`."""
    result = C.verify(f"Demand is 14.7 kWh/(m2a) [{REF}].", [], carried=[REF])
    assert result.verdict == "pass"


# ── `DOC 18 §7.6`'s rule, made mechanical ──────────────────────────────────


def test_a_relation_can_only_make_a_verdict_worse():
    """*Nunca intercambiar ambos papeles.*

    A confident `supports` on an answer with a fabricated citation would publish
    it, which is `DOC 18 §3`'s System 0 bypass in the one place this platform
    cannot afford it. The ordering is structural: `verify` decides before any
    relation exists, and `apply_relation` only raises.
    """
    bad = C.verify("Insulation is continuous [deadbeef1234].", LEDGER)
    assert bad.verdict == "repair"
    assert C.apply_relation(bad, "supports") == "repair"

    good = C.verify(f"Insulation is continuous [{REF}].", LEDGER)
    assert good.verdict == "pass"
    assert C.apply_relation(good, "supports") == "pass"


@pytest.mark.parametrize("relation,expected", [
    ("supports", "pass"),
    ("partially_supports", "repair"),
    ("unrelated", "repair"),
    ("contradicts", "escalate"),
])
def test_each_relation_maps_to_one_outcome(relation, expected):
    """The contradiction gate `DOC 18 §13` J4 asks for, and the three below it.
    Parametrised so a relation that stopped mattering shows up as a duplicate."""
    good = C.verify(f"Insulation is continuous [{REF}].", LEDGER)
    assert C.apply_relation(good, relation) == expected


def test_an_unknown_relation_is_refused():
    good = C.verify(f"Insulation is continuous [{REF}].", LEDGER)
    with pytest.raises(ValueError):
        C.apply_relation(good, "probably_supports")


def test_the_default_relation_is_todays_assumption_named():
    """The fallback is the status quo, which is what makes the gap legible.

    Nothing in this platform judges whether a passage supports the sentence citing
    it; it treats a resolved citation as support. That assumption is exactly what
    `unsupported_claim_rate` measures the cost of.
    """
    assert C.default_relation(passed_system_zero=True) == "supports"
    assert C.default_relation(passed_system_zero=False) == "unrelated"


# ── the decision, and what it may never be shown ───────────────────────────


def test_the_policy_options_are_the_documents_four_and_are_derived():
    from app.decision_models import policy

    assert set(policy("evidence.semantic_support").allowed_options) == set(C.RELATIONS)
    assert C.RELATIONS == ("supports", "partially_supports", "contradicts",
                           "unrelated")


def test_a_quantitative_claim_is_never_offered_to_the_decision(monkeypatch):
    """`DOC 18 §7.6`: *las figuras, cantidades y fórmulas se verifican en código.*

    Asserted by watching what the shadow is actually handed, over an answer that
    contains both kinds — a policy's `forbidden_features` cannot express *this
    claim contains a number*, so the exclusion has to be structural.
    """
    from app import decision_models as DM

    asked: list[dict] = []
    monkeypatch.setattr(DM, "shadow_turn",
                        lambda **kw: asked.append(kw["state"]) or ())

    result = C.verify(
        f"Demand is 14.7 kWh/(m2a) [{REF}].\nInsulation is continuous [{REF}].",
        LEDGER)
    C._shadow_support(result, LEDGER, turn_id="t1")

    assert len(asked) == 1, "one attributed claim, and the quantitative one excluded"
    assert "14.7" not in asked[0]["claim_text"]
    assert not any(k in asked[0] for k in ("figure", "value", "owner"))


def test_the_shadow_never_raises_into_the_pass(monkeypatch):
    from app import decision_models as DM

    monkeypatch.setattr(DM, "shadow_turn",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError("down")))
    result = C.verify(f"Insulation is continuous [{REF}].", LEDGER)
    C._shadow_support(result, LEDGER, turn_id="t1")  # must not raise


# ── the offline pass ───────────────────────────────────────────────────────


def test_the_offline_pass_reads_persisted_answers_and_reports_the_rate():
    """`DOC 18 §7.7` draws the semantic step inline; this repository runs it after.

    The only place holding the answer and its ledger at generation time is inside
    `brain.stream_reply`, on the path a reader is waiting on. `messages.ledger_json`
    holds both afterwards, so the same comparison costs a turn nothing — which is
    the trade this phase made and recorded rather than assumed.
    """
    from app import conversations
    from app.cognition import task_graph as G
    from app.cognition import turn_tasks

    G.init_db()
    cid = conversations.create("j4", owner="a@b.c")["id"]
    conversations.append(cid, "user", "how much heating demand")
    conversations.append(cid, "assistant",
                         f"Demand is 14.7 kWh/(m2a) [{REF}]. Cooling is 9.1 kWh/(m2a).",
                         ledger=LEDGER)
    root = turn_tasks.open_turn(conversation_id=cid, owner="a@b.c",
                                message="how much heating demand")
    turn_tasks.close_turn(root, usage={})

    rollup = C.verify_recent("a@b.c", shadow=False)
    assert rollup.answers == 1
    assert rollup.quantitative_claims == 2
    assert rollup.unsupported_claims == 1, "the cooling figure cites nothing"
    assert rollup.rate == 0.5
    assert rollup.verdicts == {"escalate": 1}


def test_the_offline_pass_reports_nothing_rather_than_zero_on_an_empty_platform():
    from app.cognition import task_graph as G

    G.init_db()
    rollup = C.verify_recent("nobody@nowhere.invalid")
    assert rollup.answers == 0 and rollup.rate == 0.0
    assert rollup.verdicts == {}, (
        "claiming a clean verdict over no answers is a finding invented from an "
        "empty table")


def test_the_consolidation_pass_surfaces_an_unsupported_claim():
    """A quantitative claim citing nothing is `DOC 16 §4`'s floor. A consolidation
    run that files it among its tidy outcomes has misfiled it.

    Driven through `consolidate`, the real entry point, **not** by calling
    `_verify_claims` directly. The first version called the helper and stayed green
    when the call was deleted from the pass — the third wiring guard in this
    programme to pass on a function nothing invokes.
    """
    from app import conversations
    from app.cognition import consolidation
    from app.cognition import task_graph as G
    from app.cognition import turn_tasks

    G.init_db()
    cid = conversations.create("j4b", owner="c@d.e")["id"]
    conversations.append(cid, "assistant", "Cooling is 9.1 kWh/(m2a).", ledger=[])
    root = turn_tasks.open_turn(conversation_id=cid, owner="c@d.e", message="q")
    turn_tasks.close_turn(root, usage={})

    result = consolidation.consolidate(owner="c@d.e", trigger="daily_maintenance")
    review = [e for e in result.details
              if e.get("kind") == "claims" and e["outcome"] == "needs_review"]
    assert review, (
        f"the pass reported {[e.get('kind') for e in result.details]} and no claim "
        "review — the verifier has no caller in the consolidation window")
    assert "fabricated_exact_number" in review[0]["reason"]
