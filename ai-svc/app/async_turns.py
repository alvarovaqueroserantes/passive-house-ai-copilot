"""Durable copilot turns that do not depend on an open HTTP stream.

The ordinary ``POST /ask`` endpoint remains a live NDJSON stream for backwards
compatibility.  This module is the durable companion used by ``POST /ask/jobs``:
the request is recorded first, a worker owns the model/tool loop, and the caller
can disconnect and later read the same conversation and job output.

Only request data is persisted (message, conversation and upload ids).  Absolute
paths, provider clients and Python closures are reconstructed at execution time;
that keeps a restart safe and prevents a stale path from becoming a filesystem
authority.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

from . import brain, conversations, events, jobs_runner
from .cognition import turn_tasks
from .settings import settings

log = logging.getLogger(__name__)


class AsyncTurnInputError(ValueError):
    """The durable request cannot be grounded for its owner."""


def _main_helpers():
    # ``main`` imports the job registry; importing it lazily avoids a module cycle
    # while retaining one source of truth for upload ownership and grounding.
    from . import main
    return main


def _ground(args: dict[str, Any], owner: str) -> tuple[str, dict, Optional[Path]]:
    main = _main_helpers()
    cid = str(args.get("conversation_id") or "")
    if not cid or conversations.get(cid, owner=owner) is None:
        raise AsyncTurnInputError("the conversation no longer exists for this owner")
    ground = main._grounding(
        args.get("file_ids"), args.get("file_id"), cid, owner)
    if ground.get("missing"):
        raise AsyncTurnInputError(
            f"uploaded file {ground['missing'][0]} is not available to this owner")
    primary = ground["files"][0] if ground.get("files") else None
    ctx = {
        "conversation_id": cid,
        "owner": owner,
        "file_id": primary["file_id"] if primary else None,
        "file_path": primary["file_path"] if primary else None,
        "project_id": ground.get("project_id"),
        "project_files": ground.get("files", []),
        "reasoning_effort": args.get("reasoning_effort"),
        "plan_mode": args.get("plan_mode"),
        "web_mode": main._effective_web_mode(
            str(args.get("message") or ""), args.get("web_mode")),
        # This context flag is the explicit boundary between the interactive
        # stream and a durable worker.  Brain uses it to remove the 600 s
        # browser-oriented wall clock while retaining cooperative cancellation.
        "durable_job": True,
    }
    ctx["material_context"] = main._material_context(ground, owner)
    return cid, ctx, Path(primary["file_path"]) if primary else None


def build(args: dict[str, Any], owner: str) -> tuple[Any, str, Optional[Path]]:
    """Build a restart-safe callable and its runner lane from request data."""
    _cid, _ctx, path = _ground(args, owner)
    lane = jobs_runner.LANE_WORKBOOK if path is not None else jobs_runner.LANE_HOUSEKEEPING

    def _run() -> dict:
        return run(args, owner)

    return _run, lane, path


def submit(args: dict[str, Any], owner: str) -> dict:
    """Persist and queue one durable agent turn."""
    run_fn, lane, path = build(args, owner)
    return jobs_runner.submit(
        jobs_runner.JOB_AGENT_TURN, run_fn, owner=owner, lane=lane,
        workbook_path=path, conversation_id=str(args["conversation_id"]),
        args=dict(args), output_suffix=".json")


def resume(job: dict) -> Optional[tuple[Any, str, Optional[Path]]]:
    """Reconstruct a job left active by a previous backend process."""
    if job.get("name") == jobs_runner.JOB_AGENT_TURN_SHADOW:
        args = job.get("args") or {}
        if not args.get("task_root") or not args.get("after_job_id"):
            return None
        return (lambda: _run_shadow(args), jobs_runner.LANE_SHADOW, None)
    if job.get("name") != jobs_runner.JOB_AGENT_TURN:
        return None
    args = job.get("args") or {}
    owner = str(job.get("owner") or "")
    try:
        return build(args, owner)
    except (AsyncTurnInputError, ValueError, OSError):
        return None


def _run_shadow(args: dict[str, Any]) -> dict:
    """Record a completed turn's comparison from a restart-safe job envelope."""
    root_id = str(args["task_root"])
    summary = turn_tasks.record_shadow(
        root_id,
        intent_signals=args.get("intent_signals"),
        has_workbook=bool(args.get("has_workbook")),
        tool_names=tuple(str(x) for x in args.get("tool_names") or ()),
        admitted_lanes=tuple(str(x) for x in args.get("admitted_lanes") or ()))
    if summary is None:
        # `record_shadow` is wrapped by `@_safe` and can swallow a store error.
        # That must leave a visible failed observation job, not a false DONE.
        raise RuntimeError("turn shadow recording failed")
    return {"task_root": root_id, "recorded": True}


def _collect(args: dict[str, Any], ctx: dict, cid: str,
             task_root: Optional[str] = None, owner: str = "") -> list[dict]:
    """Consume the normal brain stream on the durable worker thread.

    ``task_root`` is the cognitive task this turn is recorded under. Recording is an
    observation of events that have already happened — it never gates, delays or
    alters the stream, and `cognition.turn_tasks` swallows its own failures so a task
    row can never cost a reader an answer.
    """
    async def _go() -> list[dict]:
        history = conversations.messages(cid)
        out: list[dict] = []
        call_args: dict[str, dict] = {}
        async for event in brain.stream_reply(
                history, ctx, request_id=jobs_runner.current_job_id()):
            out.append(event)
            kind = event.get("type")
            if kind == "tool_call" and event.get("id"):
                call_args[str(event["id"])] = dict(event.get("args") or {})
            if kind == "tool_result" and task_root:
                turn_tasks.record_operation(
                    task_root,
                    tool=str(event.get("name") or ""),
                    ok=bool(event.get("ok")),
                    conversation_id=cid,
                    owner=owner,
                    refs=tuple(
                        str(ref.get("id") or "")
                        for ref in (event.get("evidence") or [])
                        if isinstance(ref, dict) and ref.get("id")),
                    tool_args=call_args.pop(str(event.get("id") or ""), {}),
                    detail=str(event.get("code") or event.get("summary") or ""))
            if event.get("type") in {"status", "tool_call", "tool_result", "done"}:
                progress = {
                    "phase": event.get("type"),
                    "events": len(out),
                }
                if event.get("stage"):
                    progress["stage"] = event.get("stage")
                if event.get("detail"):
                    progress["detail"] = event.get("detail")
                jobs_runner.checkpoint(
                    progress=progress)
        return out
    return asyncio.run(_go())


def run(args: dict[str, Any], owner: str) -> dict:
    """Run, persist and return one complete agent turn.

    There is no wall-clock wait in this function.  Provider/tool calls retain
    their own safety controls, while the HTTP request that created this job has
    already returned.  A cooperative cancellation is checked between events;
    an in-flight provider call is allowed to finish rather than being killed in
    an unsafe middle state.
    """
    main = _main_helpers()
    cid, ctx, path = _ground(args, owner)
    # The turn is recorded as a cognitive task graph. F1 wires the store to this path
    # and not to `POST /ask`: the interactive answer path is unchanged in this wave,
    # and a durable turn already owns its whole event stream.
    task_root = turn_tasks.open_turn(
        conversation_id=cid, owner=owner, message=str(args.get("message") or ""),
        budget_s=float(settings.COPILOT_DEADLINE_S))
    hold = jobs_runner.slots.turn_slot(
        jobs_runner.content_key(str(path) if path else None))
    try:
        events_out = _collect(args, ctx, cid, task_root=task_root, owner=owner)
    except BaseException as exc:
        # Includes JobCancelled. A turn that did not reach its own end must not be
        # left `running` forever — an orphan in this table is the shape of the bug
        # the previous plan store died of.
        if task_root:
            turn_tasks.abort_turn(task_root, reason=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        hold.release()

    answer: list[str] = []
    thinking: list[str] = []
    tool_log: list[dict] = []
    usage: dict = {}
    ledger: list[dict] = []
    header: Optional[dict] = None
    publication: Optional[dict] = None
    for event in events_out:
        kind = event.get("type")
        if kind == "text":
            answer.append(str(event.get("text") or ""))
        elif kind == "reasoning":
            thinking.append(str(event.get("text") or ""))
        elif kind == "tool_call":
            tool_log.append({"name": event.get("name"), "args": event.get("args")})
        elif kind == "done":
            usage = dict(event.get("usage") or {})
            ledger = list(event.get("ledger") or [])
            candidate = event.get("header")
            header = candidate if isinstance(candidate, dict) and candidate else None
            publication = event.get("publication")

    text = publication.get("rendered_text") if isinstance(publication, dict) else "".join(answer).strip()
    if not text and not tool_log and not usage:
        if task_root:
            turn_tasks.close_turn(task_root, usage={})
        return {"conversation_id": cid, "event_count": len(events_out), "message_id": None}

    if publication is not None:
        from .material_claims import finalize_answer, validate_stored_publication
        if validate_stored_publication(publication, "".join(answer), ledger) is None:
            publication = finalize_answer(
                "", [], {}, str(args.get("message") or ""), "en",
                control_kind="integrity_blocked")
            text = publication["rendered_text"]
            usage["answer_publication_blocked"] = True

    persisted_text = main._persisted_assistant_text(text, tool_log, usage)

    def _persist() -> int:
        report = main._check_citation_invariant(
            cid, persisted_text, ledger,
            **({"publication": publication} if publication is not None else {}))
        if usage:
            usage.update(report)
        return conversations.append(
            cid, "assistant", persisted_text, tool_calls=tool_log or None,
            reasoning="".join(thinking).strip(), tokens=usage or 0,
            ledger=ledger or None, **main._append_turn_kwargs(header, publication))

    try:
        message_id = _persist()
    except Exception as exc:
        if task_root:
            turn_tasks.abort_turn(task_root, reason=f"{type(exc).__name__}: {exc}")
        raise
    if task_root:
        # After `_persist`, so the integrity counters the invariant check adds are on
        # the record. The gate decides the state: `grounded` only if every operation
        # this turn depended on was satisfied, `insufficient` otherwise.
        turn_tasks.close_turn(
            task_root, usage=usage or {},
            refs=tuple(str(r.get("id") or "") for r in ledger if r.get("id")))
    turn_id = (header or {}).get("turn_id")
    if turn_id:
        conversations.bind_turn_events_to_message(cid, str(turn_id), message_id)
    # This row is the durable intent for the comparison. The runner only dispatches
    # it once the parent job is DONE in SQLite, and recovery requeues it after a
    # restart. A slow or failed JEV call therefore cannot delay the persisted
    # answer, the parent job's completion or unrelated workbook/housekeeping work.
    if task_root:
        try:
            shadow_args = {
                "task_root": task_root,
                "intent_signals": brain.turn_intent(
                    ctx, str(args.get("message") or "")),
                "has_workbook": bool(ctx.get("file_path")),
                "tool_names": [str(c.get("name") or "") for c in tool_log],
                "admitted_lanes": [
                    str(r.get("lane") or "") for r in ledger if r.get("lane")],
            }
            jobs_runner.submit_after_current_job(
                jobs_runner.JOB_AGENT_TURN_SHADOW,
                # An internal observation has no user-visible job owner. The
                # conversation and parent job ids still identify its source.
                lambda: _run_shadow(shadow_args), owner="",
                lane=jobs_runner.LANE_SHADOW, conversation_id=cid,
                args=shadow_args)
        except Exception:  # noqa: BLE001 — observability must not cost the answer
            log.exception("could not queue shadow for persisted turn %s", task_root)
    return {"conversation_id": cid, "message_id": message_id,
            "event_count": len(events_out), "text": persisted_text,
            "usage": usage}
