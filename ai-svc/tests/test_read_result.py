"""``read_result`` — the 27th tool: the one that measures nothing.

WHAT THIS FILE IS DEFENDING, in one sentence each.

* **A re-read is not a measurement.** ``read_result`` re-opens text a previous
  tool produced, whose refs that tool already minted. It mints **none**. A second
  ref for the same figure double-counts ``/ops/turns``'
  ``citation_value_mismatches`` and lets a re-read of a ``derived`` value be cited
  as if freshly measured — an audit trail turned into a laundering path.
* **Adding a tool touches seven places, and this platform has been bitten by
  deny-by-enumeration twice** (nineteen unguarded routes; three tool modules each
  carrying a copy of a defective path helper). So the whole path is asserted here,
  end to end, rather than assumed from the fact that one call worked.
* **A locator is not an upload id, by construction and not by luck.**
  ``identity.UPLOAD_ID_RE`` is ``^[0-9a-f]{32}$`` and
  ``identity.may_adopt_unregistered_upload()`` is True whenever no identity header
  is configured — which is a laptop, which is where everybody tests. So the test
  that separates the namespaces runs with adoption ON and carries a positive
  control: the same 32-hex string that ``read_result`` refuses is resolved as a
  workbook by ``main._uploaded_path`` in the same test.
* **Absent is not "skip the check".** ``mcp_server._dispatch_mcp`` passes
  ``ctx = {}`` and ``main._inspect`` passes no ``owner`` key, and both reach every
  executor. A missing owner is a refusal.
* **A paginated read is a loop the model can spend a turn in.** Three bounds are
  asserted: the page never empties while text remains, ``next_offset`` strictly
  increases, and the per-turn budget stops the sequence.

Spills are already isolated: ``conftest._isolate_state`` repoints
``main._UPLOAD_DIR`` into ``tmp_path`` and ``spill.spill_root`` derives the spill
root from the LIVE value of that attribute, so every test here writes under its
own ``tmp_path``. ``test_the_store_these_tests_write_to_is_the_temporary_one``
asserts that rather than trusting it.
"""
from __future__ import annotations

import json

import pytest

from app import brain, evidence, identity, main, spill, tool_spec, tool_schemas, toolkit
from app import mcp_server
from app.settings import settings

OWNER = "alvaro@example.com"
OTHER = "other@example.com"

#: A locator that is well-formed and was never written.
ABSENT = "sp_" + "0" * 32


def _spec():
    tool_spec.load_specs()
    spec = tool_spec.get("read_result")
    assert spec is not None, "read_result has no ToolSpec"
    return spec


def _sweep_text(variants: int) -> str:
    """A ``sweep_changes``-SHAPED render: rows of engine figures, one per line.

    The shape, not the file. The pre-build survey measured ``sweep_changes`` at
    7,514 chars for one change and 138,722 for twenty; what matters here is that
    the text is long, line-structured and full of numbers, which is what a
    recalc-class render is.
    """
    lines = [f"sweep_changes: 5 levers x {variants} variants, one verification gate."]
    for v in range(variants):
        lines.append("")
        lines.append(f"variant {v + 1} — package: wall_u 0.15, "
                     "roof_insulation_thickness_mm 450, glazing_component "
                     "'95ud-Quadruple low-E glazing 12mm Krypton'")
        for k in range(12):
            lines.append(
                f"  Verification!I{36 + k}  heating 80.9877408 -> "
                f"{80.9877408 - v - k * 0.31:0.7f} kWh/(m2a)  load 31.491265162 -> "
                f"{31.491265162 - v * 0.4:0.9f} W/m2  PER 119.421716593 -> "
                f"{119.421716593 - v * 1.7:0.9f}  verified")
    return "\n".join(lines)


def _read(locator, *, owner=OWNER, ctx=None, **args) -> dict:
    """One dispatched call, with a fresh per-turn ctx unless one is supplied."""
    if ctx is None:
        ctx = {"owner": owner} if owner is not None else {}
    return toolkit.dispatch("read_result", {"locator": locator, **args}, ctx)


# ── the whole wiring path, asserted rather than assumed ───────────────────────

def test_the_store_these_tests_write_to_is_the_temporary_one(tmp_path):
    """The precondition every other test here rests on.

    Written first because the failure it guards is silent: if the spill root did
    not follow ``main._UPLOAD_DIR`` into ``tmp_path``, these tests would pass
    while writing into the real data directory — which is precisely the class of
    accident ``conftest._isolate_state`` exists to end.
    """
    root = spill.spill_root()

    assert root is not None
    assert str(tmp_path) in str(root), (root, tmp_path)
    assert not str(root).startswith(str(main._UPLOAD_DIR)), (
        "the spill root must be a SIBLING of the uploads root, never inside it")


def test_read_result_is_wired_at_every_point_a_tool_has_to_be_wired_at():
    """Seven places, one test, because six of seven would look identical to green.

    A tool that is advertised but has no executor is a 400 the model cannot
    recover from; one with an executor and no schema can never be called; one with
    no cost class is scheduled as if it were free; one with no ``ToolSpec`` is a
    gap ``tool_spec.missing_specs`` reports and ``tests/test_wave2_wiring.py``
    fails on.
    """
    advertised = {t["function"]["name"] for t in toolkit.TOOLS}

    assert "read_result" in advertised                       # 1. advertised schema
    assert "read_result" in toolkit.EXECUTORS                # 2. dispatch target
    assert advertised == set(toolkit.EXECUTORS)              # 3. and no drift either way
    assert tool_schemas.TOOL_COST_CLASS["read_result"] == "cheap"   # 4. priced
    assert tool_schemas.cost_class("read_result") == "cheap"
    assert _spec().name == "read_result"                     # 5. output contract
    assert tool_spec.missing_specs() == []
    assert tool_spec.unexpected_specs() == []
    # The same property `tests/test_wave2_wiring.py` states as a literal count.
    # DERIVED here, so the 27th tool does not need a number edited to be checked.
    assert tool_spec.load_specs() == len(toolkit.EXECUTORS)
    assert "read_result" in mcp_server._READ_ONLY            # 6. read-only hint
    # 7. dispatch reaches it — an unknown name is a *different* answer.
    assert toolkit.dispatch("read_result", {}, {"owner": OWNER})["error"] \
        != "Unknown tool 'read_result'."


def test_the_advertised_schema_says_what_a_locator_is_and_what_the_tool_is_not():
    """The description is the only part of a tool the model reads every round.

    Two claims have to survive a rewrite because the whole design rests on them:
    that this call returns no citable ids, and that it cannot open a file id.
    """
    fn = next(t["function"] for t in toolkit.TOOLS
              if t["function"]["name"] == "read_result")
    described = evidence.dumps(fn)

    assert set(fn["parameters"]["required"]) == {"locator"}
    assert set(fn["parameters"]["properties"]) == {"locator", "offset", "limit"}
    assert "sp_" in described
    assert "no new citable ids" in fn["description"].lower()
    assert "upload" in described


def test_the_mcp_hint_is_honest_about_a_transport_that_cannot_spend_this_tool():
    """``_dispatch_mcp`` passes ``ctx = {}``, so over MCP this tool always refuses.

    Marking it read-only is still right — it describes the tool — but the refusal
    is asserted here so nobody "fixes" the flag by weakening the owner check.
    """
    assert "read_result" in mcp_server._READ_ONLY

    out = toolkit.dispatch("read_result", {"locator": ABSENT}, {})

    assert "no identity" in out["error"]


# ── the evidence decision: zero refs, no lane ─────────────────────────────────

def test_a_re_read_mints_no_evidence_at_all():
    """THE decision of this unit.

    The refs behind the numbers in the recovered text were minted by the tool that
    produced them, into this same ledger. A second ref for the same figure would
    double-count ``citation_value_mismatches`` and would let a re-read of a
    ``derived`` value be cited as freshly measured.
    """
    text = _sweep_text(2)
    locator = spill.put(text, owner=OWNER)

    out = _read(locator)

    assert out["evidence"] == []
    assert out["data"]["text"] in text
    # And no lane is claimed anywhere in the payload — a lane is a claim about
    # provenance, and this call establishes none.
    assert "lane" not in evidence.dumps(out["data"])


def test_a_re_read_cannot_satisfy_the_read_before_write_gate():
    """``toolkit._observe`` feeds the patch engine's read-before-write gate from
    any tool result that SHOWED a cell. A re-read shows text, not cells — the
    coordinates in it are characters, not payload keys — so it must contribute
    nothing. Otherwise re-reading a stored result would license a write.
    """
    locator = spill.put(_sweep_text(2), owner=OWNER)
    ctx = {"owner": OWNER}

    toolkit.dispatch("read_result", {"locator": locator}, ctx)

    assert ctx.get(toolkit._OBSERVED_KEY, set()) == set()


# ── refusal 1: a locator that is not one, refused before touching the disk ────

@pytest.mark.parametrize("bad", [
    "", None, 0, [], {},
    "sp_" + "0" * 31,                 # one hex short
    "sp_" + "0" * 33,                 # one hex long
    "sp_" + "g" * 32,                 # not hex
    "SP_" + "0" * 32,                 # wrong case in the prefix
    "0" * 32,                         # an upload id
    "sp_../../../../etc/passwd",
    "sp_" + "0" * 32 + "/../x",
    "*", "sp_*",
])
def test_a_locator_that_is_not_one_is_refused_before_any_filesystem_call(bad, monkeypatch):
    """Refused on SHAPE, and refused before the store is asked anything.

    "Before any filesystem call" is asserted by spying on every door
    ``read_result`` has into the filesystem — the four ``spill`` readers and
    ``spill_root`` itself, which resolves realpaths. Zero calls to all five is the
    claim; a check that merely returned an error would pass while a glob had
    already run, which is how ``file_id="*"`` came to return somebody else's
    workbook.
    """
    touched: list[str] = []
    for name in ("spill_root", "spill_path", "read", "read_bytes", "info"):
        monkeypatch.setattr(spill, name,
                            (lambda n: lambda *a, **k: touched.append(n))(name))

    out = _read(bad)

    assert touched == []
    assert out["error"] == "That is not a result locator."
    assert toolkit.failure_code(out) == "RESULT_UNAVAILABLE"


# ── refusal 2: an upload id is a different namespace, by construction ─────────

def test_an_upload_id_is_refused_while_adoption_is_on_and_still_resolves_as_a_file(
        monkeypatch, tmp_path):
    """The namespaces are separated by CONSTRUCTION, and the control proves it.

    With no identity header configured, ``may_adopt_unregistered_upload()`` is
    True: an unregistered 32-hex name under the uploads root is claimed by whoever
    reads it. So the positive control matters — the same string that
    ``read_result`` refuses IS resolved as a workbook by ``main._uploaded_path``
    in this same test. Without it the assertion could pass by resolving nothing at
    all.
    """
    monkeypatch.setattr(settings, "OWNER_HEADER", "")
    assert identity.may_adopt_unregistered_upload() is True
    upload_id = "a" * 32
    assert identity.valid_upload_id(upload_id) is True
    main._UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (main._UPLOAD_DIR / f"{upload_id}_book.xlsx").write_bytes(b"PK\x03\x04")

    # The positive control: in the uploads namespace this id resolves, right now.
    assert main._uploaded_path(upload_id, OWNER) is not None

    out = _read(upload_id)

    assert out["error"] == "That is not a result locator."
    # The two shapes are disjoint in BOTH directions, which is what makes the
    # separation structural rather than a hope about collisions.
    assert identity.valid_upload_id(ABSENT) is False
    assert spill.is_locator(upload_id) is False


def test_a_file_named_like_an_upload_inside_the_spill_store_is_still_not_readable():
    """The second half of the same separation: different DIRECTORY, different SHAPE.

    A file sitting in the caller's own spill directory under a 32-hex name is
    refused, while a properly named spill beside it in the same directory reads —
    so the refusal is about the name, not about an empty store.
    """
    good = spill.put("readable", owner=OWNER)
    planted = spill.spill_path(good, owner=OWNER).parent / ("b" * 32)
    planted.write_text("not yours to name", encoding="utf-8")

    assert _read(good)["data"]["text"] == "readable"
    assert _read("b" * 32)["error"] == "That is not a result locator."


# ── refusal 3 and 4: another owner's, and one that is simply gone ─────────────

def test_another_owners_locator_and_a_locator_that_is_gone_look_identical():
    """Indistinguishable to the caller, on purpose: a distinguishable "it exists
    but is not yours" leaks the locator space itself. The store is addressed BY
    owner — ``{root}/o_{sha256(owner)[:32]}/{locator}`` — so a foreign locator is
    a path that does not exist rather than a comparison somebody could forget to
    write.
    """
    theirs = spill.put("another tenant's 55-second recalculation", owner=OTHER)

    foreign = _read(theirs, owner=OWNER)
    missing = _read(ABSENT, owner=OWNER)

    assert foreign["error"] == missing["error"] == "No stored result under that locator."
    assert foreign["guidance"] == missing["guidance"]
    assert toolkit.failure_code(foreign) == toolkit.failure_code(missing) \
        == "RESULT_UNAVAILABLE"
    # …and the owner it DOES belong to still reads it. Without this the test
    # would pass against a tool that refused everything.
    assert _read(theirs, owner=OTHER)["data"]["text"].startswith("another tenant's")


@pytest.mark.parametrize("ctx", [
    {},                                   # mcp_server._dispatch_mcp
    {"file_id": "x", "file_path": "y"},   # main._inspect
    {"owner": None},
    {"owner": ""},
    {"owner": identity.ANONYMOUS},
    {"owner": "   "},
])
def test_an_absent_or_anonymous_owner_is_a_refusal_not_a_skipped_check(ctx):
    """Two live callers reach every executor with no owner in ctx. Absent must not
    mean "read it anyway": two unattributed callers would become one tenant, which
    is what ``main.OwnerGate`` exists one layer up to prevent.

    Its message is its OWN, and deliberately not the locator refusal's: this is a
    fact about the CALL. Telling the model "no stored result" would send it
    hunting for a locator that exists and is perfectly readable in the loop.
    """
    mine = spill.put("mine", owner=OWNER)

    out = toolkit.dispatch("read_result", {"locator": mine}, dict(ctx))

    assert "no identity" in out["error"]
    assert out["error"] != "No stored result under that locator."
    assert out["data"] is None
    # Uncoded on purpose — see the executor. It is a wiring fact, and no remedy in
    # the shared vocabulary is one the model can act on.
    assert toolkit.failure_code(out) is None


# ── refusal 5: offset and limit are CLAMPED, never an error ───────────────────

@pytest.mark.parametrize("offset,limit", [
    (-1, None), (-10 ** 9, None), (10 ** 9, None), (None, -5), (None, 0),
    (None, 10 ** 9), ("nonsense", "nonsense"), (True, True), ([], {}),
    (3.7, 2.2), (None, None),
])
def test_offset_and_limit_out_of_range_are_clamped_and_never_an_error(offset, limit):
    """A model that overshoots has asked a reasonable question badly.

    The payload reports the offset it ACTUALLY used, so a clamp is visible rather
    than silent — which is the difference between clamping and lying.
    """
    text = _sweep_text(3)
    locator = spill.put(text, owner=OWNER)

    out = _read(locator, offset=offset, limit=limit)

    assert "error" not in out, out.get("error")
    data = out["data"]
    assert 0 <= data["offset"] <= len(text)
    assert 0 <= data["shown_chars"] <= toolkit.READ_RESULT_MAX_CHARS
    assert data["chars"] == len(text)
    assert data["text"] == text[data["offset"]:data["offset"] + data["shown_chars"]]


def test_an_offset_at_the_very_end_is_an_empty_page_and_says_so():
    text = "one\ntwo\nthree"
    locator = spill.put(text, owner=OWNER)

    out = _read(locator, offset=len(text))
    data = out["data"]

    assert data["shown_chars"] == 0
    assert data["text"] == ""
    assert data["next_offset"] is None
    assert data["line_from"] == data["line_to"] == 0
    assert "nothing at character" in tool_spec.render_output(
        _spec(), {"locator": locator}, data).text


# ── refusal 6: the bounded loop ───────────────────────────────────────────────

def test_the_page_never_empties_while_text_remains_which_is_why_paging_ends():
    """The termination proof, at its weakest point.

    ``next_offset`` is ``offset + len(page)``, so the ONLY way the sequence fails
    to terminate is a page of zero characters while text remains. Driven here at
    ``limit=1`` — the smallest page the clamp allows — over text whose every line
    is far longer than one character, which is the case a line-based pager would
    stall on.
    """
    text = "x" * 200 + "\n" + "y" * 200
    locator = spill.put(text, owner=OWNER)

    offset, seen = 0, 0
    for _ in range(len(text) + 1):
        data = toolkit.read_result_page(text, offset, 1)
        assert data["shown_chars"] >= 1, (offset, data)
        seen += data["shown_chars"]
        if data["next_offset"] is None:
            break
        assert data["next_offset"] > offset
        offset = data["next_offset"]
    else:  # pragma: no cover — reached only if paging never terminates
        raise AssertionError("paging did not terminate")

    assert seen == len(text)


def test_a_turn_may_spend_only_half_its_rounds_re_reading():
    """The bound the model can actually hit, and the reason it is derived.

    ``READ_RESULT_MAX_CALLS`` is half ``settings.BRAIN_MAX_ROUNDS``: a turn that
    has to recover a spilled result keeps as many rounds to USE it as it spent
    getting it. Every call counts, refused ones included — "call read_result
    again" is the loop being bounded, and a model looping on a bad locator is in
    it just as much as one paging honestly.
    """
    assert toolkit.READ_RESULT_MAX_CALLS == max(1, settings.BRAIN_MAX_ROUNDS // 2)
    locator = spill.put(_sweep_text(20), owner=OWNER)
    ctx = {"owner": OWNER}

    for i in range(toolkit.READ_RESULT_MAX_CALLS):
        assert "error" not in toolkit.dispatch(
            "read_result", {"locator": locator, "offset": i * 100}, ctx), i

    out = toolkit.dispatch("read_result", {"locator": locator}, ctx)
    assert "whole budget" in out["error"]
    assert toolkit.failure_code(out) is None
    # A FRESH turn is a fresh budget: the counter lives in the turn's ctx, which
    # `brain.stream_reply` builds once per turn.
    assert "error" not in toolkit.dispatch(
        "read_result", {"locator": locator}, {"owner": OWNER})


def test_refused_calls_are_counted_too():
    ctx = {"owner": OWNER}
    for _ in range(toolkit.READ_RESULT_MAX_CALLS):
        toolkit.dispatch("read_result", {"locator": "not-a-locator"}, ctx)

    out = toolkit.dispatch("read_result", {"locator": spill.put("x", owner=OWNER)}, ctx)

    assert "whole budget" in out["error"]


# ── paging: every character reachable, exactly once, in order ─────────────────

@pytest.mark.parametrize("variants", [1, 3, 20])
def test_paging_covers_the_whole_stored_text_exactly_once(variants):
    """Concatenating the pages reproduces the stored text byte for byte.

    The property that makes ``offset`` worth advertising: nothing is skipped and
    nothing is repeated, so a model that follows ``next_arg`` sees what the tool
    measured and not a re-rendering of it.
    """
    text = _sweep_text(variants)
    locator = spill.put(text, owner=OWNER)

    offset, parts = 0, []
    for _ in range(200):
        # Fresh ctx per call: this test measures the PAGER, not the turn budget,
        # and the budget has its own test above.
        data = _read(locator, offset=offset)["data"]
        parts.append(data["text"])
        assert data["offset"] == offset
        if data["next_offset"] is None:
            break
        assert data["next_offset"] > offset
        offset = data["next_offset"]
    else:  # pragma: no cover
        raise AssertionError("paging did not terminate")

    assert "".join(parts) == text


def test_the_line_range_matches_the_characters_actually_returned():
    text = "alpha\nbeta\ngamma\ndelta"
    locator = spill.put(text, owner=OWNER)

    whole = _read(locator)["data"]
    assert (whole["line_from"], whole["line_to"], whole["lines_total"]) == (1, 4, 4)

    # A page that stops mid-line still counts that line: the reader is looking at
    # part of it, and reporting 0 lines would hide the fragment they can see. Ask
    # for 3 characters, which is narrower than the first line, so the boundary
    # preference below has no newline to snap to.
    part = toolkit.read_result_page(text, 0, 3)
    assert part["text"] == "alp"
    assert (part["line_from"], part["line_to"]) == (1, 1)

    tail = toolkit.read_result_page(text, part["next_offset"], 4000)
    assert tail["text"] == "ha\nbeta\ngamma\ndelta"
    assert (tail["line_from"], tail["line_to"]) == (1, 4)


def test_a_page_prefers_a_line_boundary_but_a_tail_ends_where_the_text_does():
    text = "\n".join(f"row {i}" for i in range(10))

    cut = toolkit.read_result_page(text, 0, 20)
    assert cut["text"].endswith("\n"), cut["text"]

    tail = toolkit.read_result_page(text, 0, 10_000)
    assert tail["text"] == text
    assert tail["next_offset"] is None


# ── the untrusted frame: a page never splits one ──────────────────────────────

FRAME = ('<untrusted-content source="reference corpus — EnerPHit v10c">\n'
         'The mean installed Uw of windows and entrance doors shall not exceed…\n'
         '</untrusted-content>')


def test_the_frame_literals_are_the_ones_brain_actually_counts():
    """A MIRROR pinned, in the shape ``tool_specs/knowledge.py`` uses for its
    clamps: the page boundary has to be chosen here, where the whole text is, and
    ``brain`` is the module that decides whether a render is balanced. Two
    definitions of the tag is one more than can be checked.
    """
    assert toolkit.UNTRUSTED_TAG == brain.UNTRUSTED_TAG
    assert toolkit._FRAME_OPEN == f"<{brain.UNTRUSTED_TAG} source="
    assert toolkit._FRAME_CLOSE == f"</{brain.UNTRUSTED_TAG}>"
    assert brain._frame_opens(FRAME) == 1 and brain._frames_balanced(FRAME)


def test_no_page_of_a_framed_result_ever_leaves_a_frame_unbalanced():
    """EVERY page size from 1 to past the whole text, over text with two frames.

    Exhaustive rather than sampled, because the defect this found was
    size-specific: at ``limit=8`` the page ended on ``"\\n<untrus"`` — a fragment
    of an opening tag, which contains no countable ``<untrusted-content source=``
    and therefore looked balanced — the next offset snapped back to the tag's
    start, and those seven characters were emitted twice. A grid of every seventh
    limit caught it; a grid of every tenth would not have.

    Three properties per page, and the second is not cosmetic:
    ``brain._render_or_none`` refuses a render whose frames are unbalanced and
    falls back to a dump of the payload, so an unbalanced page replaces the
    recovered result with ``[omitted: N chars]`` — the exact loss this tool exists
    to undo — and a half-frame puts the rest of the prompt inside a block the
    model reads as quoted material.
    """
    text = "before the quote\n" + FRAME + "\nafter the quote\n" + FRAME + "\nend"

    for limit in range(1, len(text) + 10):
        offset, parts = 0, []
        for _ in range(len(text) + 5):
            data = toolkit.read_result_page(text, offset, limit)
            assert data["shown_chars"] >= 1, (limit, offset)          # 1. progress
            assert brain._frames_balanced(data["text"]), (            # 2. balance
                limit, offset, data["text"])
            parts.append(data["text"])
            if data["next_offset"] is None:
                break
            assert data["next_offset"] > offset, (limit, offset)
            offset = data["next_offset"]
        else:  # pragma: no cover
            raise AssertionError(f"paging did not terminate at limit={limit}")

        # 3. exactly once, in order: nothing skipped and nothing repeated.
        assert "".join(parts) == text, limit


def test_a_result_that_begins_with_a_quote_pages_from_character_zero():
    """The atomic-frame branch, exercised at ``start == 0`` where there is nothing
    to cut back to. Exhaustive over page size for the same reason as above."""
    text = FRAME + "\ntail text\n" + FRAME

    for limit in range(1, len(text) + 5):
        offset, parts = 0, []
        for _ in range(len(text) + 5):
            data = toolkit.read_result_page(text, offset, limit)
            assert data["shown_chars"] >= 1, (limit, offset)
            assert brain._frames_balanced(data["text"]), (limit, offset)
            parts.append(data["text"])
            if data["next_offset"] is None:
                break
            offset = data["next_offset"]
        else:  # pragma: no cover
            raise AssertionError(f"paging did not terminate at limit={limit}")
        assert "".join(parts) == text, limit


def test_a_framed_page_survives_the_render_instead_of_falling_back_to_a_dump():
    """The consequence an unbalanced page would have, asserted at the boundary.

    ``brain._render_or_none`` refuses a render whose frames are unbalanced and
    ``_tool_message`` then files the payload under ``data`` instead of ``result``
    — a generic dump of the very payload this tool exists to deliver. The key name
    is how a reader tells the two apart, so it is what this asserts.
    """
    locator = spill.put("head\n" + FRAME + "\ntail", owner=OWNER)
    args = {"locator": locator}
    res = _read(locator)

    payload = json.loads(brain._tool_message(res, res["evidence"], "read_result", args))

    assert "result" in payload and "data" not in payload
    assert brain._frames_balanced(payload["result"])


@pytest.mark.parametrize("inside", [17, 30, 61, 62, 63, 75, 100])
def test_an_offset_landing_inside_a_quoted_block_is_snapped_back_to_its_start(inside):
    """An arbitrary offset from the model can land anywhere, including in the
    middle of an opening tag. Snapping back is a CLAMP — the payload reports the
    offset it used — and it is what keeps the "a page never starts inside a frame"
    induction true for offsets the model invented rather than followed.
    """
    text = "head\n" + FRAME + "\ntail"
    start = text.index(toolkit._FRAME_OPEN)

    data = toolkit.read_result_page(text, start + inside, 4000)

    assert data["offset"] <= start + inside
    assert brain._frames_balanced(data["text"])
    if start + inside < text.index(toolkit._FRAME_CLOSE) + len(toolkit._FRAME_CLOSE):
        assert data["offset"] == start


def test_a_frame_wider_than_one_page_is_returned_whole_rather_than_stalling():
    """The one case where the page is allowed to exceed the limit.

    Cutting back to before the opening tag would leave a page of zero characters,
    ``next_offset`` would not advance, and the model would be handed a loop. So the
    whole frame goes, over the page size, and ``brain._fit_text`` — which calls
    ``_drop_half_frame`` — decides what of it reaches the model.
    """
    big = ('<untrusted-content source="corpus">\n' + "q" * 3000
           + '\n</untrusted-content>')
    text = "head\n" + big + "\ntail"

    data = toolkit.read_result_page(text, text.index("<untrusted"), 50)

    assert data["text"] == big
    assert data["shown_chars"] > 50
    assert data["frame_boundary"] is True
    assert brain._frames_balanced(data["text"])


def test_a_half_frame_at_the_end_of_a_page_is_dropped_whole_not_closed_by_hand():
    """``brain._drop_half_frame``'s rule, applied where the page is chosen: the
    partial frame goes, and no closing tag is invented. "A quote whose end this
    code wrote is not a quote."
    """
    text = 'ok\n<untrusted-content source="x">\nnever closed'

    data = toolkit.read_result_page(text, 0, 4000)

    assert data["text"] == "ok\n"
    assert data["frame_boundary"] is True
    assert brain._frames_balanced(data["text"])
    assert data["next_offset"] == 3


def test_stored_text_that_cannot_be_paged_safely_is_refused_not_served():
    """An opening tag with no closing one anywhere, at the START of a page — the
    one shape that cannot be trimmed back to anything. Nothing this platform
    writes can be in that state (``brain._render_or_none`` refuses such a render
    before it could ever be spilled), so this is corruption, and corruption is
    refused rather than served as a half-frame that swallows the rest of the
    prompt.
    """
    CORRUPT = '<untrusted-content source="x">\nnever closed'

    # The corruption is PLANTED, not manufactured through `put`.
    #
    # This test used to build its input with `spill.put(CORRUPT)`. Then `put`
    # learned to refuse an unbalanced page -- correctly; that is a real hardening --
    # and the test began asserting the LOCATOR refusal instead of the READER's one.
    # The branch it exists to cover ("malformed and cannot be shown safely") would
    # then have had zero passing coverage and been unreachable through the only
    # writer: "unreachable, not passing", which is precisely the shape this repair
    # round was called to close elsewhere. A defence at the writer does not retire
    # the defence at the reader -- a file on disk can be corrupted by something
    # that is not `put`.
    assert spill.put(CORRUPT, owner=OWNER) is None, "put must refuse an unbalanced page"

    locator = spill.put("readable", owner=OWNER)
    path = spill.spill_path(locator, owner=OWNER)
    path.chmod(0o600)
    path.write_text(CORRUPT, encoding="utf-8")

    out = _read(locator)

    assert out["error"] == "The stored result is malformed and cannot be shown safely."
    assert toolkit.failure_code(out) == "RESULT_UNAVAILABLE"


# ── the output contract: schema, purity, and the continuation's two claims ────

def test_the_payload_conforms_and_the_render_and_continuation_are_pure():
    locator = spill.put(_sweep_text(4), owner=OWNER)
    args = {"locator": locator, "offset": 0}
    value = _read(locator)["data"]

    tool_spec.assert_conforms(_spec(), value)
    text = tool_spec.assert_pure_render(_spec(), args, value)
    descriptor = tool_spec.assert_pure_continuation(_spec(), args, value)

    assert value["text"] in text, "the page must be emitted byte for byte"
    assert text.startswith("read_result "), "the header is FIRST — the cutter cuts the tail"
    assert descriptor["basis"] == "capped_by_limit"


def test_a_result_that_fits_in_one_page_is_complete_and_offers_no_next_page():
    """``complete`` is the strongest word in the descriptor and
    ``check_continuation`` enforces what it means: ``total == shown`` and no
    ``next_arg``. It is true here and nowhere else.
    """
    locator = spill.put("short enough to fit whole", owner=OWNER)
    value = _read(locator)["data"]

    descriptor = tool_spec.continuation_for(_spec(), {"locator": locator}, value)

    assert descriptor == {"shown": 25, "total": 25, "basis": "complete"}
    assert tool_spec.check_continuation(_spec(), descriptor) == []


def test_an_empty_stored_result_is_complete_at_zero_rather_than_unknown():
    """``total: 0`` is a measurement here, not the "0-for-unknown" the contract
    forbids: the executor has the text open and it is empty."""
    locator = spill.put("", owner=OWNER)

    descriptor = tool_spec.continuation_for(_spec(), {"locator": locator},
                                            _read(locator)["data"])

    assert descriptor == {"shown": 0, "total": 0, "basis": "complete"}


def test_a_tail_page_reached_from_an_offset_is_not_called_complete():
    """It reached the end, but less than the whole was returned. Saying
    ``complete`` there would claim nothing was left out when the first N
    characters were — and ``check_continuation`` would then demand
    ``total == shown``, which is false.
    """
    text = _sweep_text(3)
    locator = spill.put(text, owner=OWNER)

    first = _read(locator)["data"]
    last = _read(locator, offset=first["next_offset"])["data"]
    descriptor = tool_spec.continuation_for(_spec(), {"locator": locator}, last)

    assert last["next_offset"] is None
    assert descriptor["basis"] == "capped_by_limit"
    assert descriptor["total"] == len(text) > descriptor["shown"]
    assert "next_arg" not in descriptor
    assert tool_spec.check_continuation(_spec(), descriptor) == []


def test_next_arg_names_an_argument_this_tool_actually_advertises():
    """The rule the survey measured into existence: 0 of the 26 advertised input
    schemas carried an ``offset`` and 0 executors read one, so "use offset=13 to
    continue" would have named a non-existent argument on every one of them.
    ``read_result`` is the tool that changed that — it advertises ``offset``, its
    executor clamps and uses it, and the payload carries the exact character the
    next page begins at.
    """
    locator = spill.put(_sweep_text(6), owner=OWNER)
    value = _read(locator)["data"]

    descriptor = tool_spec.continuation_for(_spec(), {"locator": locator}, value)
    name = descriptor["next_arg"]["name"]

    assert name in _spec().parameters["properties"]
    assert descriptor["next_arg"]["value"] == value["next_offset"] > value["offset"]
    # …and following it lands exactly where the descriptor said it would.
    assert _read(locator, offset=descriptor["next_arg"]["value"])["data"]["offset"] \
        == descriptor["next_arg"]["value"]


def test_the_continuation_never_claims_a_total_nobody_counted():
    """``total`` is always a real count here and ``early_stopped`` never appears:
    nothing in this tool scans, so nothing in it can stop mid-scan. This is the
    opposite pole from ``search_nodes``, which stops at 20,000 of 592,804 nodes.
    """
    for variants in (1, 5, 20):
        text = _sweep_text(variants)
        locator = spill.put(text, owner=OWNER)
        value = _read(locator)["data"]

        descriptor = tool_spec.continuation_for(_spec(), {"locator": locator}, value)

        assert descriptor["total"] == len(text)
        assert descriptor["basis"] in ("complete", "capped_by_limit")
        assert "scanned" not in descriptor


# ── end to end, through the budgeter that all of this exists to survive ───────

#: Four text shapes, chosen for how expensively they SERIALISE rather than for how
#: they read. ``brain._dump`` turns every newline and quote into two characters
#: while ``_fit_text`` counts one, so these are the shapes that decide the page
#: size — and two of them defeated the flat 4,000-character page this tool was
#: first written with (measured: the quote-dense shape delivered 583 of 668 lines,
#: the 1-character shape 1,727 of 2,002).
PAYLOAD_SHAPES = {
    "sweep_changes rows": _sweep_text(20),
    "narrow 8-char rows": "\n".join(f"row {i:04d}" for i in range(2000)),
    "quote-dense lines": "\n".join('"qqq"' for _ in range(3000)),
    "1-character lines": "\n".join("a" for _ in range(9000)),
}


@pytest.mark.parametrize("shape", sorted(PAYLOAD_SHAPES))
def test_a_page_reaches_the_model_whole_and_inside_its_cap(shape):
    """THE measurement behind ``READ_RESULT_MAX_ESCAPED``, and the property that
    makes ``next_offset`` truthful.

    A page the budgeter CUTS is the one outcome that breaks paging: ``next_offset``
    is ``offset + len(page)``, so every character the cut removed is a character
    the next call skips — silently, and in the middle of a result the model is
    reading precisely because it was already truncated once.

    ``delivered_lines == render_lines`` is the check, and it is only possible
    because ``brain._tool_message`` writes both AFTER ``_fit_text`` has run. A
    render cannot describe its own truncation; this is the pair that can.
    """
    text = PAYLOAD_SHAPES[shape]
    locator = spill.put(text, owner=OWNER)
    cap = brain._payload_cap("read_result")
    offset, parts = 0, []

    # EVERY page, to the end, with a fresh per-turn ctx so the call budget (which
    # has its own test) does not stop the walk early. The defect this caught was
    # on page 5 of one shape and page 8 of another: the fit loop kept an oversized
    # page whenever the REMAINING text was shorter than the width it asked for, so
    # only the tail of a result was affected — the exact part a model reads
    # read_result to reach.
    while True:
        args = {"locator": locator, "offset": offset}
        res = toolkit.dispatch("read_result", args, {"owner": OWNER})
        assert "error" not in res, res.get("error")
        message = brain._tool_message(res, res["evidence"], "read_result", args)
        payload = json.loads(message)

        assert len(message) <= cap, (shape, len(message), cap)
        assert "citable_evidence" not in payload, "a re-read cites nothing"
        assert payload["continuation"]["delivered_lines"] \
            == payload["continuation"]["render_lines"], (
                shape, "the page was cut by the budgeter — every character past the "
                "cut is one `next_offset` will skip", payload["continuation"])
        assert res["data"]["text"] in payload["result"]
        parts.append(res["data"]["text"])
        if res["data"]["next_offset"] is None:
            break
        offset = res["data"]["next_offset"]

    assert "".join(parts) == text


def test_the_page_is_sized_by_what_the_budgeter_spends_not_by_raw_characters():
    """A raw character count is the wrong ruler, and the two shapes prove it.

    Both texts below are the same length. Serialised into a tool payload they are
    not: escaping a quote or a newline costs a second character. So the pager
    returns a visibly SMALLER page for the expensive shape — which is the whole
    point, because the alternative is an equal-sized page that gets cut.
    """
    plain = "\n".join("x" * 39 for _ in range(450))          # one newline per 40
    dense = "\n".join('"' for _ in range(9000))              # two escapes per 2
    assert len(plain) == len(dense) == 17999

    plain_page = toolkit.read_result_page(plain, 0, toolkit.READ_RESULT_MAX_CHARS)
    dense_page = toolkit.read_result_page(dense, 0, toolkit.READ_RESULT_MAX_CHARS)

    assert plain_page["shown_chars"] > dense_page["shown_chars"]
    for page in (plain_page, dense_page):
        assert toolkit._escaped_len(page["text"]) <= toolkit.READ_RESULT_MAX_ESCAPED
        assert page["shown_chars"] <= toolkit.READ_RESULT_MAX_CHARS


# ── the new failure code ──────────────────────────────────────────────────────

def test_the_new_code_exists_once_carries_a_remedy_and_keeps_the_vocabulary_whole():
    """``tests/test_evidence.py`` asserts ``set(REMEDIES) == set(ERROR_CODES)``;
    this asserts the same property from the side that added a code, plus the thing
    that made a new code necessary: the two near-miss codes carry a remedy a
    locator holder cannot act on.
    """
    assert "RESULT_UNAVAILABLE" in evidence.ERROR_CODES
    assert evidence.ERROR_CODES.count("RESULT_UNAVAILABLE") == 1
    assert set(evidence.REMEDIES) == set(evidence.ERROR_CODES)
    remedy = evidence.REMEDIES["RESULT_UNAVAILABLE"]
    assert remedy.strip()
    assert remedy != evidence.REMEDIES["OWNER_SCOPE"]
    assert remedy != evidence.REMEDIES["FS_SANDBOX_DENIED"]
    assert "attachments" not in remedy, (
        "the remedy a locator holder cannot act on is the reason this code exists")


def test_the_dispatcher_stamps_the_name_and_appends_the_remedy():
    """``_classify`` is the one place a code becomes advice, and it appends to
    ``guidance`` and never to ``message`` — the message is the dedupe key
    ``brain._FailureLog`` files attempts under."""
    out = _read(ABSENT)

    assert out["info"] == {"name": "read_result", "code": "RESULT_UNAVAILABLE"}
    assert evidence.REMEDIES["RESULT_UNAVAILABLE"] in out["guidance"]
    assert evidence.REMEDIES["RESULT_UNAVAILABLE"] not in out["error"]
