"""Output contracts for the compliance group — the four tools whose payloads say
whether a building meets something.

``check_compliance`` · ``review_certification_submission`` · ``anchor_quantity`` ·
``trace_impact``

**Why a hand-written render here, of all places.** CLAUDE.md records the same
defect three times: a generic character budget shredding a dict it does not
understand (``citable_evidence`` evicting ``results``; ``ranked_by_u`` dropped
because 60 option names filled the keep budget; a 9,009-char write-details block
evicting ``results`` a second time). In this group the thing a byte counter would
shred is a *verdict and the cell it was read from*. ``check_compliance`` reads the
workbook's own criteria tables — the ``Verification!T11`` selector, the AM/AN,
AO/AP and AQ/AR column pairs, the component block at rows 59-78
(``docs/phpp-graph.md``) — so every limit it prints is a real
cell in the caller's own file. A budget that drops the limit cell but keeps the
word "fail" leaves a certification-shaped claim with nothing behind it.

**Three rules these four renders share, and the reasons they are rules.**

1. **A number is copied, never computed.** Every engine figure goes through
   ``tool_spec.number_text``, which is ``repr`` of the float — the shortest string
   that round-trips to the same double. No rounding, no ``%.2f``, no unit
   arithmetic. ``_check_compliance_standard`` has *already* rounded its rows to
   PHPP's own digits (``_round_row_for_display``) and computed each ``margin``
   from that rounded pair on purpose, so that "a caller doing ``value - limit``
   itself reproduces this number exactly". A render that rounded again would break
   that identity.

2. **The design-stage framing goes at the TOP, not the bottom.** The recorded
   failure mode is truncation, and truncation eats tails. ``DISCLAIMER`` and the
   note that limits its claim are printed before the rows they qualify, so a
   payload cut short by the backstop still carries the sentence that stops a
   verdict reading as a certification. This is the one place in this module where
   readability lost to survivability, deliberately.

3. **Nothing is truncated mid-string; whole items are dropped and counted.**
   ``brain._fit_list``'s own comment says it: "half an element is not a smaller
   answer — it is a parse error wearing one". Two things here make that stronger
   than style. A criterion row half-printed is a limit without its cell. And a
   corpus passage reaches the model's prompt inside
   ``brain._untrusted_content`` framing (``_frame_untrusted_payload`` walks
   ``passages[].text``); clipping such a string would cut the closing tag off the
   frame, which is the exact "half-frame" that defence exists to prevent. So
   ``anchor_quantity`` keeps a passage whole or leaves it out, and says how many
   it left out.

**One ``presentation_meta``, and the three that stay ``None`` — measured, not
preferred.** ``trace_impact`` declares ``{"card": "graph"}``
(:func:`_present_trace_impact`); the other three declare nothing, which
``events.tool_result`` turns into an omitted key and the client reads as
``generic``. The paragraph that stood here said "no ``presentation_meta``:
nothing consumes it in this wave, and a card shape invented before its consumer
exists is a contract nobody agreed to". The vocabulary now exists and is frozen
at seven (``events.CardKind``), so the first clause is spent — but the second is
exactly why ``check_compliance`` is still bare, and the reason is a measurement
of the client, not a taste:

* ``trace_impact`` -> ``graph``. **The view exists.**
  ``web/src/components/ToolResultView.tsx``'s ``TOOL_VIEWS`` registers
  ``trace_impact: TraceImpactView``, and that component reads this payload's own
  fields — ``affected_kpis``, ``reaches_kpi``, ``downstream_by_sheet``. The card
  names a panel a user can already open.
* ``check_compliance`` -> ``compliance``: **NOT declared, because no such view
  exists to name.** Measured 2026-08-30 on this branch: ``TOOL_VIEWS`` has five
  entries — ``kpi_breakdown``, ``change_plan``, ``list_component_options``,
  ``trace_impact``, ``read_result`` — and ``grep -rn "check_compliance"
  web/src/`` returns four hits, all in ``conversation/narrate.ts`` and its test,
  which phrase the CALL and render no payload. ``compliance`` is therefore the
  one card of the seven that is not a re-key of a view already written; it needs
  a component first. Declaring it now would ship a key with no destination — the
  defect ``TOOL_VIEWS``' own docstring exists to make inexpressible — so the
  order is view first, declaration second, and this is a two-line change here
  the day ``ToolResultView.tsx`` gains one.

No ``timeout_s``: it is a cancellation budget, and the
only figures this repository has for these four are cost *classes* advertised to
the scheduler, not per-tool wall-clock measurements. A number written down is
supposed to describe something someone ran; none of these were run against a
stopwatch, so the field stays ``None`` until they are.

**What a continuation counts here, and why the four answers differ.** Three of
these four renders shed whole items when their allowance runs out, and the fourth
receives a list its executor already sliced. A render cannot say so itself — it is
composed before ``brain._fit_text`` runs, so no string it produces can state both
what the producer had and what the cutter delivered — so the fact travels as a
:attr:`ToolSpec.continuation` descriptor allocated beside the render
(``brain.CONTINUATION_KEY``). The frozen descriptor has no field naming its UNIT,
so each tool declares exactly one, chosen as the list whose loss cannot be
recovered from anywhere else in the same message:

* ``check_compliance`` — **criterion rows**, both tables as one pool, because the
  render ranks and budgets them as one pool. A row is a verdict and the two cells
  it was read from, and nothing else in the payload carries it.
* ``review_certification_submission`` — **requirements carrying their full block**.
  A requirement outside that count is still NAMED with its status (see
  ``_render_review_certification_submission``); what it lost is its detail,
  criterion citation, evidence cells and component resolutions. ``shown`` is the
  count that carries their detail, never the count that appears.
* ``anchor_quantity`` — **corpus passages**. The passage prose reaches the model
  through this payload and nowhere else (``brain._compact_ref`` carries ref, label,
  value and unit, never text), which is the recorded failure this platform paid
  for: "passage refs compacted to ref+label, so the EnerPHit Table 2 was restated
  from memory while citing a real ref". The other shed list — named ranges — is
  recoverable: ``read_file`` and ``find_cells`` open any of those cells, and each
  cell's value is minted as a citable ref beside the render.
* ``trace_impact`` — **downstream sheet rows**, the one list here an EXECUTOR
  sliced (``toolkit.trace_impact``: ``sheets[:limit]``) while stating its true
  total beside it (``sheets_touched``).

Four rules this group applies to the descriptor itself.

1. **``early_stopped`` never; ``render_capped`` for three of the four and
   ``capped_by_limit`` for the fourth.** Nothing in this group scans-and-stops —
   the tool measured doing that is ``search_nodes``, in another group. The
   distinction that does apply here is WHICH STAGE dropped the item, because the
   remedies are opposite. ``check_compliance``, ``review_certification_submission``
   and ``anchor_quantity`` are handed everything and then shed against a render
   budget of their own (``_COMPLIANCE_ROW_ALLOWANCE``, ``_REVIEW_BLOCK_ALLOWANCE``,
   ``_ANCHOR_PASSAGE_ALLOWANCE``), which is ``render_capped``; raising anything the
   model can send would hand those renders more rows to shed and produce the same
   page. ``trace_impact`` alone is handed a list its EXECUTOR already sliced
   (``sheets[:limit]``, with the true ``sheets_touched`` beside it), which is
   ``capped_by_limit`` and is answered by raising ``limit``. These three read
   ``capped_by_limit`` until 2026-08-28, when ``render_capped`` was added to
   ``CONTINUATION_BASES``; before it existed, ``capped_by_limit`` was the closest
   available word and it named the wrong stage.
2. **A descriptor on EVERY result, including one that left nothing out.** This
   rule used to say the opposite — ``None`` rather than a ``complete`` descriptor,
   on the grounds that a descriptor costs 70 to 98 characters of JSON and that "a
   cut happened at all is already told by ``brain.TRUNCATED_RENDER_NOTE``, which
   fires whether or not a descriptor exists". **The second half of that sentence
   was true and the conclusion drawn from it was wrong, and the difference is
   measured.** The note says THAT the page was cut; it says nothing about how
   much. The two figures that say how much — ``brain.DELIVERED_LINES_KEY`` and
   ``RENDER_LINES_KEY`` — are written by ``brain._tool_message`` only ``if
   descriptor is not None``, so returning ``None`` here does not merely decline to
   add a note, it **suppresses the cutter's own measurement of the cut**.

   Reproduced on this branch through ``brain._tool_message`` at this tool's real
   9,000-char cap, with every figure inside the tool's OWN production limits — a
   16-row ``enerphit_component`` check whose rows ALL fit (so the old
   ``shown >= total`` path returned ``None``), 30 refs (``_COMPLIANCE_REF_CAP`` is
   30) carrying a 60-character label of the shape ``_compliance_refs`` builds
   (``f"{criterion} ({kind})"``)::

       ref block 3930   render 5245 chars / 30 lines   delivered 4364 / 28 lines
       continuation key present:  False  (before)
                                  True   (after: delivered_lines 28,
                                          render_lines 30)

   881 characters and two whole lines of a certification verdict went missing with
   nothing in the payload able to say so. ~90 characters is the price of the
   sentence that says it, and ``brain`` already drops the descriptor when adding it
   is what starves the result below ``RESULT_FLOOR_CHARS`` — so the cost is capped
   by the wiring and the silence was not. Measured on the ordinary golden at 40
   synthetic 90-char refs, the descriptor also cost the RESULT nothing: payload
   8,694 -> 8,826 characters, delivered render 3,220 either way.
3. **``complete`` is a claim about the PAGE, so it is decided by reading the
   page.** ``tool_spec.check_continuation`` refuses ``complete`` over a page whose
   own text states it withheld items, and every shed in this module is narrated
   with a count (``_omitted_line``, ``_name_list``'s ``(+N more)``). So
   :func:`_descriptor` computes ``tool_spec.page_shed_count`` over this tool's own
   render and grants ``complete`` only when that is 0 — the same function the gate
   in ``tests/test_continuation_contract.py`` uses, so the descriptor and the gate
   cannot disagree by construction. Recomputing the sheds structurally instead
   would be a second definition of the same fact, which is the drift
   ``_compliance_rows_kept`` exists to prevent. Measured cost of the extra render
   plus the scan, 200 reps each on this machine: **109 µs** on the largest golden
   (``check_compliance``, 5,375 chars), 22-64 µs on the other three — against a
   tool advertised to the scheduler in seconds.

   The one case that is neither: this descriptor's own list is whole but the page
   withheld something ELSE. The ordinary ``check_compliance`` golden is exactly
   that — 8 of 8 rows on the page, and ``no_criterion`` carrying the executor's own
   ``"+1 more"`` marker as its sixth element. ``complete`` would be refused and
   would cost the descriptor entirely, so the basis is ``render_capped`` with
   ``total: null``. That understates what is known — the row total IS 8 — and it is
   the closest true statement available, because ``CONTINUATION_SCHEMA`` has no
   field naming a descriptor's UNIT: ``total: 8`` beside a page that withheld a
   NAME would read as "8 of 8 of everything". See the unit note below.
4. **``next_arg`` is stated as ``null`` rather than omitted, and only
   ``trace_impact`` populates it.** Measured over the live schemas
   (``tool_schemas.TOOLS``): ``check_compliance`` advertises ``file_path`` and
   ``standard``; ``review_certification_submission`` advertises ``file_path``
   alone; ``anchor_quantity`` advertises ``file_path`` and ``quantity`` — and
   notably NOT ``k``, which its executor reads and clamps to 12, so a descriptor
   offering ``k`` would name an argument the model cannot send. ``trace_impact``
   advertises ``limit``, described to the model as "Sheet rows to return (1-25,
   default 12)", so raising it is a real remedy and is offered as one. The explicit
   ``null`` on the other three is what stops them being read as "there must be an
   offset argument somewhere": measured against the live registry, **1 of the 27**
   registered specs advertises ``offset`` — ``read_result``, and it means
   CHARACTERS by it, not rows. None of these four advertises one.

**The unit these four count, and the field that does not exist to say so.**
``shown``/``total`` here are ROWS, BLOCKS, PASSAGES and SHEET ROWS respectively —
four units, none of them stated in the descriptor, because ``CONTINUATION_SCHEMA``
has no ``unit`` field. Across the platform the divergence is wider than four:
``read_result`` reports CHARACTERS under the same two key names. Measured
consequence in this module, and it is not hypothetical — it is the reason rule 3's
last paragraph exists: a page that shows every criterion row while withholding one
``no_criterion`` NAME cannot state ``total: 8``, because 8 is true of rows and
false of the page, and nothing in the descriptor can say which was meant. So the
one true number available is thrown away and ``null`` is written instead.
``tool_spec.py`` owns the contract and this module does not add a field to it
unilaterally; this paragraph is the argument, with the case that pays for it.

Validation is log-only this wave (``tool_spec.render_output``): a schema
violation is logged and the payload still goes out. A malformed or raising
continuation is dropped the same way (``tool_spec.continuation_for``) — a note
about a result must never cost the result.
"""
from __future__ import annotations

from typing import Any, Iterable

from .. import tool_schemas
from ..tool_spec import (ToolSpec, ToolSpecError, number_text, page_shed_count,
                         register)

# ── shared schema fragments ───────────────────────────────────────────────────
#
# A workbook cell holds a number, a string ("-" is PHPP's own "no criterion
# applies" marker), a boolean (a checkbox), or nothing. Every payload field below
# that is read straight off the graph gets this union — narrowing it to "number"
# would report a violation on a file PHPP itself wrote.

_CELL_VALUE = {"type": ["number", "string", "boolean", "null"]}
_TEXT = {"type": "string"}
_OPTIONAL_TEXT = {"type": ["string", "null"]}
_OPTIONAL_NUMBER = {"type": ["number", "null"]}

#: The four words every ``check_compliance`` row uses, on every standard. The
#: "file" path says pass/fail/unknown and the standard paths add no_criterion;
#: `_STATUS_WORDS` in `toolkit.py` is what makes the two vocabularies one, and
#: this enum is what stops them drifting apart again.
_STATUS = {"enum": ["pass", "fail", "unknown", "no_criterion"]}

#: The sheet's OWN word, kept beside `status`: "-" is PHPP printing "no criterion
#: applies here", and `None` is "PHPP could not judge this". They are different
#: facts and the payload keeps both, so the schema does too.
_VERDICT = {"enum": ["pass", "fail", "-", None]}


def _parameters(name: str) -> dict:
    """The tool's EXISTING input schema, by reference, from ``tool_schemas.TOOLS``.

    Read from the live list rather than transcribed: ``parameters`` is what goes
    verbatim onto the wire to an OpenAI-compatible endpoint, and a second copy of
    it here would be a second thing to keep true — the first prompt change to
    touch one and not the other would advertise a tool this file no longer
    describes. The dict is carried by reference and is never mutated.
    """
    for entry in tool_schemas.TOOLS:
        function = entry.get("function") or {}
        if function.get("name") == name:
            return function["parameters"]
    raise ToolSpecError(f"compliance: no tool named {name!r} in tool_schemas.TOOLS")


# ── putting a payload value on the page ───────────────────────────────────────

def _scalar(value: Any) -> str:
    """One payload scalar as text, with a number's digits untouched.

    ``none`` — not ``-`` — is how a missing value is spelled here. PHPP writes the
    literal ``"-"`` to mean "this standard applies no criterion to this row", and
    a render that spelled *absent* and *no requirement* the same way would erase
    the distinction ``toolkit._row_is_informative`` and ``_STATUS_WORDS`` exist to
    preserve.
    """
    if isinstance(value, bool):
        # Before the int branch: Python's bool is an int subclass, and
        # `number_text` refuses one for exactly that reason.
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return number_text(value)
    if value is None:
        return "none"
    return str(value)


def _cell_pair(value_cell: Any, limit_cell: Any) -> str:
    """``[Verification!I72 -> Verification!Z72]`` — the two coordinates a verdict
    rests on, kept together because a limit without the cell it was read from is
    the shape of claim this platform does not make."""
    left = _scalar(value_cell)
    right = _scalar(limit_cell)
    return f"[{left} -> {right}]"


def _blocks_that_fit(blocks: Iterable[str], allowance: int) -> tuple[list[str], int]:
    """Whole blocks while they fit. Returns ``(kept, dropped)``.

    Never a partial block, for the reason in the module docstring.
    """
    kept: list[str] = []
    used = 0
    dropped = 0
    for block in blocks:
        cost = len(block) + 1
        if used + cost > allowance:
            dropped += 1
            continue
        kept.append(block)
        used += cost
    return kept, dropped


def _select_by_rank(blocks: list[str], ranks: list[int],
                    allowance: int) -> tuple[set[int], int]:
    """Which blocks fit, chosen most-important-first. Returns ``(kept, dropped)``.

    The rule between the two failure modes, and both are recorded ones.

    ``_fit_list`` stopped at the first element that did not fit, and a 3.1k
    leading table against a 2.8k remainder therefore returned ZERO tables — "the
    model asked for a breakdown and received a note saying the breakdown existed".
    So a block that does not fit is skipped, not fatal.

    But skipping without a floor inverts the ranking: a large gap requirement was
    measured being passed over while a small SATISFIED one took its place, which
    is the opposite of what a gap report is for. So a skip sets a floor — after
    it, a block of the same rank may still fit, and one of a lower rank may not.
    Both failure modes are closed by one rule instead of a choice between them.
    """
    order = sorted(range(len(blocks)), key=lambda i: (ranks[i], i))
    keep: set[int] = set()
    used = 0
    floor: int | None = None
    for i in order:
        if floor is not None and ranks[i] > floor:
            # `order` is sorted by rank, so nothing after this can qualify either.
            break
        cost = len(blocks[i]) + 1
        if used + cost > allowance:
            floor = ranks[i] if floor is None else floor
            continue
        keep.add(i)
        used += cost
    return keep, len(blocks) - len(keep)


def _omitted_line(dropped: int, total: int, what: str, remedy: str) -> list[str]:
    """One line naming an omission, or no line at all. Never a silent drop."""
    if not dropped:
        return []
    return [f"({total - dropped} of {total} {what} shown; {dropped} omitted to keep "
            f"the figures above whole — {remedy})"]


# ── saying so outside the render ──────────────────────────────────────────────

def _descriptor(shown: Any, total: Any, page: Any, *,
                producer_sliced: bool = False,
                next_arg: dict | None = None) -> dict | None:
    """The one shape every continuation in this group returns, or ``None``.

    Called ``_partial`` until 2026-08-28, when it stopped being one: it now
    describes a COMPLETE result too, and the rename is the point. See rule 2 of the
    module docstring for the measurement that forced it — 881 characters of a
    ``check_compliance`` verdict cut away with the payload carrying no figure able
    to say so, because ``brain`` writes ``delivered_lines``/``render_lines`` only
    when a descriptor exists.

    ``page`` is this tool's own render of the same ``(args, value)``. It is a
    required positional rather than an option, so a caller cannot forget it and
    silently fall back to granting ``complete`` unread — the failure mode being
    closed here is a ``complete`` asserted over a page that says otherwise, and a
    defaulted argument would reintroduce it one call site at a time.

    ``producer_sliced`` distinguishes the two ways an item can be missing, and the
    remedies are opposite: an EXECUTOR that sliced (``trace_impact``) is answered
    by raising ``limit``, a RENDER that shed is answered by raising ``limit`` with
    more rows to shed and the same page.

    ``None`` is returned only for a payload whose counts this function cannot
    trust. The type guards are not defensive decoration: ``continuation_for``
    swallows a raising callable and logs it, so an unguarded ``len(None)`` would
    cost a real result its descriptor and leave a stack trace as the only trace;
    and a ``bool`` is an ``int`` in Python, so it is refused explicitly rather than
    silently counted as 0 or 1. ``total < shown`` is refused for the reason
    ``check_continuation`` gives — a total below what is already on the page is a
    shown-count wearing the name "total".
    """
    if isinstance(shown, bool) or isinstance(total, bool):
        return None
    if not isinstance(shown, int) or not isinstance(total, int):
        return None
    if shown < 0 or total < shown:
        return None
    if shown < total:
        return {"shown": shown, "total": total,
                "basis": "capped_by_limit" if producer_sliced else "render_capped",
                "next_arg": next_arg}

    # `shown == total`: this descriptor's own list reached the page whole. Whether
    # the PAGE is whole is a different question and the page is the only thing that
    # can answer it — every shed in this module narrates its own count, so a
    # `page_shed_count` of 0 over a render composed by this module means nothing
    # was withheld anywhere on it.
    if page_shed_count(page):
        # Something else on the page is missing. `complete` is refused by the
        # contract here and rightly; `total` cannot be stated either, because the
        # number this function knows (`shown`) is true of ITS list and the claim
        # would be read as true of the page. `render_capped` with `total: null` is
        # the strongest statement that is true of both.
        return {"shown": shown, "total": None, "basis": "render_capped",
                "next_arg": next_arg}
    return {"shown": shown, "total": shown, "basis": "complete", "next_arg": None}


# ══════════════════════════════════════════════════════════════════════════════
# 1. check_compliance
# ══════════════════════════════════════════════════════════════════════════════
#
# ONE schema for two payload shapes. `standard="file"` reads the active column K
# beside each KPI (`_check_compliance_file`); every other standard reads that
# standard's own columns out of the same workbook (`_check_compliance_standard`).
# The repair round deliberately made their ROWS share six keys — status, margin,
# coordinate, limit_cell, limit_exactness, limit_source — "so a caller reading one
# row shape must never have to special-case the other". `required` below is
# exactly that shared set; the keys only one path produces (`group` on the file
# path; `label`, `value_cell`, `verdict`, the alternative column and `per_class`
# on the others) are optional properties. Writing them as two schemas would be
# writing down the special case the repair round removed.

_PER_CLASS = {
    "type": "object",
    "description": "PHPP's own PER limit per certification class (row 55).",
    "additionalProperties": False,
    "properties": {"classic": _CELL_VALUE, "plus": _CELL_VALUE, "premium": _CELL_VALUE},
}

#: The refs a row's figures rest on, by figure. Only refs actually minted appear
#: (`toolkit._COMPLIANCE_REF_CAP` can stop short of a passing row's margin), and
#: every id resolves in the same result's evidence.
_ROW_REF_IDS = {
    "type": "object",
    "description": "ref_id of the evidence behind each figure of this row.",
    "additionalProperties": False,
    "properties": {"value": _TEXT, "limit": _TEXT, "alt_limit": _TEXT, "margin": _TEXT,
                   "beyond_limit": _TEXT},
}

_CRITERION_ROW = {
    "type": "object",
    "additionalProperties": False,
    "required": ["criterion", "value", "limit", "status", "margin", "coordinate",
                 "limit_cell", "limit_exactness", "limit_source"],
    "properties": {
        "criterion": _TEXT,
        "label": _TEXT,
        "unit": _TEXT,
        "value": _CELL_VALUE,
        "value_cell": _OPTIONAL_TEXT,
        "limit": _CELL_VALUE,
        "limit_cell": _OPTIONAL_TEXT,
        "verdict": _VERDICT,
        "status": _STATUS,
        "margin": _OPTIONAL_NUMBER,
        "coordinate": _OPTIONAL_TEXT,
        "group": _TEXT,
        "alt_limit": _CELL_VALUE,
        "alt_limit_cell": _OPTIONAL_TEXT,
        # Kept only when it is a real criterion: `_check_compliance_standard`
        # pops all three unless `alt_verdict` reads pass or fail.
        "alt_verdict": {"enum": ["pass", "fail"]},
        "limit_exactness": {"enum": ["exact", "selector_dependent", "zone_dependent",
                                     "unknown", "not_evaluable", "not_from_workbook"]},
        "limit_source": {"enum": ["workbook", "bodye_constant"]},
        "per_class": _PER_CLASS,
        "ref_ids": _ROW_REF_IDS,
        # Only on a failing row whose margin was published as a ref (failing rows
        # are minted first, so only a table past `_COMPLIANCE_REF_CAP` can miss
        # one): how far past the limit the value sits, positive (value − limit
        # under `<=`, limit − value under `>=`) — `-margin`, computed by the
        # executor so no render or answer has to negate a figure itself.
        "beyond_limit": {"type": "number"},
    },
}

_CHECK_COMPLIANCE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["standard", "criteria", "groups", "verdict", "binding_criterion",
                 "unknowns", "selected_standard", "zone", "note", "limits_source",
                 "limits_note", "disclaimer"],
    "properties": {
        "standard": {"enum": ["file", "passive_house", "enerphit", "enerphit_component",
                              "bodye_low_energy_building"]},
        "criteria": {"type": "array", "items": _CRITERION_ROW},
        # The EnerPHit component block (Verification rows 61-78). `None` on every
        # other standard — an absent table and an empty one are different facts.
        "component_method": {"type": ["array", "null"], "items": _CRITERION_ROW},
        "no_criterion": {"type": ["array", "null"], "items": _TEXT},
        "groups": {"type": "object", "additionalProperties": {"enum": ["pass", "fail", "-"]}},
        "verdict": {"enum": ["pass", "fail", "incomplete"]},
        # The tightest row, as a SUMMARY — `null` when nothing had a margin.
        "binding_criterion": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["criterion", "value", "limit", "coordinate", "status", "margin"],
            "properties": {
                "criterion": _TEXT, "value": _CELL_VALUE, "limit": _CELL_VALUE,
                "unit": _TEXT, "group": _TEXT, "value_cell": _OPTIONAL_TEXT,
                "limit_cell": _OPTIONAL_TEXT, "coordinate": _OPTIONAL_TEXT,
                "verdict": _VERDICT, "status": _STATUS,
                "margin": {"type": "number"},
                "limit_exactness": _TEXT, "limit_source": _TEXT,
                # On the `file` path the binding row IS a criteria row, so it
                # carries whatever a row carries.
                "ref_ids": _ROW_REF_IDS, "beyond_limit": {"type": "number"},
            },
        },
        "unknowns": {"type": "array", "items": _TEXT},
        "selected_standard": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cell", "value", "standard_name"],
            "properties": {
                "cell": _TEXT, "value": _CELL_VALUE, "standard_name": _OPTIONAL_TEXT,
                "standard_index": _CELL_VALUE, "method_code": _CELL_VALUE,
                "is_component_method": {"type": ["boolean", "null"]},
                "new_build_cell": _TEXT, "new_build_value": _CELL_VALUE,
                "is_new_build": {"type": ["boolean", "null"]},
            },
        },
        "zone": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["cell", "raw", "zone"],
            "properties": {"cell": _TEXT, "raw": _TEXT, "zone": {"type": "integer"},
                           "name": _OPTIONAL_TEXT},
        },
        "exactness": {
            "type": "object",
            "additionalProperties": False,
            "required": ["exact", "reason"],
            "properties": {"exact": {"type": "boolean"}, "reason": _OPTIONAL_TEXT},
        },
        "exactness_notes": {"type": ["object", "null"], "additionalProperties": _TEXT},
        "note": _TEXT,
        "limits_source": _TEXT,
        "limits_note": _TEXT,
        "disclaimer": _TEXT,
    },
}

#: How many characters of criterion/component rows this render will spend.
#:
#: The arithmetic, measured rather than guessed. `check_compliance` carries a
#: per-tool cap of 9,000 (`brain.PAYLOAD_CAP_BY_TOOL`, raised there for exactly
#: this tool because `enerphit_component`'s two tables starved at the 6,000
#: "cheap" cap). Its citable-id block is bounded at `_COMPLIANCE_REF_CAP` = 30
#: refs, and 30 refs of this tool's shape measure **3,210 chars** through
#: `brain._fit_refs` at this cap (they are under its 65% budget, so no label is
#: abbreviated and that is the real figure, not a ceiling). That leaves ~5,700 for
#: the render. The fixed part — framing, selector, groups, binding row, the two
#: guardrail notes and the annotation lists — measures 2,877 on the
#: `enerphit_component` payload of `tests/test_tool_specs_compliance.py`, so 2,700
#: is what is left for rows.
#:
#: A row costs ~155 chars, so the full EnerPHit check (8 criteria + 18 component
#: rows) does not fit whole and sheds its passing rows: that is stated in the
#: render and it is strictly better than what it replaces, because `_fit` sheds
#: the same rows at ~230 chars of JSON each and sheds them by serialisation order
#: rather than by whether they failed.
_COMPLIANCE_ROW_ALLOWANCE = 2700

#: Shared by the three annotation blocks — exactness notes, `unknowns`,
#: `no_criterion` — in that order. They are the payload's "what was not judged"
#: half: real information, but never at the price of the rows. `no_criterion` is
#: already bounded to 5 names by the executor; the other two are not, and on
#: `enerphit_component` `unknowns` alone is 10 names and 700 chars.
_COMPLIANCE_NOTE_ALLOWANCE = 900


def _row_rank(row: dict) -> int:
    """Failing rows first, then judged-but-passing, then the rest.

    `toolkit._compliance_refs` ranks its own 30-ref cap the same way ("those are
    the ones a 'why does this fail' answer needs"), and a render that dropped the
    row a kept ref points at would be the two disagreeing.
    """
    status = row.get("status")
    if status == "fail":
        return 0
    if status == "unknown":
        # PHPP could not judge it: a gap in the check itself, and more informative
        # than another pass.
        return 1
    if status == "pass":
        return 2
    return 3


def _cite(row: dict, kind: str) -> str:
    """`` [c1a2b3c4d5e]`` — the ref behind one figure, printed beside it.

    The live agent eval (2026-09-30) measured the model citing a limit against
    the VALUE ref of the same row, and a margin ref for a limit: every id it needed
    was in ``citable_evidence``, twenty lines away from the figure. An id beside
    its number is the one it copies. Empty when no ref was minted for that figure.
    """
    rid = (row.get("ref_ids") or {}).get(kind)
    return f" [{rid}]" if rid else ""


def _criterion_line(row: dict) -> str:
    parts = [f"  {_scalar(row.get('status'))} {_scalar(row.get('criterion'))}"]
    label = row.get("label")
    if label:
        # Kept, not dropped as decoration: `windows_uw_installed_vertical` reads
        # "Windows/Entrance doors (UW/D,installed)", and that the row covers
        # entrance doors as well as windows is a fact about what was measured
        # (CLAUDE.md, on Verification!I72) that the key alone does not carry.
        parts.append(f'"{label}"')
    unit = f" {row['unit']}" if row.get("unit") else ""
    parts.append(f"{_scalar(row.get('value'))}{unit}{_cite(row, 'value')} vs limit "
                 f"{_scalar(row.get('limit'))}{_cite(row, 'limit')}")
    if row.get("margin") is not None:
        parts.append(f"margin {_scalar(row['margin'])}{_cite(row, 'margin')}")
    if row.get("beyond_limit") is not None:
        parts.append(f"beyond limit by {_scalar(row['beyond_limit'])}"
                     f"{_cite(row, 'beyond_limit')}")
    parts.append(_cell_pair(row.get("coordinate") or row.get("value_cell"),
                            row.get("limit_cell")))
    # `group` is deliberately absent: `_check_compliance_standard` pops it off
    # every row because the payload's own `groups` dict already carries it once
    # per group, "the same character cost with no new information".
    exactness = row.get("limit_exactness")
    source = row.get("limit_source")
    if exactness or source:
        parts.append(f"limit {_scalar(source)}/{_scalar(exactness)}")
    if row.get("alt_verdict"):
        parts.append(f"alternative limit {_scalar(row.get('alt_limit'))}"
                     f"{_cite(row, 'alt_limit')} {_scalar(row['alt_verdict'])} "
                     f"[{_scalar(row.get('alt_limit_cell'))}]")
    per_class = row.get("per_class")
    if isinstance(per_class, dict) and per_class:
        # Three more real limits out of the workbook (AY/AZ/BA55). Dropping them
        # would make "which PER class does this reach" unanswerable without a
        # second call.
        by_class = ", ".join(f"{k}={_scalar(v)}" for k, v in per_class.items())
        parts.append(f"PER by class: {by_class}")
    return "; ".join(parts)


def _compliance_rows_kept(value: Any) -> tuple[list[str], set[int], int, int]:
    """``(row lines, which of them fit, criteria count, component count)``.

    ONE selection, called twice — by the render that prints the rows and by the
    continuation that counts them. Extracted rather than repeated: the two figures
    a continuation states are worth nothing if they can drift from the render they
    describe, and a second copy of `_select_by_rank`'s floor rule is exactly how
    that drift would arrive.

    Both tables are one pool because the render budgets them as one pool — see the
    comment at the call site for why an `enerphit_component` check that let its
    criteria table spend the component table's allowance would reproduce the C1
    failure this wave exists to stop.
    """
    payload = value if isinstance(value, dict) else {}
    criteria = list(payload.get("criteria") or [])
    component = list(payload.get("component_method") or [])
    rows_all = criteria + component
    rendered = [_criterion_line(row) for row in rows_all]
    keep, _ = _select_by_rank(rendered, [_row_rank(row) for row in rows_all],
                              _COMPLIANCE_ROW_ALLOWANCE)
    return rendered, keep, len(criteria), len(component)


def _name_list(names: Any, allowance: int) -> str:
    """``a, b, c (+N more)`` — whole names, and the count of the ones left out.

    Names are dropped one at a time rather than the list being dropped whole: a
    criterion PHPP could not judge is a fact of its own, and seven of ten of them
    is a smaller answer where none of them is a different one.
    """
    kept, dropped = _blocks_that_fit([str(n) for n in (names or [])], allowance)
    return ", ".join(kept) + (f" (+{dropped} more)" if dropped else "")


def _render_check_compliance(args: dict, value: Any) -> str:
    """The verdict, the standard it is a verdict against, and every cell behind it.

    Reads the PAYLOAD's ``standard``, not ``args``: ``standard`` defaults to
    ``"file"`` inside the executor, so on the commonest call of all the argument
    is absent and the payload is the only place that says what was checked.
    """
    standard = _scalar(value.get("standard"))
    # Rule 2 of the module docstring: the framing precedes the verdict it
    # qualifies. The tool and the standard name the call; the disclaimer comes
    # next; only then does a pass/fail word appear anywhere in this string.
    lines = [f"check_compliance standard={standard}", _scalar(value.get("disclaimer"))]
    if value.get("note"):
        lines.append(f"note: {value['note']}")
    lines.append(f"verdict: {_scalar(value.get('verdict'))}")

    selector = value.get("selected_standard") or {}
    selector_line = (f"this file's own selector: {_scalar(selector.get('cell'))} = "
                     f"{_scalar(selector.get('value'))}")
    if selector.get("standard_name"):
        selector_line += f" ({selector['standard_name']})"
    zone = value.get("zone") or {}
    if zone:
        selector_line += (f"; climate zone {_scalar(zone.get('zone'))} "
                          f"[{_scalar(zone.get('cell'))} = {_scalar(zone.get('raw'))}]")
    lines.append(selector_line)

    groups = value.get("groups") or {}
    if groups:
        lines.append("groups: " + ", ".join(f"{g}={_scalar(v)}" for g, v in groups.items()))

    binding = value.get("binding_criterion")
    if isinstance(binding, dict) and binding:
        lines.append(
            f"binding criterion: {_scalar(binding.get('criterion'))} — "
            f"{_scalar(binding.get('value'))}{_cite(binding, 'value')} vs limit "
            f"{_scalar(binding.get('limit'))}{_cite(binding, 'limit')}, "
            f"margin {_scalar(binding.get('margin'))}{_cite(binding, 'margin')} "
            f"{_cell_pair(binding.get('coordinate') or binding.get('value_cell'), binding.get('limit_cell'))}")

    exactness = value.get("exactness")
    if isinstance(exactness, dict) and exactness:
        lines.append(f"limit exactness: exact={_scalar(exactness.get('exact'))} — "
                     f"{_scalar(exactness.get('reason'))}")

    # ONE allowance across BOTH tables, ranked together. On `enerphit_component`
    # they are one answer, and a criteria table that spent the component table's
    # budget would reproduce the very failure this wave exists to stop: the C1
    # repair round measured that payload arriving as a verdict word with no
    # component rows behind it. Ranked together, the two envelope failures at
    # Verification!I61 and I72 outrank every passing criteria row above them.
    rendered, keep, n_criteria, n_component = _compliance_rows_kept(value)
    split = n_criteria
    if n_criteria:
        kept = [rendered[i] for i in sorted(keep) if i < split]
        lines.append(f"criteria ({n_criteria}):")
        lines += kept
        lines += _omitted_line(n_criteria - len(kept), n_criteria,
                               "criteria rows", "failing and unjudged rows go first")
    if n_component:
        kept = [rendered[i] for i in sorted(keep) if i >= split]
        lines.append(f"component_method — EnerPHit component table, "
                     f"Verification rows 61-78 ({n_component}):")
        lines += kept
        lines += _omitted_line(n_component - len(kept), n_component,
                               "component rows", "failing and unjudged rows go first")

    # The "what was not judged" half. Each of the three gets its OWN third of the
    # allowance rather than competing for one pool: they answer three different
    # questions — why a limit may not be exact, what PHPP could not judge, and
    # what this standard requires nothing about — and a shared pool means the
    # longest of them silences the other two entirely. `unknowns` is the one that
    # would win: on `enerphit_component` it is 10 criterion names and 700 chars.
    share = _COMPLIANCE_NOTE_ALLOWANCE // 3
    notes = value.get("exactness_notes")
    if isinstance(notes, dict) and notes:
        blocks = [f"exactness note [{criterion}]: {reason}"
                  for criterion, reason in notes.items()]
        kept, dropped = _blocks_that_fit(blocks, share)
        lines += kept
        lines += _omitted_line(dropped, len(blocks), "exactness notes",
                               "each names why one limit is a function of this "
                               "file's own settings")
    unknowns = value.get("unknowns") or []
    if unknowns:
        lines.append(f"unknown — PHPP could not judge these ({len(unknowns)}): "
                     + _name_list(unknowns, share))
    no_criterion = value.get("no_criterion") or []
    if no_criterion:
        lines.append("no_criterion — this standard applies none here: "
                     + _name_list(no_criterion, share))

    if value.get("limits_note"):
        lines.append(f"limits: {value['limits_note']}")
    if value.get("limits_source"):
        lines.append(_scalar(value["limits_source"]))
    return "\n".join(lines)


def _continue_check_compliance(args: dict, value: Any) -> dict | None:
    """How many criterion rows of this check reached the render.

    The unit is a ROW — one verdict, its value, its limit and the two cells both
    were read from — pooled across ``criteria`` and ``component_method`` because
    the render ranks and budgets them as one pool.

    ``total`` is the number of rows THIS CHECK PRODUCED, which is what the render
    was handed. It is deliberately not "every criterion the standard names": the
    executor's ``_filter_informative`` drops rows PHPP applies no criterion to, and
    those are a different fact reported under ``no_criterion`` — a name list the
    executor itself bounds at 5 with its own ``+N more``. Folding the two together
    would produce a ``total`` no reader could interpret and no producer counted.

    ``next_arg`` is ``null``: ``check_compliance`` advertises ``file_path`` and
    ``standard``, and ``standard`` asks a DIFFERENT question rather than showing
    more of this one's answer. The remedy the render prints is the honest one —
    the failing and unjudged rows are the ones kept.

    **A descriptor on every result, and this is the tool the rule was written
    for.** Reported by review as the only tool in the platform whose render could
    be cut by ``brain._fit_text`` while the payload carried no descriptor at all —
    ``_partial`` returned ``None`` whenever the rows happened to fit, and
    ``brain._tool_message`` writes ``delivered_lines``/``render_lines`` only beside
    a descriptor. Reproduced here at production shape (16 rows all fitting, 30
    refs at ``_COMPLIANCE_REF_CAP``, a 60-char label): 4,364 of 5,245 render
    characters delivered, 28 of 30 lines, ``continuation`` key absent. Rule 2 of
    the module docstring carries the figures;
    ``tests/test_tool_specs_compliance.py::test_a_cut_render_always_carries_a_descriptor``
    is the regression.

    ``value`` is guarded as a dict before the page is composed:
    ``_render_check_compliance`` reads ``value.get(...)`` directly and would raise
    on anything else, and while ``continuation_for`` would catch that, "declined
    because the payload is not a dict" and "the tool has a bug" must not arrive as
    the same log line.
    """
    if not isinstance(value, dict):
        return None
    _rendered, keep, n_criteria, n_component = _compliance_rows_kept(value)
    return _descriptor(len(keep), n_criteria + n_component,
                       _render_check_compliance(args, value))


def _present_check_compliance(args: dict, value: Any) -> dict:
    """``{"card": "compliance"}`` — declared now that there is a panel to name.

    THE ORDER MATTERED AND WAS RIGHT. The paragraph at the top of this module said
    this card stayed undeclared "because no such view exists to name", and a card
    naming a panel nobody can open is a contract with no other party. The view
    exists as of this change (``ComplianceView`` in
    ``web/src/components/ToolResultView.tsx``), so that reason is spent and the
    declaration follows the view rather than leading it.

    What the client does with this payload that a raw JSON dump could not:

    * leads with ``limits_source``, because a limit read out of the WORKBOOK and a
      limit read out of the BODYE CORPUS are different claims, and this platform's
      first rule is that the reader is entitled to see which one is being made;
    * lifts ``binding_criterion`` above the table — a table in which one of eight
      rows decides the verdict is a table the reader has to solve;
    * renders ``unknowns`` as a gap in what was measured rather than as red rows,
      which is exactly the distinction the ``incomplete`` verdict carries;
    * renders ``disclaimer`` unconditionally. The output schema requires it and it
      is a guardrail, not a footer.
    """
    return {"card": "compliance"}


CHECK_COMPLIANCE = register(ToolSpec(
    name="check_compliance",
    parameters=_parameters("check_compliance"),
    output_schema=_CHECK_COMPLIANCE_SCHEMA,
    render=_render_check_compliance,
    presentation_meta=_present_check_compliance,
    continuation=_continue_check_compliance,
))


# ══════════════════════════════════════════════════════════════════════════════
# 2. review_certification_submission
# ══════════════════════════════════════════════════════════════════════════════
#
# `cert_review.review_submission` answers a different question from
# check_compliance: not "do the numbers meet the limits" but "would a certifier
# accept the evidence". Its four statuses are deliberately not a fifth pass/fail,
# and `not_evaluable_by_platform` is the one that must never be quietly rendered
# as a gap the platform could close — there is no certifier-accepted psi solver
# embeddable here, and saying so is the honest answer.

_EVIDENCE_ITEM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "value", "label"],
    "properties": {"coordinate": _OPTIONAL_TEXT, "value": _CELL_VALUE,
                   "label": _OPTIONAL_TEXT},
}

_PSI_DERIVED = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate", "value", "unit", "ref_id", "method", "inputs"],
    "properties": {
        "coordinate": _OPTIONAL_TEXT,
        "value": {"type": ["number", "null"]},
        "unit": _OPTIONAL_TEXT,
        "ref_id": _OPTIONAL_TEXT,
        "method": _TEXT,
        "inputs": {"type": "array", "items": {"type": "string"}},
    },
}

_JUNCTION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["row", "label", "psi", "psi_coordinate"],
    "properties": {
        "row": {"type": ["integer", "null"]},
        "label": _CELL_VALUE,
        "psi": _CELL_VALUE, "psi_coordinate": _OPTIONAL_TEXT,
        "length_m": _CELL_VALUE, "length_coordinate": _OPTIONAL_TEXT,
        "fRsi": _CELL_VALUE, "fRsi_coordinate": _OPTIONAL_TEXT,
        "certified_connector_link": _CELL_VALUE,
        "certified_connector_coordinate": _OPTIONAL_TEXT,
        "group_id": _OPTIONAL_TEXT,
        "field_refs": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "psi": _OPTIONAL_TEXT,
                "length": _OPTIONAL_TEXT,
                "fRsi": _OPTIONAL_TEXT,
                "connector": _OPTIONAL_TEXT,
                "psi_length_contribution": _OPTIONAL_TEXT,
            },
        },
        "psi_length_contribution": _PSI_DERIVED,
    },
}

#: `_resolve_component` returns `None` for a non-string workbook entry, so a
#: `resolutions` list really can carry nulls — the item type says so rather than
#: reporting a violation on a file that typed a number into a product cell.
_RESOLUTION = {
    "type": ["object", "null"],
    "additionalProperties": False,
    "required": ["resolved", "queried_name"],
    "properties": {
        "resolved": {"type": "boolean"},
        "queried_name": _TEXT,
        "confidence": {"enum": ["exact", "fuzzy_substring"]},
        "pk": {"type": ["string", "number", "null"]},
        "cert_id": {"type": ["string", "number", "null"]},
        "name": _OPTIONAL_TEXT,
        "manufacturer": _OPTIONAL_TEXT,
        "type": _OPTIONAL_TEXT,
        "note": _TEXT,
        "did_you_mean": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "properties": {"name": _OPTIONAL_TEXT,
                                     "manufacturer": _OPTIONAL_TEXT,
                                     "type": _OPTIONAL_TEXT}},
        },
    },
}

_CERT_STATUS = {"enum": ["evidenced", "defaulted", "missing", "not_evaluable_by_platform"]}

_REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["criteria_version", "criteria_version_note", "certification_class_claimed",
                 "requirements", "summary", "disclaimer"],
    "properties": {
        "criteria_version": _TEXT,
        "criteria_version_note": _TEXT,
        "certification_class_claimed": _OPTIONAL_TEXT,
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "title", "criterion_source", "status", "detail",
                             "evidence"],
                "properties": {
                    "id": _TEXT, "title": _TEXT, "criterion_source": _TEXT,
                    "status": _CERT_STATUS, "detail": _TEXT,
                    "evidence": {"type": "array", "items": _EVIDENCE_ITEM},
                    "junction_count": {"type": "integer"},
                    "junctions": {"type": "array", "items": _JUNCTION},
                    "resolutions": {"type": "array", "items": _RESOLUTION},
                    "certificate_id_recorded": {"type": "boolean"},
                },
            },
        },
        "summary": {
            "type": "object",
            "additionalProperties": False,
            "required": ["evidenced", "defaulted", "missing",
                         "not_evaluable_by_platform", "total"],
            "properties": {"evidenced": {"type": "integer"}, "defaulted": {"type": "integer"},
                           "missing": {"type": "integer"},
                           "not_evaluable_by_platform": {"type": "integer"},
                           "total": {"type": "integer"}},
        },
        "disclaimer": _TEXT,
    },
}

#: Characters this render will spend on full requirement BLOCKS. Every
#: requirement still gets a header line whatever happens, so nothing disappears;
#: the allowance decides how many also carry their detail, source citation and
#: evidence.
#:
#: The tool is billed "compile", and `brain.EXPENSIVE_PAYLOAD_CLASSES` is
#: {"recalc", "sweep"} — so it gets the plain 6,000-char cap, not the 9,000 one
#: `check_compliance` was given.
#:
#: **That cap is the binding constraint here, and it is tight enough to be worth
#: reporting rather than absorbing.** This tool mints one citable ref per unique
#: evidence coordinate, and `_check_thermal_bridges` alone contributes up to 20 (a
#: junction each) with up to 10 more from `_check_shading`. Measured through
#: `brain._fit_refs` at this cap: **27 refs of this tool's shape are 2,106 chars**
#: — under the 65% label budget, so nothing is abbreviated and that is the real
#: figure. 6,000 − 2,106 leaves ~3,900 for the whole render, and the fixed part
#: (disclaimer, criteria version, class, summary and 14 header lines) measures
#: 2,133 chars on the 14-requirement fixture in
#: `tests/test_tool_specs_compliance.py`. 1,700 is what is left.
#:
#: What that buys, measured on that fixture: three of the four `missing`
#: requirements carry their full detail, criterion citation, evidence cells and
#: component resolutions; the other eleven carry a status line, and the render is
#: 3,537 chars. **Raising this is one `PAYLOAD_CAP_BY_TOOL` entry away** — the
#: same entry `check_compliance` already has, for the same reason — and that is a
#: `brain.py` change, not one this module may make.
_REVIEW_BLOCK_ALLOWANCE = 1700

#: Junction rows printed inside the thermal-bridge block. `junction_count` states
#: the true total beside them, so a capped list is never mistaken for the whole
#: schedule. `cert_review` itself carries at most 30.
_REVIEW_JUNCTION_ROWS = 12

#: Gaps before evidence. The tool exists to answer "what would a certifier
#: reject", so a payload that has to shed detail sheds the requirements that are
#: already satisfied. `not_evaluable_by_platform` ranks after the two fixable
#: gaps but before `evidenced`: it is a standing gap by design, not an error to
#: fix in this platform, and it must still be visible.
_CERT_RANK = {"missing": 0, "defaulted": 1, "not_evaluable_by_platform": 2, "evidenced": 3}


def _requirement_header(req: dict) -> str:
    return f"[{_scalar(req.get('status'))}] {_scalar(req.get('id'))} — {_scalar(req.get('title'))}"


def _requirement_block(req: dict) -> str:
    lines = [_requirement_header(req)]
    # `detail` is the executor's own sentence and carries its own numbers
    # (`f"PER = {value:.1f}"`, "psi entered for 1/1"). It is copied, never
    # reformatted and never clipped: cutting it would cut a figure in half.
    if req.get("detail"):
        lines.append(f"  {req['detail']}")
    if req.get("criterion_source"):
        lines.append(f"  judged against: {req['criterion_source']}")
    for item in req.get("evidence") or []:
        coord = item.get("coordinate")
        where = _scalar(coord) if coord else "(no cell — resolved by name)"
        lines.append(f"  evidence: {where} = {_scalar(item.get('value'))}"
                     + (f" ({item['label']})" if item.get("label") else ""))
    if req.get("junction_count") is not None:
        lines.append(f"  junction_count: {_scalar(req['junction_count'])}")
    junctions = req.get("junctions") or []
    for junction in junctions[:_REVIEW_JUNCTION_ROWS]:
        lines.append(
            f"    row {_scalar(junction.get('row'))} \"{_scalar(junction.get('label'))}\": "
            f"psi={_scalar(junction.get('psi'))} [{_scalar(junction.get('psi_coordinate'))}], "
            f"length_m={_scalar(junction.get('length_m'))}, "
            f"fRsi={_scalar(junction.get('fRsi'))}, "
            f"connector={_scalar(junction.get('certified_connector_link'))}")
        if junction.get("field_refs"):
            refs = ", ".join(
                f"{name}={_scalar(ref)}"
                for name, ref in junction["field_refs"].items()
                if ref
            )
            if refs:
                lines.append(f"      group {junction.get('group_id')} refs: {refs}")
    if len(junctions) > _REVIEW_JUNCTION_ROWS:
        lines.append(f"    ({_REVIEW_JUNCTION_ROWS} of {len(junctions)} junction rows "
                     f"shown; junction_count above is the true total)")
    for resolution in req.get("resolutions") or []:
        if not isinstance(resolution, dict):
            lines.append("    resolution: none (the workbook entry was not a product name)")
            continue
        head = f"    \"{_scalar(resolution.get('queried_name'))}\" -> "
        if resolution.get("resolved"):
            head += (f"certificate {_scalar(resolution.get('cert_id'))} · "
                     f"{_scalar(resolution.get('manufacturer'))} · "
                     f"{_scalar(resolution.get('name'))} "
                     f"({_scalar(resolution.get('confidence'))})")
        else:
            head += "NOT resolved to a certified record"
        lines.append(head)
        if resolution.get("note"):
            lines.append(f"      {resolution['note']}")
        for candidate in resolution.get("did_you_mean") or []:
            lines.append(f"      did you mean: {_scalar(candidate.get('name'))} · "
                         f"{_scalar(candidate.get('manufacturer'))}")
    if req.get("certificate_id_recorded") is not None:
        lines.append(f"  certificate_id_recorded: {_scalar(req['certificate_id_recorded'])}")
    return "\n".join(lines)


def _review_blocks_kept(value: Any) -> tuple[list[dict], list[str], list[int], set[int]]:
    """``(requirements, their blocks, their ranks, which blocks fit)``.

    The same one-selection-two-callers arrangement as `_compliance_rows_kept`, and
    for the same reason. ``keep`` is the set of requirements that reached the
    render with their DETAIL; every requirement outside it still reaches it as a
    header line, which is why the continuation built on this is documented as
    counting full blocks and not appearances.
    """
    payload = value if isinstance(value, dict) else {}
    requirements = list(payload.get("requirements") or [])
    ranks = [_CERT_RANK.get(req.get("status"), 9) for req in requirements]
    rendered = [_requirement_block(req) for req in requirements]
    keep, _ = _select_by_rank(rendered, ranks, _REVIEW_BLOCK_ALLOWANCE)
    return requirements, rendered, ranks, keep


def _render_review_certification_submission(args: dict, value: Any) -> str:
    """A gap list, framed so it can never be read as a certification.

    ``cert_review.DISCLAIMER`` is the longest disclaimer in the platform and it is
    the point of the tool: "a design-stage SUBMISSION REVIEW, not a Passive House
    certification and not a certification pre-check verdict". It goes on line two,
    before a single status word.

    A requirement reduced to its header line loses its PROSE, not its numbers: the
    executor mints a citable cell ref for every evidence coordinate, and
    ``brain._fit_refs``'s one guarantee is that a ref's id, value and unit are
    never dropped. So the 0.021 W/(mK) at ``Areas!R31`` still reaches the model
    even when the thermal-bridge block does not.
    """
    summary = value.get("summary") or {}
    counts = ", ".join(f"{summary.get(status, 0)} {status}"
                       for status in ("missing", "defaulted",
                                      "not_evaluable_by_platform", "evidenced"))
    # The disclaimer before the counts, not after: "4 missing, 7 evidenced" is
    # already a verdict-shaped sentence, and this is the tool whose whole point is
    # that it is not one.
    lines = ["review_certification_submission — a design-stage gap report",
             _scalar(value.get("disclaimer")),
             f"criteria: {_scalar(value.get('criteria_version'))}",
             f"{_scalar(summary.get('total'))} requirements: {counts}",
             "certification class claimed: "
             f"{_scalar(value.get('certification_class_claimed'))}"]

    requirements, rendered, ranks, keep = _review_blocks_kept(value)
    order = sorted(range(len(requirements)), key=lambda i: (ranks[i], i))
    short = len(requirements) - len(keep)
    if short:
        # Before the list, not after it. Everything in this module that says what
        # was left out sits above the thing it describes, because the failure this
        # wave exists to stop is a tail being eaten by a byte counter.
        lines.append(f"({short} of {len(requirements)} requirements below carry a status "
                     f"line only; the gaps carry their full detail. Their evidence cells "
                     f"are in the citable ids, and read_file opens any of them.)")
    # Printed in gap-first order, not source order: unlike a criteria table, this
    # list has no sheet order to be faithful to — `review_submission` appends its
    # checks in the order they were written — and the reader's question is "what
    # is missing", so the missing rows go first.
    for i in order:
        lines.append(rendered[i] if i in keep else _requirement_header(requirements[i]))
    if value.get("criteria_version_note"):
        # Named, not printed. `criteria_version_note` is 560 chars of provenance
        # about WHICH criteria document this is judged against — a third of the
        # block allowance, spent on prose that carries no figure and no cell. The
        # version string itself is above, and the corpus is the only lane allowed
        # to quote the criteria text anyway, so the note is announced and the
        # characters go to the gap list instead.
        lines.append("(criteria_version_note omitted from this view to keep the gap "
                     "list whole — search_knowledge is the only lane that can quote "
                     "the criteria document in any case.)")
    return "\n".join(lines)


def _continue_review_certification_submission(args: dict, value: Any) -> dict | None:
    """How many requirements reached the render carrying their evidence.

    **``shown`` counts full blocks, not appearances, and the difference is the
    whole reason this descriptor is worth its characters.** Every requirement is
    named with its status whatever the allowance does — that is
    ``test_every_requirement_is_named_even_when_no_block_fits`` — so a reader
    counting header lines would conclude the report is complete while the detail
    behind eleven of fourteen of them is absent. The descriptor is the one place
    that says otherwise in numbers.

    ``total`` is ``len(requirements)``, the list this render iterated, rather than
    the ``summary.total`` sitting beside it. They agree on every payload
    ``cert_review.review_submission`` builds (it writes ``summary["total"] =
    len(requirements)``), and reading the list is what keeps them agreeing rather
    than assuming it: a ``total`` that outran the rows it counts is the defect this
    contract's own gate was written against.

    ``next_arg`` is ``null``: this tool advertises ``file_path`` and nothing else,
    so there is no argument the model can send to be given more. The remedy is
    real and is in the render — the gaps are the requirements kept whole, and the
    evidence cells of the rest are in the citable ids, where ``read_file`` opens
    any of them.

    NOT the unit, deliberately: junction rows. ``_check_thermal_bridges`` slices at
    20 and this render prints 12, but each requirement states its own
    ``junction_count`` on its own line, so that partiality is already reported
    where it belongs and at the granularity it belongs to.

    The basis is ``render_capped``: ``cert_review.review_submission`` hands this
    render every requirement it built and ``_select_by_rank`` is what drops the
    blocks. This render is also the one that sheds SILENTLY — every requirement is
    still named, so the page states no count and ``page_shed_count`` reads 0 over
    it. That is why the descriptor is the only thing that can say so, and why
    ``render_capped`` is deliberately not refused on a page that admits nothing.
    """
    if not isinstance(value, dict):
        return None
    requirements, _rendered, _ranks, keep = _review_blocks_kept(value)
    return _descriptor(len(keep), len(requirements),
                       _render_review_certification_submission(args, value))


def _present_review_certification_submission(args: dict, value: Any) -> dict:
    """``{"card": "submission"}`` — declared now that there is a panel to name.

    THE ARGUMENT IS WRITTEN IN THE PRODUCER'S OWN SOURCE.
    ``cert_review.review_submission`` returns ``summary`` BEFORE ``requirements``,
    and its comment says why: "the client slices the first 2,000 characters" and
    with the requirement list first "the counts a reader needs to see (how many
    evidenced, how many missing) sat past the cut". A producer arranging its
    payload around a consumer's DEBUGGING FALLBACK is the clearest possible
    statement that the fallback was doing a job it was never meant to do.

    NOT ``compliance``. That card's gloss in ``events.CardKind`` rules it out in
    as many words — "criteria, limits and pass/fail against a NAMED standard —
    never file defects, never evidence-completeness" — and this tool is exactly
    evidence-completeness. A workbook can pass every KPI and still be
    unsubmittable, which is the whole reason this tool is not that one.

    What the client does with this payload that a 2,000-character slice could not:

    * leads with ``summary``'s four counts, so "would a certifier accept this"
      has an answer before the reader has read eleven requirements;
    * keeps the four statuses APART. ``not_evaluable_by_platform`` is not a gap
      the platform could close — there is no certifier-accepted psi solver
      embeddable here — and rendering it beside ``missing`` would promise work
      nobody can do. ``defaulted`` is a third thing again: a value is present and
      it is the template's, which a certifier reads as no claim at all;
    * shows each requirement's ``evidence`` as CELL COORDINATES the reader can
      open, which is the difference between "evidenced" as a word and as a fact;
    * renders ``criteria_version`` and ``disclaimer`` unconditionally. Both are
      guardrails: a gap list against an unnamed version of the criteria is not a
      gap list.
    """
    return {"card": "submission"}


REVIEW_CERTIFICATION_SUBMISSION = register(ToolSpec(
    name="review_certification_submission",
    parameters=_parameters("review_certification_submission"),
    output_schema=_REVIEW_SCHEMA,
    render=_render_review_certification_submission,
    presentation_meta=_present_review_certification_submission,
    continuation=_continue_review_certification_submission,
))


# ══════════════════════════════════════════════════════════════════════════════
# 3. anchor_quantity
# ══════════════════════════════════════════════════════════════════════════════
#
# The bidirectional join: brain A (the file's own cells) and brain B (the corpus)
# in one call. Two fields here are irreplaceable for reasons this repository
# measured:
#
#   `consistency` — one PRE-COMPUTED sentence comparing the file's value against
#   the standard's criterion. `toolkit._consistency_line`'s docstring says why it
#   is not left to the model: "comparing floats in prose is how a 0.6000001 'miss'
#   or a sign-flipped margin gets invented". A render that dropped it hands that
#   comparison back to the model.
#
#   `knowledge_side.passages[].text` — the corpus text. `brain._compact_ref`
#   carries ref, label, value and unit and NOT text, so the passage prose reaches
#   the model through this payload and nowhere else. CLAUDE.md records what
#   happens when it does not: "passage refs compacted to ref+label, so the
#   EnerPHit Table 2 was restated from memory while citing a real ref."

_PASSAGE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "section", "text", "score"],
    "properties": {"source": _OPTIONAL_TEXT, "section": _OPTIONAL_TEXT,
                   "text": _TEXT, "score": _OPTIONAL_NUMBER},
}

_NAMED_RANGE_CELL = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate"],
    "properties": {"coordinate": _TEXT, "value": _CELL_VALUE, "sheet": _TEXT,
                   "named_range": _TEXT, "label": _TEXT},
}

_ANCHOR_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["quantity", "file_side", "knowledge_side", "passage_anchors",
                 "consistency", "limits_source", "note", "disclaimer"],
    "properties": {
        "quantity": _TEXT,
        "file_side": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "kpi": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["key", "label", "coordinate", "value", "matched_via"],
                    "properties": {
                        "key": _TEXT, "label": _TEXT, "coordinate": _OPTIONAL_TEXT,
                        "value": _CELL_VALUE, "sheet": _OPTIONAL_TEXT,
                        "unit": _OPTIONAL_TEXT, "limit": _OPTIONAL_NUMBER,
                        "compare": _OPTIONAL_TEXT,
                        "verdict": {"enum": ["pass", "fail", None]},
                        "margin": _OPTIONAL_NUMBER,
                        "matched_via": {"enum": ["exact key", "alias", "label",
                                                 "key suffix"]},
                    },
                },
                "named_ranges": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["name", "cell_count", "cells"],
                        "properties": {"name": _TEXT, "sheet": _OPTIONAL_TEXT,
                                       "cell_count": {"type": "integer"},
                                       "cells": {"type": "array",
                                                 "items": _NAMED_RANGE_CELL}},
                    },
                },
                # A component-lookup lever (window_uw, glazing_g) has no cell
                # anyone writes; the file side says so rather than going silent.
                "lever": {"type": "object", "additionalProperties": False,
                          "required": ["lever"],
                          "properties": {"lever": _TEXT, "action": _OPTIONAL_TEXT}},
            },
        },
        "knowledge_side": {
            "type": "object",
            "additionalProperties": False,
            "required": ["available", "query", "hit_count", "passages"],
            "properties": {"available": {"type": "boolean"}, "query": _TEXT,
                           "hit_count": {"type": "integer"}, "note": _TEXT,
                           # The grounding verdict, not just the hit count. This
                           # tool used raw `rag.search`, which always returns k
                           # passages, so an off-topic corpus half was shaped
                           # exactly like a well-answered one. Optional rather
                           # than required: `available: false` has no verdict to
                           # report and must not be forced to invent one.
                           "grounding": {"enum": ["grounded", "weak", "none",
                                                  "unavailable"]},
                           "top_score": {"type": ["number", "null"]},
                           "passages": {"type": "array", "items": _PASSAGE}},
        },
        "passage_anchors": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["source", "section", "matched_tokens"],
                      "properties": {"source": _OPTIONAL_TEXT, "section": _OPTIONAL_TEXT,
                                     "matched_tokens": {"type": "array", "items": _TEXT}}},
        },
        "consistency": _OPTIONAL_TEXT,
        "limits_source": _OPTIONAL_TEXT,
        "note": _TEXT,
        "disclaimer": _TEXT,
    },
}

#: Characters this render will spend on corpus passages, whole ones only.
#:
#: The executor truncates each passage to 1,200 chars and `k` defaults to 6
#: (max 12), so the worst case is 14,400 against this tool's 6,000-char "cheap"
#: cap: no allocation shows them all, and the only question is how many survive
#: whole. Sized against the WORST case, not the default one, because the render
#: cannot see which it is in: at k=12 the id block is 20 refs and measures 1,940
#: chars through `brain._fit_refs`, leaving 4,060, of which 1,210 is fixed (the
#: two guardrail notes, the disclaimer and the consistency line). 2,100 for
#: passages plus 600 for the file side lands the message at ~5,850. At the default
#: k=6 the id block is 873 and the same allowances leave ~1,200 of headroom.
#:
#: Two passages of the ~950-char chunks this corpus holds is fewer than a reader
#: would like and far more than today: measured against `brain._fit`, a k=6
#: payload of 950-char chunks exceeds the data budget, and `_fit` replaces the
#: WHOLE `knowledge_side` dict with `[omitted: N chars]` — it sheds whole values
#: and `knowledge_side` is a dict, not a list, so there is no per-passage shedding
#: to fall back on. Two real passages beat a note saying six existed.
#:
#: A passage that does not fit is left out and COUNTED, never cut:
#: `brain._frame_untrusted_payload` wraps passage text in a closing tag, and half
#: a frame is the thing that defence exists to prevent.
_ANCHOR_PASSAGE_ALLOWANCE = 2100

#: And the same for the file side, which is the only OTHER unbounded list in this
#: group. `anchor_quantity` resolves up to `_MAX_ROWS` (25) named ranges and reads
#: up to 25 cells out of each — 625 rows in the worst case, which no payload cap
#: would survive. One block per named range (its header and its cells together),
#: whole blocks only, so a range is never shown with half its cells.
_ANCHOR_FILE_SIDE_ALLOWANCE = 600


def _anchor_passages_kept(value: Any) -> tuple[list[str], list[str], int]:
    """``(passage blocks, the ones that fit, how many did not)``.

    One selection, two callers, as above. A block is a passage's header line and
    its whole text: `_blocks_that_fit` keeps it entire or leaves it out, because
    `brain._frame_untrusted_payload` wraps that text in a closing tag and half a
    frame is what the defence exists to prevent.
    """
    payload = value if isinstance(value, dict) else {}
    knowledge = payload.get("knowledge_side") or {}
    passages = knowledge.get("passages") or [] if isinstance(knowledge, dict) else []
    blocks = []
    for passage in passages:
        head = (f"  {_scalar(passage.get('source'))} §{_scalar(passage.get('section'))} "
                f"(score {_scalar(passage.get('score'))})")
        blocks.append(f"{head}\n    {_scalar(passage.get('text'))}")
    kept, dropped = _blocks_that_fit(blocks, _ANCHOR_PASSAGE_ALLOWANCE)
    return blocks, kept, dropped


def _render_anchor_quantity(args: dict, value: Any) -> str:
    quantity = _scalar(value.get("quantity"))
    lines = [f"anchor_quantity — {quantity}"]
    lines.append(_scalar(value.get("disclaimer")))
    if value.get("consistency"):
        lines.append(f"consistency (pre-computed by the tool, do not recompute): "
                     f"{value['consistency']}")
    if value.get("note"):
        lines.append(f"note: {value['note']}")

    file_side = value.get("file_side") or {}
    kpi = file_side.get("kpi")
    if isinstance(kpi, dict) and kpi:
        line = (f"file side — KPI {_scalar(kpi.get('key'))} "
                f"\"{_scalar(kpi.get('label'))}\" [{_scalar(kpi.get('coordinate'))}]: "
                f"value {_scalar(kpi.get('value'))}")
        if kpi.get("unit"):
            line += f" {kpi['unit']}"
        if kpi.get("limit") is not None:
            line += (f", limit {_scalar(kpi.get('compare'))}{_scalar(kpi.get('limit'))}"
                     f", verdict {_scalar(kpi.get('verdict'))}"
                     f", margin {_scalar(kpi.get('margin'))}")
        line += f" (matched via {_scalar(kpi.get('matched_via'))})"
        lines.append(line)
    ranges = file_side.get("named_ranges") or []
    range_blocks = []
    for entry in ranges:
        block = [f"file side — named range {_scalar(entry.get('name'))} on sheet "
                 f"{_scalar(entry.get('sheet'))}, "
                 f"{_scalar(entry.get('cell_count'))} cell(s)"]
        for cell in entry.get("cells") or []:
            block.append(f"    {_scalar(cell.get('coordinate'))} = "
                         f"{_scalar(cell.get('value'))}"
                         + (f" ({cell['label']})" if cell.get("label") else ""))
        range_blocks.append("\n".join(block))
    kept_ranges, dropped_ranges = _blocks_that_fit(range_blocks,
                                                   _ANCHOR_FILE_SIDE_ALLOWANCE)
    lines += kept_ranges
    lines += _omitted_line(dropped_ranges, len(range_blocks), "named ranges",
                           "a range is shown with all of its cells or not at all; "
                           "call read_file or find_cells for the rest")
    lever = file_side.get("lever")
    if isinstance(lever, dict) and lever:
        lines.append(f"file side — {_scalar(lever.get('lever'))} is a lever with no cell "
                     f"anyone writes: {_scalar(lever.get('action'))}")

    knowledge = value.get("knowledge_side") or {}
    header = (f"corpus — available={_scalar(knowledge.get('available'))}, "
              f"query \"{_scalar(knowledge.get('query'))}\", "
              f"{_scalar(knowledge.get('hit_count'))} hit(s)")
    # The verdict beside the count, because a count alone reads as an answer: six
    # nearest neighbours to an off-topic quantity is still "6 hit(s)".
    if knowledge.get("grounding"):
        header += f", grounding {_scalar(knowledge['grounding'])}"
        if knowledge.get("top_score") is not None:
            header += f" (top {_scalar(knowledge['top_score'])})"
    if knowledge.get("note"):
        header += f" — {knowledge['note']}"
    lines.append(header)

    blocks, kept, dropped = _anchor_passages_kept(value)
    lines += kept
    lines += _omitted_line(dropped, len(blocks), "corpus passages",
                           "call search_knowledge for the rest; a passage is kept whole "
                           "or left out, never cut")

    for anchor in value.get("passage_anchors") or []:
        lines.append(f"anchored in {_scalar(anchor.get('source'))} "
                     f"§{_scalar(anchor.get('section'))}: matched "
                     + ", ".join(str(t) for t in (anchor.get("matched_tokens") or [])))
    if value.get("limits_source"):
        lines.append(_scalar(value["limits_source"]))
    return "\n".join(lines)


def _continue_anchor_quantity(args: dict, value: Any) -> dict | None:
    """How many corpus passages reached the render whole.

    The unit is a PASSAGE because a passage's text reaches the model through this
    payload and nowhere else — `brain._compact_ref` carries a ref's id, label,
    value and unit and never its text — and CLAUDE.md records what a silently
    dropped one costs: the EnerPHit Table 2 restated from memory while citing a
    real ref.

    ``total`` is the number of passages in this payload, which is exactly
    ``knowledge_side.hit_count``: the executor writes ``hit_count = len(passages)``
    after retrieval, so it is a count of what came back and not of what the corpus
    holds. How many passages the corpus COULD have returned is not knowable from
    here, is not guessed, and is not what this number means.

    ``next_arg`` is ``null``, and this is the trap the contract exists to close.
    The executor reads ``k`` and clamps it to 12 — but ``anchor_quantity``
    advertises only ``file_path`` and ``quantity``, so ``k`` is an argument the
    model has no way to send. Offering it would be the "use offset=13" defect with
    a different name.

    NOT the unit: named ranges, the render's other shed list. Those cells are
    recoverable — ``read_file`` and ``find_cells`` open any of them and each is
    minted as a citable ref beside this render — and the render's own
    ``_omitted_line`` names the count. A passage that is gone is gone.

    Those named ranges are also why this tool reaches the ``render_capped`` /
    ``total: null`` branch of :func:`_descriptor` rather than ``complete`` whenever
    the cells shed and the passages do not: the page states a count it withheld,
    the descriptor's own list is whole, and ``total`` in a unit the page's
    admission is not measured in would be read as a claim about the page.
    """
    if not isinstance(value, dict):
        return None
    blocks, kept, _dropped = _anchor_passages_kept(value)
    return _descriptor(len(kept), len(blocks), _render_anchor_quantity(args, value))


ANCHOR_QUANTITY = register(ToolSpec(
    name="anchor_quantity",
    parameters=_parameters("anchor_quantity"),
    output_schema=_ANCHOR_SCHEMA,
    render=_render_anchor_quantity,
    continuation=_continue_anchor_quantity,
))


# ══════════════════════════════════════════════════════════════════════════════
# 4. trace_impact
# ══════════════════════════════════════════════════════════════════════════════
#
# The forward cone. Its `note` is not commentary — it is the claim limit: "never
# of by how much any of them moves", plus the two paragraphs that stop a false
# conclusion in either direction (a `reaches_kpi: false` KPI cannot be moved until
# the guard condition is satisfied; a cone that ends early on a lever this
# platform advertises as writable does NOT prove the lever is inert, because the
# path runs through a lookup the compiled graph does not carry as an edge — the
# known live bug CLAUDE.md calls "the cause with the broadest blast radius"). That
# text goes near the top for the same reason the disclaimers do.

_AFFECTED_KPI = {
    "type": "object",
    "additionalProperties": False,
    "required": ["coordinate"],
    "properties": {
        "kpi": _TEXT, "coordinate": _TEXT, "current_value": _CELL_VALUE, "unit": _TEXT,
        "precision": {"enum": ["exact", "table", "joined"]},
        "reached_via": {"type": "array", "items": _TEXT},
        # Written only when it is False: a KPI reached solely through a term this
        # workbook has switched off is structurally in the cone and cannot move.
        "reaches_kpi": {"type": "boolean"},
    },
}

_TRACE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["note", "blocked_by_dormant_terms", "traced", "affected_kpis",
                 "affected_kpi_count", "table_mediated_kpi_count",
                 "downstream_cell_count", "sheets_touched", "downstream_by_sheet",
                 "key_downstream_cells", "method"],
    "properties": {
        "note": _TEXT,
        "blocked_by_dormant_terms": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["coordinate", "switched_off_by"],
                      "properties": {"coordinate": _TEXT, "label": _OPTIONAL_TEXT,
                                     "condition": _OPTIONAL_TEXT,
                                     "switched_off_by": {"type": "array", "items": _TEXT}}},
        },
        "traced": {
            "type": "object",
            "additionalProperties": False,
            "required": ["asked", "resolved_via", "coordinate", "seed_count",
                         "named_range"],
            "properties": {
                "asked": _TEXT,
                "resolved_via": {"enum": ["coordinate", "named_range", "lever"]},
                "coordinate": _TEXT,
                "seed_count": {"type": "integer"},
                "named_range": _OPTIONAL_TEXT,
                "takes": _TEXT,
                "current_value": _CELL_VALUE,
                # A u_value lever's first seed is a THICKNESS cell, not a
                # U-value: `_traced_block` drops the raw number and points at
                # change_plan instead, after a transcript showed the model warning
                # a user about "the wall_u=100 placeholder problem" for two turns.
                "current": _TEXT,
            },
        },
        "affected_kpis": {"type": "array", "items": _AFFECTED_KPI},
        "affected_kpi_count": {"type": "integer"},
        "table_mediated_kpi_count": {"type": "integer"},
        "downstream_cell_count": {"type": "integer"},
        "sheets_touched": {"type": "integer"},
        "downstream_by_sheet": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["sheet", "cells"],
                      "properties": {"sheet": _TEXT, "cells": {"type": "integer"}}},
        },
        "key_downstream_cells": {
            "type": "array",
            "items": {"type": "object", "additionalProperties": False,
                      "required": ["coordinate"],
                      "properties": {"coordinate": _TEXT, "named_range": _TEXT,
                                     "label": _TEXT, "value": _CELL_VALUE}},
        },
        "method": _TEXT,
    },
}


def _render_trace_impact(args: dict, value: Any) -> str:
    """The cone, with the sentence that says what a cone is not.

    Every list this payload carries is already bounded by the executor — 25
    resolved seeds, 12 sheet rows, 8 key cells, 3 dormant terms, one row per KPI
    this platform knows — so this render has no allowance of its own and needs
    none. What it does is order: the `note` above the rows it qualifies, and
    `reaches_kpi: FALSE` on the row rather than in a footnote, because a KPI that
    is structurally in the cone and cannot actually move is the one claim this
    tool exists to get right.
    """
    traced = value.get("traced") or {}
    lines = [f"trace_impact — traced {_scalar(traced.get('asked'))} "
             f"(via {_scalar(traced.get('resolved_via'))}) at "
             f"{_scalar(traced.get('coordinate'))}, "
             f"{_scalar(traced.get('seed_count'))} seed cell(s)"]
    if value.get("note"):
        lines.append(f"note: {value['note']}")
    if traced.get("named_range"):
        lines.append(f"named range: {traced['named_range']}")
    if traced.get("takes"):
        lines.append(f"this lever takes: {traced['takes']}")
    if "current" in traced:
        # Present INSTEAD of `current_value` for a u_value lever, and the two are
        # mutually exclusive by construction — printing whichever arrived keeps
        # the trap closed without the render deciding which one is right.
        lines.append(f"current: {_scalar(traced['current'])}")
    if "current_value" in traced:
        lines.append(f"current value: {_scalar(traced['current_value'])}")

    kpis = value.get("affected_kpis") or []
    lines.append(f"affected KPIs ({_scalar(value.get('affected_kpi_count'))}, of which "
                 f"{_scalar(value.get('table_mediated_kpi_count'))} reached through a "
                 f"collapsed table rather than a formula edge):")
    for row in kpis:
        line = (f"  {_scalar(row.get('kpi'))} [{_scalar(row.get('coordinate'))}] "
                f"current {_scalar(row.get('current_value'))}")
        if row.get("unit"):
            line += f" {row['unit']}"
        if row.get("reaches_kpi") is False:
            line += " — reaches_kpi: FALSE (every path runs through a switched-off term)"
        if row.get("precision"):
            line += f" — precision: {_scalar(row['precision'])}"
        if row.get("reached_via"):
            line += " via " + ", ".join(str(r) for r in row["reached_via"])
        lines.append(line)
    if not kpis:
        lines.append("  (none — see the note above before concluding anything from that)")

    for term in value.get("blocked_by_dormant_terms") or []:
        lines.append(f"switched-off term: {_scalar(term.get('coordinate'))} "
                     f"({_scalar(term.get('label'))}) — condition "
                     f"{_scalar(term.get('condition'))} — switched off by "
                     + ", ".join(str(c) for c in (term.get("switched_off_by") or [])))

    sheets = value.get("downstream_by_sheet") or []
    lines.append(f"downstream: {_scalar(value.get('downstream_cell_count'))} cells across "
                 f"{_scalar(value.get('sheets_touched'))} sheets"
                 + (" — " + ", ".join(f"{_scalar(s.get('sheet'))} {_scalar(s.get('cells'))}"
                                      for s in sheets) if sheets else ""))
    cells = value.get("key_downstream_cells") or []
    for cell in cells:
        lines.append(f"  key cell {_scalar(cell.get('coordinate'))}"
                     + (f" ({cell['label']})" if cell.get("label") else "")
                     + (f" named {cell['named_range']}" if cell.get("named_range") else "")
                     + (f" = {_scalar(cell['value'])}" if "value" in cell else ""))
    lines.append(f"method: {_scalar(value.get('method'))}")
    return "\n".join(lines)


#: The largest ``limit`` ``trace_impact`` will honour. Not this module's choice:
#: the executor clamps with ``max(1, min(int(args.get("limit") or 12), 25))`` and
#: the tool's own advertised description says "Sheet rows to return (1-25, default
#: 12)". A ``next_arg`` above this would name a value the executor silently lowers,
#: which is a promise the model would watch go unkept — so
#: ``test_the_offered_limit_is_the_one_the_tool_advertises`` re-reads that
#: description from the live schema rather than trusting this constant.
_TRACE_SHEET_ROWS_MAX = 25


def _continue_trace_impact(args: dict, value: Any) -> dict | None:
    """How many of the cone's sheets are in the table, out of how many it touched.

    The only continuation in this group describing an EXECUTOR's slice rather than
    a render's: ``toolkit.trace_impact`` writes ``sheets[:limit]`` into
    ``downstream_by_sheet`` and its true total into ``sheets_touched`` beside it.
    The render prints every row it is given and budgets nothing, so what is missing
    was already missing when the render was handed the payload.

    **The effective ``limit`` is read off the payload, never off ``args``, and that
    is a measurement rather than a preference.** ``shown`` is
    ``min(len(sheets), limit)``, so whenever ``shown < total`` the slice bit and
    ``shown`` IS the limit that produced it. Parsing ``args["limit"]`` would have to
    re-implement the executor's own ``max(1, min(int(...) or 12), 25)`` clamp —
    including its behaviour on the absent, zero, string and out-of-range forms — to
    arrive at a number the payload already states exactly.

    So the offer is the smallest raise that shows everything, bounded by what the
    tool will honour, and is withheld when it would buy nothing: a cone touching 40
    sheets already listed at ``limit=25`` gets ``total: 40`` and ``next_arg: null``,
    because 25 is the ceiling and asking again would return the same 25 rows.
    ``total`` stays 40 — the count is knowable, and only the remedy is absent.

    ``producer_sliced=True``, and it is the only ``True`` in this module: the slice
    happened in ``toolkit.trace_impact`` and not in the render, so the basis is
    ``capped_by_limit`` and raising ``limit`` genuinely returns more rows. The other
    three are ``render_capped``, where the same raise would return the same page.
    """
    if not isinstance(value, dict):
        return None
    rows = value.get("downstream_by_sheet")
    total = value.get("sheets_touched")
    if not isinstance(rows, list):
        return None
    shown = len(rows)
    reach = min(total, _TRACE_SHEET_ROWS_MAX) if isinstance(total, int) else 0
    next_arg = {"name": "limit", "value": reach} if reach > shown else None
    return _descriptor(shown, total, _render_trace_impact(args, value),
                       producer_sliced=True, next_arg=next_arg)


#: The client view a ``trace_impact`` payload belongs in.
#:
#: A literal, not ``events.CARD_KINDS[...]`` — a ``frozenset`` cannot be indexed,
#: and importing the wire module into a spec module to spell one word would give
#: ``app.tool_specs`` an edge it has no other use for. What makes the literal
#: checkable rather than hopeful is the gate:
#: ``test_the_card_this_module_declares_is_one_of_the_seven`` reads
#: ``events.CARD_KINDS`` — the same object ``events.tool_result`` tests membership
#: in before emitting — so a typo here fails a test instead of degrading a live
#: turn to ``generic`` with only a WARNING to show for it.
_TRACE_IMPACT_CARD = "graph"


def _present_trace_impact(args: dict, value: Any) -> dict:
    """``{"card": "graph"}`` — a cone through the workbook's own formula graph.

    **It reads neither argument, and that is the design and not an oversight.**
    A card names the VIEW a tool's output belongs in, which is a property of the
    tool's output *shape*; it is not a summary of one payload. Conditioning it on
    the value — "declare ``graph`` only when ``affected_kpis`` is non-empty" —
    would put the same tool in a structured panel on one turn and a raw-JSON
    ``<pre>`` on the next, for a reason the user cannot see and the client cannot
    explain. ``TraceImpactView`` already renders an empty cone as the sentence
    "no KPI reached", which is the correct answer to that payload and is more
    informative than the fallback. So: constant, and pure by construction rather
    than by inspection — there is nothing here to read a clock, memoise on
    ``id(value)``, or mutate.

    ``graph`` and not ``generic`` because the payload IS a graph result, and
    because ``ToolResultView.tsx``'s ``TraceImpactView`` already renders it.
    Measured 2026-08-30 by reading that component rather than assuming it: it
    renders ``traced``, ``note``, ``affected_kpis`` (``kpi``, ``coordinate``,
    ``current_value``, ``unit``, ``precision`` and the ``reaches_kpi is False``
    badge), ``downstream_cell_count``, ``sheets_touched`` and
    ``downstream_by_sheet``. **This paragraph first claimed it read
    ``reached_via``, ``blocked_by_dormant_terms`` and ``key_downstream_cells``
    too, and that was false** — ``reached_via`` is declared in the component's TS
    interface and never read in its JSX; the other two appear nowhere in
    ``web/src``. They are in the render this module writes for the MODEL, which
    is a different consumer, and conflating the two is how a comment comes to
    describe a screen nobody built. The card is a re-key of a view that exists,
    which is the only kind of card this module declares (see the module docstring
    for the one it does not).

    A raise here would cost ``{}`` and a log line, never the call:
    ``tool_spec.presentation_meta_for`` owns that discipline for all 27 specs and
    is not re-implemented here. Nothing in this body can raise, which is the
    point of writing it this way rather than a reason to skip the harness —
    ``assert_pure_render`` holds it to the same three-call rule as the render.
    """
    return {"card": _TRACE_IMPACT_CARD}


TRACE_IMPACT = register(ToolSpec(
    name="trace_impact",
    parameters=_parameters("trace_impact"),
    output_schema=_TRACE_SCHEMA,
    render=_render_trace_impact,
    presentation_meta=_present_trace_impact,
    continuation=_continue_trace_impact,
))
