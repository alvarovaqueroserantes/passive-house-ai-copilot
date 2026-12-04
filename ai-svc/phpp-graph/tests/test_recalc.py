"""Exact-value evaluation tests (LibreOffice headless recalculation).

These are skipped when LibreOffice is unavailable (CI without a GUI stack), and
they are marked ``slow`` — see the marker note below.
"""
from __future__ import annotations

import shutil
import warnings

warnings.filterwarnings("ignore")

import pytest

from phpp.build import GRAPH_CACHE
from phpp.config import WORKBOOK_REFERENCE


def _libreoffice_available() -> bool:
    return shutil.which("soffice") is not None


# ``slow`` is not decoration: these three drive a real LibreOffice recalc of the
# reference workbook, which is exactly what ``pytest.ini`` defines the marker to
# mean.  Measured on 2026-08-24, this machine, ``pytest -q phpp-graph/tests
# --durations=25``: 26.10 s + 24.01 s + 19.65 s = 69.8 s of a 81.8 s module.
# Unmarked, they took the fast inner loop from 95 s to 186 s the moment
# ``pytest.ini`` started collecting this directory — and the point of the fast
# loop is that prompt and agent iteration is cheap.  ``pytest -q -m ""`` still
# runs them, which is what keeps the only end-to-end exercise of
# ``recalc.recalc_and_merge`` inside the full gate.
#
# Nothing fast depends on a cache these warm: pytest collects ``test_platform.py``
# before ``test_recalc.py`` (alphabetical), so the fast tests in this directory
# already ran BEFORE these three in every run to date, and the only shared warm
# state — ``phpp.physics._REFERENCE_CACHE`` and the module-scoped ``model``
# fixture in ``test_platform.py`` — is warmed there, not here.  Verified by
# running ``pytest -q phpp-graph/tests`` (the fast subset) standalone.
pytestmark = [
    pytest.mark.skipif(
        not _libreoffice_available(), reason="LibreOffice (soffice) not available"
    ),
    pytest.mark.slow,
]


class TestRecalc:
    def test_recalc_produces_exact_values(self):
        from phpp.recalc import build_verification_sample, recalc_with_libreoffice, verify
        sample = build_verification_sample(WORKBOOK_REFERENCE)
        recalc = recalc_with_libreoffice(WORKBOOK_REFERENCE)
        result = verify(WORKBOOK_REFERENCE, sample, recalc_path=recalc)
        assert result["matches"] > 100
        assert result["mismatches"] == 0
        assert result["errors"] == 0

    def test_recalc_is_sensitive_to_input_changes(self):
        import openpyxl
        from phpp.recalc import read_values, recalc_with_libreoffice
        import tempfile
        from pathlib import Path

        # Modify n50 input (Ventilation!M23 -> 0.4) and confirm recalc changes q_h.
        tmp = Path(tempfile.mkdtemp()) / "recalc_sensitivity_in.xlsx"
        import shutil
        shutil.copyfile(WORKBOOK_REFERENCE, tmp)
        wb = openpyxl.load_workbook(tmp, data_only=False)
        wb["Ventilation"]["M23"] = 0.4
        wb.save(tmp)
        recalc = recalc_with_libreoffice(tmp)
        vals = read_values(recalc, ["Verification!I36"])
        q_h = vals["Verification!I36"]
        assert q_h is not None
        # q_h must differ from the reference 80.99 (n50 changed)
        assert abs(q_h - 80.99) > 0.5

    @pytest.mark.skipif(
        not GRAPH_CACHE.exists(),
        reason=f"compiled graph cache absent ({GRAPH_CACHE}); "
               "build it with `python -m phpp.build` from ai-svc/phpp-graph")
    def test_recalc_and_merge_updates_graph(self):
        from phpp.graph_engine import GraphModel
        from phpp.recalc import recalc_and_merge

        model = GraphModel.load(GRAPH_CACHE)
        report = recalc_and_merge(model, WORKBOOK_REFERENCE)  # no save (no out_path)
        assert report["merged"] > 300_000
        # The reference file's cached values are verified exact; genuine changes
        # (stale cells) are a small minority.
        assert report["identical"] > 300_000
