"""`LLMDecisionModel`: a language model selecting among candidates the code produced.

`DOC 18 §8.3` is the whole design:

    parser / regex / NER → candidates
    Jev → select candidate
    code → copy exact value

So this adapter never asks for a value. It asks which of a closed list, parses the
reply back onto that list, and refuses anything else — the exact value is copied by
`base.evaluate` from the option the caller supplied, never from the model's text.

WHY IT TAKES AN INJECTED CALLABLE

`DOC 18 §5`: *la lógica de negocio nunca debe importar directamente `typesafe-sdk`
fuera del adapter.* The same reasoning applies to the provider client this repository
already has: it lives inside `brain.py`, an 8 700-line module, and importing it here
would couple the decision contract to the answer path and invite a cycle. So the model
takes `ask(prompt) -> str` and refuses to run without one.

That also makes it testable with no key and no money, which is how F6 tested the web
tools with no Brave key. `tests/test_decision_models.py` drives it with a double.

WHAT ITS CONFIDENCE IS, AND IS NOT

Self-reported, and therefore **uncalibrated until a benchmark says otherwise** —
`DOC 18 §10` is explicit that the number matters less than knowing when it is wrong.
It is not deterministic, so `calibration.report` will accept it; there is no labelled
set to run yet, and none is invented here.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping, Optional

from .base import BaseDecisionModel
from .policies import policy
from .schemas import DecisionError, Question

Ask = Callable[[str], str]


class LLMDecisionModel(BaseDecisionModel):
    """A DecisionModel backed by whatever callable the caller injects."""

    name = "platform_llm"
    deterministic = False
    provider = "llm"

    def __init__(self, ask: Optional[Ask] = None, *, version: str = "unpinned") -> None:
        self._ask = ask
        # `DOC 18 §11`: *no aceptar `jev-latest` en benchmark oficial.* The default
        # says out loud that it is unpinned, so a benchmark run carrying it is
        # self-evidently not an official one.
        self.version = version

    def answer_one(self, question: Question, state: Mapping[str, Any],
                   context: Mapping[str, Any]) -> tuple[Any, float, Mapping[str, float]]:
        if self._ask is None:
            raise DecisionError(
                "LLMDecisionModel has no provider callable. It is constructed with "
                "one on purpose — `DOC 18 §5` keeps the vendor inside the adapter, "
                "and reaching into `brain` from here would couple the decision "
                "contract to the answer path.")
        rule = policy(question.decision_id)
        reply = self._ask(_prompt(question, state, rule.allowed_options))
        return _parse(reply, question)


def _prompt(question: Question, state: Mapping[str, Any],
            allowed: tuple[str, ...]) -> str:
    """The projected state and the closed option list. Nothing else.

    The state is already projected by the caller — `DOC 18 §14` makes that the privacy
    boundary and `base.evaluate` checks the policy's forbidden features before this is
    ever reached.
    """
    lines = [
        "Answer with JSON only: {\"value\": ..., \"confidence\": 0.0-1.0}.",
        f"Decision: {question.decision_id}",
    ]
    if question.prompt:
        lines.append(f"Question: {question.prompt}")
    if question.kind == "choice":
        lines.append(f"Choose exactly one of: {list(question.options)}")
    elif question.kind == "boolean":
        lines.append("Answer true or false.")
    else:
        lines.append(f"Answer a number in [{question.low}, {question.high}].")
    if allowed:
        lines.append(f"The policy permits only: {list(allowed)}")
    lines.append(f"State: {json.dumps(dict(state), sort_keys=True, default=str)}")
    return "\n".join(lines)


def _parse(reply: str, question: Question) -> tuple[Any, float, Mapping[str, float]]:
    """Read the value back ONTO the candidate list, never out of the text.

    A model that replies with prose, a fourth option or a confidence outside [0, 1] is
    refused. `DOC 18 §8.3` forbids open-ended generation, and accepting a near-miss
    here is how "select a candidate" quietly becomes "generate a value".
    """
    blob = re.search(r"\{.*\}", reply or "", re.S)
    if not blob:
        raise DecisionError(
            f"{question.decision_id}: the provider replied with no JSON object. "
            f"Got {reply[:120]!r}")
    try:
        payload = json.loads(blob.group(0))
    except json.JSONDecodeError as exc:
        raise DecisionError(f"{question.decision_id}: unparseable reply ({exc})") from exc
    if "value" not in payload:
        raise DecisionError(f"{question.decision_id}: the reply carries no `value`")

    value = payload["value"]
    if question.kind == "boolean" and isinstance(value, str):
        # The one coercion, and it is total: a boolean question has exactly two
        # answers, so mapping the two words onto them adds no interpretation.
        lowered = value.strip().lower()
        if lowered not in ("true", "false"):
            raise DecisionError(
                f"{question.decision_id}: {value!r} is not true or false")
        value = lowered == "true"
    question.validate_value(value)

    confidence = payload.get("confidence", 0.0)
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise DecisionError(f"{question.decision_id}: confidence is not a number")
    if not 0.0 <= float(confidence) <= 1.0:
        raise DecisionError(
            f"{question.decision_id}: confidence {confidence} is not a probability")
    return value, float(confidence), {}
