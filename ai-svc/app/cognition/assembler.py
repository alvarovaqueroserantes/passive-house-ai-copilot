"""The context assembler: separate budgets, and a refusal to concatenate.

`DOC 09 §9` gives the composition and one rule:

    Query
    ├── Working state
    ├── Brain C temporal facts
    ├── Brain D relevant skills
    └── Conversation/project memories

    Context assembler impone presupuestos separados.
    **No concatenar todo lo encontrado.**

WHERE THE NUMBERS COME FROM, AND WHY NOT FROM THE CONTEXT WINDOW

`docs/cognitive-contracts.md §15` recorded *context assembly budgets — no numbers exist
anywhere* as an open design item, and it was right: `DOC 09 §9` and `DOC 04 §10` both
demand budgets and neither states one.

The obvious derivation is a fraction of the context window, and this module was written
that way first. It cannot be. `token_meter.resolve_context_window` returns **None when
nobody declared the window**, and says why in as many words: this tree's model ids have
no window recorded anywhere, *"writing a plausible 128000 here would be precisely the
unmeasured-number-as-fact failure CLAUDE.md documents"*, and **a caller that gets None
must show unknown, never substitute a default**. A budget that is four per cent of an
invented 128k is an invented 5,100.

So the anchor is the one memory cost this system has actually measured: the answer path
pins five memory blocks of `memory.BLOCK_CAP` = 800 characters, which is 4,000
characters, which at `token_meter.CHARS_PER_TOKEN` = 4 is **1,000 tokens** spent on
memory in every prompt today. `memories` keeps exactly that, and the three sources that
are not on the answer path yet are stated relative to it with a reason each.

The window is used only as a **cap, and only when it is declared** — so a small model
cannot be handed a budget built for a large one, and an undeclared window changes
nothing rather than producing a guess.

Every number is a setting, because the right one is a measurement machine B can take on
real turns and this machine cannot.

WHAT IS NOT WIRED

`brain.py` still pins the memory blocks itself, exactly as it did. Folding that into
this assembler changes the prompt on the answer path, and the only gate that can tell a
better context from a worse one is the live agent evaluation — real money, a licensed
workbook, and machine B. So this has a caller on the new retrieval path and the answer
path is untouched, which is the same rule F3's solver runs under.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .. import token_meter


#: The measured anchor: `memory.BLOCK_CAP` (800) × the five labels of
#: `memory.BLOCK_LABELS`, in tokens at `token_meter.CHARS_PER_TOKEN`. Computed rather
#: than written down, so changing the block cap moves this with it.
def _measured_memory_tokens() -> int:
    from .. import memory as _memory
    chars = _memory.BLOCK_CAP * len(_memory.BLOCK_LABELS)
    return max(1, chars // token_meter.CHARS_PER_TOKEN)


#: Tokens per source, each relative to the measured anchor above:
#:
#:   * `memories` — exactly what the answer path already spends. Not a proposal.
#:   * `temporal` — the same again. Brain C is the source with the most to say about a
#:     project and the only one that can answer *what did we believe then*.
#:   * `working` — half. The current task's own state is short by construction: a
#:     `CognitiveTask` is an objective, a state and its obligations.
#:   * `experience` — a fifth, and smallest on purpose. `DOC 04 §10` caps Brain D at
#:     one to three compact tips with a budget separate from the Ledger's:
#:     *no volcar 50 tips al prompt*.
MULTIPLIERS: dict[str, float] = {
    "working": 0.5,
    "temporal": 1.0,
    "experience": 0.2,
    "memories": 1.0,
}

#: The most of a **declared** window all four sources together may take. Used only
#: when the window is known: memory that crowds out the workbook evidence and the
#: corpus passages has displaced what the turn is for.
WINDOW_CAP_SHARE = 0.10

SOURCES: tuple[str, ...] = ("working", "temporal", "experience", "memories")


def budgets(*, window: Optional[int] = None,
            anchor: Optional[int] = None) -> dict[str, int]:
    """Token budget per source, anchored on a measurement rather than on a window.

    `window` is an optional **cap**, not the basis. Passing `None` — which is what
    `token_meter.resolve_context_window` returns on this deployment — gives the
    unscaled budgets rather than a guess.
    """
    base = int(anchor) if anchor else _measured_memory_tokens()
    out = {name: max(1, int(base * MULTIPLIERS[name])) for name in SOURCES}

    declared = window if window is not None else token_meter.resolve_context_window()
    if declared:
        cap = max(len(SOURCES), int(int(declared) * WINDOW_CAP_SHARE))
        total = sum(out.values())
        if total > cap:
            scale = cap / total
            out = {name: max(1, int(value * scale)) for name, value in out.items()}
    return out


@dataclass(frozen=True)
class Assembled:
    """What fitted, what did not, and what it cost — per source.

    `dropped` is the point. A budget that silently truncates is a budget that reports
    success while the thing the answer needed fell off the end, so every source says
    how many items it left behind and the caller can put that in front of a person.
    """

    sections: dict[str, tuple[str, ...]] = field(default_factory=dict)
    spent: dict[str, int] = field(default_factory=dict)
    dropped: dict[str, int] = field(default_factory=dict)
    budget: dict[str, int] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return sum(self.spent.values())

    def text(self) -> str:
        """The assembled context, sources kept apart by heading.

        Separate headings rather than one blob: `DOC 09 §9`'s budgets are per source,
        and a reader — model or person — that cannot tell a project's own note from a
        recalled fact cannot weigh them differently either.
        """
        parts: list[str] = []
        for name in SOURCES:
            items = self.sections.get(name) or ()
            if not items:
                continue
            missing = self.dropped.get(name, 0)
            head = name.upper()
            if missing:
                head += f" (showing {len(items)}, {missing} over budget)"
            parts.append(head + "\n" + "\n".join(f"- {i}" for i in items))
        return "\n\n".join(parts)


def assemble(sources: dict[str, Iterable[Any]], *,
             window: Optional[int] = None,
             anchor: Optional[int] = None) -> Assembled:
    """Fill each source up to its own budget, in the order it was given.

    No global pool. A source that has nothing to say does **not** hand its tokens to a
    source that has plenty: that is the concatenation `DOC 09 §9` forbids wearing a
    budget's clothes, and it is how one chatty source displaces a quiet important one.
    """
    unknown = sorted(set(sources) - set(SOURCES))
    if unknown:
        raise ValueError(
            f"{unknown} are not context sources; the four of `DOC 09 §9` are "
            f"{list(SOURCES)}")

    allowance = budgets(window=window, anchor=anchor)
    sections: dict[str, tuple[str, ...]] = {}
    spent: dict[str, int] = {}
    dropped: dict[str, int] = {}

    for name in SOURCES:
        items = [str(i) for i in (sources.get(name) or ()) if str(i).strip()]
        limit = allowance[name]
        kept: list[str] = []
        used = 0
        for item in items:
            cost = token_meter.estimate_text_tokens(item)
            if used + cost > limit:
                break
            kept.append(item)
            used += cost
        sections[name] = tuple(kept)
        spent[name] = used
        dropped[name] = len(items) - len(kept)

    return Assembled(sections=sections, spent=spent, dropped=dropped,
                     budget=allowance)
