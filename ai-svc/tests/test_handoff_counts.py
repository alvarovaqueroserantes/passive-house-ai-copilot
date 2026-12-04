"""The numbers `docs/HANDOFF.md` states about itself, checked against itself.

WHY THIS EXISTS

The runbook's headline is *the ledger has N rows and M of them are the same command*.
Both numbers were typed by hand, three times, and **were wrong twice** — off by one in
each direction. That is not carelessness so much as the shape of the thing: a document
that counts itself is a document whose count rots on the next row, and this file is the
whole of that rot made checkable.

It is the same move `tests/phases.py` makes for the closed-phase list, applied to the
other number a machine B session reads first and acts on. A reviewer who is told
*nineteen of these are one command* and finds twenty has to decide which to believe
before doing anything.

WHAT IT DOES NOT CHECK

Whether the rows are the *right* rows. A ledger that is internally consistent and
describes the wrong work is still wrong, and no test finds that. What this catches is
the arithmetic drifting from the table underneath it.
"""
from __future__ import annotations

import pathlib
import re

HANDOFF = pathlib.Path(__file__).resolve().parents[2] / "docs" / "HANDOFF.md"

#: Number words, GENERATED rather than listed. The first version was a literal dict
#: that stopped at `twenty-two`, and the very next phase wrote `twenty-three` — so a
#: guard whose whole job is catching a stale number failed because **it** held a
#: stale list. That is the third hidden vocabulary in this file alone, after the
#: row-id prefix and the section filter, and the lesson is the same one each time:
#: a detector that only recognises what its author had in mind stops at the edge of
#: their imagination, silently.
_UNITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
          "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
          "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = {20: "twenty", 30: "thirty", 40: "forty", 50: "fifty", 60: "sixty",
         70: "seventy", 80: "eighty", 90: "ninety"}


def _words() -> dict[str, int]:
    out = {word: n for n, word in enumerate(_UNITS)}
    for tens, word in _TENS.items():
        out[word] = tens
        for unit in range(1, 10):
            out[f"{word}-{_UNITS[unit]}"] = tens + unit
    return out


WORDS = _words()


def _text() -> str:
    return HANDOFF.read_text(encoding="utf-8")


def _ledger() -> str:
    """The ledger section, located by HEADING and not by substring.

    `str.index` found the *prose* first the moment the orientation block started
    quoting the section name inside an `awk` range — the tenth prose-collision of
    this programme, and the second in this file. A heading is a `##` at the start
    of a line; a mention is not.
    """
    s = _text()
    start = re.search(r"^## Deferred verification ledger", s, re.M)
    end = re.search(r"^## Rules that outlive", s, re.M)
    assert start and end, "the ledger section's headings moved"
    return s[start.start():end.start()]


#: A row id is `<PREFIX>-<n>`, and the prefix is whatever the phase chose. The first
#: version of this file spelled it `[FJG]` — the three prefixes that existed when it
#: was written — and the very next row it met was `CS-1`, which it silently did not
#: count. **A guard with a hidden vocabulary is worse than a miscount**: the row is
#: not wrong, it is invisible, and every check in this file skips it without saying so.
def _rows() -> list[tuple[str, str]]:
    return re.findall(r"^\| ([A-Z]{1,3}\d*-\d+) \| ([^|]+) \|", _ledger(), re.M)


def _statuses(section: str) -> dict[str, str]:
    """Each verification row is either open or measured, never statusless."""
    return dict(re.findall(
        r"^\| ([A-Z]{1,3}\d*-\d+) \|.*\| (☐|☑) \|$", section, re.M))


def _gate_rows() -> list[str]:
    return [rid for rid, _ in _rows()
            if re.search(rf"^\| {re.escape(rid)} \|[^|]*\|[^|]*canonical gate",
                         _ledger(), re.M | re.I)]


def test_the_stated_row_count_matches_the_table():
    """*The deferred ledger has N rows* — and it is the first thing a session reads."""
    stated = re.search(r"deferred ledger at the end of this file has (\d+) rows",
                       _text())
    assert stated, "the runbook no longer states a row count; that sentence is the "\
                   "one a machine B session acts on"
    assert int(stated.group(1)) == len(_rows()), (
        f"the runbook says {stated.group(1)} rows and the table has {len(_rows())}")


def test_the_stated_open_row_count_matches_checked_statuses():
    text = _text()
    stated = re.search(
        r"deferred ledger at the end of this file has (\d+) rows and\s+(\d+) remain open",
        text)
    assert stated, "the runbook must say both total rows and pending rows"
    statuses = _statuses(_ledger())
    open_count = sum(status == "☐" for status in statuses.values())
    assert (int(stated.group(1)), int(stated.group(2))) == (len(_rows()), open_count)


def test_the_stated_gate_count_matches_the_rows_that_are_the_gate():
    """*M of them are the same command* — the claim that saves nineteen container runs.

    It was written `seventeen`, then `eighteen`, then `nineteen`, and the table said
    eighteen, nineteen and twenty. Derived now.
    """
    gate = _gate_rows()
    for pattern in (r"\*\*([\w-]+) of them are the same command\.\*\*",
                    r"([\w-]+) of these rows are\n?the same `docker compose"):
        stated = re.search(pattern, _text())
        assert stated, f"the claim matching {pattern!r} is gone"
        word = stated.group(1).lower()
        assert word in WORDS, f"{word!r} is not a number word this test knows"
        assert WORDS[word] == len(gate), (
            f"the prose says {word} ({WORDS[word]}) and {len(gate)} rows are the "
            f"canonical gate: {gate}")


def test_every_stated_gate_count_matches__including_the_two_the_first_version_missed():
    """The same number, written in **four** places, and two of them had rotted.

    The first version of this file checked two phrasings and both were current. The
    other two said *seventeen* while the table held twenty-one — the Step 1 heading
    and the sentence directly under the command, which are the two a machine B
    session actually reads before running anything. They were wrong for four phases
    because nothing looked at them.

    That is the same species as the row-id prefix and the section filter above: not a
    miscount, an **unchecked copy**. A count written in four places needs a test that
    finds all four, which is why this one searches for the shape of the claim rather
    than for the sentences it knows about.
    """
    n = len(_gate_rows())
    # Enumerated rather than pattern-guessed. The first attempt matched the *shape*
    # of the claim (`closes|discharges all|…`) and caught the word "without" from
    # unrelated prose, which is a detector that reports whatever is nearby.
    patterns = (
        r"\*\*([\w-]+) of them are the same command\.\*\*",
        r"discharges all ([\w-]+)\.",
        r"the one run that closes ([\w-]+) rows",
        r"([\w-]+) of these rows are\n?the same `docker compose",
    )
    stated = {}
    for pattern in patterns:
        match = re.search(pattern, _text())
        assert match, f"the claim matching {pattern!r} is gone — a copy stopped "\
                      "being checked, which is exactly how two of them rotted"
        word = match.group(1).lower()
        assert word in WORDS, f"{word!r} is not a number word this test knows"
        stated[pattern] = WORDS[word]
    assert set(stated.values()) == {n}, (
        f"the document states {sorted(set(stated.values()))} in its four copies and "
        f"{n} rows are the canonical gate: {_gate_rows()}")


def test_the_enumerated_gate_rows_are_the_rows_that_are_the_gate():
    """Step 1 lists the ids the single run discharges. The list is the other copy.

    A prose count and an enumerated list are two places the same fact can be wrong
    independently, and the list is the one somebody ticks from.
    """
    step = _text()
    step = step[step.index("### Step 1 —"):step.index("### Step 2 —")]
    listed = set(re.findall(r"\b([A-Z]{1,3}\d*-1)\b", step))
    assert listed == set(_gate_rows()), (
        f"listed but not gate rows: {sorted(listed - set(_gate_rows()))}; "
        f"gate rows not listed: {sorted(set(_gate_rows()) - listed)}")


def test_every_phase_entrys_deferred_table_matches_the_ledger():
    """The ledger and per-phase tables carry the same rows and statuses.

    A measured row is checked in both places; a mismatch could leave a completed
    verification looking open in the handoff a later session acts on.
    """
    text = _text()
    in_entries: set[str] = set()
    for section in re.split(r"^## ", text, flags=re.M):
        # EVERY section, with no filter on its title. The first version matched
        # `^(F\d+) — |^Between phases`, which is a second hidden vocabulary of the
        # same species as the row-id prefix above: the next entry was titled
        # *Context assembly, measured before it is injected* and its two rows were
        # invisible. A section either has a deferred table or it does not, and that
        # is the only question worth asking.
        # Match the historic per-phase heading and the live verification heading;
        # mentions inside prose are not table boundaries.
        body = re.split(
            r"^### (?:DEFERRED to machine B|Verification status)", section,
            flags=re.M)
        if len(body) < 2:
            continue
        in_entries |= set(_statuses(body[-1]))
    in_ledger = {rid for rid, _ in _rows()}
    assert in_entries == in_ledger, (
        f"in a phase entry but not the ledger: {sorted(in_entries - in_ledger)}; "
        f"in the ledger but no phase entry: {sorted(in_ledger - in_entries)}")
    ledger_statuses = _statuses(_ledger())
    phase_statuses: dict[str, str] = {}
    for section in re.split(r"^## ", text, flags=re.M):
        body = re.split(
            r"^### (?:DEFERRED to machine B|Verification status)", section,
            flags=re.M)
        if len(body) > 1:
            phase_statuses.update(_statuses(body[-1]))
    assert phase_statuses == ledger_statuses, (
        "a checked/open status differs between a phase entry and the ledger")


def test_every_entry_with_deferred_work_also_says_what_remains():
    """One of the three checks this file said *no gate can perform*. It can.

    `docs/HANDOFF.md`'s own reading guide tells a reviewer to check that every
    phase entry ends with a *What remains*, because **an empty one is the
    suspicious one** — F0's was missing entirely until the review that found it.
    That instruction survives only as long as somebody follows it, and this
    repository keeps converting that kind of instruction into a check.

    Matched on the heading PREFIX, not the exact title: the #150 entry called its
    section *What this does not do*, which is the same thing said differently, and
    a strict match would have reported a real section as absent. It is renamed to
    lead with the same three words so an agent grepping the file finds all of them
    — which is the actual use, since a machine B session reads this document by
    searching it.
    """
    text = _text()
    missing = []
    for section in re.split(r"^## ", text, flags=re.M):
        title = section.split("\n", 1)[0].strip()
        if not re.split(
                r"^### (?:DEFERRED to machine B|Verification status)",
                section, flags=re.M)[1:]:
            continue
        if not re.search(r"^### What remains", section, flags=re.M):
            missing.append(title)
    assert missing == [], (
        f"{missing} carry deferred work and never say what is left undone. An "
        "entry with a deferred table and no *What remains* is the shape that "
        "hides conscious debt — it reads as finished.")


def test_the_phase_index_row_counts_match_the_ledger():
    """*complete in A — N rows deferred*, per phase, against the table."""
    import collections

    text = _text()
    index = text[text.index("| Phase | Subject"):text.index("Dependency order")]
    statuses = _statuses(_ledger())
    per = collections.Counter(phase.strip() for rid, phase in _rows()
                              if statuses.get(rid) == "☐")
    mismatched = []
    for match in re.finditer(r"^\| \*{0,2}(F\d+|J\d+)\*{0,2} \|.*?(\d+) rows? deferred",
                             index, re.M):
        phase, claimed = match.group(1), int(match.group(2))
        if per.get(phase, 0) != claimed:
            mismatched.append((phase, claimed, per.get(phase, 0)))
    assert mismatched == [], (
        f"phase index says (phase, claimed, actual): {mismatched}")


def test_the_orientation_commands_find_what_they_claim_to_find():
    """The first four commands a new session runs, checked against the file.

    Both counting commands were wrong until the final review. `grep '^## F'` found
    sixteen phase entries when there are twenty-three — the seven J phases were
    invisible to the very first command in the document, which is the hidden
    vocabulary of `[FJG]` and of `F<n> — ` for the third time in this file. A
    bare `grep -c '☐'` over the whole file is not the pending count: phase rows
    and explanatory prose both repeat the marker.

    A document that tells a reader how to orient themselves owes them commands that
    are true, and these are the only claims in it that a test can settle.
    """
    text = _text()
    phase_pattern = re.search(r"grep -n '(\^## [^']+)' docs/HANDOFF\.md", text)
    assert phase_pattern, "the phase-index command is gone from *Start here*"
    entries = re.findall(rf"^{phase_pattern.group(1)[1:]}", text, re.M)
    all_phases = re.findall(r"^## ([FJ]\d+) — ", text, re.M)
    assert len(entries) == len(all_phases) == 23, (
        f"the orientation command finds {len(entries)} entries and the file has "
        f"{len(all_phases)}. If a phase was added, both this count and the command "
        "have to move together.")

    statuses = _statuses(_ledger())
    assert set(statuses) == {rid for rid, _ in _rows()}, (
        "every verification row must have exactly one open or checked status")
    ledger_boxes = sum(status == "☐" for status in statuses.values())
    checked_boxes = sum(status == "☑" for status in statuses.values())
    assert ledger_boxes + checked_boxes == len(_rows())
    assert text.count("☐") > ledger_boxes, (
        "every deferred row should appear twice — in the ledger and in its phase "
        "entry. If the whole-file count now equals the ledger's, the per-phase "
        "tables have stopped carrying their rows")
