"""Where each cognitive component would run, and what it is allowed to cost today.

WHY THIS LIVES IN `tests/` AND NOT IN `app/`

It is a registry of architectural claims, checked by gates and read by nobody at
runtime — which is exactly what `tests/benchmark_families.py` is, and that precedent
decided it. Putting it under `app/cognition/` would have added a module with no
production caller to a repository that has been bitten twice by exactly that
(the jobs runner with no submission half and the Task Ledger with no caller).

`infra/` owns the containers that exist. This owns the claim each phase of the
cognitive programme makes about its own footprint, which is a different thing: it is
the answer to *may this component run at all on the machine the platform is deployed
on*, and every phase from F2 onward had to answer it before writing a line.

`DOC 14` W15 states the gate in one sentence: **el cognitive roadmap no debe romper por
infraestructura.** The way that gate fails is not a crash. It is a phase adding a
resident process because nobody wrote down that the budget was already spent.

THE MEASUREMENT THAT MAKES THIS WORTH HAVING

Fourteen phases shipped and **not one of them added a resident process.** Measured, not
asserted: no compose file in this repository defines a Phoenix, an OTEL collector, a
Neo4j or a separate Qdrant, and the five services a plain `up -d` starts in production
are the same five as before F0 (`tests/test_infra_deploy_guards.py` pins that set).

Several phases chose the non-resident option explicitly and said so — F7 made
consolidation a durable job rather than a daemon, F12 declined to install DSPy, F5 kept
Brain C on its own schema rather than a graph server. Each of those was the right call
and none of them was recorded anywhere a later phase would look. This module is that
record, so the fifteenth phase does not have to re-derive it.

WHAT IT DELIBERATELY DOES NOT DO

It does not split the application into seven processes. `DOC 01 §33` is explicit about
the order — *primero separaría boundaries y workers; después se asignan recursos* — and
`DOC 14` W15 is explicit that a single 8 GB VPS is not the final target but is the
current one. Seven services on a host that cannot run them would be infrastructure
built for a machine nobody has, measured by nobody. So what is built is the
**boundary**: which module belongs to which future service, as data, with a gate that
every module is assigned. Moving a boundary is then a diff, and starting a process is a
separate decision somebody takes on a bigger machine.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

#: The host, from `docs/deployment.md`: *a single VPS, 4 vCPU / 8 GB RAM*, described
#: there as a 7.8 GiB box. Read from the deployment document rather than restated as a
#: constant somebody has to remember, which is the whole lesson of the closed-phase
#: guard freezing at F4 — except a number cannot be parsed out of prose safely, so it
#: is written once, here, and `tests/test_deployment.py` checks the document still
#: says it.
HOST_MIB = 7987

#: `DOC 15 §17`'s physical target. **`DOC 14` W15 lists six and `DOC 15 §17` draws
#: eight, and they are the same picture**: W15 folds the work queue into the
#: orchestrator and the LibreOffice pool into the workbook workers, and names the
#: observability service that `§17` draws as a box but omits from its prose list.
#: `DOC 00 §2` puts `DOC 15` above `DOC 14`, so the eight are canonical and W15's six
#: are a summary of them — recorded here rather than left as a twenty-first conflict.
Service = Literal[
    "api_orchestrator",     # the FastAPI app: routing, identity, the answer path
    "work_queue",           # durable jobs; folded into the orchestrator by `DOC 14`
    "workbook_workers",     # compile, recalc, evaluate — the only writers of a file
    "libreoffice_pool",     # the single-writer resource the workbook workers share
    "research_workers",     # egress, missions, claim work
    "memory_workers",       # consolidation, extraction, sleep-time passes
    "knowledge_services",   # retrieval, corpus, concepts, temporal facts
    "observability",        # collector and evaluation harness
]

SERVICES: tuple[str, ...] = (
    "api_orchestrator", "work_queue", "workbook_workers", "libreoffice_pool",
    "research_workers", "memory_workers", "knowledge_services", "observability",
)

#: What a component costs the current host.
#:
#:   ``resident``   a process that is up whenever production is up. **Requires F15
#:                  before it exists**, which is the rule this module enforces.
#:   ``on_demand``  runs inside an existing process when asked — a durable job, a
#:                  request handler, a CLI. Costs nothing while idle.
#:   ``dev_only``   exists but is switched off in production by configuration.
#:   ``not_built``  declined, with the reason recorded.
Disposition = Literal["resident", "on_demand", "dev_only", "not_built"]


@dataclass(frozen=True)
class Component:
    """One thing a phase built, and what running it costs."""

    name: str
    #: The phase that introduced it, as it appears in `docs/HANDOFF.md`.
    phase: str
    disposition: Disposition
    service: Service
    #: A path or dotted name in this repository that PROVES the disposition, resolved
    #: by `tests/test_deployment.py`. A disposition with no evidence is an opinion —
    #: the same rule `operators.implemented_by` follows.
    evidence: str
    #: Why it is not resident, in the phase's own terms. Required for everything that
    #: is not `resident`, because "we did not get to it" and "it must not be" are
    #: different facts and only one of them is a decision.
    reason: str
    #: Measured resident footprint, in MiB. `None` means nobody measured it, which is
    #: the honest value for everything that has never run.
    footprint_mib: Optional[int] = None


COMPONENTS: tuple[Component, ...] = (
    # ── the answer path, which was resident before the programme started ──────
    Component(
        name="agent loop and API",
        phase="F0", disposition="resident", service="api_orchestrator",
        evidence="docs/deployment.md",
        reason="The product. One uvicorn worker, because the vector store is "
               "single-writer — `DOC 01 §33` says scale the machine, never add "
               "workers.",
        # The MEASURED peak, not the 6 GiB cap. `docs/deployment.md` records ~4.0 GiB
        # with one compiled session, and prices the cap as *50 % over the measured
        # peak*. A budget built on caps is a budget built on the worst case somebody
        # allowed, which is not what a newcomer has to fit inside.
        footprint_mib=4096),
    Component(
        name="LibreOffice",
        phase="F0", disposition="on_demand", service="libreoffice_pool",
        evidence="ai-svc/app/phpp_graph_eval.py",
        reason="Spawned per recalculation and bounded by "
               "`PLATFORM_RECALC_MAX_CONCURRENCY=1`: it is single-writer, so a pool of "
               "one is not a limitation to lift but the correctness condition. Its "
               "~1.1 GiB is INSIDE the backend's measured peak, not additional to "
               "it — `docs/deployment.md` decomposes the ~3.9 GiB session as RAG "
               "index plus compiled graph plus one recalculation.",
        footprint_mib=1100),

    # ── the programme's own components, none of them resident ─────────────────
    Component(
        name="task graph",
        phase="F1", disposition="on_demand", service="work_queue",
        evidence="ai-svc/app/cognition/task_graph.py",
        reason="A table on the existing database, written by the durable turn. No "
               "process of its own.",
        footprint_mib=0),
    Component(
        name="OTEL collector",
        phase="F2", disposition="dev_only", service="observability",
        evidence="ai-svc/app/settings.py",
        reason="`PLATFORM_OTEL_EXPORTER` defaults to `none` and production runs it that "
               "way; `otlp` is deliberately absent from the exporter list because it "
               "needs a package the image does not carry. A collector is the "
               "resident process this phase would have added, and F2 declined it.",
        footprint_mib=None),
    Component(
        name="planner and solver",
        phase="F3", disposition="on_demand", service="api_orchestrator",
        evidence="ai-svc/app/cognition/solver.py",
        reason="Deterministic and in-process. It runs in shadow beside the loop and "
               "costs a function call.",
        footprint_mib=0),
    Component(
        name="semantic layer",
        phase="F4", disposition="on_demand", service="knowledge_services",
        evidence="ai-svc/app/cognition/concepts.py",
        reason="A curated lexicon of fifteen concepts held in module data, "
               "deliberately not an embedding index — the runtime encoder is "
               "English-only, so the alternative would have cost a model as well as "
               "a process.",
        footprint_mib=0),
    Component(
        name="temporal context store",
        phase="F5", disposition="on_demand", service="knowledge_services",
        evidence="ai-svc/app/cognition/temporal.py",
        reason="`DOC 02 §13` T1 requires the first phase to run with **no graph "
               "server**, and the benchmark that would justify one (T5: Graphiti vs "
               "FalkorDB vs Neo4j) is still open. Tables on the existing database.",
        footprint_mib=0),
    Component(
        name="research missions",
        phase="F6", disposition="on_demand", service="research_workers",
        evidence="ai-svc/app/jobs_runner.py",
        reason="`DOC 06 §11` puts a mission in the jobs runner rather than the "
               "interactive thread. The runner is a thread of the existing process, "
               "so a mission costs nothing while none is running.",
        footprint_mib=0),
    Component(
        name="context assembly shadow",
        phase="F7", disposition="on_demand", service="memory_workers",
        evidence="ai-svc/app/cognition/context_shadow.py",
        reason="F7 built the assembler and nothing called it, which #150 measured as "
               "one of the two reasons Brain C and Brain D reach no answer. The "
               "shadow is the caller: it runs after `close_turn` has persisted the "
               "turn, records what would have been assembled and returns nothing. "
               "Wiring it for real changes every answer, which is a phase and needs "
               "this measurement first.",
        footprint_mib=0),
    Component(
        name="memory consolidation",
        phase="F7", disposition="on_demand", service="memory_workers",
        evidence="ai-svc/app/cognition/turn_tasks.py",
        reason="`DOC 09 §3` puts consolidation off the online path and the obvious "
               "reading is a daemon. F7 made it a durable job submitted only when a "
               "trigger has fired — a job per closing turn would be "
               "`write_amplification` going the wrong way, and a daemon would be a "
               "resident process this machine has no room for.",
        footprint_mib=0),
    Component(
        name="experience store",
        phase="F8", disposition="on_demand", service="memory_workers",
        evidence="ai-svc/app/cognition/experience.py",
        reason="Tables and an extractor that runs inside consolidation. Note that it "
               "is write-only in production for a different reason entirely — see "
               "`operators.BLOCKED` — which is a wiring gap, not a budget one.",
        footprint_mib=0),
    Component(
        name="specialist agents",
        phase="F9", disposition="on_demand", service="api_orchestrator",
        evidence="ai-svc/app/cognition/agents.py",
        reason="`DOC 14` W9 warns against a persona per tool and this phase went "
               "further: an agent is a **lookup on the operator**, so six specialists "
               "cost six dataclasses rather than six processes.",
        footprint_mib=0),
    Component(
        name="long-horizon supervisor",
        phase="F10", disposition="on_demand", service="work_queue",
        evidence="ai-svc/app/cognition/supervisor.py",
        reason="A directive is a queued row read at the worker's next cooperative "
               "checkpoint. Crossing processes for free is exactly why it is not a "
               "watcher process of its own.",
        footprint_mib=0),
    Component(
        name="event and evidence bundles",
        phase="F11", disposition="on_demand", service="knowledge_services",
        evidence="ai-svc/app/cognition/event_memory.py",
        reason="`DOC 12 §3`: a workbook item is a binding and a reference, never a "
               "copy, and `§9` refuses to load images on every question. So the "
               "modality that would have needed a VLM service is the one the phase "
               "declined to serve.",
        footprint_mib=0),
    Component(
        name="Phoenix / optimisation lab",
        phase="F12", disposition="not_built", service="observability",
        evidence="ai-svc/tests/test_optimization.py",
        reason="`DOC 17 §8` prices Phoenix at a resident JVM-scale service and "
               "`DOC 08 §14` says it organises the laboratory without deciding "
               "promotion policy — so it buys nothing the gate needs. DSPy and GEPA "
               "are not installed either, asserted by a test: a dependency added "
               "before the data exists makes the cost real and the measurement "
               "fictional.",
        footprint_mib=None),
    Component(
        name="meta agent graph",
        phase="F13", disposition="on_demand", service="observability",
        evidence="ai-svc/app/cognition/meta_graph.py",
        reason="Derived from registries already in memory when it is asked. It is "
               "the cheapest possible form of an architecture graph precisely "
               "because nothing stores it.",
        footprint_mib=0),
    Component(
        name="causal model registry",
        phase="F14", disposition="on_demand", service="knowledge_services",
        evidence="ai-svc/app/cognition/causal.py",
        reason="Two tables and no estimator. DoWhy is not installed, and the four "
               "tools of `DOC 07 §11` are not offered, so nothing here runs unless a "
               "person registers a model.",
        footprint_mib=0),
)


#: Which future service each cognition module belongs to. **Named, not inferred** — the
#: same rule `meta_graph._FAMILY_AGENT` follows, and for the same reason: a filename
#: does not say which boundary a module is on, and guessing would draw the boundary
#: wherever the alphabet happened to fall.
#:
#: This is `DOC 01 §33`'s *primero separaría boundaries* done as data. Nothing splits
#: today; the value is that when somebody does, the assignment is a diff to argue with
#: rather than a judgement to make under time pressure.
MODULE_SERVICE: dict[str, Service] = {
    # the control plane: what to do, and what may be claimed
    "types": "api_orchestrator",
    "task_graph": "work_queue",
    "turn_tasks": "api_orchestrator",
    # Lifespan coordination lives with the API process; store owners still own
    # their own schema and close operations.
    "lifecycle": "api_orchestrator",
    "operators": "api_orchestrator",
    "planner": "api_orchestrator",
    "runner": "api_orchestrator",
    "logical_form": "api_orchestrator",
    "solver": "api_orchestrator",
    "pure": "api_orchestrator",
    "recovery": "api_orchestrator",
    "shadow": "api_orchestrator",
    "agents": "api_orchestrator",
    # knowledge: what is true, and since when
    "concepts": "knowledge_services",
    "ontology_runtime": "knowledge_services",
    "bindings": "knowledge_services",
    "semantic_graph": "knowledge_services",
    "temporal": "knowledge_services",
    "project_history": "knowledge_services",
    "event_memory": "knowledge_services",
    "causal": "knowledge_services",
    # memory: what to keep, and what to forget
    "memory_policy": "memory_workers",
    "consolidation": "memory_workers",
    "assembler": "memory_workers",
    # The context shadow gathers from all four sources and calls the assembler, so it
    # sits where the assembler does. It reads Brain C and Brain D across the boundary,
    # which a split would have to pay for — and measuring that cost is part of what
    # the shadow exists to make possible.
    "context_shadow": "memory_workers",
    "experience": "memory_workers",
    "extractor": "memory_workers",
    # J4's claim verification is the one module with a caller on **both** sides:
    # `brain` runs `verify` on every answer, and `consolidation` runs
    # `verify_recent` offline. It is declared here rather than there because
    # `verify` is a **pure function over a string and a list** — no store, no
    # connection, nothing to co-locate — so the memory workers calling it across a
    # split would pay an import and nothing else. The side that cannot move is the
    # answer path, and that is the orchestrator.
    "claims": "api_orchestrator",
    # the rest
    "research": "research_workers",
    "supervisor": "work_queue",
    # J5's risk gate reads the tool surface and nothing else — no store, no
    # connection — so it goes where the dispatch it describes happens.
    "risk": "api_orchestrator",
    "optimization": "observability",
    "meta_graph": "observability",
}


def residents() -> tuple[Component, ...]:
    """Everything that is up whenever production is up."""
    return tuple(c for c in COMPONENTS if c.disposition == "resident")


def resident_footprint_mib() -> int:
    """What the resident set has been MEASURED to use — never what it is capped at.

    The distinction is the whole reason this function exists. `mem_limit` in the
    compose file bounds the worst case somebody allowed; `docs/deployment.md` prices
    the backend's 6 GiB cap as *50 % over the measured ~4.0 GiB peak*. Sum the caps
    and you get a number that is both larger than the truth and, across production
    and the dev stack together, larger than the host — so cap arithmetic answers
    "does this fit" with "no" even when it does.

    `headroom_mib` is therefore built on the measured figure, and a component with no
    measurement contributes nothing to it because it cannot honestly contribute
    anything. Measuring a new resident is machine B's job; this is the number it
    would be measured against.
    """
    return sum(c.footprint_mib or 0 for c in residents())


def headroom_mib() -> int:
    """What is left of the host once the measured resident set is running.

    Not free space for a newcomer: the dev stack shares this machine and the four
    always-on services with no `mem_limit` at all are not in the resident sum. It is
    the ceiling a proposal has to come in under, not the room it has.
    """
    return HOST_MIB - resident_footprint_mib()


def by_phase(phase: str) -> tuple[Component, ...]:
    return tuple(c for c in COMPONENTS if c.phase == phase)


def unmeasured() -> tuple[Component, ...]:
    """Components whose footprint nobody has measured. Every one is unbuilt."""
    return tuple(c for c in COMPONENTS if c.footprint_mib is None)
