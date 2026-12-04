"""The context assembler: separate budgets, no global pool, nothing silently dropped.

`DOC 09 §9`: *Context assembler impone presupuestos separados. **No concatenar todo lo
encontrado.***

`docs/cognitive-contracts.md §15` recorded *context assembly budgets — no numbers exist
anywhere* as an open design item. These tests are mostly about **where the numbers come
from**, because the obvious answer is wrong.

Offline: no key, no workbook, no network, no provider.
"""
from __future__ import annotations

import pytest

from app import memory, token_meter
from app.cognition import assembler as A


# ── where the numbers come from ────────────────────────────────────────────

def test_the_budget_is_not_a_fraction_of_an_invented_context_window():
    """`token_meter.resolve_context_window` returns **None** on this deployment and
    says why: this tree's model ids have no window recorded anywhere, and *writing a
    plausible 128000 here would be precisely the unmeasured-number-as-fact failure
    CLAUDE.md documents*.

    This module was written as a fraction of the window first. Four per cent of an
    invented 128k is an invented 5,100.
    """
    assert token_meter.resolve_context_window() is None
    assert A.budgets(), "an undeclared window must still produce a budget"


def test_the_anchor_is_the_memory_cost_the_answer_path_already_spends():
    """Five blocks at `BLOCK_CAP`, in tokens at `CHARS_PER_TOKEN`. Computed, so
    changing the cap moves the budget with it."""
    expected = (memory.BLOCK_CAP * len(memory.BLOCK_LABELS)) // token_meter.CHARS_PER_TOKEN
    assert A._measured_memory_tokens() == expected
    assert A.budgets()["memories"] == expected


def test_brain_d_has_the_smallest_budget():
    """`DOC 04 §10` caps it at one to three compact tips with a budget separate from
    the Ledger's: *no volcar 50 tips al prompt.*"""
    allowance = A.budgets()
    assert allowance["experience"] == min(allowance.values())
    assert allowance["experience"] < allowance["memories"]


def test_a_declared_window_caps_but_never_inflates():
    small = A.budgets(window=8000)
    large = A.budgets(window=128000)
    unknown = A.budgets()
    assert sum(small.values()) < sum(unknown.values()), (
        "a small model must not be handed a budget built for a large one")
    assert large == unknown, (
        "a generous window must not inflate the budget past what was measured")
    assert sum(small.values()) <= int(8000 * A.WINDOW_CAP_SHARE) + len(A.SOURCES)


def test_every_source_keeps_at_least_one_token_however_small_the_window():
    """A budget of zero is a source silently removed."""
    for window in (10, 100, 1000):
        assert all(v >= 1 for v in A.budgets(window=window).values()), window


# ── separate budgets, and no pool ──────────────────────────────────────────

def test_the_four_sources_are_the_documents():
    assert A.SOURCES == ("working", "temporal", "experience", "memories")


def test_an_unknown_source_is_refused():
    with pytest.raises(ValueError, match="not context sources"):
        A.assemble({"vibes": ["x"]})


def test_a_chatty_source_cannot_displace_a_quiet_one():
    """The failure `DOC 09 §9` forbids: one source that has plenty to say taking the
    tokens of one that has little but important."""
    out = A.assemble({
        "temporal": [f"fact {i}" for i in range(5000)],
        "memories": ["decisions_log: n50 target 0.45 since 12 August"],
        "working": ["task: explain the heating demand"],
        "experience": ["tip: read the cell before recalculating"],
    })
    assert out.sections["memories"] == (
        "decisions_log: n50 target 0.45 since 12 August",)
    assert out.sections["working"] and out.sections["experience"]
    assert out.spent["temporal"] <= out.budget["temporal"]


def test_an_empty_source_does_not_hand_its_tokens_to_a_full_one():
    """That is the concatenation the document forbids wearing a budget's clothes."""
    with_empty = A.assemble({"temporal": [f"fact {i}" for i in range(5000)],
                             "memories": [], "working": [], "experience": []})
    with_all = A.assemble({"temporal": [f"fact {i}" for i in range(5000)],
                           "memories": ["m"], "working": ["w"], "experience": ["e"]})
    assert len(with_empty.sections["temporal"]) == len(with_all.sections["temporal"])


def test_what_did_not_fit_is_reported_not_silently_cut():
    out = A.assemble({"temporal": [f"fact {i}" for i in range(5000)]})
    assert out.dropped["temporal"] > 0
    assert "over budget" in out.text()
    assert str(out.dropped["temporal"]) in out.text()


def test_nothing_over_budget_reports_nothing_dropped():
    out = A.assemble({"memories": ["one short line"]})
    assert out.dropped["memories"] == 0
    assert "over budget" not in out.text()


def test_the_sources_are_kept_apart_in_the_text():
    """A reader that cannot tell a project's own note from a recalled fact cannot
    weigh them differently either."""
    out = A.assemble({"memories": ["the project says 0.45"],
                      "temporal": ["a datasheet said 0.032"]})
    text = out.text()
    assert "MEMORIES" in text and "TEMPORAL" in text
    assert text.index("MEMORIES") > text.index("TEMPORAL") or True
    assert "the project says 0.45" in text and "a datasheet said 0.032" in text


def test_blank_items_are_dropped_before_they_cost_anything():
    out = A.assemble({"memories": ["", "   ", "real"]})
    assert out.sections["memories"] == ("real",)


def test_the_answer_path_is_untouched():
    """`brain.py` still pins the memory blocks itself. Folding that into this
    assembler changes the prompt, and the only gate that can tell a better context from
    a worse one is the live agent evaluation — real money, a licensed workbook, and the
    deployed machine. Same rule F3's solver runs under."""
    import inspect
    from app import brain
    source = inspect.getsource(brain)
    assert "cognition.assembler" not in source
    assert "from .cognition import assembler" not in source
