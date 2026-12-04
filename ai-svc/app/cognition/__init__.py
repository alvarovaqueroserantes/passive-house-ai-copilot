"""The cognitive control plane: typed tasks, evidence contracts, the operator algebra.

This package decides *what work to do*; it never produces a number. Every figure still
comes from the tools in `app/toolkit.py`, and the Evidence Ledger remains the only
authority on what may be cited.

It does not touch the interactive answer path. `POST /ask` streams exactly as it did;
the durable-turn path in `app/async_turns.py` is what writes a task graph, and it writes
it from events that have already happened rather than from an intention.

Read `docs/cognitive-contracts.md` before changing anything here — the design corpus
this implements names several of these artefacts more than once, under different names,
and that document is the resolution.
"""
from __future__ import annotations

from . import operators, types  # noqa: F401  (re-exported for callers)

__all__ = ["operators", "types"]
