"""The catalogue is read as ONE flat list on every round, so two descriptions
that contradict each other are a routing defect and not a wording preference.

WHY THIS IS AN INVARIANT AND NOT A LIST OF SENTENCES. A test that pins the
description strings goes red on every rewording and green on every real
contradiction that happens to be phrased differently — it rots in both
directions. What is checkable instead is the RELATION the descriptions declare
between tools:

* a tool that tells the model to *prefer it over* another tool asserts primacy;
* a tool that calls itself *the only* source of something asserts exclusivity;
* the two cannot both be true of the same pair, and the model reads both claims
  in the same list on the same round.

Measured on this worktree before the fix (2026-09-18)::

    propose_change:  "Prefer this over evaluate_change for single-lever changes"
    evaluate_change: "The only source of what-if numbers"

Both are ``recalc``, both are plan-gated, and the model is handed both sentences
at once. ``test_no_tool_claims_primacy_over_a_tool_that_claims_exclusivity``
fails on exactly that, by construction, with no string of either description
typed into this file.

The three remaining checks cover the overlaps a literal cannot express:

* ``RIVALS`` names the clusters that are genuinely confusable, by TOOL NAME and
  with the reason. Rewording is free; a member that stops naming its siblings is
  red. The list only has to be revisited when a tool is added or removed, which
  is exactly when somebody should be thinking about it.
* provenance is derived from ``brain.KNOWLEDGE_TOOLS`` — the live set of tools a
  turn with no workbook is offered, i.e. the tools that need no workbook. Inside
  a rival cluster that straddles it, the lane-B member must SAY it reads no
  workbook and the lane-A member must say it reads this one. ``get_thermal_
  bridge_data`` (the platform's own junction catalogue) and ``inspect_thermal_bridges``
  (the user's own psi schedule) are one letter apart in a list of 34 and are the
  highest-consequence pair on the surface: a psi presented from the wrong one is
  a certified-looking number about a building nobody read.
* a description may not name a tool that does not exist.

Every pattern in this file is asserted to match something real before it is used
to prove an absence — R3's eighth mutant escaped because the fixture was one
character short, and a regex that matches nothing reports zero violations
forever.
"""
from __future__ import annotations

import re

import pytest

import app.brain as brain
import app.tool_schemas as tool_schemas


# ── the read surface ──────────────────────────────────────────────────────────

def _descriptions() -> dict[str, str]:
    """Every description the model can be offered, ``exit_plan_mode`` included.

    ``brain._all_schemas()`` and not ``tool_schemas.TOOLS``: the loop's own
    control verb is declared in ``brain.py`` and reaches the model in the same
    list as everything else, so it is part of the same routing decision.
    """
    out: dict[str, str] = {}
    for tool in brain._all_schemas():
        fn = tool.get("function") or {}
        name = fn.get("name")
        if name:
            out[str(name)] = str(fn.get("description") or "")
    return out


#: The schemas only registered when ``PLATFORM_HARNESS_GRAPH_TOOLS`` /
#: ``PLATFORM_HARNESS_PROPOSE_CHANGE`` are on (both default on). A cluster whose
#: member is missing is skipped only when the missing name is one of these — a
#: tool that vanished for any other reason is a failure, not a skip.
FLAG_GATED = frozenset({
    "get_node_neighbors", "query_passivhaus_metric", "get_thermal_bridge_data",
    "search_nodes", "trace_cell", "propose_change",
})


# ── 1. primacy against exclusivity ───────────────────────────────────────────

#: "I am the only X." The catalogue uses this to close a routing decision, and it
#: is load-bearing: ``arx:standard-from-corpus`` in ``app/prompts.py`` and the
#: ``tool:evaluate_change`` section both restate it as a rule.
_EXCLUSIVITY = (
    re.compile(r"\bthe only (?:source|tool|way|place|route)\b", re.I),
    re.compile(r"\bonly tool that\b", re.I),
)

#: "Prefer me to that one." Captures the name of the tool being steered away
#: from. Only a capture that IS a registered tool counts, so ordinary prose
#: ("answering from memory instead") cannot enter the relation.
_AWAY = (
    re.compile(r"[Pp]refer this over ([a-z_][a-z0-9_]+)"),
    re.compile(r"[Uu]se this instead of ([a-z_][a-z0-9_]+)"),
    re.compile(r"\bthis replaces ([a-z_][a-z0-9_]+)"),
    re.compile(r"\binstead of ([a-z_][a-z0-9_]+)"),
    re.compile(r"\brather than ([a-z_][a-z0-9_]+)"),
    re.compile(r"\bNOT ([a-z_][a-z0-9_]+)"),
)


def _away_edges(desc: dict[str, str]) -> dict[str, set[str]]:
    """``A -> {B}``: A's own description steers the model away from B."""
    edges: dict[str, set[str]] = {}
    for name, text in desc.items():
        for pattern in _AWAY:
            for hit in pattern.findall(text):
                if hit in desc and hit != name:
                    edges.setdefault(name, set()).add(hit)
    return edges


def _exclusive(desc: dict[str, str]) -> set[str]:
    return {n for n, t in desc.items()
            if any(p.search(t) for p in _EXCLUSIVITY)}


def test_the_two_relations_are_non_empty_before_anything_is_proved_absent():
    """Both patterns must match live text, or the check below is green over an
    empty relation and proves nothing at all."""
    desc = _descriptions()
    edges = _away_edges(desc)
    exclusive = _exclusive(desc)
    assert len(edges) >= 2, (
        f"no description steers the model away from a named sibling ({edges}) — "
        "either the catalogue lost its disambiguation or _AWAY stopped matching")
    assert len(exclusive) >= 2, (
        f"no description claims exclusivity ({exclusive}) — either the catalogue "
        "lost its one-source rules or _EXCLUSIVITY stopped matching")
    # And the relation is about tools, never about prose: every endpoint resolves.
    for src, targets in edges.items():
        assert src in desc
        for target in targets:
            assert target in desc


def test_no_tool_claims_primacy_over_a_tool_that_claims_exclusivity():
    """THE DECISIVE ONE. Two descriptions the model reads in the same list may
    not tell it two different things about the same choice.

    ``propose_change`` said "prefer this over evaluate_change for single-lever
    changes" while ``evaluate_change`` said it is "the only source of what-if
    numbers". Both ``recalc``, both plan-gated, both offered on the same round.
    A model cannot obey both, and the one it obeys decides whether a KPI comes
    back through the anchored path or the plain one.

    Disambiguation is still free: ``kpi_breakdown`` says "Call this — NOT
    explain_number" and stays green, because ``explain_number`` makes no
    exclusive claim. What is forbidden is contradicting a tool that does.
    """
    desc = _descriptions()
    exclusive = _exclusive(desc)
    clashes = [(src, target) for src, targets in _away_edges(desc).items()
               for target in sorted(targets) if target in exclusive]
    assert not clashes, "\n".join(
        f"{src}'s description steers the model away from {target}, but "
        f"{target}'s description claims to be the only one of its kind — the "
        "model reads both on the same round and cannot obey both. Resolve it in "
        "the descriptions: one of them is the tool to reach for."
        for src, target in clashes)


# ── 2. the confusable clusters name each other ───────────────────────────────

#: The measured overlaps. TOOL NAMES, never sentences: rewording a description
#: must not turn this red, and a member that stops naming its siblings must.
RIVALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("both write a lever into a copy and recalculate it, both are plan-gated, "
     "and only one of them can be the tool to reach for",
     ("evaluate_change", "propose_change")),
    ("three ways to find cells matching a word — and only two of them mint a "
     "citable ref, so a misroute produces an answer that cannot be cited",
     ("search_nodes", "find_cells", "locate_concept")),
    ("the same paged read of the graph around one coordinate, under two "
     "argument spellings and two page sizes",
     ("trace_cell", "get_node_neighbors")),
    ("near-identical names, OPPOSITE provenance: the user's own psi schedule "
     "against the platform's own junction catalogue",
     ("inspect_thermal_bridges", "get_thermal_bridge_data")),
    ("adjacent names, opposite authority: the standard against stored, "
     "untrusted, owner-scoped web pages",
     ("search_knowledge", "search_agent_knowledge")),
    ("both retrieve from the corpus, and one of them also reads this file",
     ("search_knowledge", "anchor_quantity")),
)


@pytest.mark.parametrize("reason,cluster", RIVALS,
                         ids=["+".join(c[1]) for c in RIVALS])
def test_every_confusable_tool_names_its_rivals(reason, cluster):
    """A description that does not name the tool it will be confused with leaves
    the model to guess from the names, which is what the names cannot settle."""
    desc = _descriptions()
    missing_tools = [n for n in cluster if n not in desc]
    if missing_tools:
        assert set(missing_tools) <= FLAG_GATED, (
            f"{missing_tools} is not in the catalogue and is not flag-gated — a "
            "rival cluster must not name a tool that does not exist")
        pytest.skip(f"{missing_tools} not registered (harness flag off)")
    for name in cluster:
        for sibling in cluster:
            if sibling == name:
                continue
            assert sibling in desc[name], (
                f"{name} and {sibling} are confusable — {reason} — and {name}'s "
                f"description never names {sibling}. The model decides between "
                "them from the two descriptions alone.")


def test_the_rival_clusters_cover_the_overlaps_that_were_measured():
    """A cluster list nobody maintains is worse than none: it reads as coverage.

    So the count and the membership are asserted here, and the reason each
    cluster exists is stored beside it. Raise this deliberately when a new
    overlap is measured.
    """
    assert len(RIVALS) == 6
    named = {n for _, cluster in RIVALS for n in cluster}
    assert "export_answer" not in named, (
        "export_answer is a tombstone that only ever refuses — it is confusable "
        "with nothing, which is why its description is a refusal")
    desc = _descriptions()
    for name in named:
        assert name in desc or name in FLAG_GATED, name


# ── 3. opposite provenance must be stated, not implied by the name ───────────

#: A turn with no workbook is offered exactly the tools that need no workbook, so
#: this set IS the lane-B/lane-A split, read off production rather than typed.
def _needs_no_workbook(name: str) -> bool:
    return name in brain.KNOWLEDGE_TOOLS


#: Deliberately SPECIFIC phrases. A bare "this workbook" also occurs inside a
#: denial ("never this workbook"), so matching it would make the claim and the
#: disclaimer indistinguishable — which is the exact failure this test is about.
_CLAIMS_THE_WORKBOOK = (
    "this workbook's own", "the uploaded workbook's", "in this file",
    "this uploaded workbook", "the loaded phpp workbook", "of this workbook",
)
_DISCLAIMS_THE_WORKBOOK = (
    "needs no workbook", "not from anybody's workbook", "never this workbook",
    "not this building", "reads no workbook", "no workbook is needed",
)


@pytest.mark.parametrize("reason,cluster", RIVALS,
                         ids=["+".join(c[1]) for c in RIVALS])
def test_a_cluster_that_straddles_the_two_brains_states_which_side_it_is_on(
        reason, cluster):
    """The provenance rule, derived and not typed.

    ``get_thermal_bridge_data`` returns the platform's own 28-entry DfMA catalogue and is
    offered with no workbook at all; ``inspect_thermal_bridges`` reads the
    uploaded file's own psi schedule. The names are one word apart. A psi taken
    from the wrong one is a certified-looking number about a building nobody
    read, so both descriptions have to say which brain they are.
    """
    desc = _descriptions()
    if any(n not in desc for n in cluster):
        pytest.skip("cluster not fully registered (harness flag off)")
    lane_b = [n for n in cluster if _needs_no_workbook(n)]
    lane_a = [n for n in cluster if not _needs_no_workbook(n)]
    if not lane_b or not lane_a:
        pytest.skip(f"{cluster} sits on one side of the split only")
    for name in lane_b:
        low = desc[name].lower()
        assert any(p in low for p in _DISCLAIMS_THE_WORKBOOK), (
            f"{name} is offered on turns with NO workbook and is confusable with "
            f"{lane_a} which read the user's own file — its description never "
            "says it reads no workbook")
        assert "this workbook's own" not in low, (
            f"{name} needs no workbook but its description claims to read one")
    for name in lane_a:
        low = desc[name].lower()
        assert any(p in low for p in _CLAIMS_THE_WORKBOOK), (
            f"{name} reads the user's own workbook and is confusable with "
            f"{lane_b} which do not — its description never says whose numbers "
            "these are")


def test_the_provenance_vocabulary_is_a_witness_and_not_decoration():
    """Both halves must be findable in the live catalogue, and a mutation of one
    must not be — otherwise the check above passes on a substring of something
    else."""
    desc = _descriptions()
    blob = " ".join(desc.values()).lower()
    assert any(p in blob for p in _CLAIMS_THE_WORKBOOK)
    assert any(p in blob for p in _DISCLAIMS_THE_WORKBOOK)
    for mutant in ("needs no workbook!", "never this workbooks",
                   "this workbook's owns"):
        assert mutant not in blob


# ── 4. a description may not name a tool that does not exist ─────────────────

#: Names that were tools, or read like one, and are not in the catalogue. A
#: surviving description that still points at one sends the model to a tool it
#: cannot call. Add to this when a tool is deliberately removed.
RETIRED_TOOL_NAMES = frozenset({"read_assembly", "check_sheet", "xlsx_diff"})


def _dangling(desc: dict[str, str]) -> list[tuple[str, str]]:
    return sorted((owner, retired)
                  for owner, text in desc.items()
                  for retired in RETIRED_TOOL_NAMES
                  if retired in text)


def test_no_description_points_at_a_tool_that_is_not_registered():
    desc = _descriptions()
    dangling = _dangling(desc)
    assert not dangling, "\n".join(
        f"{owner}'s description names {retired}, which is not a registered tool"
        for owner, retired in dangling)


def test_the_dangling_check_can_actually_fail():
    """The detector runs over a synthetic catalogue that DOES point at a retired
    tool, because an empty result proves nothing about the detector."""
    retired = sorted(RETIRED_TOOL_NAMES)[0]
    planted = {"read_file": f"Call {retired} for the layer build."}
    assert _dangling(planted) == [("read_file", retired)]
    assert _dangling({"read_file": "Call read_file."}) == []
