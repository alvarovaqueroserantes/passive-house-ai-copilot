"""The improved workbook, as a file the customer can open.

WHAT THIS IS, AND WHAT IT IS NOT
================================

The platform has been producing a modified workbook on every ``evaluate_change``
since the rebuild: ``phpp_graph_eval`` copies the customer's file, applies the
lever with openpyxl, saves, and hands it to LibreOffice. Measured 2026-09-01,
six of those files sat on this machine at 8.81 MB each, 69 minutes old, waiting
for a six-hour reaper.

**That file is not deliverable and this module exists because of it.** The
openpyxl round trip drops 321 of 551 zip parts — every chart, every drawing, the
print settings, the images. Handing a PHPP consultant a workbook with no charts,
called "your file, improved", is a defect discovered in front of their client.

So there are two write paths on purpose, and they must never be confused:

* the EVALUATOR'S, which exists to be recalculated by LibreOffice and whose
  fidelity requirement is arithmetic;
* THIS one, which exists to be opened by a person and whose fidelity requirement
  is the file.

HOW IT DERIVES THE WRITES, AND WHY NOT FROM THE LEVERS
------------------------------------------------------

The obvious implementation is to resolve the levers again here. It is the wrong
one: the lever path is ~600 lines across nine ``_write_*`` helpers, it is the most
safety-critical code in the platform, and a second implementation of it would
agree on the easy levers and disagree on exactly the ones that already needed a
fix — ``ventilation_hr_efficiency`` writing into a text-valued named range,
``wall_u`` solving a thickness, the four-slot component write with a breaking
slot in it.

``write_details`` cannot be used either: it is ``{lever: "human sentence"}``, not
cell/value pairs.

So this DIFFS. The evaluator's copy is authoritative about WHAT changed — it was
produced by the real write path — and the diff over the two openpyxl workbooks
yields exactly ``{"Sheet!A1": value}``. Those writes are then applied to the
ORIGINAL bytes surgically. The deliverable therefore cannot drift from the
measurement: if the write path changes, the diff changes with it, and there is no
second copy of the lever logic to forget to update.

Formula cells are excluded from the diff, and that is not an optimisation. PHPP
recalculates its own formulas from the inputs; writing a derived value back would
hand the customer a workbook whose numbers were ours rather than theirs. The
surgical writer refuses a formula cell anyway — this is the belt, and that is the
braces.

THE RULE THAT MAKES IT TRUSTWORTHY
----------------------------------

**An artefact is only produced from a VERIFIED recalculation.** If
``verified_baseline`` failed, the platform refuses to report a KPI; a file is a
stronger claim than a number, so it refuses that too. The caller passes the
verification status and this module will not build without it.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger(__name__)

__all__ = ["ArtefactError", "changed_input_cells", "build_workbook_artefact"]

#: How many changed cells are plausible for a change set. A lever writes one cell,
#: or four slots for a component; a whole climate dataset swap writes a column.
#: Far beyond that means the diff has found something other than our own writes —
#: a different workbook, a corrupted copy — and building a file from it would hand
#: the customer a mystery. Refuse rather than guess.
MAX_CHANGED_CELLS = 500

#: How many artefact builds may run at once, across the whole process.
#:
#: ONE, and the number is a measurement rather than caution. A build opens TWO
#: full openpyxl workbooks to diff them and then rewrites a 551-part zip:
#: `changed_input_cells` alone was measured at ~2.5 GB RSS on the reference
#: workbook, and production is a 4 vCPU / 8 GB VPS that sits at ~4.0 GiB at rest
#: with one compiled session open. One build fits with ~1.3 GiB of headroom; two
#: do not, and an OOM-kill takes the whole backend down — every other owner's
#: in-flight turn with it.
#:
#: The platform already caps its other expensive path for exactly this reason
#: (`PLATFORM_PHPP_MAX_SESSIONS=1` in production, after a 2 GB container was measured
#: `OOMKilled` compiling a workbook). This is the same rule for the path that
#: costs nearly as much.
#:
#: A BLOCKING semaphore, not a rejection: the reader clicked a button that says it
#: takes a moment, and waiting is the honest behaviour. `ARTEFACT_BUILD_TIMEOUT_S`
#: bounds the wait so a stuck build cannot hold a request forever.
ARTEFACT_MAX_CONCURRENCY = int(os.environ.get("PLATFORM_ARTEFACT_MAX_CONCURRENCY") or 1)
ARTEFACT_BUILD_TIMEOUT_S = float(os.environ.get("PLATFORM_ARTEFACT_TIMEOUT_S") or 300)

_BUILD_GATE = threading.BoundedSemaphore(max(1, ARTEFACT_MAX_CONCURRENCY))


class ArtefactError(RuntimeError):
    """The artefact could not be built. Nothing was written."""


def changed_input_cells(original: str | Path, modified: str | Path) -> dict[str, Any]:
    """``{"Sheet!A1": value}`` for every non-formula cell that differs.

    Reads both books with ``data_only=False``, so a cell holding a formula is an
    ``ArrayFormula``/``str`` beginning ``=`` and is skipped: PHPP derives those
    itself and the customer's own formulas are what we are handing back.

    Sheets are matched BY NAME, and a name present in one book and not the other
    is a refusal rather than a skip — that state means the two files are not the
    same workbook, and quietly diffing the intersection would produce an artefact
    missing whatever lived on the sheet nobody compared.
    """
    import openpyxl

    a = openpyxl.load_workbook(original, data_only=False, keep_vba=False)
    try:
        b = openpyxl.load_workbook(modified, data_only=False, keep_vba=False)
    except Exception:
        a.close()
        raise
    try:
        if set(a.sheetnames) != set(b.sheetnames):
            raise ArtefactError(
                "the two workbooks do not have the same sheets, so they are not "
                "the same workbook and a diff between them would be meaningless")

        out: dict[str, Any] = {}
        for name in a.sheetnames:
            wa, wb_ = a[name], b[name]
            for row in wb_.iter_rows():
                for cell in row:
                    new = cell.value
                    if _is_formula(new):
                        continue
                    old = wa.cell(row=cell.row, column=cell.column).value
                    if _is_formula(old):
                        # The evaluator replaced a formula with a literal. That is
                        # its business — it is about to be recalculated — but it is
                        # not something to write into the customer's file.
                        continue
                    if _same(old, new):
                        continue
                    out[f"{name}!{cell.coordinate}"] = new
                    if len(out) > MAX_CHANGED_CELLS:
                        raise ArtefactError(
                            f"more than {MAX_CHANGED_CELLS} cells differ between the "
                            "workbook and its evaluated copy. A change set writes one "
                            "cell per lever, or four slots for a component — this is "
                            "not our own writes, and a file built from it would be a "
                            "mystery rather than an artefact")
        return out
    finally:
        a.close()
        b.close()


def _same(old: Any, new: Any) -> bool:
    """Is this a real change, or the round trip talking?

    MEASURED, and the numbers are why this function exists. A plain openpyxl
    load-and-save of the reference workbook with TWO cells changed produced
    **9,764 differing cells**, of which two were the change:

        8,082   str -> None      the original holds `''`, the copy holds `None`
        1,682   float -> float   30.562706289131157 -> 30.56270628913116
        1,993   ArrayFormula     object identity, skipped as a formula anyway
            1   DataTableFormula
            1   int -> int

    An empty string and an empty cell are the same empty cell, written two ways.
    A float differing in its seventeenth significant digit is the same number,
    serialised two ways — Excel writes more digits than a double needs and
    openpyxl writes the shortest round-tripping form.

    Neither is anything the customer asked for, and writing 9,764 cells into their
    workbook to deliver two would be a worse artefact than not delivering one.
    With this filter the same diff yields exactly `Variants!G376` and
    `Variants!G377` — the two cells that were written.

    `rel_tol=1e-9` is far below any real lever: the tightest change in the
    vocabulary is a lambda in the third decimal, and n50 targets move by 0.1. A
    change this filter could hide is a change no measurement would show either.
    """
    # BOOLS FIRST, and before the equality shortcut, because `True == 1` and
    # `False == 0` are both True in Python. A checkbox lever writing `True` into a
    # cell that held `0` would otherwise be filtered out as "no change" — the
    # value would be measured and then silently left out of the customer's file.
    # Found by a test written for a case I did not expect to matter.
    if isinstance(old, bool) != isinstance(new, bool):
        return False
    if old == new:
        return True
    # "" and None are one state: an empty cell.
    if (old is None or old == "") and (new is None or new == ""):
        return True
    if (isinstance(old, (int, float)) and isinstance(new, (int, float))
            and not isinstance(old, bool) and not isinstance(new, bool)):
        import math
        return math.isclose(float(old), float(new), rel_tol=1e-9, abs_tol=0.0)
    return False


def _is_formula(v: Any) -> bool:
    if isinstance(v, str):
        return v.startswith("=")
    # openpyxl's ArrayFormula / DataTableFormula objects
    return type(v).__name__ in ("ArrayFormula", "DataTableFormula")


def build_workbook_artefact(
    *,
    original: str | Path,
    modified: str | Path,
    owner: str,
    uploads_root: str | Path,
    verification_status: str,
    filename_hint: str = "",
    provenance: Optional[dict] = None,
) -> dict:
    """Write the deliverable, register it, and return what a caller needs.

    Returns ``{file_id, filename, bytes, content_sha, written, refused,
    parts_copied, parts_total}``. The ``file_id`` is a normal upload id, so the
    existing owner-scoped ``GET /files/{id}/download`` serves it and nothing new
    has to learn about authorisation.

    Registered under the SAME owner as the source, and never adopted on read: a
    derived file inherits the source's owner because it contains the source's
    data, and a workbook whose owner had to be guessed is a workbook that can be
    served to the wrong person.
    """
    from . import conversations, uploads_store

    if verification_status != "verified":
        raise ArtefactError(
            f"the recalculation is {verification_status!r}, not verified. The "
            "platform refuses to report a KPI it could not verify; a file is a "
            "stronger claim than a number, so it refuses that too.")
    if not owner:
        raise ArtefactError("an artefact has an owner or it is not built")

    from . import workbook_writer as writer

    # ONE BUILD AT A TIME. Two concurrent builds exceed the production box; see
    # ARTEFACT_MAX_CONCURRENCY. Acquired around the whole expensive half — the
    # diff AND the write — because both hold a full workbook in memory.
    if not _BUILD_GATE.acquire(timeout=ARTEFACT_BUILD_TIMEOUT_S):
        raise ArtefactError(
            "another workbook is being prepared right now and this one waited "
            f"{ARTEFACT_BUILD_TIMEOUT_S:.0f}s for its turn. Building one holds a "
            "whole workbook in memory, so they run one at a time — try again in a "
            "moment.")
    try:
        return _build(original=original, modified=modified, owner=owner,
                      uploads_root=uploads_root, filename_hint=filename_hint,
                      provenance=provenance)
    finally:
        _BUILD_GATE.release()


#: The extensions an artefact may carry, keyed by the source's own.
#:
#: WHY THIS IS NOT ALWAYS ``.xlsx`` (W4.10, measured 2026-09-08).
#:
#: ``workbook_writer.write_cells`` is a ZIP-level copier: every part that is not a
#: modified worksheet is copied byte for byte. Measured on a synthetic
#: macro-enabled workbook, the artefact it produced carried ``xl/vbaProject.bin``
#: AND ``application/vnd.ms-excel.sheet.macroEnabled.main+xml`` -- while being
#: named ``.xlsx``. That is an inconsistent OOXML package: the extension and the
#: declared content type disagree, and the parts the content type promises are
#: present.
#:
#: TODAY THAT CANNOT HAPPEN, and this is deliberately not left resting on that.
#: ``main.py`` refuses an ``.xlsm`` at project creation (``_WORKBOOK_EXTS`` is
#: ``(".xlsx",)``), so no ``.xlsm`` ever reaches here. The day someone widens that
#: tuple -- which is one edit, and a reasonable one -- the artefact lane would
#: start handing customers a file their spreadsheet cannot open, and nothing in
#: the upload change would say so. Deriving the suffix from the source costs one
#: lookup and removes the coupling entirely.
_ARTEFACT_SUFFIXES = {
    ".xlsx": ".xlsx",
    ".xlsm": ".xlsm",
}

#: What an unrecognised source becomes. ``.xlsx`` because the platform's
#: workbooks are ``.xlsx``, and because a suffix copied blindly from an unknown
#: source is how a ``.exe`` gets handed back.
_DEFAULT_ARTEFACT_SUFFIX = ".xlsx"


def _artefact_suffix(original: Path) -> str:
    """The extension the artefact should carry, given its source."""
    return _ARTEFACT_SUFFIXES.get(original.suffix.lower(), _DEFAULT_ARTEFACT_SUFFIX)


def _build(*, original, modified, owner, uploads_root, filename_hint, provenance) -> dict:
    """The build itself. Called only under :data:`_BUILD_GATE`."""
    from . import conversations, uploads_store
    from . import workbook_writer as writer

    changes = changed_input_cells(original, modified)
    if not changes:
        raise ArtefactError(
            "the evaluated copy has the same inputs as the source, so there is no "
            "improved workbook to hand back — only the original under another name")

    original = Path(original)
    stem = Path(filename_hint or original.name).stem
    filename = f"{stem}_copilot{_artefact_suffix(original)}"
    file_id = uuid.uuid4().hex

    tmp_dir = Path(tempfile.mkdtemp(prefix="platform_artefact_"))
    try:
        staged = tmp_dir / filename
        report = writer.write_cells(original, staged, changes)
        data = staged.read_bytes()
        sha = hashlib.sha256(data).hexdigest()

        # Content-addressed, like every other upload: the blob is the bytes and the
        # visible name is a hard link to it, so two readers who export the same
        # change set cost one file on disk.
        # `uploads_store.put_bytes`, NOT a third hand-rolled blob writer.
        #
        # The first version of this block re-implemented it three lines at a time:
        # `if not blob.exists(): shutil.move(...)`. That is precisely the test
        # `_existing_blob_is_usable`'s docstring calls insufficient — *"a truncated
        # or half-written blob exists too, and it exists under a name that promises
        # exactly which bytes it holds"* — and both of this repository's earlier
        # writers had already been fixed for it.
        #
        # It also moved the staged file straight onto the FINAL name. `staged` is
        # under `tempfile.mkdtemp()`, which in the container is `/tmp` while
        # `blobs/` is on the data volume, so a cross-device move degrades to a
        # copy and the final name exists half-written for the length of 7 MB.
        # `put_bytes` stages through `incoming()` on the same filesystem and
        # renames, and it QUARANTINES a wrong-sized blob rather than deleting it,
        # so whatever those bytes were, somebody can still ask what happened.
        #
        # Three writers of one rule is how they diverge. There is one.
        blob = uploads_store.put_bytes(uploads_root, data, sha)

        # `materialise` gives the blob its visible `{file_id}_{filename}` name.
        # It refuses a filename that is not a name, and leaves a DIFFERENT inode
        # under that name alone rather than replacing bytes on a hunch.
        visible = uploads_store.materialise(uploads_root, file_id, filename, sha)
        if visible is None:
            raise ArtefactError(
                "the artefact was written but could not be given its visible name, "
                "so nothing would be able to serve it")

        conversations.register_upload(file_id, owner, filename=filename,
                                      content_sha=sha, size_bytes=len(data))
        log.info("artefact: %s (%d bytes, %d cells) for %s",
                 filename, len(data), len(report.written), owner)
        return {
            "file_id": file_id,
            "filename": filename,
            "bytes": len(data),
            "content_sha": sha,
            "written": [
                {"ref": w.ref, "before": w.old, "after": w.value}
                for w in report.written
            ],
            "refused": report.refused,
            "parts_copied": report.parts_copied,
            "parts_total": report.parts_total,
            "full_calc_on_load": report.full_calc_on_load,
            "provenance": dict(provenance or {}),
            # WHICH APPLICATION RECALCULATES, said per application, because this
            # sentence used to promise both and only one is true.
            #
            # Only INPUTS were written, so every other cell still carries the value
            # Excel cached before the change. Excel honours `fullCalcOnLoad` and
            # recalculates on open. LibreOffice does NOT — measured, and recorded
            # in this repository since before this module existed
            # (`phpp-graph/phpp/recalc.py`: "LibreOffice defaults to 'never
            # recalculate' when loading an OOXML file"). The platform's own
            # recalculation works only because it forces `OOXMLRecalcMode` through
            # a throwaway profile the customer does not have.
            #
            # So the reader is told what to do rather than told a thing that is
            # false for half of them.
            "recalculates_on_open": {"excel": True, "libreoffice": False},
            "note": (
                "Your workbook with the change applied and nothing else touched — "
                f"{report.parts_copied} of {report.parts_total} parts are "
                "byte-identical to the file you uploaded, including every chart, "
                "drawing and print layout. Only input cells were written, so the "
                "results are recalculated by your own spreadsheet: Excel does it "
                "when the file opens. LibreOffice does not — press Ctrl+Shift+F9, "
                "or set Tools > Options > Calc > Formula > Recalculation on File "
                "Load to 'Always recalculate'."
            ),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
