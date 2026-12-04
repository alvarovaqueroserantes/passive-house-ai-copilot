"""Research missions: the operation `DOC 06 §0` separates from a web lookup.

    *No toda consulta web merece una misión.*

WHAT IS DEPLOYED, AND WHY IT IS NEITHER

`web_research` is a registered tool that starts a job, and the job is a **bounded
same-domain crawl**: a seed URL, breadth-first over links on the same host, capped at
twenty pages, recording observations. It takes a URL.

A mission takes an *objective*. Those are different operations and the existing tool's
parameters cannot express the second one, so this module adds a mission rather than
bending a crawl into one. The crawl keeps working exactly as it does — it is the right
tool for *read this supplier's site* — and `web_search` / `web_open` stay for simple
questions, as `DOC 06 §17` requires.

WHY THE PLANNER IS DETERMINISTIC

Same reason as F3's, and it is not caution. An LLM decomposing an objective into
questions is **unverifiable on the development machine**, so its behaviour would be a
claim rather than a measurement; `DOC 05 §8` names the research question generator as
optimisation target C, which needs a measured predecessor or the comparison has nothing
on its left-hand side; and a mission's question set decides what it spends money on.

WHAT THIS MACHINE CANNOT DO, AND WHAT THAT TURNS OUT TO BE GOOD FOR

Development here has no `BRAVE_SEARCH_API_KEY`, so `web_search.configured_provider()`
returns `None` and every egress refuses `WEB_UNAVAILABLE`. That makes the gold missions
of `DOC 06 §18` machine B's to measure.

It also makes the document's own requirement testable for real rather than with a
double. `DOC 06 §10`: *el usuario puede recibir un resultado útil y explícitamente
incompleto.* A mission that cannot reach a source must report coverage gaps, not raise —
and a mission that cannot search **at all** must refuse to start rather than produce an
empty report wearing a mission's shape.

WHAT IS NOT HERE

Recursive deep research (`DOC 06 §12`) is phase Q5 and needs depth, branch, page, token
and deadline budgets that only a running mission can be tuned against. Brain D's
research heuristics (`§16`) are Q6 and F8. Claim *extraction from prose* needs a model:
this module carries the claim contract and the path into Brain C, and the worker fills
it from whatever the executor produced.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import sqlite_store
from ..settings import settings

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


class MissionError(ValueError):
    """A refused mission, with the reason named."""


# ── the prescribed vocabularies ──────────────────────────────────────────────

#: `DOC 06 §4`'s eight sub-question classes, verbatim.
QUESTION_CLASSES: tuple[str, ...] = (
    "DISCOVERY", "SPECIFICATION", "AUTHORITY", "AVAILABILITY", "COMPATIBILITY",
    "PRICE_OR_COMMERCIAL", "COUNTEREVIDENCE", "FRESHNESS",
)

#: The four gold mission kinds of `DOC 06 §18`. A kind is not decoration: it decides
#: the question set, and therefore what the mission spends.
MISSION_KINDS: tuple[str, ...] = ("supplier", "regulation", "product", "technical")

#: `DOC 06 §9`'s six cross-validation states. The third relation axis of
#: `docs/cognitive-contracts.md §9` — the validation status of a claim, which is not
#: the fact-to-fact relation kind and not a semantic judgement.
CROSS_VALIDATION_STATES: tuple[str, ...] = (
    "SUPPORTED_BY_ONE_SOURCE", "CORROBORATED", "CONTRADICTED", "STALE",
    "PRIMARY_SOURCE_AVAILABLE", "SECONDARY_ONLY",
)

#: `DOC 06 §10`'s three marks, which the document writes as `[✓] [?] [✗]`.
COVERAGE_STATES: tuple[str, ...] = ("met", "partial", "missing")

#: `DOC 06 §6`: a retriever either returned the content or it did not, and
#: **`full` is never inferred from a snippet's length**. That sentence is in the
#: document because the inference is the cheap mistake: a long snippet reads like a
#: page and a claim drawn from it cites text nobody fetched.
CONTENT_STATES: tuple[str, ...] = ("snippet", "full", "unavailable")

#: `DOC 06 §15`: freshness **by class**, and explicitly *no universal TTL*. The values
#: are the document's own descriptions turned into days, with the two it defines by
#: event rather than by age carrying `None` — a standard does not go stale on a
#: schedule, it goes stale when a new version is published.
FRESHNESS_DAYS: dict[str, Optional[int]] = {
    "standard": None,          # version/event driven
    "product_spec": 365,       # medium
    "availability": 30,        # short
    "pricing": 30,             # short
    "company_contact": 365,    # medium
    "scientific_paper": None,  # publication version
}

#: Which freshness class a question class answers in. `AVAILABILITY` and
#: `PRICE_OR_COMMERCIAL` are the short-lived ones, and `AUTHORITY` is event-driven
#: because it is a certification or a standard.
_FRESHNESS_OF_QUESTION: dict[str, str] = {
    "DISCOVERY": "product_spec",
    "SPECIFICATION": "product_spec",
    "AUTHORITY": "standard",
    "AVAILABILITY": "availability",
    "COMPATIBILITY": "product_spec",
    "PRICE_OR_COMMERCIAL": "pricing",
    "COUNTEREVIDENCE": "product_spec",
    "FRESHNESS": "availability",
}

#: Mission states. `partial` is a terminal state and a deliberate one: `DOC 06 §10`
#: says a mission ends on its coverage contract, so a mission that ran its questions
#: and did not meet coverage is *finished and incomplete*, which is a different thing
#: from failed.
MISSION_STATES: tuple[str, ...] = ("planned", "running", "complete", "partial", "failed")


def freshness_class(question_class: str) -> str:
    if question_class not in QUESTION_CLASSES:
        raise MissionError(f"{question_class!r} is not a question class")
    return _FRESHNESS_OF_QUESTION[question_class]


def is_stale(*, retrieved_at: float, question_class: str,
             now: Optional[float] = None,
             freshness_days: Optional[int] = None) -> bool:
    """Whether a finding is too old for the question it answers.

    `freshness_days` from a mission's completion contract overrides the class, because
    `DOC 06 §1` lets a mission state its own. A class with `None` and no override is
    never stale by age: that is the event-driven case, and guessing a TTL for a
    standard would mark a current criterion stale on its first birthday.
    """
    limit = freshness_days if freshness_days is not None else \
        FRESHNESS_DAYS[freshness_class(question_class)]
    if limit is None:
        return False
    return ((time.time() if now is None else now) - retrieved_at) > limit * 86400.0


# ── the contracts ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Question:
    """One sub-question of a mission (`DOC 06 §4`)."""

    id: str
    klass: str
    text: str
    #: What the mission must hold for this question to count as covered. A question
    #: with no requirement cannot be covered or uncovered, which makes the coverage
    #: contract decorative.
    requires_primary_source: bool = False
    optional: bool = False
    #: What counts as an answer: a **source** or a **claim**.
    #:
    #: `DOC 06 §10`'s own checklist has `[✓] product discovered` beside
    #: `[✓] relevant property extracted`, and those are not the same kind of answer.
    #: *Which suppliers offer this* is answered by finding them; *what does the
    #: datasheet declare* is answered only by a value with a unit and a quote.
    #:
    #: The distinction is also what makes a mission useful before claim extraction
    #: exists. Extraction from prose needs a model — it is `EXTRACT_CLAIMS`, and
    #: `DOC 05 §2` names `ClaimExtractor` as one of the nine LM modules — so a worker
    #: without one can still discover, and must still report the specification
    #: questions as open. That is `DOC 06 §10`'s *útil y explícitamente incompleto*
    #: rather than a mission that reports nothing because it cannot report everything.
    satisfied_by: str = "claims"


@dataclass(frozen=True)
class Mission:
    """`DOC 06 §1`'s contract, as a type."""

    id: str
    objective: str
    kind: str
    owner: str
    questions: tuple[Question, ...]
    project_id: Optional[str] = None
    geography: str = ""
    # constraints
    certification_required: bool = False
    max_sources: int = 30
    allowed_domains: tuple[str, ...] = ()
    # completion
    min_independent_sources: int = 2
    contradiction_check: bool = True
    freshness_days: Optional[int] = None
    state: str = "planned"
    created_at: float = 0.0

    @property
    def required_questions(self) -> tuple[Question, ...]:
        return tuple(q for q in self.questions if not q.optional)


@dataclass(frozen=True)
class SearchResult:
    """`DOC 06 §6`'s acquisition contract.

    `content_state` and `requires_fetch` are the whole point, and the deployed
    `web_search.WebResult` has neither: it carries a snippet and nothing that says
    whether the page behind it was ever read. So a caller wanting to quote could only
    look at the snippet's length, which is the inference `DOC 06 §6` forbids in as many
    words.
    """

    url: str
    title: str
    snippet: str
    provider: str
    retrieved_at: float
    content_state: str = "snippet"
    content_hash: Optional[str] = None
    #: The fetched body, and it may only be set when `content_state == "full"`.
    content: Optional[str] = None

    def __post_init__(self) -> None:
        if self.content_state not in CONTENT_STATES:
            raise MissionError(
                f"{self.content_state!r} is not a content state; the set is "
                f"{list(CONTENT_STATES)}")
        if self.content_state == "full" and not self.content:
            raise MissionError(
                "content_state='full' with no content. `DOC 06 §6` exists because a "
                "long snippet reads like a page: a claim drawn from one would cite "
                "text nobody fetched.")
        if self.content_state != "full" and self.content:
            raise MissionError(
                f"content_state={self.content_state!r} carries content — say `full`")

    @property
    def requires_fetch(self) -> bool:
        return self.content_state != "full"

    @property
    def quotable(self) -> bool:
        """Whether a claim may quote from this at all."""
        return self.content_state == "full"


def result_from_provider(row: Any, *, provider: str,
                         retrieved_at: Optional[float] = None) -> SearchResult:
    """Turn a `web_search.WebResult` into an acquisition record.

    **Always `snippet`.** A provider returns a snippet; a snippet is not a page,
    however long it is. Promoting one requires `open_web_url` and the hash of what came
    back, which is `fetched()`.
    """
    url = getattr(row, "url", None)
    canonical = getattr(url, "canonical", None) or str(url or "")
    return SearchResult(
        url=canonical, title=str(getattr(row, "title", "") or ""),
        snippet=str(getattr(row, "snippet", "") or ""), provider=provider,
        retrieved_at=time.time() if retrieved_at is None else retrieved_at,
        content_state="snippet", content_hash=getattr(row, "content_hash", None))


def fetched(result: SearchResult, *, content: str, content_hash: str,
            retrieved_at: Optional[float] = None) -> SearchResult:
    """The same source, now actually read. The only way to reach `full`."""
    if not content.strip():
        raise MissionError("an empty body is not a fetched page")
    return SearchResult(
        url=result.url, title=result.title, snippet=result.snippet,
        provider=result.provider,
        retrieved_at=result.retrieved_at if retrieved_at is None else retrieved_at,
        content_state="full", content_hash=content_hash, content=content)


def unavailable(result: SearchResult) -> SearchResult:
    """A source that could not be read. Recorded, because `DOC 06 §10` ends a mission
    on coverage and an unreachable primary source is a gap with a name."""
    return SearchResult(
        url=result.url, title=result.title, snippet=result.snippet,
        provider=result.provider, retrieved_at=result.retrieved_at,
        content_state="unavailable", content_hash=result.content_hash)


@dataclass(frozen=True)
class Claim:
    """`DOC 06 §8`'s candidate claim.

    It enters Brain C as a **candidate, not as approved truth** (`§8`), and its
    lineage is the source episode rather than the mission's summary: `DOC 06 §13` —
    *no citar el resumen de Research Agent cuando existe la fuente primaria
    subyacente.*
    """

    id: str
    question_id: str
    subject: str
    predicate: str
    value: Any
    source_url: str
    retrieved_at: float
    unit: Optional[str] = None
    valid_from: Optional[float] = None
    quote: str = ""
    section: str = ""
    confidence: float = 0.5
    #: One of `DOC 06 §5`'s eight source classes, which is also `temporal`'s
    #: `source_class`. One vocabulary, because two would drift.
    source_class: str = "secondary_article"
    content_hash: Optional[str] = None
    validation: str = "SUPPORTED_BY_ONE_SOURCE"

    def __post_init__(self) -> None:
        if self.validation not in CROSS_VALIDATION_STATES:
            raise MissionError(f"{self.validation!r} is not a validation state")
        if self.quote and not self.content_hash:
            raise MissionError(
                "a quote with no content hash cannot be re-audited after the page "
                "changes, which is the only reason to keep a quote")


@dataclass(frozen=True)
class Finding:
    """A source a question found, with no value extracted from it.

    This is what answers a `satisfied_by="sources"` question, and it is also the
    honest unit of a mission run by a worker with no claim extractor: *these are the
    certified suppliers we found* is a real answer, and it is not a claim about a
    number.
    """

    id: str
    question_id: str
    url: str
    title: str
    snippet: str
    source_class: str
    content_state: str
    retrieved_at: float
    content_hash: Optional[str] = None

    def __post_init__(self) -> None:
        if self.content_state not in CONTENT_STATES:
            raise MissionError(f"{self.content_state!r} is not a content state")


@dataclass(frozen=True)
class CoverageRecord:
    """`DOC 06 §10`, and an open design item `docs/cognitive-contracts.md §15`
    assigned to research.

    The document gives the shape as a checklist with three marks and one rule: *la
    investigación termina por coverage contract, no sólo por número de URLs.* So the
    fields are per **question**, the state is one of the three marks, and the reason is
    mandatory for anything that is not `met` — a gap with no reason is a number, and
    the user is owed the sentence.
    """

    question_id: str
    klass: str
    state: str
    reason: str = ""
    sources: int = 0
    independent_sources: int = 0
    claims: int = 0

    def __post_init__(self) -> None:
        if self.state not in COVERAGE_STATES:
            raise MissionError(f"{self.state!r} is not a coverage state")
        if self.state != "met" and not self.reason:
            raise MissionError(
                f"coverage {self.state!r} for {self.question_id!r} with no reason — "
                "a gap the user cannot read is a gap nobody can act on")

    @property
    def mark(self) -> str:
        """`DOC 06 §10`'s own notation, for a report a person reads."""
        return {"met": "[✓]", "partial": "[?]", "missing": "[✗]"}[self.state]


@dataclass(frozen=True)
class Anchor:
    """What the workbook actually requires, resolved before anything is searched.

    `DOC 06 §3` states the order and then states the anti-pattern in the same breath:

        inspect workbook → resolve actual component / target / dimensions →
        generate research constraints → research external options

        No hacer: user says "better window" → search best windows globally

    So this is a refusal rather than a slogan: `plan` will not produce a supplier or
    product mission without one. The values come from F4's binding layer, so the
    mission's constraints are the user's own file rather than a paraphrase of it.
    """

    concept_id: str
    coordinate: str = ""
    value: Any = None
    unit: str = ""
    #: Where the target number came from. `workbook` means this process read it out of
    #: the user's file; `caller` means somebody passed it in, including a model that
    #: had read it a turn earlier.
    #:
    #: Carried rather than flattened, which is this repository's own doctrine: a
    #: Passive House limit that comes from `toolkit._PH_CRITERIA` rather than from the
    #: workbook is published as `limit_source: "bodye_constant"` and
    #: `limit_exactness: "not_from_workbook"`, and an answer may never flatten that
    #: distinction. A research constraint is the same shape of claim about the file.
    #:
    #: A mission constraint is a search query and never an evidence value, so a
    #: `caller` target is usable — but a mistyped 0.58 for 0.85 finds plausible wrong
    #: suppliers, and the report has to be able to say which it was.
    value_source: str = ""


#: Question classes per mission kind. Deterministic, and the set decides what the
#: mission spends — which is the other reason it is not a model's judgement yet.
_PLAN: dict[str, tuple[tuple[str, str, bool, str], ...]] = {
    # (class, text template, requires_primary_source, satisfied_by)
    "supplier": (
        ("DISCOVERY", "Which suppliers offer {subject} meeting {constraint}?",
         False, "sources"),
        ("AUTHORITY", "Which of them are certified, and by whom?", True, "claims"),
        ("SPECIFICATION", "What does the manufacturer declare for {subject}?",
         True, "claims"),
        ("AVAILABILITY", "Is it available in {geography}?", False, "sources"),
        ("COMPATIBILITY", "Does it fit the assembly the workbook describes?",
         False, "sources"),
        ("COUNTEREVIDENCE", "What independent evidence disputes those claims?",
         False, "sources"),
    ),
    "regulation": (
        ("AUTHORITY", "Which body sets the requirement for {subject}?", True, "claims"),
        ("SPECIFICATION", "What exactly does it require?", True, "claims"),
        ("FRESHNESS", "Which version is current, and since when?", True, "claims"),
        ("COUNTEREVIDENCE", "Is there a superseding or conflicting instrument?",
         False, "sources"),
    ),
    "product": (
        ("DISCOVERY", "Which products satisfy {constraint} for {subject}?",
         False, "sources"),
        ("SPECIFICATION", "What are the declared values, with units?", True, "claims"),
        ("AUTHORITY", "Is the declaration certified or self-declared?", True, "claims"),
        ("COMPATIBILITY", "What are the stated limits of use?", False, "sources"),
        ("PRICE_OR_COMMERCIAL", "What does it cost, and from whom?", False, "sources"),
        ("COUNTEREVIDENCE", "What measured performance disagrees with the datasheet?",
         False, "sources"),
    ),
    "technical": (
        ("SPECIFICATION", "What is the established method or value for {subject}?",
         True, "claims"),
        ("AUTHORITY", "Which standard or publication establishes it?", True, "claims"),
        ("COUNTEREVIDENCE", "What published work disputes it?", False, "sources"),
    ),
}


def plan(*, objective: str, kind: str, owner: str,
         anchors: Iterable[Anchor] = (), project_id: Optional[str] = None,
         geography: str = "", certification_required: bool = False,
         max_sources: int = 30, allowed_domains: Iterable[str] = (),
         min_independent_sources: int = 2, contradiction_check: bool = True,
         freshness_days: Optional[int] = None,
         high_impact: bool = False) -> Mission:
    """Decompose an objective into the mission `DOC 06 §1` describes.

    Two refusals, both from the document:

      * **workbook-first** (`§3`) — a `supplier` or `product` mission with no anchor is
        the *"search best windows globally"* anti-pattern, and it is refused here
        rather than producing a plausible mission that answers the wrong question;
      * **counterevidence** (`§4`) — a high-impact mission must carry at least one
        `COUNTEREVIDENCE` question, and it is non-optional so coverage counts it. A
        mission that only looks for agreement finds it.
    """
    if kind not in MISSION_KINDS:
        raise MissionError(f"{kind!r} is not a mission kind; the set is "
                           f"{list(MISSION_KINDS)}")
    if not objective.strip():
        raise MissionError("a mission with no objective cannot be planned")
    if not owner:
        raise MissionError("a mission with no owner cannot be scoped")
    anchor_list = tuple(anchors)
    if kind in ("supplier", "product"):
        if not anchor_list:
            raise MissionError(
                f"a {kind} mission needs at least one workbook anchor. `DOC 06 §3`: "
                "resolve the component, target and dimensions the file actually "
                "states before searching — otherwise this is 'find better windows' "
                "with no idea what the project needs.")
        if not any(a.coordinate for a in anchor_list):
            raise MissionError(
                f"a {kind} mission needs an anchor with a workbook coordinate. A "
                "concept name with no address is the paraphrase `DOC 06 §3` warns "
                "about: it names the component without saying what the file requires "
                "of it.")
    for a in anchor_list:
        if a.value is not None and a.value_source not in ("workbook", "caller"):
            raise MissionError(
                f"a target of {a.value!r} needs a value source of 'workbook' or "
                f"'caller', not {a.value_source!r} — a number whose origin nobody "
                "recorded is a number nobody can check")
        if a.value is None and a.value_source:
            raise MissionError(
                f"{a.concept_id} has no value, so {a.value_source!r} is a source for "
                "nothing")
    if min_independent_sources < 1:
        raise MissionError("a claim needs at least one source")

    subject = _subject_text(anchor_list) or objective.strip()
    constraint = _constraint_text(anchor_list)
    mission_id = f"rm_{uuid.uuid4().hex[:16]}"
    questions: list[Question] = []
    for index, (klass, template, primary, satisfied) in enumerate(_PLAN[kind]):
        text = template.format(
            subject=subject, constraint=constraint,
            geography=geography or "the project's region")
        questions.append(Question(
            id=f"{mission_id}_q{index}", klass=klass, text=text,
            requires_primary_source=primary, satisfied_by=satisfied,
            # Availability and price are optional for coverage: a mission can be
            # useful without them, and `DOC 06 §10` wants a useful incomplete result
            # rather than a mission that never finishes.
            optional=klass in ("AVAILABILITY", "PRICE_OR_COMMERCIAL")))

    if high_impact and not any(q.klass == "COUNTEREVIDENCE" for q in questions):
        raise MissionError(
            f"a high-impact {kind} mission has no COUNTEREVIDENCE question — "
            "`DOC 06 §4` requires one, and _PLAN is where to add it")

    return Mission(
        id=mission_id, objective=objective.strip(), kind=kind, owner=owner,
        questions=tuple(questions), project_id=project_id, geography=geography,
        certification_required=certification_required,
        max_sources=max(1, min(int(max_sources), 200)),
        allowed_domains=tuple(allowed_domains),
        min_independent_sources=int(min_independent_sources),
        contradiction_check=bool(contradiction_check),
        freshness_days=freshness_days, state="planned", created_at=time.time())


def _subject_text(anchors: tuple[Anchor, ...]) -> str:
    """The anchor's concept in the words a person uses, via F4's registry.

    `phpp.windows` is an identifier, and a search query built out of identifiers finds
    nothing. The canonical name is already curated in one place, so this reads it
    rather than keeping a second list of readable names beside it.
    """
    if not anchors:
        return ""
    from . import concepts as _concepts
    try:
        return _concepts.get(anchors[0].concept_id).canonical_name
    except _concepts.UnknownConcept:
        return anchors[0].concept_id


def _constraint_text(anchors: tuple[Anchor, ...]) -> str:
    """The workbook's own numbers, as the search constraint.

    A paraphrase would be a second source of truth for what the project requires, and
    the workbook is the first one. Values only: the subject is already in the question,
    and repeating it there reads as a mistake to whoever the query is shown to.
    """
    if not anchors:
        return "the project's stated requirement"
    parts = []
    for a in anchors:
        if a.value is None:
            continue
        parts.append(f"{a.value}{(' ' + a.unit) if a.unit else ''}")
    return ", ".join(parts) or "the project's stated requirement"


# ── cross-validation: `DOC 06 §9`'s six states are three axes ────────────────

#: The eight source classes of `DOC 06 §5`, and which of them are primary **for a
#: specification**. `temporal.prefers` holds the full contextual ordering; this is the
#: one bit cross-validation needs, and it is named rather than derived so that reading
#: it does not require reading the whole precedence table.
PRIMARY_CLASSES = frozenset({
    "manufacturer_primary", "certification_authority", "official_registry",
    "technical_datasheet"})


@dataclass(frozen=True)
class Validation:
    """The cross-validation of one claim, on the three axes it actually has.

    `DOC 06 §9` lists six states as one vocabulary:

        SUPPORTED_BY_ONE_SOURCE · CORROBORATED · CONTRADICTED · STALE ·
        PRIMARY_SOURCE_AVAILABLE · SECONDARY_ONLY

    They are not one axis. The first three answer *do the sources agree*, `STALE`
    answers *is it still current*, and the last two answer *what kind of source said
    it*. A claim can be corroborated, stale and secondary-only at once, and a single
    field would have to drop two of those — so the synthesis `§9` asks for
    (*"la síntesis debe distinguirlos"*) would be distinguishing between values that
    already threw the distinction away. This is the same finding as
    `docs/cognitive-contracts.md §9`'s *four axes, not four synonyms*, one level down.

    `states()` returns exactly the document's names, so nothing downstream has to know
    about the split unless it wants the axes.
    """

    agreement: str
    sourcing: str
    stale: bool = False
    #: Independent sources — distinct content hashes — that say the same thing, and
    #: that say something different. They are **not** exclusive, and the real case is
    #: both at once: a manufacturer and its datasheet agree while a forum disputes
    #: them. `agreement` can only hold one name and picks `CONTRADICTED`, which throws
    #: the corroboration away; these two keep it, so a synthesis can say *corroborated
    #: by two, disputed by one* rather than only *contradicted*.
    corroborating: int = 0
    contradicting: int = 0

    def states(self) -> frozenset[str]:
        out = {self.agreement, self.sourcing}
        if self.stale:
            out.add("STALE")
        return frozenset(out)

    @property
    def primary(self) -> str:
        """One name, for a field that can only hold one. Agreement wins, because a
        contradiction is the thing a reader must not miss."""
        return self.agreement


def classify(claim: Claim, others: Iterable[Claim], *,
             now: Optional[float] = None,
             freshness_days: Optional[int] = None,
             question_class: str = "SPECIFICATION") -> Validation:
    """Cross-validate one claim against the mission's other claims on the same subject.

    Deterministic. Agreement compares values; corroboration counts **distinct content
    hashes**, so the same datasheet behind two URLs is one source — the same rule
    `temporal.independent_sources` uses, because the appearance of corroboration is
    worse than its absence.
    """
    same = [c for c in others
            if c.id != claim.id and c.subject == claim.subject
            and c.predicate == claim.predicate]
    disagreeing = [c for c in same if c.value != claim.value]
    agreeing = [c for c in same if c.value == claim.value]

    agreeing_hashes = {c.content_hash or c.source_url for c in agreeing}
    agreeing_hashes.add(claim.content_hash or claim.source_url)
    corroborating = len(agreeing_hashes)
    contradicting = len({c.content_hash or c.source_url for c in disagreeing})

    if contradicting:
        agreement = "CONTRADICTED"
    elif corroborating >= 2:
        agreement = "CORROBORATED"
    else:
        agreement = "SUPPORTED_BY_ONE_SOURCE"

    classes = {c.source_class for c in same} | {claim.source_class}
    sourcing = ("PRIMARY_SOURCE_AVAILABLE" if classes & PRIMARY_CLASSES
                else "SECONDARY_ONLY")

    return Validation(
        agreement=agreement, sourcing=sourcing,
        corroborating=corroborating, contradicting=contradicting,
        stale=is_stale(retrieved_at=claim.retrieved_at,
                       question_class=question_class, now=now,
                       freshness_days=freshness_days))


# ── coverage: the mission ends here, not at a URL count ─────────────────────

def coverage(mission: Mission, claims: Iterable[Claim] = (), *,
             findings: Iterable[Finding] = (),
             unreachable: Iterable[str] = (),
             now: Optional[float] = None) -> tuple[CoverageRecord, ...]:
    """Per-question coverage (`DOC 06 §10`).

    A question is answered by whichever unit it declares: a `sources` question by the
    sources it found, a `claims` question only by extracted values. Counting claims
    for a discovery question would report a mission that found six certified suppliers
    as having discovered nothing.

    `unreachable` is the URLs a mission tried and could not read. They are the
    difference between *we found nothing* and *we could not look*, and a user is owed
    that distinction — it is also exactly what happens on a machine with no search key.
    """
    claims_by_q: dict[str, list[Claim]] = {}
    for claim in claims:
        claims_by_q.setdefault(claim.question_id, []).append(claim)
    findings_by_q: dict[str, list[Finding]] = {}
    for finding in findings:
        findings_by_q.setdefault(finding.question_id, []).append(finding)
    blocked = list(unreachable)

    records: list[CoverageRecord] = []
    for question in mission.questions:
        mine = claims_by_q.get(question.id, [])
        mine_sources = findings_by_q.get(question.id, [])
        answers: list[Any] = list(mine if question.satisfied_by == "claims"
                                  else mine_sources)
        sources = len({c.source_url for c in mine} | {f.url for f in mine_sources})
        independent = len({a.content_hash or getattr(a, "source_url", None) or a.url
                           for a in answers})

        if not answers:
            if mine_sources and question.satisfied_by == "claims":
                reason = (f"{len(mine_sources)} source(s) found, no value extracted "
                          "from them — extraction is EXTRACT_CLAIMS and needs a model")
            elif blocked:
                reason = f"{len(blocked)} source(s) could not be read"
            else:
                reason = "no source answered this question"
            records.append(CoverageRecord(
                question_id=question.id, klass=question.klass, state="missing",
                reason=reason, sources=sources))
            continue

        mine = list(answers) if question.satisfied_by == "claims" else mine
        problems: list[str] = []
        if question.requires_primary_source and not (
                {a.source_class for a in answers} & PRIMARY_CLASSES):
            problems.append("no primary source, only secondary reporting")
        if independent < mission.min_independent_sources:
            problems.append(
                f"{independent} independent source(s), the contract asks for "
                f"{mission.min_independent_sources}")
        if all(is_stale(retrieved_at=a.retrieved_at, question_class=question.klass,
                        now=now, freshness_days=mission.freshness_days)
               for a in answers):
            problems.append("every answer is older than this question's freshness")
        disputed = sum(1 for a in answers
                       if getattr(a, "validation", None) == "CONTRADICTED")
        if disputed and mission.contradiction_check:
            problems.append(
                f"{disputed} of {len(answers)} answers are disputed by another source "
                "and the conflict is unresolved")

        records.append(CoverageRecord(
            question_id=question.id, klass=question.klass,
            state="partial" if problems else "met",
            reason="; ".join(problems), sources=sources,
            independent_sources=independent, claims=len(answers)))
    return tuple(records)


def outcome(mission: Mission,
            records: Iterable[CoverageRecord]) -> tuple[str, str]:
    """The mission's terminal state and the sentence that explains it.

    `complete` only when every **required** question is met. Anything else is
    `partial`, which is terminal and not a failure: `DOC 06 §10` — *el usuario puede
    recibir un resultado útil y explícitamente incompleto.* A mission that reports
    `complete` over a missing primary source has told the user the opposite of what it
    found.
    """
    required = {q.id for q in mission.required_questions}
    mine = [r for r in records if r.question_id in required]
    if not mine:
        return "failed", "the mission ran no required questions"
    unmet = [r for r in mine if r.state != "met"]
    if not unmet:
        return "complete", f"all {len(mine)} required questions met"
    if len(unmet) == len(mine):
        return "partial", "no required question was met: " + "; ".join(
            f"{r.klass} — {r.reason}" for r in unmet[:3])
    return "partial", (
        f"{len(mine) - len(unmet)} of {len(mine)} required questions met; open: "
        + "; ".join(f"{r.klass} — {r.reason}" for r in unmet[:3]))


# ── the claim predicates, closed on purpose ─────────────────────────────────

#: What a research claim may assert. A closed set, for the reason F5 wrote into
#: `temporal._predicates()`: `DOC 02 §2.2` permits a learned vocabulary layer only
#: after curation, and a claim's predicate comes from extraction — which is a model's
#: judgement. A model coining `HAS_VIBE` would otherwise become stable schema.
#:
#: A claim whose predicate is outside this set is **refused at publication and
#: recorded as a coverage gap**, not dropped silently and not crashed on: the mission
#: found something it cannot express, and that is a finding about the vocabulary.
CLAIM_PREDICATES: tuple[str, ...] = (
    "HAS_DECLARED_VALUE",   # the datasheet says λ = 0.032
    "IS_CERTIFIED_BY",      # BODYE, an EPD body, a national registry
    "IS_AVAILABLE_IN",      # a market or region
    "HAS_PRICE",
    "MANUFACTURED_BY",      # already in `DOC 02 §2.3`
    "SUPERSEDED_BY",        # a standard's newer version
    "DISPUTED_BY",          # what a COUNTEREVIDENCE question found
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_missions (
    id                      TEXT PRIMARY KEY,
    owner                   TEXT NOT NULL,
    project_id              TEXT,
    objective               TEXT NOT NULL,
    kind                    TEXT NOT NULL,
    state                   TEXT NOT NULL,
    geography               TEXT NOT NULL DEFAULT '',
    certification_required  INTEGER NOT NULL DEFAULT 0,
    max_sources             INTEGER NOT NULL,
    allowed_domains_json    TEXT NOT NULL DEFAULT '[]',
    anchors_json            TEXT NOT NULL DEFAULT '[]',
    min_independent_sources INTEGER NOT NULL,
    contradiction_check     INTEGER NOT NULL,
    freshness_days          INTEGER,
    created_at              REAL NOT NULL,
    finished_at             REAL,
    summary                 TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_research_mission_owner
    ON research_missions(owner, project_id, created_at);

CREATE TABLE IF NOT EXISTS research_questions (
    id                      TEXT PRIMARY KEY,
    mission_id              TEXT NOT NULL REFERENCES research_missions(id),
    klass                   TEXT NOT NULL,
    text                    TEXT NOT NULL,
    requires_primary_source INTEGER NOT NULL DEFAULT 0,
    optional                INTEGER NOT NULL DEFAULT 0,
    position                INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_research_question_mission
    ON research_questions(mission_id, position);

CREATE TABLE IF NOT EXISTS research_claims (
    id             TEXT PRIMARY KEY,
    mission_id     TEXT NOT NULL REFERENCES research_missions(id),
    question_id    TEXT NOT NULL REFERENCES research_questions(id),
    subject        TEXT NOT NULL,
    predicate      TEXT NOT NULL,
    value_json     TEXT,
    unit           TEXT,
    valid_from     REAL,
    source_url     TEXT NOT NULL,
    content_hash   TEXT,
    source_class   TEXT NOT NULL,
    quote          TEXT NOT NULL DEFAULT '',
    section        TEXT NOT NULL DEFAULT '',
    confidence     REAL NOT NULL,
    retrieved_at   REAL NOT NULL,
    validation     TEXT NOT NULL,
    brain_c_fact_id TEXT,
    created_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_research_claim_mission
    ON research_claims(mission_id, question_id);

CREATE TABLE IF NOT EXISTS research_findings (
    id            TEXT PRIMARY KEY,
    mission_id    TEXT NOT NULL REFERENCES research_missions(id),
    question_id   TEXT NOT NULL REFERENCES research_questions(id),
    url           TEXT NOT NULL,
    title         TEXT NOT NULL DEFAULT '',
    snippet       TEXT NOT NULL DEFAULT '',
    source_class  TEXT NOT NULL,
    content_state TEXT NOT NULL,
    content_hash  TEXT,
    retrieved_at  REAL NOT NULL,
    created_at    REAL NOT NULL,
    UNIQUE(mission_id, question_id, url)
);
CREATE INDEX IF NOT EXISTS idx_research_finding_mission
    ON research_findings(mission_id, question_id);

CREATE TABLE IF NOT EXISTS research_coverage (
    mission_id          TEXT NOT NULL REFERENCES research_missions(id),
    question_id         TEXT NOT NULL,
    klass               TEXT NOT NULL,
    state               TEXT NOT NULL,
    reason              TEXT NOT NULL DEFAULT '',
    sources             INTEGER NOT NULL DEFAULT 0,
    independent_sources INTEGER NOT NULL DEFAULT 0,
    claims              INTEGER NOT NULL DEFAULT 0,
    recorded_at         REAL NOT NULL,
    PRIMARY KEY (mission_id, question_id)
);
"""


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL",
        # A claim points at a question and a mission; a claim whose question is gone
        # is a claim with no reason for existing.
        foreign_keys=True)
    conn.executescript(_SCHEMA)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def save(mission: Mission, *, anchors: Iterable[Anchor] = ()) -> str:
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO research_missions
               (id, owner, project_id, objective, kind, state, geography,
                certification_required, max_sources, allowed_domains_json,
                anchors_json, min_independent_sources, contradiction_check,
                freshness_days, created_at, finished_at, summary)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
                       (SELECT finished_at FROM research_missions WHERE id = ?),
                       COALESCE((SELECT summary FROM research_missions WHERE id = ?), ''))""",
            (mission.id, mission.owner, mission.project_id, mission.objective,
             mission.kind, mission.state, mission.geography,
             int(mission.certification_required), mission.max_sources,
             json.dumps(list(mission.allowed_domains)),
             json.dumps([{"concept_id": a.concept_id, "coordinate": a.coordinate,
                          "value": a.value, "unit": a.unit,
                          "value_source": a.value_source} for a in anchors],
                        default=str),
             mission.min_independent_sources, int(mission.contradiction_check),
             mission.freshness_days, mission.created_at, mission.id, mission.id))
        for position, question in enumerate(mission.questions):
            conn.execute(
                """INSERT OR REPLACE INTO research_questions
                   (id, mission_id, klass, text, requires_primary_source, optional,
                    position) VALUES (?,?,?,?,?,?,?)""",
                (question.id, mission.id, question.klass, question.text,
                 int(question.requires_primary_source), int(question.optional),
                 position))
        conn.commit()
        return mission.id


def record_claim(mission_id: str, claim: Claim, *,
                 brain_c_fact_id: Optional[str] = None) -> str:
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO research_claims
               (id, mission_id, question_id, subject, predicate, value_json, unit,
                valid_from, source_url, content_hash, source_class, quote, section,
                confidence, retrieved_at, validation, brain_c_fact_id, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (claim.id, mission_id, claim.question_id, claim.subject, claim.predicate,
             json.dumps(claim.value, default=str), claim.unit, claim.valid_from,
             claim.source_url, claim.content_hash, claim.source_class, claim.quote,
             claim.section, claim.confidence, claim.retrieved_at, claim.validation,
             brain_c_fact_id, time.time()))
        conn.commit()
        return claim.id


def record_coverage(mission_id: str,
                    records: Iterable[CoverageRecord]) -> None:
    now = time.time()
    with _lock:
        conn = _connect()
        for r in records:
            conn.execute(
                """INSERT OR REPLACE INTO research_coverage
                   (mission_id, question_id, klass, state, reason, sources,
                    independent_sources, claims, recorded_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (mission_id, r.question_id, r.klass, r.state, r.reason, r.sources,
                 r.independent_sources, r.claims, now))
        conn.commit()


def finish(mission_id: str, *, state: str, summary: str) -> None:
    if state not in MISSION_STATES:
        raise MissionError(f"{state!r} is not a mission state")
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE research_missions SET state = ?, summary = ?, finished_at = ? "
            "WHERE id = ?", (state, summary, time.time(), mission_id))
        conn.commit()


def report(mission_id: str, *, owner: str) -> Optional[dict[str, Any]]:
    """The mission as a reader needs it: state, the reason, coverage marks, claims.

    Owner-scoped, for the reason F5's own test found: a mission id is random hex and
    unguessable is not an authorisation model. A mission report contains somebody's
    project constraints and every URL they looked at.
    """
    if not owner:
        raise MissionError("a mission read with no owner would cross tenants")
    with _lock:
        conn = _connect()
        mission = conn.execute(
            "SELECT * FROM research_missions WHERE id = ? AND owner = ?",
            (mission_id, owner)).fetchone()
        if mission is None:
            return None
        questions = conn.execute(
            "SELECT * FROM research_questions WHERE mission_id = ? ORDER BY position",
            (mission_id,)).fetchall()
        cov = {r["question_id"]: r for r in conn.execute(
            "SELECT * FROM research_coverage WHERE mission_id = ?", (mission_id,))}
        claims = conn.execute(
            "SELECT * FROM research_claims WHERE mission_id = ?", (mission_id,)
        ).fetchall()

    marks = {"met": "[✓]", "partial": "[?]", "missing": "[✗]"}
    return {
        "mission_id": mission_id,
        "objective": mission["objective"],
        "kind": mission["kind"],
        "state": mission["state"],
        "summary": mission["summary"],
        # `DOC 06 §3` in the output: what the file requires, and whether this process
        # read it or somebody passed it in. A reader who cannot tell the difference
        # cannot tell a verified constraint from a typed one.
        "anchors": json.loads(mission["anchors_json"] or "[]"),
        "coverage": [_coverage_view(q, cov.get(q["id"]), marks)
                     for q in questions],
        "claims": [{
            "subject": c["subject"], "predicate": c["predicate"],
            "value": json.loads(c["value_json"]) if c["value_json"] else None,
            "unit": c["unit"], "source_url": c["source_url"],
            "source_class": c["source_class"], "validation": c["validation"],
            # `DOC 06 §13`: the primary source, never this mission's own summary.
            "cite": c["source_url"],
            "brain_c_fact_id": c["brain_c_fact_id"],
        } for c in claims],
    }


def _coverage_view(question: sqlite3.Row, record: Optional[sqlite3.Row],
                   marks: dict[str, str]) -> dict[str, Any]:
    """One coverage line for a reader.

    `record` is `None` until the mission runs, and *not yet run* is a different
    statement from *missing*: the first says nobody looked, the second says looking
    found nothing. A `sqlite3.Row` has no `.get`, which is what made the first version
    of this raise on exactly the path a partial mission takes.
    """
    state = record["state"] if record is not None else "missing"
    return {
        "question": question["text"], "class": question["klass"],
        "optional": bool(question["optional"]), "state": state,
        "mark": marks[state],
        "reason": (record["reason"] if record is not None else "") or (
            "" if record is not None else "not yet run"),
    }


# ── into Brain C, as candidates ─────────────────────────────────────────────

def publish(mission: Mission, claims: Iterable[Claim]) -> tuple[dict[str, Any], ...]:
    """Write each claim into Brain C as a **candidate** (`DOC 06 §8`).

    Never `approved`: the promotion chain is `candidate_external → project_verified →
    approved_global` and `DOC 13 §9` forbids the web becoming an authority on a
    standard. `temporal.promote` moves one step at a time and a person presses it.

    The episode is the **source**, not the mission. `DOC 06 §13`: *no citar el resumen
    de Research Agent cuando existe la fuente primaria subyacente* — so the fact's
    provenance is the page, with the mission id in the episode's metadata for the
    audit trail rather than as the thing being cited.

    A claim whose predicate is outside `CLAIM_PREDICATES` is reported as refused, with
    the predicate named. It is a finding about the vocabulary, not an error to swallow.
    """
    from . import temporal as _temporal

    out: list[dict[str, Any]] = []
    for claim in claims:
        if claim.predicate not in CLAIM_PREDICATES:
            out.append({"claim_id": claim.id, "published": False,
                        "reason": f"predicate {claim.predicate!r} is not in "
                                  f"CLAIM_PREDICATES"})
            continue
        if not claim.content_hash:
            out.append({"claim_id": claim.id, "published": False,
                        "reason": "no content hash, so the claim cannot be "
                                  "re-audited after the page changes"})
            continue
        try:
            episode_id = _temporal.ingest_episode(_temporal.Episode(
                id="", owner=mission.owner, project_id=mission.project_id,
                source_type="web_page", source_uri=claim.source_url,
                content_hash=claim.content_hash, captured_at=claim.retrieved_at,
                valid_from_hint=claim.valid_from,
                source_class=claim.source_class,
                approval_state="candidate_external",
                metadata={"mission_id": mission.id, "question_id": claim.question_id,
                          "quote": claim.quote[:500], "section": claim.section}))
            subject = _temporal.upsert_entity(_temporal.Entity(
                id="", type="Product" if claim.predicate != "IS_CERTIFIED_BY"
                else "Component",
                name=claim.subject, owner=mission.owner, scope="project",
                project_id=mission.project_id))
            result = _temporal.assert_fact(_temporal.Fact(
                id="", subject_entity_id=subject, predicate=claim.predicate,
                object_value=claim.value, unit=claim.unit,
                valid_from=claim.valid_from or claim.retrieved_at,
                observed_at=claim.retrieved_at, source_episode_id=episode_id,
                owner=mission.owner, project_id=mission.project_id, scope="project",
                confidence=claim.confidence, approval_state="candidate_external",
                authority_class=claim.source_class))
            out.append({"claim_id": claim.id, "published": True,
                        "outcome": result.outcome, "fact_id": result.fact_id,
                        "cause": result.cause})
        except _temporal.TemporalError as exc:
            out.append({"claim_id": claim.id, "published": False,
                        "reason": str(exc)})
    return tuple(out)


def record_finding(mission_id: str, finding: Finding) -> str:
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO research_findings
               (id, mission_id, question_id, url, title, snippet, source_class,
                content_state, content_hash, retrieved_at, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (finding.id, mission_id, finding.question_id, finding.url, finding.title,
             finding.snippet[:2000], finding.source_class, finding.content_state,
             finding.content_hash, finding.retrieved_at, time.time()))
        conn.commit()
        return finding.id


def findings_of(mission_id: str, *, owner: str) -> tuple[Finding, ...]:
    if not owner:
        raise MissionError("a read with no owner would cross tenants")
    with _lock:
        conn = _connect()
        rows = conn.execute(
            """SELECT f.* FROM research_findings f
               JOIN research_missions m ON m.id = f.mission_id
               WHERE f.mission_id = ? AND m.owner = ?""",
            (mission_id, owner)).fetchall()
    return tuple(Finding(
        id=r["id"], question_id=r["question_id"], url=r["url"], title=r["title"],
        snippet=r["snippet"], source_class=r["source_class"],
        content_state=r["content_state"], content_hash=r["content_hash"],
        retrieved_at=r["retrieved_at"]) for r in rows)


# ── source classification, and why it is not clever ─────────────────────────

#: Domain suffixes that place a source in a class without reading it. Deliberately
#: tiny: `DOC 06 §5`'s hierarchy is contextual and a hostname is weak evidence of
#: authority, so anything unrecognised is `secondary_article` — the class that cannot
#: satisfy a `requires_primary_source` question. Guessing upwards would let a blog
#: satisfy the question that exists to demand a datasheet.
_DOMAIN_CLASSES: tuple[tuple[str, str], ...] = (
    ("passivehouse.com", "certification_authority"),
    ("passiv.de", "certification_authority"),
    ("bodye-ibc.com", "certification_authority"),
    ("cencenelec.eu", "official_registry"),
    ("iso.org", "official_registry"),
    ("europa.eu", "official_registry"),
    ("boe.es", "official_registry"),
    ("codigotecnico.org", "official_registry"),
)


def classify_source(url: str, *, declared: str = "") -> str:
    """Which of `DOC 06 §5`'s classes a URL belongs to, conservatively.

    `declared` lets a caller that knows better say so — a fetched PDF that is plainly
    a manufacturer datasheet, for instance. It is still validated against the eight
    classes, because a class nobody prescribed is a class `temporal` will refuse at
    publication and only after the mission has already spent its budget.
    """
    from .temporal import SOURCE_CLASSES
    if declared:
        if declared not in SOURCE_CLASSES:
            raise MissionError(f"{declared!r} is not a source class")
        return declared
    host = url.split("//")[-1].split("/")[0].lower()
    for suffix, klass in _DOMAIN_CLASSES:
        if host == suffix or host.endswith("." + suffix):
            return klass
    return "secondary_article"


# ── the worker ───────────────────────────────────────────────────────────────

def run(mission: Mission, *, per_question: int = 4,
        fetch_primary: bool = True) -> dict[str, Any]:
    """Execute a mission's questions and write what it found.

    Sequential, not parallel. `DOC 06 §11` permits parallel workers only when the
    questions are independent, nothing competes for the workbook or the recalculation
    semaphore, the budget allows it **and** the provider's limits allow it. The last
    condition is the one this machine cannot measure: a rate limit discovered by
    tripping it in production is a mission that fails halfway with half its budget
    spent. So this runs one question at a time and the parallel version arrives with a
    measured rate limit behind it.

    Runs in the jobs runner, never in the interactive thread (`DOC 06 §11`).

    Egress failures are **recorded, not raised**. `DOC 06 §10`: a mission ends on its
    coverage contract, so a source that could not be read is a gap with a name. The
    one thing that is not a gap is having no provider at all — `submit` refuses that
    up front, because a mission with no way to search is not an incomplete mission, it
    is a mission that never started.
    """
    from .. import web_search

    provider = web_search.configured_provider()
    if provider is None:
        raise MissionError(
            "web search is not configured, so there is nothing for a mission to do. "
            "This is refused rather than reported as empty coverage: an empty report "
            "wearing a mission's shape is worse than a clear refusal.")

    from .. import jobs_runner
    from . import supervisor as _supervisor

    searched = 0
    findings: list[Finding] = []
    unreachable: list[str] = []
    errors: list[dict[str, str]] = []
    # `DOC 11 §5`'s worked example is a research mission that finds ten sources and no
    # primary one. The supervisor is offered a checkpoint per question; with no
    # external supervisor running, the four deterministic rules still apply — which is
    # `DOC 11 §10`'s *rules first* as a default rather than as a mode.
    job_id = jobs_runner.current_job_id() or ""
    steering = _supervisor.Steering()
    interventions: list[str] = []

    for question in mission.questions:
        if searched >= mission.max_sources:
            errors.append({"question": question.id,
                           "error": f"source budget of {mission.max_sources} reached"})
            break
        if job_id:
            try:
                steering = _supervisor.supervise(
                    job_id=job_id, trigger="before_expensive_dispatch",
                    steering=steering,
                    observation=_supervisor.Observation(
                        objective=mission.objective,
                        current_action=f"search:{question.klass}",
                        errors=tuple(e.get("error", "")[:40] for e in errors),
                        expensive_calls_left=mission.max_sources - searched,
                        sources_seen=len(findings),
                        primary_sources=sum(
                            1 for f in findings
                            if f.source_class in PRIMARY_CLASSES)))
                interventions = list(steering.applied)
            except _supervisor.SteeringRefused as refused:
                errors.append({"question": question.id,
                               "error": f"supervisor {refused.intervention}: "
                                        f"{refused.reason}"})
                break
        query = f"{mission.objective} — {question.text}"
        try:
            results = provider.search(
                query, domains=list(mission.allowed_domains),
                limit=per_question)
        except Exception as exc:  # provider errors are findings about the provider
            errors.append({"question": question.id, "error": str(exc)})
            continue

        for row in results or ():
            if searched >= mission.max_sources:
                break
            acquired = result_from_provider(row, provider="brave")
            klass = classify_source(acquired.url)
            if not steering.may_pursue(klass):
                # `NARROW_SCOPE` / `REDIRECT` steer by *not spending*, which is the
                # only thing a supervisor is allowed to do to a branch. It never
                # supplies what the branch would have found (`DOC 11 §6`).
                continue
            searched += 1
            if fetch_primary and question.requires_primary_source:
                try:
                    page = web_search.open_web_url(acquired.url)
                    body = str(page.get("text") or "")
                    if body.strip():
                        acquired = fetched(
                            acquired, content=body,
                            content_hash=str(page.get("content_hash") or "") or
                            _digest(body))
                except Exception as exc:
                    acquired = unavailable(acquired)
                    unreachable.append(acquired.url)
                    errors.append({"url": acquired.url, "error": str(exc)})
            findings.append(Finding(
                id=f"rf_{uuid.uuid4().hex[:16]}", question_id=question.id,
                url=acquired.url, title=acquired.title, snippet=acquired.snippet,
                source_class=klass, content_state=acquired.content_state,
                retrieved_at=acquired.retrieved_at,
                content_hash=acquired.content_hash))

    for finding in findings:
        record_finding(mission.id, finding)

    # No claims: extraction from prose is `EXTRACT_CLAIMS` and needs a model. The
    # specification and authority questions therefore report `missing` with that
    # reason, which is `DOC 06 §10`'s useful-and-explicitly-incomplete rather than a
    # mission that pretends to have read what it only found.
    records = coverage(mission, (), findings=findings, unreachable=unreachable)
    record_coverage(mission.id, records)
    state, why = outcome(mission, records)
    finish(mission.id, state=state, summary=why)
    # `DOC 12 §4`'s sixth use case — *research mission + selected evidence set* — and
    # `§5`'s pipeline, which ends at Brain C. Wrapped: a mission's own report is the
    # deliverable, and failing to bundle it must not lose the report.
    event_id = _bundle_the_findings(mission)
    return {"mission_id": mission.id, "state": state, "summary": why,
            "searched": searched, "findings": len(findings),
            "unreachable": unreachable, "errors": errors,
            "interventions": interventions, "event_id": event_id,
            "coverage": [{"question_id": r.question_id, "class": r.klass,
                          "state": r.state, "mark": r.mark, "reason": r.reason}
                         for r in records]}


def _bundle_the_findings(mission: Mission) -> Optional[str]:
    """Align a finished mission's findings into one event (`DOC 12 §4`, `§5`)."""
    try:
        from . import event_memory as _events
        _events.init_db()
        return _events.from_research_mission(mission.id, owner=mission.owner)
    except Exception:  # pragma: no cover - never at the cost of the report
        import logging
        logging.getLogger("arx.cognition.research").warning(
            "the mission's findings were not bundled", exc_info=True)
        return None


def _digest(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:32]


def resolve_anchors(*, concepts: Iterable[str], workbook_sha: str,
                    targets: Optional[dict[str, tuple[Any, str]]] = None
                    ) -> tuple[Anchor, ...]:
    """Turn concept names into anchors, with the coordinate read from F4's bindings.

    The coordinate is **not** taken from the caller. That is the whole of `DOC 06 §3`:
    a mission's constraint has to come from the file, and a caller-supplied address is
    a caller-supplied claim about the file. A concept the workbook does not bind
    produces no anchor, and `plan` then refuses the mission — which is the right
    failure, because the alternative is searching for something the project may not
    even use.

    A caller-supplied *value* is accepted and labelled `value_source="caller"`. It
    narrows a query and never becomes evidence; the distinction is carried so a report
    can say which numbers this process read for itself.
    """
    from . import bindings as _bindings
    from . import concepts as _concepts

    supplied = targets or {}
    # Validated before anything is looked up. The first version checked the shape
    # inside the loop, after the binding lookup, so a malformed target on a concept
    # the workbook happens not to bind was silently ignored — a caller passing a bare
    # number got neither an error nor an anchor, which is two problems wearing one
    # face. A malformed argument is malformed whatever the file contains.
    for key, target in supplied.items():
        if not (isinstance(target, (tuple, list)) and len(target) == 2):
            raise MissionError(
                f"the target for {key!r} must be (value, unit). A number with no "
                "unit is the failure `pure.op_arithmetic` refuses by name: it "
                "produces a plausible wrong answer rather than an error.")
        if not str(target[1] or ""):
            raise MissionError(f"the target for {key!r} has no unit")

    out: list[Anchor] = []
    for name in concepts:
        try:
            concept = _concepts.get(name)
        except _concepts.UnknownConcept:
            continue
        bound = _bindings.bindings_for(workbook_sha, concept.id) if workbook_sha else ()
        if not bound:
            continue
        target = supplied.get(name, supplied.get(concept.id))
        value, unit = (None, "")
        if target is not None:
            value, unit = target[0], str(target[1])
        out.append(Anchor(
            concept_id=concept.id, coordinate=bound[0].coordinate,
            value=value, unit=unit,
            # Only a value has a source. Nothing here reads the file yet, so a value
            # that exists came from the caller; `workbook` waits for the worker that
            # resolves it from a compiled graph, which needs a workbook this machine
            # does not have.
            value_source="caller" if value is not None else ""))
    return tuple(out)
