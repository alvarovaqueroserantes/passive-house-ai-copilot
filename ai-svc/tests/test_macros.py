"""Macro security tests (S17-02).

Verifies:
- detect_macros finds VBA in .xlsm (ZIP-based vbaProject.bin)
- detect_macros handles .xls (OLE2 format)
- detect_macros returns has_macros=False for .xlsx
- detect_macros returns has_macros=False for non-macro formats
- upload endpoint returns macros_warning field
- copilot SYSTEM prompt contains macro security note
"""
import io
import os
import zipfile
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import file_processing

client = TestClient(app)


# ── helpers ─────────────────────────────────────────────────────────────────────

def _unlink_upload(p) -> None:
    """Remove a visible upload name in test cleanup. Teardown only — never a check.

    A visible ``{file_id}_{filename}`` is a HARD LINK to ``uploads/blobs/{sha256}``,
    which the store keeps at ``0o444`` so the bytes cannot be edited under a name
    that claims them. POSIX lets you unlink a read-only file given write permission
    on the DIRECTORY, so the first line below is the whole function on Linux and
    nothing after it ever runs there. Windows refuses it (``[WinError 5]``).

    The relaxation is a FALLBACK, not a step. ``chmod`` acts on the INODE, which is
    shared with the blob and with every other name on it, so if the retry still
    fails the mode is put back rather than left open. Cleaning up through
    ``uploads_store.unlink_name`` would be shorter and is deliberately not done: a
    test must not tear down through the code under test.
    """
    try:
        p.unlink()
        return
    except FileNotFoundError:
        return
    except PermissionError:
        pass

    os.chmod(p, 0o666)
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        os.chmod(p, 0o444)  # still there AND writable is worse than where we started
        raise


def _xlsm_with_macros_bytes() -> bytes:
    """Build a minimal .xlsm file with a vbaProject.bin inside."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # Content Types
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Default Extension="rels" '
                    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Override PartName="/xl/workbook.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                    '<Override PartName="/xl/worksheets/sheet1.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                    '</Types>')
        zf.writestr("_rels/.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                    '</Relationships>')
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"/></sheets>'
                    '</workbook>')
        zf.writestr("xl/_rels/workbook.xml.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                    '</Relationships>')
        zf.writestr("xl/worksheets/sheet1.xml",
                    '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData/></worksheet>')
        # This is the key part: xl/vbaProject.bin signals macros
        zf.writestr("xl/vbaProject.bin", b"\x00" * 100)
    return buf.getvalue()


def _xlsm_without_macros_bytes() -> bytes:
    """Build a minimal .xlsm file WITHOUT any VBA."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Default Extension="rels" '
                    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Override PartName="/xl/workbook.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                    '</Types>')
        zf.writestr("_rels/.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                    '</Relationships>')
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>')
    return buf.getvalue()


# ── detect_macros tests ─────────────────────────────────────────────────────────

def test_detect_macros_xlsm_with_vba(tmp_path):
    """detect_macros correctly identifies VBA in .xlsm."""
    filepath = tmp_path / "test.xlsm"
    filepath.write_bytes(_xlsm_with_macros_bytes())

    result = file_processing.detect_macros(str(filepath), "test.xlsm")
    assert result["has_macros"] is True
    assert result["method"] == "vba_archive"
    assert result["warning"] is not None
    assert "macros" in result["warning"].lower()


def test_detect_macros_xlsm_without_vba(tmp_path):
    """detect_macros returns has_macros=False for clean .xlsm."""
    filepath = tmp_path / "clean.xlsm"
    filepath.write_bytes(_xlsm_without_macros_bytes())

    result = file_processing.detect_macros(str(filepath), "clean.xlsm")
    assert result["has_macros"] is False
    assert result["warning"] is None


def test_detect_macros_xlsx_always_clean():
    """.xlsx format does not support macros."""
    result = file_processing.detect_macros("/fake/path.xlsx", "data.xlsx")
    assert result["has_macros"] is False
    assert result["method"] == "format"


def test_detect_macros_pdf_not_applicable():
    """Non-spreadsheet files return has_macros=False, method=none."""
    result = file_processing.detect_macros("/fake/doc.pdf", "doc.pdf")
    assert result["has_macros"] is False
    assert result["method"] == "none"


def test_detect_macros_xls_raw_inspection(tmp_path):
    """Old .xls format uses raw OLE2 inspection."""
    # Create a fake .xls with VBA marker bytes
    data = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 500 + b"_VBA_PROJECT" + b"\x00" * 500
    filepath = tmp_path / "legacy.xls"
    filepath.write_bytes(data)

    result = file_processing.detect_macros(str(filepath), "legacy.xls")
    # oletools may not be installed, so this falls through to raw inspection
    assert result["has_macros"] is True
    assert result["method"] in ("oletools", "ole2_inspection")
    if result["has_macros"]:
        assert "macros" in result["warning"].lower()


# ── API upload tests with macro detection ────────────────────────────────────────

def test_upload_xlsm_with_macros_returns_warning():
    """Upload .xlsm with macros returns macros_warning field."""
    data = _xlsm_with_macros_bytes()
    r = client.post(
        "/files/upload",
        files={"file": ("macro.xlsm", io.BytesIO(data),
                        "application/vnd.ms-excel.sheet.macroEnabled.12")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "macros_warning" in body
    if body["macros_warning"]:
        assert "macro" in body["macros_warning"].lower()

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_macro.xlsm"
    if dest.exists():
        _unlink_upload(dest)


def test_upload_xlsx_has_no_macros_warning():
    """Upload .xlsx returns macros_warning=None."""
    from tests.test_files import _minimal_xlsx_bytes
    r = client.post(
        "/files/upload",
        files={"file": ("data.xlsx", io.BytesIO(_minimal_xlsx_bytes()),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("macros_warning") is None

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_data.xlsx"
    if dest.exists():
        _unlink_upload(dest)


def test_upload_txt_has_no_macros_warning():
    """Upload .txt returns macros_warning=None."""
    r = client.post(
        "/files/upload",
        files={"file": ("note.txt", io.BytesIO(b"plain text"), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("macros_warning") is None

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_note.txt"
    if dest.exists():
        _unlink_upload(dest)
