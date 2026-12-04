"""`DOC 18 §14`: the state projector — the privacy boundary, not a tidy-up.

WHY A WHITELIST, WHEN A FORBIDDEN LIST ALREADY EXISTED

`base._check_projection` has refused a forbidden feature since J0, and it is a
**blacklist keyed on names**. `DOC 18 §14` asks for something stronger and
different: *cada Decision Policy define un `state projector` que construye sólo la
información relevante*. Only. That is a whitelist, and the two fail in opposite
directions — a blacklist lets through every key nobody thought to forbid, which is
every key a future caller invents.

The whitelist is `required_features`, and what makes it sufficient rather than
hopeful is a property that is checked: the features a rule reads are a **subset** of
what its policy declares, for every policy, proved by running each rule twice — once
on a full state and once on the projection — and requiring the same answer
(`tests/test_projection.py`). A rule that grows a read without growing its policy
turns that red, which is the only thing that keeps a whitelist honest as code moves.

It is a subset and not an equality, and the gap is deliberate. Seven policies declare
exactly what their rule reads. J3's five declare more, because a decision model needs
what a rule does not: `research.deep_read`'s rule never looks at `source_title`, and a
model asked *worth deep reading?* obviously does. `required_features` is what the
**decision** needs, not what today's cheapest answerer happens to consult.

WHAT SURVIVES THE WHITELIST AND STILL MUST NOT TRAVEL

`DOC 18 §19` lists five: secrets, raw credentials, data that is not needed, PII not
required for the decision, and whole workbook payloads where a minimal
representation serves. The whitelist answers *not needed* and *not required* by
construction. The other three are **value-level**, and no name-keyed check can see
them: `{"question": "my api_key= is xxxxxxxx"}` satisfies every list in `§6`, and
catching it is criterion 10 of `§24` — *sensitive-state projector probado*.

So the values that survive are scanned with the detectors `cognition.experience`
already has, rather than a second copy of the same regexes: `content_refusals` is
tested, and two detectors for one hazard drift apart on the first fix. Only the two
classes `§19` names are selected out of its eight. A PHPP quantity is not a privacy
hazard, and stripping one would break a legitimate decision while looking careful.

A REFUSAL, NOT A REDACTION

A silent redaction changes the decision and reports success. If a **required**
feature carries a credential then the caller has a defect upstream, and the honest
outcome is that the decision does not happen: `DOC 18 §3`'s System 0 wins, and a
decision not taken is always safer than one taken on state that should not exist.

NO INVENTED SIZE CAP

`§19`'s *workbook payloads completos* wants a ceiling, and neither request contract
provides a maximum to derive one from. Inventing a number here would be the fourth
refusal of the programme turned into a guess. The fixture sweep is pinned as a
regression measurement, and `BaseDecisionModel.evaluate` records the actual projected
character count per decision in `DecisionBatch.usage`. This makes real payload sizes
observable without pretending that a test fixture is a runtime cap.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .policies import DecisionPolicy
from .schemas import DecisionError, state_hash


class ProjectionRefused(DecisionError):
    """Sensitive state reached the projector.

    A `DecisionError` on purpose: `shadow.shadow_turn` already treats that class as
    *a defect in the caller which must still not reach the turn*, so a refusal here
    inherits the property that matters most — it cannot break the answer.
    """


#: Features whose content originates in a document or on the web. `DOC 18 §19`:
#: *state procedente de web/documentos continúa framed/untrusted*, and `§8` adds that
#: a risk signal from the model is not a defence. Nothing is stripped for being on
#: this list; it travels with the projection so a caller that renders state into a
#: prompt knows which parts are not the platform's own words.
#:
#: **Every name here must be some policy's required feature**, and a test says so.
#: The first version also listed `source_snippet` and `candidate_text`: the first
#: belongs to no policy at all and was therefore inert, and the second is a user's own
#: memory block rather than `§19`'s *web/documentos* — its hazard is PII, which
#: `project` already refuses. A safety list containing names nothing can match is the
#: hidden-vocabulary failure this programme has paid for four times, arriving early.
UNTRUSTED_FEATURES: frozenset[str] = frozenset({
    "passage_text", "source_title",
    # J4. An evidence label is a ref's heading, and for a corpus ref that is
    # literally a document's. `claim_text` is deliberately NOT here: it is the
    # platform's own generated answer rather than `§19`'s *web/documentos*, and
    # widening the word "untrusted" to mean "anything a model wrote" would make
    # the list describe everything and therefore nothing.
    "evidence_label",
})

#: `DOC 18 §7.13`'s never-drop list, which System 0 owns. These five are not
#: *weighted highly* by context selection — they are **not offered to it at all**,
#: which is why `context.keep_class` has no `must_keep` option. A model that can
#: return `must_keep` is a model that can also fail to, and the failure mode is an
#: answer that dropped the evidence ref it cites.
NEVER_DROP: tuple[str, ...] = (
    "cited_evidence_ref",
    "pending_contract_requirement",
    "active_plan_constraint",
    "security_owner_context",
    "tool_output_a_derivation_needs",
)

#: Which of `cognition.experience.content_refusals`' eight classes `DOC 18 §19`
#: names. Selected by name rather than re-detected, so the regexes have one home.
SENSITIVE_CLASSES: frozenset[str] = frozenset({"credential", "client_pii"})


@dataclass(frozen=True)
class ContextCandidate:
    """One item context selection could carry, and whether System 0 already claimed it.

    `kind` is empty for ordinary content and a `NEVER_DROP` name otherwise. The
    default is *droppable*, which is the safe default for the opposite reason to
    usual: an item wrongly marked never-drop only costs budget, while an item
    silently treated as never-drop would make the never-drop list unfalsifiable.
    """

    source: str
    text: str
    kind: str = ""

    def __post_init__(self) -> None:
        if self.kind and self.kind not in NEVER_DROP:
            raise DecisionError(
                f"{self.kind!r} is not one of `DOC 18 §7.13`'s never-drop classes "
                f"{list(NEVER_DROP)}. An unrecognised kind would be treated as "
                "ordinary content, which is the one mistake this field exists to "
                "prevent.")


def is_never_drop(candidate: ContextCandidate) -> bool:
    return candidate.kind in NEVER_DROP


def droppable(candidates: Iterable[ContextCandidate]) -> tuple[ContextCandidate, ...]:
    """The space a decision model is allowed to optimise inside (`DOC 18 §7.13`)."""
    return tuple(c for c in candidates if not is_never_drop(c))


def never_dropped(candidates: Iterable[ContextCandidate]) -> tuple[ContextCandidate, ...]:
    """What System 0 keeps regardless. Returned so a caller can show its cost."""
    return tuple(c for c in candidates if is_never_drop(c))


def _strings(value: Any) -> Iterable[str]:
    """Every **string** inside a projected value, however deeply it is nested.

    Two decisions, and the second one was measured rather than reasoned.

    Nested, because a scan of `.values()` alone misses `{"ctx": {"note": "…"}}` and a
    state is a mapping of whatever the caller built.

    Strings only, because the first version stringified everything and
    `retrieved_at=1_000_000_000.0` — an ordinary Unix timestamp — matched the phone
    detector's *nine to fourteen digits* and refused `research.deep_read` outright.
    A projector that refuses every decision carrying a timestamp is worse than no
    projector, and it would have looked correct: almost nothing else in a decision
    state is a large number. `content_refusals` is a detector for **prose**, and a
    float is not prose. A phone number a person typed is still a string and is still
    caught, which is the case the detector was written for.
    """
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for k, v in value.items():
            if isinstance(k, str):
                yield k
            yield from _strings(v)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from _strings(item)


def sensitive_in(state: Mapping[str, Any]) -> tuple[str, ...]:
    """Which of `DOC 18 §19`'s value-level hazards this state carries.

    Imported inside the function so the decision contract stays importable without
    the cognition package, the same rule `policies._implemented_operators` follows.
    """
    from ..cognition.experience import content_refusals

    found = set(content_refusals(_strings(state))) & SENSITIVE_CLASSES
    return tuple(sorted(found))


def project(rule: DecisionPolicy, state: Mapping[str, Any]) -> dict[str, Any]:
    """Build only what the policy declares it needs, and refuse what must not travel.

    Raises `ProjectionRefused` rather than redacting. See the module docstring.
    """
    projected = {name: state[name] for name in rule.required_features
                 if name in state}
    hazards = sensitive_in(projected)
    if hazards:
        raise ProjectionRefused(
            f"{rule.decision_id}: the projected state carries {list(hazards)}. "
            "`DOC 18 §19` says the projector eliminates secrets and PII, and a "
            "**required** feature carrying one is a defect upstream — so the "
            "decision does not happen. Redacting it would change the decision and "
            "report success.")
    return projected


def projection_hash(rule: DecisionPolicy, state: Mapping[str, Any]) -> str:
    """`DOC 18 §14`: *el hash del estado proyectado se persiste para auditoría*.

    The projected state, deliberately — hashing the raw one would record that two
    runs saw different inputs when the model was shown the same thing, which is the
    opposite of what an audit hash is for.
    """
    return state_hash(project(rule, state))


def projected_chars(rule: DecisionPolicy, state: Mapping[str, Any]) -> int:
    """How much state this decision actually sends. Measured, never capped here.

    Serialised rather than summed over `_strings`, which counts only text: a
    workbook payload arriving as a dict of floats is exactly the thing `DOC 18 §19`
    is worried about, and a text-only measure would report it as zero.
    """
    import json

    return len(json.dumps(project(rule, state), default=str, sort_keys=True))


def untrusted_in(rule: DecisionPolicy) -> tuple[str, ...]:
    """Which of a policy's features carry text Platform did not write."""
    return tuple(f for f in rule.required_features if f in UNTRUSTED_FEATURES)
