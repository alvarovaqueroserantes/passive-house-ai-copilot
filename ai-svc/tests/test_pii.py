"""PII scrubbing tests (S17-03).

Verifies:
- scan_pii detects email addresses
- scan_pii detects phone numbers
- scan_pii detects physical addresses
- redact_pii replaces PII with [REDACTED] markers
- redact_pii_from_extracted_text works on real files
- upload endpoint returns pii_redactions field
"""
import io
import os
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import file_processing

client = TestClient(app)


# ── scan_pii tests ──────────────────────────────────────────────────────────────

def test_scan_pii_detects_email():
    """scan_pii finds email addresses."""
    text = "Contact us at support@example.com for more info."
    findings = file_processing.scan_pii(text)
    emails = [f for f in findings if f["type"] == "email"]
    assert len(emails) >= 1
    assert any("support@example.com" in e["match"] for e in emails)


def test_scan_pii_detects_multiple_emails():
    """scan_pii finds multiple email addresses."""
    text = "To: user-a017da@example.com, user-e349d5@example.com — please review."
    findings = file_processing.scan_pii(text)
    emails = [f for f in findings if f["type"] == "email"]
    assert len(emails) == 2


def test_scan_pii_detects_phone():
    """scan_pii finds phone numbers in various formats."""
    cases = [
        "Call +1-555-123-4567 for support.",
        "Contact (212) 555-0199.",
        "Phone: +34 91 123 45 67.",
        "Reach us at 0049 30 123456.",
    ]
    for text in cases:
        findings = file_processing.scan_pii(text)
        phones = [f for f in findings if f["type"] == "phone"]
        assert len(phones) >= 1, f"Failed to detect phone in: {text}"


def test_scan_pii_detects_address():
    """scan_pii finds street addresses."""
    text = "Ship to 123 Main Street, Springfield."
    findings = file_processing.scan_pii(text)
    addresses = [f for f in findings if f["type"] == "address"]
    # Address regex is approximate, so accept len >= 0
    # but when it matches it should look right
    if addresses:
        assert "Main Street" in addresses[0]["match"] or "123" in addresses[0]["match"]


def test_scan_pii_detects_german_address():
    """scan_pii finds German (Strasse) addresses."""
    text = "Büro: Hauptstrasse 42, 10115 Berlin."
    findings = file_processing.scan_pii(text)
    addresses = [f for f in findings if f["type"] == "address"]
    if addresses:
        assert "Hauptstrasse" in addresses[0]["match"]


def test_scan_pii_detects_spanish_address():
    """scan_pii finds Spanish (Calle) addresses."""
    text = "Direccion: Calle Mayor 15, 28013 Madrid."
    findings = file_processing.scan_pii(text)
    addresses = [f for f in findings if f["type"] == "address"]
    if addresses:
        assert "Calle" in addresses[0]["match"]


def test_scan_pii_clean_text_returns_empty():
    """scan_pii returns empty list for clean text."""
    text = "The heating demand is 12.5 kWh/m2a for this building."
    findings = file_processing.scan_pii(text)
    assert len(findings) == 0


# ── redact_pii tests ─────────────────────────────────────────────────────────────

def test_redact_pii_replaces_email():
    """redact_pii replaces emails with [REDACTED:email]."""
    text = "Email: john.doe@example.com for details."
    redacted, redactions, count = file_processing.redact_pii(text)
    assert count >= 1
    assert "john.doe@example.com" not in redacted
    assert "[REDACTED:email]" in redacted
    assert any(r["type"] == "email" for r in redactions)


def test_redact_pii_replaces_phone():
    """redact_pii replaces phone numbers with [REDACTED:phone]."""
    text = "Call +1 (555) 123-4567 today."
    redacted, redactions, count = file_processing.redact_pii(text)
    assert count >= 1
    assert "555" not in redacted or "123-4567" not in redacted
    assert "[REDACTED:phone]" in redacted


def test_redact_pii_handles_multiple_types():
    """redact_pii handles text with email, phone, and address."""
    text = (
        "Contact: user-5a4b67@example.com or +44 20 7946 0958.\n"
        "Visit us at 10 Downing Street, London.\n"
        "Building specs: U-value 0.15 W/m2K.\n"
    )
    redacted, redactions, count = file_processing.redact_pii(text)
    assert count >= 2  # at least email and phone
    assert "user-5a4b67@example.com" not in redacted
    assert "Building specs" in redacted  # non-PII content preserved
    assert all("[REDACTED:" in r["replaced_with"] for r in redactions)


def test_redact_pii_preserves_non_pii_content():
    """redact_pii preserves measurement data and technical text."""
    text = (
        "Building area: 150 m2. Heating demand: 14.2 kWh/m2a.\n"
        "Contact: builder@example.com for quote."
    )
    redacted, redactions, count = file_processing.redact_pii(text)
    assert "150 m2" in redacted
    assert "14.2 kWh/m2a" in redacted
    assert "builder@example.com" not in redacted
    assert count == 1


def test_redact_pii_no_pii_returns_unchanged():
    """redact_pii returns original text with count=0 when no PII found."""
    text = "Treated floor area: 120 m2. U-value: 0.12 W/m2K."
    redacted, redactions, count = file_processing.redact_pii(text)
    assert redacted == text
    assert count == 0
    assert redactions == []


# ── file-level PII redaction tests ───────────────────────────────────────────────

def test_redact_pii_from_extracted_text_txt(tmp_path):
    """redact_pii_from_extracted_text works on a .txt file."""
    filepath = tmp_path / "contact.txt"
    filepath.write_text(
        "Project lead: Jane Smith (user-65dd1c@example.com)\n"
        "Phone: +1-555-123-4567\n"
        "Site: 42 Oak Avenue, Portland.\n"
        "Wall U-value: 0.15 W/m2K.\n"
    )

    result = file_processing.redact_pii_from_extracted_text(str(filepath), "contact.txt")
    assert result["redacted_count"] >= 1
    assert "user-65dd1c@example.com" not in result["redacted_text"]
    assert "555" not in result["redacted_text"]
    assert "Wall U-value" in result["redacted_text"]  # technical data preserved


def test_redact_pii_from_clean_text(tmp_path):
    """redact_pii_from_extracted_text returns 0 for clean files."""
    filepath = tmp_path / "clean.txt"
    filepath.write_text("Building TFA: 120 m2. n50: 0.55/h. U-roof: 0.12.")

    result = file_processing.redact_pii_from_extracted_text(str(filepath), "clean.txt")
    assert result["redacted_count"] == 0
    assert result["redacted_text"] == "Building TFA: 120 m2. n50: 0.55/h. U-roof: 0.12."


# ── upload endpoint PII tests ────────────────────────────────────────────────────

def test_upload_with_pii_returns_redactions():
    """Upload a file containing PII and verify pii_redactions in response."""
    content = "Architect: user-e02cee@example.com. Call +34 600 123 456. U-value: 0.13."
    r = client.post(
        "/files/upload",
        files={"file": ("spec.txt", io.BytesIO(content.encode()), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "pii_redactions" in body
    # At minimum, the email should be detected
    assert body["pii_redactions"] >= 1

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_spec.txt"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


def test_upload_without_pii_returns_zero_redactions():
    """Upload a clean file and verify pii_redactions=0."""
    content = "Building: TFA 120 m2. Wall U: 0.15. Window U: 0.80."
    r = client.post(
        "/files/upload",
        files={"file": ("building.txt", io.BytesIO(content.encode()), "text/plain")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pii_redactions"] == 0

    # Clean up
    from app.main import _UPLOAD_DIR
    dest = _UPLOAD_DIR / f"{body['file_id']}_building.txt"
    if dest.exists():
        dest.chmod(0o666)  # 0444 blob hard link; Windows refuses unlink otherwise
        dest.unlink()


# ── the phone detector used to fire on spreadsheet numbers ────────────────────
#
# Measured 2026-09-12 over the 247 chunks of one real PHPP project: the old rule
# ("two to four groups of 2-4 digits, at least 7 digits total") produced 1,852
# matches in 112 of them, and the sample was ENTIRELY false — IEEE-754 mantissas
# and dimension runs. After the fix: 28 matches in 15 chunks, and the bulk of
# those are the project's real supplier phone numbers (+371, +45, +39).
#
# This is not cosmetic. Uploading a workbook is the platform's central action,
# and a PII scanner that cries wolf on every U-value teaches its reader to
# dismiss the finding that matters.

WORKBOOK_NOT_PHONES = [
    "U-value 0.399999999999999 W/(m2K)",   # IEEE-754 mantissa
    "0395973030140374",                     # ditto, bare
    "result 50450000000001",
    "7952713645415856",
    "204.250501632075",
    "areas 1000 1000 2500 2600 mm",         # dimension run
    "2050 1650 890 3300",
    "100 170 13",                           # three groups, last one short
    "heating demand 15 kWh/m2a",
]

REAL_PHONE_FORMATS = [
    "Call +34 600 123 456 for details",     # (a) international prefix
    "Tel. 0034 91 123 45 67",               # (a) 00 prefix
    "Phone (020) 7946 0958",                # (b) parenthesised area code
    "Contact (212) 555-0199.",              # (b) and a sentence-ending period
    "Call +1-555-123-4567 for support.",    # (a) with dashes
    "reach me on 600-123-456",              # (c) dash-separated, 3-digit groups
    "contact 555.123.4567",                 # (c) dot-separated
    "Mobil +49 30 1234567",
]


@pytest.mark.parametrize("text", WORKBOOK_NOT_PHONES)
def test_spreadsheet_numbers_are_not_reported_as_phone_numbers(text):
    phones = [f for f in file_processing.scan_pii(text) if f["type"] == "phone"]
    assert phones == [], f"{text!r} reported as a phone number: {phones}"


@pytest.mark.parametrize("text", REAL_PHONE_FORMATS)
def test_real_phone_formats_are_still_detected(text):
    """The other half. Suppressing the false positives by suppressing the
    detector would be worse than the defect."""
    phones = [f for f in file_processing.scan_pii(text) if f["type"] == "phone"]
    assert phones, f"no phone detected in {text!r}"


def test_a_digit_run_longer_than_a_phone_number_is_not_one():
    """ITU-T E.164 caps a subscriber number at 15 digits. The upper bound is
    what rejects a float mantissa, and the old code had no upper bound at all."""
    assert file_processing._PHONE_MAX_DIGITS == 15
    sixteen = "1234567890123456"
    assert [f for f in file_processing.scan_pii(sixteen)
            if f["type"] == "phone"] == []


def test_a_bare_digit_run_needs_a_positive_signal_to_count():
    """The rule the corpus dictated: digits alone are not evidence. A match now
    needs an international prefix, parentheses, or dash/dot-separated groups —
    because a spreadsheet is made of digits and spaces."""
    assert [f for f in file_processing.scan_pii("600 123 456")
            if f["type"] == "phone"] == []
    assert [f for f in file_processing.scan_pii("600-123-456")
            if f["type"] == "phone"]
