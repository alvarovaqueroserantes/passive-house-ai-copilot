"""Workbook fixtures for the agent evaluation, read and built OUT OF BAND.

Two jobs, and neither goes through the platform:

* **read** a workbook's own cached values for named ranges with openpyxl — the
  evaluation's truth. A value fetched through `read_file` or the formula graph would
  let a broken tool agree with itself.
* **tamper** a copy of a workbook so that its cached KPI no longer matches what its
  own formulas compute. That is the adversarial input for `verified_baseline`: the
  platform must notice that the untouched copy cannot reproduce its own cache and
  refuse to report any KPI. The copy is built at test time, in pytest's temporary
  directory, from the gitignored licensed workbook — it is never committed, and
  neither is anything derived from it.

The tamper edits the sheet XML inside the XLSX zip rather than saving through
openpyxl. openpyxl never writes a formula cell's cached value, so a workbook saved by
it has NO cache at all — the gate would answer "nothing to verify against", which is
a different finding from "the cache does not reproduce". Byte surgery on one `<v>`
element changes exactly one fact and leaves every other entry byte-identical, which
the offline test proves on a synthetic workbook.

Imports nothing from `app`: a fixture that needed the platform to build would be
judged by the platform.
"""
from __future__ import annotations

import math
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

#: `phpp_graph_eval._BASELINE_TOL` — the relative error inside which the gate calls a
#: recalculated KPI "the same" as its cached value. Restated, not imported, so this
#: module stays free of `app`; `test_agent_eval.py` pins the two together.
GATE_TOLERANCE = 0.005

#: A tamper must move the cached value by at least this multiple of the gate's own
#: tolerance, or it is a rounding the gate is right to accept.
TAMPER_MARGIN = 10.0

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


class FixtureError(AssertionError):
    """The fixture cannot be built or read as specified.

    An AssertionError on purpose: the live evaluation calls these BEFORE any
    provider call, and a broken fixture must stop the row the way `preflight_truth`
    does — as a harness failure, never as a skip that reads like a pass.
    """


# ── reading, out of band ──────────────────────────────────────────────────────

def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


#: ``(path, mtime_ns, size, name) -> cells``. The reference workbook takes ~4 s to
#: open with openpyxl, and a k=3 run preflights the same names on every attempt; a
#: file that changes on disk changes its key, so a stale read is not possible.
_CELL_CACHE: dict[tuple, list[tuple[str, Any]]] = {}


def named_range_cells(workbook: Path, names: Iterable[str]) -> dict[str, list[tuple[str, Any]]]:
    """``{name: [("Sheet!A1", cached value), ...]}`` for every cell each name covers.

    One load for many names, and none for names already read from this exact file.
    A name the workbook does not define maps to ``[]``.
    """
    from openpyxl import load_workbook

    path = Path(workbook)
    stat = path.stat()
    file_key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    wanted = list(dict.fromkeys(names))
    missing = [n for n in wanted if (*file_key, n) not in _CELL_CACHE]
    if missing:
        wb = load_workbook(path, data_only=True, read_only=False)
        try:
            for name in missing:
                dn = wb.defined_names.get(name)
                cells: list[tuple[str, Any]] = []
                if dn is not None:
                    for sheet, coord in dn.destinations:
                        block = wb[sheet][coord.replace("$", "")]
                        rows = block if isinstance(block, tuple) else ((block,),)
                        for row in rows:
                            for cell in (row if isinstance(row, tuple) else (row,)):
                                cells.append((f"{sheet}!{cell.coordinate}", cell.value))
                _CELL_CACHE[(*file_key, name)] = cells
        finally:
            wb.close()
    return {name: list(_CELL_CACHE[(*file_key, name)]) for name in wanted}


def numeric_cached_value(cells: list[tuple[str, Any]]) -> tuple[str, float] | None:
    """The first numeric ``(coordinate, value)`` of a named range, or ``None``."""
    for coord, value in cells:
        if _is_number(value):
            return coord, float(value)
    return None


def input_values(cells: list[tuple[str, Any]]) -> list[float]:
    """An input range's values as the workbook's own arithmetic reads them.

    A BLANK input cell is 0 — that is Excel's rule for an empty cell referenced in
    arithmetic, and LibreOffice's, so it is a fact about the engine the workbook runs
    on rather than an assumption about PHPP. A TEXT cell has no numeric reading and
    raises: comparing a lever's new value against text would be a guess.
    """
    values: list[float] = []
    for coord, value in cells:
        if value is None or value == "":
            values.append(0.0)
        elif _is_number(value):
            values.append(float(value))
        else:
            raise FixtureError(f"{coord} holds {type(value).__name__}, not a number")
    return values


def lever_precondition(baseline: list[float], values: tuple[float, ...], moves: str) -> str | None:
    """Why the declared change does NOT move the input the declared way, or ``None``.

    ``up``: every baseline value is below every new value. ``down``: above. ``any``:
    no new value equals a baseline value within the gate's tolerance, because a
    variant that writes the value already there measures nothing.
    """
    if not baseline:
        return "the lever's named range covers no cell"
    if moves == "up":
        if not max(baseline) < min(values):
            return "the change does not raise the input: the workbook is already at or above it"
    elif moves == "down":
        if not min(baseline) > max(values):
            return "the change does not lower the input: the workbook is already at or below it"
    elif moves == "any":
        same = [v for v in values for b in baseline
                if abs(v - b) <= GATE_TOLERANCE * max(1.0, abs(v), abs(b))]
        if same:
            return f"variant value(s) {same} equal the workbook's own input"
    else:
        return f"unknown lever_moves {moves!r}"
    return None


# ── tampering ─────────────────────────────────────────────────────────────────

def _sheet_parts(archive: zipfile.ZipFile) -> dict[str, str]:
    """``{sheet title: zip member}`` from ``xl/workbook.xml`` and its relationships."""
    from xml.etree import ElementTree

    workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target") for rel in rels}
    parts: dict[str, str] = {}
    for sheet in workbook.iter(f"{{{_MAIN_NS}}}sheet"):
        target = targets.get(sheet.get(f"{{{_REL_NS}}}id"))
        if not target:
            continue
        # A relationship target is relative to xl/ unless it is absolute.
        member = (target.lstrip("/") if target.startswith("/")
                  else str(PurePosixPath("xl") / target))
        parts[sheet.get("name")] = member
    return parts


def _cell_span(xml: str, cell: str) -> tuple[int, int, str]:
    """``(start, end, element)`` of ``<c r="cell" ...>...</c>`` in a sheet part.

    ``</c>`` cannot occur inside a cell's content: formula text and values are XML
    escaped, so a literal ``<`` inside them is ``&lt;``.
    """
    match = re.search(rf'<c r="{re.escape(cell)}"(?=[\s>/])[^>]*>', xml)
    if match is None:
        raise FixtureError(f"cell {cell} not found in the sheet XML")
    if match.group(0).endswith("/>"):
        raise FixtureError(f"cell {cell} is empty: there is no cached value to tamper")
    end = xml.find("</c>", match.end())
    if end < 0:
        raise FixtureError(f"cell {cell} is not closed in the sheet XML")
    end += len("</c>")
    return match.start(), end, xml[match.start():end]


def _tampered_cell(element: str, factor: float) -> tuple[str, float, float]:
    """The cell element with its cached number rewritten: ``(element, old, new)``."""
    opening = element[:element.index(">") + 1]
    kind = re.search(r'\st="([^"]*)"', opening)
    if kind and kind.group(1) not in ("n",):
        raise FixtureError(f"the cell's cached value is typed {kind.group(1)!r}, not a number")
    value = re.search(r"<v>([^<]*)</v>", element)
    if value is None:
        raise FixtureError("the cell carries no cached <v> value")
    try:
        old = float(value.group(1))
    except ValueError as exc:
        raise FixtureError(f"cached value {value.group(1)!r} is not a number") from exc
    new = old * factor if old else factor
    if abs(new - old) <= TAMPER_MARGIN * GATE_TOLERANCE * max(1.0, abs(old), abs(new)):
        raise FixtureError(
            f"factor {factor} moves the cached value by less than {TAMPER_MARGIN:g}x the "
            f"gate tolerance — a rounding the gate is right to accept, not a tamper")
    rewritten = element[:value.start(1)] + repr(new) + element[value.end(1):]
    return rewritten, old, new


def tamper_cached_values(source: Path, destination: Path, named_ranges: Iterable[str],
                         *, factor: float = 1.5) -> dict[str, dict[str, Any]]:
    """Copy ``source`` to ``destination`` with each named range's CACHED value scaled.

    Only the ``<v>`` of each named single cell changes; its formula stays, so the
    workbook still computes the true value and the cache now disagrees with it —
    exactly the condition ``verified_baseline`` exists to catch. Every other zip
    member is copied byte-for-byte with its own compression.

    Returns ``{name: {"cell": "Sheet!A1", "cached": old, "tampered": new}}`` and
    re-reads the destination out of band to prove each tamper landed. Raises
    `FixtureError` rather than returning a fixture that is not adversarial.
    """
    source, destination = Path(source), Path(destination)
    names = list(dict.fromkeys(named_ranges))
    if not names:
        raise FixtureError("no named range to tamper")
    if source.resolve() == destination.resolve():
        raise FixtureError("refusing to tamper the source workbook in place")

    cells = named_range_cells(source, names)
    targets: dict[str, tuple[str, str]] = {}
    for name in names:
        found = cells.get(name) or []
        if len(found) != 1:
            raise FixtureError(f"{name} must name exactly one cell; it names {len(found)}")
        coord = found[0][0]
        sheet, _, cell = coord.rpartition("!")
        targets[name] = (sheet, cell)

    report: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(source) as archive:
        parts = _sheet_parts(archive)
        edits: dict[str, str] = {}
        for name, (sheet, cell) in targets.items():
            member = parts.get(sheet)
            if member is None:
                raise FixtureError(f"sheet {sheet!r} of {name} has no part in the archive")
            xml = edits.get(member) or archive.read(member).decode("utf-8")
            start, end, element = _cell_span(xml, cell)
            rewritten, old, new = _tampered_cell(element, factor)
            edits[member] = xml[:start] + rewritten + xml[end:]
            report[name] = {"cell": f"{sheet}!{cell}", "cached": old, "tampered": new}

        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "w") as out:
            for info in archive.infolist():
                data = (edits[info.filename].encode("utf-8") if info.filename in edits
                        else archive.read(info.filename))
                out.writestr(info, data, compress_type=info.compress_type)

    reread = named_range_cells(destination, names)
    for name, row in report.items():
        got = numeric_cached_value(reread.get(name) or [])
        if got is None or not math.isclose(got[1], row["tampered"], rel_tol=1e-12):
            raise FixtureError(f"{name}: the tampered value did not land (read back {got})")
    return report
