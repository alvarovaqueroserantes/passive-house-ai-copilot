"""`DOC 18 §12` shadow mode: run the provider beside the rule, record, change nothing.

J1's gate is *calibración y accuracy por slice conocidas; **ningún efecto en
producción***, and the second half is the one this module is built around. A shadow
comparison runs **after the turn is already persisted**, its result is written to a
table and returned to nobody, and every failure path ends in a recorded row rather than
an exception — the same construction F3 used for the plan shadow and for the same
reason: a recorder that can cost a reader an answer is not worth having.

WHAT A SHADOW RUN CAN AND CANNOT MEASURE

It can measure **agreement** with the rule, the provider's confidence distribution, its
latency, and how often it fails to answer at all. Those are real and they are what J1
needs to decide whether J2 is safe.

It cannot measure **accuracy**, and the distinction is the whole reason this docstring
exists. Agreement with `planner.route` is agreement with a keyword classifier that
`DOC 05 §8` names as an optimisation target precisely because it is expected to be
wrong sometimes. Where the two disagree, this table says *they disagreed* — it does not
say who was right, and nothing here will. `DOC 18 §11` wants ≥1 000 **labelled**
microdecisions for the official benchmark and active control. A human-label queue now
exists, but there are no production labels and no assigned reviewer. The column is
therefore called `agreed`, never `correct`.

`calibration.report` needs `Outcome(answer, correct)` and correct is a label. The
human-label queue is implemented, but no production labels exist in this store. J2's
small exploratory cohort is not the ≥1,000-label official benchmark/control set from
`DOC 18 §11`; J0-2 remains open for that set.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from .. import sqlite_store
from ..settings import settings
from .base import DecisionModel
from .policies import policy
from .rules_adapter import RuleDecisionModel
from .schemas import DecisionError, Question

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


@dataclass(frozen=True)
class Comparison:
    """One decision, answered twice. Never returned to a turn."""

    decision_id: str
    rule_value: Any
    jev_value: Any
    #: `None` when the provider did not answer at all — which is a measurement, not a
    #: gap. A provider that times out on one turn in five is a fact J2 needs.
    jev_confidence: Optional[float]
    agreed: Optional[bool]
    #: What the policy WOULD have done with that confidence. Recorded rather than
    #: acted on: every threshold is 1.01 today, so this reads `fallback` for every
    #: row, and that is the shape of J1's gate rather than a defect.
    would_have: str
    latency_ms: float
    error: str = ""

    def summary(self) -> str:
        if self.error:
            return f"{self.decision_id}: provider unavailable ({self.error})"
        return (f"{self.decision_id}: rule={self.rule_value!r} "
                f"jev={self.jev_value!r} agreed={self.agreed} "
                f"confidence={self.jev_confidence} would_have={self.would_have}")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_shadow (
    id             TEXT PRIMARY KEY,
    turn_id        TEXT,
    decision_id    TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    model_version  TEXT NOT NULL,
    rule_value     TEXT NOT NULL,
    jev_value      TEXT,
    jev_confidence REAL,
    agreed         INTEGER,
    would_have     TEXT NOT NULL,
    latency_ms     REAL NOT NULL,
    error          TEXT NOT NULL DEFAULT '',
    state_hash     TEXT NOT NULL,
    created_at     REAL NOT NULL,
    -- The label, and it is the ONLY column in this table that carries ground truth.
    -- Everything else is what two answerers said; this is what was actually right,
    -- written by a person. NULL means unlabelled, which is every row until somebody
    -- looks. `label_candidates()` samples answered rows, including agreements;
    -- `disagreements()` remains a separate triage queue.
    labelled_value TEXT,
    labelled_by    TEXT,
    labelled_at    REAL
);
CREATE INDEX IF NOT EXISTS idx_decision_shadow_decision
    ON decision_shadow(decision_id, created_at);
CREATE INDEX IF NOT EXISTS idx_decision_shadow_replay
    ON decision_shadow(turn_id, decision_id, model_version, policy_version);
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


def compare(question: Question, state: Mapping[str, Any], *,
            turn_id: str = "", model: Optional[DecisionModel] = None) -> Comparison:
    """Answer once with the rule and once with the provider, and say what differed.

    The rule's answer is computed **first and unconditionally**, so that a provider
    failure costs nothing: by the time the provider is asked, the value that would
    have been used already exists.
    """
    rule = policy(question.decision_id)
    rule_batch = RuleDecisionModel().evaluate(state, [question])
    rule_value = rule_batch.answers[0].value

    started = time.perf_counter()
    jev_value: Any = None
    confidence: Optional[float] = None
    error = ""
    try:
        provider = model if model is not None else _provider()
        answer = provider.evaluate(state, [question]).answers[0]
        jev_value, confidence = answer.value, answer.confidence
    except Exception as exc:  # noqa: BLE001 — a shadow records failures, never raises
        error = f"{type(exc).__name__}: {exc}"[:300]
    elapsed = (time.perf_counter() - started) * 1000.0

    return Comparison(
        decision_id=question.decision_id,
        rule_value=rule_value, jev_value=jev_value, jev_confidence=confidence,
        agreed=None if error else (jev_value == rule_value),
        would_have=rule.decide_action(confidence if confidence is not None else 0.0),
        latency_ms=round(elapsed, 3), error=error)


def _provider():
    from .jev_adapter import JevDecisionModel

    return JevDecisionModel()


def record(comparison: Comparison, *, turn_id: str, state_hash: str,
           model_version: str = "") -> str:
    """Persist one logical turn/decision/cohort observation. Returns its id.

    A recovered shadow job may run after its first insert but before its own
    JOB_DONE was written. Reusing the first row preserves its human label and
    prevents that replay from becoming a second promotion observation. Calls
    without a turn id are independent, as standalone probes have no replay key.
    """
    rule = policy(comparison.decision_id)
    pinned_model = model_version or settings.JEV_MODEL
    row_id = f"ds_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        existing = _existing_observation(
            conn, turn_id=turn_id, decision_id=comparison.decision_id,
            model_version=pinned_model, policy_version=rule.version)
        if existing is not None:
            return str(existing["id"])
        conn.execute(
            """INSERT INTO decision_shadow
               (id, turn_id, decision_id, policy_version, model_version, rule_value,
                jev_value, jev_confidence, agreed, would_have, latency_ms, error,
                state_hash, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row_id, turn_id, comparison.decision_id, rule.version,
             pinned_model,
             json.dumps(comparison.rule_value, default=str),
             None if comparison.jev_value is None
             else json.dumps(comparison.jev_value, default=str),
             comparison.jev_confidence,
             None if comparison.agreed is None else int(comparison.agreed),
             comparison.would_have, comparison.latency_ms, comparison.error,
             state_hash, time.time()))
        conn.commit()
    return row_id


def _existing_observation(conn: sqlite3.Connection, *, turn_id: str,
                          decision_id: str, model_version: str,
                          policy_version: str) -> Optional[sqlite3.Row]:
    """The first row for a replay key; caller holds `_lock`."""
    if not turn_id:
        return None
    return conn.execute(
        "SELECT * FROM decision_shadow WHERE turn_id = ? AND decision_id = ? "
        "AND model_version = ? AND policy_version = ? "
        "ORDER BY created_at ASC, id ASC LIMIT 1",
        (turn_id, decision_id, model_version, policy_version)).fetchone()


def _replayed_comparison(*, turn_id: str, decision_id: str,
                         model_version: str, policy_version: str
                         ) -> Optional[Comparison]:
    """Reuse a committed answer, including an error, without paying JEV twice."""
    with _lock:
        row = _existing_observation(
            _connect(), turn_id=turn_id, decision_id=decision_id,
            model_version=model_version, policy_version=policy_version)
    if row is None:
        return None
    return Comparison(
        decision_id=row["decision_id"],
        rule_value=json.loads(row["rule_value"]),
        jev_value=(json.loads(row["jev_value"])
                   if row["jev_value"] is not None else None),
        jev_confidence=row["jev_confidence"],
        agreed=(None if row["agreed"] is None else bool(row["agreed"])),
        would_have=row["would_have"], latency_ms=row["latency_ms"],
        error=row["error"])


def _canonical_sql(where: str, projection: str, tail: str = "") -> str:
    """One first-persisted row per logical observation, including old duplicates.

    All three SQL fragments are constants owned by this module, never caller text.
    Empty/null turn ids are standalone comparisons and retain their distinct ids.
    The rank is computed before filtering by success or label, so a replay that
    changed outcome cannot make one turn both an answer and an outage.
    """
    return (
        "WITH ranked AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY "
        "decision_id, model_version, policy_version, "
        "COALESCE(NULLIF(turn_id, ''), id) ORDER BY created_at, id) "
        "AS replay_rank FROM decision_shadow WHERE " + where + ") "
        "SELECT " + projection + " FROM ranked WHERE replay_rank = 1 " + tail)


def disagreements(decision_id: str = "", *, limit: int = 200
                  ) -> tuple[dict[str, Any], ...]:
    """A triage list of rows where the rule and provider disagree.

    This is a triage queue, not a statistically representative sample for promotion.

    `DOC 18 §11` requires at least 1,000 labelled microdecisions for a promotion
    decision. Disagreements are useful for human triage, but labelling them alone
    biases accuracy because agreements can also be jointly wrong.

    What this does not do is decide the label. `DOC 18 §11` puts labelling outside
    the model and a metric that grades its own homework is not a metric.
    """
    where = []
    args: list[Any] = []
    if decision_id:
        where.append("decision_id = ?")
        args.append(decision_id)
    sql = _canonical_sql(
        " AND ".join(where) or "1 = 1", "*",
        "AND agreed = 0 AND labelled_value IS NULL "
        "ORDER BY created_at, id LIMIT ?")
    args.append(int(limit))
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, args).fetchall()
    return tuple({
        "id": r["id"], "decision_id": r["decision_id"], "turn_id": r["turn_id"],
        "rule_value": json.loads(r["rule_value"]),
        "jev_value": json.loads(r["jev_value"]) if r["jev_value"] else None,
        "jev_confidence": r["jev_confidence"], "state_hash": r["state_hash"],
    } for r in rows)


def label_candidates(decision_id: str, *, model_version: str | None = None,
                     policy_version: str | None = None,
                     limit: int = 200) -> tuple[dict[str, Any], ...]:
    """An unlabelled random sample of answered rows, including agreements.

    This is the queue for estimating correctness. `disagreements()` remains a separate
    triage queue and must not be used as the denominator for selective accuracy.
    """
    where = ["decision_id = ?"]
    args: list[Any] = [decision_id]
    if model_version is not None:
        where.append("model_version = ?")
        args.append(model_version)
    if policy_version is not None:
        where.append("policy_version = ?")
        args.append(policy_version)
    sql = _canonical_sql(
        " AND ".join(where), "*",
        "AND error = '' AND jev_value IS NOT NULL "
        "AND labelled_value IS NULL ORDER BY RANDOM() LIMIT ?")
    args.append(max(0, min(200, int(limit))))
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, args).fetchall()
    return tuple({
        "id": r["id"], "decision_id": r["decision_id"], "turn_id": r["turn_id"],
        "rule_value": json.loads(r["rule_value"]),
        "jev_value": json.loads(r["jev_value"]),
        "agreed": bool(r["agreed"]), "jev_confidence": r["jev_confidence"],
        "state_hash": r["state_hash"], "model_version": r["model_version"],
        "policy_version": r["policy_version"],
    } for r in rows)


def label(row_id: str, *, correct_value: Any, by: str) -> None:
    """Record which side was right. A label needs an author or it is an opinion."""
    if not (by or "").strip():
        raise DecisionError(
            "a label needs whoever made it. `DOC 18 §11` puts labelling outside the "
            "model, and an unattributed label cannot be disputed or re-checked.")
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT error, jev_value FROM decision_shadow WHERE id = ?",
            (row_id,)).fetchone()
        if row is None:
            raise DecisionError(f"no shadow row {row_id!r}")
        if row["error"] or row["jev_value"] is None:
            raise DecisionError(
                "only a successful provider answer can receive a correctness label")
        conn.execute(
            "UPDATE decision_shadow SET labelled_value = ?, labelled_by = ?, "
            "labelled_at = ? WHERE id = ?",
            (json.dumps(correct_value, default=str), by, time.time(), row_id))
        conn.commit()


def outcomes(decision_id: str, *, model_version: str | None = None,
             policy_version: str | None = None) -> tuple[Any, ...]:
    """Labelled rows as `calibration.Outcome`s, and **only** labelled rows.

    This is the bridge J0 left unbuildable: `calibration.report` needs
    `Outcome(answer, correct)` and correct is a label. Unlabelled rows are excluded
    rather than assumed agreed — treating agreement as correctness is the one thing
    this module refuses to do.

    Each outcome carries its row id as `outcome_id`. That is what lets the promotion
    gate keep the answers that chose a threshold apart from the answers that judge it
    (`bounds.split_outcomes`, `promotion.evaluate_promotion`'s `selection_ids`): a row
    id is assigned once, at `record()`, and never changes.
    """
    from .calibration import Outcome
    from .schemas import DecisionAnswer

    where = ["decision_id = ?"]
    args: list[str] = [decision_id]
    if model_version is not None:
        where.append("model_version = ?")
        args.append(model_version)
    if policy_version is not None:
        where.append("policy_version = ?")
        args.append(policy_version)
    sql = _canonical_sql(
        " AND ".join(where), "*",
        "AND error = '' AND labelled_value IS NOT NULL "
        "AND jev_value IS NOT NULL ORDER BY created_at, id")
    with _lock:
        conn = _connect()
        rows = conn.execute(sql, args).fetchall()
    out = []
    for r in rows:
        jev = json.loads(r["jev_value"])
        out.append(Outcome(
            answer=DecisionAnswer(
                decision_id=r["decision_id"], value=jev,
                confidence=r["jev_confidence"] or 0.0, model="jev",
                model_version=r["model_version"],
                policy_version=r["policy_version"]),
            correct=(jev == json.loads(r["labelled_value"])),
            outcome_id=r["id"]))
    return tuple(out)


def answered_count(decision_id: str, *, model_version: str,
                   policy_version: str) -> int:
    """Distinct successful turns in exactly one decision/model/policy cohort."""
    with _lock:
        conn = _connect()
        row = conn.execute(
            _canonical_sql(
                "decision_id = ? AND model_version = ? AND policy_version = ?",
                "COUNT(*) AS n", "AND error = '' AND jev_value IS NOT NULL"),
            (decision_id, model_version, policy_version)).fetchone()
    return int(row["n"])


def unavailable_count(decision_id: str, *, model_version: str,
                      policy_version: str) -> int:
    """Distinct unavailable turns for the exact pinned cohort."""
    with _lock:
        conn = _connect()
        row = conn.execute(
            _canonical_sql(
                "decision_id = ? AND model_version = ? AND policy_version = ?",
                "COUNT(*) AS n", "AND (error <> '' OR jev_value IS NULL)"),
            (decision_id, model_version, policy_version)).fetchone()
    return int(row["n"])


@dataclass(frozen=True)
class SliceReport:
    """`DOC 18 §13` J1 asks for *accuracy por slice*. This is what a shadow can give.

    `agreement` is not accuracy and the field is named for what it is. `unavailable`
    is the provider failing to answer, which `DOC 18 §20` makes a first-class outcome
    rather than a hole in the data.
    """

    decision_id: str
    n: int
    agreement: Optional[float]
    unavailable: int
    mean_confidence: Optional[float]
    p95_latency_ms: Optional[float]
    #: How many answered rows a person has settled, and how many are waiting.
    #: Correctness sampling includes agreements because both answerers can be wrong.
    labelled: int = 0
    awaiting_label: int = 0


def slice_report(decision_id: str) -> SliceReport:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            _canonical_sql(
                "decision_id = ?",
                "agreed, jev_value, jev_confidence, latency_ms, error, labelled_value"),
            (decision_id,)).fetchall()
    total = len(rows)
    answered = [r for r in rows if not r["error"] and r["jev_value"] is not None]
    latencies = sorted(r["latency_ms"] for r in rows)
    return SliceReport(
        decision_id=decision_id, n=total,
        agreement=(sum(1 for r in answered if r["agreed"]) / len(answered)
                   if answered else None),
        unavailable=total - len(answered),
        mean_confidence=(sum(r["jev_confidence"] or 0.0 for r in answered)
                         / len(answered) if answered else None),
        p95_latency_ms=(latencies[min(len(latencies) - 1,
                                      int(0.95 * len(latencies)))]
                        if latencies else None),
        labelled=sum(1 for r in answered if r["labelled_value"] is not None),
        awaiting_label=sum(1 for r in rows
                           if not r["error"] and r["jev_value"] is not None
                           and r["labelled_value"] is None))


def shadow_turn(*, turn_id: str, questions: Sequence[Question],
                state: Mapping[str, Any]) -> tuple[Comparison, ...]:
    """The entry point a turn recorder calls. Never raises, never returns a value to it.

    Gated three times, and each gate is a different question: is the feature on, is
    the provider reachable, and did sampling select this turn. `DOC 08 §16`'s sampling
    argument applies here because a shadow costs real money per turn.
    """
    from .jev_adapter import available
    from .policies import policy
    from .projection import projection_hash

    ok, why = available()
    if not ok:
        return ()
    if not _sampled(turn_id):
        return ()
    out: list[Comparison] = []
    for question in questions:
        try:
            rule = policy(question.decision_id)
            replay = _replayed_comparison(
                turn_id=turn_id, decision_id=question.decision_id,
                model_version=settings.JEV_MODEL, policy_version=rule.version)
            if replay is not None:
                out.append(replay)
                continue
            # `DOC 18 §14`: *el hash del estado proyectado se persiste para
            # auditoría*. Per question, not per batch, because two decisions in one
            # batch project the same raw state differently — and the hash is only
            # worth storing if it identifies what the model was actually shown.
            digest = projection_hash(rule, state)
            comparison = compare(question, state, turn_id=turn_id)
            record(comparison, turn_id=turn_id, state_hash=digest)
            out.append(comparison)
        except DecisionError:
            # A malformed question or an ungoverned decision is a defect in the
            # caller, not a provider failure, and it must still not reach the turn.
            continue
    return tuple(out)


def _sampled(turn_id: str) -> bool:
    """Deterministic on the turn id, so a replay shadows the same turns.

    A random draw would make two runs over the same traffic disagree about which
    turns were measured, which is the property `DOC 18 §11`'s benchmark cannot have.
    """
    rate = max(0.0, min(1.0, settings.JEV_SHADOW_SAMPLE))
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    digest = int(uuid.uuid5(uuid.NAMESPACE_URL, turn_id or "").hex[:8], 16)
    return (digest % 10_000) < int(rate * 10_000)
