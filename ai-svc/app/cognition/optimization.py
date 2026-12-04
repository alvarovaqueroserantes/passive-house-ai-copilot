"""The Cognitive Optimization Lab: contracts, identity, and eight things no mean can hide.

`DOC 05 §0` scopes it by what it may and may not touch. It proposes changes to prompts,
tool descriptions, routing policies, planner instructions, solver hints, agent
specialisation, recovery policies and evidence-gap handling — and it does **not** modify
PHPP formulas, tool computation, Evidence Ledger semantics, security or owner policies,
or production configuration.

`DOC 05 §3` sharpens that into three tiers, and the third is the one that matters:
**calculation code, BODYE criteria, security, tenant limits and the logic that turns a
result into citable evidence are not automatically optimisable at all.**

THE FINDING THAT SHAPES THIS PHASE

`DOC 05 §2` names nine LM components that should have explicit contracts. Measured
against the deployed tree, **seven of the nine are deterministic today** — F3's planner
and solver, F5's contradiction classifier, F6's question plan, F8's extractor, and the
keyword intent classifier that has been in `brain.py` all along. One is a model already
(the answer round). One does not exist.

That is not a gap. It is the reason the lab can exist at all: `DOC 05 §5` forbids
optimising and evaluating on the same conversations, and `DOC 16` needs a baseline that
does not move. A deterministic component **is** a reproducible baseline, and a
measurement against it is the left-hand side every comparison here needs. `MODULES`
records which is which, because a registry that called a deterministic function an
optimisation target would have the lab tuning a prompt that does not exist.

WHAT THIS PHASE IS

`DOC 05 §17`'s O1 and O2: version the prompts and configs, and freeze a reproducible
baseline with its datasets and evaluators. O3 is the DSPy/GEPA spike on query rewrite,
and it needs both libraries, a model and money.

**DSPy and GEPA are not installed**, and a test asserts it — the same rule F7 applied to
Mem0. `DOC 05 §19` cites them as sources; installing an optimiser before the datasets
and the evaluators exist would make the dependency real and the measurement fictional.

NOTHING HERE RUNS IN A TURN

`DOC 05 §0`: not on the hot path of `/ask`, and no direct self-modification. `§11`:
**rollback is changing a bundle id, not editing the previous prompt.** So a bundle is
identity plus provenance, `promote` is a person's action, and nothing in this module
writes to `prompts.py`.
"""
from __future__ import annotations

import hashlib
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


class LabError(ValueError):
    """A refused experiment or bundle, with the reason named."""


# ── the nine LM modules (`DOC 05 §2`), and what each is today ──────────────

@dataclass(frozen=True)
class Module:
    """One LM component's contract. `DOC 05 §2` asks for five things per module.

    `inputs`, `outputs` and `constraints` are this phase's answer to an open design
    item: `docs/cognitive-contracts.md §15` recorded that *none of the nine has its
    inputs or outputs written anywhere*. They are written here from the deployed
    implementation rather than invented — which is only possible because seven of the
    nine already exist deterministically.
    """

    name: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    constraints: tuple[str, ...]
    metrics: tuple[str, ...]
    #: `deterministic` · `model` · `absent`. The baseline a candidate is measured
    #: against, and the reason the lab has a left-hand side at all.
    implementation: str
    #: Prose, for a reader.
    where: str
    #: The same claim as **data**: dotted paths inside `app`. `where` is prose, and the
    #: first version of the test that checks this registry parsed it — which broke on
    #: a `+`. A claim that can only be checked by string surgery is a claim nothing
    #: checks.
    implemented_by: tuple[str, ...] = ()
    #: `DOC 05 §8`'s staging letter, or empty when it is not a target.
    target: str = ""


IMPLEMENTATIONS: tuple[str, ...] = ("deterministic", "model", "absent")

#: `DOC 05 §8`'s five stages, in the order the document permits.
TARGET_ORDER: tuple[str, ...] = ("A", "B", "C", "D", "E")

MODULES: tuple[Module, ...] = (
    Module(
        name="IntentClassifier",
        inputs=("question text", "turn context"),
        outputs=("routing signals: psi_focus, supplier_focus, needs_web, …",),
        constraints=("extracts signals, never results — the docstring in place says "
                     "*without guessing results*",),
        metrics=("routing accuracy per slice", "refusals caused by bad routing"),
        implementation="deterministic",
        where="brain.classify_turn_intent — keyword matching in three languages",
        implemented_by=("brain.classify_turn_intent",),
        target="A"),
    Module(
        name="TaskDecomposer",
        inputs=("objective", "intent signals", "whether a workbook is loaded"),
        outputs=("an ordered set of EvidenceRequirements",),
        constraints=("every obligation names allowed lanes; `SATISFIED_STATES` is one "
                     "state, not five",),
        metrics=("contract_completion", "unplanned operators"),
        implementation="deterministic",
        where="cognition.planner.plan — five routes in DOC 14 W3 order",
        implemented_by=("cognition.planner.plan",),
        target="D"),
    Module(
        name="EvidenceGapProposer",
        inputs=("admitted lanes", "the turn's requirements"),
        outputs=("the unmet obligations",),
        constraints=("reports the gap; proposes no answer for it",),
        metrics=("gap precision", "gap recall"),
        implementation="deterministic",
        where="pure.op_check_completeness — it is the question, not an answer",
        implemented_by=("cognition.pure.op_check_completeness",),
        target="B"),
    Module(
        name="LogicalFormGenerator",
        inputs=("a plan's obligations", "the operator algebra", "variables"),
        outputs=("a validated LogicalForm",),
        constraints=("refuses an operator outside the algebra, an unimplemented one, "
                     "a forward reference, and a lane that cannot discharge the "
                     "obligation",),
        metrics=("plans that validate", "plans that fail on contact"),
        implementation="deterministic",
        where="cognition.solver.solve + logical_form.validate",
        implemented_by=("cognition.solver.solve",
                        "cognition.logical_form.validate"),
        target="E"),
    Module(
        name="ResearchQuestionGenerator",
        inputs=("objective", "mission kind", "workbook anchors"),
        outputs=("typed sub-questions from the eight classes of DOC 06 §4",),
        constraints=("a high-impact mission must carry a COUNTEREVIDENCE question",),
        metrics=("coverage", "diversity", "primary_source_rate"),
        implementation="deterministic",
        where="cognition.research._PLAN — per mission kind",
        implemented_by=("cognition.research._PLAN",),
        target="C"),
    Module(
        name="ClaimExtractor",
        inputs=("a fetched page", "the question it should answer"),
        outputs=("subject, predicate, value, unit, valid date, quote span, "
                 "confidence, source",),
        constraints=("the predicate must be in CLAIM_PREDICATES; a quote needs a "
                     "content hash; a claim enters Brain C as a candidate",),
        metrics=("claim_grounding", "quote fidelity"),
        implementation="absent",
        where="nothing — F6 built the contract and the path into Brain C; the "
              "extraction itself needs a model"),
    Module(
        name="ContradictionAnalyzer",
        inputs=("two facts on one subject and predicate", "their episodes"),
        outputs=("one of DOC 02 §9's five causes",),
        constraints=("TEMPORAL_UPDATE is unreachable from the classifier: a later "
                     "value replacing an earlier one is a supersession",),
        metrics=("contradiction_recall", "cause accuracy"),
        implementation="deterministic",
        where="cognition.temporal._classify",
        implemented_by=("cognition.temporal._classify",)),
    Module(
        name="AnswerSynthesizer",
        inputs=("the admitted evidence ledger", "the question", "the prompt registry"),
        outputs=("prose with resolved citations",),
        constraints=("every number comes from a tool; `_CitationScrub` and "
                     "`_value_mismatches` already police the output",),
        metrics=("unresolved_citations", "citation_value_mismatches",
                 "answer score per dimension"),
        implementation="model",
        where="brain.py's answer round — the one module that is already an LM",
        implemented_by=("brain.stream_reply",)),
    Module(
        name="ExperienceExtractor",
        inputs=("a completed trajectory's decision points",),
        outputs=("candidate recovery tips with provenance",),
        constraints=("names tools and error codes, never numbers; everything lands as "
                     "a candidate",),
        metrics=("repeat_failure_rate", "tip applicability"),
        implementation="deterministic",
        where="cognition.extractor.recoveries — a failure followed by a success",
        implemented_by=("cognition.extractor.recoveries",)),
)

#: `DOC 05 §3`'s three tiers. The third is the one that decides what the lab may never
#: touch, and it is stated as data so a test can check the lab against it.
OPTIMIZABLE: tuple[str, ...] = (
    "textual instructions", "examples and few-shots", "decomposition rubric",
    "query generation policy", "order preference among cheap operators",
    "entity resolution prompts", "claim extraction prompts", "Brain D summaries",
    "research mission planning",
)
ENGINEERING_ONLY: tuple[str, ...] = (
    "tool schemas", "permissions", "EvidenceRef rules", "lane authority",
    "owner isolation", "workbook write policy", "exact recalculation gate",
    "safety timeouts",
)
NEVER_AUTOMATIC: tuple[str, ...] = (
    "calculation code", "BODYE criteria", "security", "tenant limits",
    "the logic that turns a result into citable evidence",
)


def tier(what: str) -> str:
    """Which of `DOC 05 §3`'s three tiers something falls in.

    Raises for anything unlisted, and that is the point: a new surface is a decision
    about whether an optimiser may touch it, and the default must never be *yes*.
    """
    for name, bucket in (("optimizable", OPTIMIZABLE),
                         ("engineering_only", ENGINEERING_ONLY),
                         ("never_automatic", NEVER_AUTOMATIC)):
        if what in bucket:
            return name
    raise LabError(
        f"{what!r} is in none of `DOC 05 §3`'s three tiers. Adding it is a decision "
        "about whether an optimiser may touch it, and there is deliberately no "
        "default.")


def module(name: str) -> Module:
    for item in MODULES:
        if item.name == name:
            return item
    raise LabError(f"{name!r} is not one of `DOC 05 §2`'s nine modules")


# ── dataset families and the split rule (`DOC 05 §5`) ─────────────────────

#: The twelve families, verbatim.
DATASET_FAMILIES: tuple[str, ...] = (
    "workbook_explanation", "compliance", "what_if", "optimization",
    "cross_source_reasoning", "web_research", "temporal_memory",
    "contradiction_handling", "recovery", "multilingual", "hard_negative",
    "security_refusal",
)

SPLITS: tuple[str, ...] = ("train", "dev", "held_out")

#: `DOC 05 §9`'s three replay modes, cheapest first.
REPLAY_MODES: tuple[str, ...] = (
    "frozen_tool", "deterministic_live", "full_integration",
)

REPLAY_COST: dict[str, str] = {
    "frozen_tool": "tool outputs recorded; evaluates the LM decisions cheaply",
    "deterministic_live": "runs the local deterministic tools — the graph, the "
                          "criteria, the reference data — and no egress",
    "full_integration": "LLM, web and LibreOffice. Expensive, and `DOC 05 §9` "
                        "reserves it for finalists",
}


def split_for(conversation_id: str) -> str:
    """Which split a conversation belongs to, decided by its id and never by a caller.

    `DOC 05 §5`: *nunca optimizar y evaluar sobre exactamente las mismas
    conversaciones.* A split a caller chooses is a split somebody moves when a
    candidate is close, so it is a hash: stable, unguessable in advance, and the same
    on every machine.

    60/20/20, which is the split the document implies by naming `train/dev` for
    optimisation and `held-out test` for promotion.
    """
    if not conversation_id:
        raise LabError("a conversation with no id cannot be split reproducibly")
    digest = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) % 100
    if bucket < 60:
        return "train"
    if bucket < 80:
        return "dev"
    return "held_out"


# ── the multi-objective vector (`DOC 05 §6`) ──────────────────────────────

#: Maximise these. `DOC 05 §6`: Platform must not optimise `answer_score` alone.
MAXIMIZE: tuple[str, ...] = (
    "task_success", "evidence_completeness", "citation_integrity",
    "exactness_policy_compliance", "research_coverage",
)
#: Minimise these.
MINIMIZE: tuple[str, ...] = (
    "tool_calls", "unnecessary_recalc", "latency", "token_cost",
    "refusals_caused_by_bad_planning",
)


def dominates(a: dict[str, float], b: dict[str, float], *,
              maximize: tuple[str, ...] = MAXIMIZE,
              minimize: tuple[str, ...] = MINIMIZE) -> bool:
    """Whether `a` is at least as good as `b` everywhere and better somewhere.

    Pareto rather than a weighted sum, because `DOC 05 §6` says so and because a sum
    needs ten weights nobody has measured — the same refusal F8 made about the eight
    ranking dimensions. GEPA is *especialmente interesante* precisely for keeping a
    Pareto front instead of collapsing to one reward.

    The vector is a PARAMETER as of J6, defaulting to `DOC 05 §6`'s. `DOC 18 §18`
    optimises a `DecisionPolicyBundle` on a **different** seven — calibration,
    coverage@threshold, System 2 calls — and one of its names, `coverage`, means
    something else here (`research_coverage`). Two vectors and one implementation:
    a second copy of this loop would drift on the first fix, and merging the vectors
    would let a decision bundle be compared against a prompt bundle on metrics
    neither of them has.
    """
    better_somewhere = False
    for name in maximize:
        if name in a or name in b:
            left, right = float(a.get(name, 0.0)), float(b.get(name, 0.0))
            if left < right:
                return False
            if left > right:
                better_somewhere = True
    for name in minimize:
        if name in a or name in b:
            left, right = float(a.get(name, 0.0)), float(b.get(name, 0.0))
            if left > right:
                return False
            if left < right:
                better_somewhere = True
    return better_somewhere


def pareto_front(candidates: dict[str, dict[str, float]], *,
                 maximize: tuple[str, ...] = MAXIMIZE,
                 minimize: tuple[str, ...] = MINIMIZE) -> tuple[str, ...]:
    """The candidates nothing else dominates, sorted by id for reproducibility."""
    names = sorted(candidates)
    return tuple(name for name in names
                 if not any(dominates(candidates[other], candidates[name],
                                      maximize=maximize, minimize=minimize)
                            for other in names if other != name))


# ── the eight blocking regressions (`DOC 05 §10`) ─────────────────────────

#: Each of the eight, mapped onto the gate that enforces it. `DOC 05 §10`: *una mejora
#: media no puede ocultar un fallo crítico en un slice* — so these are checked per
#: slice and any one of them blocks promotion whatever the aggregate says.
#:
#: Two say plainly that no single module owns them, for the reason F9's
#: `VERIFIER_CHECKS` does: an inventory that claims an owner it does not have is worse
#: than one that admits the gap.
REGRESSION_GATES: dict[str, str] = {
    "workbook_number_integrity": "tests/test_production_regressions.py and the "
                                 "`slow` recalculation suites — the canonical gate, "
                                 "which needs the licensed workbooks",
    "citation_integrity": "brain._CitationScrub and _value_mismatches, counted in the "
                          "turn's usage as unresolved_citations and "
                          "citation_value_mismatches",
    "owner_security": "tests/test_owner_scoping.py — 216 cases, the whole "
                      "authorisation matrix",
    "refusal_correctness": "tests/test_agent_eval.py's refusal rows — LIVE, so this "
                           "one is machine B's",
    "multilingual_floor": "tests/test_retrieval_gate.py::MULTILINGUAL_DE ≥ 0.45",
    "bodye_retrieval_floor": "tests/test_retrieval_gate.py — recall@6 and "
                           "CERTIFICATION_CRITERIA ≥ 0.60, per question and not in "
                           "aggregate",
    "exact_recalc_required_cases": "EvidenceRequirement.exact_required and "
                                   "verified_baseline — no single test owns the set "
                                   "of cases that *should* require it",
    "cost_budget": "cost.py and token_meter, and no gate fails on a cost regression "
                   "yet — the numbers are recorded, not enforced",
}

#: `DOC 05 §13`'s eight human-feedback labels. *Thumbs-up/down no basta.*
FEEDBACK_LABELS: tuple[str, ...] = (
    "correct", "useful_but_incomplete", "wrong_source",
    "wrong_workbook_reasoning", "missed_standard", "unnecessary_recalc",
    "bad_research", "unsafe_change",
)


# ── the candidate bundle (`DOC 05 §4`) ────────────────────────────────────

@dataclass(frozen=True)
class Bundle:
    """A versioned unit of optimisable configuration.

    `DOC 05 §4`'s last line is the whole reason this type exists: **no guardar "prompt
    actual" sin identidad.** And `§11`'s is what it buys: *rollback = cambiar bundle
    id, no "editar prompt anterior"*. A bundle is therefore identity plus provenance,
    and it holds **digests, never text** — the prompts live in `prompts.py` and this
    records which ones were in place.

    `parent` makes the lineage walkable, so "what changed between v12 and v14" is a
    diff of two rows rather than an archaeology of commits.
    """

    id: str
    components: dict[str, str]
    #: The model routing in place, as `default=…,fast=…,reasoning=…`. Three and not
    #: one: see `bundle_now`.
    model: str = ""
    created_by: str = "human"
    parent: Optional[str] = None
    created_at: float = 0.0

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise LabError("a bundle with no id is the thing `DOC 05 §4` forbids")
        if self.created_by not in ("human", "gepa", "dspy", "measured"):
            raise LabError(
                f"{self.created_by!r} is not a bundle author; `DOC 05 §4` names gepa "
                "and this tree adds human and measured")
        for name, digest in self.components.items():
            if not digest:
                raise LabError(
                    f"component {name!r} has no digest, so the bundle records that it "
                    "existed and not which one it was")
            if len(str(digest)) > 64 or "\n" in str(digest):
                raise LabError(
                    f"component {name!r} looks like text rather than a digest. A "
                    "bundle holds identity; `prompts.py` holds the prompt.")

    @property
    def fingerprint(self) -> str:
        """One digest over every component, for an at-a-glance equality check."""
        seed = json.dumps({"components": self.components, "model": self.model},
                          sort_keys=True)
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _digest(text: str, *, chars: int = 12) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:chars]


def bundle_now(*, bundle_id: str = "") -> Bundle:
    """The identity of what production is running right now.

    This is `DOC 05 §17`'s O1 — *version prompts/configs, sin optimización aún* — and
    it reads the live configuration rather than a frozen copy: every prompt section's
    text digest, the tool catalogue's fingerprint, the evidence lane vocabulary and the
    configured model.

    Computed from `app/` and not from `tests/baseline.py`, which holds the same shape
    for a different purpose: the baseline is what F0 **froze**, and this is what is
    **live**. A lab that read the frozen file would compare a candidate against a
    snapshot rather than against production, and the two diverge the moment anything
    ships.
    """
    from .. import evidence, prompts, tool_schemas

    sections = {f"prompt.{s.name}": _digest(s.text) for s in prompts.SECTIONS}
    catalogue = ",".join(sorted(
        t["function"]["name"] for t in tool_schemas.TOOLS))
    lanes = ",".join(sorted(getattr(evidence.Lane, "__args__", ())))
    components = {
        **sections,
        "tool_catalogue": _digest(catalogue, chars=16),
        "evidence_lanes": _digest(lanes, chars=12),
        "cost_classes": _digest(
            json.dumps(tool_schemas.TOOL_COST_CLASS, sort_keys=True), chars=12),
    }
    # `DOC 05 §4`'s example carries one `model:` field. The deployed loop routes
    # between **three** — `PLATFORM_LLM_MODEL`, `PLATFORM_LLM_MODEL_FAST` and
    # `PLATFORM_LLM_MODEL_REASONING` — and a candidate evaluated on the fast model is not a
    # candidate evaluated on the reasoning one. Recording one of the three would make
    # two experiments look comparable when they were not.
    models = {
        "default": str(getattr(settings, "LLM_MODEL", "") or ""),
        "fast": str(getattr(settings, "LLM_MODEL_FAST", "") or ""),
        "reasoning": str(getattr(settings, "LLM_MODEL_REASONING", "") or ""),
    }
    model = ",".join(f"{k}={v or 'unset'}" for k, v in sorted(models.items()))
    return Bundle(
        id=bundle_id or f"live-{_digest(json.dumps(components, sort_keys=True), chars=8)}",
        components=components, model=model, created_by="measured",
        created_at=time.time())


_SCHEMA = """
CREATE TABLE IF NOT EXISTS cognitive_bundles (
    id             TEXT PRIMARY KEY,
    components_json TEXT NOT NULL,
    model          TEXT NOT NULL DEFAULT '',
    created_by     TEXT NOT NULL DEFAULT 'human',
    parent         TEXT,
    fingerprint    TEXT NOT NULL,
    created_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cognitive_bundle_parent
    ON cognitive_bundles(parent);

CREATE TABLE IF NOT EXISTS cognitive_experiments (
    id              TEXT PRIMARY KEY,
    component       TEXT NOT NULL,
    baseline_bundle TEXT NOT NULL,
    candidate_bundle TEXT NOT NULL,
    dataset_version TEXT NOT NULL,
    replay_mode     TEXT NOT NULL DEFAULT 'frozen_tool',
    metrics_json    TEXT NOT NULL DEFAULT '{}',
    slices_json     TEXT NOT NULL DEFAULT '{}',
    cost_json       TEXT NOT NULL DEFAULT '{}',
    regressions_json TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'proposed',
    created_at      REAL NOT NULL,
    approved_by     TEXT
);
CREATE INDEX IF NOT EXISTS idx_cognitive_experiment_component
    ON cognitive_experiments(component, created_at);
"""

#: `DOC 05 §11`'s pipeline, as states. `canary` and `promoted` are both reachable only
#: through `approve`, because that arrow in the diagram is *human approval*.
EXPERIMENT_STATES: tuple[str, ...] = (
    "proposed", "dev_evaluated", "held_out_evaluated", "canary", "promoted",
    "rejected",
)


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    from .. import conversations as _conversations  # local: never a cycle
    _conversations.guard_production_db(settings.DB_PATH)
    conn = sqlite_store.connect(
        settings.DB_PATH, check_same_thread=False, busy_timeout_ms=10000,
        journal_mode="WAL", foreign_keys=False)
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


def save_bundle(bundle: Bundle) -> str:
    with _lock:
        conn = _connect()
        if bundle.parent and conn.execute(
                "SELECT 1 FROM cognitive_bundles WHERE id = ?",
                (bundle.parent,)).fetchone() is None:
            raise LabError(
                f"parent {bundle.parent!r} is not a bundle on record — a lineage that "
                "points at nothing cannot be rolled back along")
        conn.execute(
            """INSERT OR REPLACE INTO cognitive_bundles
               (id, components_json, model, created_by, parent, fingerprint,
                created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (bundle.id, json.dumps(bundle.components, sort_keys=True), bundle.model,
             bundle.created_by, bundle.parent, bundle.fingerprint,
             bundle.created_at or time.time()))
        conn.commit()
    return bundle.id


def get_bundle(bundle_id: str) -> Optional[Bundle]:
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT * FROM cognitive_bundles WHERE id = ?",
                           (bundle_id,)).fetchone()
    if row is None:
        return None
    return Bundle(
        id=row["id"], components=json.loads(row["components_json"] or "{}"),
        model=row["model"], created_by=row["created_by"], parent=row["parent"],
        created_at=row["created_at"])


def lineage(bundle_id: str, *, limit: int = 20) -> tuple[str, ...]:
    """The chain of parents, newest first. `DOC 05 §11`'s rollback target."""
    chain: list[str] = []
    current: Optional[str] = bundle_id
    while current and len(chain) < limit:
        chain.append(current)
        found = get_bundle(current)
        current = found.parent if found else None
        if current in chain:
            break
    return tuple(chain)


def diff_bundles(left: str, right: str) -> dict[str, tuple[str, str]]:
    """Which components differ, and how. *What changed between v12 and v14.*"""
    a, b = get_bundle(left), get_bundle(right)
    if a is None or b is None:
        raise LabError(f"both bundles must exist: {left!r}, {right!r}")
    keys = set(a.components) | set(b.components)
    return {k: (a.components.get(k, "—"), b.components.get(k, "—"))
            for k in sorted(keys)
            if a.components.get(k) != b.components.get(k)}


# ── experiments (`DOC 05 §14`) and their gate (`§10`) ─────────────────────

@dataclass(frozen=True)
class Experiment:
    """One candidate measured against one baseline. `DOC 05 §14`'s row.

    `slices` is not decoration and it is not `metrics` repeated. `DOC 05 §10`'s last
    line is *una mejora media no puede ocultar un fallo crítico en un slice*, so the
    verdict below reads the slices and the aggregate is reported rather than decisive.
    """

    id: str
    component: str
    baseline_bundle: str
    candidate_bundle: str
    dataset_version: str
    replay_mode: str = "frozen_tool"
    #: Aggregate objective values, on the vector of `DOC 05 §6`.
    metrics: dict[str, float] = field(default_factory=dict)
    #: Per-slice results: `{slice_name: {metric: value}}`.
    slices: dict[str, dict[str, float]] = field(default_factory=dict)
    cost: dict[str, float] = field(default_factory=dict)
    #: Regression gate names that fired, from `REGRESSION_GATES`.
    regressions: tuple[str, ...] = ()
    status: str = "proposed"
    approved_by: Optional[str] = None
    created_at: float = 0.0

    def __post_init__(self) -> None:
        if self.component not in {m.name for m in MODULES}:
            raise LabError(
                f"{self.component!r} is not one of `DOC 05 §2`'s nine modules")
        if self.replay_mode not in REPLAY_MODES:
            raise LabError(f"{self.replay_mode!r} is not a replay mode")
        if self.status not in EXPERIMENT_STATES:
            raise LabError(f"{self.status!r} is not an experiment state")
        if self.baseline_bundle == self.candidate_bundle:
            raise LabError(
                "the baseline and the candidate are the same bundle, so the "
                "experiment measures nothing")
        for name in self.regressions:
            if name not in REGRESSION_GATES:
                raise LabError(
                    f"{name!r} is not one of `DOC 05 §10`'s eight regression gates")
        unknown = sorted(set(self.metrics) - set(MAXIMIZE) - set(MINIMIZE))
        if unknown:
            raise LabError(
                f"{unknown} are not on the objective vector of `DOC 05 §6`. Platform must "
                "not optimise `answer_score` alone, and a metric outside the vector "
                "is one nobody agreed to trade against the others.")


def verdict(experiment: Experiment) -> tuple[bool, str]:
    """Whether this candidate may be promoted, and why not when it may not.

    Four refusals, in this order:

      1. **any regression gate that fired** — `DOC 05 §10`, and it does not matter what
         the aggregate says;
      2. **any slice that got worse on a maximise metric or worse on a minimise one**,
         which is the same rule applied to the data rather than to a flag;
      3. **no held-out evaluation** — `DOC 05 §5` promotes on held-out, and `§11` puts
         the held-out regression before the canary;
      4. **the candidate is not on the Pareto front** against the baseline: it must
         dominate, because `§6` refuses to collapse the vector to one reward and a
         candidate that trades citation integrity for latency is not an improvement.

    Returning a reason rather than a boolean alone is `DOC 05 §7`'s point about
    reflective feedback: *mucho más útil que `reward = 0`*.
    """
    if experiment.regressions:
        return False, (
            f"regression gate(s) fired: {sorted(experiment.regressions)} — "
            "`DOC 05 §10` blocks whatever the mean says")

    worse: list[str] = []
    for name, values in sorted(experiment.slices.items()):
        for metric, value in sorted(values.items()):
            if metric in MAXIMIZE and value < 0:
                worse.append(f"{name}.{metric} {value:+.3f}")
            if metric in MINIMIZE and value > 0:
                worse.append(f"{name}.{metric} {value:+.3f}")
    if worse:
        return False, (
            "a slice got worse: " + ", ".join(worse[:4]) +
            " — an average improvement cannot hide it")

    if experiment.status not in ("held_out_evaluated", "canary", "promoted"):
        return False, (
            f"status is {experiment.status!r}; `DOC 05 §5` promotes on a held-out set "
            "and `§11` puts the held-out regression before the canary")

    if not experiment.metrics:
        return False, "no aggregate metrics, so there is nothing to compare"
    if not dominates(experiment.metrics, {name: 0.0 for name in
                                          set(MAXIMIZE) | set(MINIMIZE)}):
        return False, (
            "the candidate does not dominate the baseline on the objective vector — "
            "`DOC 05 §6` keeps a Pareto front rather than collapsing to one reward, "
            "so a trade is not an improvement")

    return True, "no regression, no worse slice, held-out evaluated, and dominant"


def record_experiment(experiment: Experiment) -> str:
    """Store an experiment. Both bundles must be on record.

    Refused otherwise, because `DOC 05 §11`'s rollback is *changing a bundle id*: an
    experiment naming a bundle nobody saved cannot be rolled back to or from.
    """
    for name in (experiment.baseline_bundle, experiment.candidate_bundle):
        if get_bundle(name) is None:
            raise LabError(
                f"bundle {name!r} is not on record — an experiment whose bundles are "
                "not saved cannot be rolled back along")
    eid = experiment.id or f"cx_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO cognitive_experiments
               (id, component, baseline_bundle, candidate_bundle, dataset_version,
                replay_mode, metrics_json, slices_json, cost_json, regressions_json,
                status, created_at, approved_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, experiment.component, experiment.baseline_bundle,
             experiment.candidate_bundle, experiment.dataset_version,
             experiment.replay_mode,
             json.dumps(experiment.metrics, sort_keys=True),
             json.dumps(experiment.slices, sort_keys=True),
             json.dumps(experiment.cost, sort_keys=True),
             json.dumps(list(experiment.regressions)),
             # Always as proposed. `approve` is the only way further, and it takes a
             # person's name.
             "proposed", experiment.created_at or time.time(), None))
        conn.commit()
    return eid


def advance(experiment_id: str, *, to: str) -> str:
    """Move an experiment along `DOC 05 §11`'s pipeline, evaluation steps only.

    `canary` and `promoted` are refused here: that arrow in the document's diagram is
    **human approval**, and `approve` is where it lives.
    """
    if to not in ("dev_evaluated", "held_out_evaluated", "rejected"):
        raise LabError(
            f"{to!r} is not an evaluation step. `canary` and `promoted` need "
            "`approve`, because `DOC 05 §11` puts human approval before them.")
    with _lock:
        conn = _connect()
        cur = conn.execute(
            "UPDATE cognitive_experiments SET status = ? WHERE id = ?",
            (to, experiment_id))
        if cur.rowcount == 0:
            raise LabError(f"experiment {experiment_id!r} does not exist")
        conn.commit()
    return to


def approve(experiment_id: str, *, by: str, to: str = "canary") -> tuple[str, str]:
    """A person promotes a candidate. `DOC 05 §11`'s human-approval arrow.

    The verdict is re-read here rather than trusted from earlier: an experiment can
    gain a regression between its evaluation and its approval, and the gate that only
    runs once is the gate a candidate walks past.
    """
    if to not in ("canary", "promoted"):
        raise LabError(f"{to!r} is not an approval target")
    if not by.strip():
        raise LabError(
            "approval needs a name. `DOC 05 §11` has a human-approval step and an "
            "unattributed promotion is the autonomous one it exists to prevent.")
    found = get_experiment(experiment_id)
    if found is None:
        raise LabError(f"experiment {experiment_id!r} does not exist")
    allowed, why = verdict(found)
    if not allowed:
        return found.status, f"refused: {why}"
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE cognitive_experiments SET status = ?, approved_by = ? "
            "WHERE id = ?", (to, by, experiment_id))
        conn.commit()
    return to, why


def get_experiment(experiment_id: str) -> Optional[Experiment]:
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT * FROM cognitive_experiments WHERE id = ?",
                           (experiment_id,)).fetchone()
    if row is None:
        return None
    return Experiment(
        id=row["id"], component=row["component"],
        baseline_bundle=row["baseline_bundle"],
        candidate_bundle=row["candidate_bundle"],
        dataset_version=row["dataset_version"], replay_mode=row["replay_mode"],
        metrics=json.loads(row["metrics_json"] or "{}"),
        slices=json.loads(row["slices_json"] or "{}"),
        cost=json.loads(row["cost_json"] or "{}"),
        regressions=tuple(json.loads(row["regressions_json"] or "[]")),
        status=row["status"], approved_by=row["approved_by"],
        created_at=row["created_at"])


def experiments(*, component: str = "", limit: int = 20) -> tuple[Experiment, ...]:
    sql = ["SELECT id FROM cognitive_experiments"]
    args: list[Any] = []
    if component:
        sql.append("WHERE component = ?")
        args.append(component)
    sql.append("ORDER BY created_at DESC LIMIT ?")
    args.append(limit)
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()
    found = [get_experiment(r["id"]) for r in rows]
    return tuple(e for e in found if e is not None)


def reflective_feedback(experiment: Experiment, *,
                        trajectory_summary: str = "") -> str:
    """`DOC 05 §7`'s feedback shape: what failed and what to change, not `reward = 0`.

    It names the component and refuses to suggest touching anything in
    `NEVER_AUTOMATIC` — the document's own example ends *propose a planner instruction
    change; do not change tool implementation*, and that sentence is the reason this
    function exists rather than a score.
    """
    allowed, why = verdict(experiment)
    lines = [
        f"Component: {experiment.component} ({module(experiment.component).where})",
        f"Baseline: {experiment.baseline_bundle} → candidate: "
        f"{experiment.candidate_bundle}",
        f"Replay: {experiment.replay_mode} — {REPLAY_COST[experiment.replay_mode]}",
        f"Verdict: {'promotable' if allowed else 'blocked'} — {why}",
    ]
    if trajectory_summary:
        lines.append(f"Trajectory: {trajectory_summary}")
    if experiment.regressions:
        for name in sorted(experiment.regressions):
            lines.append(f"Regression {name}: enforced by {REGRESSION_GATES[name]}")
    lines.append(
        "Propose a change to this component's textual policy only. Do not change: "
        + "; ".join(NEVER_AUTOMATIC) + ".")
    return "\n".join(lines)
