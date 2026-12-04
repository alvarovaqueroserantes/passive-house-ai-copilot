"""F15: what the cognitive programme is allowed to cost, and the boundary it drew.

`DOC 14` W15's gate is one sentence — *el cognitive roadmap no debe romper por
infraestructura* — and the way it fails is not a crash. It is a phase adding a resident
process because nobody wrote down that the budget was already spent.

So these guards do two things. They pin the **measurement that says fourteen phases
never spent it**, so the claim cannot quietly stop being true; and they check the
boundary map is total, so `DOC 01 §33`'s *primero separaría boundaries* is a diff rather
than a judgement somebody makes later under pressure.

What they deliberately do not do is assert anything about containers that
`tests/test_infra_deploy_guards.py` already owns — the backend's memory limit, the
profiles keeping three services out of production, log rotation. This file JOINS the
cognitive registry to that already-pinned set. Restating it would give two places to
correct and one of them would rot.
"""
from __future__ import annotations

import pathlib

import pytest
import yaml

from tests import deployment_map as D
from tests.phases import closed_phases

REPO = pathlib.Path(__file__).resolve().parents[2]
COGNITION = pathlib.Path(__file__).resolve().parents[1] / "app" / "cognition"

#: The five a plain `up -d` starts. Read from the same file
#: `tests/test_infra_deploy_guards.py` pins, so the two cannot disagree about what
#: production is — only about what it means.
def _always_on() -> set[str]:
    doc = yaml.safe_load((REPO / "infra" / "docker-compose.prod.yml")
                         .read_text(encoding="utf-8"))
    return {name for name, body in (doc.get("services") or {}).items()
            if not (body or {}).get("profiles")}


# ── the measurement this phase exists to keep true ───────────────────────────


def test_no_phase_of_the_programme_added_a_resident_process():
    """The claim in `deployment.py`'s docstring, made checkable.

    Four resident components were on the table across the programme — F2's OTEL
    collector, F5's graph server, F7's consolidation daemon, F12's Phoenix — and every
    one was declined, in most cases with the reason written into the phase. The plan
    says a resident component *exige F15 antes, no después*; this is the assertion
    that says none arrived early.

    Searched over every compose file rather than the production one alone, because a
    service that lands in `docker-compose.dev.yml` is still a service somebody has to
    run somewhere, and the dev stack shares the host.
    """
    banned = ("phoenix", "otel-collector", "opentelemetry-collector",
              "neo4j", "falkordb", "qdrant")
    found: list[str] = []
    for path in sorted((REPO / "infra").glob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for name, body in (doc.get("services") or {}).items():
            image = str((body or {}).get("image", "")).lower()
            for word in banned:
                if word in name.lower() or word in image:
                    found.append(f"{path.name}:{name}")
    assert found == [], (
        f"{found} would be a resident process this host has no room for. If the "
        "machine grew, say so in `deployment.COMPONENTS` with the measured footprint "
        "and move the component's disposition — do not delete this guard.")


def test_the_registry_agrees_with_what_production_actually_starts():
    """The join, and the only thing this file asserts about containers.

    A component declared `resident` must correspond to something production runs; a
    production service the registry has never heard of means a phase shipped a
    process without declaring it. Both directions, because each is a different
    accident.
    """
    always_on = _always_on()
    assert always_on, "no unprofiled services found — the compose shape moved"

    # The cognitive programme owns exactly one of them: the API that answers.
    declared = {c.name for c in D.residents()}
    assert declared == {"agent loop and API"}, (
        f"the resident set is now {sorted(declared)}. A second resident component is "
        "the thing `DOC 14` W15 exists to gate — it needs a measured footprint and a "
        "machine that fits it, not a registry entry.")

    # …and it is the backend, which production does start.
    assert "backend" in always_on, (
        f"production starts {sorted(always_on)} and the backend is not among them, "
        "so the one resident component in the registry does not exist")


def test_a_footprint_is_recorded_only_for_something_that_has_run():
    """`None` is the honest value for a component nobody has measured.

    The temptation with a budget table is to fill every cell, and a plausible number
    for a process that has never started is exactly the unmeasured-number-as-fact
    failure this platform refuses everywhere else. So the rule is inverted: anything
    with a footprint must be built, and anything unbuilt must have none.
    """
    for component in D.COMPONENTS:
        if component.footprint_mib is None:
            assert component.disposition in ("not_built", "dev_only"), (
                f"{component.name} is {component.disposition} and has no measured "
                "footprint. Something that runs has a number.")
        else:
            assert component.disposition in ("resident", "on_demand"), (
                f"{component.name} is {component.disposition} and carries a "
                f"footprint of {component.footprint_mib} MiB. Where was it measured?")
            assert component.footprint_mib >= 0


def test_a_cap_is_not_a_budget_and_the_arithmetic_says_so():
    """Why `headroom_mib` is built on a measured peak and not on `mem_limit`.

    Measured, and my first version of this guard got it backwards — it asserted the
    production caps oversubscribe the host and they do not: they sum to 7 680 MiB
    against 7 987, fitting with about 300 to spare. The real shape is two facts, both
    of which defeat cap arithmetic:

      * **production and the dev stack share this machine**, and their bounded
        services together (6 144 always-on + 3 072 dev) ask for more than the host
        has. They coexist because caps bound a worst case nobody reaches;
      * **four of the five always-on production services declare no cap at all** —
        Caddy, both oauth2-proxies and the frontend — which is deliberate: the
        backend's limit exists so the OOM killer chooses it rather than the only
        listener on 443. A sum that omits four services is not a budget either.

    So a resident newcomer is admitted against the *measured* ~4.0 GiB, and measuring
    is machine B's job.
    """
    def caps(path: str) -> dict[str, int]:
        doc = yaml.safe_load((REPO / "infra" / path).read_text(encoding="utf-8"))
        out = {}
        for name, body in (doc.get("services") or {}).items():
            limit = str((body or {}).get("mem_limit") or "")
            if limit.endswith("g"):
                out[name] = int(float(limit[:-1]) * 1024)
            elif limit.endswith("m"):
                out[name] = int(limit[:-1])
        return out

    prod, dev = caps("docker-compose.prod.yml"), caps("docker-compose.dev.yml")
    assert prod and dev, "no memory caps found — the compose shape moved"

    always_on = _always_on()
    bounded_always_on = sum(v for k, v in prod.items() if k in always_on)
    assert bounded_always_on + sum(dev.values()) > D.HOST_MIB, (
        f"production's always-on caps ({bounded_always_on} MiB) plus the dev stack's "
        f"({sum(dev.values())} MiB) now fit in {D.HOST_MIB} MiB. If that is real, cap "
        "arithmetic has become usable and `headroom_mib` should say so instead of "
        "refusing to.")

    uncapped = sorted(always_on - set(prod))
    assert len(uncapped) == 4, (
        f"{uncapped} always-on services declare no memory cap; there were four, and "
        "the number matters because it is why summing caps is not a budget. If one "
        "gained a cap, good — say so here.")

    assert "never what it is capped at" in (D.resident_footprint_mib.__doc__ or "")


def test_the_host_size_is_the_one_the_deployment_document_records():
    """`HOST_MIB` is written once, and this is what stops it drifting from reality.

    A number cannot be parsed out of prose safely, so it is not derived — but the
    document's own statement of the machine can be checked for, and a VPS resize that
    updates the document and not the constant is exactly the drift this catches.
    """
    doc = (REPO / "docs" / "deployment.md").read_text(encoding="utf-8")
    assert "4 vCPU / 8 GB RAM" in doc, (
        "docs/deployment.md no longer describes the host as 4 vCPU / 8 GB. If the "
        f"machine changed, `deployment.HOST_MIB` ({D.HOST_MIB}) is now wrong and "
        "every headroom answer with it.")
    assert "7.8 GiB" in doc
    assert 7900 < D.HOST_MIB < 8000, D.HOST_MIB


def test_the_measured_peak_is_the_one_the_deployment_document_records():
    """The resident figure is 4.0 GiB because the document measured it, not 6.

    `docs/deployment.md` prices the 6 GiB cap as *50 % over the measured ~4.0 GiB
    peak*, and decomposes a session as RAG index plus compiled graph plus one
    LibreOffice recalculation at ~3.9 GiB. Taking the cap instead would overstate the
    resident set by 2 GiB and answer "no room" to a component that fits.
    """
    doc = (REPO / "docs" / "deployment.md").read_text(encoding="utf-8")
    assert "~4.0 GiB peak" in doc and "3.9 GiB" in doc, (
        "the measured peak moved in docs/deployment.md; `deployment.COMPONENTS` "
        "carries 4096 MiB for the API and needs to follow")
    api = next(c for c in D.COMPONENTS if c.name == "agent loop and API")
    assert api.footprint_mib == 4096
    assert D.headroom_mib() == D.HOST_MIB - 4096


# ── the boundary map (`DOC 01 §33`, `DOC 15 §17`) ────────────────────────────


def test_every_cognition_module_is_on_exactly_one_side_of_the_boundary():
    """Total, so a new module has to be placed rather than defaulting somewhere.

    The map is named rather than inferred, for the reason `meta_graph._FAMILY_AGENT`
    is: a filename does not say which boundary a module is on, and inferring it would
    draw the line wherever the alphabet happened to fall.
    """
    modules = {p.stem for p in COGNITION.glob("*.py") if p.stem != "__init__"}
    assigned = set(D.MODULE_SERVICE)
    assert modules == assigned, (
        f"unassigned: {sorted(modules - assigned)}; assigned but gone: "
        f"{sorted(assigned - modules)}. A module with no service is a module whose "
        "boundary nobody chose.")
    unknown = {s for s in D.MODULE_SERVICE.values() if s not in D.SERVICES}
    assert not unknown, f"{sorted(unknown)} are not services of `DOC 15 §17`"


def test_no_cognition_module_belongs_to_the_workbook_services():
    """`DOC 01 §32`'s central claim, as a structural fact rather than a sentence.

        cognitive concurrency ≠ workbook execution concurrency

    The whole reason that separation buys anything is that the cognitive layer
    contains nothing which writes a workbook or drives LibreOffice — so retrieval and
    planning can scale while physical recalculation stays pinned at one. Measured
    here: **zero** of the cognition modules are assigned to `workbook_workers` or
    `libreoffice_pool`, and the two services are empty on purpose.

    If a module ever lands there, the sentence stops being true and the scale-out
    picture stops working, so the failure is worth more than the tidiness of having
    every service populated.
    """
    workbook_side = {name for name, service in D.MODULE_SERVICE.items()
                     if service in ("workbook_workers", "libreoffice_pool")}
    assert workbook_side == set(), (
        f"{sorted(workbook_side)} put cognition on the workbook execution side. "
        "`DOC 01 §32` separates them precisely so cognitive concurrency is not "
        "bounded by `PLATFORM_RECALC_MAX_CONCURRENCY`.")


# ── the registry cannot lie ──────────────────────────────────────────────────


def test_every_component_names_evidence_that_exists():
    """A disposition is a claim about the repository, so it resolves or it is red.

    Same rule as `operators.implemented_by`: prose describing last month's code is
    worse than no description, because the next phase builds against it.
    """
    for component in D.COMPONENTS:
        assert (REPO / component.evidence).exists(), (
            f"{component.name} cites {component.evidence}, which does not exist")


def test_every_component_names_a_phase_that_shipped():
    """Read from `docs/HANDOFF.md`, never typed twice — see `tests/phases.py`."""
    closed = set(closed_phases())
    for component in D.COMPONENTS:
        assert component.phase in closed, (
            f"{component.name} names phase {component.phase!r}, which has no section "
            f"in docs/HANDOFF.md. Closed phases are {sorted(closed)}.")


@pytest.mark.parametrize("component", D.COMPONENTS, ids=lambda c: c.name)
def test_anything_not_resident_says_why(component):
    """*Not yet* and *must not* are different facts, and only one is a decision.

    The registry is worth having because F7 chose a job over a daemon and F12 chose
    not to install Phoenix — decisions with reasons. A component whose reason reads
    like an omission is a component nobody decided about.
    """
    assert len(component.reason) > 60, (
        f"{component.name}'s reason is too short to be one")
    if component.disposition != "resident":
        assert component.footprint_mib in (0, None) or component.name == "LibreOffice"


def test_the_two_service_lists_in_the_corpus_are_reconciled():
    """`DOC 15 §17` draws eight boxes and `DOC 14` W15 lists six.

    They are the same picture: W15 folds the work queue into the orchestrator and the
    LibreOffice pool into the workbook workers, and names an observability service
    that `§17` draws but omits from its prose. `DOC 00 §2` puts `DOC 15` above
    `DOC 14`, so the eight are canonical — recorded rather than left as a twenty-first
    inter-document conflict for somebody to rediscover.
    """
    assert len(D.SERVICES) == 8
    assert set(D.SERVICES) == {
        "api_orchestrator", "work_queue", "workbook_workers", "libreoffice_pool",
        "research_workers", "memory_workers", "knowledge_services", "observability"}
    folded = {"work_queue", "libreoffice_pool"}
    assert folded < set(D.SERVICES), (
        "the two services `DOC 14` W15 folds away must still exist here, or the "
        "reconciliation this asserts has nothing to reconcile")


# ── `DOC 01 §34`: the persistence stages, and where this repository is ───────


def test_the_intermediate_persistence_stage_already_exists():
    """`DOC 01 §34`'s middle stage, measured at the connection-owner boundary.

    Thirteen cognition stores own a module-level `_conn` and expose `close()`. Schema
    creation remains lazy through `_connect()`; requiring a public `init_db()` would
    manufacture unused entry points on stores that open only when a real operation
    needs them. `ai-svc/conftest.py` resets and closes these connection owners between
    tests, so every store must be included there even when it has no eager initializer.
    """
    import ast

    stores, unclosed = [], []
    for path in sorted(COGNITION.glob("*.py")):
        if path.stem == "__init__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        has_conn = any(isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "")
                       == "_conn" for n in tree.body)
        if has_conn:
            stores.append(path.stem)
            if "close" not in names:
                unclosed.append(path.stem)

    assert unclosed == [], (
        f"{unclosed} hold a connection without `close`. A store outside "
        "`ai-svc/conftest.py`'s isolation tuple keeps a deleted tmp_path open.")
    assert len(stores) == 13, (
        f"there are now {len(stores)} cognition stores ({sorted(stores)}). If a store "
        "was added, add it to `conftest.py`'s tuple in the same change — that is not "
        "bookkeeping, it is the whole isolation.")


def test_the_parked_postgres_schema_does_not_claim_there_is_no_migration():
    """The scale stage, described accurately. It said *no migrations*; there is one.

    `ai-svc/migrations/versions/001_initial_schema.py` is dated 2026-08-07 and its
    docstring says it activates `data/schema.sql`. The note in that file was written
    before it and went stale the moment it landed — same species as every other
    finding on this branch, and guarded the same way.
    """
    versions = sorted((REPO / "ai-svc" / "migrations" / "versions").glob("[0-9]*.py"))
    schema = (REPO / "data" / "schema.sql").read_text(encoding="utf-8")
    if versions:
        assert "(no migrations" not in schema and "no migrations," not in schema, (
            f"data/schema.sql says there are no migrations while {len(versions)} "
            f"exist: {[p.name for p in versions]}")
        assert "001_initial_schema.py" in schema, (
            "the note should name the migration it was wrong about")

    requirements = (REPO / "ai-svc" / "requirements.txt").read_text(encoding="utf-8")
    ships_alembic = any(line.strip().startswith("alembic")
                        for line in requirements.splitlines())
    assert not ships_alembic, (
        "alembic now ships in the image, so `PLATFORM_DATABASE_URL` no longer refuses for "
        "the reason data/schema.sql gives. Update that note — a half-migrating "
        "deployment is worse than one that says no.")
