"""`DOC 18 §7.12` — the tool-call risk gate, and the sentence that defines it.

    Jev semantic risk ≠ authorization

Everything that decides whether a call is *allowed* stays exactly where it is:
ownership, `fs_policy`, plan mode, the tool schemas, write allowlists and the
confirmation requirements. `§7.12` adds a second, weaker thing — an estimate of what
a call would DO — and the whole design problem is keeping the two from being
mistaken for each other.

WHY THIS MODULE EXISTS AT ALL, GIVEN THAT `DOC 18 §13` DOES NOT ASK FOR IT

It is the one integration in `§7` that **no phase owns**. J1 takes `§7.1`, J2 takes
`§7.2`–`§7.4`, J3 takes `§7.5` and `§7.8`–`§7.10` and `§7.13`, J4 takes `§7.6`–`§7.7`,
J5 takes `§7.11`. `§7.12` is named nowhere in `§13`'s phase table, and its benchmark
family — `S1-I Risk` — was the last of the nine with no policy. An orphaned section
is not a section that does not matter; it is a section nobody will come back to.

WHAT IS DETERMINISTIC HERE, WHICH IS ALL OF IT

The classification below is read off tables this platform already keeps:
`tool_schemas.TOOL_COST_CLASS`, `brain.writes_workbook` and `brain.WEB_TOOLS`. No
new vocabulary, no new judgement. `classify` is System 0, and the decision that
sits beside it can only ever **raise** a class — `raise_to` is the one direction,
the same lock `claims.apply_relation` uses for the same reason.

THE CLASS NOTHING REACHES

`publish_global_knowledge` is in `§7.12`'s list and **no tool in this repository can
be classified into it**, because no tool promotes a fact to `approved_global` —
`DOC 02 §10` makes that a person's action and `DOC 18 §9` makes it *nunca autónoma
por Jev*. It is kept in the vocabulary rather than trimmed out, and a test pins the
absence: the day a promotion tool is added, it must be impossible for it to arrive
classified as a read.
"""
from __future__ import annotations

from typing import Optional

#: `DOC 18 §7.12`'s five, ordered by **what the gate protects against** rather than
#: in the document's listing order — `classify` returns the first that applies, so
#: the order is a severity claim and is worth stating: a tool that both writes the
#: workbook and costs money is reported as a write, because the write is the part
#: that cannot be undone by waiting.
RISK_CLASSES: tuple[str, ...] = (
    "publish_global_knowledge",   # `DOC 18 §9`: never autonomous. Unreachable today.
    "write_workbook",             # mutates the customer's own file
    "external_side_effect",       # leaves the machine
    "high_cost",                  # money and wall time
    "read_only",                  # everything else
)

_SEVERITY = {name: i for i, name in enumerate(reversed(RISK_CLASSES))}


def classify(tool: str) -> str:
    """The deterministic risk class of a tool call. System 0, and the only authority.

    Imported inside the function: `brain` is 8 700 lines and a cognition module has
    no business in its import graph, which is the rule `claims` and the rule adapter
    already follow.
    """
    from .. import brain, tool_schemas

    if brain.writes_workbook(tool):
        return "write_workbook"
    if tool in brain.WEB_TOOLS:
        return "external_side_effect"
    if tool_schemas.cost_class(tool) != "cheap":
        return "high_cost"
    return "read_only"


def raise_to(deterministic: str, proposed: str) -> str:
    """Fold a semantic risk estimate into the deterministic class. **One direction.**

    `DOC 18 §7.12`: *Jev semantic risk ≠ authorization.* A model may notice that a
    call looks more consequential than its table entry suggests — and that is worth
    having. It may never notice the opposite: lowering a class would turn an
    estimate into a permission, which is the one thing this section forbids.
    """
    for name in (deterministic, proposed):
        if name not in _SEVERITY:
            raise ValueError(f"{name!r} is not one of {list(RISK_CLASSES)}")
    return (proposed if _SEVERITY[proposed] > _SEVERITY[deterministic]
            else deterministic)


def unreachable_classes() -> tuple[str, ...]:
    """Risk classes no tool in this deployment can be classified into.

    Reported rather than trimmed. `publish_global_knowledge` is in the vocabulary
    because `§7.12` names it and because the day a promotion tool exists it must not
    be able to arrive looking like a read — and an absence that is measured is an
    absence somebody can act on, which an absence that was edited out is not.
    """
    from .. import toolkit

    reached = {classify(name) for name in toolkit.EXECUTORS}
    return tuple(name for name in RISK_CLASSES if name not in reached)


def confirmation_required(tool: str) -> Optional[str]:
    """Deliberately absent as a judgement, and present as a refusal.

    There is no function here that decides whether a call is permitted, and that is
    the module's shape rather than an omission — `tests/test_j5_supervision.py`
    asserts it. Ownership, `fs_policy`, plan mode, the schemas and the write
    allowlists answer that question, and a second opinion living next door is how a
    caller ends up consulting the wrong one.
    """
    raise NotImplementedError(
        "risk is not authorization (`DOC 18 §7.12`). Whether a call may happen is "
        "decided by ownership, `fs_policy`, plan mode, the tool schema and the write "
        "allowlist — not here, and not by any model.")
