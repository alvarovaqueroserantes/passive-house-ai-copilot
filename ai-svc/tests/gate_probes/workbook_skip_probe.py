"""Explicit pytest targets for the workbook-gate subprocess test.

The filename deliberately does not match ``test_*.py``: the normal suite must
never collect a test whose purpose is to skip inside the merge gate.
"""

import pytest

from tests.workbooks import TEMPLATE_WORKBOOK, require_optional


@pytest.mark.slow
def test_missing_optional_workbook():
    require_optional(TEMPLATE_WORKBOOK)


@pytest.mark.slow
def test_unrelated_skip():
    pytest.skip("LibreOffice is unavailable")


@pytest.mark.slow
def test_false_optional_skip():
    pytest.skip(f"[optional-workbook] not present: {TEMPLATE_WORKBOOK}")


@pytest.mark.slow
def test_spoofed_optional_skip():
    # The template really is missing, but text copied from require_optional
    # cannot grant an unrelated test permission to skip the merge gate.
    pytest.skip(f"[optional-workbook] not present: {TEMPLATE_WORKBOOK}")
