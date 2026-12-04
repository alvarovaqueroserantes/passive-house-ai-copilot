"""Measure the definitions independently, then require the unreferenced bucket empty.

The population check parses source independently of `tests/reachability.py` and
compares qualified `(module, name, kind)` keys. This catches missing definitions and
same-name collisions that a plausible total cannot detect. The tests also pin the
specific reference forms and internal-only set so a new indirection cannot silently
change the meaning of the measurement.
"""
from __future__ import annotations

import pytest

from tests.reachability import CLASSES, PACKAGES, analyse


@pytest.fixture(scope="module")
def report():
    return analyse()


def test_nothing_public_is_unreachable(report):
    """The whole point. An empty bucket, and the failure message says what to do.

    Resolve each finding with its actual owner: delete an unsupported helper, connect
    a real caller, or give a deliberate reader surface a contract and meaningful test.
    """
    orphans = [f"{s.module}::{s.name} ({s.kind})"
               for s in report.of("unreferenced")]
    assert orphans == [], (
        f"built and reachable from nothing: {orphans}. Resolve it rather than "
        "adding a test for its own sake — delete it, use it where something "
        "open-codes it, pin it as a measurement, annotate with it, or check it "
        "against the contract it came from.")


def test_the_analysis_covers_what_it_claims_to(report):
    """A detector that silently found nothing would pass the test above.

    So the population is asserted from the other side: both packages present, a
    population inventory on the other side, preserving duplicate names by module,
    and every symbol classified.
    """
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    expected = set()
    for package in PACKAGES:
        for path in sorted((root / "app" / package).glob("*.py")):
            if path.name == "__init__.py":
                continue
            module = path.relative_to(root / "app").with_suffix("").as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:
                if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                      ast.ClassDef))
                        and not node.name.startswith("_")):
                    kind = "class" if isinstance(node, ast.ClassDef) else "function"
                    expected.add((module, node.name, kind))

    actual = {(s.module.removesuffix(".py"), s.name, s.kind)
              for s in report.symbols}
    assert len(report.symbols) > 300, len(report.symbols)
    assert len(actual) == len(report.symbols), "duplicate definitions were collapsed"
    assert actual == expected, (
        f"missing={sorted(expected - actual)}; extra={sorted(actual - expected)}")
    assert sum(report.counts.values()) == len(report.symbols)
    assert all(s.reachability in CLASSES for s in report.symbols)


def test_each_indirection_this_repository_uses_is_actually_resolved(report):
    """Each supported reference form has a named witness.

    Without this the analysis could quietly stop resolving one of them and every
    symbol it explains would move to `unreferenced` — or, worse, the resolution
    could be dropped while the six fixes above kept the bucket empty by accident.
    """
    def where(module: str, name: str) -> str:
        return report.reachability_of(module, name)

    # Each witness is reachable by EXACTLY ONE mechanism — measured, because the
    # first draft used `op_arithmetic` for the bare-name case and it survived
    # deleting that resolution: it is also named as a dotted string, so the witness
    # proved nothing. A witness with two routes is not a witness.
    #
    # bare name — `class RuleDecisionModel(BaseDecisionModel)`. Subclassing is
    # invisible to a graph built from calls, and it is how every adapter in
    # `decision_models` reaches its base.
    assert where("decision_models/base.py", "BaseDecisionModel") == "production"
    # dotted string — `operators.py`'s `implemented_by=("cognition.pure.op_filter",)`.
    # This, and NOT `pure.py`'s dispatch table, is what reaches the pure operators:
    # the table is inside `pure.py`, so it is a same-module reference.
    assert where("cognition/pure.py", "op_filter") == "production"
    # declared return type — `claims.verify` returns a `Verification` and nothing
    # anywhere writes that word
    assert where("cognition/claims.py", "Verification") == "returned"
    # ordinary call, so the simple case is covered too
    assert where("cognition/planner.py", "route") == "production"
    assert where("cognition/event_memory.py", "route") == "production"
    # Package-qualified re-exports are references too: `D.LLMDecisionModel` in tests.
    assert where("decision_models/llm_adapter.py", "LLMDecisionModel") == "test_only"


def test_local_shadowing_does_not_create_a_fake_reference():
    """A parameter named like a module alias must not make its method reachable."""
    import ast
    import pathlib

    from tests.reachability import _referenced_symbols

    root = pathlib.Path(__file__).resolve().parents[1]
    source = ast.parse(
        "from app.cognition import causal as store\n"
        "def f(store):\n"
        "    return store.close()\n")
    target = ("cognition/causal.py", "close")
    refs = _referenced_symbols(
        source, root / "app" / "cognition" / "planner.py",
        {target: "function"}, {})
    assert target not in refs


def test_local_imports_are_resolved_inside_their_own_scope():
    import ast
    import pathlib

    from tests.reachability import _referenced_symbols

    root = pathlib.Path(__file__).resolve().parents[1]
    source = ast.parse(
        "def f():\n"
        "    from app.cognition import causal as store\n"
        "    return store.close()\n"
        "def g():\n"
        "    from app.cognition.causal import close as cleanup\n"
        "    cleanup()\n")
    target = ("cognition/causal.py", "close")
    refs = _referenced_symbols(
        source, root / "app" / "cognition" / "planner.py",
        {target: "function"}, {})
    assert target in refs


def test_the_returned_class_is_really_never_named(report):
    """Guarding the guard: if something started naming `Verification`, the
    `returned` resolution would be carrying no weight and could be deleted without
    anything going red."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    named = []
    for path in sorted((root / "app").rglob("*.py")):
        if path.name in ("claims.py", "__init__.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        if any(isinstance(n, ast.Name) and n.id == "Verification"
               for n in ast.walk(tree)):
            named.append(path.name)
    assert named == [], (
        f"{named} now name `Verification` directly, so the return-type resolution "
        "is no longer what makes it reachable — re-pick the witness above")


#: Public names only their own module uses. Pin by qualified identity so same-name
#: definitions cannot satisfy or erase one another.
INTERNAL_ONLY: frozenset[tuple[str, str]] = frozenset({
    ("cognition/context_shadow.py", "SourceOffer"),
    ("cognition/context_shadow.py", "gather"),
    ("cognition/research.py", "Question"),
    ("cognition/research.py", "finish"),
    ("cognition/research.py", "record_coverage"),
    ("cognition/research.py", "record_finding"),
    ("cognition/semantic_graph.py", "build_project_context_snapshot"),
    ("cognition/semantic_graph.py", "build_workbook_snapshot"),
    ("cognition/semantic_graph.py", "concept_profile"),
    ("cognition/semantic_graph.py", "related_concepts"),
    ("cognition/supervisor.py", "log_intervention"),
    ("cognition/types.py", "new_task_id"),
    ("decision_models/projection.py", "is_never_drop"),
    ("decision_models/projection.py", "sensitive_in"),
})


def test_the_names_with_no_consumer_outside_their_module_are_the_known_fourteen(report):
    """These are one step from `unreferenced` and worth watching for that reason.

    A public name used only at home is either an accessor that should be private or
    an API nobody wanted. Neither is urgent; both are worth seeing when the set
    changes, because the direction it usually changes in is *a caller went away*.
    """
    internal = {(s.module, s.name) for s in report.of("internal")}
    assert internal == INTERNAL_ONLY, (
        f"new: {sorted(internal - INTERNAL_ONLY)}; "
        f"gone: {sorted(INTERNAL_ONLY - internal)}")


def test_the_re_export_exclusion_is_latent_today_and_says_so():
    """`analyse` skips `__init__.py`, and right now that changes **nothing**.

    Measured: with re-exports counted as uses, **zero** symbols change class. So
    the exclusion cannot be shown to matter by breaking it, and a mutation round
    that listed it as a guard would be counting a line that does no work.

    It is kept anyway, and the hazard is worth stating because it is the one this
    whole analysis exists to catch: `decision_models/__init__.py` re-exports every
    public name in the package. The day the last real caller of an exported symbol
    goes away, counting that re-export would keep it looking `production` and the
    finding would disappear at exactly the moment it appeared.

    So the latency itself is the assertion. When this test fails, the exclusion has
    started doing work — and the symbols it names are the ones to look at.
    """
    import pathlib

    from tests import reachability as R

    source = pathlib.Path(R.__file__).read_text(encoding="utf-8")
    counting = source.replace(
        '        if path.name == "__init__.py":\n            # A re-export is not a use.',
        '        if False:\n            # A re-export is not a use.')
    assert counting != source, "the exclusion moved; this test no longer patches it"

    namespace = {"__file__": R.__file__}
    exec(compile(counting, "reachability<re-exports counted>", "exec"), namespace)

    strict = {(s.module, s.name): s.reachability for s in analyse().symbols}
    loose = {(s.module, s.name): s.reachability
             for s in namespace["analyse"]().symbols}
    depends = sorted(key for key in strict if strict[key] != loose[key])
    assert depends == [], (
        f"{depends} are classified differently once a re-export counts as a use. "
        "The exclusion has stopped being latent, which means one of these is only "
        "'wired' because `__init__.py` names it — look at whether its last real "
        "caller went away.")
