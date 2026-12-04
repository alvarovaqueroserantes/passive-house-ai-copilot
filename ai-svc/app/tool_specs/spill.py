"""Output contract for the SPILLED-RESULT group — one tool: ``read_result``.

A sixth group module for one tool, rather than a section inside an existing one,
because ``read_result`` is the only tool on this surface that is not a
measurement. Every other spec here describes a payload some engine produced; this
one describes a payload that is a **slice of stored text**, and the two have
different rules about almost everything — evidence, continuation, and what the
render may say.

**It mints no refs and takes no lane, and that is the decision this file exists to
record.** ``toolkit.read_result`` returns ``evidence.result(..., [])`` on every
successful path. The refs behind the numbers in the recovered text were already
minted, into this same ledger, by the tool that produced them. Minting a second
ref for the same figure would double-count ``/ops/turns``'
``citation_value_mismatches`` — the one metric that can catch a wrong number
behind a right id — and would let a re-read of a ``derived`` value be cited as if
it had just been measured. **That is the difference between an audit trail and a
laundering path for numbers.** The locator is plumbing.

**The continuation here is the one place in the tree where ``next_arg`` is
legitimate today.** The pre-build survey measured 0 of the 26 advertised input
schemas carrying an ``offset`` and 0 executors reading one, which is why every
other group's descriptor either raises a ``limit`` it already advertises or names
nothing at all. ``read_result`` advertises ``offset`` itself
(``tool_schemas.TOOLS``), its executor clamps and uses it, and the payload carries
the exact character the next page starts at — so the descriptor can name it and
the model can send it.

**Both counts are TRUE, and neither is a guess.** ``shown`` is the length of the
page the executor cut; ``total`` is the length of the stored text, which this tool
has open in front of it. There is no ``early_stopped`` path and there never will
be: nothing here scans, so nothing here can stop mid-scan.

**The unit is the CHARACTER, and the alternative was rejected for a measured
reason.** Paging by lines would make a line longer than one page unreachable — the
page would contain no whole line, so it would contain none, and the offset would
not advance. ``toolkit.read_result_page``'s docstring holds that argument; the
line range is reported alongside because that is what a reader needs, and DSH's
own honest form is a RANGE (``Showing lines A-B of TOTAL``).

**``basis: "complete"`` means the page IS the whole stored result**, offset zero
and nothing left. ``tool_spec.check_continuation`` enforces ``total == shown`` and
no ``next_arg`` there, which is exactly the claim being made. A tail page reached
from a non-zero offset is ``capped_by_limit`` with no ``next_arg``: less than the
whole was returned, and there is nowhere further to go. Reporting that as
"complete" would say nothing was left out when the first N characters were.

**The card is ``text``, and this tool is the reason that word is in the
vocabulary.** Wave 3 mints the seven (``app/events.py``'s ``CARD_KINDS``) and
gives ``ToolSpec.presentation_meta`` — shipped in Wave 2, declared by 0 of 27
specs — its first production declarations. The plan's six had no key for this
payload, so adopting them verbatim would have re-keyed ``read_result`` to
``generic`` and deleted a working view.
``web/src/components/ToolResultView.tsx`` records why that view exists, and the
reason is this file's own: the other four cards are earned by a payload being
RICH, this one by a payload being LONG. The client's raw-JSON fallback renders
``JSON.stringify(data, null, 2).slice(0, 2000)``, which shows a JSON-escaped
fraction of the page — ``\\n`` as two literal characters — in a 200 px box and
drops the rest without saying so. The card is what keeps that from being what a
spill looks like.

**No ``timeout_s``** — it is consumed in Wave 4 and it is a measurement; one file
read has not been timed, and a number written down here would be invented.
"""
from __future__ import annotations

from typing import Any

from .. import tool_schemas
from ..tool_spec import ToolSpec, ToolSpecError, number_text, register

__all__ = ["READ_RESULT", "READ_RESULT_SCHEMA"]


def _parameters(name: str) -> dict:
    """The tool's EXISTING input schema, by reference and unmodified.

    Read out of ``tool_schemas.TOOLS`` rather than copied: ``parameters`` goes
    verbatim onto the wire to an OpenAI-compatible endpoint, and a copy is a
    second place for it to drift. A missing name raises at import time.
    """
    for tool in tool_schemas.TOOLS:
        fn = tool.get("function") or {}
        if fn.get("name") == name:
            return fn["parameters"]
    raise ToolSpecError(f"tool_specs.spill: no tool named {name!r} in "
                        "tool_schemas.TOOLS — the spec and the tool surface disagree")


READ_RESULT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["locator", "chars", "lines_total", "offset", "shown_chars",
                 "next_offset", "line_from", "line_to", "frame_boundary", "text"],
    "properties": {
        "locator": {"type": "string",
                    "description": "The locator that was read, echoed back."},
        "chars": {"type": "integer",
                  "description": "Characters in the WHOLE stored result. A true "
                                 "total: the executor has the text open."},
        "lines_total": {"type": "integer",
                        "description": "Lines in the whole stored result."},
        "offset": {"type": "integer",
                   "description": "The character this page starts at, AFTER "
                                  "clamping and after any snap back to the start "
                                  "of a quoted block. What was used, not what was "
                                  "asked for."},
        "shown_chars": {"type": "integer",
                        "description": "Characters on this page."},
        "next_offset": {"type": ["integer", "null"],
                        "description": "Where the next page starts, or null at the "
                                       "end of the text. Strictly greater than "
                                       "`offset` whenever it is a number — that is "
                                       "what makes paging terminate."},
        "line_from": {"type": "integer",
                      "description": "First line on this page, 1-based; 0 for an "
                                     "empty page."},
        "line_to": {"type": "integer",
                    "description": "Last line touched by this page, 1-based and "
                                   "inclusive; 0 for an empty page. A partial last "
                                   "line counts — the reader is looking at part of "
                                   "it."},
        "frame_boundary": {"type": "boolean",
                           "description": "Whether this page's end was moved to keep "
                                          "an <untrusted-content> block whole."},
        "text": {"type": "string",
                 "description": "The page itself, byte for byte as it was stored."},
    },
}


def _int(value: Any) -> int:
    """A payload integer, or 0. ``bool`` is not an integer here — it is a mistake."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def _render_read_result(args: dict, value: Any) -> str:
    """The header, then the recovered page verbatim.

    THE HEADER IS FIRST because the byte backstop cuts from the end, and it is the
    one line that says which slice of what this is. It carries only figures the
    producer knows — where the page starts, how long it is, how long the whole
    stored result is — and never a claim about how much of it reached the model.
    That second figure does not exist yet when a render runs, which is the whole
    reason ``ToolSpec.continuation`` exists; ``brain._tool_message`` writes
    ``delivered_lines``/``render_lines`` into the descriptor after the cut.

    **The page is emitted byte for byte and is never re-wrapped.** A spill is a
    render, and a render's quoted material is already inside the
    ``<untrusted-content>`` frames ``brain._frame_untrusted_payload`` put there
    before it was composed — so replaying it reproduces exactly the posture the
    model had inline. Adding a frame of this module's own would nest one, and
    ``brain._frames_balanced`` is written on the premise that frames do not nest.
    Keeping the page's frames WHOLE is the executor's job, not the render's:
    ``toolkit.read_result_page`` chooses the page boundary, because only it holds
    the text on both sides of the cut.

    Every number goes through :func:`number_text`. None of them is an engine
    figure — they are lengths of a string — but one function for putting a number
    on a page is the rule, and a second way of doing it is how a rounded engine
    figure eventually gets written by someone copying a nearby line.
    """
    if not isinstance(value, dict):  # pragma: no cover — `render_output` also guards
        return "read_result: unreadable payload."
    shown = _int(value.get("shown_chars"))
    offset = _int(value.get("offset"))
    total = _int(value.get("chars"))
    locator = value.get("locator")
    locator = locator if isinstance(locator, str) else "?"

    if shown == 0:
        # No preamble and no body: there is no stored text below, and a line
        # introducing one would be describing something that is not there.
        return (f"read_result {locator}: nothing at character {number_text(offset)} "
                f"— the stored result is {number_text(total)} characters long.")

    head = (f"read_result {locator}: characters {number_text(offset)}-"
            f"{number_text(offset + shown - 1)} of {number_text(total)}, "
            f"lines {number_text(_int(value.get('line_from')))}-"
            f"{number_text(_int(value.get('line_to')))} of "
            f"{number_text(_int(value.get('lines_total')))}.")
    lines = [head,
             "Stored text below, exactly as the earlier tool produced it. It is a "
             "COPY of a result already in this conversation: cite the ids that "
             "result gave you, never this call."]
    if value.get("frame_boundary") is True:
        lines.append("This page ends where it does to keep a quoted block whole, so "
                     "it may be shorter or longer than the limit asked for.")
    text = value.get("text")
    lines.append(text if isinstance(text, str) else "")
    return "\n".join(lines)


def _continue_read_result(args: dict, value: Any) -> dict | None:
    """How much of the stored result this page is, and where the next one starts.

    ``None`` only for a payload that is not one — a failure result never reaches
    here (``brain._render_or_none`` returns before it), and there is no shape of
    successful result this tool can return that has nothing to say about its own
    extent.

    ``basis`` is ``"complete"`` for exactly one case: the page begins at character
    0 and is the whole stored text. Then ``total == shown`` and there is no
    ``next_arg``, which is what ``tool_spec.check_continuation`` requires of that
    word and what the model should read from it. Every other page is
    ``capped_by_limit`` — the limit, or the offset, or both, are why this is less
    than the result — with a real ``total``, because the executor counted it.

    ``next_arg`` names ``offset``, which ``read_result`` advertises. It carries
    ``next_offset`` unchanged from the payload rather than recomputing
    ``offset + shown``: the executor may have snapped the offset to a frame
    boundary, and a descriptor that recomputed the sum would send the model to a
    character the page did not end at.
    """
    if not isinstance(value, dict):
        return None
    shown = value.get("shown_chars")
    total = value.get("chars")
    if isinstance(shown, bool) or not isinstance(shown, int):
        return None
    if isinstance(total, bool) or not isinstance(total, int):
        return None

    offset = value.get("offset")
    offset = 0 if isinstance(offset, bool) or not isinstance(offset, int) else offset
    if offset == 0 and shown == total:
        return {"shown": shown, "total": total, "basis": "complete"}

    descriptor: dict[str, Any] = {"shown": shown, "total": total,
                                  "basis": "capped_by_limit"}
    nxt = value.get("next_offset")
    if not isinstance(nxt, bool) and isinstance(nxt, int):
        # OMITTED rather than written as an explicit null at the tail, which is
        # what the other groups do and for the same reason: the contract's default
        # is None, `check_continuation` reads absent and null identically, and a
        # note about a result must never spend bytes the result is fighting for.
        descriptor["next_arg"] = {"name": "offset", "value": nxt}
    return descriptor


def _card_read_result(args: dict, value: Any) -> dict:
    """``{"card": "text"}`` — for every payload this tool can return.

    **Why a constant, and not a function of the payload.** A card names the VIEW a
    result belongs in, which is a fact about the tool's output SHAPE, not about one
    call's contents. ``read_result`` has exactly one shape: all ten fields of
    :data:`READ_RESULT_SCHEMA` are ``required``, so there is no successful payload
    ``ReadResultView`` cannot draw. The tempting exception is the empty page —
    ``shown_chars: 0`` at an offset past the end, golden 4 of
    ``tests/test_tool_specs_spill.py`` — and it is still a ``text`` card, because
    that component has a branch for exactly it
    (``tool.readResult.emptyPage``) and because the locator, the range and the
    counts, which it does render, ARE what an empty page consists of. A card that
    varied with the payload would put the same tool in a structured panel on one
    turn and a raw-JSON ``<pre>`` on the next, for a reason no user can see.

    **Why a fresh dict per call, and not a module-level constant.** The value goes
    to callers this module does not own and ends up on the wire; one
    ``meta["card"] = …`` upstream of a shared dict would re-label every later call
    on the process. ``assert_pure_render`` compares two calls by CONTENT, so it
    would agree that the poisoned function was deterministic.

    **Reading neither argument is the honest shape of this declaration**, not an
    oversight — and it is what makes the "costs the card, never the call" rule
    (``tool_spec.presentation_meta_for``, which answers ``{}`` on a raise) a
    discipline here rather than a live risk: there is nothing in the body to throw.
    """
    return {"card": "text"}


READ_RESULT = register(ToolSpec(
    name="read_result",
    parameters=_parameters("read_result"),
    output_schema=READ_RESULT_SCHEMA,
    render=_render_read_result,
    presentation_meta=_card_read_result,
    continuation=_continue_read_result,
))
