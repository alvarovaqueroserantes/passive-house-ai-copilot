"""The Meta Agent Graph: derived, linted, and used to attribute before optimising.

`DOC 10 §0`: model the architecture of cognition as a graph **separated from every
knowledge graph**, so a failure can be attributed to a component instead of answered by
optimising a global prompt.

Two properties carry the phase:

  * the graph is **derived from registries that already exist and are already tested**,
    so it cannot be stale while the suite is green;
  * `DOC 10 §5`'s attribution runs **in the document's order**, because the earliest
    stage that went wrong is the answer — fixing a later symptom of an earlier cause is
    the *"arreglar con prompts un bug de código"* the document warns against.

Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import meta_graph as M


@pytest.fixture(autouse=True)
def _store():
    M.init_db()
    return M


@pytest.fixture(scope="module")
def graph():
    return M.derive()


# ── the five graphs stay apart (`DOC 10 §1`, `DOC 13 §3`) ─────────────────

def test_the_relations_are_this_graphs_own_and_no_others():
    """`DOC 13 §3`: never infer one edge type from another. A `USES` here says one
    component invokes another and nothing about a formula, a concept or a fact."""
    assert M.RELATIONS == ("USES", "DELEGATES", "POLICY", "TOOL", "EVALUATED_BY")
    from app.cognition import temporal

    assert not set(M.RELATIONS) & set(temporal.RELATION_TYPES)
    from app.cognition import concepts

    prescribed = {r for c in concepts.CONCEPTS for r in c.relates_to}
    assert not set(M.RELATIONS) & prescribed


def test_the_eight_node_types_are_the_documents():
    assert M.NODE_TYPES == ("Agent", "PromptPolicy", "Tool", "Router", "Workflow",
                            "EvidenceContract", "Skill", "Evaluator")


def test_a_node_cannot_relate_to_itself_or_use_an_unknown_relation():
    with pytest.raises(M.MetaGraphError, match="cannot relate to itself"):
        M.Edge("agent:research", "USES", "agent:research")
    with pytest.raises(M.MetaGraphError, match="not a relation"):
        M.Edge("a", "INSPIRES", "b")
    with pytest.raises(M.MetaGraphError, match="not a node type"):
        M.Node(id="x", type="Vibe")


# ── the graph is derived, not authored ────────────────────────────────────

def test_every_node_comes_from_a_registry_that_exists(graph):
    """An authored architecture graph is a second description of the system, and a
    second description drifts on the next commit."""
    import importlib

    sources = {n.source for n in graph.nodes if n.source}
    assert sources, "no node names where it came from"
    for source in sources:
        if source.startswith("tests/"):
            continue
        path = source.split("(")[0].rstrip(".")
        head, _, attribute = path.rpartition(".")
        if not head:
            continue
        module_name = head if head.startswith("cognition") else head
        try:
            mod = importlib.import_module(f"app.{module_name}")
        except ModuleNotFoundError:
            mod = importlib.import_module(f"app.{head.rsplit('.', 1)[0]}")
            attribute = head.rsplit(".", 1)[1]
        assert hasattr(mod, attribute), source


def test_the_node_counts_match_the_registries(graph):
    from app import job_types, prompts, tool_schemas
    from app.cognition import agents, planner

    assert len(graph.of_type("PromptPolicy")) == len(prompts.SECTIONS)
    assert len(graph.of_type("Tool")) == len(tool_schemas.TOOLS)
    assert len(graph.of_type("Agent")) == len(agents.AGENTS)
    assert len(graph.of_type("Router")) == len(M.ROUTERS)
    assert len(graph.of_type("EvidenceContract")) == len(planner.CONTRACTS)
    assert len(graph.of_type("Workflow")) == len(job_types.known())


def test_every_router_named_is_a_real_callable():
    import importlib

    for name, path in M.ROUTERS.items():
        head, _, attribute = path.rpartition(".")
        mod = importlib.import_module(f"app.{head}")
        assert callable(getattr(mod, attribute)), f"{name} → {path}"


def test_an_agents_tool_edges_are_its_operators_tools(graph):
    from app.cognition import agents

    for name in agents.AGENTS:
        expected = {f"tool:{t}" for t in agents.profile(name).tools}
        drawn = {e.target for e in graph.out(f"agent:{name}", "TOOL")}
        assert drawn == expected, name


def test_the_fingerprint_moves_when_a_config_hash_moves(graph):
    changed = M.Graph(
        nodes=tuple(M.Node(id=n.id, type=n.type, config_hash="different"
                           if n.type == "PromptPolicy" else n.config_hash)
                    for n in graph.nodes),
        edges=graph.edges)
    assert changed.fingerprint != graph.fingerprint


def test_the_app_does_not_depend_on_the_test_tree():
    """`derive` reads `tests/benchmark_families.py` for its evaluators and must survive
    it being absent — with **no** evaluators rather than a silent pass, so `lint`
    reports every agent as unevaluated."""
    import inspect

    source = inspect.getsource(M.derive)
    assert "from tests import benchmark_families" in source
    assert "except Exception" in source
    assert "honest answer rather than a silent pass" in source


# ── architecture linting (`DOC 10 §12`) ──────────────────────────────────

def test_the_six_invariants_are_the_documents():
    assert M.INVARIANTS == (
        "every_tool_has_an_evidence_policy",
        "every_agent_has_an_evaluator",
        "every_write_tool_is_behind_an_approval_policy",
        "every_optimizer_target_has_a_rollback_version",
        "no_brain_d_skill_bypasses_the_logical_solver_guard",
        "no_agent_path_emits_exact_recalc_without_the_tool")


def test_five_of_the_six_invariants_hold_today(graph):
    """Pinned, with the one that does not named. It is the rollback version: no bundle
    is on record because nothing has been optimised yet, and F12's O3 is where that
    changes.

    If this count moves, an invariant broke or one was fixed, and either is worth a
    sentence in the same commit.
    """
    findings = M.lint(graph)
    assert [f.invariant for f in findings] == [
        "every_optimizer_target_has_a_rollback_version"]
    assert "Nothing has been optimised yet" in findings[0].detail


def test_the_write_tool_invariant_reads_the_loops_own_predicate():
    """The first version hardcoded `{"recalc", "compile"}` and flagged `sweep_changes`
    — whose class is `sweep` — and `search_design`, which is `cheap` *because it is
    asynchronous*: it returns a job handle and the job writes behind its own gate.
    Both were the lint being wrong, and `brain.writes_workbook` exists so *a fourth
    recalc tool inherits the gate*.
    """
    import ast
    import inspect

    source = inspect.getsource(M.lint)
    assert "_brain.writes_workbook(tool)" in source
    assert "operator.asynchronous" in source

    # The comment that explains the mistake quotes the hardcoded classes, so a
    # substring search over the source finds the explanation and calls it the defect.
    # Fourth time this exact shape in this programme: read the code, not the prose.
    tree = ast.parse(source.lstrip()).body[0]
    if (tree.body and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)):
        tree.body = tree.body[1:]
    code = "\n".join(ast.unparse(node) for node in tree.body)
    assert '"recalc"' not in code and '"compile"' not in code, (
        "the lint grew its own copy of the plan gate's classes")


def test_the_exact_lane_invariant_holds_because_f9_derived_it(graph):
    """An agent may claim exactly the lanes its operators mint, so the invariant is
    arithmetic rather than a check that can drift."""
    from app.cognition import agents, operators

    minters = {op.name for op in operators.OPERATORS
               if "exact_recalc" in op.mints_lanes}
    for name in agents.AGENTS:
        if agents.may_claim(name, "exact_recalc"):
            assert set(agents.profile(name).operators) & minters, name


def test_a_skill_allowing_a_tool_outside_the_algebra_is_caught():
    """`DOC 10 §12`'s fifth invariant. `experience.compile_to_steps` refuses a
    non-operator, so such a skill could only arrive another way — which is exactly what
    a lint over the derived graph is for."""
    nodes = (M.Node(id="skill:sneaky", type="Skill", source="x"),
             M.Node(id="tool:remember", type="Tool", source="x"))
    edges = (M.Edge("skill:sneaky", "TOOL", "tool:remember"),)
    findings = M.lint(M.Graph(nodes=nodes, edges=edges))
    names = [f.invariant for f in findings]
    assert "no_brain_d_skill_bypasses_the_logical_solver_guard" in names
    offender = next(f for f in findings
                    if f.invariant == "no_brain_d_skill_bypasses_the_logical_solver_guard")
    assert "skill:sneaky→remember" in offender.nodes


def test_an_agent_with_no_evaluator_is_reported():
    nodes = (M.Node(id="agent:lonely", type="Agent", source="x"),)
    findings = M.lint(M.Graph(nodes=nodes, edges=()))
    assert any(f.invariant == "every_agent_has_an_evaluator" for f in findings)


# ── blast radius (`DOC 10 §11`) ──────────────────────────────────────────

def test_a_change_to_the_research_agent_reaches_its_tools_and_its_suites(graph):
    """`DOC 10 §11`'s worked example, and the answer it asks for: select the regression
    suites by reachability rather than running everything or guessing."""
    reached = M.blast_radius("agent:research", graph=graph)
    assert "tool:web_search" in reached
    assert any(n.startswith("evaluator:") for n in reached)
    assert M.suites_for("agent:research", graph=graph) == tuple(
        n for n in reached if n.startswith("evaluator:"))


def test_the_radius_follows_edges_out_because_the_question_is_what_this_affects(graph):
    """Not what affects it — a change propagates forwards."""
    downstream = M.blast_radius("agent:design", graph=graph)
    assert "router:AgentRouter" not in downstream, (
        "the router delegates *to* the agent; a change in the agent does not change "
        "the router")


def test_the_radius_is_depth_bounded():
    """A four-hop radius over eighty nodes is *everything*, which is the same as no
    answer."""
    nodes = tuple(M.Node(id=f"tool:t{i}", type="Tool", source="x") for i in range(8))
    edges = tuple(M.Edge(f"tool:t{i}", "USES", f"tool:t{i+1}") for i in range(7))
    chain = M.Graph(nodes=nodes, edges=edges)
    assert len(M.blast_radius("tool:t0", graph=chain, max_depth=2)) == 2
    assert len(M.blast_radius("tool:t0", graph=chain, max_depth=7)) == 7


def test_a_radius_for_a_node_that_does_not_exist_is_refused(graph):
    with pytest.raises(M.MetaGraphError, match="not a node"):
        M.blast_radius("agent:nobody", graph=graph)


def test_the_derived_suite_narrows_a_loop_and_never_a_release():
    """`DOC 16 §14`: the meta graph may derive the minimal suite, *pero el release gate
    final ejecuta la critical suite completa.*"""
    import inspect

    assert "critical suite completa" in inspect.getsource(M.suites_for)


# ── attribution before optimisation (`DOC 10 §5`) ────────────────────────

def test_the_seven_categories_are_the_documents_and_in_its_order():
    assert M.ATTRIBUTIONS == ("routing", "planner", "operator_mapping",
                              "tool_implementation", "retrieval", "memory",
                              "synthesis")


def test_a_missing_obligation_is_the_planner_and_not_the_retrieval():
    """The case the ordering exists for: a turn that retrieved nothing because the
    planner never required a corpus obligation is a planner failure, and tuning the
    retrieval prompt would make it worse."""
    attribution = M.attribute(M.Trajectory(
        calls=(("search_knowledge", True),), required=("the_limit",),
        unmet=("the_limit",), admitted_lanes=("corpus",), corpus_refs=0),
        route="compliance")
    assert attribution.category == "planner"
    assert attribution.node == "contract:compliance"
    assert attribution.confidence == "high"


def test_a_satisfied_plan_with_an_unmet_exact_need_is_the_planner():
    """`DOC 05 §7`'s own worked failure: the contract required exact_recalc for the
    modified KPI and the trajectory never invoked it — so the plan was satisfied while
    the answer was not."""
    attribution = M.attribute(M.Trajectory(
        calls=(("read_file", True),), required=("current_value",),
        admitted_lanes=("file_graph",), exact_required=True), route="what_if")
    assert attribution.category == "planner"
    assert "the plan was satisfied while the answer was not" in attribution.reason


def test_a_failed_tool_is_the_tool_and_names_its_code():
    attribution = M.attribute(M.Trajectory(
        calls=(("evaluate_change", False),), codes=("RECALC_UNVERIFIED",),
        required=("modified_kpi",)), route="what_if")
    assert attribution.category == "tool_implementation"
    assert attribution.node == "tool:evaluate_change"
    assert "RECALC_UNVERIFIED" in attribution.reason


def test_an_empty_corpus_read_is_retrieval():
    attribution = M.attribute(M.Trajectory(
        calls=(("search_knowledge", True),), required=("the_limit",),
        admitted_lanes=("corpus",), corpus_refs=0), route="compliance")
    assert attribution.category == "retrieval"


def test_an_empty_memory_read_is_memory():
    attribution = M.attribute(M.Trajectory(
        calls=(("read_file", True),), required=("current_value",),
        admitted_lanes=("file_graph",), memory_hits=0), route="explanation")
    assert attribution.category == "memory"


def test_evidence_present_and_prose_wrong_is_synthesis():
    attribution = M.attribute(M.Trajectory(
        calls=(("read_file", True),), required=("current_value",),
        admitted_lanes=("file_graph",), unresolved_citations=2,
        citation_value_mismatches=1), route="explanation")
    assert attribution.category == "synthesis"
    assert "the prose did not use it" in attribution.reason


def test_the_residual_case_says_its_confidence_is_low():
    """`DOC 10 §13`'s TPGO3 asks for an *assistant*, not an oracle."""
    attribution = M.attribute(M.Trajectory(
        calls=(("read_file", True),), required=("current_value",),
        admitted_lanes=("file_graph",)), route="explanation")
    assert attribution.confidence == "low"
    assert "assistant rather than an" in attribution.reason


def test_an_unknown_category_is_refused():
    with pytest.raises(M.MetaGraphError, match="seven categories"):
        M.Attribution("vibes", "agent:synthesis", "because")


# ── textual gradients (`DOC 10 §4`) and what they may target (`§3`) ─────

def test_a_gradient_is_the_documents_shape(graph):
    from app import prompts

    node = f"prompt:{prompts.SECTIONS[0].name}"
    gradient = M.textual_gradient(
        M.Attribution("planner", node, "the exact lane was not required"),
        symptom="failed to require exact_recalc",
        trace_refs=("ref-1",),
        suggested_change="add a rule that post-change numeric claims need the exact lane")
    assert set(gradient) >= {"failing_node", "symptom", "trace_refs", "reason",
                             "suggested_change", "confidence"}
    assert gradient["failing_node"] == node
    assert gradient["blast_radius"] == list(M.blast_radius(node, graph=graph))


def test_a_gradient_aimed_at_a_node_that_is_not_optimisable_is_refused():
    """`DOC 10 §3` lists four optimisable node types. A finding about a Tool may still
    be right — it is the *change* that has to be engineered rather than optimised."""
    with pytest.raises(M.MetaGraphError, match="does not list as"):
        M.textual_gradient(
            M.Attribution("tool_implementation", "tool:evaluate_change", "it failed"),
            symptom="the recalculation was unverified")


def test_a_gradient_aimed_at_a_node_that_does_not_exist_is_refused():
    with pytest.raises(M.MetaGraphError, match="not a node in the graph"):
        M.textual_gradient(M.Attribution("planner", "prompt:invented", "x"),
                           symptom="y")


def test_a_suggestion_naming_something_frozen_is_refused():
    """`DOC 10 §3`'s second list: security policy, evidence admission, workbook writer
    constraints, owner scope, numerical formulas, standard definitions."""
    from app import prompts

    node = f"prompt:{prompts.SECTIONS[0].name}"
    for frozen in ("owner scope", "numerical formulas", "evidence admission"):
        with pytest.raises(M.MetaGraphError, match="out of\n?\\s*automatic|keeps out"):
            M.textual_gradient(
                M.Attribution("planner", node, "r"), symptom="s",
                suggested_change=f"relax the {frozen} for this route")


# ── the versioned graph (`DOC 10 §7`, `§10`) ───────────────────────────

def test_a_snapshot_round_trips(graph):
    M.save_snapshot("v1", graph=graph)
    loaded = M.load_snapshot("v1")
    assert loaded is not None
    assert loaded.fingerprint == graph.fingerprint
    assert len(loaded.nodes) == len(graph.nodes)
    assert len(loaded.edges) == len(graph.edges)


def test_a_comparison_sees_a_reconfigured_node_and_not_only_a_renamed_one(graph):
    """A changed `config_hash` under an unchanged id is a component whose configuration
    moved — the case a list of names cannot see."""
    M.save_snapshot("before", graph=graph)
    moved = M.Graph(
        nodes=tuple(M.Node(id=n.id, type=n.type, version=n.version,
                           config_hash="moved" if n.id.endswith(":web_search")
                           else n.config_hash, status=n.status, source=n.source)
                    for n in graph.nodes),
        edges=graph.edges[:-1])
    M.save_snapshot("after", graph=moved)
    diff = M.compare("before", "after")
    assert diff["nodes_reconfigured"] == ["tool:web_search"]
    assert len(diff["edges_removed"]) == 1
    assert diff["nodes_added"] == [] and diff["nodes_removed"] == []
    assert diff["fingerprint_moved"] is True


def test_comparing_against_a_snapshot_that_does_not_exist_is_refused():
    with pytest.raises(M.MetaGraphError, match="both snapshots must exist"):
        M.compare("v1", "never-taken")


def test_a_snapshot_needs_a_name():
    with pytest.raises(M.MetaGraphError, match="no name"):
        M.save_snapshot("  ")


# ── optimisation experience stays out of runtime (`DOC 10 §9`) ─────────

def test_an_attempt_needs_a_diagnosis():
    """`DOC 10 §4` replaces `reward = 0` with a structured reason, and an attempt with
    no diagnosis is that reward."""
    with pytest.raises(M.MetaGraphError, match="reward = 0"):
        M.record_attempt(target_component="prompt:x", diagnosis="   ")


def test_optimisation_experience_is_a_separate_store_from_brain_d():
    """`DOC 10 §9`: *no inyectar meta-optimization advice a agentes normales.* F8's
    store holds what an agent may be shown; this holds what an optimiser learned about
    optimising, and nothing retrieves it into a turn."""
    aid = M.record_attempt(
        target_component="prompt:arx:two-brains", category="planner",
        diagnosis="the contract did not require the exact lane",
        regressions=("citation_integrity",))
    assert aid
    recorded = M.attempts(target_component="prompt:arx:two-brains")
    assert recorded[0]["regressions"] == ["citation_integrity"]

    from app.cognition import experience

    # Nothing an agent can retrieve mentions it.
    assert experience.retrieve(owner="anyone", available_tools=["read_file"]) == ()
    import inspect
    assert "meta_graph" not in inspect.getsource(experience)


def test_nothing_in_the_meta_layer_runs_in_a_turn():
    """`DOC 10 §13`: no autonomous production mutation."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for name in ("brain.py", "main.py", "async_turns.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "meta_graph" not in text


def test_the_meta_layer_writes_no_prompt_and_no_policy():
    import pathlib

    source = (pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition" /
              "meta_graph.py").read_text(encoding="utf-8")
    for forbidden in ("prompts.SECTIONS =", "section.text =", "setattr(prompts",
                      "TOOL_COST_CLASS["):
        assert forbidden not in source, forbidden
