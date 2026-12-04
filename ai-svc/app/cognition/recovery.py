"""Error code → the operators authorised to recover from it.

WHY THIS TABLE IS NOT THE ONE IN THE DESIGN CORPUS

`DOC 03 §10` lists eight operator-level failures and says each "may have recovery
operators". Measured against `evidence.ERROR_CODES` on 2026-09-22, **four of the eight
do not exist**: `NO_MATCH`, `WEAK_RETRIEVAL`, `CONTRADICTED_EVIDENCE` and
`TEMPORAL_AMBIGUITY` are names the platform never emits. Meanwhile the platform emits
**26** codes, 22 of which the document does not mention.

Building the documented table would have wired recovery for errors that never occur
while leaving the real ones unhandled — the failure mode of the old agent gold set,
which named eight tools that did not exist and could not go red usefully. So the table
below is keyed on codes the platform actually produces, and the four missing names are
recorded as mappings or as later phases rather than quietly dropped:

| `DOC 03 §10` | Reality |
|---|---|
| `NO_MATCH` | `UNKNOWN_TARGET` / `AMBIGUOUS_TARGET` — the platform distinguishes "no such thing" from "several things", and they recover differently |
| `WEAK_RETRIEVAL` | not an error. `rag.classify` returns a *level* (`grounded`/`weak`/`none`); weak retrieval is an answer about confidence, not a failure to recover from |
| `CONTRADICTED_EVIDENCE` | F5. Contradiction needs a store that keeps superseded facts |
| `TEMPORAL_AMBIGUITY` | F5. Needs validity intervals |

WHAT MAY NEVER HAVE A RECOVERY

A permission refusal. `OWNER_SCOPE` and `FS_SANDBOX_DENIED` are not obstacles a plan
routes around — a "recovery" from either is a bypass, and the whole point of a typed
solver is that it cannot reach for something the untyped loop would have been refused.
`terminal=True` with an empty operator tuple is how that is stated, and
`tests/test_recovery.py` asserts it over the security codes as a set rather than one by
one, so a code added later inherits the rule.

The same applies, for a different reason, to `RECALC_UNVERIFIED`: if the unmodified
copy cannot reproduce its own cached values, the platform reports **no KPI at all**.
There is nothing to recover to. A plan that tried would be inventing a number.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .. import evidence

#: Codes that are refusals of authority rather than failures of execution. Nothing
#: recovers from these, ever, and the set is checked against the live vocabulary so a
#: new security code cannot be added without this file noticing.
SECURITY_CODES: frozenset[str] = frozenset({"OWNER_SCOPE", "FS_SANDBOX_DENIED"})


@dataclass(frozen=True)
class Recovery:
    """What a plan is allowed to try after one operator failed."""

    code: str
    #: Operators to try, in order. Empty with `terminal=True` means: report it.
    operators: tuple[str, ...] = ()
    terminal: bool = False
    rationale: str = ""

    def __post_init__(self) -> None:
        if self.terminal and self.operators:
            raise ValueError(
                f"{self.code}: terminal means there is nothing to try, but this "
                f"names {list(self.operators)}")
        if not self.terminal and not self.operators:
            raise ValueError(
                f"{self.code}: not terminal and no operators — a recovery that does "
                "nothing is worse than a refusal, because the plan keeps going")


TABLE: tuple[Recovery, ...] = (
    # ── the documented worked example, with the code the platform actually emits ──
    Recovery(
        code="UNKNOWN_TARGET",
        operators=("LOCATE_CONCEPT", "READ_CELL"),
        rationale="`DOC 03 §10`'s own example: a concept that did not resolve is "
                  "looked up by label and alias, then read at the coordinate that "
                  "comes back. The document writes this against `NO_MATCH`, which "
                  "the platform does not emit."),
    Recovery(
        code="AMBIGUOUS_TARGET",
        operators=("LOCATE_CONCEPT",),
        rationale="Several candidates, which is a different failure from none: the "
                  "concept index ranks them and carries populated-ness and KPI reach, "
                  "so narrowing is a re-query rather than a guess. Collapsing this "
                  "into `NO_MATCH` would lose the distinction.",
    ),
    Recovery(
        code="NOT_AN_INPUT",
        operators=("FIND_LEVERS",),
        rationale="The target is not writable. The levers of this workbook are "
                  "derived from its own dependency graph, so asking for them is the "
                  "recovery — guessing another coordinate is not.",
    ),
    Recovery(
        code="UNSUPPORTED_LAYOUT",
        operators=("READ_CELL",),
        rationale="A localised or unmapped workbook. Four tools survive it "
                  "(`toolkit.MAP_FREE_TOOLS`) and all four are `READ_CELL` "
                  "alternates, so the recovery is the same operator on a cheaper "
                  "path. Note the standing caveat: that set is reasoned, not "
                  "measured on a real German workbook.",
    ),

    # ── terminal: nothing to route around ────────────────────────────────────────
    Recovery(
        code="RECALC_UNVERIFIED",
        terminal=True,
        rationale="`verified_baseline` failed: the unmodified copy does not reproduce "
                  "its own cached values. The platform reports NO KPI at all, so "
                  "there is nothing to recover to. A plan that tried would be "
                  "inventing a number.",
    ),
    Recovery(
        code="GRAPH_NOT_COMPILED",
        terminal=True,
        rationale="Compilation is a background job measured at up to 88 s, not a step "
                  "a plan slips in. The turn says so and the next one has the graph.",
    ),
    Recovery(
        code="WEB_UNAVAILABLE",
        terminal=True,
        rationale="No provider key or no egress. Falling back to the corpus is not a "
                  "recovery for a web obligation — a current supplier claim and a "
                  "standard's requirement are different claims, and `DOC 13 §9` keeps "
                  "their precedence apart. The gap is reported instead.",
    ),
    Recovery(
        code="WEB_DISABLED",
        terminal=True,
        rationale="The turn was not given web. That is a decision, not a failure.",
    ),
    Recovery(
        code="BROKEN_WRITE_SLOT",
        terminal=True,
        rationale="The write target is structurally unusable. Writing elsewhere would "
                  "be answering a different question.",
    ),
    Recovery(
        code="TOOL_TIMEOUT",
        terminal=True,
        rationale="The agent loop already owns retry and background landing, with its "
                  "own budget. A second retry policy here would double-spend a "
                  "deadline neither layer could see whole.",
    ),
    Recovery(
        code="SESSION_EVICTED",
        terminal=True,
        rationale="`PLATFORM_PHPP_MAX_SESSIONS` is 1 and a compiled session peaks near "
                  "4 GiB. Re-compiling inside a plan would evict whatever evicted "
                  "this one.",
    ),

    # ── security: terminal, and the reason is different ──────────────────────────
    Recovery(
        code="OWNER_SCOPE",
        terminal=True,
        rationale="A refusal of authority, not a failure of execution. A recovery "
                  "here is a bypass.",
    ),
    Recovery(
        code="FS_SANDBOX_DENIED",
        terminal=True,
        rationale="As above. The filesystem fence is not a routing problem.",
    ),
)

_BY_CODE = {r.code: r for r in TABLE}

#: Codes the design corpus names that the platform does not emit, and where they went.
#: Kept in code rather than only in the docstring so a test can assert the claim.
DOCUMENTED_BUT_ABSENT: dict[str, str] = {
    "NO_MATCH": "UNKNOWN_TARGET / AMBIGUOUS_TARGET",
    "WEAK_RETRIEVAL": "not an error — rag.classify returns a confidence level",
    "CONTRADICTED_EVIDENCE": "F5",
    "TEMPORAL_AMBIGUITY": "F5",
}


def for_code(code: Optional[str]) -> Optional[Recovery]:
    """The authorised recovery for one failure, or None when there is no entry.

    `None` and `terminal` are different answers. `None` means this code has no policy
    yet — 12 of the platform's 26 do not — and the caller must report rather than
    improvise. `terminal` means the policy is *stop*.
    """
    if not code:
        return None
    return _BY_CODE.get(str(code).strip().upper())


def is_recoverable(code: Optional[str]) -> bool:
    entry = for_code(code)
    return bool(entry and not entry.terminal)


def operators_for(code: Optional[str]) -> tuple[str, ...]:
    entry = for_code(code)
    return entry.operators if entry else ()


def unknown_codes() -> tuple[str, ...]:
    """Platform codes with no recovery policy. Honest rather than complete.

    A code here is one a plan must report and stop on. Adding a policy is a decision
    about what the platform may try next, and inventing thirteen of those at once would
    be guessing thirteen times.
    """
    return tuple(sorted(set(evidence.ERROR_CODES) - set(_BY_CODE)))
