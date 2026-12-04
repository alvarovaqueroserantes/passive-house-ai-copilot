"""Write cells into an .xlsx WITHOUT rewriting the parts we are not changing.

WHY THIS MODULE EXISTS, MEASURED 2026-09-01
===========================================

The platform already produces a modified workbook on every ``evaluate_change``:
``app/phpp_graph_eval.py`` copies the customer's file, applies the lever with
openpyxl, saves, and hands it to LibreOffice. That file is a perfectly good
*calculation vehicle* — LibreOffice recalculates it and the container agrees with
this machine to the last digit — and it is **not something you can give back to a
customer**. Comparing the zip parts of the reference workbook against the copy
openpyxl produced::

    parts:  source 551  ->  openpyxl round-trip 365
    LOST:   321 parts, 10.17 MB uncompressed

      86  xl/drawings/          every diagram and shape
      54  xl/charts/            EVERY CHART IN THE WORKBOOK
      44  xl/charts/_rels/
      44  xl/drawings/_rels/
      42  xl/printerSettings/   the print layouts a certifier submission uses
       6  xl/media/             images
       1  xl/ctrlProps/         a form control

    largest single losses:  xl/drawings/drawing37.xml  -149,197 bytes
                            xl/drawings/drawing38.xml  -140,023 bytes
                            docProps/app.xml           -122,384 bytes

Handing a PHPP consultant a workbook with no charts and no print layouts, called
"your file, improved", is the kind of defect that is discovered in front of their
client. So the deliverable needs a different write path from the evaluator's, and
this is it: an ``.xlsx`` is a zip of XML parts, and changing N input cells means
rewriting only the ``xl/worksheets/sheetK.xml`` parts that hold them — plus one
attribute on ``xl/workbook.xml`` — and copying the other ~549 parts **byte for
byte**, at their original compression, in their original order.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------

**It never writes a derived value.** Only inputs are written, and the workbook is
marked ``fullCalcOnLoad``. That is the same discipline the lever vocabulary
enforces — ``kind: "not_an_input"`` refuses to write a cell PHPP derives — and it
is what keeps the artefact honest: we hand back the customer's own formulas, not
our arithmetic dressed as theirs.

**AND `fullCalcOnLoad` IS NOT ENOUGH FOR EVERY READER, WHICH THIS FILE USED TO
CLAIM IT WAS.** Excel honours the flag and recalculates on open. **LibreOffice
ignores it** — this repository measured that and wrote it down in
``phpp-graph/phpp/recalc.py``: *"LibreOffice defaults to 'never recalculate' when
loading an OOXML file: it trusts Excel's cached values and writes them straight
back out."* The platform's own recalculation only works because it forces
``OOXMLRecalcMode`` to 0 through a throwaway profile; a customer opens the file
with their own LibreOffice and gets no such profile.

Measured on the reference workbook: after writing ``Variants!G376 = 0.022``, the
artefact's cached ``Verification!I36`` still reads **80.98774080038167** — the
PRE-change heating demand — and a default-profile LibreOffice exports exactly
that. So the file states the old numbers until the reader's application computes
the new ones, and every string this platform shows about the artefact says which
application does that by itself and which must be told (Ctrl+Shift+F9, or
Tools > Options > Calc > Formula > Recalculation on File Load).

The alternative — recalculating the artefact before delivery and writing the
results in — is worse, and rejected: it would put OUR numbers in the customer's
file, which is the one thing this module exists not to do.

**It refuses to overwrite a formula** unless the caller says so in as many words.
A lever that resolves onto a formula cell is the silent-corruption shape this
repository has already been bitten by once (``ventilation_hr_efficiency`` wrote a
number into a named range holding text, and reported the result as ``verified``).
Refusing loudly is the behaviour that has already proven correct here.

**It refuses to write a merged range's continuation cell**, naming the anchor. A
merged range holds content only in its top-left cell, so a value written anywhere
else in it is stored and then ignored — present on disk, absent from the building.
This was found by running the module, not by reading the spec: see the comment
above :func:`merged_ranges`.

**It does not touch ``xl/sharedStrings.xml``.** A string is written as an
``inlineStr``, which both Excel and LibreOffice read, because appending to the
shared string table means renumbering nothing but *proving* you renumbered
nothing across 551 parts. The inline form makes that proof unnecessary.

**It deletes ``xl/calcChain.xml``** (and its content-type override), which every
PHPP workbook has. The calc chain is a cached evaluation ORDER; after a cell
changes it is stale, and a stale chain is the classic source of "Excel found
unreadable content". It is a pure cache — Excel rebuilds it on open — so removing
it is the safe direction, and with ``fullCalcOnLoad`` set it is also the honest
one.

WHAT IS NOT MEASURED YET
------------------------

Whether LibreOffice's own ``--convert-to xlsx`` output preserves those 551 parts.
The prior is "no, it is also a full re-export", but that is a prior and this file
does not record priors as facts. It does not matter for THIS module — we never
read LibreOffice's output here — but it does matter for anyone tempted to use the
recalculated file as the deliverable instead. Do not.
"""
from __future__ import annotations

import logging
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

__all__ = [
    "CellWrite", "WriteReport", "WorkbookWriteError",
    "write_cells", "sheet_part_map", "split_ref",
]

#: The parts we are allowed to rewrite. Everything else is copied byte for byte,
#: and that is asserted rather than trusted: :func:`write_cells` counts what it
#: copied and what it rewrote, and the report carries both.
_WORKBOOK_PART = "xl/workbook.xml"
_CALC_CHAIN = "xl/calcChain.xml"
_CONTENT_TYPES = "[Content_Types].xml"


class WorkbookWriteError(RuntimeError):
    """The write could not be done safely. Nothing has been written."""


@dataclass(frozen=True)
class CellWrite:
    """One cell, resolved to the part that holds it.

    ``old`` is what the file carried before — the cached value for a plain cell,
    or the formula text for a formula cell — so a caller can report ``cell / before
    / after`` without re-opening anything. It is ``None`` when the cell did not
    exist at all, which is a legitimate state: PHPP sheets are sparse.
    """
    ref: str                 # "Verification!L14"
    sheet: str
    coord: str               # "L14"
    part: str                # "xl/worksheets/sheet2.xml"
    value: Any
    old: Any = None
    was_formula: bool = False
    created: bool = False    # the cell did not exist and was inserted


@dataclass
class WriteReport:
    """What the writer did, in enough detail to put in front of a certifier."""
    source: str = ""
    dest: str = ""
    written: list[CellWrite] = field(default_factory=list)
    refused: list[dict] = field(default_factory=list)
    parts_total: int = 0
    parts_copied: int = 0
    parts_rewritten: list[str] = field(default_factory=list)
    parts_dropped: list[str] = field(default_factory=list)
    full_calc_on_load: bool = False

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "dest": self.dest,
            "written": [
                {"ref": w.ref, "cell": w.coord, "sheet": w.sheet,
                 "before": w.old, "after": w.value, "created": w.created}
                for w in self.written
            ],
            "refused": list(self.refused),
            "parts_total": self.parts_total,
            "parts_copied": self.parts_copied,
            "parts_rewritten": list(self.parts_rewritten),
            "parts_dropped": list(self.parts_dropped),
            "full_calc_on_load": self.full_calc_on_load,
        }


# ── reference parsing ────────────────────────────────────────────────────────

_REF_RE = re.compile(r"^(?:'(?P<q>(?:[^']|'')+)'|(?P<p>[^'!]+))!(?P<coord>\$?[A-Z]{1,3}\$?\d{1,7})$")


def split_ref(ref: str) -> tuple[str, str]:
    """``"Verification!L14"`` -> ``("Verification", "L14")``.

    Handles the quoted form PHPP uses for sheets with spaces (``'Brief
    instructions'!A1``) and strips ``$`` anchors, which are a formula concern and
    never part of a cell's identity.
    """
    m = _REF_RE.match(ref.strip())
    if not m:
        raise WorkbookWriteError(
            f"{ref!r} is not a Sheet!Cell reference. A bare coordinate is "
            "ambiguous across 42 sheets, so this writer refuses to guess."
        )
    sheet = (m.group("q") or "").replace("''", "'") or m.group("p")
    return sheet.strip(), m.group("coord").replace("$", "")


_COORD_RE = re.compile(r"^([A-Z]{1,3})(\d{1,7})$")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _split_coord(coord: str) -> tuple[str, int, int]:
    m = _COORD_RE.match(coord)
    if not m:
        raise WorkbookWriteError(f"{coord!r} is not a cell coordinate")
    return m.group(1), _col_index(m.group(1)), int(m.group(2))


# ── the sheet-name -> part map ───────────────────────────────────────────────

_SHEET_RE = re.compile(r"<sheet\b[^>]*?name=\"(?P<name>[^\"]*)\"[^>]*?r:id=\"(?P<rid>[^\"]+)\"[^>]*/?>")
_SHEET_RE_ALT = re.compile(r"<sheet\b[^>]*?r:id=\"(?P<rid>[^\"]+)\"[^>]*?name=\"(?P<name>[^\"]*)\"[^>]*/?>")
_REL_RE = re.compile(r"<Relationship\b[^>]*/>")
_REL_ID = re.compile(r"Id=\"([^\"]+)\"")
_REL_TARGET = re.compile(r"Target=\"([^\"]+)\"")


def sheet_part_map(zf: zipfile.ZipFile) -> dict[str, str]:
    """``{"Verification": "xl/worksheets/sheet2.xml", ...}``.

    Resolved through ``r:id`` and ``xl/_rels/workbook.xml.rels`` rather than by
    assuming ``sheetId`` matches the file number. On the reference workbook they
    do NOT match — ``Climate`` is ``sheet9.xml``, ``Variants`` is ``sheet5.xml`` —
    and a writer that guessed would write into the wrong sheet silently, which is
    the worst failure this module could have.

    Attribute ORDER is not guaranteed by the format, so both orders are tried.
    """
    wb = zf.read(_WORKBOOK_PART).decode("utf-8")
    rels = zf.read("xl/_rels/workbook.xml.rels").decode("utf-8")

    rid_to_target: dict[str, str] = {}
    for m in _REL_RE.finditer(rels):
        tag = m.group(0)
        rid = _REL_ID.search(tag)
        tgt = _REL_TARGET.search(tag)
        if rid and tgt:
            rid_to_target[rid.group(1)] = tgt.group(1)

    out: dict[str, str] = {}
    seen_rids: set[str] = set()
    for rx in (_SHEET_RE, _SHEET_RE_ALT):
        for m in rx.finditer(wb):
            rid = m.group("rid")
            if rid in seen_rids:
                continue
            seen_rids.add(rid)
            target = rid_to_target.get(rid)
            if not target:
                continue
            out[_unescape(m.group("name"))] = _resolve_target(target)
    return out


def _resolve_target(target: str) -> str:
    """An OOXML relationship Target, resolved to a package part name.

    TWO FORMS ARE LEGAL AND THE FIRST VERSION HANDLED ONE.

    A Target is either RELATIVE to the source part's own directory
    (``worksheets/sheet1.xml``, from ``xl/_rels/workbook.xml.rels``) or ABSOLUTE
    from the package root (``/xl/worksheets/sheet1.xml``). The first version was
    ``target if target.startswith("xl/") else f"xl/{target.lstrip('/')}"``, which
    turns the absolute form into ``xl/xl/worksheets/sheet1.xml`` — a part that
    does not exist, so `sheet_part_map` returns names pointing at nothing and the
    whole artefact build fails on that workbook.

    It is not a hypothetical producer. Measured 2026-09-01: **openpyxl writes the
    absolute form** — every Target in a workbook it saved begins ``/xl/`` — and
    openpyxl is this platform's own evaluator. Any customer file that has been
    through a tool doing the same would have failed, and the reference workbook
    happens to use the relative form, which is why every test passed.

    Found by review, not by a customer.
    """
    t = target.strip()
    if t.startswith("/"):
        # Absolute from the package root: strip the leading slash and stop.
        return t.lstrip("/").replace("/./", "/")
    if t.startswith("xl/"):
        return t.replace("/./", "/")
    # Relative to `xl/`, the directory `xl/_rels/workbook.xml.rels` describes.
    return f"xl/{t}".replace("/./", "/")


def _unescape(s: str) -> str:
    return (s.replace("&lt;", "<").replace("&gt;", ">")
             .replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&"))


def _escape(s: str) -> str:
    # `&` first, or the entities we introduce get escaped again.
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# ── the cell edit, done on the part's TEXT ───────────────────────────────────
#
# TEXT, and not an XML parse-and-reserialise, deliberately. Re-serialising a
# 42-sheet PHPP worksheet through ElementTree rewrites namespace prefixes,
# attribute order and self-closing forms across the WHOLE part — so a change of
# one cell would produce a diff of the entire file, and "we changed only what we
# said we changed" would stop being checkable. The anchors below are exact
# (`<c r="L14"` inside `<row r="14"`), and the writer verifies its own edit
# afterwards by re-reading the cell it claims to have written.

def _cell_pattern(coord: str) -> re.Pattern:
    #  <c r="L14"/>            self-closing, empty cell
    #  <c r="L14" s="42"/>
    #  <c r="L14" s="42"><v>1</v></c>
    #  <c r="L14" t="s"><v>17</v></c>
    return re.compile(
        rf'<c\s+r="{re.escape(coord)}"(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</c>)',
        re.DOTALL,
    )


_ROW_OPEN_RE_TMPL = r'<row\b[^>]*?\br="{row}"[^>]*?(?:/>|>)'
_STYLE_RE = re.compile(r'\bs="(\d+)"')
_TYPE_RE = re.compile(r'\bt="([^"]+)"')
_F_RE = re.compile(r"<f\b[^>]*?(?:/>|>.*?</f>)", re.DOTALL)
_V_RE = re.compile(r"<v\b[^>]*?>(.*?)</v>", re.DOTALL)
_IS_RE = re.compile(r"<is\b.*?</is>", re.DOTALL)


def _render_cell(coord: str, value: Any, style: str | None) -> str:
    s = f' s="{style}"' if style else ""
    if isinstance(value, bool):
        return f'<c r="{coord}"{s} t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)):
        # `repr` for a float, not `str(round(...))`: the caller's number is the
        # number, and silently shortening an input is how a 0.6 n50 target becomes
        # a different building.
        return f'<c r="{coord}"{s}><v>{value!r}</v></c>' if isinstance(value, float) \
            else f'<c r="{coord}"{s}><v>{value}</v></c>'
    text = _escape(str(value))
    # `xml:space="preserve"` because a lever value can legitimately be a component
    # name with a trailing space, and losing it means the workbook's own data
    # validation stops matching.
    return (f'<c r="{coord}"{s} t="inlineStr"><is>'
            f'<t xml:space="preserve">{text}</t></is></c>')


def _apply_one(xml: str, coord: str, value: Any, *,
               allow_formula_overwrite: bool,
               strings: list[str] | None = None) -> tuple[str, CellWrite | None, dict | None]:
    """Return (new_xml, write, refusal). Exactly one of write/refusal is None."""
    col_letters, col_i, row_i = _split_coord(coord)

    m = _cell_pattern(coord).search(xml)
    if m:
        attrs = m.group("attrs") or ""
        body = m.group("body") or ""
        fm = _F_RE.search(body)
        if fm and not allow_formula_overwrite:
            return xml, None, {
                "cell": coord,
                "code": "IS_A_FORMULA",
                "formula": fm.group(0)[:200],
                "reason": (
                    "This cell holds a formula, so writing a value into it would "
                    "replace a derivation the workbook makes for itself. That is the "
                    "silent-corruption shape this platform refuses: the file would "
                    "still open, still recalculate, and quietly be a different "
                    "building. Write the input this formula reads instead."
                ),
            }
        style = None
        sm = _STYLE_RE.search(attrs)
        if sm:
            style = sm.group(1)
        tm = _TYPE_RE.search(attrs)
        vm = _V_RE.search(body)
        old: Any = None
        if fm:
            old = fm.group(0)
        elif vm:
            raw = vm.group(1)
            kind = tm.group(1) if tm else None
            if kind == "s":
                # An INDEX, not text. Resolve it, or the provenance line reads
                # "before: 16659" and means nothing to the person checking it.
                old = _resolve_shared(raw, strings)
            elif kind in ("str", "inlineStr"):
                old = _unescape(raw)
            else:
                old = _num(raw)
        elif _IS_RE.search(body):
            tmatch = re.search(r"<t\b[^>]*>(.*?)</t>", body, re.DOTALL)
            old = _unescape(tmatch.group(1)) if tmatch else None
        new_cell = _render_cell(coord, value, style)
        out = xml[:m.start()] + new_cell + xml[m.end():]
        return out, CellWrite("", "", coord, "", value, old, bool(fm), False), None

    # The cell is absent. Insert it, in column order, inside its row — creating
    # the row if the sheet is sparse there, which PHPP sheets very often are.
    return _insert(xml, coord, col_i, row_i, value)


def _resolve_shared(raw: str, strings: list[str] | None) -> Any:
    """A ``t="s"`` index resolved to its text, or the raw index if it cannot be.

    Falls back to the index rather than to ``None``: "we could not resolve this"
    and "the cell was empty" are different facts, and a provenance line must not
    conflate them.
    """
    try:
        i = int(raw)
    except (TypeError, ValueError):
        return raw
    if strings and 0 <= i < len(strings):
        return strings[i]
    return i


def _num(raw: str) -> Any:
    try:
        f = float(raw)
        return int(f) if f.is_integer() and "." not in raw and "e" not in raw.lower() else f
    except (TypeError, ValueError):
        return raw


_ROW_ANY_RE = re.compile(r'<row\b[^>]*?\br="(\d+)"[^>]*?(?:/>|>)')


def _insert(xml: str, coord: str, col_i: int, row_i: int,
            value: Any) -> tuple[str, CellWrite | None, dict | None]:
    """Insert a cell that does not exist, keeping document order intact."""
    new_cell = _render_cell(coord, value, None)

    row_open = re.search(_ROW_OPEN_RE_TMPL.format(row=row_i), xml)
    if row_open:
        if row_open.group(0).endswith("/>"):
            # An empty self-closing row: open it up and put the cell inside.
            opened = row_open.group(0)[:-2] + ">"
            out = (xml[:row_open.start()] + opened + new_cell + "</row>"
                   + xml[row_open.end():])
            return out, CellWrite("", "", coord, "", value, None, False, True), None
        row_end = xml.find("</row>", row_open.end())
        if row_end == -1:
            return xml, None, {"cell": coord, "code": "MALFORMED_ROW",
                               "reason": f"row {row_i} has no closing tag"}
        segment = xml[row_open.end():row_end]
        at = len(segment)
        for m in re.finditer(r'<c\s+r="([A-Z]{1,3})(\d{1,7})"', segment):
            if _col_index(m.group(1)) > col_i:
                at = m.start()
                break
        out = (xml[:row_open.end()] + segment[:at] + new_cell + segment[at:]
               + xml[row_end:])
        return out, CellWrite("", "", coord, "", value, None, False, True), None

    # No such row anywhere: insert a whole row, in row order, inside <sheetData>.
    sd = re.search(r"<sheetData\b[^>]*?(?:/>|>)", xml)
    if not sd:
        return xml, None, {"cell": coord, "code": "NO_SHEETDATA",
                           "reason": "the worksheet part has no <sheetData>"}
    new_row = f'<row r="{row_i}">{new_cell}</row>'
    if sd.group(0).endswith("/>"):
        out = (xml[:sd.start()] + "<sheetData>" + new_row + "</sheetData>"
               + xml[sd.end():])
        return out, CellWrite("", "", coord, "", value, None, False, True), None
    end = xml.find("</sheetData>", sd.end())
    if end == -1:
        return xml, None, {"cell": coord, "code": "NO_SHEETDATA",
                           "reason": "<sheetData> has no closing tag"}
    segment = xml[sd.end():end]
    at = len(segment)
    for m in _ROW_ANY_RE.finditer(segment):
        if int(m.group(1)) > row_i:
            at = m.start()
            break
    out = xml[:sd.end()] + segment[:at] + new_row + segment[at:] + xml[end:]
    return out, CellWrite("", "", coord, "", value, None, False, True), None


# ── the shared string table, read but never written ──────────────────────────
#
# A cell with ``t="s"`` stores an INDEX into ``xl/sharedStrings.xml``, not text.
# The first version of this module reported that index as the cell's previous
# value, so an artefact's provenance line read::
#
#     Variants!G842   before: 16659   after: "BODYE certified unit XYZ"
#
# which tells a certifier nothing and looks like a bug in our arithmetic. The
# table is read here purely to resolve the BEFORE value into what a human saw in
# the cell. Nothing is ever written back to it — see the module docstring on why
# a new string goes in as an ``inlineStr`` instead.

_SI_RE = re.compile(r"<si\b[^>]*?(?:/>|>(.*?)</si>)", re.DOTALL)
_T_RE = re.compile(r"<t\b[^>]*?>(.*?)</t>", re.DOTALL)


def shared_strings(zf: zipfile.ZipFile) -> list[str]:
    """The shared string table as a list, or ``[]`` when the part is absent.

    Concatenates the ``<t>`` runs inside each ``<si>``: a cell whose text carries
    mixed formatting is stored as several runs, and reporting only the first would
    silently truncate a component name at its first bold character.
    """
    try:
        xml = zf.read("xl/sharedStrings.xml").decode("utf-8")
    except KeyError:
        return []
    out: list[str] = []
    for m in _SI_RE.finditer(xml):
        body = m.group(1) or ""
        out.append(_unescape("".join(_T_RE.findall(body))))
    return out


# ── merged ranges: the write that disappears ─────────────────────────────────
#
# FOUND BY MEASURING, NOT BY READING THE SPEC. The first real run of this module
# wrote `0.4` into `Verification!L14`, reported success, and its own verification
# passed — the cell was in the file, in the right row, in column order, with the
# original style. openpyxl's STREAMING reader agreed: `L14 -> 0.4`. openpyxl's
# normal reader said `None`.
#
# `L14` is inside the merged range `K14:N14`, whose anchor is `K14`. In OOXML a
# merged range keeps content ONLY in its top-left cell; every other cell in the
# range is required to be blank, and both Excel and LibreOffice ignore whatever
# is there. So the value was written, stored, and would never have been shown or
# calculated with. A silently lost write.
#
# That is the exact failure class this platform refuses elsewhere — the one that
# made `ventilation_hr_efficiency` return `+25.5 kWh/(m2a)` as a `verified`
# recalculation. The workbook has 46 merged ranges on the Verification sheet
# alone.
#
# We REFUSE and name the anchor rather than silently redirecting to it: the
# caller asked for L14, and writing K14 instead would be a different cell than
# the one they named. Naming the anchor is the constructive half, and it is the
# same shape as `not_an_input` refusing `window_uw` while naming
# `glazing_component`.

_MERGE_BLOCK_RE = re.compile(r"<mergeCells\b.*?</mergeCells>", re.DOTALL)
_MERGE_REF_RE = re.compile(r'<mergeCell\b[^>]*?ref="([^"]+)"')


def merged_ranges(sheet_xml: str) -> list[tuple[str, int, int, int, int]]:
    """``[(anchor, col_from, row_from, col_to, row_to), ...]`` for one worksheet part."""
    block = _MERGE_BLOCK_RE.search(sheet_xml)
    if not block:
        return []
    out: list[tuple[str, int, int, int, int]] = []
    for ref in _MERGE_REF_RE.findall(block.group(0)):
        if ":" not in ref:
            continue
        a, b = ref.split(":", 1)
        try:
            _, ca, ra = _split_coord(a.replace("$", ""))
            _, cb, rb = _split_coord(b.replace("$", ""))
        except WorkbookWriteError:
            continue
        out.append((a.replace("$", ""), min(ca, cb), min(ra, rb), max(ca, cb), max(ra, rb)))
    return out


def merge_anchor_for(coord: str, ranges: Iterable[tuple[str, int, int, int, int]]) -> str | None:
    """The anchor of the merged range holding ``coord``, or ``None``.

    Returns ``None`` when ``coord`` IS the anchor — writing the top-left cell of a
    merged range is completely normal and is how PHPP's own labelled inputs work.
    """
    _, col, row = _split_coord(coord)
    for anchor, c0, r0, c1, r1 in ranges:
        if c0 <= col <= c1 and r0 <= row <= r1:
            return None if anchor == coord else anchor
    return None


# ── fullCalcOnLoad ───────────────────────────────────────────────────────────

_CALCPR_RE = re.compile(r"<calcPr\b[^>]*?/>|<calcPr\b[^>]*?>.*?</calcPr>", re.DOTALL)


def _force_full_calc(workbook_xml: str) -> tuple[str, bool]:
    """Set ``fullCalcOnLoad="1"`` on ``<calcPr>``, adding the element if absent.

    This is the half that makes writing only INPUTS correct. Every other cell in
    the artefact still carries the value Excel cached before the change; without
    this flag a reader would open the file and see the old numbers beside the new
    input, which is a worse lie than showing nothing.

    The reference workbook carries ``<calcPr calcId="191029"
    calcMode="autoNoTable"/>``. ``calcMode`` is left exactly as it was: it is the
    customer's setting, and ``fullCalcOnLoad`` already forces the one calculation
    that matters.
    """
    m = _CALCPR_RE.search(workbook_xml)
    if m:
        tag = m.group(0)
        if "fullCalcOnLoad" in tag:
            tag = re.sub(r'fullCalcOnLoad="[^"]*"', 'fullCalcOnLoad="1"', tag)
        elif tag.endswith("/>"):
            tag = tag[:-2].rstrip() + ' fullCalcOnLoad="1"/>'
        else:
            head_end = tag.find(">")
            tag = tag[:head_end] + ' fullCalcOnLoad="1"' + tag[head_end:]
        return workbook_xml[:m.start()] + tag + workbook_xml[m.end():], True

    ins = re.search(r"</workbook>", workbook_xml)
    if not ins:
        return workbook_xml, False
    return (workbook_xml[:ins.start()] + '<calcPr fullCalcOnLoad="1"/>'
            + workbook_xml[ins.start():]), True


_CT_CALCCHAIN_RE = re.compile(
    r'<Override\b[^>]*PartName="/xl/calcChain\.xml"[^>]*/>')


# ── the public entry point ───────────────────────────────────────────────────

def write_cells(source: str | Path, dest: str | Path, changes: dict[str, Any], *,
                allow_formula_overwrite: bool = False,
                drop_calc_chain: bool = True) -> WriteReport:
    """Write ``changes`` into a copy of ``source`` at ``dest``, preserving the rest.

    ``changes`` is ``{"Sheet!A1": value}``. Values may be int, float, str or bool.

    Every part that is not a modified worksheet, not ``xl/workbook.xml`` and not
    the calc chain is copied byte for byte at its ORIGINAL compression type — the
    reference workbook stores its ``xl/media`` images uncompressed and re-deflating
    them would change the file for no reason.

    Raises :class:`WorkbookWriteError` before writing anything if a reference names
    a sheet the workbook does not have. Refusals that concern a single cell (a
    formula cell, a malformed row) do NOT abort: the other cells are written and
    the refusal is on the report, which is the same shape ``evaluate_change``
    already uses for ``not_writable``.
    """
    source, dest = Path(source), Path(dest)
    if not source.is_file():
        raise WorkbookWriteError(f"no such workbook: {source}")
    if not changes:
        raise WorkbookWriteError(
            "nothing to write. An artefact identical to the source is not an "
            "artefact — it is the source, and calling it 'improved' would be false."
        )

    report = WriteReport(source=str(source), dest=str(dest))

    with zipfile.ZipFile(source) as zin:
        parts = sheet_part_map(zin)
        by_part: dict[str, list[tuple[str, str, Any]]] = {}
        unknown: list[str] = []
        for ref, value in changes.items():
            sheet, coord = split_ref(ref)
            part = parts.get(sheet)
            if part is None:
                unknown.append(f"{ref} (no sheet named {sheet!r})")
                continue
            by_part.setdefault(part, []).append((ref, coord, value))
        if unknown:
            raise WorkbookWriteError(
                "these references name sheets this workbook does not have: "
                + "; ".join(sorted(unknown))
                + f". The workbook has {len(parts)} sheets."
            )

        strings = shared_strings(zin)
        infos = zin.infolist()
        report.parts_total = len(infos)
        rewritten: dict[str, bytes] = {}

        for part, targets in by_part.items():
            try:
                xml = zin.read(part).decode("utf-8")
            except KeyError as exc:  # pragma: no cover — sheet_part_map resolved it
                raise WorkbookWriteError(f"missing worksheet part {part}") from exc
            sheet_name = next(n for n, p in parts.items() if p == part)
            merges = merged_ranges(xml)
            for ref, coord, value in targets:
                anchor = merge_anchor_for(coord, merges)
                if anchor is not None:
                    report.refused.append({
                        "ref": ref, "cell": coord, "code": "MERGED_CONTINUATION",
                        "anchor": f"{sheet_name}!{anchor}",
                        "reason": (
                            f"{coord} is inside a merged range whose top-left cell is "
                            f"{anchor}. A merged range holds content only in its anchor, "
                            "so a value written here would be stored in the file and then "
                            "ignored by both Excel and LibreOffice — present on disk, "
                            f"absent from the building. Write {anchor} instead."
                        ),
                    })
                    continue
                xml, write, refusal = _apply_one(
                    xml, coord, value,
                    allow_formula_overwrite=allow_formula_overwrite,
                    strings=strings)
                if refusal is not None:
                    refusal["ref"] = ref
                    report.refused.append(refusal)
                    continue
                assert write is not None
                report.written.append(CellWrite(
                    ref=ref, sheet=sheet_name, coord=coord, part=part,
                    value=value, old=write.old, was_formula=write.was_formula,
                    created=write.created))
            rewritten[part] = xml.encode("utf-8")

        wb_xml = zin.read(_WORKBOOK_PART).decode("utf-8")
        wb_xml, forced = _force_full_calc(wb_xml)
        report.full_calc_on_load = forced
        rewritten[_WORKBOOK_PART] = wb_xml.encode("utf-8")

        drop: set[str] = set()
        if drop_calc_chain and _CALC_CHAIN in zin.namelist():
            drop.add(_CALC_CHAIN)
            ct = zin.read(_CONTENT_TYPES).decode("utf-8")
            new_ct, n = _CT_CALCCHAIN_RE.subn("", ct)
            if n:
                rewritten[_CONTENT_TYPES] = new_ct.encode("utf-8")

        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".partial")
        try:
            with zipfile.ZipFile(tmp, "w") as zout:
                for info in infos:
                    if info.filename in drop:
                        report.parts_dropped.append(info.filename)
                        continue
                    if info.filename in rewritten:
                        # Deflate the parts we authored; their original compression
                        # is irrelevant because the bytes are ours now.
                        zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                        zi.compress_type = zipfile.ZIP_DEFLATED
                        zi.external_attr = info.external_attr
                        zout.writestr(zi, rewritten[info.filename])
                        report.parts_rewritten.append(info.filename)
                    else:
                        # Byte for byte, at the ORIGINAL compression. `xl/media`
                        # is stored (compress_type 0) in the reference workbook.
                        zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                        zi.compress_type = info.compress_type
                        zi.external_attr = info.external_attr
                        zi.internal_attr = info.internal_attr
                        zi.create_system = info.create_system
                        zout.writestr(zi, zin.read(info.filename))
                        report.parts_copied += 1
            shutil.move(str(tmp), str(dest))
        finally:
            Path(tmp).unlink(missing_ok=True)

    _verify(dest, report)
    return report


def _verify(dest: Path, report: WriteReport) -> None:
    """Re-open what we just wrote and check we wrote what we said.

    A writer that reports success without reading its own output is a promise
    nobody checks, and this repository has a file full of those. Cheap: one zip
    open and one regex per written cell.
    """
    with zipfile.ZipFile(dest) as z:
        names = set(z.namelist())
        expected = report.parts_total - len(report.parts_dropped)
        if len(names) != expected:
            raise WorkbookWriteError(
                f"wrote {len(names)} parts, expected {expected} — the artefact is "
                "not a faithful copy and has been rejected rather than delivered")
        by_part: dict[str, list[CellWrite]] = {}
        for w in report.written:
            by_part.setdefault(w.part, []).append(w)
        for part, writes in by_part.items():
            xml = z.read(part).decode("utf-8")
            for w in writes:
                m = _cell_pattern(w.coord).search(xml)
                if not m:
                    raise WorkbookWriteError(
                        f"{w.ref} is absent from the file we just wrote")
                body = m.group("body") or ""
                if _F_RE.search(body):
                    raise WorkbookWriteError(
                        f"{w.ref} still carries a formula after being written")
