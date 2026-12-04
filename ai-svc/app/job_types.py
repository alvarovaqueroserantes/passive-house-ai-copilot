"""The job types a request may ask for, by name.

WHY A REGISTRY AND NOT A ROUTE PER JOB.

``jobs_runner.submit`` takes ``fn: Callable[[], Any]`` — a Python closure. A
request can carry a name and arguments; it cannot carry a closure. That single
signature is the reason nothing outside this process has ever been able to start
a job: the runner half of the background surface has existed since Wave 4, fully
tested, and the submission half did not exist at all. Every job row in production
was created as a side effect of uploading a workbook.

So this is the missing half, and it is deliberately the smallest thing that can
be it: a name to a factory, validated at the boundary. There is no plugin system
here and no pretence of one.

This paragraph used to end "**one entry** ... until then this file is honest about
being a table of one", and said that a second type would "add a line". It did:
``design_search`` is the second, added 2026-09-01, and it added a factory and a
line. The prediction is left visible rather than deleted, because a design whose
own forecast held is worth more on the record than a tidy sentence.

WHAT IT REFUSES, AND WHY EACH REFUSAL IS HERE.

*An unknown name* is a 400, never a 404 — the caller sent something wrong, they
did not fail to find something.

*A duplicate* is a 409. ``submit`` does not deduplicate, and the workbook lane is
ONE FIFO worker: N submissions of the same compile become N serial occupants of
the only lane that honours the serialisation rule, each holding the single
workbook slot for the length of a cold compile (70.20 s measured on the real
9.73 MB workbook). A retry button that a user presses twice must not cost 140
seconds of everybody else's uploads.

*A file that is not the caller's* is a 404, through ``_uploaded_path``'s required
owner argument — the ruling this repository paid for across nineteen routes.

WHAT IT DOES NOT DO. It does not run anything, hold a slot, or import ``brain``.
That last one is a rule and not an accident: ``toolkit`` imports ``tool_schemas``
and the harness at module scope, and ``brain`` imports ``toolkit``, so anything
reachable from ``toolkit`` at import time may not reach ``brain``. This module is
imported by ``main`` only, and imports only ``jobs_runner``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urljoin

from . import conversations, jobs_runner

#: name -> (args, owner, resolved workbook path) -> the submitted job row.
#: The factory returns the row rather than the closure so each type keeps
#: ownership of its own lane, workbook binding and output suffix — those are
#: facts about the job, not about the route.
Factory = Callable[[dict, str, Optional[Path]], Optional[dict]]


def _graph_compile(args: dict, owner: str, path: Optional[Path]) -> Optional[dict]:
    """Recompile a workbook's formula graph.

    The one job type that has ever existed. It was reachable only by uploading
    the file again — which, since uploads are content-addressed, costs the
    transfer of a 10 MB workbook and one more row in the registry to recover from
    a compile that was OOM-killed or lost to a redeploy.
    """
    if path is None:
        raise ValueError("graph_compile needs a file_id")
    return jobs_runner.submit_graph_compile(
        path, owner=owner, conversation_id=args.get("conversation_id") or None)


def _design_search(args: dict, owner: str, path: Optional[Path]) -> Optional[dict]:
    """Search for the smallest change set that brings a KPI under a limit.

    THE SECOND TYPE, and this file's docstring said what that would look like: "a
    name to a factory... When a second job type exists it adds a line." This is
    the line, and the table stops being a table of one.

    Validated HERE rather than in `design_search`, because these are facts about
    the REQUEST and the module underneath must be callable from a test without a
    route's vocabulary. A limit that is not a number is a caller error; a limit no
    lever can reach is a measurement, and only the second belongs downstream.
    """
    if path is None:
        raise ValueError("design_search needs a file_id")
    # ONE validator, shared with the tool executor and with `submit_design_search`
    # itself. The checks used to live here in full, and every real request went
    # through the OTHER, weaker path: `POST /jobs` is not how a design search
    # starts — the agent goes `toolkit.search_design -> submit_design_search`, so
    # a NaN limit and `max_levers=-4` were accepted there while being refused here.
    # A rule written twice is a rule that diverges; this file keeps only the fact
    # it alone knows, which is that a route request must name a file.
    kpi, limit, max_levers, levers = jobs_runner.validate_design_search(
        kpi=args.get("kpi"), limit=args.get("limit"),
        max_levers=args.get("max_levers"), levers=args.get("levers"))
    return jobs_runner.submit_design_search(
        path, kpi=kpi, limit=limit,
        standard=str(args.get("standard") or "file"),
        owner=owner, conversation_id=args.get("conversation_id") or None,
        max_levers=max_levers, levers=levers)


def _web_research(args: dict, owner: str, path: Optional[Path]) -> Optional[dict]:
    """Bounded same-domain observations; only the human confirmation path saves."""
    from . import web_knowledge, web_search

    conversation_id = str(args.get("conversation_id") or "")
    # Direct /jobs requests may omit a project. Derive it from the owned
    # conversation; a supplied conflicting value is rejected, never adopted.
    conversation = conversations.get(conversation_id, owner=owner) if str(owner or "").strip() else None
    project_id = (conversation or {}).get("project_id")
    if "project_id" in args and args.get("project_id") != project_id:
        raise web_knowledge.KnowledgeValidationError(
            "The research project does not match the current conversation.", code="NOT_OBSERVED",
            guidance="Reload the current conversation and use its project context.")
    web_knowledge.validate_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
    if set(args) - {"url", "max_pages", "conversation_id", "project_id"}:
        raise ValueError("web_research accepts URL, page bound and trusted conversation/project context only")
    seed = web_search.validate_web_url(str(args.get("url") or ""))
    max_pages = max(1, min(int(args.get("max_pages") or 5), 20))
    def _run() -> dict:
        # A job can wait after enqueue. Recheck authority at execution, not only
        # when it was submitted, before any egress occurs.
        web_knowledge.validate_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
        queue = [seed.canonical]
        visited: set[str] = set()
        observations: list[dict] = []
        errors: list[dict] = []
        while queue and len(visited) < max_pages:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            try:
                web_knowledge.validate_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
                page = web_search.open_web_url(current)
                web_knowledge.validate_context(owner=owner, conversation_id=conversation_id, project_id=project_id)
                observation = web_knowledge.record_observation(
                    owner=owner, conversation_id=conversation_id, project_id=project_id,
                    page=page, requested_url=current, extractor_version="web-open-v1",
                )
                observations.append(observation)
                if page.get("document_type") == "html":
                    for href in page.get("links", []):
                        candidate = urljoin(page["url"], str(href))
                        try:
                            link = web_search.validate_web_url(candidate)
                        except web_search.WebSearchError:
                            continue
                        if link.domain == seed.domain and link.canonical not in visited:
                            queue.append(link.canonical)
            except web_knowledge.KnowledgeValidationError:
                # Context can be deleted or rebound while the network call runs.
                # Stop immediately instead of following the next queued URL.
                raise
            except (ValueError, web_search.WebSearchError) as exc:
                errors.append({"url": current, "error": str(exc)})
        return {"seed_url": seed.canonical, "visited": len(visited),
                "observations": observations, "errors": errors,
                "partial": bool(queue or errors)}

    return jobs_runner.submit(
        jobs_runner.JOB_WEB_RESEARCH, _run, owner=owner,
        lane=jobs_runner.LANE_HOUSEKEEPING,
        conversation_id=conversation_id,
        args={"seed_url": seed.canonical, "max_pages": max_pages,
              "project_id": project_id},
        output_suffix=".json",
    )


def _research_mission(args: dict, owner: str, path: Optional[Path]) -> Optional[dict]:
    """A structured research mission (`DOC 06`), not the bounded crawl above.

    The crawl takes a URL and follows links. This takes an **objective** and answers
    the questions a mission decomposes into, ending on its coverage contract rather
    than on a page count. Both remain: `DOC 06 §17` keeps `web_search` and `web_open`
    for simple questions, and the crawl is still the right tool for *read this
    supplier's site*.

    Everything the mission constrains itself with is resolved **here**, from the owned
    conversation and its project's workbook — never from the caller. `DOC 06 §3` is the
    reason: a caller-supplied coordinate is a caller's claim about the file, and a
    mission built on one searches for what the project may not even need.
    """
    from . import phpp_projects, web_knowledge, web_search
    from .cognition import research

    conversation_id = str(args.get("conversation_id") or "")
    conversation = conversations.get(conversation_id, owner=owner) if str(owner or "").strip() else None
    project_id = (conversation or {}).get("project_id")
    if "project_id" in args and args.get("project_id") != project_id:
        raise web_knowledge.KnowledgeValidationError(
            "The research project does not match the current conversation.",
            code="NOT_OBSERVED",
            guidance="Reload the current conversation and use its project context.")
    web_knowledge.validate_context(owner=owner, conversation_id=conversation_id,
                                   project_id=project_id)
    allowed = {"objective", "kind", "concepts", "targets", "geography", "high_impact",
               "conversation_id", "project_id"}
    if set(args) - allowed:
        raise ValueError(
            f"research_mission accepts {sorted(allowed - {'conversation_id', 'project_id'})} "
            "and trusted conversation context only")

    # Refused up front rather than reported as empty coverage: a mission with no way
    # to search is not incomplete, it never started.
    if web_search.configured_provider() is None:
        raise RuntimeError(
            "Web search is not configured, so a research mission has nothing to do.")

    workbook_sha = ""
    if project_id:
        project = phpp_projects.get(str(project_id), owner) or {}
        for entry in project.get("files") or ():
            sha = str((entry or {}).get("content_sha") or "").strip()
            if sha:
                workbook_sha = sha
                break

    raw_targets = args.get("targets") or {}
    targets = {k: (v[0], v[1]) for k, v in raw_targets.items()
               if isinstance(v, (list, tuple)) and len(v) == 2}
    if len(targets) != len(raw_targets):
        raise ValueError("each target must be [value, unit]")
    anchors = research.resolve_anchors(
        concepts=[str(c) for c in (args.get("concepts") or ())],
        workbook_sha=workbook_sha, targets=targets)

    mission = research.plan(
        objective=str(args.get("objective") or ""),
        kind=str(args.get("kind") or ""), owner=owner, anchors=anchors,
        project_id=str(project_id) if project_id else None,
        geography=str(args.get("geography") or ""),
        high_impact=bool(args.get("high_impact")))
    research.save(mission, anchors=anchors)

    def _run() -> dict:
        # Authority is rechecked at execution, before any egress: a job can wait in
        # the queue while the conversation it belongs to is deleted or rebound.
        web_knowledge.validate_context(owner=owner, conversation_id=conversation_id,
                                       project_id=project_id)
        return research.run(mission)

    return jobs_runner.submit(
        jobs_runner.JOB_RESEARCH_MISSION, _run, owner=owner,
        lane=jobs_runner.LANE_HOUSEKEEPING,
        conversation_id=conversation_id,
        args={"mission_id": mission.id, "kind": mission.kind,
              "questions": len(mission.questions), "project_id": project_id},
        output_suffix=".json",
    )


#: Whether the type needs ``args["file_id"]`` resolved to a path the owner holds.
REGISTRY: dict[str, tuple[Factory, bool]] = {
    jobs_runner.JOB_GRAPH_COMPILE: (_graph_compile, True),
    jobs_runner.JOB_DESIGN_SEARCH: (_design_search, True),
    jobs_runner.JOB_WEB_RESEARCH: (_web_research, False),
    # False: a mission resolves its own workbook from the owned conversation's
    # project, so there is no caller-supplied `file_id` to check.
    jobs_runner.JOB_RESEARCH_MISSION: (_research_mission, False),
}


def known() -> tuple[str, ...]:
    return tuple(sorted(REGISTRY))


def active_duplicate(name: str, path: Optional[Path], owner: str) -> Optional[dict]:
    """An unfinished job of this type already covering the same workbook, if any.

    Keyed on the workbook's CONTENT, not on its file id, because that is what the
    lane serialises on (``jobs_runner.content_key``) and what a second compile
    would actually contend for. Two uploads of one workbook are one compile.

    It keys on the workbook and the job NAME, so a design search does not collide
    with a compile of the same file — they are different work. Two SEARCHES of one
    workbook do collide, and should: each holds the single session slot for
    minutes, and the second would be measuring the same building.
    """
    if path is None:
        return None
    key = jobs_runner.content_key(path)
    if not key:
        return None
    for job in conversations.list_jobs(
            owner, status=conversations.JOB_ACTIVE_STATUSES, limit=200):
        if job.get("name") != name:
            continue
        if (job.get("args") or {}).get("content_key") == key:
            return job
    return None


def start(name: str, args: dict, *, owner: str,
          path: Optional[Path] = None) -> dict:
    """Submit one job of type ``name``. Raises ``KeyError`` for an unknown name."""
    factory, _needs_file = REGISTRY[name]
    row = factory(dict(args or {}), owner, path)
    if row is None:
        raise RuntimeError(f"the {name} job could not be scheduled")
    return row


def needs_file(name: str) -> bool:
    return REGISTRY[name][1]
