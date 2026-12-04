"""Which phases of the cognitive-evolution programme have shipped, derived not typed.

WHY THIS IS A MODULE AND NOT A TUPLE

`tests/test_concepts.py` used to carry `CLOSED_PHASES = ("F0", … "F4")` by hand, with
the recorded intention to extend it as each phase landed. It was never extended: it sat
at F4 while F5 through F14 shipped, so the guard that depended on it could not fire for
ten phases, and behind that guard nine operators went on naming closed phases as the
ones that owed them a tool.

So the list is read from `docs/HANDOFF.md`, which is written by every phase as it lands
— one of the three continuity obligations — and is therefore the one place nobody
forgets. A second copy of the answer is what rotted; this module exists so there is
exactly one.
"""
from __future__ import annotations

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
HANDOFF = REPO / "docs" / "HANDOFF.md"


def closed_phases() -> tuple[str, ...]:
    """Every phase with a `## F<N> — ...` or `## J<N> — ...` section, in order.

    A section is the act that closes a phase, so its presence is the fact. Sections
    that are not phases — the between-phases findings — do not match, deliberately.

    **`J<N>` was added when J0 landed**, and prospectively rather than because anything
    named one: the guard's whole purpose is to catch a registry entry pointing at a
    phase that has shipped, and a pattern that only knew about `F` phases would have
    stopped catching them the moment the programme moved to the decision fabric. That
    is the same hole as the tuple freezing at F4, one letter narrower.
    """
    handoff = HANDOFF.read_text(encoding="utf-8")
    return tuple(dict.fromkeys(re.findall(r"^## ([FJ]\d+) — ", handoff, re.M)))


def is_closed(phase: str) -> bool:
    return phase in closed_phases()
