"""The caller that gives Brain C something real to hold: memory block history.

WHY THIS AND NOT A RESEARCH PIPELINE

`DOC 02 §11` wants `web_research` to produce episodes with extracted claims, and
`DOC 02 §12` wants project documents to become episodes with bindings. Both need claim
extraction from text, which is `EXTRACT_CLAIMS`, which needs a model, which is F6. A
temporal store with no writer would be one more store in this repository built without
a caller, and the task ledger was deleted for exactly that.

So this phase wires the writer that needs no model at all.

THE DEFECT

`app/memory.py` keeps five blocks per scope, two of them named `decisions_log` and
`assumptions`. Its write is:

    ON CONFLICT(scope, label) DO UPDATE SET value = excluded.value

which is `DOC 02 §1`'s incorrect representation exactly — *"un store que conserva sólo
el último valor pierde contexto crítico"* — applied to the one store whose labels are
literally *decisions* and *assumptions*. When a project's airtightness target moves
from 0.60 to 0.45, the 0.60 is gone, and so is the date, and so is the reason. `DOC 02`
opens and closes on that question: *what changed, when, and what did we believe when we
advised?*

WHAT THIS DOES AND DOES NOT DO

It does not replace the block. The block stays pinned in the prompt, capped at 800
characters, and the answer path reads it exactly as before: `DOC 02 §4` — Brain C *"no
replica"*. This records the block's **history**, which the overwrite discards, and it
does it after the write has already succeeded.

It does not extract anything. The fact is *this project stated this text for this
label, from this time* — subject, predicate and object all known without inference. A
paragraph is not turned into triples here, because that is a model's judgement and this
module has no model.

It cannot cost a memory write. Every entry point is wrapped: losing a history row is a
gap in the audit trail, and losing the note the user asked to keep is a defect. Same
rule as `turn_tasks.py`, for the same reason.
"""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Callable, Optional, TypeVar

from . import temporal as _temporal

log = logging.getLogger(__name__)
_T = TypeVar("_T")


def _safe(fn: Callable[[], _T], what: str, default: _T) -> _T:
    try:
        return fn()
    except Exception:  # pragma: no cover - the point is that nothing escapes
        log.warning("project history: %s failed", what, exc_info=True)
        return default


def _predicate_for(label: str) -> str:
    """`RECORDS_<LABEL>` for a canonical block, `RECORDS_NOTE` for a coined one.

    `memory.upsert_block` says the model may coin a useful label and keeps it. A coined
    label must not mint a predicate: `DOC 02 §2.2` permits a learned vocabulary layer
    only after curation, and a predicate invented mid-turn is a global type created by
    an LLM. So the label travels in the episode's metadata instead, where it is
    readable without being schema.
    """
    from .. import memory as _memory
    if label in _memory.BLOCK_LABELS:
        return f"RECORDS_{label.upper()}"
    return "RECORDS_NOTE"


def record_block(*, scope: str, label: str, value: str, owner: str,
                 source_type: str = "conversation",
                 now: Optional[float] = None) -> Optional[str]:
    """Record one memory-block write as an episode and a fact. Returns the fact id.

    `None` whenever nothing was recorded, which includes every refusal: no owner, no
    label, an empty value, or a store that would not take it. A caller does not check
    the result — it is an observation, not a step.

    **The memory scope is the isolation key, and it is the only one.** A block's scope
    is a conversation id, or a project id when one is set — `deps.require_own_memory_scope`
    resolves it against whichever table names it and refuses one that neither does. So
    it is already exactly what `knowledge_facts.project_id` means here: *the durable
    context this statement belongs to*. Deriving a second key from the turn's
    `ctx["project_id"]` would have given the same block two different visibilities
    depending on which call site wrote it, and `_visible()` reads that column.

    The value is hashed into the episode's `content_hash`, so re-stating the same text
    is one episode and `assert_fact` attaches corroboration rather than inventing a
    change. Re-stating a *different* text supersedes, and the previous window closes at
    the moment of the new statement rather than at some import time — which is what
    makes `history()` read as the project's own timeline.
    """
    if not owner or not scope or not label or not (value or "").strip():
        return None
    at = time.time() if now is None else now

    def _run() -> Optional[str]:
        digest = hashlib.sha256(value.strip().encode("utf-8")).hexdigest()[:32]
        episode_id = _temporal.ingest_episode(_temporal.Episode(
            id="", owner=owner, project_id=scope,
            source_type=source_type,
            # The scope and label identify where this came from without copying the
            # text: the value lives on the fact, once.
            source_uri=f"arx://memory/{scope}/{label}",
            content_hash=digest, captured_at=at,
            # A note a person or their copilot wrote is not a datasheet. `DOC 06 §5`
            # has no class for "our own project record", and the nearest honest one is
            # the weakest: it is a statement, not a published specification, and
            # `prefers` must never rank it above a manufacturer for a product fact.
            source_class="forum_community",
            approval_state="candidate_external",
            metadata={"memory_scope": scope, "memory_label": label}))
        subject = _temporal.upsert_entity(_temporal.Entity(
            id="", type="Project", name=scope, owner=owner,
            scope="project", project_id=scope))
        result = _temporal.assert_fact(_temporal.Fact(
            id="", subject_entity_id=subject, predicate=_predicate_for(label),
            object_value=value.strip(), valid_from=at, observed_at=at,
            source_episode_id=episode_id, owner=owner, project_id=scope,
            scope="project",
            authority_class="forum_community",
            approval_state="candidate_external"))
        return result.fact_id

    return _safe(_run, f"record_block({label})", None)


def block_history(*, scope: str, label: str, owner: str) -> tuple[dict[str, Any], ...]:
    """Every value this block has held, oldest first, with dates.

    This is what the overwrite used to destroy. Returned as plain dicts rather than
    `Fact` rows because the reader is a UI or an answer, and neither should need to
    know the store's shape to say *changed on 12 August*.
    """
    if not owner or not label or not scope:
        return ()

    def _run() -> tuple[dict[str, Any], ...]:
        subject = _temporal.upsert_entity(_temporal.Entity(
            id="", type="Project", name=scope, owner=owner,
            scope="project", project_id=scope))
        rows = _temporal.history(
            owner=owner, project_id=scope, subject_entity_id=subject,
            predicate=_predicate_for(label))
        return tuple({
            "value": f.object_value,
            "valid_from": f.valid_from,
            "valid_to": f.valid_to,
            "current": f.is_open,
            "source": _temporal.source_ref(f.id, owner=owner,
                                           project_id=scope),
        } for f in rows)

    return _safe(_run, f"block_history({label})", ())
