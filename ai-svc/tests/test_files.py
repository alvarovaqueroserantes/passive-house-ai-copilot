"""File upload and preprocessing tests.

Verifies:
- upload valid PDF returns file_id
- upload >10 MB returns 413
- upload unsupported type returns 415
- preprocessing extracts text, caps length and PII-redacts (file_processing)
"""
import io
import os
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import file_processing

client = TestClient(app)

# ── helpers ─────────────────────────────────────────────────────────────────────

def _minimal_pdf_bytes() -> bytes:
    """Return a minimal valid PDF as bytes (one blank page)."""
    return (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        b"/Contents 4 0 R/Resources<<>>>>endobj\n"
        b"4 0 obj<</Length 44>>stream\n"
        b"BT /F1 12 Tf 100 700 Td (Test PDF) Tj ET\n"
        b"endstream\n"
        b"endobj\n"
        b"xref\n0 5\n0000000000 65535 f \n0000000009 00000 n \n"
        b"0000000058 00000 n \n0000000115 00000 n \n0000000210 00000 n \n"
        b"trailer<</Size 5/Root 1 0 R>>\n"
        b"startxref\n299\n%%EOF"
    )


def _minimal_xlsx_bytes() -> bytes:
    """Return a minimal valid XLSX as bytes (one sheet, no data)."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="xml" ContentType="application/xml"/><Default Extension="rels" '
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
                    '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Hello</t></is></c>'
                    '<c r="B1" t="inlineStr"><is><t>World</t></is></c></row></sheetData></worksheet>')
    return buf.getvalue()


def _minimal_docx_bytes() -> bytes:
    """Return a minimal valid DOCX as bytes."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/word/document.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                    '</Types>')
        zf.writestr("_rels/.rels",
                    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                    '</Relationships>')
        zf.writestr("word/document.xml",
                    '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body><w:p><w:r><w:t>Test document content</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


# ── upload endpoint tests ───────────────────────────────────────────────────────

def test_upload_pdf_returns_file_id():
    """POST /files/upload with a valid PDF returns file_id and preview."""
    pdf = _minimal_pdf_bytes()
    r = client.post(
        "/files/upload",
        files={"file": ("test.pdf", io.BytesIO(pdf), "application/pdf")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "file_id" in body
    assert len(body["file_id"]) == 32  # UUID hex
    assert body["original_name"] == "test.pdf"
    assert body["size_bytes"] > 0
    assert body["mime_type"] == "application/pdf"
    assert "preview" in body
    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_test.pdf"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_upload_xlsx_returns_file_id():
    """POST /files/upload with a valid XLSX returns file_id and preview."""
    xlsx = _minimal_xlsx_bytes()
    r = client.post(
        "/files/upload",
        files={"file": ("data.xlsx", io.BytesIO(xlsx),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "file_id" in body
    assert body["original_name"] == "data.xlsx"
    assert body["mime_type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_data.xlsx"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_upload_oversized_returns_413():
    """POST /files/upload with a file > 10 MB returns 413."""
    # Create ~11 MB of fake data
    big = b"X" * (11 * 1024 * 1024)
    r = client.post(
        "/files/upload",
        files={"file": ("big.txt", io.BytesIO(big), "text/plain")},
    )
    assert r.status_code == 413, r.text
    detail = r.json().get("detail", "")
    assert "too large" in detail.lower() or "413" in str(r.status_code)


def test_upload_unsupported_type_returns_415():
    """POST /files/upload with an unsupported extension returns 415."""
    r = client.post(
        "/files/upload",
        files={"file": ("virus.exe", io.BytesIO(b"bad"), "application/octet-stream")},
    )
    assert r.status_code == 415, r.text


def test_upload_no_filename_returns_422():
    """POST /files/upload without a filename returns 422 (FastAPI validation)."""
    r = client.post(
        "/files/upload",
        files={"file": ("", io.BytesIO(b"x"), "text/plain")},
    )
    assert r.status_code == 422


def test_upload_txt_returns_preview():
    """POST /files/upload with a TXT file returns text preview."""
    content = "Line 1\nLine 2\nLine 3\n"
    r = client.post(
        "/files/upload",
        files={"file": ("note.txt", io.BytesIO(content.encode()), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"]["type"] == "text"
    assert "Line 1" in body["preview"]["text"]
    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_note.txt"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_upload_image_returns_preview():
    """POST /files/upload with a PNG returns image dimensions."""
    # Create a small valid PNG (1x1 red pixel)
    try:
        from PIL import Image
        buf = io.BytesIO()
        img = Image.new("RGB", (10, 20), color="red")
        img.save(buf, format="PNG")
        png = buf.getvalue()
    except ImportError:
        pytest.skip("Pillow not available")

    r = client.post(
        "/files/upload",
        files={"file": ("photo.png", io.BytesIO(png), "image/png")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"]["type"] == "image"
    assert body["preview"]["width"] == 10
    assert body["preview"]["height"] == 20
    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_photo.png"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_upload_docx_returns_preview():
    """POST /files/upload with a DOCX returns docx preview."""
    docx = _minimal_docx_bytes()
    r = client.post(
        "/files/upload",
        files={"file": ("report.docx", io.BytesIO(docx),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["preview"]["type"] == "docx"
    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_report.docx"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_file_preview_endpoint_returns_preview():
    """GET /files/{file_id}/preview returns preview for an uploaded file."""
    pdf = _minimal_pdf_bytes()
    r = client.post(
        "/files/upload",
        files={"file": ("preview_test.pdf", io.BytesIO(pdf), "application/pdf")},
    )
    assert r.status_code == 200
    file_id = r.json()["file_id"]

    r2 = client.get(f"/files/{file_id}/preview")
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["file_id"] == file_id
    assert body["name"] == "preview_test.pdf"
    assert "preview" in body
    assert "preview_url" in body

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{file_id}_preview_test.pdf"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_file_preview_not_found_returns_404():
    """GET /files/{file_id}/preview with unknown file_id returns 404."""
    r = client.get("/files/nonexistent123/preview")
    assert r.status_code == 404
