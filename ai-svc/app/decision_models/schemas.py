"""The question and answer types of `DOC 18 §5`, and the fields they deliberately lack.

THE ONE RULE THIS FILE ENFORCES STRUCTURALLY

`DOC 18 §8.5`: *una respuesta de Jev no crea una EvidenceRef factual por sí misma.* At
most it produces decision metadata, a classifier output, a routing rationale or a
quality signal — and the factual evidence keeps coming from Brain A/B/C and authorised
tools.

That is a prohibition, and this programme has learned to build the type that makes a
prohibition impossible rather than the check that enforces it — F8's `Experience` has
no value or lane, F10's `Directive` has no owner or scope. So `DecisionAnswer` carries
**no lane, no evidence refs, no unit, no coordinate and no source**. A decision answer
cannot be mistaken for a measurement because it has nowhere to put one.

`value` is the one field that could be misread, and it cannot be: for a
`ChoiceQuestion` it is one of the options the *caller* declared, for a `BooleanQuestion`
it is a bool, and for a `ScoreQuestion` it is a number on a scale the caller declared.
In every case the decision selects among candidates the code produced, which is
`DOC 18 §8.3`'s pattern exactly — *parser → candidates; Jev → selects; code → copies
the exact value.*
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence, Union


class DecisionError(ValueError):
    """A refused question, answer or batch, with the reason named."""


@dataclass(frozen=True)
class ChoiceQuestion:
    """Pick one of a closed set the caller supplies.

    The options are the caller's, never the model's. `DOC 18 §8.3` forbids open-ended
    generation, and a question whose options came from the thing answering it would be
    exactly that with extra steps.
    """

    decision_id: str
    options: tuple[str, ...]
    prompt: str = ""

    def __post_init__(self) -> None:
        _require_id(self.decision_id)
        if len(self.options) < 2:
            raise DecisionError(
                f"{self.decision_id}: a choice with fewer than two options is not a "
                "decision, it is a constant")
        if len(set(self.options)) != len(self.options):
            raise DecisionError(f"{self.decision_id}: duplicate options")

    @property
    def kind(self) -> str:
        return "choice"

    def validate_value(self, value: Any) -> None:
        if value not in self.options:
            raise DecisionError(
                f"{self.decision_id}: {value!r} is not one of {list(self.options)}. "
                "`DOC 18 §8.3`: the model selects a candidate, it does not invent one.")


@dataclass(frozen=True)
class BooleanQuestion:
    """Yes or no. `DOC 18 §1` calls this the provider's own primitive."""

    decision_id: str
    prompt: str = ""

    def __post_init__(self) -> None:
        _require_id(self.decision_id)

    @property
    def kind(self) -> str:
        return "boolean"

    def validate_value(self, value: Any) -> None:
        if not isinstance(value, bool):
            raise DecisionError(
                f"{self.decision_id}: a boolean question was answered with "
                f"{type(value).__name__}")


@dataclass(frozen=True)
class ScoreQuestion:
    """A number on a declared scale, and the scale is the caller's.

    Deliberately not free-form: `DOC 18 §8.1` keeps arithmetic, ratios, dates, counts,
    threshold maths and KPIs in code. A score here is a *judgement* on a bounded scale
    — how relevant, how risky — never a computed quantity.
    """

    decision_id: str
    low: float = 0.0
    high: float = 1.0
    prompt: str = ""

    def __post_init__(self) -> None:
        _require_id(self.decision_id)
        if not self.high > self.low:
            raise DecisionError(f"{self.decision_id}: empty scale")

    @property
    def kind(self) -> str:
        return "score"

    def validate_value(self, value: Any) -> None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DecisionError(f"{self.decision_id}: a score must be a number")
        if not self.low <= float(value) <= self.high:
            raise DecisionError(
                f"{self.decision_id}: {value} is outside [{self.low}, {self.high}]")


Question = Union[ChoiceQuestion, BooleanQuestion, ScoreQuestion]


@dataclass(frozen=True)
class DecisionAnswer:
    """`DOC 18 §5`'s answer, and everything it is not.

    No `lane`, no `evidence_refs`, no `unit`, no `coordinate`, no `source`. Asserted
    absent by `tests/test_decision_models.py`, because `DOC 18 §8.5` is the invariant
    this type exists to make unbreakable.
    """

    decision_id: str
    value: Any
    confidence: float
    model: str
    model_version: str
    policy_version: str
    #: Per-option probabilities when the model produces them. A deterministic rule has
    #: none, and says so with an empty mapping rather than a fabricated 1.0/0.0 split.
    probabilities: Mapping[str, float] = field(default_factory=dict)
    latency_ms: float = 0.0
    request_id: str = ""

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise DecisionError(
                f"{self.decision_id}: confidence {self.confidence} is not a "
                "probability")
        if self.probabilities:
            total = sum(self.probabilities.values())
            if not 0.98 <= total <= 1.02:
                raise DecisionError(
                    f"{self.decision_id}: probabilities sum to {total:.3f}. A "
                    "distribution that does not sum to one cannot be calibrated, and "
                    "`DOC 18 §10` makes calibration the measurement that matters.")


@dataclass(frozen=True)
class DecisionBatch:
    """`DOC 18 §5`'s batch. The hashes are what make a replay honest.

    `state_hash` and `questions_hash` let a later run prove it asked the same thing of
    the same state — `DOC 18 §11` refuses `jev-latest` in an official benchmark for the
    same reason, and a batch with no identity is a benchmark result nobody can
    reproduce.
    """

    answers: tuple[DecisionAnswer, ...]
    state_hash: str
    questions_hash: str
    provider: str
    usage: Mapping[str, Any] = field(default_factory=dict)

    def by_id(self, decision_id: str) -> Optional[DecisionAnswer]:
        for answer in self.answers:
            if answer.decision_id == decision_id:
                return answer
        return None


def _require_id(decision_id: str) -> None:
    if not (decision_id or "").strip():
        raise DecisionError("a question with no decision_id cannot be gated, logged "
                            "or benchmarked — `DOC 18 §6` keys the policy on it")


def state_hash(state: Mapping[str, Any]) -> str:
    """A stable digest of the projected state a decision was asked about.

    Sorted and JSON-encoded so two runs with the same state agree, and truncated
    because this identifies a replay rather than securing anything.
    """
    blob = json.dumps(state, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def questions_hash(questions: Sequence[Question]) -> str:
    parts = []
    for q in questions:
        options = getattr(q, "options", ())
        parts.append(f"{q.decision_id}:{q.kind}:{','.join(options)}")
    return hashlib.sha256("|".join(sorted(parts)).encode()).hexdigest()[:16]
