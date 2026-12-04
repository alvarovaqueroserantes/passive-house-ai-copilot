# Passive House Copilot — documentation

One document per component. Each is self-contained: read the one for the layer you are working on
and you have what you need to change it.

When a document and the code disagree, **the code wins** — and the document is wrong and should be
fixed in the same change.

---

## Start here

| # | Document | Read it when you need to |
|---|---|---|
| 1 | [architecture.md](architecture.md) | Understand the serving path, four-brain status, Jev shadow and architecture diagram |
| 2 | [development.md](development.md) | Set up the repository, run the stack, run the test gates |
| 3 | [HANDOFF.md](HANDOFF.md) | Pick up the cognitive-evolution programme: where it stands, what is verified, what a deployed machine still has to run |

## Components

| Document | Owns |
|---|---|
| [frontend.md](frontend.md) | `web/` — the surfaces, the component catalogue, the streaming client, the tests |
| [backend.md](backend.md) | `ai-svc/` as a service — module map, configuration, identity, uploads, jobs, ops |
| [api.md](api.md) | The HTTP routes and the streaming event protocol between backend and client |
| [ai-agent.md](ai-agent.md) | The agent loop, the tool catalogue, the Evidence Ledger, prompts, guardrails |
| [cognitive-contracts.md](cognitive-contracts.md) | The cognitive layer's canonical contracts: one name per type, table, lane, operator and metric, with its implementation status |
| [material-publication.md](material-publication.md) | Typed claims, trusted identities, deterministic rendering and publication across live/replay/export |
| [rag.md](rag.md) | The knowledge corpus: sources, ingestion, retrieval, evaluation |
| [phpp-graph.md](phpp-graph.md) | The uploaded workbook as a formula graph: levers, exact recalculation, compliance, deliverables |
| [physics-engine.md](physics-engine.md) | The ISO 52016-1 monthly-method engine, climate data, workbook import and parity |
| [data.md](data.md) | The reference datasets, the database schema, files on disk, backups |
| [deployment.md](deployment.md) | Production topology, CI/CD, the operations runbook |
| [dev-target-setup.md](dev-target-setup.md) | Provisioning the staging stack — the console, host and variable steps this repository cannot take itself |

## Elsewhere in the repository

| Path | What it is |
|---|---|
| [../README.md](../README.md) | The project's front page |
| [../CLAUDE.md](../CLAUDE.md) | Operating doctrine for agents working in this repository: guardrails, gates, routing |
| [../data/knowledge/SOURCES.md](../data/knowledge/SOURCES.md) | The corpus licensing record — how each source may be surfaced |
| [../ai-svc/.env.example](../ai-svc/.env.example) | Every variable a deployment decides |
| `.claude/agents/` | The specialist agent charters |

---

## Conventions for these documents

- **English, present tense.** They describe the system that exists, not how it got here.
- **Reference code by path, never by line number.** A symbol survives an edit above it; a line
  number does not.
- **A number in a document is something somebody measured.** Say where it came from, or leave it
  out.
- `ai-svc/scripts/check_doc_references.py` runs in CI. Every path referenced from any tracked file
  must resolve, and every document naming the identity header must name the value the deployment
  is actually configured with. Its module docstring lists the citation formats it accepts.

---

> Business context, decisions, audits and roadmap for this product live in\
> alvarovaqueroserantes/docs-vault → the PHPP product page.\
> Do not add them here: this folder holds only what the doc-reference gate can verify.\
> Development records go there as dated records (docs/08-knowledge or docs/05-audits).
