"""Which PHPP this is, kept rather than discarded (W4.9, 2026-09-08).

THE DETECTION ALREADY RAN AND NOBODY KEPT IT
--------------------------------------------
`phpp_importer.detect_template_type` is called on every `extract()`, and
`phpp_graph_store`'s schema has carried `template_type`, `phpp_version` and
`language` columns since it was written — reading all three out of `meta`.
Nothing ever put them in `meta`. Measured 2026-09-08: every row of
`phpp_imports` has NULL in all three, for every workbook this platform has ever
imported, and only the tests had ever written them.

WHY IT IS NOT COSMETIC
----------------------
The platform's 110 fixed coordinates are the ENGLISH v10.6 sheet's. (The German
NAMED RANGES are correct on an English workbook — PHPP does not translate defined
names — but the coordinates are not.) On a German-language or v10.4 layout the
failure is silent: `check_compliance` finds no KPI cells and reports *"this
workbook does not expose the KPI cells needed"*, which a reader hears as "your
workbook is incomplete" rather than "this is a layout we do not map".

UNKNOWN IS NOT UNSUPPORTED
--------------------------
Every workbook already in the store predates this field. A refusal keyed on a
missing value would refuse the entire store on the deploy that introduced the
check, so an absent template takes the ordinary path.
"""
from __future__ import annotations

import pytest

from app import toolkit


# -- the layout rule ----------------------------------------------------------

def test_the_supported_layout_is_english_v10_6():
    assert toolkit._SUPPORTED_LAYOUT["language"] == "EN"
    assert toolkit._SUPPORTED_LAYOUT["phpp_version_prefix"] == "10.6"


@pytest.mark.parametrize("template", [
    {"language": "EN", "phpp_version": "10.6"},
    {"language": "en", "phpp_version": "10.6.1"},
    {"language": "English", "phpp_version": "10.6"},
])
def test_a_supported_layout_is_not_refused(template):
    assert toolkit._unsupported_layout(template) is None


def test_an_unknown_template_is_not_refused():
    """THE ONE A STRICT CHECK GETS WRONG. Every workbook compiled before this
    field existed reports nothing; refusing on absence refuses the whole store."""
    assert toolkit._unsupported_layout({}) is None
    assert toolkit._unsupported_layout({"template_type": "variants"}) is None
    assert toolkit._unsupported_layout({"phpp_version": "unknown"}) is None


def test_a_non_english_v10_6_layout_is_not_refused_by_metadata():
    assert toolkit._unsupported_layout({"language": "DE", "phpp_version": "10.6"}) is None


def test_an_older_version_is_refused_by_name():
    reason = toolkit._unsupported_layout({"language": "EN", "phpp_version": "10.4"})
    assert reason and "10.4" in reason and "10.6" in reason


def test_a_different_minor_version_is_not_a_supported_prefix():
    assert toolkit._unsupported_layout({"phpp_version": "10.60"}) is not None


def test_template_lookup_never_deserialises_the_graph(monkeypatch):
    from app import phpp_graph_store

    def no_graph(*args, **kwargs):
        pytest.fail("metadata lookup deserialised the full PHPP graph")

    monkeypatch.setattr(phpp_graph_store, "load", no_graph)
    monkeypatch.setattr(phpp_graph_store, "load_metadata", lambda fid: {
        "phpp_version": "10.6", "language": "en", "irrelevant": "ignored"})
    assert toolkit.workbook_template({"file_id": "renamed"}) == {
        "phpp_version": "10.6", "language": "en"}


def test_capabilities_keep_criteria_tools_for_supported_layout(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "EN", "phpp_version": "10.6"})
    capabilities = toolkit.workbook_capabilities({"file_id": "x"})
    assert capabilities["criteria_tools_available"] is True
    assert set(capabilities["criteria_tools"]) == toolkit.LAYOUT_TOOLS


def test_capabilities_keep_criteria_tools_for_a_localized_v10_6_layout(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.6"})
    capabilities = toolkit.workbook_capabilities({"file_id": "x"})
    assert capabilities["criteria_tools_available"] is True
    assert capabilities["criteria_tools"] == sorted(toolkit.LAYOUT_TOOLS)
    assert capabilities["localized"] is True


def test_capabilities_leave_unknown_layout_usable(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template", lambda ctx: {})
    capabilities = toolkit.workbook_capabilities({"file_id": "x"})
    assert capabilities["layout_known"] is False
    assert capabilities["criteria_tools_available"] is True


def test_capabilities_disable_criteria_tools_for_an_explicit_old_version(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.4"})
    capabilities = toolkit.workbook_capabilities({"file_id": "x"})
    assert capabilities["criteria_tools_available"] is False
    assert capabilities["criteria_tools"] == []


def test_the_refusal_payload_names_the_tool_and_the_layout(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.4"})
    out = toolkit._refuse_unsupported_layout({"file_id": "x"}, "check_compliance")
    assert out is not None
    # The code rides in `info`, which is the frozen failure shape:
    # `{message, info: {name, code}}` (evidence.error).
    assert out["info"]["code"] == "UNSUPPORTED_LAYOUT", out
    text = str(out)
    assert "check_compliance" in text
    assert "10.4" in text
    # It must say what still works — and `read_file` is no longer one of those
    # (W6.2): it reads the same coordinate map and refuses with the same code, so
    # naming it here would be a dead end dressed as a way forward.
    assert any(tool in text for tool in toolkit.MAP_FREE_TOOLS), \
        "the refusal does not say what still works"
    assert "read_file" not in text, \
        "the refusal points at read_file, which refuses on this same layout"


def test_a_supported_layout_produces_no_refusal(monkeypatch):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "EN", "phpp_version": "10.6"})
    assert toolkit._refuse_unsupported_layout({"file_id": "x"}, "kpi_breakdown") is None


# -- the two tools that need the coordinate map -------------------------------

def test_check_compliance_refuses_before_it_looks_for_cells_for_old_version(
    monkeypatch, tmp_path):
    """The refusal has to come BEFORE the coordinate lookup, or the user gets
    "no cells found" — which is the message this unit exists to replace."""
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.4"})
    path = tmp_path / "projekt.xlsx"
    path.write_bytes(b"not really a workbook")

    def _boom(*a, **k):
        raise AssertionError("check_compliance reached the session before refusing")

    monkeypatch.setattr(toolkit, "_session", _boom)
    out = toolkit.check_compliance({}, {"file_path": str(path), "file_id": "x"})
    assert (out.get("info") or {}).get("code") == "UNSUPPORTED_LAYOUT", out


def test_kpi_breakdown_is_not_refused_by_localized_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "DE", "phpp_version": "10.6"})
    path = tmp_path / "projekt.xlsx"
    path.write_bytes(b"not really a workbook")
    monkeypatch.setattr(toolkit, "_session", lambda *args: None)
    out = toolkit.kpi_breakdown({}, {"file_path": str(path), "file_id": "x"})
    assert (out.get("info") or {}).get("code") != "UNSUPPORTED_LAYOUT"


@pytest.mark.parametrize("tool", ["check_compliance", "kpi_breakdown"])
def test_an_unknown_template_does_not_block_the_tool(tool, monkeypatch, tmp_path):
    """ANTI-VACUITY, and the regression that would hurt most: a guard that
    refused on `{}` would break every workbook in the store."""
    monkeypatch.setattr(toolkit, "workbook_template", lambda ctx: {})
    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")
    reached = {"session": False}

    def _stop(*a, **k):
        reached["session"] = True
        return None

    monkeypatch.setattr(toolkit, "_session", _stop)
    out = getattr(toolkit, tool)({}, {"file_path": str(path), "file_id": "x"})
    assert reached["session"], f"{tool} refused a workbook with no template recorded"
    assert (out.get("info") or {}).get("code") != "UNSUPPORTED_LAYOUT"


# -- persistence --------------------------------------------------------------

def test_the_compile_records_the_template(tmp_path, monkeypatch):
    """`_template_meta` is what fills the three columns the schema always had."""
    from app import phpp_brain

    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")

    class _WB:
        pass

    monkeypatch.setattr("app.phpp_importer.PHPPWorkbook", lambda p: _WB())
    monkeypatch.setattr("app.phpp_importer.detect_template_type", lambda wb: {
        "template_type": "variants", "phpp_version": "10.6", "language": "EN",
        "confidence": 0.9, "sheet_count": 42})
    meta = phpp_brain._template_meta(str(book))
    assert meta == {"template_type": "variants", "phpp_version": "10.6",
                    "language": "EN"}, meta


def test_a_workbook_that_cannot_be_opened_does_not_break_the_compile(tmp_path,
                                                                    monkeypatch):
    """Detection is a nicety; a compile is not. It must degrade to `{}`."""
    from app import phpp_brain

    def _boom(path):
        raise OSError("not a zip file")

    monkeypatch.setattr("app.phpp_importer.PHPPWorkbook", _boom)
    assert phpp_brain._template_meta(str(tmp_path / "w.xlsx")) == {}


def test_a_detector_that_raises_does_not_break_the_compile(tmp_path, monkeypatch):
    from app import phpp_brain

    monkeypatch.setattr("app.phpp_importer.PHPPWorkbook", lambda p: object())
    monkeypatch.setattr("app.phpp_importer.detect_template_type",
                        lambda wb: (_ for _ in ()).throw(ValueError("no sheets")))
    assert phpp_brain._template_meta(str(tmp_path / "w.xlsx")) == {}


def test_the_store_still_has_the_three_columns_to_write_into():
    """ANTI-DRIFT. The columns predate the code that fills them by months; if the
    schema loses one, the write goes quiet again rather than failing."""
    from app import phpp_graph_store as store

    for column in ("template_type", "phpp_version", "language"):
        assert column in store._SCHEMA, f"phpp_imports lost its {column} column"


# -- the two wirings, which nothing else drove --------------------------------

def test_read_file_reports_the_template(monkeypatch, tmp_path):
    """`read_file` is where a reader finds out which workbook they uploaded.

    Nothing covered this: replacing `workbook_template(ctx)` with `{}` in the
    payload left every other test here green, because they all ask the helper
    directly.
    """
    from types import SimpleNamespace

    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")
    session = SimpleNamespace(
        graph=SimpleNamespace(nodes={}), path=str(path),
        knowledge=SimpleNamespace(named_ranges={}, labels={}, cell_context={}))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: {})
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {})
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"template_type": "variants",
                                     "phpp_version": "10.6", "language": "EN"})

    out = toolkit.read_file({}, {"file_path": str(path), "file_id": "x"})
    assert out["data"]["template"] == {"template_type": "variants",
                                       "phpp_version": "10.6",
                                       "language": "EN"}, out["data"]


# -- read_file is a map reader too (W6.2) -------------------------------------
#
# MEASURED BEFORE THE FIX, on a workbook whose layout is not the English v10.6
# the 110 fixed coordinates are written against:
#
#     read_file(...) -> kpis: [], error: None, 0 evidence refs
#
# `read_file` is the FIRST tool the system prompt tells the model to call, so on
# a German or v10.5 PHPP that empty list is the whole first impression of the
# file — and nothing in it says the coordinate map missed. `check_compliance`
# has refused this for a version mismatch since W4.9; these give `read_file` the
# same code, the same vocabulary and the same remedy, on both halves of the
# problem: the layout the METADATA declares, and the one only the SYMPTOM shows.

def _stub_workbook(monkeypatch, tmp_path, *, nodes, kpi_names, template):
    """A loaded file whose graph holds `nodes` and whose map holds `kpi_names`."""
    from types import SimpleNamespace

    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")
    session = SimpleNamespace(
        graph=SimpleNamespace(nodes=nodes), path=str(path),
        knowledge=SimpleNamespace(named_ranges={}, labels={}, cell_context={}))
    monkeypatch.setattr(toolkit, "_session", lambda args, ctx: session)
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_names", lambda: dict(kpi_names))
    monkeypatch.setattr(toolkit.phpp_bridge, "kpi_criteria", lambda: {})
    monkeypatch.setattr(toolkit.phpp_brain, "query", lambda s, q, **k: {})
    monkeypatch.setattr(toolkit, "workbook_template", lambda ctx: dict(template))
    return {"file_path": str(path), "file_id": "x"}


#: The English v10.6 coordinates. A German book's sheet is `Nachweis`, so every
#: one of them misses — which is the whole failure, expressed as data.
_EN_MAP = {"Verification!I36": "specific_heating_demand",
           "Verification!I37": "peak_heating_load"}


def test_read_file_refuses_a_german_layout_instead_of_returning_no_kpis(
        monkeypatch, tmp_path):
    """THE DEMO FAILURE. DE + v10.6 passes the metadata guard by design
    (`_unsupported_layout` refuses a version, never a language), so only the
    symptom can catch it: a non-empty map that resolved nothing."""
    ctx = _stub_workbook(
        monkeypatch, tmp_path,
        nodes={"Nachweis!I36": {"value": 15.2, "sheet": "Nachweis"}},
        kpi_names=_EN_MAP,
        template={"language": "DE", "phpp_version": "10.6"})

    out = toolkit.read_file({}, ctx)

    assert out["data"] is None, (
        "read_file returned a payload for a workbook whose KPI cells it never "
        f"found: {out.get('data')}")
    assert out["evidence"] == []
    assert (out.get("info") or {}).get("code") == "UNSUPPORTED_LAYOUT", out
    # The sentence has to carry the measurement and the detected layout, because
    # "no cells found" is the message this whole unit exists to replace.
    assert "2" in out["error"] and "language=DE" in out["error"], out["error"]
    assert any(tool in out["guidance"] for tool in toolkit.MAP_FREE_TOOLS)


def test_read_file_refuses_an_old_version_before_it_reads_a_coordinate(
        monkeypatch, tmp_path):
    """The metadata half, and it must fire BEFORE the lookup.

    A v10.4 book whose `Verification!I36` happens to exist holds something else
    there. Reading it and labelling it "Heating demand" is a true number on a
    false cause — the worst answer this platform can produce — so the refusal
    cannot wait to see whether the coordinate resolves.
    """
    monkeypatch.setattr(toolkit, "workbook_template",
                        lambda ctx: {"language": "EN", "phpp_version": "10.4"})
    path = tmp_path / "project.xlsx"
    path.write_bytes(b"not really a workbook")

    def _boom(*a, **k):
        raise AssertionError("read_file reached the session before refusing")

    monkeypatch.setattr(toolkit, "_session", _boom)

    out = toolkit.read_file({}, {"file_path": str(path), "file_id": "x"})

    assert (out.get("info") or {}).get("code") == "UNSUPPORTED_LAYOUT", out
    assert "10.4" in out["error"]


def test_read_file_still_briefs_a_supported_workbook(monkeypatch, tmp_path):
    """ANTI-VACUITY. A guard that refused whenever `kpis` was short would have
    taken the tool out on every healthy file, and both tests above would still
    be green."""
    ctx = _stub_workbook(
        monkeypatch, tmp_path,
        nodes={"Verification!I36": {"value": 15.2, "sheet": "Verification"}},
        kpi_names=_EN_MAP,
        template={"language": "EN", "phpp_version": "10.6"})

    out = toolkit.read_file({}, ctx)

    assert out.get("error") is None, out
    assert [k["kpi"] for k in out["data"]["kpis"]] == ["specific_heating_demand"]
    assert out["evidence"], "a KPI that resolved must still be citable"


def test_read_file_does_not_refuse_when_the_platform_maps_nothing(
        monkeypatch, tmp_path):
    """THE ONE A SYMPTOM CHECK GETS WRONG. An empty map is a brain that could
    not be loaded, not a workbook that failed to match: there is nothing to have
    missed, so blaming the file's layout would be an invented cause."""
    ctx = _stub_workbook(monkeypatch, tmp_path, nodes={}, kpi_names={},
                         template={"language": "EN", "phpp_version": "10.6"})

    out = toolkit.read_file({}, ctx)

    assert out.get("error") is None, out
    assert out["data"]["kpis"] == []


def test_the_save_carries_the_template_into_the_store(monkeypatch, tmp_path):
    """THE WIRING, and deleting it left every other test green.

    `_template_meta` returning the right dict is worth nothing if
    `_save_to_store` does not put it in `meta` — which is exactly where the three
    columns have been reading from, and finding nothing, since the schema was
    written.
    """
    from app import phpp_brain

    book = tmp_path / "w.xlsx"
    book.write_bytes(b"bytes")
    captured: dict = {}

    class _Store:
        @staticmethod
        def save(file_id, graph, knowledge, meta):
            captured.update(meta)

    monkeypatch.setattr(phpp_brain, "_graph_store", lambda: _Store)
    monkeypatch.setattr(phpp_brain, "_template_meta",
                        lambda path: {"template_type": "variants",
                                      "phpp_version": "10.6", "language": "EN"})
    phpp_brain._save_to_store("f1", "sha-abc", object(), object(), str(book))

    for key in ("template_type", "phpp_version", "language"):
        assert key in captured, (
            f"{key} never reached the store's meta — the column stays NULL: "
            f"{sorted(captured)}")
    assert captured["language"] == "EN"
