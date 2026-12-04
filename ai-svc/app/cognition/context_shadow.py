"""The part of #150's finding that can be closed without changing an answer.

WHAT #150 FOUND

Two mechanisms could carry Brain C and Brain D into an answer — a tool, and F7's
context assembler — and **neither was wired**. The tool half is blocked: `DOC 07 §11`'s
rule for the causal tools applies to these too, and Brain D's store is write-only
because nothing promotes an experience. The assembler half is blocked by something
else entirely: wiring it changes **every answer the platform gives**, which is a phase
with a measurement in front of it, not a correction.

So this closes the third thing, which is neither of those and is what actually makes
the finding actionable: `assembler.py` had **no caller at all**, so nobody could say
what it would inject, at what cost, or whether the four budgets F7 derived are the
right size. Now something calls it, after the turn is persisted, and records the
answer.

WHY A SHADOW, AND WHY THIS IS THE THIRD ONE

F3 shadowed the plan, J1 shadowed the decision, and both for the same reason: the
comparison is the thing you need *before* you are allowed to change behaviour, and a
shadow buys it at the price of a row. `DOC 09 §9`'s budgets are the claim being
tested — *no concatenar todo lo encontrado* — and this is the first thing in the
programme able to say whether they bind on real traffic or are generous enough never
to matter.

It answers three questions the handoff currently answers with "unknown":

  * **how much context would be injected**, per source, against the 1 000 tokens F7
    anchored on — and whether any source is dropping items at that size;
  * **whether Brain C has anything to say** on a real turn, which is the first
    evidence either way since F5 built it;
  * **exactly how empty Brain D is**, as a number: candidates written versus
    retrievable, which is the write-only state made dated and countable rather than
    argued from the code.

WHAT IT DOES NOT DO

It does not inject anything. `shadow_context` returns a record and the caller
discards it, asserted the same way J1's does. It does not promote an experience, and
it does not decide that the budgets are right — it measures them so somebody can.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

from .. import sqlite_store
from ..settings import settings
from . import assembler as _assembler

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

#: How many items each source is asked for before the budget decides. Deliberately
#: generous: the point is to learn whether the budget binds, and a gather capped at
#: the budget could never show it dropping anything.
GATHER_LIMIT = 40


@dataclass(frozen=True)
class SourceOffer:
    """What one of `DOC 09 §9`'s four sources had to say, before budgeting."""

    name: str
    offered: int
    #: Why it offered nothing, when it offered nothing. An empty source and a broken
    #: one look identical in a count, and the difference is the whole finding here:
    #: Brain D is not quiet, it is **unreachable**.
    reason: str = ""


@dataclass(frozen=True)
class ContextRecord:
    """One turn's worth of context that was assembled and not used."""

    turn_id: str
    offers: tuple[SourceOffer, ...]
    spent: Mapping[str, int]
    dropped: Mapping[str, int]
    budget: Mapping[str, int]
    total_tokens: int
    #: Brain D's emptiness, counted rather than asserted: how many experiences exist
    #: at all, and how many are retrievable. The gap is the promotion path nobody has
    #: wired, and this is the number that dates it.
    experiences_total: int = 0
    experiences_retrievable: int = 0
    error: str = ""

    def summary(self) -> str:
        if self.error:
            return f"context shadow unavailable ({self.error})"
        parts = [f"{o.name}={o.offered}" + (f" ({o.reason})" if o.reason else "")
                 for o in self.offers]
        return (f"{self.total_tokens} tokens of {sum(self.budget.values())}; "
                + ", ".join(parts))


def gather(*, owner: str, scope: str, project_id: Optional[str] = None,
           signature: str = "", intent: str = "",
           available_tools: tuple[str, ...] = ()) -> tuple[
               dict[str, list[str]], tuple[SourceOffer, ...], int, int]:
    """Ask each of the four sources what it would contribute to this turn.

    Every reader is wrapped: a source that raises contributes nothing and says so,
    because a shadow that can fail the turn it observes is worse than no shadow.
    `DOC 09 §9`'s four are `working`, `temporal`, `experience`, `memories`, and they
    are gathered in that order for no reason other than that the assembler budgets
    them in it.
    """
    sources: dict[str, list[str]] = {name: [] for name in _assembler.SOURCES}
    offers: list[SourceOffer] = []
    total = retrievable = 0

    # working — the turn's own open obligations, from F1's task graph.
    try:
        from . import task_graph

        children = task_graph.children(signature) if signature else []
        sources["working"] = [f"{c.objective}: {c.state}" for c in children
                              ][:GATHER_LIMIT]
        offers.append(SourceOffer("working", len(sources["working"]),
                                  "" if sources["working"] else "no open operations"))
    except Exception as exc:  # noqa: BLE001 — a recorder never raises into a turn
        offers.append(SourceOffer("working", 0, f"{type(exc).__name__}"))

    # temporal — Brain C. The first evidence either way since F5 built it.
    try:
        from . import temporal

        now = time.time()
        facts = temporal.facts_at(owner=owner, as_of=now, known_at=now,
                                  project_id=project_id)
        sources["temporal"] = [
            f"{f.subject} {f.predicate} {f.value}" for f in facts][:GATHER_LIMIT]
        offers.append(SourceOffer(
            "temporal", len(sources["temporal"]),
            "" if sources["temporal"] else "Brain C holds no current fact for this "
                                           "owner"))
    except Exception as exc:  # noqa: BLE001
        offers.append(SourceOffer("temporal", 0, f"{type(exc).__name__}"))

    # experience — Brain D, and the number that dates the write-only finding.
    try:
        from . import experience as _xp

        tips = _xp.retrieve(signature=signature, intent=intent, owner=owner,
                            available_tools=available_tools)
        # `strategy` is a TUPLE of lines — `DOC 04 §10` caps a tip at one to three
        # compact ones — so it is joined rather than stringified, which would put
        # a Python repr in front of a model.
        sources["experience"] = ["; ".join(t.experience.strategy)
                                 for t in tips][:GATHER_LIMIT]
        total, retrievable = _experience_counts(owner)
        reason = ""
        if not sources["experience"]:
            reason = (f"{retrievable} retrievable of {total} written — nothing in "
                      "`app/` promotes an experience, so `RETRIEVABLE` matches no row"
                      if total else "no experience has been extracted yet")
        offers.append(SourceOffer("experience", len(sources["experience"]), reason))
    except Exception as exc:  # noqa: BLE001
        offers.append(SourceOffer("experience", 0, f"{type(exc).__name__}"))

    # memories — the blocks the answer path already carries.
    try:
        from .. import memory

        blocks = memory.get_blocks(scope)
        sources["memories"] = [f"{k}: {v}" for k, v in blocks.items()][:GATHER_LIMIT]
        offers.append(SourceOffer("memories", len(sources["memories"]),
                                  "" if sources["memories"] else "no blocks for this "
                                                                 "scope"))
    except Exception as exc:  # noqa: BLE001
        offers.append(SourceOffer("memories", 0, f"{type(exc).__name__}"))

    return sources, tuple(offers), total, retrievable


def _experience_counts(owner: str) -> tuple[int, int]:
    """How many experiences exist, and how many could ever be retrieved.

    Read through `experience.RETRIEVABLE` rather than the literal `'approved'`, for
    the reason F8 recorded when it found the constant decorative: a count that does
    not use the constant it describes cannot notice the constant widening.
    """
    from . import experience as _xp

    conn = _xp._connect()  # noqa: SLF001 — one read, and the module owns the schema
    placeholders = ",".join("?" * len(_xp.RETRIEVABLE))
    with _xp._lock:  # noqa: SLF001
        total = conn.execute("SELECT COUNT(*) AS n FROM experience_items").fetchone()
        ok = conn.execute(
            f"SELECT COUNT(*) AS n FROM experience_items WHERE status IN "
            f"({placeholders})", sorted(_xp.RETRIEVABLE)).fetchone()
    return int(total["n"]), int(ok["n"])


def shadow_context(*, turn_id: str, owner: str, scope: str,
                   project_id: Optional[str] = None, signature: str = "",
                   intent: str = "",
                   available_tools: tuple[str, ...] = ()) -> Optional[ContextRecord]:
    """Assemble the context this turn would have had, record it, return it to nobody.

    `None` when the shadow could not run at all. Never raises: the caller is
    `turn_tasks`, which exists to record a turn rather than to risk one.
    """
    try:
        sources, offers, total, retrievable = gather(
            owner=owner, scope=scope, project_id=project_id, signature=signature,
            intent=intent, available_tools=available_tools)
        assembled = _assembler.assemble(sources)
        record = ContextRecord(
            turn_id=turn_id, offers=offers, spent=dict(assembled.spent),
            dropped=dict(assembled.dropped), budget=dict(assembled.budget),
            total_tokens=assembled.total_tokens,
            experiences_total=total, experiences_retrievable=retrievable)
        _record(record)
        return record
    except Exception as exc:  # noqa: BLE001 — see the docstring
        return ContextRecord(turn_id=turn_id, offers=(), spent={}, dropped={},
                             budget={}, total_tokens=0,
                             error=f"{type(exc).__name__}: {exc}"[:200])


@dataclass
class Rollup:
    """What the shadow has learned so far, across turns.

    The question `DOC 09 §9` cannot answer from a single turn: **do the budgets
    bind?** A source that never drops an item is a source whose budget is generous
    enough to be arbitrary, and one that drops on most turns is one whose budget is
    the thing deciding what an answer sees.
    """

    turns: int = 0
    mean_tokens: float = 0.0
    per_source_offered: dict[str, int] = field(default_factory=dict)
    per_source_dropped: dict[str, int] = field(default_factory=dict)
    turns_with_a_drop: int = 0
    silent_sources: tuple[str, ...] = ()


def rollup() -> Rollup:
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT total_tokens, offers_json, dropped_json FROM context_shadow "
            "WHERE error = ''").fetchall()
    if not rows:
        return Rollup()
    offered: dict[str, int] = {n: 0 for n in _assembler.SOURCES}
    dropped: dict[str, int] = {n: 0 for n in _assembler.SOURCES}
    with_drop = 0
    for row in rows:
        for entry in json.loads(row["offers_json"]):
            offered[entry["name"]] = offered.get(entry["name"], 0) + entry["offered"]
        losses = json.loads(row["dropped_json"])
        if any(losses.values()):
            with_drop += 1
        for name, n in losses.items():
            dropped[name] = dropped.get(name, 0) + int(n)
    return Rollup(
        turns=len(rows),
        mean_tokens=sum(r["total_tokens"] for r in rows) / len(rows),
        per_source_offered=offered, per_source_dropped=dropped,
        turns_with_a_drop=with_drop,
        silent_sources=tuple(n for n in _assembler.SOURCES if offered.get(n, 0) == 0))


# ── the store ────────────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS context_shadow (
    id                       TEXT PRIMARY KEY,
    turn_id                  TEXT NOT NULL,
    offers_json              TEXT NOT NULL,
    spent_json               TEXT NOT NULL,
    dropped_json             TEXT NOT NULL,
    budget_json              TEXT NOT NULL,
    total_tokens             INTEGER NOT NULL,
    experiences_total        INTEGER NOT NULL DEFAULT 0,
    experiences_retrievable  INTEGER NOT NULL DEFAULT 0,
    error                    TEXT NOT NULL DEFAULT '',
    created_at               REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_context_shadow_turn ON context_shadow(turn_id);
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


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def _record(record: ContextRecord) -> str:
    row_id = f"cs_{uuid.uuid4().hex[:16]}"
    with _lock:
        conn = _connect()
        conn.execute(
            """INSERT INTO context_shadow
               (id, turn_id, offers_json, spent_json, dropped_json, budget_json,
                total_tokens, experiences_total, experiences_retrievable, error,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (row_id, record.turn_id,
             json.dumps([{"name": o.name, "offered": o.offered, "reason": o.reason}
                         for o in record.offers]),
             json.dumps(dict(record.spent)), json.dumps(dict(record.dropped)),
             json.dumps(dict(record.budget)), record.total_tokens,
             record.experiences_total, record.experiences_retrievable,
             record.error, time.time()))
        conn.commit()
    return row_id


def records(turn_id: str = "") -> tuple[dict[str, Any], ...]:
    sql = ["SELECT * FROM context_shadow"]
    args: list[Any] = []
    if turn_id:
        sql.append("WHERE turn_id = ?")
        args.append(turn_id)
    sql.append("ORDER BY created_at")
    with _lock:
        conn = _connect()
        return tuple(dict(r) for r in conn.execute(" ".join(sql), args).fetchall())
