"""The web's limit-provenance fixture is the publisher's real output, and stays so.

``web/src/lib/fixtures/material-publication-limits.json`` feeds the vitest cases
that hold the claim-details panel and the saved answer to a limit's SOURCE rather
than its authority: a BODYE constant is published as ``structured_reference`` and,
labelled by authority alone, read "Structured reference data". A hand-written
fixture there would be a test that cannot fail, so this module rebuilds it through
``material_claims.finalize_answer`` and requires equality.

The refs come from the same factories and fields ``check_compliance`` uses: a BODYE
constant from its file path, an exact workbook limit from its file path, and a
``selector_dependent`` one labelled as its standard path labels it. The binding is
written out rather than produced by ``claim_binding.bind_result``, which needs a
real uploaded workbook; it carries the keys ``bind_result`` stamps on a workbook
lane. The label logic under test reads none of the binding.

It also holds the web's words for the BODYE constant to the server's, so the panel
and the rendered answer say the same sentence.

Regenerate after a deliberate publisher change (a plain script, so export
``PLATFORM_DB_PATH`` first — see CLAUDE.md "Test isolation"):

    cd ai-svc && python tests/test_web_limit_publication_fixture.py \\
        > ../web/src/lib/fixtures/material-publication-limits.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "web" / "src" / "lib" / "fixtures" / "material-publication-limits.json"
I18N = REPO / "web" / "src" / "lib" / "i18n.tsx"
LANES = REPO / "web" / "src" / "lib" / "lanes.ts"
TOOLKIT = REPO / "ai-svc" / "app" / "toolkit.py"

if __name__ == "__main__":  # pragma: no cover - the regeneration entry point
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import evidence, material_claims  # noqa: E402

OWNER, FILE_ID, WB_HASH = "test-owner", "fixture", "a" * 64
CONTEXT = {"owner": OWNER, "project_id": None, "workbooks": {FILE_ID: WB_HASH}}
WORKBOOK_BINDING = {"owner": OWNER, "project_id": None, "tool": "check_compliance",
                    "file_id": FILE_ID, "workbook_hash": WB_HASH, "calculation_id": "cached-1",
                    "calculation_version": "1", "scenario_id": "baseline"}
PLAIN_BINDING = {"owner": OWNER, "project_id": None, "tool": "check_compliance"}


def _build() -> dict:
    bodye = evidence.record_ref(
        "platform BODYE Classic fallback limits", "peak_heating_load",
        label="peak_heating_load BODYE constant limit (not from workbook)",
        value=10.0, unit="W/m²", limit_source="bodye_constant",
        limit_exactness="not_from_workbook").to_dict()
    bodye["material_binding"] = dict(PLAIN_BINDING)
    exact = evidence.cell_ref(
        "Verification!K55", label="per_demand workbook limit", value=75.0,
        unit="kWh/(m²a)", sheet="Verification", limit_source="workbook",
        limit_exactness="exact").to_dict()
    exact["material_binding"] = dict(WORKBOOK_BINDING)
    selector = evidence.cell_ref(
        "Verification!K36", label="heating_demand passive_house limit", value=15.0,
        unit="kWh/(m²a)", sheet="Verification", limit_source="workbook",
        limit_exactness="selector_dependent").to_dict()
    selector["material_binding"] = dict(WORKBOOK_BINDING)
    ledger = [bodye, exact, selector]
    by_ref = {claim["evidence"][0]["ref_id"]: cid
              for cid, claim in material_claims.build_catalog(ledger, CONTEXT).items()}
    proposal = json.dumps({"platform_result": 1, "items": [
        {"kind": "fact", "claim_id": by_ref[row["ref_id"]]} for row in ledger]})
    publication = material_claims.finalize_answer(proposal, ledger, CONTEXT, "", "en")
    return {"ledger": ledger, "publication": publication}


def test_the_web_fixture_is_the_publishers_output():
    built = _build()
    assert built["publication"]["status"] == "validated"
    assert [c.get("limit", {}).get("source") for c in built["publication"]["claims"]] == [
        "bodye_constant", "workbook", "workbook"]
    assert material_claims.validate_stored_publication(
        built["publication"], built["publication"]["rendered_text"], built["ledger"]
    ) == built["publication"]
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == built, (
        "the web fixture drifted from material_claims; regenerate it (see this "
        "module's docstring) and re-run the web tests")


def test_the_web_says_the_servers_words_for_a_bodye_constant():
    source = I18N.read_text(encoding="utf-8")
    web = re.findall(r'"publication\.limit\.bodye_constant":\s*"([^"]*)"', source)
    assert web == [material_claims._TEXT["en"]["bodye_constant_limit"],
                   material_claims._TEXT["es"]["bodye_constant_limit"]], (
        "i18n.tsx holds the en dictionary first, then es")


def test_the_web_recognises_a_saved_constant_by_the_dataset_the_toolkit_mints():
    """A ledger saved before #197 holds the fallback record with no
    `limit_source`, and `isBodyEConstantLimit` (lanes.ts) knows it by its dataset.
    That only works while the string is the one BOTH fallback call sites mint —
    `read_file`'s and `check_compliance`'s — and nothing else mints it."""
    web = re.findall(r'export const BODYE_CONSTANT_DATASET = "([^"]+)";',
                     LANES.read_text(encoding="utf-8"))
    assert len(web) == 1, "lanes.ts no longer declares BODYE_CONSTANT_DATASET"
    source = TOOLKIT.read_text(encoding="utf-8")
    sites = [m for m in re.finditer(r'record_ref\(\s*"([^"]+)"', source)
             if 'limit_source="bodye_constant"' in source[m.end():m.end() + 400]]
    assert len(sites) == 2, [m.group(0) for m in sites]
    assert {m.group(1) for m in sites} == {web[0]}
    # The dataset names ONLY those records: no other ref may share it, or the
    # web would call that one a constant too.
    assert source.count(f'"{web[0]}"') == 2


if __name__ == "__main__":  # pragma: no cover
    json.dump(_build(), sys.stdout, ensure_ascii=False, indent=2)
    print()
