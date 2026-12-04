# Passive House AI Copilot

> Ask questions about a Passive House (PHPP) energy model in plain language and get answers backed by computed numbers and cited sources.

![domain](https://img.shields.io/badge/domain-Energy%20%26%20Buildings-0A66C2)
![status](https://img.shields.io/badge/status-portfolio-555)
![license](https://img.shields.io/badge/license-MIT-blue)

**Domain:** Energy & Buildings · LLM agents · RAG  ·  **Topics:** `llm-agents` `rag` `energy-modeling` `passive-house` `fastapi` `nextjs`

---

## 1. Problem

PHPP workbooks are the industry-standard model for Passive House certification: thousands of interlinked Excel formulas that only specialists can audit. Designers lose hours tracing why a building misses a target, and generic chatbots hallucinate numbers.

## 2. Approach

Two separated sources of truth. **Brain A** parses the uploaded workbook into a formula graph and recalculates it exactly (headless LibreOffice). **Brain B** is a retrieval layer over the Passive House knowledge corpus and certified-component datasets. An agent loop answers through recorded tool calls, so every figure traces back to a computation or a citation.

## 3. Architecture

```mermaid
flowchart LR
  U[User + PHPP workbook] --> W[Next.js web app]
  W --> API[FastAPI agent service]
  API --> A[Brain A: formula graph + exact recalculation]
  API --> Bn[Brain B: RAG over standard + components]
  A --> E[ISO 52016-1 monthly / hourly engines]
  Bn --> Q[(Qdrant vectors)]
  API --> L[(SQLite: turns, tool calls, audit)]
  API --> LLM[LLM via OpenAI-compatible API]
```

## 4. Key capabilities

- Natural-language Q&A over a user's own PHPP workbook, or over the standard alone
- Formula-graph extraction and exact recalculation of the workbook
- ISO 52016-1 monthly and hourly (8760 h) energy engines with latent cooling
- Automated error scanner with 37 common PHPP error patterns and fix suggestions
- Design-stage certification pack generation
- Every numeric claim linked to a recorded tool call (no unsupported numbers)

## 5. Tech stack

Next.js · React · FastAPI · Python 3.11 · SQLite · Qdrant · LibreOffice headless · OpenAI-compatible LLM API

## 6. Quickstart

```bash
# Backend  -> http://127.0.0.1:8011
cd ai-svc
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # add your LLM API key
uvicorn app.main:app --port 8011 --reload

# Frontend -> http://127.0.0.1:3001
cd web && npm install && npm run dev
```

## 7. Project structure

| Path | Purpose |
|---|---|
| `ai-svc/` | FastAPI backend: agent loop, engines, RAG, error scanner |
| `web/` | Next.js frontend |
| `docs/` | Architecture, PHPP graph, RAG and development guides |
| `infra/` | Deployment templates |
| `scripts/` | Maintenance and evaluation scripts |

## 8. Design decisions

- Keep *the file* and *the standard* as separate brains so users always know which one answered.
- Exact recalculation instead of re-implementing Excel semantics.
- Tool-call provenance as a hard rule: an answer without a trace is a bug.

## 9. Status & data policy

Working MVP with extensive test suite. Knowledge corpus and component datasets are **not** included; see `docs/rag.md` to build your own index.

This repository is **data-agnostic**: it contains no client data, personal data, credentials or proprietary
datasets. Inputs are supplied by the user at runtime and are never committed.

## 10. Author & license

Built by **[Álvaro Vaquero Serantes](https://github.com/alvarovaqueroserantes)** — physicist turned AI solutions
engineer (AI FDE · AI Engineer · AI Solutions Architect).

License: MIT. See [LICENSE](LICENSE). Detailed legacy documentation: [`docs/overview.md`](docs/overview.md).
