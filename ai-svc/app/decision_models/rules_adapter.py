"""`RuleDecisionModel`: the four decisions this platform already makes, behind the interface.

WHY A RULE ADAPTER IS THE FIRST ONE AND NOT A TOY

`DOC 18 §20`'s fallback chain starts at a deterministic rule, and `§13` J0 asks for
this adapter beside the LLM one. The temptation is to write a stub. What is here
instead is the **actual routing logic the platform runs today**, called through the
contract — `cognition.planner.route`, `brain.classify_turn_intent`,
`cognition.solver.choose` and `cognition.event_memory.route`.

That makes the J0 gate measurable rather than assertable. The gate is *la aplicación
funciona sin TypeSafe y sin modificar respuestas actuales*, and the way to show it is
to run the interface over the same inputs and prove the answers are **identical**,
which `tests/test_decision_models.py` does across the route table exhaustively. An
interface that wraps real behaviour and provably does not change it is the whole of J0.

CONFIDENCE 1.0, AND WHY THAT IS NOT A CALIBRATION LIE

A rule does not predict its answer; it computes it. So the confidence is 1.0 and
`deterministic` is True, and `calibration.py` **refuses** a deterministic model — there
is no uncertainty to measure a Brier score against. Reporting 0.9 to look modest would
be a fabricated number, and reporting 1.0 without the refusal would let a rule sail
through an auto threshold that exists to gate predictions.

It does not matter today, because every policy's auto threshold is unreachable. It
matters at J2, which is why the distinction is built now rather than then.
"""
from __future__ import annotations

from typing import Any, Mapping

from .base import BaseDecisionModel
from .schemas import DecisionError, Question

#: Which callable answers which decision. Named rather than dispatched by convention,
#: so a decision whose rule moved fails loudly instead of silently falling through to
#: a default — and so `tests/test_decision_models.py` can resolve every entry.
RULES: dict[str, str] = {
    "turn.route": "app.cognition.planner.route",
    "turn.intent_signals": "app.brain.classify_turn_intent",
    "operator.choice": "app.cognition.solver.choose",
    "evidence.retrieval_route": "app.cognition.event_memory.route",
    # J2's three. Two are lookups that already exist; the third is the split
    # `brain.py` already makes between the loop model and the answering model.
    "agent.route": "app.cognition.agents.agent_for",
    "model.tier": "app.decision_models.rules_adapter.tier_for_round",
    "tool.shortlist": "app.decision_models.rules_adapter.tool_is_a_candidate",
    # J3's five. Every one of them names a rule this platform already runs; three
    # are called directly and two are the comparison their caller makes inline,
    # written out here so the decision has one home instead of two.
    "retrieval.passage_support": "app.decision_models.rules_adapter.passage_supports",
    "research.deep_read": "app.decision_models.rules_adapter.worth_deep_reading",
    "temporal.contradiction_cause": "app.cognition.temporal.contradiction_cause",
    "experience.deep_reflection":
        "app.decision_models.rules_adapter.worth_deep_reflection",
    "context.keep_class": "app.decision_models.rules_adapter.keep_class",
    # J4's one. The rule is today's assumption, named — see its docstring.
    "evidence.semantic_support": "app.cognition.claims.default_relation",
    # J5's two. Both already run: one is `DOC 11 §10`'s four rules, the other is a
    # lookup over tables the tool surface has kept since before this layer existed.
    "supervisor.intervention": "app.cognition.supervisor.decide",
    "tool.risk_class": "app.cognition.risk.classify",
}


def tier_for_round(round_kind: str) -> str:
    """The cognition tier this platform actually routes to, from the round it is in.

    `brain.py` splits exactly two ways — the loop runs on the fast model and the
    answering round on `PLATFORM_LLM_MODEL_REASONING`, *the written deliverable gets the
    heavier reasoning model*. That split IS the rule, and writing it down here rather
    than inventing a five-level ladder is the same discipline that caught the
    invented retrieval options in J0.
    """
    return "deep_reasoning" if round_kind == "answer" else "cheap_fast"


def tool_is_a_candidate(tool: str, obligation: str) -> bool:
    """Whether the deterministic filter keeps a tool for this obligation.

    `DOC 18 §7.3` puts the **deterministic capability filter first** and the semantic
    shortlist after it, narrowing what survives — never the other way round. The
    filter that exists is the operator algebra: an obligation names a lane, and only
    the tools of operators that mint it can discharge it.

    And the rule `DOC 18 §9` adds, which no model may override: a tool the evidence
    contract requires is always a candidate. That is enforced here, in the rule,
    because it is a property of the contract rather than of the decision.
    """
    from ..cognition import operators as _ops

    operator = _ops.for_tool(tool)
    if operator is None:
        return False
    if not obligation:
        return True
    return obligation in operator.mints_lanes or operator.name == obligation


def passage_supports(score: float, score_kind: str) -> bool:
    """The grounding gate's own comparison, for one passage instead of the top one.

    `rag.search_with_grounding` decides `grounded` vs `weak` by comparing the best
    score against a threshold whose scale depends on **what produced the score** —
    the reranker's logits against `RAG_GROUNDED_SCORE`, a dense cosine against
    `RAG_GROUNDED_SCORE_COSINE`. That distinction is not decoration: the gate was
    inert for a year because an RRF rank artefact was compared against a cosine
    threshold and rank-1 always scores exactly 0.5. So the kind is required here, and
    a kind this function does not recognise is **not** grounded — an unmeasurable
    score is not evidence of support, which is the rule `rag.py` already settled on.
    """
    from .. import rag
    from ..settings import settings

    if score_kind == rag.SCORE_RERANK:
        return float(score) >= settings.RAG_GROUNDED_SCORE
    if score_kind == rag.SCORE_COSINE:
        return float(score) >= settings.RAG_GROUNDED_SCORE_COSINE
    return False


def worth_deep_reading(*, source_class: str, content_state: str,
                       question_class: str, retrieved_at: float) -> bool:
    """`DOC 18 §7.8`'s triage, from the tests F6 already built.

    Three conditions, and none of them is new: the source must be one
    `research.PRIMARY_CLASSES` calls primary for a specification, its content must be
    fetchable at all, and it must not be stale for the class of question it answers.

    Freshness is **computed**, never asked. `DOC 18 §8.1` keeps dates and time
    windows in code, and `research.is_stale` is where that one lives.
    """
    from ..cognition import research

    if content_state == "unavailable":
        return False
    if source_class not in research.PRIMARY_CLASSES:
        return False
    return not research.is_stale(retrieved_at=float(retrieved_at),
                                 question_class=question_class)


def worth_deep_reflection(*, has_failure: bool,
                          recovered_by_a_different_tool: bool) -> bool:
    """Whether `extractor.recoveries` would find anything in this trajectory.

    Read off the extractor rather than invented: it records a learning when a failed
    tool is followed by a **different** tool that succeeded. A failure followed by
    the same tool is a retry and the loop owns retries; a failure with nothing after
    it is a dead end and contains no strategy. So the triage is exactly those two
    facts, and a trajectory the rule rejects is one the extractor would have walked
    for nothing.
    """
    return bool(has_failure) and bool(recovered_by_a_different_tool)


def keep_class(*, fitted_budget: bool) -> str:
    """The assembler's own outcome, named in `DOC 18 §7.13`'s vocabulary.

    Two of the three classes, and the third is the point. `assembler.assemble`
    reports what fitted and what it dropped for budget, which maps onto `useful` and
    `optional`. Nothing in this platform can currently say `irrelevant` — deciding
    that an item need not be carried **at all** is a judgement about meaning, not
    about size, and it is precisely the judgement `§7.13` exists to add.

    So the rule reaches two of three options on purpose, and
    `tests/test_j3_fabric.py` asserts it: the gap between what the rule can say and
    what the policy allows is the measurable value of the decision, and writing a
    fake third branch here would hide it.
    """
    return "useful" if fitted_budget else "optional"


class RuleDecisionModel(BaseDecisionModel):
    """The deterministic model. It *is* the current behaviour, not an imitation."""

    name = "platform_rules"
    version = "v1"
    deterministic = True
    provider = "arx"

    def answer_one(self, question: Question, state: Mapping[str, Any],
                   context: Mapping[str, Any]) -> tuple[Any, float, Mapping[str, float]]:
        handler = getattr(self, f"_{question.decision_id.replace('.', '_')}", None)
        if handler is None:
            raise DecisionError(
                f"no rule for {question.decision_id!r}. `RULES` names the four that "
                "exist; a fifth decision needs its rule before it needs a model.")
        return handler(question, state, context)

    # ── the four ──────────────────────────────────────────────────────────────

    def _turn_route(self, question, state, context):
        from ..cognition import planner

        value = planner.route(state.get("intent_signals"),
                              has_workbook=bool(state.get("has_workbook")))
        return value, 1.0, {}

    def _turn_intent_signals(self, question, state, context):
        """A boolean question names the signal it is asking about in its prompt.

        `classify_turn_intent` returns the whole mapping in one pass — it is keyword
        matching over one lowered string — so asking for one signal computes them all
        and reads the answer out. Cheaper than it looks and, more to the point,
        identical to what the turn already does.
        """
        from .. import brain

        signal = (question.prompt or "").strip()
        if not signal:
            raise DecisionError(
                "turn.intent_signals needs the signal name in the question's prompt; "
                "a boolean with no subject is not a question")
        signals = brain.classify_turn_intent(state.get("question", ""),
                                             dict(context.get("ctx") or {}))
        if signal not in signals:
            raise DecisionError(
                f"{signal!r} is not a signal `classify_turn_intent` produces "
                f"({sorted(signals)})")
        return bool(signals[signal]), 1.0, {}

    def _operator_choice(self, question, state, context):
        """The decision is WHICH OPERATOR, and the rule is `solver.choose`.

        My first version returned the *strategy* (`cheapest_satisfying` /
        `warm_preferred`) and threw the solver's answer away — a rule that calls the
        real code and then ignores it, which is worse than not calling it. The
        decision `DOC 03 §11` describes is the operator, so that is what comes back.
        """
        from ..cognition import solver

        requirement = state.get("requirement")
        if requirement is None:
            raise DecisionError("operator.choice needs the requirement it is for")
        choice = solver.choose(requirement, warm=bool(state.get("warm")))
        return choice.operator, 1.0, {}

    def _agent_route(self, question, state, context):
        """F9 made this arithmetic, so the rule is a lookup and not a heuristic.

        `agents.agent_for(operator)` resolves because `may_claim` is derived from the
        lanes an operator mints. Six live tools map to no operator and therefore to
        no agent — that returns `None`, which is an honest absence and not a default,
        so the rule refuses rather than picking the nearest-looking specialist.
        """
        from ..cognition import agents as _agents

        operator = state.get("operator")
        if not operator:
            raise DecisionError("agent.route needs the operator it is routing")
        agent = _agents.agent_for(operator)
        if agent is None:
            raise DecisionError(
                f"no agent owns {operator!r}. Six live tools map to no operator at "
                "all, and naming the nearest-looking specialist would put a false "
                "`agent` on a span — `DOC 08 §4`'s attribute is only worth having if "
                "it is never confidently wrong.")
        return agent, 1.0, {}

    def _model_tier(self, question, state, context):
        return tier_for_round(str(state.get("round_kind", ""))), 1.0, {}

    def _tool_shortlist(self, question, state, context):
        tool = str(state.get("tool", ""))
        if not tool:
            raise DecisionError("tool.shortlist needs the tool it is asking about")
        return (tool_is_a_candidate(tool, str(state.get("obligation", ""))),
                1.0, {})

    def _evidence_retrieval_route(self, question, state, context):
        from ..cognition import event_memory

        value = event_memory.route(
            has_visual_reference=bool(state.get("has_visual_reference")),
            asks_about_a_decision=bool(state.get("asks_about_a_decision")))
        return value, 1.0, {}

    # ── J3's five ─────────────────────────────────────────────────────────────

    def _retrieval_passage_support(self, question, state, context):
        return (passage_supports(float(state.get("score", 0.0)),
                                 str(state.get("score_kind", ""))), 1.0, {})

    def _research_deep_read(self, question, state, context):
        return (worth_deep_reading(
            source_class=str(state.get("source_class", "")),
            content_state=str(state.get("content_state", "")),
            question_class=str(state.get("question_class", "")),
            retrieved_at=float(state.get("retrieved_at", 0.0))), 1.0, {})

    def _temporal_contradiction_cause(self, question, state, context):
        from ..cognition import temporal

        return (temporal.contradiction_cause(
            same_scope=bool(state.get("same_scope")),
            subject_ambiguous=bool(state.get("subject_ambiguous")),
            same_authority_class=bool(state.get("same_authority_class")),
            both_numeric=bool(state.get("both_numeric"))), 1.0, {})

    def _experience_deep_reflection(self, question, state, context):
        return (worth_deep_reflection(
            has_failure=bool(state.get("has_failure")),
            recovered_by_a_different_tool=bool(
                state.get("recovered_by_a_different_tool"))), 1.0, {})

    def _context_keep_class(self, question, state, context):
        return keep_class(fitted_budget=bool(state.get("fitted_budget"))), 1.0, {}

    # ── J4's one ──────────────────────────────────────────────────────────────

    def _evidence_semantic_support(self, question, state, context):
        """The rule is an assumption, and confidence 1.0 is still honest.

        `default_relation` computes rather than predicts — it reports what this
        platform *does today*, which is to treat a resolved citation as support.
        That the assumption may be wrong is the finding J4 exists to measure; it is
        not uncertainty in the rule.
        """
        from ..cognition import claims

        return (claims.default_relation(
            passed_system_zero=bool(state.get("passed_system_zero"))), 1.0, {})

    # ── J5's two ──────────────────────────────────────────────────────────────

    def _supervisor_intervention(self, question, state, context):
        """`DOC 11 §10`'s four rules, reached through the projected observation.

        The rule needs an `Observation` and the projection is seven scalars, so the
        observation is REBUILT here from exactly those — which is the projector's
        point working in the other direction: if the seven were not enough, this
        would not be constructible and the policy would be wrong.
        """
        from ..cognition import supervisor

        observation = supervisor.Observation(
            objective=str(state.get("objective", "")),
            expensive_calls_made=(("repeat", "repeat")
                                  if state.get("repeated_call") else ()),
            seconds_left=state.get("seconds_left"),
            expensive_calls_left=state.get("expensive_calls_left"),
            contradictions=int(state.get("contradictions") or 0),
            primary_sources=int(state.get("primary_sources") or 0),
            sources_seen=int(state.get("sources_seen") or 0))
        directive = supervisor.decide(observation, job_id="rule")
        return directive.intervention, 1.0, {}

    def _tool_risk_class(self, question, state, context):
        from ..cognition import risk

        tool = str(state.get("tool", ""))
        if not tool:
            raise DecisionError("tool.risk_class needs the tool it is asking about")
        return risk.classify(tool), 1.0, {}
