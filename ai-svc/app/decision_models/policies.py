"""`DOC 18 §6`: the layer that actually belongs to Platform, and the fields it must not have.

*La inteligencia crítica no es sólo el modelo. Es la **policy alrededor del modelo**.*
And: *los thresholds pertenecen al repo y a los benchmarks Platform, no al proveedor.*

WHY THE THRESHOLDS HERE ARE NOT `DOC 18 §9`'S NUMBERS

`§9` prints a table of auto/verify thresholds and says in the same breath that it is
*orientativo — no es configuración final*, and that the values are recalibrated by
benchmark rather than copied from cookbooks. This repository has no labelled
microdecision set — `§11` wants ≥1 000 and `docs/cognitive-contracts.md §15` records
that nobody has decided who labels them — so every threshold below is **1.01**, a value
no confidence can reach.

That is not a placeholder. It is the gate: with no calibration, **nothing may act
automatically**, and a policy that cannot auto-act is the only honest policy to ship
before J1 measures anything. `escalation_threshold` is 0.0 for the same reason — every
decision escalates. The numbers move when a benchmark moves them, and
`test_decision_models.py` refuses any threshold a confidence could satisfy until then.

This is the fourth time this programme has closed an open item by refusing to invent a
number: F7's context budgets, F8's eight ranking weights, F12's ten objective weights,
and now these.

SYSTEM 0 ALWAYS WINS, AS AN ABSENCE

`DOC 18 §3`: *Jev puede recomendar una ruta, pero no puede invalidar System 0.* So
`DecisionPolicy` has **no `owner`, no `scope`, no `lane`, no `grants` and no `bypass`**
— there is no field through which a policy could widen what a caller is allowed to do.
It narrows a choice among options the caller already had. Same construction as F10's
`Directive`, which has five absent fields for the same reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from .schemas import DecisionError

#: `DOC 18 §6`. A risk class is what decides how much friction a decision carries, and
#: `§9`'s table shows the spread: a passage-relevance call and a write-risk
#: classification are not the same kind of mistake.
RiskClass = Literal["low", "medium", "high", "never_autonomous"]

QuestionType = Literal["choice", "boolean", "score"]

#: The threshold that no confidence can reach. See the module docstring: with no
#: calibration data, refusing every automatic action is the honest configuration, and
#: a number below 1.0 would be a guess that silently authorises things.
UNREACHABLE = 1.01

#: `DOC 18 §20`'s fallback chain, in order. A policy names where it lands when its own
#: model cannot answer — never "the answer anyway".
Fallback = Literal[
    "deterministic_rule",   # the rule that exists today
    "alternate_model",      # another DecisionModel
    "system2_planner",      # escalate to PIKE/KAG — `DOC 18 §3`'s uncertain branch
    "human",                # a person presses
]


@dataclass(frozen=True)
class DecisionPolicy:
    """`DOC 18 §6`'s fourteen declarations. All fourteen, and nothing else."""

    decision_id: str
    purpose: str
    question_type: QuestionType
    allowed_options: tuple[str, ...]
    required_features: tuple[str, ...]
    forbidden_features: tuple[str, ...]
    minimum_confidence: float
    auto_action_threshold: float
    escalation_threshold: float
    fallback: Fallback
    risk_class: RiskClass
    owner_scope: str
    logging_policy: str
    benchmark_slice: str
    #: Bumped whenever any field above changes, and carried on every answer.
    #: `DOC 18 §24` criterion 12 wants policy rollback in one change, which needs the
    #: version to travel with the decision rather than live only in git.
    version: str = "v0"
    #: `scale` for a score question, ignored otherwise.
    scale: Optional[tuple[float, float]] = None
    note: str = ""

    def __post_init__(self) -> None:
        if not self.decision_id.strip():
            raise DecisionError("a policy with no decision_id keys nothing")
        for name in ("purpose", "owner_scope", "logging_policy", "benchmark_slice"):
            if not str(getattr(self, name)).strip():
                raise DecisionError(
                    f"{self.decision_id}: `{name}` is one of `DOC 18 §6`'s fourteen "
                    "declarations and it is empty")
        if self.question_type == "choice" and len(self.allowed_options) < 2:
            raise DecisionError(
                f"{self.decision_id}: a choice policy needs the options it allows")
        if self.question_type == "score" and self.scale is None:
            raise DecisionError(f"{self.decision_id}: a score policy needs its scale")
        overlap = set(self.required_features) & set(self.forbidden_features)
        if overlap:
            raise DecisionError(
                f"{self.decision_id}: {sorted(overlap)} are both required and "
                "forbidden. `DOC 18 §14`'s state projector is the privacy boundary "
                "and it cannot honour a contradiction.")
        if not 0.0 <= self.escalation_threshold <= self.auto_action_threshold:
            raise DecisionError(
                f"{self.decision_id}: escalation {self.escalation_threshold} must not "
                f"exceed auto {self.auto_action_threshold} — the bands would invert "
                "and a low-confidence answer would act while a high one escalated")
        if self.risk_class == "never_autonomous" and \
                self.auto_action_threshold <= 1.0:
            raise DecisionError(
                f"{self.decision_id}: a `never_autonomous` decision with a reachable "
                "auto threshold is a contradiction. `DOC 18 §9`: global knowledge "
                "promotion is **nunca autónomo sólo por Jev**.")

    @property
    def can_act_automatically(self) -> bool:
        """Whether any confidence in [0, 1] could clear the auto threshold.

        False for every policy in this repository today, and that is the J0 gate: the
        application behaves exactly as it did, because nothing here is permitted to
        act.
        """
        return self.auto_action_threshold <= 1.0

    def decide_action(self, confidence: float) -> str:
        """`DOC 18 §9`'s three bands, as one function.

        Returns `act`, `verify` or `fallback`. Never returns the answer itself: the
        policy says what may happen to a decision, not what the decision was.
        """
        if confidence >= self.auto_action_threshold:
            return "act"
        if confidence >= self.escalation_threshold:
            return "verify"
        return "fallback"


def _specialist_agents() -> tuple[str, ...]:
    """F9's six, from the registry. Never retyped — see `_implemented_operators`."""
    from ..cognition import agents as _agents

    return tuple(_agents.AGENTS)


def _implemented_operators() -> tuple[str, ...]:
    """The operator names a plan may actually choose, from the algebra itself.

    Imported inside the function so `decision_models` does not pull the cognition
    package in at import time — the contract of `DOC 18 §5` is meant to be importable
    on its own, and a decision layer that drags the solver in has already coupled the
    two things it exists to keep apart.
    """
    from ..cognition import operators as ops

    return tuple(op.name for op in ops.implemented())


#: `DOC 18 §7.2`'s cognition ladder has five levels. **Two of them are reachable in
#: this repository**, and declaring five would be the `evidence.retrieval_route`
#: mistake again — a policy whose options include things nothing can return.
#:
#: What exists is the split `brain.py` already makes: the loop runs on the fast model
#: and the answering round on `PLATFORM_LLM_MODEL_REASONING`. Level 0 (no LLM at all) is
#: real as a *route* — `planner.route` sends a workbook question to deterministic
#: tools — but it is not a model choice, and folding it in here would let a model
#: decide to skip the LLM, which is a routing decision and not a tier.
MODEL_TIERS: tuple[str, ...] = ("cheap_fast", "deep_reasoning")


def _reachable_contradiction_causes() -> tuple[str, ...]:
    """Brain C's causes a classifier can actually return. Derived, never retyped.

    `DOC 02 §9` lists five and `temporal.contradiction_cause` can return four:
    `TEMPORAL_UPDATE` is the conflation the document warns against, so the classifier
    refuses to emit it and a policy offering it would be J0's invented-options
    mistake with a different name.
    """
    from ..cognition import temporal

    return temporal.REACHABLE_CAUSES


#: `DOC 18 §7.13` names four classes and this policy allows **three**. `must_keep` is
#: absent on purpose: System 0 owns the never-drop list (`projection.NEVER_DROP`) and
#: the model is only ever asked about what survives it. A model that *can* return
#: `must_keep` is a model that can also fail to return it, and that failure drops the
#: evidence ref an answer cites.
CONTEXT_KEEP_CLASSES: tuple[str, ...] = ("useful", "optional", "irrelevant")


#: `DOC 18 §11`'s nine benchmark families, verbatim. Data rather than prose because
#: `benchmark_slice` is how a gate reads **per slice instead of on an average**
#: (`§12`), and a slice filed under the wrong family makes the gate unreadable
#: without being wrong in any way a test could see.
#:
#: J0 and J2 filed six of the seven policies before this table existed and **four
#: were in the wrong family** — `agent.route` under D, `operator.choice` under B,
#: `tool.shortlist` under F, `evidence.retrieval_route` under C. The letters had been
#: assigned in the order the policies were written rather than read off `§11`. Fixed
#: here, and `tests/test_j3_fabric.py` now derives the check.
BENCHMARK_FAMILIES: dict[str, str] = {
    "S1-A": "Intent",
    "S1-B": "Agent routing",
    "S1-C": "Tool routing",
    "S1-D": "Retrieval",
    "S1-E": "Evidence",
    "S1-F": "Research",
    "S1-G": "Memory",
    "S1-H": "Supervisor",
    "S1-I": "Risk",
}

#: Two decisions this repository makes that `DOC 18 §11` has no family for, prefixed
#: `unmapped.` so they cannot hide inside a letter that does not describe them.
#:
#: **Model tier** (`§7.2`) is a cognition-budget decision and none of the nine is
#: about how much model a round gets. **Brain C's contradiction cause** (`§7.9`) is
#: about two stored facts disagreeing; `S1-D` lists *contradiction* between passages
#: and `S1-E` lists *contradicts* between evidence and a claim, and neither is an
#: ingestion-time relation between facts. Filing them under the nearest letter would
#: put them in a slice whose other cases measure something else, which is how a
#: per-slice gate quietly becomes an average.
UNMAPPED_DECISIONS: tuple[str, ...] = ("model.tier", "temporal.contradiction_cause")


def _semantic_relations() -> tuple[str, ...]:
    """`DOC 18 §7.6`'s four, from the module that implements the pipeline."""
    from ..cognition import claims

    return claims.RELATIONS


def _steerable_interventions() -> tuple[str, ...]:
    """The interventions a model may propose — DERIVED from what stops a worker.

    Four of `DOC 11 §3`'s seven. `PAUSE`, `ABORT` and `REQUEST_HUMAN` are absent
    because `DOC 18 §7.11` forbids System 1 from killing or modifying irreversible
    work, and `supervisor.steerable` reads that off `Directive.stops_the_worker`
    rather than from a list — so an eighth intervention classifies itself.
    """
    from ..cognition import supervisor

    return supervisor.steerable()


def _risk_classes() -> tuple[str, ...]:
    """`DOC 18 §7.12`'s five, including the one nothing can reach."""
    from ..cognition import risk

    return risk.RISK_CLASSES


#: The four decisions this platform already makes deterministically, described as
#: policies. **They are described, not moved**: J0 changes no behaviour, and the point
#: of writing them down is that J1's shadow has something to compare against and
#: `DOC 18 §11`'s benchmark has slices to fill.
POLICIES: tuple[DecisionPolicy, ...] = (
    DecisionPolicy(
        decision_id="turn.route",
        purpose="Which of the five routes a turn is on, from the signals the "
                "platform already classifies.",
        question_type="choice",
        allowed_options=("explanation", "compliance", "optimization", "research",
                         "cross_source"),
        required_features=("has_workbook", "intent_signals"),
        forbidden_features=("owner", "conversation_text", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="turn",
        logging_policy="decision metadata only; never the question text",
        benchmark_slice="S1-A.route",
        note="`cognition.planner.route` is the rule. Read-only and reversible — "
             "`DOC 18 §7.1`'s intent router, which today is keyword matching in "
             "three languages."),
    DecisionPolicy(
        decision_id="turn.intent_signals",
        purpose="The boolean signals a question carries: optimisation, "
                "certification, supplier research, existing building, and the rest.",
        question_type="boolean",
        allowed_options=(),
        required_features=("question",),
        forbidden_features=("owner", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="turn",
        logging_policy="decision metadata only; the question is the user's text",
        benchmark_slice="S1-A.intent",
        note="`brain.classify_turn_intent`. The one place a replacement would be felt "
             "immediately, because `planner.route` reads its output rather than "
             "re-classifying — one classifier to improve, not two that disagree."),
    DecisionPolicy(
        decision_id="operator.choice",
        purpose="Which operator discharges an evidence obligation, among those that "
                "can mint the required lane.",
        question_type="choice",
        # DERIVED, never retyped. The universe of options is the implemented operator
        # algebra, and the per-call candidates are narrower still — the question
        # carries those. A hardcoded list here would be a second copy of the algebra
        # that drifts on the next operator, which is what `implemented_by` and
        # `_FAMILY_AGENT` exist to prevent elsewhere.
        allowed_options=_implemented_operators(),
        required_features=("requirement", "warm"),
        forbidden_features=("owner", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="turn",
        logging_policy="decision metadata only",
        benchmark_slice="S1-C.operator",
        note="`cognition.solver.choose`. Medium risk rather than low because "
             "`DOC 03 §11`'s rule — READ_CELL before EXACT_RECALC — is a cost "
             "decision that can also change whether a number is exact. This is "
             "`DOC 18 §7.3`'s tool shortlist seen from the algebra's side, and its "
             "rule holds: a shortlist never removes a contractually required tool."),
    DecisionPolicy(
        decision_id="evidence.retrieval_route",
        purpose="Which retrieval a query gets: cheap text, an aligned bundle, or the "
                "history of a decision.",
        question_type="choice",
        # READ OFF THE FUNCTION, after my first version invented four options that
        # did not exist (`visual_retrieval`, `structured_lookup`, `workbook_binding`).
        # `event_memory.route` returns exactly these three.
        allowed_options=("text_retrieval", "event_bundle", "event_history"),
        required_features=("has_visual_reference", "asks_about_a_decision"),
        forbidden_features=("owner",),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="turn",
        logging_policy="decision metadata only",
        benchmark_slice="S1-D.route",
        note="`cognition.event_memory.route`. `DOC 12 §9` refuses to load images on "
             "every question, which is what makes this a decision at all — and the "
             "arguments are signals the caller observed, deliberately not text for a "
             "second keyword classifier to disagree with the first about."),

    # ── J2: the low-risk four of `DOC 18 §13`, three of which exist as rules ──
    #
    # Declared, and still unable to act: every threshold below is `UNREACHABLE` like
    # the first four. J2's own gate is *end-to-end success no baja y coste/latencia
    # mejoran materialmente*, which is a comparison over real traffic — so the
    # policies are written now and the numbers that would move a threshold come from
    # machine B. `promotion.py` is what turns those numbers into a changed threshold,
    # and it refuses to do it on a global average (`DOC 18 §12`).
    DecisionPolicy(
        decision_id="agent.route",
        purpose="Which specialist agent receives an obligation the Task Graph has "
                "already typed.",
        question_type="choice",
        # DERIVED from F9's registry. Six specialists; the Evidence Verifier is not
        # among them by `DOC 01 §23.7` and the orchestrator is not either.
        allowed_options=_specialist_agents(),
        required_features=("operator", "admitted_lanes"),
        forbidden_features=("owner", "workbook_values", "conversation_text"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="task",
        logging_policy="decision metadata only",
        benchmark_slice="S1-B.agent",
        note="`DOC 18 §7.4`. Read-only and reversible, which is why it is low risk — "
             "and F9 already made it arithmetic: `agents.agent_for(operator)` is a "
             "lookup, because `may_claim` is derived from the lanes an agent's "
             "operators mint. A model choosing differently cannot widen what that "
             "agent may claim; it can only pick a worse executor for the same "
             "obligation, and `DOC 18 §7.4` sends a tie or a multi-hop case to "
             "System 2 regardless."),
    DecisionPolicy(
        decision_id="model.tier",
        purpose="How much cognition a round needs: the cheap fast model, or the "
                "reasoning model the written answer gets.",
        question_type="choice",
        allowed_options=MODEL_TIERS,
        required_features=("round_kind",),
        forbidden_features=("owner", "conversation_text"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="turn",
        logging_policy="decision metadata only",
        benchmark_slice="unmapped.model_tier",
        note="`DOC 18 §7.2`, and its five-level ladder is the vocabulary rather than "
             "the option list — see `MODEL_TIERS`. **Medium risk, not low**: `§7.2` "
             "is explicit that *Jev clasifica; System 0 aplica la política*, and the "
             "policy that applies it weighs data sensitivity, cost ceiling and "
             "capability gates. A tier chosen too low on the answering round is a "
             "worse deliverable, which is not reversible by retrying."),
    DecisionPolicy(
        decision_id="tool.shortlist",
        purpose="Whether one tool belongs in the candidate set for this obligation.",
        # BOOLEAN, asked once per tool — the provider's own fan-out pattern. A
        # shortlist is a SUBSET and `ChoiceQuestion` returns one option, so modelling
        # it as a choice would have made the decision the wrong shape.
        question_type="boolean",
        allowed_options=(),
        required_features=("tool", "obligation"),
        forbidden_features=("owner", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="turn",
        logging_policy="decision metadata only",
        benchmark_slice="S1-C.shortlist",
        note="`DOC 18 §7.3`: the deterministic capability filter runs FIRST and the "
             "semantic shortlist narrows what survives it — never the other way "
             "round. `§7.3` also keeps `ToolSpec`, cost class, permission gate and "
             "executor as authority, and `DOC 18 §9` adds the rule this policy "
             "cannot express on its own: **a shortlist never removes a tool the "
             "evidence contract requires.** That is enforced in the caller, because "
             "it is a property of the contract rather than of the decision."),

    # ── J3: retrieval, research, Brain C ingestion, Brain D triage, context ──
    #
    # `DOC 18 §13` J3 is *mejora verificable en Retrieval, Research, Temporal y
    # Memory* — four benchmark families, and a benchmark is a measurement. So these
    # five are declared with unreachable thresholds like the seven above, and what
    # separates J3 from a table of names is that **every one of them describes a rule
    # this platform already runs**: the grounding gate, the primary-source test,
    # `temporal.contradiction_cause`, the recovery pattern `extractor.recoveries`
    # reads off a trajectory, and the assembler's own budget outcome.
    #
    # Three of the five carry text Platform did not write. That is why J3 builds
    # `projection.py` rather than five more entries: `DOC 18 §19` frames
    # document-sourced state as untrusted and criterion 10 of `§24` wants the
    # projector tested, and until now the projector was one name-keyed check.
    DecisionPolicy(
        decision_id="retrieval.passage_support",
        purpose="Whether one retrieved passage actually supports the query, after "
                "the reranker has ordered them.",
        # BOOLEAN, per passage. `DOC 18 §7.5` variant C puts this AFTER the reranker
        # and BEFORE the grounding gate, so it filters a ranked list rather than
        # producing one — a choice would ask which single passage is best, which is
        # what the reranker already answered.
        question_type="boolean",
        allowed_options=(),
        required_features=("passage_id", "score", "score_kind", "passage_text"),
        forbidden_features=("owner", "workbook_values", "conversation_text"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="turn",
        logging_policy="passage id and decision metadata; never the passage text",
        benchmark_slice="S1-D.passage",
        note="`DOC 18 §7.5`. **Medium, not low**: `§7.5`'s closing line is *no se "
             "acepta una reducción de recall sólo porque sea más barata*, and a "
             "filter that drops a correct passage removes a citation the answer "
             "needed — `DOC 16 §4`'s floors count that as a critical miss, not as a "
             "quality dip. `passage_text` is corpus text, so this decision is one of "
             "the two `projection.UNTRUSTED_FEATURES` frames."),
    DecisionPolicy(
        decision_id="research.deep_read",
        purpose="Whether a search result is worth fetching and reading in full, "
                "rather than judging from its snippet.",
        question_type="boolean",
        allowed_options=(),
        required_features=("source_class", "content_state", "question_class",
                           "retrieved_at", "source_title"),
        forbidden_features=("owner", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="project",
        logging_policy="source class and decision metadata; never the fetched body",
        benchmark_slice="S1-F.deep_read",
        note="`DOC 18 §7.8`: *reservar deep-reading LLMs para un subconjunto de alto "
             "valor*. Low risk because it is reversible — a source not read deeply "
             "can be read later, and `DOC 06 §10` ends a mission on coverage rather "
             "than on a URL count, so skipping one source cannot end a mission "
             "early. The rule is `research.PRIMARY_CLASSES` and `research.is_stale`, "
             "and note what stays deterministic either way: `DOC 18 §8.1` keeps "
             "dates and windows in code, so freshness is computed and never asked."),
    DecisionPolicy(
        decision_id="temporal.contradiction_cause",
        purpose="Why two overlapping facts disagree, among `DOC 02 §9`'s causes.",
        question_type="choice",
        # DERIVED from the classifier's reachable set — four of five.
        allowed_options=_reachable_contradiction_causes(),
        # FOUR BOOLEANS, and that is the whole point. `DOC 18 §14` asks the projector
        # to build only what is relevant; splitting `temporal.contradiction_cause`
        # out of `_classify` made *only what is relevant* expressible, so this
        # decision cannot carry a fact's value, subject or owner — there is nowhere
        # in its state to put one.
        required_features=("same_scope", "subject_ambiguous",
                           "same_authority_class", "both_numeric"),
        forbidden_features=("owner", "workbook_values", "object_value", "subject"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="project",
        logging_policy="decision metadata only; the state is four booleans",
        benchmark_slice="unmapped.temporal_contradiction",
        note="`DOC 18 §7.9` permits semantic help with ingestion and forbids the "
             "arithmetic: *no calcula timestamps, validity intervals, date ordering, "
             "deduplicación determinista ni content hashes*. This is the semantic "
             "half and nothing else. Medium because a miscategorised cause is "
             "written into `knowledge_fact_relations`, and `DOC 02 §7` refuses to "
             "delete a fact — so the wrong cause persists as lineage."),
    DecisionPolicy(
        decision_id="experience.deep_reflection",
        purpose="Whether a finished trajectory is worth running the experience "
                "extractor over.",
        question_type="boolean",
        allowed_options=(),
        required_features=("has_failure", "recovered_by_a_different_tool",
                           "error_code", "steps"),
        forbidden_features=("owner", "workbook_values", "conversation_text"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="low",
        owner_scope="owner",
        logging_policy="decision metadata only; never the trajectory's content",
        benchmark_slice="S1-G.trajectory",
        note="`DOC 18 §7.10` triages trajectories so deep reflection is spent on a "
             "few. Low risk and it is worth saying why: the extractor is offline "
             "(`DOC 04 §5` — *nunca bloquear la respuesta interactiva*), so a "
             "trajectory skipped here costs a candidate experience and no answer. "
             "`§7.10`'s own limit holds: *Jev no crea directamente una validated "
             "skill* — this decides what the extractor looks at, never what it "
             "concludes."),
    DecisionPolicy(
        decision_id="context.keep_class",
        purpose="How much a candidate context item is worth carrying, inside the "
                "space System 0 has already left open.",
        question_type="choice",
        allowed_options=CONTEXT_KEEP_CLASSES,
        required_features=("source", "fitted_budget", "candidate_text"),
        forbidden_features=("owner", "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="turn",
        logging_policy="source and decision metadata; never the candidate's text",
        benchmark_slice="S1-G.context",
        note="`DOC 18 §7.13`, and the never-drop list is enforced structurally: "
             "`must_keep` is not an option because System 0 removed those items "
             "before the question existed (`projection.NEVER_DROP`). Medium risk "
             "because dropping an item is not reversible within the turn. "
             "`candidate_text` is a user's own memory block, so this is the decision "
             "where `projection.project` earns its keep — a block carrying client "
             "PII **refuses** rather than travelling to a provider, and the "
             "deterministic rule decides instead."),

    # ── J4: the semantic evidence layer ──────────────────────────────────────
    #
    # One decision, and `DOC 18 §7.6` spends most of its words on what it must not
    # become. The Evidence Ledger answers *may this claim cite this evidence
    # structurally*; this answers *does the evidence support it*; **nunca
    # intercambiar ambos papeles**. Enforced in `cognition.claims`, not asserted:
    # `verify` decides its verdict before any relation exists, `apply_relation` can
    # only raise it, and a quantitative claim is never offered here at all.
    DecisionPolicy(
        decision_id="evidence.semantic_support",
        purpose="Whether the evidence a sentence cites actually supports what the "
                "sentence says, once the citation has already resolved.",
        question_type="choice",
        allowed_options=_semantic_relations(),
        required_features=("claim_text", "evidence_label", "evidence_ref",
                           "passed_system_zero"),
        # `figure` and `value` are forbidden by name as well as excluded by
        # construction. `DOC 18 §7.6`: *las figuras, fechas, cantidades y fórmulas
        # se verifican en código/tools, no en Jev* — and `§8.1` says it again. The
        # loop in `claims._shadow_support` cannot reach a quantitative claim, so
        # this list is the second lock rather than the only one.
        forbidden_features=("owner", "workbook_values", "figure", "value",
                            "conversation_text"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="high",
        owner_scope="turn",
        logging_policy="relation, ref id and decision metadata; never the claim text",
        benchmark_slice="S1-E.support",
        note="`DOC 18 §7.6` and `§7.7`. **High, and it is the first high in this "
             "table**: this decision can be wrong in two directions and both are "
             "expensive. A false `supports` publishes a claim its source does not "
             "make, which is the `unknown citation passed through` floor of "
             "`DOC 16 §4`; a false `contradicts` blocks a correct answer, and J4's "
             "own gate names that — *sin introducir falsos bloqueos inaceptables*. "
             "It is not `never_autonomous`, which `§9` reserves for global "
             "knowledge promotion, but it is the policy whose threshold should move "
             "last. The fallback is `claims.default_relation`, which is today's "
             "**assumption** — structural integrity treated as support — written "
             "down so the gap is legible rather than implicit."),

    # ── J5: long-horizon supervision, and the risk gate no phase owned ───────
    DecisionPolicy(
        decision_id="supervisor.intervention",
        purpose="What a long-running worker should be told at a checkpoint, among "
                "the interventions that do not stop it.",
        question_type="choice",
        # DERIVED from what stops a worker, not listed. See `_steerable_interventions`.
        allowed_options=_steerable_interventions(),
        # `DOC 11 §2`'s observation, which was already a projection before `DOC 18
        # §14` asked for one: seven items and no transcript, because the decisions a
        # supervisor may make are about budget, repetition and evidence — none of
        # which is in the user's prose.
        required_features=("objective", "repeated_call", "seconds_left",
                           "expensive_calls_left", "contradictions",
                           "primary_sources", "sources_seen"),
        forbidden_features=("owner", "scope", "project_id", "conversation_text",
                            "workbook_values"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="job",
        logging_policy="intervention, rule and counters; never the objective's text",
        benchmark_slice="S1-H.intervention",
        note="`DOC 18 §7.11`. **Medium, and the reason is `DOC 11 §13`**: the metric "
             "that decides this is `bad redirect rate`, and a bad `REDIRECT` drops "
             "the branch that had the answer. Expensive, but recoverable — the job "
             "reports *útil y explícitamente incompleto* rather than nothing. What "
             "makes it not `high` is structural: the three interventions that stop "
             "a worker are **not options**. Confidence alone can never buy an "
             "automatic action either — `supervisor.band` caps the confidence band "
             "by the intervention's own risk, which `DecisionPolicy.risk_class` "
             "cannot express because it prices a decision and this prices an "
             "option."),
    DecisionPolicy(
        decision_id="tool.risk_class",
        purpose="What a tool call would do, among `DOC 18 §7.12`'s five classes.",
        question_type="choice",
        allowed_options=_risk_classes(),
        # The deterministic class travels WITH the question. A model that cannot see
        # what System 0 decided cannot raise it, and raising is the only thing it is
        # allowed to do (`risk.raise_to`).
        required_features=("tool", "deterministic_class", "objective"),
        # `arguments` is forbidden and it is the interesting one: a call's arguments
        # carry paths, cell coordinates and user text, and the class of a call is a
        # property of the TOOL rather than of what it was handed.
        forbidden_features=("owner", "workbook_values", "arguments", "file_path"),
        minimum_confidence=0.0,
        auto_action_threshold=UNREACHABLE,
        escalation_threshold=0.0,
        fallback="deterministic_rule",
        risk_class="medium",
        owner_scope="turn",
        logging_policy="tool name and both classes; never the arguments",
        benchmark_slice="S1-I.tool_risk",
        note="`DOC 18 §7.12`, and the section belongs to **no phase** in `§13` — it "
             "is built here because `S1-I Risk` was the last benchmark family with "
             "no policy, and an orphaned section is one nobody comes back to. Its "
             "defining sentence is *Jev semantic risk ≠ authorization*: ownership, "
             "`fs_policy`, plan mode, the schemas and the write allowlists decide "
             "whether a call may happen, and `cognition/risk.py` offers no function "
             "that answers that — `confirmation_required` raises on purpose. A "
             "semantic estimate may only **raise** a class (`risk.raise_to`); "
             "lowering one would turn an estimate into a permission."),
)



def policy(decision_id: str) -> DecisionPolicy:
    for entry in POLICIES:
        if entry.decision_id == decision_id:
            return entry
    raise DecisionError(
        f"no policy for {decision_id!r}. `DOC 18 §6` keys every decision on one, and "
        "an ungoverned decision is the thing the policy layer exists to prevent.")


def acting_policies() -> tuple[DecisionPolicy, ...]:
    """Policies whose auto threshold a confidence could actually reach.

    Empty today, and that emptiness **is** J0's gate: the application cannot behave
    differently because nothing is permitted to act.
    """
    return tuple(p for p in POLICIES if p.can_act_automatically)
