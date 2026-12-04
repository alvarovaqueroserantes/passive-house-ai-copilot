"""`DOC 18 §5`'s contract: Platform depends on an interface, never on a provider.

*Platform no debe depender arquitectónicamente de Jev. Debe depender de una interfaz
propia.* And: *la lógica de negocio nunca debe importar directamente `typesafe-sdk`
fuera del adapter.*

So this module defines `DecisionModel` and nothing else imports a vendor. There is no
`jev_adapter.py` in this package — `DOC 18 §13` puts Jev at J1 and J0 is explicitly
*Jev todavía ausente*, so shipping an empty adapter would be the half-feature this
repository has been bitten by three times. `tests/test_decision_models.py` asserts the
SDK is not installed, the same way F7 asserts Mem0 is not, F12 DSPy, and F14 DoWhy.

WHAT `evaluate` MAY AND MAY NOT DO

It answers questions about a **projected state** — `DOC 18 §14`'s projector is the
privacy boundary, so the state a model sees is a mapping the caller built, never the
turn's objects. It returns a `DecisionBatch` whose hashes identify the replay.

It may not compute (`§8.1`), may not stand in for multi-hop reasoning (`§8.2`), may not
generate open-ended values (`§8.3`), is not a security boundary (`§8.4`) and is not an
authority (`§8.5`). Four of those five are enforced by the types in `schemas.py` and by
`policies.py`; the fifth — security — is enforced by everything that was already there,
which is the point of saying a decision model is not it.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .policies import DecisionPolicy, policy
from .projection import project
from .schemas import (DecisionAnswer, DecisionBatch, DecisionError, Question,
                      questions_hash, state_hash)


@runtime_checkable
class DecisionModel(Protocol):
    """`DOC 18 §5`'s one method, plus the identity every answer has to carry."""

    #: Stable name, logged on every answer and pinned in a benchmark.
    name: str
    #: `DOC 18 §11`: *no aceptar `jev-latest` en benchmark oficial.* A model with a
    #: moving version cannot be a benchmark result.
    version: str
    #: Whether this model computes its answer rather than predicting it. A rule does;
    #: a language model does not. `calibration.py` refuses to calibrate a deterministic
    #: model, because there is no uncertainty to be calibrated against.
    deterministic: bool

    def evaluate(self, state: Mapping[str, Any], questions: Sequence[Question], *,
                 context: Mapping[str, Any] | None = None) -> DecisionBatch:
        ...


class BaseDecisionModel:
    """Shared plumbing: projection, validation, timing and identity.

    Subclasses implement `answer_one`. Everything a `DecisionBatch` needs in order to
    be auditable — the two hashes, the provider, the per-answer policy version and
    request id — is assembled here so an adapter cannot forget it and produce a
    decision nobody can reproduce.
    """

    name: str = "base"
    version: str = "v0"
    deterministic: bool = True
    provider: str = "arx"

    def answer_one(self, question: Question, state: Mapping[str, Any],
                   context: Mapping[str, Any]) -> tuple[Any, float, Mapping[str, float]]:
        """Return `(value, confidence, probabilities)`. Implemented by adapters."""
        raise NotImplementedError

    def answer_group(self, questions: Sequence[Question], state: Mapping[str, Any],
                     context: Mapping[str, Any]
                     ) -> list[tuple[Any, float, Mapping[str, float]]]:
        """Answer questions that SHARE one projected state, in order.

        Default: one `answer_one` per question, so every adapter behaves exactly as it
        did before this hook existed. An adapter whose provider batches — Jev's
        `system_one` takes a mapping of named questions — overrides this to make ONE
        call for the group. That is safe because `evaluate` only ever groups questions
        with an IDENTICAL projection, so the single state the group sends carries
        nothing a question's own policy forbids. The privacy boundary is what defines
        the group, so batching cannot cross it.
        """
        return [self.answer_one(question, state, context) for question in questions]

    def evaluate(self, state: Mapping[str, Any], questions: Sequence[Question], *,
                 context: Mapping[str, Any] | None = None) -> DecisionBatch:
        if not questions:
            raise DecisionError("an empty batch asks nothing")
        ctx = dict(context or {})
        q_list = list(questions)

        # First pass: project each question by its OWN policy. This is the privacy
        # boundary (`DOC 18 §14`) and it runs per question, unchanged — the blacklist
        # in `_check_projection` still runs first and still fails loudly, naming the
        # caller's mistake a whitelist would silently absorb.
        prepared: list[tuple[int, Question, DecisionPolicy, Mapping[str, Any], str]] = []
        projections: dict[str, str] = {}
        projection_sizes: dict[str, int] = {}
        for idx, question in enumerate(q_list):
            rule = policy(question.decision_id)
            _check_projection(rule, state)
            projected = project(rule, state)
            proj_hash = state_hash(projected)
            projections[question.decision_id] = proj_hash
            projection_sizes[question.decision_id] = len(json.dumps(
                projected, default=str, sort_keys=True))
            prepared.append((idx, question, rule, projected, proj_hash))

        # Group by IDENTICAL projection. A provider that batches then sees one shared
        # state per group and never a field another question's policy excluded, so
        # batching cannot widen what any single decision is allowed to see. Questions
        # with distinct projections stay in distinct groups (and distinct calls).
        groups: dict[str, list[tuple[int, Question, DecisionPolicy,
                                     Mapping[str, Any], str]]] = {}
        for item in prepared:
            groups.setdefault(item[4], []).append(item)

        # index -> (value, confidence, probabilities, latency_ms)
        results: dict[int, tuple[Any, float, Mapping[str, float], float]] = {}
        for items in groups.values():
            group_questions = [it[1] for it in items]
            group_state = items[0][3]  # identical across the group by construction
            started = time.perf_counter()
            group_results = self.answer_group(group_questions, group_state, ctx)
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            if len(group_results) != len(group_questions):
                raise DecisionError(
                    f"answer_group returned {len(group_results)} answers for "
                    f"{len(group_questions)} questions — a batched adapter must answer "
                    "every question in the group, in order.")
            for it, res in zip(items, group_results):
                value, confidence, probabilities = res
                results[it[0]] = (value, confidence, probabilities, elapsed_ms)

        # Assemble in the caller's original order, validating each answer at the
        # boundary exactly as before — an out-of-set choice is refused, never logged.
        answers: list[DecisionAnswer] = []
        for idx, question, rule, projected, proj_hash in prepared:
            value, confidence, probabilities, latency_ms = results[idx]
            question.validate_value(value)
            if rule.question_type == "choice" and value not in rule.allowed_options:
                raise DecisionError(
                    f"{question.decision_id}: {value!r} is outside the policy's "
                    f"allowed options {list(rule.allowed_options)}. A model may "
                    "narrow a caller's choice; it may never widen it.")
            answers.append(DecisionAnswer(
                decision_id=question.decision_id, value=value,
                confidence=confidence, model=self.name, model_version=self.version,
                policy_version=rule.version, probabilities=dict(probabilities),
                latency_ms=latency_ms, request_id=uuid.uuid4().hex[:16]))

        usage: dict[str, Any] = {
            "questions": len(q_list), "model": self.name,
            # `DOC 18 §14`'s audit hash, one per decision because a batch can
            # mix policies and each projects the state differently.
            "projection_hashes": projections,
            # J3 measures actual projected payloads at the call boundary;
            # this is telemetry, not a guessed provider limit.
            "projected_chars": projection_sizes}
        # Opt-in provider usage (e.g. Jev token counts), merged only if the subclass
        # exposes it. Counts only — dollar pricing stays in cost.py's audited table.
        collector = getattr(self, "_collect_usage", None)
        if callable(collector):
            usage.update(collector())
        return DecisionBatch(
            answers=tuple(answers), state_hash=state_hash(state),
            questions_hash=questions_hash(q_list), provider=self.provider,
            usage=usage)


def _check_projection(rule: DecisionPolicy, state: Mapping[str, Any]) -> None:
    """`DOC 18 §14`: the projector is the privacy boundary, so it is checked here.

    Both directions, because each is a different failure. A missing required feature
    means the model is being asked to decide without what the policy says it needs — a
    guess wearing a confidence. A present forbidden feature means the projection leaked
    something the policy excluded, and `§24` criterion 10 requires a tested projector
    before anything goes to production.
    """
    missing = [f for f in rule.required_features if f not in state]
    if missing:
        raise DecisionError(
            f"{rule.decision_id}: the state is missing {missing}, which "
            "`DOC 18 §6` declares required. Deciding without it would be a guess "
            "wearing a confidence.")
    leaked = [f for f in rule.forbidden_features if f in state]
    if leaked:
        raise DecisionError(
            f"{rule.decision_id}: the projected state carries {leaked}, which the "
            "policy forbids. `DOC 18 §14`'s projector is the privacy boundary — a "
            "leak here is not a tidiness problem.")
