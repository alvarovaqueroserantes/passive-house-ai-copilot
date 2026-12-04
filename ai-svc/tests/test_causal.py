"""F14: the three claim classes, and the guards that keep the third from being free.

WHAT THIS PHASE COULD ACTUALLY TEST

`DOC 16 §2`'s family J has five cases — synthetic ground truth, intervention,
confounding, refutation, and the *dependency-is-not-causality* negatives. Four of the
five need a longitudinal multi-project cohort that does not exist, and `DOC 16 §13` is
the reason not to fake them: **never validate the causal engine just because it
produces plausible numbers.** A synthetic-truth case with an invented estimator would
be exactly that.

The fifth is testable today as a regression contract for the deterministic
`trace_impact` render. The lexical helper is not wired into a universal answer
publisher, so this does not claim to police free-form model prose. `trace_impact` walks
the formula DAG right now; its rendered dependency claim must not say one cell
*causes* another (`DOC 07 §12`). So the negatives come first, as the design corpus
itself says they should.

The rest of this module tests the registry as a **process**: a model cannot skip its
own refutation, cannot be reviewed by nobody, cannot publish with governance gaps, and
`not_robust` is shown rather than hidden. None of that measures an effect. It measures
that no effect can be published without the steps `DOC 07 §5`, `§9`, `§10` and `§13`
require — which is the part that has to exist before there is data, not after.
"""
from __future__ import annotations

import pytest

from app import evidence
from app.cognition import causal as C


def _model(**over) -> C.CausalModel:
    """A declared model that satisfies `DOC 07 §3`, so each test breaks one thing."""
    kw = dict(
        id="cm_test", treatment="insulation_thickness", outcome="measured_n50",
        confounders=("crew_experience", "weather_at_install"),
        graph_version="g1", data_version="cohort-2026-09", estimand="ATE",
        estimator="backdoor_linear", refuters=("placebo_treatment", "random_confounder"),
    )
    kw.update(over)
    return C.CausalModel(**kw)


def _publishable(**over) -> str:
    """Register, walk the pipeline to `refuted`, review, and return the id."""
    model = _model(governance=C.GOVERNANCE, reviewed_by="ph-certifier", **over)
    mid = C.register(model)
    C.advance(mid, to="identified")
    C.advance(mid, to="estimated")
    C.advance(mid, to="refuted", robustness="robust")
    return mid


# ── C1: the vocabulary distinction (`DOC 07 §0`, `§12`, `DOC 13 §8`) ──────


def test_the_three_claim_classes_are_the_three_the_design_corpus_names():
    assert C.CLAIM_CLASSES == (
        "dependency", "model_counterfactual", "world_causal_claim")


@pytest.mark.parametrize("claim_class", ["dependency", "model_counterfactual"])
@pytest.mark.parametrize("text,word", [
    ("the insulation thickness causes the n50 result", "causes"),
    ("worse airtightness is caused by the junction detail", "caused by"),
    ("the heating demand rose because of the window area", "because of"),
    ("a thinner wall leads to a higher heating load", "leads to"),
    ("the change results in a failing overheating frequency", "results in"),
    ("the shading factor produces the summer gain", "produces"),
    ("the ventilation rate drives the heat loss", "drives"),
    ("the glazing is responsible for the winter gain", "responsible for"),
    ("the demand is higher due to the thermal bridge", "due to"),
    ("this is the causal path from the wall to the demand", "causal"),
    ("the extra glazing makes the demand rise", "makes"),
])
def test_a_statement_about_the_model_may_not_be_worded_as_a_claim_about_the_world(
        text, word, claim_class):
    """`DOC 07 §12`: never use the PHPP formula DAG as causal proof.

    Both non-causal classes are refused, and that is the point of parametrising over
    them: a **model counterfactual** is the more dangerous of the two, because
    LibreOffice really did recalculate and the number really did move. `DOC 07 §7`
    says a user may see both readings *pero nunca con el mismo wording de exactitud*.
    """
    assert word in C.check_wording(text, claim_class=claim_class)
    with pytest.raises(C.CausalError) as exc:
        C.assert_wording(text, claim_class=claim_class)
    assert word in str(exc.value)


def test_a_world_causal_claim_may_say_the_thing_it_is():
    """The refusal is about the class, not about the words.

    A `world_causal_claim` carries identified assumptions and a refutation; refusing
    it the verb *causes* would leave the platform unable to state the one claim this
    phase exists to license.
    """
    text = "poor workmanship causes worse n50 results, under the declared DAG"
    assert C.check_wording(text, claim_class="world_causal_claim") == ()
    assert C.assert_wording(text, claim_class="world_causal_claim") == text


@pytest.mark.parametrize("phrase", C.PERMITTED_MODEL_VOCABULARY)
def test_every_phrase_brain_a_is_permitted_survives_the_detector(phrase):
    """The two lists must not overlap, and nothing else proves it.

    `DOC 13 §8` permits six phrasings for Brain A. If one of them ever matched
    `_CAUSAL_WORDING`, the platform would refuse the *only* wording it is allowed to
    use for a dependency — a guard that forbids the compliant sentence. This asserts
    the two vocabularies are disjoint by running the detector over the permitted one.
    """
    sentence = f"the heating demand {phrase} the wall U-value"
    assert C.check_wording(sentence, claim_class="dependency") == ()


def test_the_detector_reads_words_and_not_substrings():
    """A guard with false positives is a guard the next author deletes.

    THE FIRST VERSION OF THIS TEST COULD NOT FAIL. It used `causeway` and `because`,
    and neither contains any member of `_CAUSAL_WORDING` as a substring — `causeway`
    holds *cause*, not *causes* or *causal* — so replacing the anchored pattern with
    a plain `in` left the test green. The break-on-purpose round caught it, which is
    the whole reason for running one.

    The two below are real substring traps, and both are sentences a Passive House
    answer could legitimately write:

        "makeshift"       contains "makes"
        "results included" contains "results in"

    The third and fourth rows keep the original claim, which is still worth pinning:
    the list holds *because of* rather than *because*, and ordinary dependency prose
    passes untouched.
    """
    assert C.check_wording("the makeshift shading device depends on the frame",
                           claim_class="dependency") == ()
    assert C.check_wording("the results included the heating demand",
                           claim_class="dependency") == ()
    assert C.check_wording("the U-value is higher because the wall is thinner",
                           claim_class="dependency") == ()
    assert C.check_wording("this depends on the shading factor",
                           claim_class="dependency") == ()


def test_a_claim_class_nobody_declared_is_refused_rather_than_waved_through():
    with pytest.raises(C.CausalError) as exc:
        C.check_wording("anything", claim_class="counterfactual")
    assert "not a claim class" in str(exc.value)


# ── the three relations, kept apart (`DOC 07 §8`, `DOC 13 §3`) ────────────


def test_each_relation_expresses_exactly_one_claim_class():
    assert C.RELATIONS == ("COMPUTATIONALLY_DEPENDS_ON", "HYPOTHESIZED_CAUSE_OF",
                           "ESTIMATED_CAUSAL_EFFECT_ON")
    assert C.relation_class("COMPUTATIONALLY_DEPENDS_ON") == "dependency"
    assert C.relation_class("HYPOTHESIZED_CAUSE_OF") == "world_causal_claim"
    assert C.relation_class("ESTIMATED_CAUSAL_EFFECT_ON") == "world_causal_claim"
    with pytest.raises(C.CausalError):
        C.relation_class("CAUSES")


def test_a_hypothesis_needs_no_model_because_that_is_what_a_hypothesis_is():
    C.init_db()
    hid = C.hypothesise(relation="HYPOTHESIZED_CAUSE_OF",
                        subject="crew_experience", object_="measured_n50",
                        note="observed on two sites, unquantified")
    assert hid.startswith("ch_")
    rows = C.hypotheses(relation="HYPOTHESIZED_CAUSE_OF")
    assert [r["claim_class"] for r in rows] == ["world_causal_claim"]


def test_an_estimated_effect_edge_refuses_without_a_publishable_model():
    """`DOC 07 §8`: the KG may hold hypotheses *pero no debe convertirlas en `CAUSES`
    approved sin causal-model evidence*. This edge is that conversion, so it is the
    place the requirement has to bite.
    """
    C.init_db()
    with pytest.raises(C.CausalError) as exc:
        C.hypothesise(relation="ESTIMATED_CAUSAL_EFFECT_ON",
                      subject="insulation_thickness", object_="measured_n50")
    assert "needs a model on record" in str(exc.value)

    # A model that exists but has not been refuted is not evidence either.
    mid = C.register(_model(governance=C.GOVERNANCE, reviewed_by="ph-certifier"))
    with pytest.raises(C.CausalError) as exc:
        C.hypothesise(relation="ESTIMATED_CAUSAL_EFFECT_ON",
                      subject="insulation_thickness", object_="measured_n50",
                      model_id=mid)
    assert "not publishable" in str(exc.value)

    mid = _publishable()
    assert C.hypothesise(relation="ESTIMATED_CAUSAL_EFFECT_ON",
                         subject="insulation_thickness", object_="measured_n50",
                         model_id=mid).startswith("ch_")


def test_attaching_a_causal_model_to_a_formula_edge_is_the_prohibited_move():
    """`DOC 13 §3`: never infer one edge type from another.

    A `COMPUTATIONALLY_DEPENDS_ON` edge is read off the formula DAG. Giving it a
    causal model is the two graphs being confused in the one place where the
    confusion would look like provenance.
    """
    C.init_db()
    mid = _publishable()
    with pytest.raises(C.CausalError) as exc:
        C.hypothesise(relation="COMPUTATIONALLY_DEPENDS_ON",
                      subject="Verification!I36", object_="Annual!D42", model_id=mid)
    assert "never causal proof" in str(exc.value)
    # Without a model it is an ordinary dependency edge.
    assert C.hypothesise(relation="COMPUTATIONALLY_DEPENDS_ON",
                         subject="Verification!I36",
                         object_="Annual!D42").startswith("ch_")


# ── C3: the ten declarations (`DOC 07 §3`) ───────────────────────────────


@pytest.mark.parametrize("field", ["treatment", "outcome", "graph_version",
                                   "data_version", "estimand", "estimator"])
def test_a_model_missing_any_required_declaration_is_not_a_model(field):
    with pytest.raises(C.CausalError) as exc:
        _model(**{field: "  "})
    assert field in str(exc.value)


def test_an_empty_confounder_list_must_be_written_as_a_deliberate_claim():
    """The refusal `DOC 07 §3` earns: a model with no declared confounders is one
    whose author did not think about them, and the two are indistinguishable from
    the outside unless the claim is written down.
    """
    with pytest.raises(C.CausalError) as exc:
        _model(confounders=())
    assert "none_identified" in str(exc.value)
    assert _model(confounders=("none_identified",)).confounders == ("none_identified",)


def test_a_model_with_no_refuters_can_never_reach_the_only_publishable_state():
    with pytest.raises(C.CausalError) as exc:
        _model(refuters=())
    assert "refuted" in str(exc.value)


def test_the_treatment_and_the_outcome_cannot_be_the_same_variable():
    with pytest.raises(C.CausalError):
        _model(treatment="measured_n50", outcome="measured_n50")


def test_a_governance_requirement_nobody_wrote_down_is_refused():
    """`DOC 07 §13`'s six are prerequisites, so the set is closed: a cohort that
    claims `"looks_fine"` would report zero gaps while satisfying nothing.
    """
    assert len(C.GOVERNANCE) == 6
    with pytest.raises(C.CausalError) as exc:
        _model(governance=("looks_fine",))
    assert "looks_fine" in str(exc.value)
    assert _model().governance_gaps == C.GOVERNANCE
    assert _model(governance=C.GOVERNANCE).governance_gaps == ()


# ── the pipeline (`DOC 07 §5`) ───────────────────────────────────────────


def test_a_model_is_registered_at_the_start_of_the_pipeline_whatever_it_claims():
    """`register` ignores the caller's state on purpose.

    A model posted straight to `refuted` is one whose refutation nobody ran, and the
    caller is the party with the motive to skip it.
    """
    C.init_db()
    mid = C.register(_model(state="estimated", robustness="robust"))
    stored = C.get(mid)
    assert (stored.state, stored.robustness) == ("modelled", "untested")


def test_the_pipeline_is_walked_one_step_at_a_time():
    C.init_db()
    mid = C.register(_model())
    with pytest.raises(C.CausalError) as exc:
        C.advance(mid, to="refuted", robustness="robust")
    assert "skips a step" in str(exc.value)
    assert C.advance(mid, to="identified") == ("identified", "untested")
    assert C.advance(mid, to="estimated") == ("estimated", "untested")
    assert C.advance(mid, to="refuted", robustness="robust") == ("refuted", "robust")
    with pytest.raises(C.CausalError):
        C.advance(mid, to="modelled")


def test_reaching_refuted_without_a_verdict_is_an_unrefuted_result():
    C.init_db()
    mid = C.register(_model())
    C.advance(mid, to="identified")
    C.advance(mid, to="estimated")
    with pytest.raises(C.CausalError) as exc:
        C.advance(mid, to="refuted")
    assert "needs a verdict" in str(exc.value)
    assert C.get(mid).state == "estimated", "the state moved despite the refusal"


def test_a_review_needs_a_reviewer_and_a_model_that_exists():
    C.init_db()
    mid = C.register(_model())
    with pytest.raises(C.CausalError) as exc:
        C.review(mid, by="   ")
    assert "needs a reviewer" in str(exc.value)
    with pytest.raises(C.CausalError):
        C.review("cm_nope", by="ph-certifier")
    C.review(mid, by="ph-certifier")
    assert C.get(mid).reviewed_by == "ph-certifier"


# ── publishability: four conditions, and `not_robust` is shown ───────────


def test_every_one_of_the_four_conditions_is_load_bearing():
    """`DOC 07 §5`, `§9`, `§10` and `§13`, one missing at a time.

    Written as four separate omissions rather than one happy path, because a
    conjunction is the shape where a condition can be dropped and the test still
    passes. Each row below is a model that differs from a publishable one in exactly
    one respect.
    """
    ok = _model(state="refuted", robustness="robust", reviewed_by="ph-certifier",
                governance=C.GOVERNANCE)
    assert ok.publishable

    assert not _model(state="estimated", robustness="robust",
                      reviewed_by="ph-certifier",
                      governance=C.GOVERNANCE).publishable, "no refutation ran"
    assert not _model(state="refuted", robustness="not_robust",
                      reviewed_by="ph-certifier",
                      governance=C.GOVERNANCE).publishable, "the effect is unstable"
    assert not _model(state="refuted", robustness="robust", reviewed_by=None,
                      governance=C.GOVERNANCE).publishable, "no domain expert"
    assert not _model(state="refuted", robustness="robust",
                      reviewed_by="ph-certifier",
                      governance=C.GOVERNANCE[:-1]).publishable, "a governance gap"


def test_a_not_robust_result_is_refused_as_an_effect_and_still_readable():
    """`DOC 07 §9`: *no esconder el análisis; mostrar que el efecto no es estable.*

    So `publishable` and *visible* are different questions, and this is the test
    that keeps them apart: the model stays in the registry with its verdict on it,
    and only the evidence ref is refused.
    """
    C.init_db()
    mid = C.register(_model(governance=C.GOVERNANCE, reviewed_by="ph-certifier"))
    C.advance(mid, to="identified")
    C.advance(mid, to="estimated")
    C.advance(mid, to="refuted", robustness="not_robust")

    stored = C.get(mid)
    assert (stored.state, stored.robustness) == ("refuted", "not_robust")
    assert not stored.publishable
    with pytest.raises(C.CausalError) as exc:
        C.publish(mid, label="effect of insulation on n50", effect=-0.08,
                  refutation_summary="placebo treatment moved the estimate")
    assert "not_robust" in str(exc.value)


def test_publishing_from_a_model_nobody_registered_is_refused():
    C.init_db()
    with pytest.raises(C.CausalError):
        C.publish("cm_nope", label="x", effect=1.0, refutation_summary="s")


# ── the lane (`DOC 07 §6`, `§7`) ─────────────────────────────────────────


def test_a_published_estimate_is_its_own_lane_and_not_the_workbook_ones():
    C.init_db()
    mid = _publishable()
    ref = C.publish(mid, label="effect of insulation on n50", effect=-0.08,
                    unit="h-1", confidence_interval=(-0.14, -0.02),
                    refutation_summary="placebo 0.00, random confounder -0.07")

    assert ref.lane == "causal_analysis", "`DOC 07 §6`: not `derived`"
    assert ref.lane != "exact_recalc", "`DOC 07 §7`: not the same exactness"
    assert ref.kind == "estimate"
    assert ref.value == -0.08 and ref.unit == "h-1"
    assert ref.confidence_interval == (-0.14, -0.02)
    assert ref.model_id == mid and ref.data_version == "cohort-2026-09"
    assert ref.estimand == "ATE" and ref.assumptions_ref == "graph:g1"
    assert ref.refutation_summary


def test_the_ref_refuses_a_second_time_after_the_model_passed_its_own_gate():
    """The two doors of `publish`, and why one is not enough.

    The model's state is a claim about the **process**; the ref's fields are a claim
    about the **result**. A process that reached `refuted` can still be asked to mint
    a ref with the refutation left blank, and that ref would be an effect published
    as though nobody had tried to break it.
    """
    C.init_db()
    mid = _publishable()
    with pytest.raises(ValueError) as exc:
        C.publish(mid, label="effect", effect=-0.08, refutation_summary="   ")
    assert "refutation" in str(exc.value)


@pytest.mark.parametrize("missing", ["model_id", "data_version", "estimand"])
def test_the_minter_refuses_an_estimate_with_no_model_cohort_or_estimand(missing):
    kw = dict(label="effect", method="backdoor_linear", model_id="cm_1",
              data_version="cohort-2026-09", estimand="ATE", effect=-0.08,
              refutation_summary="placebo 0.00")
    kw[missing] = "  "
    with pytest.raises(ValueError):
        evidence.causal_ref(**kw)


def test_two_estimates_of_the_same_effect_from_different_cohorts_are_two_facts():
    """The `ref_id` seed, and the defect it is copied from.

    `document_ref` lost a superseded figure in silence because the quote was not in
    the seed. The same shape applies here: the same estimand estimated over the 2026
    cohort and over the 2027 one are different facts, and a ledger that deduped them
    would keep whichever arrived first.
    """
    def ref(**over):
        kw = dict(label="effect of insulation on n50", method="backdoor_linear",
                  model_id="cm_1", data_version="cohort-2026-09", estimand="ATE",
                  effect=-0.08, refutation_summary="placebo 0.00")
        kw.update(over)
        return evidence.causal_ref(**kw)

    base = ref().ref_id
    assert ref().ref_id == base, "the id is not stable"
    assert ref(data_version="cohort-2027-03").ref_id != base
    assert ref(model_id="cm_2").ref_id != base
    assert ref(estimand="ATT").ref_id != base


def test_the_seed_extension_is_scoped_to_estimates_so_no_existing_id_moved():
    """Why the three seed fields are appended conditionally.

    Every ref id in every stored ledger was minted before F14. Adding fields to the
    unconditional part of the seed would have renumbered all of them, breaking the
    citation markers in answers already written. Measured here by giving a cell ref
    the estimate-only fields and reading its id.
    """
    plain = evidence.cell_ref("Verification!I36", label="heating demand")
    dressed = evidence.EvidenceRef(
        kind=plain.kind, lane=plain.lane, label=plain.label,
        coordinate=plain.coordinate, model_id="cm_1",
        data_version="cohort-2026-09", estimand="ATE")
    assert dressed.ref_id == plain.ref_id


# ── `DOC 07 §11`: no tools, and the reason is the gate ───────────────────


def test_none_of_the_four_causal_tools_is_offered_to_the_agent():
    """`DOC 07 §11`: *no ofrecer tools si no existe dataset/model registry
    compatible.* The registry now exists; the dataset does not, which is why the
    whole phase is last in `DOC 14`'s order.

    This is the gate that makes the deferral visible instead of forgotten: wiring
    one of the four reddens here, and whoever does it has to come and say which
    cohort it reads.
    """
    from app import tool_spec

    assert len(C.FUTURE_TOOLS) == 4
    # `advertised_tool_names` reads `toolkit.EXECUTORS` — what can actually be
    # dispatched — rather than the schema list, so a tool wired without a schema
    # still reddens here.
    tool_spec.load_specs()
    offered = set(tool_spec.advertised_tool_names())
    assert offered.isdisjoint(C.FUTURE_TOOLS), (
        f"{sorted(offered & set(C.FUTURE_TOOLS))} is offered to the agent while "
        "`DOC 07 §11` has no compatible dataset. Say which cohort it reads.")
    for name, reason in C.FUTURE_TOOLS.items():
        assert len(reason) > 30, f"{name} is deferred with no reason given"


def test_the_seven_evaluations_are_recorded_even_though_none_can_run():
    """`DOC 07 §14` requires all seven *antes de usuario final*, and none of them can
    run without a cohort. They are recorded as the family's metric set rather than
    silently dropped — `DOC 16 §13`: never validate the causal engine just because it
    produces plausible numbers.
    """
    assert len(C.EVALUATIONS) == 7
    assert "negative_controls" in C.EVALUATIONS
    assert "leakage_checks" in C.EVALUATIONS


def test_the_causal_layer_is_an_analytic_lane_and_not_a_fifth_brain():
    """`DOC 07 §16`: *una nueva analytical lane, no un quinto brain.*

    Measured on the brain map rather than asserted in prose: the lane maps to
    `"analytic"`, which is neither one of the four authorities nor the `"other"` a
    user-supplied document gets. A trace that read `"other"` for both could not tell
    an estimate from an upload.
    """
    from app import otel

    assert otel.LANE_BRAIN["causal_analysis"] == "analytic"
    assert set(otel.LANE_BRAIN) == set(evidence.Lane.__args__)
    assert otel.LANE_BRAIN["supplied_doc"] == "other"
