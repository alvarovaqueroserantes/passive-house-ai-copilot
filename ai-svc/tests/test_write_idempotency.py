"""
Idempotency / duplicate-write guards for the PHPP write tools.

The workbook is the platform's most trust-critical artifact.  These tests pin
the behavior that a second, accidental call to a write tool does NOT silently
corrupt or duplicate data:

- ``create_variant`` with an existing (trimmed, case-insensitive) name returns
  ``idempotent: True`` and writes no second column.
- A genuinely new name still creates a variant (non-duplicate path preserved).

The optimizer already has a dedup cache; this suite covers the workbook writers.
"""
from __future__ import annotations

import os
import tempfile

from app import phpp_importer


def _make_variants_workbook(existing_names=None):
    """Create a minimal .xlsx with only a Variants sheet.

    Optionally pre-seeds variant names in the header row (G8, H8, ...) to mimic
    a PHPP Variants sheet that already has one or more design columns.
    """
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Variants"
    for i, name in enumerate(existing_names or []):
        ws.cell(row=8, column=7 + i, value=name)  # G8, H8, ...

    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)
    wb.close()
    return tmp.name


def _variant_name_count(file_path):
    """Count populated variant-name cells in the Variants header row (G8..DA8)."""
    import openpyxl

    wb = openpyxl.load_workbook(file_path)
    ws = wb["Variants"]
    count = 0
    for col in range(7, 107):  # G..DA
        val = ws.cell(row=8, column=col).value
        if val is not None and str(val).strip():
            count += 1
    wb.close()
    return count


def test_create_variant_duplicate_name_is_idempotent():
    """A second call with the same name (case/whitespace varied) is a no-op."""
    file_path = _make_variants_workbook()
    try:
        r1 = phpp_importer.create_variant(file_path, "Variant A", {})
        assert r1.get("created") is True
        assert r1.get("variant_index") == 1

        # Same name, different case + surrounding whitespace → still a duplicate.
        r2 = phpp_importer.create_variant(file_path, "  variant a  ", {})
        assert r2.get("created") is False
        assert r2.get("idempotent") is True
        assert r2.get("variant_index") == 1
        assert r2.get("variant_name") == "  variant a  "

        # The variant list must not have grown.
        assert len(r2.get("variant_names", [])) == len(r1.get("variant_names", []))
    finally:
        os.unlink(file_path)


def test_create_variant_duplicate_writes_no_second_column():
    """A duplicate call must leave the workbook with exactly one variant column."""
    file_path = _make_variants_workbook()
    try:
        phpp_importer.create_variant(file_path, "Variant A", {})
        phpp_importer.create_variant(file_path, "Variant A", {})

        assert _variant_name_count(file_path) == 1
    finally:
        os.unlink(file_path)


def test_create_variant_new_name_still_creates():
    """The non-duplicate path is preserved: a distinct name adds a column."""
    file_path = _make_variants_workbook(existing_names=["Variant A"])
    try:
        r = phpp_importer.create_variant(file_path, "Variant B", {})
        assert r.get("created") is True
        assert r.get("idempotent") is not True
        assert r.get("variant_index") == 2
        assert _variant_name_count(file_path) == 2
    finally:
        os.unlink(file_path)


def test_create_variant_duplicate_with_overrides_applies_nothing():
    """A duplicate call must not write override values into the workbook."""
    file_path = _make_variants_workbook(existing_names=["Variant A"])
    try:
        r = phpp_importer.create_variant(file_path, "Variant A", {"n50": 0.3})
        assert r.get("created") is False
        assert r.get("idempotent") is True
        # No override application happens on the idempotent path.
        assert "applied_overrides" not in r
        assert _variant_name_count(file_path) == 1
    finally:
        os.unlink(file_path)
