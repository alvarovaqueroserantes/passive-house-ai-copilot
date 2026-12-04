"""The streaming contract between the agent loop and the client.

One NDJSON object per line, one ``type`` per line, eight types total.  This
module is the single definition of that wire format: ``app/brain.py`` emits
through these constructors and the web client mirrors them.  Neither side is
allowed to invent a type — an unknown ``type`` is a bug, not a feature to
tolerate, which is why the old 27-event surface is gone.

The contract encodes the platform's one hard promise: **every number the user
sees can be opened**.  Concretely —

* ``tool_result`` carries the evidence refs that justify its payload;
* ``done`` carries the whole turn's ledger, so the client can resolve any
  ``ref_id`` the answer cites without another round trip;
* ``text`` is the only channel the model writes prose into, and any figure in it
  must correspond to a ref already published on the stream.

``reasoning`` is deliberately a separate channel from ``text``: the platform
shows its work, and thinking that is interleaved into the answer cannot be
visually separated from it afterwards.

What may change and what may not
--------------------------------
**The eight ``type`` values above are FROZEN.** Adding a ninth breaks every
consumer that switches on the type — the client's renderer, the replay path that
rebuilds a stored turn, and any future reader of the durable log — and there is
no version negotiation on this wire to hang a migration off.

**Adding an OPTIONAL field to an existing type is within contract.** A consumer
that does not know the field ignores it; one that does gets more. The rule that
makes this safe is the one every constructor here follows: an optional field is
*omitted* when it was not supplied, never emitted as ``null``, so an event built
without it is byte-identical to the event that shipped before the field existed.
Wave 0 (2026-08-27) added exactly four such fields — ``round`` and ``t`` on
``tool_call``, ``round``, ``t`` and ``ms`` on ``tool_result``, and ``header`` on
``done`` — because a turn's shape (which round a call belonged to, when it ran,
how long it took, and what model/effort/tool set produced it) existed nowhere
once the stream was consumed. Wave 1 (2026-08-28) adds a fifth — ``code`` on a
FAILED ``tool_result`` — because the platform's failure taxonomy was eight
constants in ``app/harness/patch_engine.py`` and two in ``app/fs_policy.py`` that
never left the process, so ``tool_failures`` on ``done`` and in ``/ops/turns``
could only ever be a bare count: there was nothing to group failures BY. The
field is omitted on success, and omitted on a failure the platform has no
classified fact about — an unlabelled failure is more honest than a wrong label.
Wave 3 (2026-08-30) adds a sixth — ``card`` on a SUCCEEDED ``tool_result`` — the
tool's own name for the view its payload belongs in, so the client can stop
switching on tool NAME, and a tool that declares nothing gets the generic view by
absence rather than by being missing from a hand-written list of five.

Wave 4 (2026-08-31) adds a seventh — ``review`` on ``done`` — because a turn that
ends AWAITING THE READER'S DECISION and a turn that ends with an answer were the
same event. That is A5's whole subject: ``exit_plan_mode`` concludes the turn, the
plan *is* the answer, and the next user message is the decision. Until this field
the client had no way to know that had happened, and no ninth event type is
available to tell it (see the ruling above).

``card`` on this wire has nothing to do with the durable ``turn_events.card``
COLUMN, which keeps the meaning it already had — a clipped sentence, written by
``brain.py``'s ``card=_clip(summary, 300)`` at the two ``tlog.emit("tool/result",
…)`` sites and by three more ``tlog`` callers besides. Same word, two places, no
schema change: this module defines the wire field and only the wire field.

``Stage`` is frozen for the same reason the eight types are, and it is worth
saying separately because it is the tempting place to put a review: it is mirrored
by hand in ``web/src/lib/types.ts`` and ITERATED by ``PhaseStrip``'s
``STAGE_ORDER``, so a fifth member is not an additive field — it is a new column
in a strip that draws one box per stage, in two languages, with a hand-kept copy
on each side. "Awaiting a decision" is also not a *stage*: the four are things the
agent is doing, and this is the agent having stopped.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Iterable, Literal, Optional, get_args

log = logging.getLogger(__name__)

EventType = Literal[
    "status",       # coarse progress, safe to show as a single replaceable line
    "reasoning",    # model thinking delta — never the answer
    "text",         # answer delta
    "tool_call",    # a tool is about to run, with the exact arguments
    "tool_result",  # what it returned, plus the evidence justifying it
    "evidence",     # ledger delta: refs newly citable from this point on
    "error",        # this turn failed; `guidance` says what the user can do
    "done",         # terminal: the full ledger, lane counts and usage
]

Stage = Literal["reading", "thinking", "working", "answering"]

CardKind = Literal[
    "kpis",        # ONE KPI decomposed into the groups that add up to it
    "recalc",      # a measured before/after from a real recalculation
    "options",     # certified components the workbook itself offers for ONE lever
    "graph",       # which KPIs a cell reaches, and how far its forward cone spreads
    "text",        # ONE long recovered string, paged — not a set of sources
    "compliance",  # criteria, limits and pass/fail against a NAMED standard —
                   # never file defects, never evidence-completeness
    "plan",        # an ordered set of proposed changes, not yet measured
    "cells",       # workbook cells a search or a walk returned, with what was
                   # scanned and what was cut
    "passages",    # corpus passages with their source, licence and how well they
                   # ground the answer
    "findings",    # defects in the workbook ITSELF, each with a severity and a
                   # suggested fix; no standard is involved
    "run",         # long work that has been STARTED, not an answer: what it will
                   # measure, how far it has got, and its result when it lands
    "submission",  # requirement-by-requirement, whether the workbook carries the
                   # EVIDENCE a certifier will ask for — not whether its numbers
                   # meet the limits, which is `compliance`
    "web",         # external web results with URLs and source-policy metadata
    "generic",     # no declared view — render the payload plainly
]

# ── the two added for F5.8, and why neither is an existing kind ───────────────
#
# `submission` is `review_certification_submission`, and the argument for it is
# written in `cert_review.review_submission`'s own source: that function orders
# its return dict `summary` BEFORE `requirements` because "the client slices the
# first 2,000 characters" and with the requirement list first "the counts a
# reader needs to see sat past the cut". A producer arranging its payload around
# a consumer's debugging fallback is the clearest statement possible that the
# fallback was doing a job it was never meant to do.
#
# NOT `compliance`, and the gloss above says why in as many words: that card is
# "criteria, limits and pass/fail against a NAMED standard — never file defects,
# never evidence-completeness". This tool is exactly evidence-completeness. Its
# four statuses are not a pass/fail either, and `not_evaluable_by_platform` — no
# certifier-accepted psi solver is embeddable here — must never render as a gap
# the platform could close.
#
# `query_passivhaus_metric` and `get_thermal_bridge_data` were declared alongside
# it and then WITHDRAWN, and the reason is recorded here rather than lost:
# `tests/test_tool_specs_graph_and_compare.py` already carried one — "returns
# indicative defaults for 23 of its 28 entries, so a table would lend them a
# precision they do not have" — and re-measuring `data/junction_catalog.json` on
# 2026-09-09 found exactly that: 23 of 28 entries carry the source "conservative
# engineering default - indicative, verify with FEM". A card that typesets such a
# psi as the answer is the estimate-shown-as-certified failure in a new place,
# and the sibling tool's four scalars are, as that test also says, better read as
# four scalars.

# ── why there are ELEVEN, and why two of the original glosses were false ──────
#
# Two of the glosses above described a payload other than the one their tool
# produces. That is the direction that matters: a wrong gloss mis-routes the NEXT
# tool rather than the one it names.
#
# `kpis` read "a KPI table with limits and verdicts — kpi_breakdown". Measured
# 2026-09-01: `json.dumps(REGISTRY.get("kpi_breakdown").output_schema)` contains
# "limit", "verdict" and "margin" ZERO times each, while `read_file`'s contains
# each of them twice. The sentence had been written about `read_file` and left
# pointing at `kpi_breakdown`, whose view (`ToolResultView.tsx` KpiBreakdownView)
# reads `data.target` and `data.groups` — which is what `kpi_breakdown` actually
# has. So the ROUTING was right and only the sentence was wrong.
#
# It is worth saying what the wrong sentence would have cost, because it nearly
# did: it is exactly the instruction that moves `read_file` in here, and
# KpiBreakdownView over a `read_file` payload renders "No contributor table for
# this KPI." over NINE MEASURED KPIs. A confident false sentence is worse than the
# raw JSON it replaces.
#
# `graph` read "a path or cone through the workbook's own formula graph", which
# invites nodes and edges. `TraceImpactView` renders `traced`, `affected_kpis`,
# `downstream_by_sheet`, `downstream_cell_count` and `sheets_touched`, and
# `trace_impact`'s schema carries no `nodes` and no `edges` anywhere. The gloss now
# names the direction the view draws — which KPIs a cell REACHES — and that is
# what makes `graph` and `cells` mutually exclusive instead of overlapping.
#
# `cells` — five producers, one view, the largest reuse in the registry.
# `search_nodes.nodes[]`, `trace_cell.nodes[]` and `get_node_neighbors.nodes[]`
# carry byte-identical field sets; `find_cells.cells[]` is that row minus
# sheet/formula plus `reaches_kpi`; `locate_concept.results[]` is that row plus
# six more. Two of the five earn it outright, and for the same reason — their
# PARTIALNESS is invisible. `get_node_neighbors` emits `reached` and `truncated`
# as its 5th and 6th scalars, so `_summarise`'s four slots never reach them;
# `locate_concept` has no truncation flag at all and its `hit_count` is
# `len(rows)`, the SHOWN count wearing the name of a found one. The view's
# completeness footer is the guardrail and the table is the garnish.
#   REJECTED, recorded so it is not re-litigated: `find_levers` does NOT join.
# `coordinate` is not in its `levers[]` required set, and `cell_count` is a count
# precisely because one lever spans several cells. A lever's identity is a NAME.
#   NAMED LOSS: `get_node_neighbors.edges[]` is the only top-level edge list in
# the registry and a cell table cannot draw topology. The view states the count.
#
# `passages` — one producer, and it carries an obligation a JSON dump meets only
# by accident. `licence` and `source` are required on every passage and
# `data/knowledge/SOURCES.md` governs how that material may be SURFACED, so the
# view that renders Brain B renders attribution or it does not ship. It is not
# `text`: ReadResultView is a pager over ONE string, so N attributed passages
# routed there render an empty body under a "—" header. Keeping the two apart is
# CLAUDE.md's two-brains rule expressed in the vocabulary instead of in prose.
#
# `findings` — one producer, here because its conclusion is unreachable at EVERY
# level of the UI that exists. `audit_file.verdict` is the LAST of eleven keys, so
# it is the fifth scalar and `_summarise` never reaches it, and at ~156 KB roughly
# 1% of the payload clears the client's 2,000-character slice. The key reorder
# recovers the conclusion for free; it does not recover the eight `rule_findings`,
# each carrying a severity and a `fix_suggestion`, which are what a reader acts on.
#   It must NOT be `compliance`. That kind is pass/fail against a NAMED standard.
# `audit_file` names no standard and has no limits, and badging a spreadsheet
# defect with the building's verdict chip would tell a Passive House consultant
# that their BUILDING fails a standard when what failed is the FILE.
#   Named `findings` and not `audit` because the name states the SHAPE — a
# severity-ranked defect list — which is what would let a second producer join it.

# ── the twelfth, `run`, and why a long job is not a `plan` ────────────────────
#
# `design_search` is the first tool that does not answer. It STARTS work and comes
# back: one exact recalculation is 30-56 s and a search needs six to twelve of
# them, against a 600 s turn deadline with a 12-round ceiling. So its payload is
# not a result at all — it is `{state: started|running|done, job_id, …}`, and the
# reader has to be able to tell those three apart at a glance.
#
# It is NOT `plan`. That kind is an ordered set of proposed changes awaiting a
# decision, and its whole point is that a human approves before anything is
# written. A run is already running and there is nothing to approve; rendering one
# as the other would put an Approve button under work that has already started.
#
# It is not `recalc` either, for a simpler reason: on the `started` and `running`
# states there are no numbers yet, and `RecalcView` over a payload with no
# `exact_outputs` renders "The recalculation returned no KPI values." — a true
# sentence about the wrong thing.
#
# Named for the SHAPE rather than for the tool, per the rule the ninth, tenth and
# eleventh were argued by: `jobs_runner` has two job types and its own registry's
# docstring anticipates more, and every one of them produces exactly this — work
# started, progress, a result that lands later.

# ── why there is an eighth, and why it is `plan` rather than a second `recalc` ──
#
# `recalc` is glossed above as "a measured before/after from a real
# recalculation". For three waves it was registered to `ChangePlanView`, which
# renders `change_plan`'s ordered STEPS — a proposal, with nothing measured in it.
# `tool_specs/change_eval.py` recorded that as a compromise at the time and said
# why: of the seven kinds, `recalc` was "the only remaining key that can reach"
# that view. The compromise was honest and it was still wrong, and it left the two
# tools that DO produce a measured before/after — `evaluate_change` and
# `sweep_changes`, the ones this product exists to run — declaring no card at all
# and rendering as raw JSON.
#
# So the eighth is not vocabulary growth for its own sake. It is what lets
# `recalc` mean what it says: `change_plan` moves to `plan`, `RecalcView` takes
# `recalc`, and the gloss becomes true for the first time.

#: The seven, derived from :data:`CardKind` so the vocabulary is written ONCE.
#: The emitter below tests membership here; a gate that checks which specs
#: declare a card, and the client union that mirrors it, read the same set.
#:
#: Seven, not the six frozen by the superseded DSH-CORDIS integration plan — that
#: list is not a superset of the registry as shipped, so adopting it verbatim
#: would DELETE working views rather than re-key them. Measured 2026-08-30,
#: ``sorted(toolkit.EXECUTORS)`` is 27 names and ``read_cell`` is not one of them,
#: so its ``cell`` names nothing; and ``web/src/components/ToolResultView.tsx``'s
#: ``TOOL_VIEWS`` has five entries, two of which — ``kpi_breakdown`` and
#: ``read_result`` — the six have no key for. ``read_result``'s own reason for
#: existing is recorded in that file's docstring and is not a rich payload but a
#: long one. So: ``cell`` dropped, ``kpis`` and ``text`` added.
CARD_KINDS: frozenset[str] = frozenset(get_args(CardKind))

ReviewKind = Literal[
    "plan",        # a plan was presented; the next user message is the decision
]

#: What a turn can be waiting on, derived from :data:`ReviewKind` so the
#: vocabulary is written ONCE — the same discipline as :data:`CARD_KINDS`.
#:
#: **One member today, and a string rather than a boolean anyway.** The honest
#: reading of ``len(REVIEW_KINDS) == 1`` is that exactly one producer is planned
#: (A4's ``exit_plan_mode``), and this module does not invent vocabulary nobody
#: emits — that is the mistake ``ToolResultEvent.code`` records in
#: ``web/src/lib/types.ts``, where an 18-member union was declined because no
#: call site sends one. What a string buys over ``awaiting_review: true`` is that
#: the SECOND reason to stop and ask — ``confirm_relabel: true`` is the one
#: already in the tree, per CLAUDE.md — extends this field instead of adding a
#: second boolean beside it, at which point both can be true and nobody has
#: defined what that means.
REVIEW_KINDS: frozenset[str] = frozenset(get_args(ReviewKind))


def status(stage: Stage, detail: str = "") -> dict:
    """Coarse progress. Clients may collapse consecutive statuses into one line."""
    return {"type": "status", "stage": stage, "detail": detail}


def reasoning(text: str) -> dict:
    return {"type": "reasoning", "text": text}


def text(chunk: str) -> dict:
    return {"type": "text", "text": chunk}


def tool_call(call_id: str, name: str, args: dict, *,
              round: Optional[int] = None, t: Optional[float] = None) -> dict:
    """Announced *before* execution so the client can show work in flight.

    ``round`` is the loop's own round index (0-based) and ``t`` the epoch second
    the call was announced. Both are optional and omitted when not supplied, so
    an event built by a caller that does not track them is unchanged. They exist
    because "which round did this call belong to, and when" was answerable only
    by watching the stream live — a `tool_call` and its `tool_result` were two
    lines with nothing tying them to a position in the turn.
    """
    out: dict[str, Any] = {"type": "tool_call", "id": call_id, "name": name,
                           "args": args}
    if round is not None:
        out["round"] = round
    if t is not None:
        out["t"] = t
    return out


def tool_result(call_id: str, name: str, *, ok: bool, data: Any = None,
                evidence_refs: Iterable[dict] = (), summary: str = "",
                error_message: Optional[str] = None,
                guidance: Optional[str] = None,
                round: Optional[int] = None, t: Optional[float] = None,
                ms: Optional[float] = None,
                code: Optional[str] = None,
                card: Optional[str] = None) -> dict:
    """A tool's outcome. ``data`` is the payload; ``evidence`` justifies it.

    A failed tool carries no evidence — there is nothing to cite — but it does
    carry ``guidance``, because a dead end the user cannot act on is a worse
    answer than no answer.

    ``round``, ``t`` (epoch seconds at completion) and ``ms`` (wall-clock
    duration) are the additive timing fields; all three are omitted when not
    supplied. ``ms`` is what separates a call that RAN from one refused before
    dispatch — a refusal completes in about a millisecond, and until this field
    existed the only way to tell the two apart after the fact was to read the
    summary prose.

    ``code`` is the failure's machine name, drawn from ``evidence.ERROR_CODES``
    — the union of the facts CLAUDE.md records, ``fs_policy``'s two refusal codes
    and ``harness.patch_engine``'s patch-path seven, rather than a vocabulary
    invented here. ``toolkit.failure_code(res)`` reads it off a tool result, which
    is the only place the ``info`` shape is unpacked, so the wire and the durable
    record cannot come to disagree about where a code lives. It is emitted ONLY
    on a failure and ONLY when the
    producer had a classified fact to report, so three states stay distinguishable
    on the wire: success (no ``code``, no ``error``), a classified failure
    (``code`` present) and an unclassified one (``error`` present, ``code``
    absent). That third state is deliberate — most of ``toolkit.py``'s ~60
    refusals describe a bad argument, and labelling them with the nearest
    plausible code would make ``/ops/turns``' grouping a fiction on its first day.

    A code passed with ``ok=True`` is DROPPED rather than emitted: an outcome
    that succeeded has no failure to name, and a client that saw ``code`` beside
    a payload would have to decide which one to believe.

    ``card`` is the view this payload belongs in, one of :data:`CARD_KINDS`,
    produced by ``ToolSpec.presentation_meta`` (``tool_spec.presentation_meta_for``)
    and NOT decided here — a tool knows the shape of its own output and this
    module knows only the wire. It exists so the client dispatches on a key the
    producer declared instead of on the tool's NAME — which today is
    ``ToolResultView.tsx``'s ``TOOL_VIEWS``, five entries against 28 tools
    (measured 2026-08-30), a list somebody has to remember to edit when the 28th
    tool arrives.

    Three rules, and the reason for each:

    * **Omitted when not supplied.** A caller that passes no card builds a dict
      byte-identical to the one it built before this parameter existed, so an old
      server and a new client, or the reverse, cost nothing to run together.
      Absence is not an error state: it means "this tool declares no view" and
      the client falls back to ``generic``. Measured 2026-08-30, 0 of the 27
      specs declare a ``presentation_meta`` at all, so the fallback is not a
      degraded path bolted on for safety — it is the path every tool takes today,
      and the one the client is exercised on from its first commit.
    * **A card outside the seven is DROPPED, not emitted** (and logged, because a
      typo in a spec that silently degrades to ``generic`` is a bug nobody would
      ever see). Sending an unknown key would only move the decision to the
      client, which must then fall back anyway — the absence does that work
      already, with no round trip and no client version to depend on. A
      non-string, or an unhashable value from a spec that returned something
      strange, is dropped by the same rule rather than raising: this constructor
      sits on the answer path, and presentation is a garnish that must never cost
      a measurement.
    * **Dropped on a failure**, alongside ``data`` and ``evidence``, which this
      function already scrubs two lines below. A card names the view for a
      payload, and a failed result HAS no payload; leaving one on would invite a
      client to open an empty recalc panel where an error belongs. No producer is
      expected to hit this — ``presentation_meta(args, value)`` is a function of a
      value a failed call never produced — but the rule is written and pinned so
      that a future caller which computes the card before knowing the outcome
      cannot make ``card`` mean "there is something to render" only sometimes.
    """
    out: dict[str, Any] = {
        "type": "tool_result", "id": call_id, "name": name, "ok": ok,
        "summary": summary, "data": data, "evidence": list(evidence_refs),
    }
    if round is not None:
        out["round"] = round
    if t is not None:
        out["t"] = t
    if ms is not None:
        out["ms"] = ms
    kind = card if (isinstance(card, str) and card in CARD_KINDS) else None
    if card is not None and kind is None:
        # WARNING, not an exception: the payload is already measured and a
        # presentation key must never cost it. The client renders `generic`.
        log.warning("events: %s declared card %r, which is not one of %s — "
                    "dropping it; the client will render generic",
                    name, card, sorted(CARD_KINDS))
    if not ok:
        out["error"] = error_message or "tool failed"
        out["data"] = None
        out["evidence"] = []
        if guidance:
            out["guidance"] = guidance
        if code:
            out["code"] = code
    elif kind is not None:
        out["card"] = kind
    return out


def evidence(refs: Iterable[dict]) -> dict:
    """Refs that became citable, as a DELTA.

    Each event carries what became citable since the last one. The emitter is
    ``brain.py``'s
    ``fresh = [r for r in refs if r.get("ref_id") and r["ref_id"] not in ledger]``
    plus ``_announce_carried``, which announces refs measured in EARLIER turns.

    **The client MERGES because of this.** Rebuilding its Map from one event's
    ``refs`` would drop every earlier tool's refs and turn chips the reader had
    already seen back into "Unverified citation" one event later. That is the D1
    defect, arriving late, and the D1 fix nearly reintroduced it by trusting this
    docstring — which until 2026-08-30 said "Cumulative and de-duplicated by
    ref_id" and had never matched its producer.

    **A ref CAN repeat across two events, and this docstring said it could not
    until a reviewer falsified it the same day.** ``_announce_carried`` does not
    insert into ``ledger``, so a later tool re-minting the same ref emits it a
    second time — measured, ``evidence`` batches ``[[(x, True)], [(x, None)]]``
    in one turn. It is harmless because the client merges and ``done`` replaces,
    but the reason it is written down is that this docstring's only authority is
    that it describes the emitter, and it has now been wrong twice.

    So: **read the emitter, not this text, and correct this text when they
    disagree.**
    """
    return {"type": "evidence", "refs": list(refs)}


def error(message: str, guidance: Optional[str] = None) -> dict:
    out: dict[str, Any] = {"type": "error", "message": message}
    if guidance:
        out["guidance"] = guidance
    return out


def done(*, ledger: Iterable[dict] = (), lanes: Optional[dict] = None,
         usage: Optional[dict] = None, disclaimer: str = "",
         header: Optional[dict] = None,
         review: Optional[str] = None, publication: Optional[dict] = None) -> dict:
    """Terminal event. ``lanes`` counts refs per source lane, so the client can
    show at a glance how much of the answer rests on the file, the corpus and the
    reference datasets respectively — the separation is the product, not plumbing.

    ``disclaimer`` is set by the loop, not by the model, whenever the answer rests
    on the workbook at all. A design-stage estimate must never be mistaken for a
    certification, and that guarantee cannot depend on the model remembering it.

    ``usage`` is the turn's own account of itself, and clients may rely on these
    keys::

        prompt, completion, cached   token counts, summed over every round
        unresolved_citations         ids the answer cited that the ledger cannot
                                     resolve — i.e. fabricated
        citation_value_mismatches    figures whose cited id RESOLVES but whose
                                     value contradicts it — a wrong number behind
                                     a right id, the one failure the ledger cannot
                                     catch for itself
        citation_value_mismatch_details
                                     the offending pairs, up to 8, each
                                     ``{figure, ref, value, label}``: the number
                                     the answer stated, the id it leaned on, the
                                     value that id actually carries and its label.
                                     Added after test 7 (2026-08-21) recorded 6
                                     mismatches over four turns with no way to see
                                     WHICH sentences they were — a metric nobody
                                     can open is not evidence of anything. The
                                     count above stays exact; only this list caps.
        unverified_workbook          a workbook in this conversation failed
                                     `verified_baseline` (`unverified_workbook`)
        unverified_withdrawn_refs    refs withdrawn from the citable set this turn
        unverified_withdrawn_citations, unverified_withdrawn_quotes
                                     how often the draft cited, or stated uncited,
                                     a withdrawn value; either withholds it
        burned_rounds                rounds retried without consuming the budget
        answer_source                who wrote the answer: "model" (the loop),
                                     "model+ledger_close" (the model's text ended
                                     mid-plan and the platform appended the honest
                                     close), "recovery" (the closing pass),
                                     "ledger_fallback" (the platform wrote it from
                                     the ledger) or "none" (nothing was gathered
                                     and nothing said)
        rounds_used, tool_calls      what it cost
        tool_failures, refused_calls tools that failed, and calls refused before
                                     dispatch because the turn already knew better
        deadline_hit                 the wall clock, not the model, ended a step
        turn_cut                     a limit (wall clock or round budget) ended the
                                     TURN — the client's "Continue" affordance keys
                                     on this together with answer_source, so a turn
                                     that concluded naturally never shows the chip
        pending_calls                tool calls the model declared that this turn
                                     could not run; kept as the conversation's
                                     pending plan and run by the next turn
        background_tasks             tool calls that outlived this turn and are still
                                     running; their results land in the conversation's
                                     evidence on their own
        landed_results               background results from the previous cut that
                                     finished and were cited-able in this turn
        intention_nudged             the model ended a round on an announcement of
                                     work with time to spare and was given one
                                     round to make the call or conclude
        dead_ends_known              change-sets proven to break the model and calls
        dead_ends_learned            that failed, carried across this conversation's
                                     turns: known at the start, learned this turn

    Anything but ``answer_source == "model"`` means the loop had to catch a failure,
    which is exactly the thing worth watching. New keys may be added here; none of
    the eight event ``type``\\ s ever will be.

    ``header`` is the turn's REQUEST header — what produced the answer rather than
    what it cost: the loop model, the answering model, the reasoning effort, the
    tool names offered and their anchor hash, the round ceiling, the deadline and
    the turn id. ``usage`` says how the turn went; ``header`` says what it was run
    with, and those are different questions. A stored turn used to answer only the
    first, so two turns that disagreed about the same workbook could not be told
    apart by what CHANGED between them. Persisted by ``main.py`` into
    ``messages.header_json``; ``header["turn_id"]`` is also the key the durable
    ``turn_events`` rows are bound to. Omitted when not supplied.

    ``review`` is the **review channel**: what this turn is waiting on, one of
    :data:`REVIEW_KINDS`, omitted when the turn simply ended. It is the answer to
    a question the stream could not previously be asked — *did this turn conclude,
    or is it holding for the reader?* — and it is on ``done`` rather than anywhere
    else for three measured reasons.

    * **Not a ninth event type**, per the ruling in this module's docstring. The
      eight are frozen and there is no version negotiation to hang a migration off.
    * **Not a fifth ``Stage``.** See the docstring: ``STAGE_ORDER`` draws one box
      per stage in a hand-mirrored TypeScript copy, and a stop is not a stage.
    * **Not a ``usage`` key.** ``usage`` is the turn's account of what it COST and
      how it went; a pending decision is neither. The distinction is the same one
      the ``header`` paragraph above draws, and it has teeth here: the sanctioned
      shape of a ``usage`` key is a counter that ``/ops/turns`` aggregates, and
      CLAUDE.md records that surface going silently blind once already.

    Nor is it derivable from what ``usage`` already carries. ``turn_cut`` means a
    LIMIT — wall clock or round budget — ended the turn, and ``answer_source``
    names who wrote the text. A turn that presented a plan and stopped on purpose
    was cut by nothing and its answer was written by the model, so it is
    indistinguishable from an ordinary answer in both.

    That is not an abstract gap. Measured 2026-08-31 at ``Conversation.tsx:174``
    and ``:383``, the client's "Continue" affordance is
    ``(turn_cut && answer_source !== "model") || pending_calls > 0 ||
    background_tasks > 0`` — four keys, and a plan presented for review is false
    on every one of them, which is correct and is exactly why the ending needs a
    field of its own. It is the one ending where the right next move belongs to
    the reader, and "Continue" would invite them to spend a turn re-deciding what
    the platform stopped to ask.

    The three rules ``card`` follows apply here unchanged, and for the same
    reasons: **omitted when not supplied** (so a ``done`` built without it is
    byte-identical to the one that shipped before this parameter existed, which is
    what makes the rollback free); **a kind outside the vocabulary is DROPPED and
    logged**, never forwarded, so an unknown value cannot reach a client that would
    have to ignore it anyway; and it is appended LAST, after ``header``, so no
    existing key moves.

    No producer supplies it yet — A4 (``exit_plan_mode``, ``brain.py``) is a
    different unit and a different file. That is deliberate and is the same
    sequence ``card`` shipped in: the wire and both mirrors land first, so the
    producer has a contract to write against instead of a shape to invent.
    """
    out: dict[str, Any] = {
        "type": "done",
        "ledger": list(ledger),
        "lanes": lanes or {},
        "usage": usage or {},
        "disclaimer": disclaimer,
    }
    if header:
        out["header"] = header
    kind = review if (isinstance(review, str) and review in REVIEW_KINDS) else None
    if review is not None and kind is None:
        # WARNING, not an exception, for the reason `card` gives: this constructor
        # is on the answer path and a presentation key must never cost a turn its
        # terminal event. The client sees no review and renders the ordinary end.
        log.warning("events: done() was given review %r, which is not one of %s — "
                    "dropping it; the turn will read as an ordinary ending",
                    review, sorted(REVIEW_KINDS))
    if kind is not None:
        out["review"] = kind
    if publication is not None:
        out["publication"] = publication
    return out


def dumps(event: dict) -> str:
    """One NDJSON line, newline included."""
    return json.dumps(event, ensure_ascii=False, default=str) + "\n"
