"""J2's three low-risk decisions: the shape of each, and the rule behind it.

`DOC 18 §13` J2 names four — read-only agent routing, model tier, tool shortlist and
research source priority. Three are here. The fourth is not, and its absence is a
finding rather than an omission: source priority is keyed on `trust_tier`, which
`DOC 06 §5` makes a **source class and never a score** — two sources of one class have
no preference, so there is no threshold for a model to clear. Making one would mean
inventing the ranking `DOC 06` deliberately refused.

Each of the three had a shape decision, and each is asserted here rather than
described: the tier ladder is two levels and not five, the shortlist is a boolean and
not a choice, and the agent rule refuses rather than guessing.
"""
from __future__ import annotations

import pytest

from app.decision_models import (BooleanQuestion, ChoiceQuestion, DecisionError,
                                 MODEL_TIERS, RuleDecisionModel, policy)
from app.decision_models.rules_adapter import tier_for_round, tool_is_a_candidate


# ── `§7.2` model tier: two levels, because two is what exists ───────────────


def test_the_tier_ladder_is_what_the_platform_can_route_to_and_not_the_vocabulary():
    """`DOC 18 §7.2` prints five levels. **Two of them are reachable here.**

    Declaring five would repeat J0's invented-options mistake, where three of four
    retrieval routes were strings nothing could return. What `brain.py` actually does
    is one split: the loop runs on the fast model and the answering round on
    `PLATFORM_LLM_MODEL_REASONING` — *the written deliverable gets the heavier reasoning
    model*. That split is the rule, so it is the option list.

    Level 0 (*no LLM at all*) is real as a **route** — `planner.route` sends a
    workbook question to deterministic tools — but it is not a model choice, and
    folding it in here would let a model decide to skip the LLM, which is a different
    decision with a different risk class.
    """
    assert MODEL_TIERS == ("cheap_fast", "deep_reasoning")
    assert set(policy("model.tier").allowed_options) == set(MODEL_TIERS)
    reachable = {tier_for_round(kind) for kind in ("answer", "tool", "plan", "")}
    assert reachable == set(MODEL_TIERS), (
        f"tiers nothing routes to: {sorted(set(MODEL_TIERS) - reachable)}")


def test_the_answering_round_is_the_one_that_gets_the_reasoning_model():
    assert tier_for_round("answer") == "deep_reasoning"
    for other in ("tool", "plan", "recovery", ""):
        assert tier_for_round(other) == "cheap_fast", other


def test_the_tier_decision_is_priced_medium_and_not_low():
    """`DOC 18 §13` files it under *low-risk routing*; this repository does not.

    `§7.2` says *Jev clasifica; System 0 aplica la política*, and the policy that
    applies it weighs data sensitivity, cost ceiling and capability gates. A tier
    chosen too low on the answering round is a worse deliverable, and retrying does
    not undo what the reader already read — which is not what *reversible* means.
    """
    assert policy("model.tier").risk_class == "medium"
    assert policy("agent.route").risk_class == "low"


# ── `§7.4` agent routing: a lookup, and a refusal where there is no answer ──


def test_the_agent_options_are_f9s_six_derived_from_the_registry():
    from app.cognition import agents

    assert set(policy("agent.route").allowed_options) == set(agents.AGENTS)
    assert len(agents.AGENTS) == 6, (
        "`DOC 15 §3` resolved the five-or-six conflict at six, including Synthesis; "
        "the Evidence Verifier is in the trust plane and not an agent")


@pytest.mark.parametrize("operator,expected", [
    ("READ_CELL", "workbook_intelligence"),
    ("RETRIEVE_STANDARD", "standards"),
    ("SEARCH_WEB", "research"),
])
def test_the_rule_answers_exactly_what_the_registry_answers(operator, expected):
    from app.cognition import agents

    assert agents.agent_for(operator) == expected
    batch = RuleDecisionModel().evaluate(
        {"operator": operator, "admitted_lanes": ()},
        [ChoiceQuestion("agent.route", policy("agent.route").allowed_options)])
    assert batch.answers[0].value == expected


def test_an_operator_no_agent_owns_is_refused_rather_than_guessed():
    """Six live tools map to no operator, and therefore to no agent.

    Naming the nearest-looking specialist would put a **false** `agent` on F2's span,
    and `DOC 08 §4`'s attribute is only worth having if it is never confidently
    wrong. F1 made the same call for `operator` itself and F9 inherited it.
    """
    from app.cognition import agents

    assert agents.agent_for("FILTER") is None, (
        "if a pure operator gained an agent this test needs a different unowned one")
    with pytest.raises(DecisionError) as exc:
        RuleDecisionModel().evaluate(
            {"operator": "FILTER", "admitted_lanes": ()},
            [ChoiceQuestion("agent.route", policy("agent.route").allowed_options)])
    assert "no agent owns" in str(exc.value)


def test_routing_an_obligation_without_naming_the_operator_is_refused():
    with pytest.raises(DecisionError) as exc:
        RuleDecisionModel().evaluate(
            {"operator": "", "admitted_lanes": ()},
            [ChoiceQuestion("agent.route", policy("agent.route").allowed_options)])
    assert "needs the operator" in str(exc.value)


# ── `§7.3` tool shortlist: a boolean per tool, and the filter runs first ────


def test_the_shortlist_is_a_boolean_and_not_a_choice():
    """A shortlist is a SUBSET and `ChoiceQuestion` returns one option.

    Modelling it as a choice would have made the decision the wrong shape — you
    cannot select five tools from a question that answers with one. The provider's
    own fan-out pattern asks one boolean per candidate, which is what this is.
    """
    rule = policy("tool.shortlist")
    assert rule.question_type == "boolean"
    assert rule.allowed_options == ()


def test_the_deterministic_capability_filter_decides_and_the_model_only_narrows():
    """`DOC 18 §7.3`: the capability filter runs **first**.

    The filter that exists is the operator algebra — an obligation names a lane, and
    only the tools of operators that mint it can discharge it. A tool that fails this
    is not a candidate whatever a model says about it, which is the half of `§7.3`
    that keeps `ToolSpec`, cost class and permission gate as authority.
    """
    assert tool_is_a_candidate("read_file", "file_graph") is True
    assert tool_is_a_candidate("read_file", "corpus") is False
    assert tool_is_a_candidate("not_a_tool", "file_graph") is False, (
        "a name that is no tool at all is never a candidate")
    assert tool_is_a_candidate("read_file", "") is True, (
        "with no obligation stated the filter has nothing to filter on")


def test_the_shortlist_rule_needs_the_tool_it_is_asked_about():
    with pytest.raises(DecisionError) as exc:
        RuleDecisionModel().evaluate(
            {"tool": "", "obligation": "file_graph"},
            [BooleanQuestion("tool.shortlist", prompt="?")])
    assert "needs the tool" in str(exc.value)


def test_the_shortlist_answers_the_same_as_the_filter():
    batch = RuleDecisionModel().evaluate(
        {"tool": "read_file", "obligation": "file_graph"},
        [BooleanQuestion("tool.shortlist", prompt="read_file")])
    assert batch.answers[0].value is True
    batch = RuleDecisionModel().evaluate(
        {"tool": "read_file", "obligation": "corpus"},
        [BooleanQuestion("tool.shortlist", prompt="read_file")])
    assert batch.answers[0].value is False


# ── the fourth decision `§13` names, and why it is not here ────────────────


def test_research_source_priority_is_not_a_policy_and_the_reason_is_in_doc_06():
    """`DOC 18 §13` J2 lists it. `DOC 06 §5` makes it impossible as a threshold.

    `trust_tier` is a **source class, never a score** — *jerarquía contextual, no
    score único* — so two sources of one class have no preference and there is
    nothing for a confidence to clear. A policy for it would have to invent the
    ranking `DOC 06` refused, which is the opposite of what this programme does with
    an undecided number.

    Asserted rather than left as prose, so that adding the policy means coming here
    and disagreeing with `DOC 06` on purpose.
    """
    from app.decision_models import POLICIES

    assert not any("source" in p.decision_id for p in POLICIES)
    from app.cognition import research

    assert hasattr(research, "TRUST_TIERS") or hasattr(research, "CLAIM_PREDICATES"), (
        "F6's research module moved; check that trust_tier is still a class rather "
        "than a score before deciding this absence still holds")
