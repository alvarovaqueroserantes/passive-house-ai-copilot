"""The lever vocabulary is a contract, and this is what makes it one.

``app/lever_spec.py`` holds the 23 levers, the nine ``kind`` values and the two
keyword tables that used to be private module-level data inside
``app/phpp_graph_eval.py``.  Extracting them buys three things, and each one is
worthless unless something can fail:

1. **No cycle.**  A contract module that imports back into the package turns its
   own validation into a startup crash on the VPS, which auto-deploys from
   ``main``.  :func:`test_the_contract_module_imports_nothing_from_the_package`
   asserts that in a *bare interpreter*, because an in-process import proves
   nothing once the rest of ``app`` is already loaded.
2. **One object, not a copy.**  ``toolkit`` and ``change_plan`` read
   ``phpp_graph_eval._LEVER_SPECS`` by attribute at 16 sites.  A copy would pass
   every shallow test and diverge the first time either half was edited.
3. **The vocabulary checks itself where it is declared.**  ``_validate`` runs at
   import; the tests below prove each of its nine clauses actually fires, and
   that the two production defects the module docstring records are refused.

The defects, both measured on the real EN V10.6 workbook and both recorded in
``CLAUDE.md``:

* ``ventilation_hr_efficiency`` was a ``scalar`` writing
  ``Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet``, a name that resolves
  to ``Ventilation!K86:M86`` — the text ``"1-Inside thermal envelope"``.  Writing
  ``0.90`` there was accepted, reported ``not_writable: []`` and a **verified**
  recalc, and returned heating +25.5 kWh/(m²a) with PER −94.0.
* ``wall_u: 0.022`` was *described* as the insulation layer's λ and *executed*
  as a target U-value: 175 → 600 mm of the same mineral wool, under an answer
  that said "λ → 0.022 (PIR)".
"""
from __future__ import annotations

import ast
import copy
import re
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from app import lever_spec, phpp_graph_eval
from tests.workbooks import PROJECT_WORKBOOK

AI_SVC = Path(__file__).resolve().parents[1]
EVAL_SRC = AI_SVC / "app" / "phpp_graph_eval.py"

#: ``_apply_changes`` dispatches on ``kind`` with an ``if/elif`` chain whose
#: final ``else`` is the scalar path.  ``scalar`` is therefore the ONE kind the
#: dispatch never names out loud — which is exactly why an unrecognised kind is
#: not an error there but a number written into a cell.
_EXECUTOR_FALLBACK_KIND = "scalar"


def _mutated(lever: str, **overrides) -> dict:
    """The live table with one lever changed — the shape a real edit has."""
    table = copy.deepcopy(dict(lever_spec.LEVER_SPECS))
    table[lever] = {**table[lever], **overrides}
    return table


# ── 1. the trap the plan names: a cycle here is a startup crash ───────────────


def test_the_contract_module_imports_nothing_from_the_package():
    """A bare interpreter must be able to import it, alone.

    ``app.lever_spec`` validates itself at import.  If it reached back into the
    package — ``toolkit``, ``phpp_graph_eval``, ``settings`` — the cycle would
    surface as an ``ImportError`` the first time the service started, on a box
    that deploys automatically from ``main``.  Importing it from inside this
    process cannot show that: ``app.phpp_graph_eval`` is already in
    ``sys.modules`` by the time the test body runs, so the cycle would resolve.
    """
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; import app.lever_spec as m; "
         "print(len(m.LEVER_SPECS)); "
         "print(sorted(k for k in sys.modules if k == 'app' or k.startswith('app.')))"],
        cwd=str(AI_SVC), capture_output=True, text=True, timeout=120)

    assert proc.returncode == 0, (
        f"`python -c 'import app.lever_spec'` failed — the contract module does "
        f"not stand alone:\n{proc.stderr}")
    count, loaded = proc.stdout.strip().splitlines()
    assert int(count) == 23
    assert ast.literal_eval(loaded) == ["app", "app.lever_spec"], (
        f"importing the contract pulled in {ast.literal_eval(loaded)} — it must "
        f"import nothing from the package, or its own validation becomes a "
        f"startup crash")


# ── 2. one object, so every cross-module lookup resolves identically ─────────


def test_phpp_graph_eval_rebinds_the_same_objects_not_copies():
    """``toolkit`` and ``change_plan`` read these through ``phpp_graph_eval``.

    They are read-only there (no ``.update`` / ``.pop`` / ``setattr`` site
    exists), so sharing one object is safe — and it is the whole point: a copy
    would satisfy an equality test on the day it landed and drift on the next
    edit to either half.
    """
    assert phpp_graph_eval._LEVER_SPECS is lever_spec.LEVER_SPECS
    assert phpp_graph_eval._ROLE_KEYWORDS is lever_spec.ROLE_KEYWORDS
    assert phpp_graph_eval._INSULATION_HINTS is lever_spec.INSULATION_HINTS


def test_every_role_still_has_the_fallback_surface_resistances_left_behind():
    """``_DEFAULT_RSI_RSE`` stayed in ``phpp_graph_eval`` and is subscripted RAW.

    The role table moved out; the ISO 6946 fallback keyed by the same three roles
    did not, because it is a physics constant of the write strategies rather than
    vocabulary.  That split is deliberate and it is also a new way to drift: a
    fourth role added to the contract would reach
    ``_DEFAULT_RSI_RSE[role]`` at ``phpp_graph_eval.py`` and raise ``KeyError``
    inside a user's turn — the exact shape of failure the derived-name clause of
    ``_validate`` exists to stop.  Nothing at runtime ties the two, so this does.
    """
    assert set(lever_spec.ROLE_KEYWORDS) == set(phpp_graph_eval._DEFAULT_RSI_RSE), (
        f"roles without an Rsi/Rse fallback: "
        f"{sorted(set(lever_spec.ROLE_KEYWORDS) - set(phpp_graph_eval._DEFAULT_RSI_RSE))}; "
        f"fallbacks for no role: "
        f"{sorted(set(phpp_graph_eval._DEFAULT_RSI_RSE) - set(lever_spec.ROLE_KEYWORDS))}")


def test_the_role_table_keeps_its_declaration_order():
    """``_match_role`` is scanned with ``next((r for r in _ROLE_KEYWORDS ...))``.

    Two of the three role keyword lists can match the same assembly name, so the
    first match wins and the dict's insertion order is behaviour, not style.
    """
    assert list(lever_spec.ROLE_KEYWORDS) == ["wall", "roof", "floor"]


# ── 3. every declared kind is one the executor can actually action ───────────


def _kinds_the_executor_names() -> set[str]:
    """The ``kind == "..."`` literals inside ``_apply_changes``."""
    tree = ast.parse(EVAL_SRC.read_text(encoding="utf-8"))
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "_apply_changes"), None)
    assert fn is not None, "app/phpp_graph_eval.py no longer defines _apply_changes"
    found = set()
    for node in ast.walk(fn):
        if (isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Name) and node.left.id == "kind"
                and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq)
                and isinstance(node.comparators[0], ast.Constant)
                and isinstance(node.comparators[0].value, str)):
            found.add(node.comparators[0].value)
    return found


def test_every_declared_kind_is_one_the_executor_can_action():
    """A kind with no branch is not rejected — it is written as a number.

    ``_apply_changes`` ends its dispatch with ``else:  # scalar``.  So a spec
    carrying ``kind: "scaler"`` would not raise: it would fall through to
    ``_write_scalar`` and the platform would report whatever that did.  That is
    the same class of defect as the ventilation lever — an execution the
    declaration did not describe — so the two sets have to be equal, in both
    directions.
    """
    named = _kinds_the_executor_names()
    actionable = named | {_EXECUTOR_FALLBACK_KIND}

    assert lever_spec.LEVER_KINDS <= actionable, (
        f"declared but unreachable in _apply_changes: "
        f"{sorted(lever_spec.LEVER_KINDS - actionable)} — these would silently "
        f"take the scalar path")
    assert actionable <= lever_spec.LEVER_KINDS, (
        f"_apply_changes branches on {sorted(actionable - lever_spec.LEVER_KINDS)}, "
        f"which LeverKind does not declare")
    assert _EXECUTOR_FALLBACK_KIND not in named, (
        "the dispatch now names 'scalar' explicitly — if it also gained a real "
        "else-branch refusal, this test's fallback assumption is stale")


def test_every_declared_kind_is_carried_by_at_least_one_lever():
    """A ``Literal`` member no lever uses is vocabulary nothing speaks."""
    used = {spec["kind"] for spec in lever_spec.LEVER_SPECS.values()}
    assert used == lever_spec.LEVER_KINDS, (
        f"declared with no lever: {sorted(lever_spec.LEVER_KINDS - used)}; "
        f"used but undeclared: {sorted(used - lever_spec.LEVER_KINDS)}")


# ── 4. the naming contract the write path builds with an f-string ────────────


def test_the_write_path_builds_only_derived_names_the_contract_declares():
    """``_LEVER_SPECS[f"{role}_u"]`` KeyErrors inside a user's turn.

    ``find_levers`` composes three lever names per assembly role by string
    concatenation.  ``_validate`` asserts all three exist for every role; this
    asserts the suffixes it checks are the suffixes the source actually builds,
    so renaming one half cannot quietly pass.
    """
    src = EVAL_SRC.read_text(encoding="utf-8")
    built = set(re.findall(r'_LEVER_SPECS\[f"\{role\}([a-z_]+)"\]', src))

    assert built, "the f-string lever construction has moved — update this test"
    assert built == set(lever_spec.DERIVED_LEVER_SUFFIXES), (
        f"the write path builds {sorted(built)} but the contract validates "
        f"{sorted(lever_spec.DERIVED_LEVER_SUFFIXES)}")


# ── 5. each clause of _validate actually fires ───────────────────────────────


def test_the_live_table_validates():
    lever_spec._validate()
    lever_spec._validate(dict(lever_spec.LEVER_SPECS))


@pytest.mark.parametrize("table, fragment", [
    pytest.param(_mutated("certification_standard", conditional_option=True),
                 "unknown key(s) ['conditional_option']",
                 id="misspelled-optional-key-silently-drops-its-behaviour"),
    pytest.param(_mutated("n50", kind="scaler"), "is not one of",
                 id="unknown-kind-would-take-the-scalar-path"),
    pytest.param(_mutated("n50", action=""), "no action",
                 id="a-refusal-with-no-next-step"),
    pytest.param(_mutated("wall_insulation_lambda",
                          action="Set the wall insulation thickness."), "wall_u defect",
                 id="lambda-lever-whose-action-does-not-say-lambda"),
    pytest.param(_mutated("wall_insulation_thickness_mm",
                          action="Set the wall insulation λ."), "wall_u defect",
                 id="thickness-lever-whose-action-does-not-say-mm"),
    pytest.param(_mutated("wall_u", action="Set the wall insulation λ."),
                 "wall_u defect",
                 id="u-target-lever-that-claims-to-set-lambda"),
    pytest.param(_mutated("window_uw", instead=None), "without naming an alternative",
                 id="refusal-that-names-nothing"),
    pytest.param(_mutated("window_uw", instead="window_u"), "is not a lever",
                 id="refusal-pointing-at-a-name-that-does-not-exist"),
    pytest.param(_mutated("window_uw", instead="glazing_g"), "which also refuses",
                 id="refusal-pointing-at-another-refusal"),
    pytest.param(_mutated("window_uw", named_ranges=["Klima_Standort"]),
                 "still carries write targets",
                 id="refusal-that-would-nonetheless-write"),
    pytest.param(_mutated("glazing_component", option_list=None),
                 "names no certified catalogue",
                 id="component-lever-with-no-catalogue-invites-an-invented-name"),
    pytest.param(_mutated("wall_u", role="facade"), "is not one of",
                 id="role-the-assembly-matcher-does-not-know"),
    pytest.param(_mutated("n50", named_ranges=[]), "names none",
                 id="scalar-with-nothing-to-resolve-a-target-from"),
    pytest.param(_mutated("climate_dataset", named_ranges=[]), "names none",
                 id="climate-with-nothing-to-resolve-a-target-from"),
])
def test_validate_refuses(table, fragment):
    with pytest.raises(ValueError) as exc:
        lever_spec._validate(table)
    assert fragment in str(exc.value)


def test_the_transform_branch_is_reachable_from_no_lever():
    """A record, not a fix: ``transform`` is declared, read, and carried by none.

    ``_apply_changes``' scalar branch still evaluates
    ``spec.get("transform") == "fraction"`` and ``_to_fraction`` still exists.
    No lever sets the key, so the branch is dead — but deleting it is a separate,
    separately-revertable commit (plan §3.4 D2) and does not ride a
    behaviour-preserving move.  This pins the field enumeration that deletion
    rests on, so it is re-measured rather than re-assumed.
    """
    assert "transform" in lever_spec.LEVER_SPEC_KEYS
    carriers = [k for k, s in lever_spec.LEVER_SPECS.items() if "transform" in s]
    assert carriers == [], (
        f"{carriers} now carry `transform` — the dead-branch deletion queued for "
        f"D2 is no longer safe, and the branch must stay")
    assert 'spec.get("transform")' in EVAL_SRC.read_text(encoding="utf-8"), (
        "the transform branch is gone — delete this record and `transform` from "
        "LeverSpec in the same commit")


def test_a_missing_derived_lever_is_refused_at_declaration_time():
    table = copy.deepcopy(dict(lever_spec.LEVER_SPECS))
    del table["roof_insulation_thickness_mm"]

    with pytest.raises(ValueError) as exc:
        lever_spec._validate(table)

    assert "roof_insulation_thickness_mm is missing" in str(exc.value)
    assert "KeyError" in str(exc.value)


# ── 6. the ventilation defect, refused where it is declared ──────────────────


def test_the_ventilation_regression_cannot_be_redeclared():
    """Re-introducing the exact spec that shipped must not survive import.

    This is the one clause that turns a paragraph in ``CLAUDE.md`` into
    something that can fail.  The runtime guard for the general case is
    ``test_phpp_graph_eval.py::test_no_numeric_lever_targets_a_cell_holding_text``
    and it needs the real workbook; this one needs nothing, and covers the name
    that has already cost a wrong answer.
    """
    table = copy.deepcopy(dict(lever_spec.LEVER_SPECS))
    table["ventilation_hr_efficiency"] = {
        "named_ranges": ["Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet"],
        "kind": "scalar",
        "action": "Set the heat-recovery efficiency of the ventilation unit.",
    }

    with pytest.raises(ValueError) as exc:
        lever_spec._validate(table)

    message = str(exc.value)
    assert "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet" in message
    assert "TEXT cell" in message


def test_the_live_vocabulary_still_refuses_that_lever_constructively():
    """It is not enough to delete it: the caller has to be told what works."""
    spec = lever_spec.LEVER_SPECS["ventilation_hr_efficiency"]
    assert spec["kind"] == "not_an_input"
    assert spec["instead"] == "ventilation_unit_component"
    assert lever_spec.LEVER_SPECS[spec["instead"]]["kind"] == "component"


def test_climate_keeps_its_own_kind_rather_than_an_exemption():
    """A station NAME through a numeric kind would trip the text-cell guard.

    ``climate_dataset`` shares the scalar WRITE PATH but not its semantics, so
    it carries its own kind — which is why ``NUMERIC_WRITE_KINDS`` excludes it
    instead of the guard carrying a special case.
    """
    assert lever_spec.LEVER_SPECS["climate_dataset"]["kind"] == "climate"
    assert "climate" not in lever_spec.NUMERIC_WRITE_KINDS
    assert lever_spec.NUMERIC_WRITE_KINDS == {"scalar", "column", "area_scale"}


# ── 7. the recorded fact is a measurement, not folklore ──────────────────────


@pytest.mark.slow
def test_the_recorded_text_named_ranges_really_hold_text_in_the_reference_file():
    """``TEXT_VALUED_NAMED_RANGES`` is a register of measurements — re-measure it.

    A denylist nobody re-checks is a comment.  This opens the real EN V10.6
    workbook and asserts every recorded name still resolves to a cell whose
    cached value is text, so the entry keeps earning its refusal.  It is ``slow``
    because it reads a ~10 MB licensed workbook, which is also why it cannot be
    the only guard — ``_validate`` runs everywhere, including where no file is.
    """
    if not PROJECT_WORKBOOK.exists():
        pytest.skip("PHPP AKTUELL workbook not present")
    wb = openpyxl.load_workbook(PROJECT_WORKBOOK, data_only=True, keep_links=False)
    try:
        for name in sorted(lever_spec.TEXT_VALUED_NAMED_RANGES):
            dests = phpp_graph_eval._resolve(wb, name)
            assert dests, f"{name} is recorded as text-valued but this file has no " \
                          f"such defined name — the register is describing nobody's " \
                          f"workbook"
            for sheet, start, _end in dests:
                value = wb[sheet][start].value
                assert isinstance(value, str) and value.strip(), (
                    f"{name} -> {sheet}!{start} holds {value!r}, not text — the "
                    f"register is stale and the refusal it justifies is wrong")
    finally:
        wb.close()
