"""The full gate must distinguish an absent optional workbook from other skips."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


AI_SVC = Path(__file__).resolve().parents[1]
PROBE = "tests/gate_probes/workbook_skip_probe.py"
PROJECT_NAME = "PHPP_EN_V10.6_Variants_AKTUELL.xlsx"
TEMPLATE_NAME = "PHPP_EN_V10.6_Variants_Empty.xlsx"


def _run_gate(tmp_path: Path, node: str, *, required: bool = True,
              template: bool = False, module: str = PROBE) -> subprocess.CompletedProcess[str]:
    workbook_dir = tmp_path / "licensed"
    workbook_dir.mkdir()
    # The gate's preflight checks presence, while these probes never open a
    # workbook; the files can therefore be empty without pretending they are
    # usable PHPP inputs.
    if required:
        (workbook_dir / PROJECT_NAME).touch()
    if template:
        (workbook_dir / TEMPLATE_NAME).touch()
    env = os.environ.copy()
    env.update({
        "PLATFORM_PHPP_WORKBOOK_DIR": str(workbook_dir),
        "PLATFORM_REQUIRE_REAL_WORKBOOKS": "1",
        "PLATFORM_IGNORE_DOTENV": "1",
    })
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-m", "",
         "-p", "no:cacheprovider", f"{module}::{node}"],
        capture_output=True, text=True, timeout=120, cwd=AI_SVC, env=env,
    )


def test_missing_optional_is_allowed_only_in_reduced_mode(tmp_path):
    result = _run_gate(tmp_path, "test_missing_optional_workbook")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "1 skipped" in output, output


def test_unrelated_slow_skip_fails_even_in_reduced_mode(tmp_path):
    result = _run_gate(tmp_path, "test_unrelated_skip")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "a `slow` test may not skip" in output, output
    assert "LibreOffice is unavailable" in output, output


def test_optional_label_cannot_hide_a_skip_when_file_is_present(tmp_path):
    result = _run_gate(tmp_path, "test_false_optional_skip", template=True)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "a `slow` test may not skip" in output, output


def test_optional_label_alone_cannot_hide_unrelated_skip(tmp_path):
    result = _run_gate(tmp_path, "test_spoofed_optional_skip")
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "a `slow` test may not skip" in output, output


def test_absent_flora_is_an_observable_skip(tmp_path):
    result = _run_gate(
        tmp_path,
        "test_optional_flora_preserves_sources_and_excludes_summary_rows",
        module="tests/test_phpp_row_sections.py",
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "1 skipped" in output, output
    assert "FloraWindows" in output, output


def test_missing_required_aborts_before_collection(tmp_path):
    result = _run_gate(tmp_path, "test_missing_optional_workbook", required=False)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "REQUIRED workbook(s) are absent" in output, output
