# Passive House Copilot

An AI-native answers platform for Passive House energy modelling.

A user uploads their own **PHPP workbook** — the Excel model that is the industry standard for
Passive House certification — and asks questions in natural language. The platform answers with
numbers it computed from that workbook and with cited passages from a Passive House knowledge
corpus. Every figure in an answer traces back to a recorded tool call. Asking questions with no
workbook attached is a supported first-class mode.

**Stack:** Next.js 16 + React 19 (frontend) · FastAPI + Python 3.11 (backend) · SQLite · Qdrant
(local vector store) · LibreOffice headless (exact recalculation) · DeepSeek via an
OpenAI-compatible API.

---

## Quick start

```bash
# Backend — http://127.0.0.1:8011
cd ai-svc
python -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements.txt
cp .env.example .env          # set the LLM key to enable the agent
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --reload --reload-dir app

# Frontend — http://127.0.0.1:3001
cd web && npm install && npm run dev
```

Interactive API reference: <http://127.0.0.1:8011/docs>.
Full setup, test commands and conventions: [docs/development.md](docs/development.md).

---

## How it works

The platform keeps two sources of truth visibly apart.

| | Brain A — the file | Brain B — the standard |
|---|---|---|
| What it is | the uploaded workbook's formula graph plus exact LibreOffice recalculation | the Passive House knowledge corpus and the certified-component datasets |
| Answers | *this building* | *the standard* |
| Read more | [docs/phpp-graph.md](docs/phpp-graph.md) | [docs/rag.md](docs/rag.md) |

A question becomes a turn of an agent loop. The loop calls tools, every tool result is recorded in
an Evidence Ledger, and the client receives the turn as a stream of events it renders as text,
cards and citations. See [docs/architecture.md](docs/architecture.md) for the end-to-end path.

---

## Documentation

One document per component, each readable on its own.

| Document | Covers |
|---|---|
| [Architecture](docs/architecture.md) | The serving path, four-brain status, decision shadow, request lifecycle and repository map |
| [Frontend](docs/frontend.md) | Everything under `web/` — surfaces, components, the streaming client, tests |
| [Backend](docs/backend.md) | The FastAPI service — modules, configuration, identity, uploads, jobs, ops |
| [API](docs/api.md) | HTTP routes and the streaming event protocol |
| [AI agent](docs/ai-agent.md) | The agent loop, the tool catalogue, the Evidence Ledger, guardrails |
| [RAG](docs/rag.md) | The knowledge corpus, ingestion, retrieval and its evaluation |
| [PHPP graph](docs/phpp-graph.md) | The workbook as a formula graph: levers, recalculation, compliance, deliverables |
| [Physics engine](docs/physics-engine.md) | The ISO 52016-1 monthly-method engine and workbook import |
| [Data](docs/data.md) | Datasets, the database, files on disk, backups |
| [Deployment](docs/deployment.md) | Production topology, CI/CD, the operations runbook |
| [Development](docs/development.md) | Setup, the test gates, conventions, troubleshooting |

---

## Repository

| Path | What it is |
|---|---|
| `web/` | Next.js frontend |
| `ai-svc/` | FastAPI backend, the agent loop and the tools |
| `ai-svc/phpp-graph/` | The workbook formula-graph library |
| `data/` | Knowledge corpus, retrieval pipeline, the database |
| `body_e_extracted_data/` | Certified component, building and climate datasets |
| `infra/` | Containers, reverse proxy, deployment and gate compose files |

Branches: `main` is production and deploys automatically; `dev` is where work lands first.
