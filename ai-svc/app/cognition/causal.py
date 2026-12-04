"""Causal decision intelligence: three claim classes, and only the third belongs here.

`DOC 07 §0` is the whole phase:

    DEPENDENCY            A appears in the computation of B inside the workbook
    MODEL COUNTERFACTUAL  change A in this workbook, recalculate, B moves from X to Y
    WORLD CAUSAL CLAIM    intervening on A affects Y, under identified assumptions

*Sólo la tercera pertenece a una futura causal layer.* And `DOC 07 §12` states the
prohibition that follows: **nunca usar el PHPP formula DAG como causal proof.**

`DOC 07 §16` is careful about what this adds: *una nueva analytical lane, no un quinto
brain.* So `causal_analysis` joins the evidence lanes and nothing here becomes a Brain.

WHY THE PHASE IS MOSTLY REFUSALS

`DOC 07 §15`'s C5 — decision intelligence — is explicitly *only after longitudinal data
exists*, and there is none: the platform has no multi-project cohort, no measured
airtightness across projects, no certification outcomes and no rework record. So the
estimation cannot be built, and `§11` says what follows: **no ofrecer tools si no existe
dataset/model registry compatible.**

What can be built, and is, is C1 and C3:

  * **C1, the vocabulary distinction.** `DOC 13 §8` fixes what Brain A may say —
    *depends on / contributes to / propagates to / model effect / measured what-if /
    computational path* — and `check_wording` refuses a dependency or a model
    counterfactual dressed in causal language. That guard protects answers the platform
    already gives: `trace_impact` walks the formula DAG, and a sentence saying one cell
    *causes* another is `§12`'s violation in prose.
  * **C3, the model registry, with no agent access.** Ten declarations per `§3`, a
    refutation that is mandatory per `§9`, and `not_robust` as a state that is **shown
    rather than hidden**.

DoWhy is **not installed**. `DOC 07 §17` cites it; `§15`'s C2 is the sandbox. The same
rule F7 applied to Mem0 and F12 to DSPy: a dependency added before the data exists makes
the cost real and the measurement fictional.
"""
from __future__ import annotations

import json
import re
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


class CausalError(ValueError):
    """A refused model, claim or wording, with the reason named."""


# ── C1: the three claim classes and their vocabularies ────────────────────

#: `DOC 07 §0`'s three, in order.
CLAIM_CLASSES: tuple[str, ...] = (
    "dependency", "model_counterfactual", "world_causal_claim",
)

#: What Brain A may say, verbatim from `DOC 13 §8`. A dependency and a model
#: counterfactual are statements **about the model**, and this is the vocabulary that
#: keeps them from reading as statements about the world.
PERMITTED_MODEL_VOCABULARY: tuple[str, ...] = (
    "depends on", "contributes to", "propagates to", "model effect",
    "measured what-if", "computational path",
)

#: Wording that asserts world causation. Refused for the first two classes.
#:
#: Deliberately short and deliberately about *verbs*: the failure this catches is a
#: sentence built from the formula DAG that reads as an intervention. A longer list
#: would start refusing legitimate prose, and `DOC 07 §12`'s rule is about proof rather
#: than about diction.
_CAUSAL_WORDING = (
    "causes", "caused by", "causal", "because of", "leads to", "results in",
    "produces", "makes", "drives", "responsible for", "due to",
)

#: `DOC 07 §8`'s three relations, kept apart. `DOC 13 §3`: never infer one edge type
#: from another — and here that means a formula edge may never become a hypothesis and
#: a hypothesis may never become an estimated effect without a model.
RELATIONS: tuple[str, ...] = (
    "COMPUTATIONALLY_DEPENDS_ON", "HYPOTHESIZED_CAUSE_OF",
    "ESTIMATED_CAUSAL_EFFECT_ON",
)

#: Which claim class each relation may express.
_RELATION_CLASS: dict[str, str] = {
    "COMPUTATIONALLY_DEPENDS_ON": "dependency",
    "HYPOTHESIZED_CAUSE_OF": "world_causal_claim",
    "ESTIMATED_CAUSAL_EFFECT_ON": "world_causal_claim",
}


def check_wording(text: str, *, claim_class: str) -> tuple[str, ...]:
    """Which causal words a statement uses that its claim class does not license.

    `DOC 07 §12`: *nunca usar el PHPP formula DAG como causal proof.* A dependency read
    off the formula graph, or a what-if measured by LibreOffice, is a statement about
    the model — and saying one cell *causes* another turns it into a statement about
    the world without any of the assumptions that would license it.

    Returns the offending words, empty when there are none. A `world_causal_claim` may
    use them freely: that is what it is.
    """
    if claim_class not in CLAIM_CLASSES:
        raise CausalError(
            f"{claim_class!r} is not a claim class; the three of `DOC 07 §0` are "
            f"{list(CLAIM_CLASSES)}")
    if claim_class == "world_causal_claim":
        return ()
    lowered = f" {(text or '').lower()} "
    found = [word for word in _CAUSAL_WORDING
             if re.search(rf"\b{re.escape(word)}\b", lowered)]
    return tuple(dict.fromkeys(found))


def assert_wording(text: str, *, claim_class: str) -> str:
    """`check_wording`, as a refusal. Returns the text when it is licensed."""
    offending = check_wording(text, claim_class=claim_class)
    if offending:
        raise CausalError(
            f"a {claim_class} may not say {list(offending)}: that is a claim about the "
            f"world and this is a claim about the model. `DOC 13 §8` permits "
            f"{list(PERMITTED_MODEL_VOCABULARY)}, and `DOC 07 §12` forbids using the "
            "PHPP formula DAG as causal proof.")
    return text


def relation_class(relation: str) -> str:
    if relation not in RELATIONS:
        raise CausalError(
            f"{relation!r} is not a causal relation; the three of `DOC 07 §8` are "
            f"{list(RELATIONS)}")
    return _RELATION_CLASS[relation]


# ── C3: the model registry (`DOC 07 §3`) ─────────────────────────────────

#: `DOC 07 §5`'s pipeline, as states. A model moves along it and an estimate may only
#: be published from `refuted`.
PIPELINE: tuple[str, ...] = ("modelled", "identified", "estimated", "refuted")

#: `DOC 07 §9`'s outcome, plus the two the pipeline implies. `not_robust` is **shown**:
#: *no esconder el análisis; mostrar que el efecto no es estable.*
ROBUSTNESS: tuple[str, ...] = ("robust", "not_robust", "untested")

#: `DOC 07 §13`'s six data-governance requirements. Prerequisites, not features:
#: `§2` says *privacidad y contractual scope son prerequisitos* for the data mart.
GOVERNANCE: tuple[str, ...] = (
    "aggregation_or_deidentification", "tenant_consent_or_policy",
    "no_global_learning_from_private_projects_by_default",
    "retention_and_provenance", "data_quality_gates", "minimum_sample_sizes",
)

#: `DOC 07 §14`'s seven evaluations, required *antes de usuario final*.
EVALUATIONS: tuple[str, ...] = (
    "synthetic_with_known_truth", "semi_synthetic", "negative_controls",
    "refutation_tests", "stability_across_estimators",
    "uncertainty_calibration", "leakage_checks",
)

#: `DOC 07 §11`'s four tools, and why none is offered. The document's own reason:
#: *no ofrecer tools si no existe dataset/model registry compatible.*
FUTURE_TOOLS: dict[str, str] = {
    "causal_explain_change": "needs a cohort and an approved model; there is neither",
    "estimate_intervention_effect": "needs an estimator, which needs DoWhy and data",
    "causal_root_cause": "`DOC 07 §4.1` scopes it to processes with *telemetry causal "
                         "razonable*, and the platform records no construction outcomes",
    "compare_causal_hypotheses": "needs at least two approved models",
}


@dataclass(frozen=True)
class CausalModel:
    """`DOC 07 §3`'s ten declarations, and every one is required.

    *No permitir que un LLM invente un DAG causal y publique resultados como hecho.*
    A model with no declared confounders is one whose author did not think about them,
    and a model with no refuters cannot reach `refuted` — which is the only state an
    estimate may be published from.
    """

    id: str
    treatment: str
    outcome: str
    confounders: tuple[str, ...]
    graph_version: str
    data_version: str
    estimand: str
    estimator: str
    refuters: tuple[str, ...]
    mediators: tuple[str, ...] = ()
    selection_assumptions: tuple[str, ...] = ()
    state: str = "modelled"
    robustness: str = "untested"
    #: Who reviewed the DAG. `DOC 07 §10` requires a domain expert for a high-impact
    #: model, and an unreviewed one may not be approved.
    reviewed_by: Optional[str] = None
    #: Which of `GOVERNANCE`'s six the cohort satisfies.
    governance: tuple[str, ...] = ()
    created_at: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (("treatment", self.treatment), ("outcome", self.outcome),
                            ("graph_version", self.graph_version),
                            ("data_version", self.data_version),
                            ("estimand", self.estimand),
                            ("estimator", self.estimator)):
            if not str(value).strip():
                raise CausalError(
                    f"a causal model with no {name} is not a declared model — "
                    "`DOC 07 §3` lists ten declarations and this is one of them")
        if self.treatment == self.outcome:
            raise CausalError("the treatment and the outcome are the same variable")
        if not self.confounders:
            raise CausalError(
                "no confounders declared. `DOC 07 §3` requires them, and an empty "
                "list must be written as a deliberate claim — pass "
                "('none_identified',) and have a reviewer disagree with it in the "
                "open rather than by omission.")
        if not self.refuters:
            raise CausalError(
                "no refuters declared, so this model can never reach `refuted` — "
                "which `DOC 07 §9` makes the only state an estimate may be published "
                "from")
        if self.state not in PIPELINE:
            raise CausalError(f"{self.state!r} is not a pipeline state")
        if self.robustness not in ROBUSTNESS:
            raise CausalError(f"{self.robustness!r} is not a robustness state")
        unknown = sorted(set(self.governance) - set(GOVERNANCE))
        if unknown:
            raise CausalError(f"{unknown} are not governance requirements")

    @property
    def governance_gaps(self) -> tuple[str, ...]:
        """Which of `DOC 07 §13`'s six requirements this cohort does not satisfy."""
        return tuple(g for g in GOVERNANCE if g not in self.governance)

    @property
    def publishable(self) -> bool:
        """Whether an estimate from this model may be published at all.

        Four conditions, and any one of them missing is a refusal: the pipeline has
        reached `refuted` (`§5`), the refutation found it robust (`§9`), a domain
        expert reviewed the DAG (`§10`), and the cohort satisfies every governance
        requirement (`§13`).

        `not_robust` is **not** publishable as an effect — and it is still shown, as a
        finding that the effect is unstable. That is `§9`'s distinction and it is why
        `publishable` and *visible* are different questions.
        """
        return (self.state == "refuted" and self.robustness == "robust"
                and bool(self.reviewed_by) and not self.governance_gaps)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS causal_models (
    id                     TEXT PRIMARY KEY,
    treatment              TEXT NOT NULL,
    outcome                TEXT NOT NULL,
    confounders_json       TEXT NOT NULL DEFAULT '[]',
    mediators_json         TEXT NOT NULL DEFAULT '[]',
    selection_json         TEXT NOT NULL DEFAULT '[]',
    graph_version          TEXT NOT NULL,
    data_version           TEXT NOT NULL,
    estimand               TEXT NOT NULL,
    estimator              TEXT NOT NULL,
    refuters_json          TEXT NOT NULL DEFAULT '[]',
    state                  TEXT NOT NULL DEFAULT 'modelled',
    robustness             TEXT NOT NULL DEFAULT 'untested',
    reviewed_by            TEXT,
    governance_json        TEXT NOT NULL DEFAULT '[]',
    created_at             REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_causal_model_outcome
    ON causal_models(outcome, state);

CREATE TABLE IF NOT EXISTS causal_hypotheses (
    id          TEXT PRIMARY KEY,
    relation    TEXT NOT NULL,
    subject     TEXT NOT NULL,
    object      TEXT NOT NULL,
    model_id    TEXT,
    note        TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    UNIQUE(relation, subject, object)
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


def register(model: CausalModel) -> str:
    """Store a declared model. Always at `modelled`, whatever the caller asked.

    `DOC 07 §5`'s pipeline is walked by `advance`, and a model that could be posted
    straight to `refuted` would be one whose refutation nobody ran.
    """
    mid = model.id or f"cm_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO causal_models
               (id, treatment, outcome, confounders_json, mediators_json,
                selection_json, graph_version, data_version, estimand, estimator,
                refuters_json, state, robustness, reviewed_by, governance_json,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (mid, model.treatment, model.outcome,
             json.dumps(list(model.confounders)), json.dumps(list(model.mediators)),
             json.dumps(list(model.selection_assumptions)), model.graph_version,
             model.data_version, model.estimand, model.estimator,
             json.dumps(list(model.refuters)),
             "modelled", "untested", model.reviewed_by,
             json.dumps(sorted(model.governance)), model.created_at or time.time()))
        conn.commit()
    return mid


def get(model_id: str) -> Optional[CausalModel]:
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT * FROM causal_models WHERE id = ?",
                           (model_id,)).fetchone()
    if row is None:
        return None
    return CausalModel(
        id=row["id"], treatment=row["treatment"], outcome=row["outcome"],
        confounders=tuple(json.loads(row["confounders_json"] or "[]")),
        mediators=tuple(json.loads(row["mediators_json"] or "[]")),
        selection_assumptions=tuple(json.loads(row["selection_json"] or "[]")),
        graph_version=row["graph_version"], data_version=row["data_version"],
        estimand=row["estimand"], estimator=row["estimator"],
        refuters=tuple(json.loads(row["refuters_json"] or "[]")),
        state=row["state"], robustness=row["robustness"],
        reviewed_by=row["reviewed_by"],
        governance=tuple(json.loads(row["governance_json"] or "[]")),
        created_at=row["created_at"])


def advance(model_id: str, *, to: str,
            robustness: Optional[str] = None) -> tuple[str, str]:
    """Move a model along `DOC 07 §5`'s pipeline, one step at a time.

    `refuted` requires a `robustness` verdict, because reaching that state without one
    is the shape `DOC 07 §9` forbids: a result shown with no falsification behind it.
    """
    if to not in PIPELINE:
        raise CausalError(f"{to!r} is not a pipeline state")
    model = get(model_id)
    if model is None:
        raise CausalError(f"model {model_id!r} does not exist")
    index, target = PIPELINE.index(model.state), PIPELINE.index(to)
    if target != index + 1:
        raise CausalError(
            f"{model.state} → {to} skips a step; `DOC 07 §5` is "
            f"{' → '.join(PIPELINE)} and a skipped refutation is an unrefuted result")
    if to == "refuted":
        if robustness not in ("robust", "not_robust"):
            raise CausalError(
                "reaching `refuted` needs a verdict of `robust` or `not_robust` — "
                "`DOC 07 §9` requires the falsification, and `not_robust` is a result "
                "to show rather than a reason to stop")
    with _lock:
        conn = _connect()
        conn.execute(
            "UPDATE causal_models SET state = ?, robustness = ? WHERE id = ?",
            (to, robustness or model.robustness, model_id))
        conn.commit()
    return to, robustness or model.robustness


def review(model_id: str, *, by: str) -> None:
    """Record the domain expert's review of the DAG (`DOC 07 §10`)."""
    if not by.strip():
        raise CausalError(
            "a review needs a reviewer. `DOC 07 §10` requires a domain expert for a "
            "high-impact model, and an unattributed review is none.")
    with _lock:
        conn = _connect()
        cur = conn.execute("UPDATE causal_models SET reviewed_by = ? WHERE id = ?",
                           (by, model_id))
        if cur.rowcount == 0:
            raise CausalError(f"model {model_id!r} does not exist")
        conn.commit()


def hypothesise(*, relation: str, subject: str, object_: str, note: str = "",
                model_id: Optional[str] = None) -> str:
    """Record a causal relation in the semantic layer's vocabulary (`DOC 07 §8`).

    A `HYPOTHESIZED_CAUSE_OF` needs no model — that is what a hypothesis is. An
    `ESTIMATED_CAUSAL_EFFECT_ON` **requires a publishable one**: `§8` says the
    knowledge graph may describe hypotheses *pero no debe convertirlas en `CAUSES`
    approved sin causal-model evidence*, and an estimated-effect edge is that
    conversion.
    """
    relation_class(relation)
    if not subject.strip() or not object_.strip():
        raise CausalError("a relation needs both ends")
    if relation == "ESTIMATED_CAUSAL_EFFECT_ON":
        model = get(model_id or "")
        if model is None:
            raise CausalError(
                "an estimated-effect edge needs a model on record — `DOC 07 §8` "
                "forbids turning a hypothesis into an approved causal edge without "
                "causal-model evidence")
        if not model.publishable:
            raise CausalError(
                f"model {model.id} is not publishable: state={model.state}, "
                f"robustness={model.robustness}, reviewed={bool(model.reviewed_by)}, "
                f"governance gaps={list(model.governance_gaps)}")
    if relation == "COMPUTATIONALLY_DEPENDS_ON" and model_id:
        raise CausalError(
            "a computational dependency has no causal model, and attaching one would "
            "be `DOC 07 §12`'s violation: the PHPP formula DAG is never causal proof")
    hid = f"ch_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT OR REPLACE INTO causal_hypotheses
               (id, relation, subject, object, model_id, note, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (hid, relation, subject, object_, model_id, note, time.time()))
        conn.commit()
    return hid


def hypotheses(*, relation: str = "") -> tuple[dict[str, Any], ...]:
    sql = ["SELECT * FROM causal_hypotheses"]
    args: list[Any] = []
    if relation:
        relation_class(relation)
        sql.append("WHERE relation = ?")
        args.append(relation)
    sql.append("ORDER BY created_at")
    with _lock:
        conn = _connect()
        rows = conn.execute(" ".join(sql), args).fetchall()
    return tuple({
        "id": r["id"], "relation": r["relation"], "subject": r["subject"],
        "object": r["object"], "model_id": r["model_id"], "note": r["note"],
        "claim_class": relation_class(r["relation"]),
    } for r in rows)


def publish(model_id: str, *, label: str, effect: Any,
            confidence_interval: Optional[tuple[float, float]] = None,
            refutation_summary: str = "", unit: Optional[str] = None):
    """Mint the causal evidence ref for a model's estimate.

    Refuses unless the model is publishable, which folds `DOC 07 §5`, `§9`, `§10` and
    `§13` into one gate — and then hands off to `evidence.causal_ref`, which refuses
    again without a refutation summary. Two doors, deliberately: the model's state is a
    claim about the process and the ref's fields are a claim about the result, and a
    process that reached `refuted` can still be asked to publish a ref with the
    refutation left blank.
    """
    model = get(model_id)
    if model is None:
        raise CausalError(f"model {model_id!r} does not exist")
    if not model.publishable:
        raise CausalError(
            f"model {model_id} is not publishable: state={model.state}, "
            f"robustness={model.robustness}, reviewed={bool(model.reviewed_by)}, "
            f"governance gaps={list(model.governance_gaps)}. `DOC 07 §9`: a "
            "`not_robust` result is shown as unstable, never published as an effect.")
    from .. import evidence

    return evidence.causal_ref(
        label=label, method=model.estimator, model_id=model.id,
        data_version=model.data_version, estimand=model.estimand, effect=effect,
        confidence_interval=confidence_interval,
        assumptions_ref=f"graph:{model.graph_version}",
        refutation_summary=refutation_summary, unit=unit)
