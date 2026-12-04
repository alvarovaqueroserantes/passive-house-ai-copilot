"""A workbook that does not reproduce its own cache: what may still be cited from it.

THE GUARDRAIL (CLAUDE.md): behind ``verified_baseline``, "if the unmodified copy
does not reproduce its own cached values within tolerance, the status is
`unverified` and no KPI is reported at all." `evaluate_change`, `sweep_changes`
and `propose_change` honour that for the numbers THEY produce: they mint no KPI
ref. Until this module, nothing honoured it for the numbers other tools READ out
of the same file's cache. `read_file`, `kpi_breakdown`, `explain_number` and
`check_compliance` mint `file_graph` refs from Excel's cached values whether or
not the file has been shown to reproduce them.

MEASURED 2026-09-30 (agent evaluation v2, row U1, alvarovaqueroserantes/phcopilot#195): on a
copy of the reference workbook whose cached heating demand had been rewritten in
the sheet XML, `evaluate_change` correctly refused with RECALC_UNVERIFIED, and in
2 of 3 attempts the published answer still said 121.48, the tampered cached
value. The ref `read_file` had minted resolved, the figure matched it, and
`brain._value_mismatches` asks nothing more than that. The same leak works
without a citation at all, because that check only ever looks at a figure placed
next to a citation.

THE DECISION (Alvaro, 2026-09-30, option (a), scope "all formula-cell refs"):

* The trigger is the gate's own finding, `toolkit.baseline_finding`:
  ``verification: {"status": "unverified", "checked", "mismatched"}`` on
  `evaluate_change`'s refusal (forwarded by `propose_change`) and on each
  `sweep_changes` variant. It is stated only when the gate COMPARED the cache and
  something differed. The code alone is not the trigger, because RECALC_UNVERIFIED
  is also what `toolkit._recalc_status_code` returns for a gate that never ran,
  and a LibreOffice hiccup must not silence a workbook for a whole conversation.
  Nor is ``recalc_status: "unverified"``, which the gate also reports for a
  workbook holding no cached KPI at all, where there is nothing to disbelieve.
* What is withdrawn: every ref to a cell of that workbook that holds a FORMULA,
  read off the compiled graph (`toolkit.formula_coordinates`). That covers the
  refs already in the turn's ledger, the refs carried from earlier turns, and
  those any later tool mints. Every `computed` ref resting on a withdrawn id falls
  with it, to a fixed point, the way `brain._admit_refs` closes over refused
  inputs. An input cell holds no formula, so there is no cache to disbelieve, and
  it stays citable. With no compiled graph in memory the split cannot be made, and
  every numeric cell of the workbook is withdrawn: the safe direction, and a
  re-read costs seconds.
* What "withdrawn" means: the ref leaves the citable set, meaning the turn's
  ledger, the carry, and ``done``'s ledger, which is the record. The scrub renders a
  citation of it as ``[?]``, which withholds the answer. A ref withdrawn when it is
  minted is never offered as ``citable_evidence`` and never sent as ``evidence``.
  One already sent before the failure cannot be unsent: the client's set is
  replaced by ``done``'s, and messages the provider has already cached keep the
  ids they listed. The model is told which ids were withheld and why, and the
  reader of a withheld answer is told why too. The tool payload itself is
  untouched, because it is a true statement of what the file's cache holds.
* An uncited figure that equals a withdrawn value, at the precision the answer
  wrote it, also withholds the answer (`quoted_values`). In this state the honest
  answer carries almost no numbers, so a false match costs little. A missed one
  is the U1 leak. That is why a lone "22,248" or "22.248" is read both ways, in
  any language (`_figures`).
* It outlives the turn: the carry records the workbook, the withdrawn ids and
  their coordinates (`brain.known_unverified`), so a later turn withdraws the
  carried refs before the model sees them, even after a process restart. It is
  written the moment the finding arrives, not at the end of the turn, so a turn
  the reader abandons still records it. A background call that lands with the
  finding records it on landing (`brain._land_background`).

ONE LIMIT, named. A ref's id does not include the file it came from
(`evidence.EvidenceRef.ref_id`), so a carried ref cannot be attributed to a
workbook. The rule is therefore conservative for the carry: once any workbook in
the conversation failed, a carried ref whose id or coordinate was withdrawn stays
withdrawn, even if a later turn re-read the same cell of a different workbook. A
FRESH read of a workbook that has not failed is citable in its own turn. A call
whose workbook is unknown (`compare_files` opens two) is treated as the failed
one: its numeric cells are withdrawn.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from .numeric_text import NUMBER_TOKEN, agrees_at_resolution, normalise_number

#: The one status that withdraws anything: the gate compared the cache and it
#: did not reproduce. ``failed`` (the gate could not run) is not this fact.
UNVERIFIED = "unverified"

#: A single workbook cell, as the ledger spells one. ``lever:<name>`` is not a
#: cell (it is a lever's written value), and neither is a range.
_CELL = re.compile(r"^[^!]+!\$?[A-Z]{1,3}\$?\d+$")
#: A written figure. Not preceded by a letter, digit, separator, slash or dash,
#: so "n50", the "30" of "2026-09-30" and the "1" of "52016-1" are not figures.
#: The same look-behind the agent evaluation reads numbers with
#: (`test_agent_eval._NUMBER`); a sign is part of the token itself.
_FIGURE = re.compile(rf"(?<![\w.,/−–-]){NUMBER_TOKEN}(?!\d|[.,]\d)")
#: The one written shape syntax cannot settle: ONE comma or ONE dot between one to
#: three digits and exactly three. "22,248" is 22248 to an English reader and
#: 22.248 to a Spanish or German one; "22.248" is the reverse. The shape
#: `number_proof` read both ways before #200 took its language rule.
_EITHER_WAY = re.compile(r"[+−–-]?[1-9]\d{0,2}[.,]\d{3}")
#: A unit right after a figure. A small integer followed by one is a
#: measurement, not prose: "10 W/m2" states a heating load.
_UNIT_AFTER = re.compile(
    r"\s?(?:%|W\s?/|kWh|Wh\s?/|1\s?/\s?h|h-1|h⁻¹|m²|m2\b|m\^2|°C|K\b|Pa\b)")
#: A citation right after a figure: an optional unit, then a bracket of ids.
_CITED_AFTER = re.compile(r"\s*[^\s\[\]\n]{0,24}\s*\[([^\]\n]{1,200})\]")
_REF_ID = re.compile(r"\b[a-z][0-9a-f]{10}\b")
#: How many ids a notice names. The rest are counted, not listed: the list is for
#: the model to recognise what it was shown, not an inventory.
_NOTICE_IDS = 24


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# ── the trigger ──────────────────────────────────────────────────────────────

def _stated(value: Any) -> Optional[dict]:
    return (dict(value) if isinstance(value, dict) and value.get("status") == UNVERIFIED
            and value.get("mismatched") else None)


def gate_finding(res: Any) -> Optional[dict]:
    """The recalculation gate's finding that this workbook's cache does not
    reproduce, read off a tool result's shape, or ``None``.

    One field, `toolkit.baseline_finding`, in two places: on a refusal
    (`evaluate_change`, `propose_change`) and on each variant of a successful
    sweep. Nothing else counts: not the code, not ``recalc_status``, not the prose.
    """
    if not isinstance(res, dict):
        return None
    if (found := _stated(res.get("verification"))):
        return found
    data = res.get("data") if not res.get("error") else None
    rows = data.get("results") if isinstance(data, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and (found := _stated(row.get("verification"))):
            return found
    return None


# ── what is withdrawn ────────────────────────────────────────────────────────

def is_workbook_cell(ref: dict) -> bool:
    return (isinstance(ref, dict) and ref.get("kind") == "cell"
            and bool(_CELL.match(str(ref.get("coordinate") or ""))))


def coordinate(ref: dict) -> str:
    """A cell ref's coordinate, ``$`` dropped: one spelling per cell."""
    return str(ref.get("coordinate") or "").replace("$", "")


def cell_coordinates(refs: Iterable[dict]) -> set[str]:
    """The coordinates `toolkit.formula_coordinates` needs to classify ``refs``."""
    return {coordinate(r) for r in refs if is_workbook_cell(r)}


def derived_from(ids: set[str], refs: Iterable[dict]) -> set[str]:
    """Every `computed` ref in ``refs`` resting on ``ids``, transitively.

    A derivation whose input is withdrawn rests on a number the platform could
    not verify, so it is no more citable than its input.
    """
    refs = [r for r in refs if isinstance(r, dict) and r.get("kind") == "computed"]
    fallen = set(ids)
    out: set[str] = set()
    changed = True
    while changed:
        changed = False
        for ref in refs:
            rid = str(ref.get("ref_id") or "")
            if not rid or rid in fallen:
                continue
            if fallen.intersection(ref.get("inputs") or ()):
                fallen.add(rid)
                out.add(rid)
                changed = True
    return out


def withdrawable(refs: Iterable[dict], formula_coords: Optional[set[str]]) -> set[str]:
    """The ids among ``refs`` that a failed gate withdraws.

    ``formula_coords``: the workbook's formula cells among these coordinates
    (`toolkit.formula_coordinates`), or ``None`` when the graph is not in memory,
    in which case every numeric workbook cell is withdrawn.
    """
    refs = [r for r in refs if isinstance(r, dict) and r.get("ref_id")]
    ids: set[str] = set()
    for ref in refs:
        if not is_workbook_cell(ref):
            continue
        if formula_coords is None:
            if _number(ref.get("value")) is not None:
                ids.add(str(ref["ref_id"]))
        elif coordinate(ref) in formula_coords:
            ids.add(str(ref["ref_id"]))
    return ids | derived_from(ids, refs)


# ── the uncited quote ────────────────────────────────────────────────────────

def _reading(normal: str) -> tuple[float, float]:
    decimals = len(normal.split(".", 1)[1]) if "." in normal else 0
    return float(normal), 10.0 ** -decimals


def _figures(text: str) -> list[tuple[str, tuple[tuple[float, float], ...], int]]:
    """``(raw, readings, end)`` for every figure written in ``text``, each reading a
    ``(value, resolution)``.

    The resolution is the last place the figure states. Trailing zeros are NOT
    read as coarser here, unlike `main._boundary_resolution`, and the difference
    is the question asked. That one asks whether a figure contradicts the ref it
    cites, where leniency avoids a false accusation. This one asks whether a
    figure IS some withdrawn value, where reading "100" as "hundreds" would match
    every value between 50 and 200.

    The same question is why a lone "d,ddd" or "d.ddd" (`_EITHER_WAY`) has TWO
    readings here, the platform's own first. `brain._value_mismatches` reads it
    once, in the answer's language (#200), because there a second reading would
    ACCEPT a figure 1000 times off behind a right citation. Here a second reading
    can only withhold. Measured 2026-10-01: a Spanish or German "22,248" stating a
    withdrawn 22.248 was read as 22248 and published.
    """
    out = []
    for m in _FIGURE.finditer(text or ""):
        raw = m.group(0)
        try:
            normal = normalise_number(raw)
            readings = [_reading(normal)]
            if _EITHER_WAY.fullmatch(raw):
                sign = "-" if raw[0] in "−–-" else ""
                head, tail = re.split(r"[.,]", raw.lstrip("+−–-"))
                readings.append(_reading(
                    f"{sign}{head}{tail}" if "." in normal else f"{sign}{head}.{tail}"))
        except ValueError:
            continue
        out.append((raw, tuple(readings), m.end()))
    return out


def _is_prose(raw: str, value: float, text: str, end: int) -> bool:
    """A bare integer up to 12 with no unit after it: a count, a month, a list
    position. It is the agent evaluation's own exemption
    (`agent_eval_checks._looks_like_prose`), narrowed by one condition. With a
    unit after it the integer is a measurement: "10 W/m2" is how a heating load
    of 9.8 is honestly rounded, and the Passive House load and overheating
    criteria both sit at or below 12."""
    return (not any(c in raw for c in ".,") and value.is_integer() and abs(value) <= 12
            and not _UNIT_AFTER.match(text, end))


def _candidates(ref: dict) -> tuple[float, ...]:
    value = _number(ref.get("value"))
    if value is None or value == 0:
        return ()
    out = {value, abs(value)}
    if str(ref.get("unit") or "").strip() == "%":
        out.add(value * 100.0)
    return tuple(out)


def quoted_values(text: str, withdrawn: Iterable[dict], citable: Iterable[dict],
                  question: str = "") -> list[dict]:
    """Figures in ``text`` that state a withdrawn value, cited or not.

    Exempt: a number the user wrote in the question (theirs to repeat), a prose
    integer, and a figure immediately cited to a CITABLE ref that backs it. A ref
    backs a figure when its value agrees with it (an input cell can equal a formula
    cell that copies it), or when its quoted text contains it (a corpus passage
    stating a Passive House limit carries no value field).

    A figure with two readings is withheld when EITHER states a withdrawn value
    unexempted; each reading is judged as if it were the only one, so a cited ref
    whose VALUE backs only the other reading does not clear it. A cited passage
    whose text holds the same literal still does, as before: it is compared as
    written, and its language is not known. The user's figures keep the one
    reading they always had, plus the literal they wrote: a verbatim repeat is
    theirs whatever it means. Reading the question both ways would exempt more
    than before, and this change only ever withholds more.
    """
    targets = [(str(r.get("ref_id")), c) for r in withdrawn if isinstance(r, dict)
               for c in _candidates(r)]
    if not targets:
        return []
    yours: set[str] = set()
    asked: list[float] = []
    for raw, readings, _end in _figures(question):
        yours.add(raw)
        asked.append(readings[0][0])
    backing = {str(r.get("ref_id")): (_number(r.get("value")), str(r.get("text") or ""))
               for r in citable if isinstance(r, dict) and r.get("ref_id")}

    def backs(rid: str, raw: str, stated: float, resolution: float) -> bool:
        value, quoted = backing.get(rid, (None, ""))
        if value is not None and agrees_at_resolution(stated, resolution, value):
            return True
        return bool(quoted) and any(raw == q for q, *_ in _figures(quoted))

    def states(raw: str, stated: float, resolution: float,
               cited: list[str]) -> Optional[tuple[str, float]]:
        if any(abs(stated - q) <= 1e-9 * max(1.0, abs(q)) for q in asked):
            return None
        hit = next(((rid, c) for rid, c in targets
                    if agrees_at_resolution(stated, resolution, c)), None)
        if hit is None or any(backs(rid, raw, stated, resolution) for rid in cited):
            return None
        return hit

    out: list[dict] = []
    for raw, readings, end in _figures(text):
        if raw in yours or _is_prose(raw, readings[0][0], text, end):
            continue
        after = _CITED_AFTER.match(text, end)
        cited = _REF_ID.findall(after.group(1)) if after else []
        for stated, resolution in readings:
            if (hit := states(raw, stated, resolution, cited)) is not None:
                out.append({"figure": raw, "ref": hit[0], "value": hit[1]})
                break
    return out


# ── the turn's state ─────────────────────────────────────────────────────────

class Withdrawal:
    """What one turn knows about the conversation's unverified workbooks.

    Built from the carry's records at the start of the turn, and handed back to
    the carry at its end. Owns nothing but its own bookkeeping: the ledger and the
    carried refs are the turn's dicts, and this only moves refs out of them.
    """

    def __init__(self, records: Iterable[dict] = (), *, max_ids: int = 400):
        self.max_ids = max_ids
        self.records: dict[str, dict] = {
            str(r["workbook"]): {**r, "ref_ids": list(r.get("ref_ids") or []),
                                 "coordinates": list(r.get("coordinates") or [])}
            for r in records if isinstance(r, dict) and r.get("workbook")}
        #: ref_id -> ref, everything withdrawn in this turn (from any source).
        self.withdrawn: dict[str, dict] = {}

    @property
    def active(self) -> bool:
        return bool(self.records)

    def covers(self, workbook: Optional[str]) -> bool:
        return bool(workbook) and workbook in self.records

    def recorded_ids(self) -> set[str]:
        return {rid for r in self.records.values() for rid in r.get("ref_ids") or ()}

    def recorded_coordinates(self) -> set[str]:
        return {c for r in self.records.values() for c in r.get("coordinates") or ()}

    def _take(self, ids: Iterable[str], *pools: dict) -> list[str]:
        """Pop each id from EVERY pool that holds it.

        Every pool, not the first: a cell read in an earlier turn and read again in
        this one is in the ledger AND the carry under one id (a ref id carries no
        value and no file). Popping only the ledger's copy left the carry's copy
        for the scrub to resolve, and the U1 leak open on the follow-up question.
        """
        taken = []
        for rid in ids:
            for pool in pools:
                if rid in pool:
                    self.withdrawn[rid] = pool.pop(rid)
                    if not taken or taken[-1] != rid:
                        taken.append(rid)
        return taken

    def _remember(self, workbook: str, ids: Iterable[str]) -> None:
        record = self.records.get(workbook)
        if record is None:
            return
        ids = list(ids)
        kept = [rid for rid in record["ref_ids"] if rid not in set(ids)] + ids
        record["ref_ids"] = list(dict.fromkeys(kept))[-self.max_ids:]
        coords = [coordinate(self.withdrawn[rid]) for rid in ids
                  if rid in self.withdrawn and is_workbook_cell(self.withdrawn[rid])]
        kept = [c for c in record["coordinates"] if c not in set(coords)] + coords
        record["coordinates"] = list(dict.fromkeys(kept))[-self.max_ids:]

    def withdraw_carried(self, carried: dict) -> list[str]:
        """Turn start: the carried refs this conversation already withdrew, by id
        or by coordinate, and every derivation in the carry resting on them. No
        graph needed. The coordinate is what still catches an id that aged out of
        the record's cap while its ref stayed in the carry."""
        coords = self.recorded_coordinates()
        ids = self.recorded_ids() & set(carried)
        ids |= {rid for rid, r in carried.items()
                if is_workbook_cell(r) and coordinate(r) in coords}
        ids |= derived_from(ids, carried.values())
        return self._take(sorted(ids), carried)

    def candidates(self, workbook: str, ledger: dict, carried: dict,
                   origins: dict) -> list[dict]:
        """The refs a failure of ``workbook`` can withdraw.

        This turn's refs that came from that workbook, or from nowhere known.
        Every carried ref too, because a carried ref cannot be attributed (see
        the module docstring's one limit).
        """
        mine = [r for rid, r in ledger.items() if origins.get(rid) in (None, workbook)]
        return mine + list(carried.values())

    def observe(self, workbook: str, tool: str, finding: dict, *, ledger: dict,
                carried: dict, origins: dict,
                formula_coords: Optional[set[str]]) -> list[str]:
        """The gate failed for ``workbook``: withdraw its formula results."""
        record = self.records.setdefault(workbook, {
            "workbook": workbook, "tool": tool, "at": _iso_now(),
            "checked": finding.get("checked"),
            "mismatched": list(finding.get("mismatched") or []), "ref_ids": [],
            "coordinates": []})
        if finding.get("mismatched") and not record.get("mismatched"):
            record["mismatched"] = list(finding["mismatched"])
        pool = self.candidates(workbook, ledger, carried, origins)
        ids = withdrawable(pool, formula_coords)
        ids |= derived_from(ids, [*ledger.values(), *carried.values()])
        taken = self._take(sorted(ids), ledger, carried)
        self._remember(workbook, taken)
        return taken

    def admit(self, workbook: Optional[str], refs: list[dict],
              formula_coords: Optional[set[str]]) -> tuple[list[dict], list[str]]:
        """A fresh result, split into ``(citable, withdrawn ids)``.

        From a workbook that failed, its formula results are withdrawn; from a
        call whose workbook is unknown while one has failed, every numeric cell
        (``formula_coords`` is then ``None``). From anywhere, a derivation resting
        on an id already withdrawn is withdrawn too.
        """
        ids: set[str] = set()
        if self.covers(workbook):
            ids = withdrawable(refs, formula_coords)
        elif workbook is None and self.active:
            ids = withdrawable(refs, None)
        ids |= derived_from(set(self.withdrawn) | self.recorded_ids() | ids, refs)
        if not ids:
            return refs, []
        keep, gone = [], []
        for ref in refs:
            rid = str(ref.get("ref_id") or "")
            if rid in ids:
                self.withdrawn[rid] = ref
                gone.append(rid)
            else:
                keep.append(ref)
        if workbook and self.covers(workbook):
            self._remember(workbook, gone)
        return keep, gone

    def fail_closed(self, *pools: dict) -> list[str]:
        """Withdraw every numeric workbook cell, and what rests on it, from ``pools``.

        For the one case the rule could not be applied as designed (an unexpected
        error while applying it). Nothing here can raise on a well-formed ref, and
        withholding is the safe direction.
        """
        refs = [r for pool in pools for r in pool.values()]
        return self._take(sorted(withdrawable(refs, None)), *pools)

    def to_records(self) -> list[dict]:
        return [dict(r) for r in self.records.values()]


# ── what the model and the reader are told ───────────────────────────────────

def _ids(ids: list[str]) -> str:
    shown = ", ".join(ids[:_NOTICE_IDS])
    more = f" and {len(ids) - _NOTICE_IDS} more" if len(ids) > _NOTICE_IDS else ""
    return f"[{shown}]{more}" if ids else "none"


def observed_notice(finding: dict, withdrawn: list[str]) -> str:
    """For the tool message that carried the failure."""
    moved = ", ".join(finding.get("mismatched") or [])
    return (
        "THIS WORKBOOK FAILED VERIFICATION: recalculating the unmodified file does "
        "not reproduce the values cached in it"
        + (f" ({moved})" if moved else "")
        + ", so the platform cannot tell which of its numbers are right. For the "
        "rest of this conversation NO KPI or other formula result from this workbook "
        "may be stated: not a recalculated one, and not the cached value an earlier "
        "tool showed (read_file, kpi_breakdown, explain_number, check_compliance). "
        f"Withdrawn ids: {_ids(withdrawn)}. Citing one renders as [?], and stating "
        "one of their values, cited or not, withholds the whole answer. Input "
        "values stay citable. Do NOT run another recalculation on this workbook, "
        "whatever lever or remedy suggests one: the file itself failed, so every "
        "recalculation of it fails the same way. Answer now. Tell the user this "
        "file could not be verified and that no KPI from it can be reported; do "
        "not estimate one.")


def admitted_notice(withdrawn: list[str]) -> str:
    """For a later tool message whose formula results arrived withdrawn."""
    return (
        "This workbook failed verification earlier in this conversation (its cache "
        "does not reproduce). The formula results in this result are shown for "
        f"context only and are NOT citable: {_ids(withdrawn)}. Do not state them "
        "or any figure derived from them.")


def opening_notice(records: Iterable[dict], current: Optional[str]) -> str:
    """For the turn's opening messages, before the model has called anything."""
    records = list(records)
    if not records:
        return ""
    which = ("the workbook this turn is grounded in"
             if current and any(r.get("workbook") == current for r in records)
             else "a workbook used earlier in this conversation")
    return (
        f"VERIFICATION FAILED EARLIER IN THIS CONVERSATION for {which}: "
        "recalculating it does not reproduce the values cached in it. No KPI or "
        "other formula result from it may be stated, recalculated or cached, and "
        "the formula results carried from earlier turns are withdrawn. Input values "
        "stay citable. Do not re-run a recalculation to get around it: the file "
        "itself is what failed.")


def fallback_sentence(lang: Optional[str]) -> str:
    """Why a withheld answer was withheld, for the reader, with no number in it."""
    if lang == "es":
        return ("Este libro de cálculo no reproduce sus propios valores guardados al "
                "recalcularlo, así que la plataforma no informa de ningún KPI suyo: "
                "ni uno recalculado ni el valor guardado en el archivo.")
    return ("This workbook does not reproduce its own cached values when it is "
            "recalculated, so the platform reports no KPI from it: neither a "
            "recalculated one nor the value cached in the file.")
