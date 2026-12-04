"""Membership-aware forward reachability through collapsed range nodes.

WHY THIS EXISTS.  ``formula_parse.RANGE_CAP`` collapses any formula reference
wider than 40 cells into a single synthetic range node, which leaves the member
cells with no edges of their own.  In the Margerita workbook that is 190,282 of
589,670 nodes with ``in_degree 0, out_degree 0`` — including every cell a user
would actually edit — so a forward cone from ``Variants!G839`` (n50) was one
node and ``trace_impact`` reported "affects nothing" for every real lever.

The fast tests below pin the routing rule on hand-built graphs.  The
``@pytest.mark.slow`` class at the bottom is the real gate: it compiles the
actual PHPP_EN_V10.6 Variants workbook and asserts the three seed cells reach
KPIs, that the three ranges known to be severed by PHPP's string-keyed joins
still reach none, and that the compiled DAG's edge count is byte-identical
before and after — membership is a traversal rule, never materialised edges.

``TestTempDirHygiene`` at the bottom covers this module's OTHER responsibility:
the one temp directory ``app/phpp_bridge`` creates for itself. It used to be a
bare ``mkdtemp(prefix="recalc_")`` — no PID stamp, no cleanup — and those tests
pin the properties that separate a tidy-up from deleting a live recalculation.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from app import phpp_bridge
from app.tool_schemas import CELL_FIELDS, PRECISION_STATES

pytestmark = pytest.mark.skipif(
    not phpp_bridge._PHPP_AVAILABLE, reason="phpp-graph extraction brain not importable"
)

# ── the real workbook: resolved by tests/workbooks.py, overridable by env ────
from tests.workbooks import PROJECT_WORKBOOK as MARGERITA  # noqa: E402

# The KPI this unit is measured against — specific space heating demand.
HEATING = "Verification!I36"


# ── synthetic graph helpers ──────────────────────────────────────────────────

def _model(nodes: list[str], edges: list[tuple[str, str]], values: dict | None = None):
    """A minimal GraphModel: node ids + edges, no workbook required."""
    model = phpp_bridge._graph_engine.GraphModel()
    values = values or {}
    for coord in nodes:
        sheet, cell = coord.split("!", 1)
        model.nodes[coord] = {
            "id": coord, "sheet": sheet, "cell": cell,
            "value": values.get(coord), "formula": None,
            "taxonomy": "LEAF_INPUT", "category": "CATEGORY_A",
            "in_degree": 0, "out_degree": 0, "named_range": None,
        }
        model.graph.add_node(coord)
    for u, v in edges:
        model.graph.add_edge(u, v)
    return model


def _variant_row_model():
    """The Variants row-mirror pattern in miniature.

    ``Variants!G50`` has no edges of its own; the sweep row ``F50:DA50`` is what
    ``Variants!E50 = INDEX(F50:DA50, $E$9+1)`` reads, and E50 feeds the KPI.
    """
    return _model(
        nodes=["Variants!F50:DA50", "Variants!E50", "Ventilation!D23", HEATING,
               "Variants!E8", "Variants!E9"],
        edges=[("Variants!F50:DA50", "Variants!E50"),
               ("Variants!E50", "Ventilation!D23"),
               ("Ventilation!D23", HEATING)],
        values={"Variants!E8": "1-Baseline", "Variants!E9": 1, HEATING: 12.5},
    )


# ── the membership index ─────────────────────────────────────────────────────

class TestMembershipIndex:

    def test_row_mirror_and_column_block_are_indexed(self):
        model = _model(
            nodes=["Variants!F50:DA50", "Windows!AW23:AW175", "Sheet1!A1"],
            edges=[],
        )
        index = phpp_bridge._analysis.membership_index(model)
        assert index["indexed"] == 2
        assert index["skipped_2d"] == 0
        assert ("Variants", 50) in index["row"]
        assert ("Windows", 49) in index["col"]  # AW -> 49

    def test_two_dimensional_lookup_tables_are_reported_not_membership_hopped(self):
        """A 2-D block is a string-keyed lookup table.

        PHPP joins assemblies to the envelope with ``INDEX/MATCH`` on a
        designation string.  Such a table is never given a *membership* hop (the
        1-D index still excludes it — ``indexed == 0``), but it IS returned by
        ``membership_ranges`` so the caller can route the table seed through the
        value-mediated join instead of staying silently severed.
        """
        model = _model(nodes=["U-values!L8:R1265", "Variants!B370:DA421"], edges=[])
        index = phpp_bridge._analysis.membership_index(model)
        assert index["indexed"] == 0
        assert index["skipped_2d"] == 2
        assert phpp_bridge.membership_ranges(model, "U-values!M20") == ["U-values!L8:R1265"]

    def test_membership_found_for_a_cell_that_is_not_a_graph_node(self):
        """An empty cell inside a collapsed range is still a cell a user types into.

        ``Variants!G1017`` (the heat-pump selection) is absent from the compiled
        DAG entirely, so a lookup keyed on graph nodes would answer "unknown".
        """
        model = _variant_row_model()
        assert "Variants!G50" not in model.graph
        assert phpp_bridge.membership_ranges(model, "Variants!G50") == ["Variants!F50:DA50"]

    def test_cell_outside_the_span_is_not_a_member(self):
        model = _variant_row_model()
        assert phpp_bridge.membership_ranges(model, "Variants!A50") == []   # left of F
        assert phpp_bridge.membership_ranges(model, "Variants!G51") == []   # wrong row

    def test_index_is_memoized_on_the_model(self):
        model = _variant_row_model()
        first = phpp_bridge._analysis.membership_index(model)
        assert phpp_bridge._analysis.membership_index(model) is first


# ── the traversal ────────────────────────────────────────────────────────────

class TestMembershipForwardCone:

    def test_isolated_cell_reaches_the_kpi_through_its_range(self):
        model = _variant_row_model()
        assert phpp_bridge.forward_cone(model, ["Variants!E50"]) != set()
        # The cell itself has no edges at all — the whole reported bug.
        assert phpp_bridge.forward_cone(model, ["Variants!G50"]) == set()

        result = phpp_bridge.membership_forward_cone(model, ["Variants!G50"])
        assert HEATING in result["cone"]
        assert result["reached_via"][HEATING] == ("Variants!F50:DA50",)
        assert result["hops"][HEATING] == 1

    def test_a_result_that_used_a_hop_is_marked_table_not_exact(self):
        model = _variant_row_model()
        row = phpp_bridge.reachable_kpis(model, ["Variants!G50"])["kpis"][0]
        assert row["precision"] == "table"
        assert row["reached_via"] == ["Variants!F50:DA50"]

    def test_a_formula_edge_result_stays_exact(self):
        """Membership must never downgrade a claim the formula graph can make."""
        model = _variant_row_model()
        row = phpp_bridge.reachable_kpis(model, ["Ventilation!D23"])["kpis"][0]
        assert row["precision"] == "exact"
        assert row["reached_via"] == []
        assert row["hops"] == 0

    def test_exactness_wins_when_both_routes_exist(self):
        """A node on both an exact and a shorter table route is reported exact.

        The two-phase walk (pure cone first, hops after) is what guarantees it;
        a single BFS would label whichever path it happened to pop first.
        """
        model = _model(
            nodes=["Variants!F50:DA50", "Variants!E50", "Sheet1!B1", HEATING],
            edges=[("Variants!F50:DA50", "Variants!E50"),
                   ("Variants!E50", HEATING),
                   ("Sheet1!B1", HEATING)],
        )
        # B1 reaches the KPI by a real edge, and is also a member of nothing.
        result = phpp_bridge.membership_forward_cone(model, ["Sheet1!B1"])
        assert HEATING in result["exact"]
        assert HEATING not in result["reached_via"]

    def test_max_hops_zero_disables_membership_entirely(self):
        model = _variant_row_model()
        result = phpp_bridge.membership_forward_cone(model, ["Variants!G50"], max_hops=0)
        assert result["cone"] == {"Variants!G50"}
        assert result["ranges_used"] == []

    def test_multi_hop_chain_is_reported_in_order(self):
        """Variant row mirror -> variant column block -> table column aggregate.

        This is the real glazing chain (``Variants!G604`` -> KPI): three hops,
        and the reader is owed all three, not just the first.
        """
        model = _model(
            nodes=["Variants!F50:DA50", "Variants!E50", "Variants!E40:E80",
                   "Windows!AW23", "Windows!AW23:AW175", HEATING],
            edges=[("Variants!F50:DA50", "Variants!E50"),
                   ("Variants!E40:E80", "Windows!AW23"),
                   ("Windows!AW23:AW175", HEATING)],
        )
        result = phpp_bridge.membership_forward_cone(model, ["Variants!G50"])
        assert result["reached_via"][HEATING] == (
            "Variants!F50:DA50", "Variants!E40:E80", "Windows!AW23:AW175")
        assert result["hops"][HEATING] == 3

    def test_hop_budget_cuts_the_chain(self):
        model = _model(
            nodes=["Variants!F50:DA50", "Variants!E50", "Variants!E40:E80",
                   "Windows!AW23", "Windows!AW23:AW175", HEATING],
            edges=[("Variants!F50:DA50", "Variants!E50"),
                   ("Variants!E40:E80", "Windows!AW23"),
                   ("Windows!AW23:AW175", HEATING)],
        )
        result = phpp_bridge.membership_forward_cone(model, ["Variants!G50"], max_hops=2)
        assert HEATING not in result["cone"]

    def test_range_seed_is_not_given_membership(self):
        """Seeding a range node walks formula edges only — no hop from a range."""
        model = _variant_row_model()
        result = phpp_bridge.membership_forward_cone(model, ["Variants!F50:DA50"])
        assert result["ranges_used"] == []
        assert result["cone"] == result["exact"]

    def test_unknown_seed_is_an_empty_answer_not_a_crash(self):
        model = _variant_row_model()
        result = phpp_bridge.membership_forward_cone(model, ["Nowhere!ZZ999"])
        assert result["cone"] == {"Nowhere!ZZ999"}
        assert phpp_bridge.reachable_kpis(model, ["Nowhere!ZZ999"])["kpi_count"] == 0

    def test_range_budget_truncates_instead_of_exploding(self):
        model = _variant_row_model()
        result = phpp_bridge._analysis.forward_cone_membership(
            model, ["Variants!G50"], max_ranges=0)
        assert result["truncated"] is True
        assert result["ranges_used"] == []


# ── the provenance contract (tool_schemas.CELL_FIELDS) ───────────────────────

class TestProvenanceContract:

    def test_variant_mediated_result_records_what_it_was_resolved_under(self):
        """A Variants hop is only valid while ``E8``/``E9`` hold.

        Every Variants row mirror is read as ``INDEX(F{r}:DA{r}, $E$9+1)``, so
        the target column is a function of the active variant.  Recording the
        selection is what lets a later write refuse rather than write to the
        wrong column.
        """
        model = _variant_row_model()
        result = phpp_bridge.reachable_kpis(model, ["Variants!G50"])
        assert result["variant_dependent"] is True
        assert result["resolved_under"] == {"Variants!E8": "1-Baseline", "Variants!E9": 1}
        assert result["kpis"][0]["resolved_under"]["Variants!E9"] == 1

    def test_exact_result_is_not_variant_qualified(self):
        model = _variant_row_model()
        result = phpp_bridge.reachable_kpis(model, ["Ventilation!D23"])
        assert result["variant_dependent"] is False
        assert result["kpis"][0]["resolved_under"] == {}

    def test_non_variant_hop_is_not_variant_qualified(self):
        model = _model(
            nodes=["Windows!AW23:AW175", HEATING],
            edges=[("Windows!AW23:AW175", HEATING)],
        )
        result = phpp_bridge.reachable_kpis(model, ["Windows!AW99"])
        assert result["kpis"][0]["precision"] == "table"
        assert result["variant_dependent"] is False
        assert result["resolved_under"] == {}

    def test_selection_dependence_is_judged_per_row_not_per_traversal(self):
        """One Variants hop in the walk must not caveat an unrelated target.

        ``Verification!I36`` here is reached only through a Windows column
        aggregate; qualifying it with the active variant would claim a
        dependence the route does not have.
        """
        model = _model(
            nodes=["Variants!F50:DA50", "Variants!E50", "Verification!I43",
                   "Windows!AW23:AW175", HEATING, "Variants!E8", "Variants!E9"],
            edges=[("Variants!F50:DA50", "Variants!E50"),
                   ("Variants!E50", "Verification!I43"),
                   ("Windows!AW23:AW175", HEATING)],
            values={"Variants!E8": "1-Baseline", "Variants!E9": 1},
        )
        rows = {r["coordinate"]: r
                for r in phpp_bridge.reachable_kpis(
                    model, ["Variants!G50", "Windows!AW99"])["kpis"]}
        assert rows["Verification!I43"]["resolved_under"] == {
            "Variants!E8": "1-Baseline", "Variants!E9": 1}
        assert rows[HEATING]["reached_via"] == ["Windows!AW23:AW175"]
        assert rows[HEATING]["resolved_under"] == {}

    def test_rows_use_the_shared_cell_shape(self):
        model = _variant_row_model()
        row = phpp_bridge.reachable_kpis(model, ["Variants!G50"])["kpis"][0]
        for field in ("coordinate", "sheet", "value", "precision",
                      "reached_via", "resolved_under"):
            assert field in CELL_FIELDS, f"{field} must stay in the shared contract"
            assert field in row
        assert row["precision"] in PRECISION_STATES

    def test_this_unit_never_claims_joined_precision(self):
        """``joined`` is reserved for a resolved INDEX/MATCH — not this unit."""
        model = _variant_row_model()
        rows = phpp_bridge.reachable_kpis(model, ["Variants!G50"])["kpis"]
        assert all(r["precision"] in ("exact", "table") for r in rows)


# ── temp-directory hygiene ───────────────────────────────────────────────────
#
# Everything below runs on the CONFIGURED temp root (`PLATFORM_SWEEP_DIR` pointed at
# `tmp_path`), which is the same root `recalc._mkdtemp` writes into and
# `recalc._reap_stale` scans — so a test can build the exact directory shape it
# wants to judge without touching the developer's real temp directory.
#
# The leak assertions still watch BOTH roots, because the point of the fix is
# that the canary now writes into the configured one. Measured: with
# `PLATFORM_SWEEP_DIR` set, the pre-fix `tempfile.mkdtemp` call still landed in the
# PLATFORM temp dir, so a test that looked only at `tmp_path` would have passed
# against the bug. `_TempWatch` therefore diffs both roots against a snapshot —
# a diff and not a count, because the platform temp dir belongs to the machine.


def _dead_pid() -> int:
    """A PID that is provably gone: start a process, wait for it, keep the number."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _raiser(exc: Exception):
    def _boom(*_a, **_kw):
        raise exc
    return _boom


def _our_temp_dirs(configured_root: Path) -> list[Path]:
    """Every directory of ours in BOTH roots the canary could possibly write to.

    Both, because the pre-fix body called ``tempfile.mkdtemp`` directly and so
    ignored ``PLATFORM_SWEEP_DIR``: looking only at the configured root would pass
    against exactly the bug these tests exist to catch.
    """
    configured = configured_root.resolve()
    roots = {configured, Path(tempfile.gettempdir()).resolve()}
    found: list[Path] = []
    for root in roots:
        try:
            entries = list(root.iterdir())
        except OSError:  # pragma: no cover — a root that vanished has nothing in it
            continue
        found += [p for p in entries
                  if p.name.startswith(phpp_bridge._TEMP_PREFIX) and p.is_dir()
                  and (root == configured or not _another_process_owns(p.name))]
    return found


def _another_process_owns(name: str) -> bool:
    """Whether a shared-temp dir carries ANOTHER process's PID stamp.

    The platform temp dir is shared by every xdist worker, and each stamps its
    dirs ``recalc_<pid>_…`` (`recalc._mkdtemp`). A worker recalculating while this
    test ran made one there, and CI read it as this test's leak (2026-09-30:
    ``…96_n5l3o6kp`` on a worker whose PID did not end in 96). A dir stamped with
    OUR pid, or not stamped at all — the pre-fix bare-``mkdtemp`` shape these
    tests exist to catch — still counts.
    """
    stamp = name[len(phpp_bridge._TEMP_PREFIX):].split("_", 1)[0]
    return stamp.isdigit() and int(stamp) != os.getpid()


class _TempWatch:
    """New directories of ours since the test started, in either root.

    Relative to a "before" snapshot because the platform temp dir belongs to the
    whole machine: the developer's own leftovers must not be read as this test's.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._before = {p.resolve() for p in _our_temp_dirs(root)}

    def leaked(self) -> list[Path]:
        now = {p.resolve() for p in _our_temp_dirs(self.root)}
        return sorted(now - self._before)


class TestTempDirHygiene:
    """``recalc_canary`` made a temp directory per call and removed none of them.

    Measured before the fix, on a Windows dev box with no LibreOffice — so the
    canary fails at ``recalc_workbook``, which is the path a soffice-less
    deployment takes on every call: one ``recalc_canary(force=True)`` left
    ``recalc_ru_mzpxr/canary.xlsx``, 4,830 bytes. Small per call, but
    ``GET /status?canary=1`` reaches that line from an HTTP route, and on that
    same soffice-less box nothing else on the path reaps — wave 0 put the reaper
    inside ``recalc_with_libreoffice``, which refusal never reaches.
    """

    @pytest.fixture(autouse=True)
    def watch(self, tmp_path, monkeypatch):
        """A private temp root, a leak watcher, and a ``_canary_cache`` restore.

        Deliberately NOT asserting "no leaks" on the way out: several tests here
        leave a directory behind on purpose, because proving one is *not* reaped
        is half the contract. The tests about leaking assert ``watch.leaked()``
        in their own body, so a leak reads as a failure of the test that names it
        rather than as a teardown error somewhere after it.
        """
        monkeypatch.setenv("PLATFORM_SWEEP_DIR", str(tmp_path))
        watcher = _TempWatch(tmp_path)
        saved = dict(phpp_bridge._canary_cache)
        try:
            yield watcher
        finally:
            phpp_bridge._canary_cache.clear()
            phpp_bridge._canary_cache.update(saved)

    # ── the reaper's two rules ───────────────────────────────────────────────

    def test_a_stale_dir_owned_by_a_dead_pid_is_reaped(self, tmp_path):
        """FRESH mtime, dead owner. Only the PID rule can collect this one.

        The age rule (6 h) protects it, so a pass here is the PID stamp doing
        work and nothing else — which is the whole point of stamping it.
        """
        dead = _dead_pid()
        assert phpp_bridge._recalc._pid_alive(dead) is False, (
            f"recalc._pid_alive({dead}) still reports alive for a waited-on "
            "child — the reaper's PID half cannot fire, and the 6 h age rule is "
            "carrying it alone")
        stale = tmp_path / f"recalc_{dead}_aaaaaa"
        stale.mkdir()
        (stale / "canary.xlsx").write_bytes(b"x" * 4830)

        assert phpp_bridge.reap_temp_dirs() >= 1
        assert not stale.exists()

    def test_a_dir_owned_by_a_live_pid_is_not_reaped(self, tmp_path):
        """Our own recalculation, mid-run. Deleting this is the dangerous failure."""
        live = tmp_path / f"recalc_{os.getpid()}_bbbbbb"
        live.mkdir()
        (live / "canary.xlsx").write_bytes(b"x" * 4830)

        phpp_bridge.reap_temp_dirs()
        assert live.exists()
        assert (live / "canary.xlsx").exists()

    def test_a_dir_that_is_not_ours_is_never_touched(self, tmp_path):
        """The reaper is scoped by prefix — the temp root is shared with everyone."""
        other = tmp_path / "something_else_eeeeee"
        other.mkdir()
        phpp_bridge.reap_temp_dirs()
        assert other.exists()

    def test_an_unstamped_dir_is_still_judged_by_age_alone(self, tmp_path):
        """Directories created before the PID stamp existed keep the old rule.

        ``recalc._owner_pid`` answers ``None`` for them, and ``None`` must read as
        "cannot judge the owner", never as "the owner is gone".
        """
        fresh = tmp_path / "recalc_cccccc"
        fresh.mkdir()
        old = tmp_path / "recalc_dddddd"
        old.mkdir()
        stamp = time.time() - 7 * 3600      # older than recalc._REAP_AGE_S (6 h)
        os.utime(old, (stamp, stamp))

        phpp_bridge.reap_temp_dirs()
        assert fresh.exists()
        assert not old.exists()

    # ── the wrapper's contract: it never raises into the caller ──────────────

    def test_the_reaper_never_raises_into_the_caller(self, monkeypatch):
        """Every caller is a health check. A tidy-up must not fail ``/status``."""
        monkeypatch.setattr(phpp_bridge, "_recalc", None)
        assert phpp_bridge.reap_temp_dirs() == 0

        class _RenamedAway:
            pass
        monkeypatch.setattr(phpp_bridge, "_recalc", _RenamedAway)
        assert phpp_bridge.reap_temp_dirs() == 0

        class _Explodes:
            _reap_stale = staticmethod(
                _raiser(OSError("temp root vanished mid-scan")))
        monkeypatch.setattr(phpp_bridge, "_recalc", _Explodes)
        assert phpp_bridge.reap_temp_dirs() == 0

    # ── the directory this module creates ────────────────────────────────────

    def test_the_canary_temp_dir_carries_our_pid_and_lands_in_the_reaped_root(
            self, tmp_path):
        """Both halves of the contract. Either one alone leaves the leak open.

        Without the PID the reaper cannot tell abandoned from in-use; outside the
        configured root the reaper never sees the directory at all, because it
        scans exactly one root.
        """
        created = phpp_bridge._temp_dir()
        try:
            assert created.parent == tmp_path
            assert phpp_bridge._recalc._owner_pid(
                created.name, phpp_bridge._TEMP_PREFIX) == os.getpid()
        finally:
            shutil.rmtree(created, ignore_errors=True)

    def test_temp_dir_still_stamps_the_pid_with_no_brain(self, monkeypatch):
        """Brain absent: the canary still builds a workbook before it finds out.

        The configured root is lost on this path — honestly, since with no
        ``recalc`` module there is no reaper to agree with — but the name must
        still say whose it is.
        """
        monkeypatch.setattr(phpp_bridge, "_recalc", None)
        created = phpp_bridge._temp_dir()
        try:
            assert created.name.startswith(f"recalc_{os.getpid()}_")
        finally:
            shutil.rmtree(created, ignore_errors=True)

    # ── end to end: a canary leaves nothing behind ───────────────────────────

    def test_a_normal_recalculation_cleans_up_after_itself(self, watch, monkeypatch):
        """The success path, with the recalc stubbed (this box has no soffice).

        The stub stands in for ``recalc_with_libreoffice``'s real behaviour: it
        writes its output into a temp directory OF ITS OWN, which that function
        does not delete. Both directories have to be gone afterwards, and the
        source workbook has to still exist at the moment the recalc reads it —
        which is what pins the cleanup to ``finally`` rather than to a line that
        happens to run early.
        """
        seen: dict = {}

        def fake_recalc_workbook(path):
            path = Path(path)
            seen["src_existed"] = path.exists()
            out_dir = phpp_bridge._recalc._mkdtemp(phpp_bridge._TEMP_PREFIX)
            out = Path(out_dir) / "canary.xlsx"
            out.write_bytes(b"recalculated")
            return out

        monkeypatch.setattr(phpp_bridge, "recalc_workbook", fake_recalc_workbook)
        # BOTH cells the canary asks for. It checks the arithmetic (`A2 == 6`)
        # AND the grid (`A3 == 42`, a value round-tripped through `AMK1`, past
        # LibreOffice's old 1,024-column limit — W4.5). A stub that answers only
        # the first fails the canary for a reason that has nothing to do with
        # temp-directory hygiene, which is what this class is about.
        monkeypatch.setattr(phpp_bridge, "read_values",
                            lambda p, coords=None: {"Sheet!A2": 6, "Sheet!A3": 42})

        result = phpp_bridge.recalc_canary(force=True)

        assert result["ok"] is True, result["error"]
        assert seen["src_existed"] is True
        assert watch.leaked() == [], "temp dirs left behind after a successful canary"

    def test_a_canary_leaves_nothing_behind_when_the_engine_is_down(
            self, watch, monkeypatch):
        """The exact measured regression: refusal above ``recalc_with_libreoffice``.

        This is the path a deployment without LibreOffice takes on EVERY
        ``/status?canary=1``, and before the fix it left one directory per call.
        """
        monkeypatch.setattr(phpp_bridge, "recalc_workbook", _raiser(
            phpp_bridge.RecalcUnavailable("LibreOffice (soffice) not found on PATH")))

        result = phpp_bridge.recalc_canary(force=True)

        assert result["ok"] is False
        assert "soffice" in (result["error"] or "")
        assert watch.leaked() == [], "temp dirs left behind after a failed canary"

    def test_a_canary_reaps_abandoned_dirs_even_when_the_engine_is_down(
            self, watch, tmp_path, monkeypatch):
        """Where the reap has to live: below the refusal, not inside the recalc.

        Wave 0 reaps at the top of ``recalc_with_libreoffice``. On a box with no
        soffice that function is never entered, so without this call the canary
        both littered and never collected.

        Skips rather than fails on a liveness probe that says "alive", unlike
        ``test_a_stale_dir_owned_by_a_dead_pid_is_reaped`` above: that test IS
        the PID rule and must go red if the probe stops working, this one is
        about WHERE the reap is called from and has nothing to say about it.
        """
        dead = _dead_pid()
        if phpp_bridge._recalc._pid_alive(dead):
            pytest.skip("could not obtain a provably-dead pid")
        abandoned = tmp_path / f"recalc_{dead}_ffffff"
        abandoned.mkdir()
        monkeypatch.setattr(phpp_bridge, "recalc_workbook", _raiser(
            phpp_bridge.RecalcUnavailable("LibreOffice (soffice) not found on PATH")))

        phpp_bridge.recalc_canary(force=True)

        assert not abandoned.exists()
        assert watch.leaked() == [], "collected the old litter and made new litter"

    def test_the_canary_does_not_delete_an_output_dir_that_is_not_ours(
            self, tmp_path, monkeypatch):
        """The guard on the second rmtree, stated as a test.

        If ``recalc_workbook`` ever returns a path somewhere we did not create,
        the canary must leave that directory alone. Losing the tidy-up is a
        recoverable leak; deleting somebody else's directory is not.
        """
        foreign = tmp_path / "not_a_temp_dir_of_ours"
        foreign.mkdir()
        (foreign / "canary.xlsx").write_bytes(b"recalculated")
        monkeypatch.setattr(phpp_bridge, "recalc_workbook",
                            lambda path: foreign / "canary.xlsx")
        # BOTH cells the canary asks for. It checks the arithmetic (`A2 == 6`)
        # AND the grid (`A3 == 42`, a value round-tripped through `AMK1`, past
        # LibreOffice's old 1,024-column limit — W4.5). A stub that answers only
        # the first fails the canary for a reason that has nothing to do with
        # temp-directory hygiene, which is what this class is about.
        monkeypatch.setattr(phpp_bridge, "read_values",
                            lambda p, coords=None: {"Sheet!A2": 6, "Sheet!A3": 42})

        phpp_bridge.recalc_canary(force=True)

        assert (foreign / "canary.xlsx").exists()


# ── the real workbook ────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def graph():
    """The real workbook, compiled once for the whole module (~30 s)."""
    if not MARGERITA.exists():
        pytest.skip("Margerita workbook not available")
    return phpp_bridge.compile_graph(MARGERITA)


@pytest.mark.slow
class TestMargeritaWorkbook:
    """The gate, against the actual project file."""

    @pytest.mark.parametrize("coord,expected_range,min_kpis", [
        ("Variants!G839", "Variants!F839:DA839", 1),    # n50 airtightness
        ("Variants!G604", "Variants!F604:DA604", 1),    # glazing choice
        ("Variants!G1017", "Variants!F1017:DA1017", 1),  # heat-pump selection
    ])
    def test_seed_cells_reach_a_kpi_through_a_named_range(
            self, graph, coord, expected_range, min_kpis):
        # Precondition: this is exactly the bug — the cell has no edges of its own.
        assert graph.graph.in_degree(coord) == 0 if coord in graph.graph else True
        assert phpp_bridge.forward_cone(graph, [coord]) <= {coord}

        result = phpp_bridge.reachable_kpis(graph, [coord])
        assert result["kpi_count"] >= min_kpis, f"{coord} still reaches no KPI"
        for row in result["kpis"]:
            assert row["precision"] == "table"
            assert row["reached_via"], "a table result must name the range it routed through"
            assert row["reached_via"][0] == expected_range
            assert row["resolved_under"].get("Variants!E9") is not None

    def test_heating_demand_is_reached_from_the_airtightness_cell(self, graph):
        result = phpp_bridge.reachable_kpis(graph, ["Variants!G839"])
        by_coord = {r["coordinate"]: r for r in result["kpis"]}
        assert HEATING in by_coord
        assert by_coord[HEATING]["hops"] == 1
        assert by_coord[HEATING]["reached_via"] == ["Variants!F839:DA839"]

    @pytest.mark.parametrize("range_node", [
        "U-values!L8:R1265",     # the U-value block, mirrored into Components
        "Variants!B370:DA421",   # the lambda sweep, looked up into the U-values assembly
    ])
    def test_join_reconnects_the_assembly_tables(self, graph, range_node):
        """A value-verified positive, not a fabricated one.

        Both 2-D lookup tables now reach KPIs through the Components -> Areas
        ``INDEX``/``MATCH`` join this unit resolved at current values.  The route
        is honest — the selected cell's cached value reproduces the consumer's —
        and is reported ``precision: joined`` with the table cells in
        ``reached_via``.
        """
        result = phpp_bridge.reachable_kpis(graph, [range_node])
        assert result["kpi_count"] >= 1, f"{range_node} still reaches no KPI"
        assert any(row["precision"] == "joined" for row in result["kpis"])
        assert any("Components!" in marker
                   for row in result["kpis"] for marker in row["reached_via"])

    def test_the_designation_label_range_stays_negative(self, graph):
        """``Areas!AA41:AA141`` is the designation labels.

        Its route to the envelope is the *string-keyed selection* (label -> MATCH
        -> INDEX row selector), not a value-verified join: a label does not carry
        the U-value it selects.  It must stay severed.
        """
        assert phpp_bridge.reachable_kpis(graph, ["Areas!AA41:AA141"])["kpi_count"] == 0

    def test_a_roof_lambda_cell_stays_honestly_unreachable(self, graph):
        """``Variants!G374`` is a roof lambda whose route runs through the
        U-values assembly join. It must NOT acquire a KPI from this unit."""
        assert phpp_bridge.reachable_kpis(graph, ["Variants!G374"])["kpi_count"] == 0

    def test_traversal_adds_no_edges_to_the_compiled_graph(self, graph):
        """Membership is a traversal rule. The DAG must be untouched."""
        before = graph.graph.number_of_edges()
        for coord in ("Variants!G839", "Variants!G604", "Variants!G1017",
                      "Variants!E9", "Windows!F23"):
            phpp_bridge.reachable_kpis(graph, [coord])
        assert graph.graph.number_of_edges() == before

    def test_a_formula_wired_cell_is_still_reported_exact(self, graph):
        """``Ventilation!M23`` reaches the KPIs by real edges; hops must not
        relabel it."""
        rows = phpp_bridge.reachable_kpis(graph, ["Ventilation!M23"])["kpis"]
        assert rows and all(r["precision"] == "exact" for r in rows)
        assert all(r["reached_via"] == [] for r in rows)
