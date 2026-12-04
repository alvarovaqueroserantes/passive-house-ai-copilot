# The knowledge corpus (Brain B)

Brain B answers *what does the standard require* and *how does PHPP work*. It is a local corpus of
Passive House material — the Body E criteria, the PHPP 10 manual, Passipedia, licensed course content,
certified-building descriptions — indexed for hybrid retrieval and surfaced as **short attributed
snippets**, never as wholesale reproduction. The rule that gives it its reason to exist: **a limit
printed by a file tool is never a source for that limit.** `check_compliance` reads the criteria
cells of the user's own workbook and reports that a KPI passes; only the corpus can cite the standard
those criteria come from. Passages retrieved here land on the `corpus` lane of the Evidence Ledger,
apart from Brain A's `file_graph` / `exact_recalc` / `derived` lanes
([architecture.md](architecture.md)). The other half of Brain B, the structured Body E datasets, is not
in this index — see [§6](#6-structured-reference-data-is-not-in-this-index).

---

## 1. The corpus on disk

| Path under `data/knowledge/` | What it is | Tracked |
|---|---|---|
| `chunks.jsonl` | the corpus: one JSON record per chunk — 5,998 lines, 18.0 MiB measured on 2026-09-25 | yes |
| `vectors.npz` | portable dense and sparse vectors loaded into an in-memory Qdrant collection at boot | yes |
| `vectors/` | optional local on-disk Qdrant build/fallback store | no |
| `manifest.json` | what was actually ingested: encoder, sparse model, dimension, per-source counts | yes |
| `retrieval_env.json` | the encoder, reranker and library versions the published recall belongs to, and the measurement | yes |
| `SOURCES.md` | the licensing record: origin and handling rule per source | yes |
| `raw/`, `normalized/` | source scrapes (~1.5 GB) and the chunker's input | no — build-time only |

The runtime half is tracked deliberately: the image copies `vectors.npz` and `chunks.jsonl`, so a
release carries the index its recall was measured on (cost: [§2.4](#24-rebuilding)). A chunk record
is eight string fields — `chunk_id`, `doc_id`, `title`, `source`, `url`, `section`, `licence`,
`text` — written by `build_corpus.py` and copied verbatim into the Qdrant payload. `chunk_id` is
`{doc_id}#{ordinal}` and is the anchor the gold set is frozen against, so re-chunking renumbers it;
`source` and `licence` ride with every passage to the model, a passage whose attribution has been
dropped being indistinguishable from the standard. `manifest.json` is the authority on counts,
`SOURCES.md` on handling.

| Source (manifest label) | Chunks | | Source | Chunks |
|---|---|---|---|---|
| Body E certified buildings | 1,606 | | Platform repo docs | 220 |
| course_materials | 1,188 | | error_patterns | 43 |
| course_mosart | 914 | | phpp_templates | 42 |
| PHPP 10 manual (Body E, licensed) | 913 | | claude_client_generated | 20 |
| Passipedia | 676 | | | |
| video_course_transcripts | 118 | | Passive House certification project, redacted extract (NL) | 258 |
| | | | **Total** | **5,998** |

The PHPP manual, the MosArt course material and the PHPP templates are **licensed, not owned**: short
attributed snippets with a link back, never redistributed. See
[`SOURCES.md`](../data/knowledge/SOURCES.md).

`Platform focus docs` (9 chunks) was removed on 2026-09-07 and `Platform repo docs` re-chunked from 33 to 220,
because both sources had gone stale in the shipped index while the ingestion code that defines them
had moved on. Section 2.5 is what that cost and how the gap is now held shut.

---

## 2. Ingestion

### 2.1 The orchestrator

Build-time code is in `data/rag/`; `common.py` holds the shared pieces (paths, a robots-aware polite
`Fetcher`, HTML→text extraction, the chunker, normalized-doc I/O). `ingest_all.py` runs the registry
below in order, then builds and embeds. An ACQUIRE module may fail — an offline build is legitimate
and the previous material for that source stands. A **LOCAL** module may not: its input is in this
repository, so a failure is a broken path, and the script **refuses to rebuild** rather than shipping
a corpus quietly smaller than the one `retrieval_env.json` publishes a recall for. It exits non-zero
on any error.

| Module | Phase | Ingests |
|---|---|---|
| `acquire_passipedia` | acquire | Passipedia articles, chiefly from hand-saved `.webarchive` files in `raw/` |
| `acquire_body_e_pages` | acquire | free-text project descriptions from the extracted Body E building database |
| `acquire_phpp_manual` | acquire | PHPP 10 English manual pages harvested under the platform's Body E account |
| `acquire_repo_docs` | local | this repository's own Markdown documents |
| `ingest_course_materials` | local | MosArt course PDFs and workbooks |
| `ingest_transcripts` | local | video-course transcripts |
| `ingest_error_patterns` | local | in-house structured PHPP error-pattern rules |
| `ingest_course_mosart` | local | MosArt certifier training, airtightness guide, checklists |
| `ingest_louise_errors` | local | cell-by-cell pre/post-correction workbook diffs as error patterns |
| `ingest_claude_client` | local | in-house specs, test results, automation notes |
| `ingest_margerita_project` | local | a real certification engagement — its chunks are refused downstream (2.2) |
| `ingest_phpp_templates` | local | PHPP V10.6 EN template structure: sheet names, named ranges, formula patterns |
| `ingest_criteria_tables` | local | row-level re-extraction of the Body E criteria tables, column headers attached |

`acquire_repo_docs.py` carries the include list for the repository's own documents — `README.md` plus
the `docs/` set — under two rules stated in the file: **no aspirational prose** (a system described
in the present tense but never built puts a fabricated claim one retrieval from an answer) and **no
third-party PII**. Every listed path must resolve; a missing one raises.

### 2.2 Chunking and corpus build

`build_corpus.py` reads every `normalized/*.jsonl` and writes `chunks.jsonl`, applying:

- **Heading-aware chunking** (`common.chunk_text`): 280-word target, 40-word overlap, split on
  headings and paragraphs, anything under 20 words dropped. The target is a floor, not a cap: whole
  sections stay together. Smaller chunks were measured and rejected; see `ai-svc/app/settings.py`.
- **Exact-duplicate removal**: docs whose full normalized text is byte-identical collapse to the
  lexicographically smallest `doc_id`; near-duplicates are left alone. A `_SUPERSEDED` table drops
  an OCR copy of a file that also exists as clean text.
- **The project-scope guard** (`_is_project_scoped`), per chunk: two or more of {a non-reference
  email address, a street address, a role-labelled personal name} and the chunk is refused and named
  on stderr — which is why `ingest_margerita_project` runs and contributes no manifest row. The
  certified-buildings extract (`licence == "public"`), whose project identity *is* the product, is
  exempt; its records carry an English fact header (`acquire_body_e_pages.py::_fact_header`).

### 2.3 Embedding and indexing

`embed_index.py` rebuilds the Qdrant collection from `chunks.jsonl`, giving each chunk two vectors in
one collection: **dense**, from the encoder named by `settings.RAG_MODEL` — read from the
application's own settings rather than declared twice, because an index built with one encoder and
queried with another returns plausible neighbours in the wrong space and nothing errors — with the
dimension asked of fastembed rather than hard-coded; and **bm25**, a sparse keyword vector with
server-side IDF for the exact terms dense embeddings blur. The document-side prefix follows the
encoder family (E5's `"passage: "`, nothing for BGE), and the collection name carries the encoder, so
switching models builds a **new** collection beside the working one. The run rewrites
`manifest.json`.

### 2.4 Rebuilding

```bash
PYTHONPATH=ai-svc ai-svc/.venv/bin/python data/rag/ingest_all.py    # acquire → chunk → embed
PYTHONPATH=ai-svc ai-svc/.venv/bin/python -m data.rag.build_corpus  # stages, individually
PYTHONPATH=ai-svc ai-svc/.venv/bin/python -m data.rag.embed_index
```

**Rebuild deliberately.** The index is tracked, so every re-index writes a new blob into git history,
and history is never rewritten here. A rebuild also invalidates the gold set's `chunk_id` anchors if
chunking changed, and leaves `retrieval_env.json` describing an index that no longer exists until it
is re-measured. Since 2026-09-07 the tracked artefact is `vectors.npz` rather than the 55 MB Qdrant
directory, so the blob is smaller — the cost is real, not gone.

### 2.6 `vectors.npz` — the artefact that ships

`embed_index.py` writes the same vectors twice: into the on-disk Qdrant store, and into
`data/knowledge/vectors.npz`. **The archive is what the image carries and what the runtime loads.**

The store is a directory under an exclusive flock, and the lock is why this service could only ever
run one worker. Everything in `app/rag.py` named `_private_copy`, `_reap_stale_copies`,
`_COPY_FAILED_FOR` or `rag_store_locked` exists to work around it: each worker copying 55 MB of
read-only index to its own temp directory, with a reaper for the copies whose owner died. The
archive has no lock, so at boot `rag._open_from_npz` builds a `:memory:` collection and a second
worker is simply a second worker.

| In the archive | Not in it |
|---|---|
| dense matrix (N × dim, float32) | the passage text and every other payload field |
| BM25 sparse vectors, CSR-style (`indices`, `values`, `offsets`) | — |
| `meta`: format, model, sparse model, dim, collection, chunk count, **sha256 of `chunks.jsonl`** | — |

Point `i` is line `i` of `chunks.jsonl`, which ships beside it — so the two files must travel
together, and **a corpus one line out of step would pair every vector with the wrong passage while
still working**: plausible neighbours, plausible scores, citations pointing somewhere else. That is
the failure the digest exists for. The loader refuses a mismatch, a wrong encoder, or a count
disagreement, reports the reason on `/health` as `portable_index_rejected`, and falls back to the
on-disk directory when a developer's tree has one.

`store_mode` on `rag.check_health()` says which path is live (`"memory"` or `"disk"`); the
private-copy half of that record only means anything in `"disk"` mode.

**Measured, both paths, same machine and same query** (2026-09-07, 5,740 chunks, isolated
processes, RSS from `K32GetProcessMemoryInfo`):

| | on-disk Qdrant directory | portable `vectors.npz` |
|---|---|---|
| tracked artefact | 56.5 MB | **10.2 MB** |
| open / build at boot | 0.41 s | **1.41 s** (0.04 load + 0.12 corpus parse + 1.25 upsert) |
| RSS for the index | 223.8 MB | **190.0 MB** |
| peak RSS incl. encoders | 436.5 MB | **406.7 MB** |
| all 109 gold questions | identical | identical |

The last row is a control, not an assumption: the gold set was run twice on this corpus, the second
time with `vectors.npz` renamed aside so the loader fell back to the directory. Combined 86/109 and
MRR 0.648 both times, with all twelve categories agreeing to three decimals of MRR — identical
recall and identical MRR per category means the same questions came back at the same ranks.

So it costs **one extra second at boot** and gives back 34 MB of resident memory, an artefact 5.5×
smaller in a history that is never rewritten, and — the reason the unit exists — no exclusive lock.
A second worker is a second worker instead of a `rag_store_locked` degradation and a 55 MB private
copy in the temp directory.

### 2.5 Repairing one source (`rebuild_source.py`)

`ingest_all.py` and `build_corpus.py` rebuild the corpus from `normalized/`, which comes from
`raw/`. Both are gitignored, and `raw/` is roughly 1.5 GB of licensed Body E material, purchased
course PDFs and scraped pages that deliberately are not in the repository. **In a checkout without
them, a full rebuild replaces every chunk with nothing** — silently, exit code 0, and the loss is
unrecoverable from the repository alone. That is the reason a "just re-run the pipeline" answer is
wrong here, and the reason `rebuild_source.py` exists.

It addresses one `source` label at a time and copies every other source's bytes through untouched:

```bash
# from the repository root
cd ai-svc && .venv/Scripts/python.exe ../data/rag/rebuild_source.py --rebuild-repo-docs --dry-run
cd ai-svc && .venv/Scripts/python.exe ../data/rag/rebuild_source.py --drop "Platform focus docs"
```

`--rebuild-repo-docs` re-acquires the documents `acquire_repo_docs.INCLUDE` names — they are in the
checkout, so they need no `raw/` — and re-chunks them through the same `build_corpus.chunk_docs()` a
full rebuild uses, so a repaired source cannot drift from a rebuilt one. `--drop` removes a source
whose material is gone and whose acquirer no longer exists. Both back the corpus up first, once per
process, and both leave the index stale until `embed_index` runs again.

**What it was written for.** `acquire_repo_docs.py` recorded on 2026-08-27 that two aspirational
strategy essays had been removed from `INCLUDE`, one of them because it stated an invented
heating-demand figure as a copilot recommendation. The list was edited; the shipped index never was.
Measured on 2026-09-07: 31 of 33 `Platform repo docs` chunks cited files that no longer existed, and the
invented number was still retrievable — in a platform whose first guardrail is that numbers come
from tools and never from prose. Deleting a source document does not delete its passages.

Two guards in `ai-svc/tests/test_wiring_invariants.py` now hold the corpus and `INCLUDE` to each
other in **both** directions: every `Platform repo docs` chunk must cite a file that exists, and the set
of indexed documents must equal the set the list names. Editing `INCLUDE` alone now goes red.

---

## 3. Retrieval at runtime

`ai-svc/app/rag.py` is the whole runtime surface: CPU-only, no server, degrading at every step rather
than failing the turn. It embeds the query with the configured encoder after `RAG_QUERY_INSTRUCTION`
(empty for BGE); fuses a dense prefetch and a BM25 prefetch of `RAG_CANDIDATES` each by Reciprocal
Rank Fusion in Qdrant's Query API; reranks that pool with a `TextCrossEncoder`; then thresholds, cuts
to `k` and spends the passage budget. With no sparse vectors in the store, `RAG_HYBRID` off or the
sparse model unloadable, retrieval is dense-only and `/status` reports `sparse_index_unavailable`.
The reranker — `BAAI/bge-reranker-base`, MIT, 1.04 GB of fp32 weights — is built lazily, cached per
process, and scores the **full** passage text (display truncation happens after); if it is
unavailable, the fused order stands.

**Snippet budget.** A flat per-passage cap spends as much on the sixth passage as on the first, so
`RAG_SNIPPET_BUDGET_CHARS` (4,300) is allocated by rank with a geometric decay of 0.72, clamped per
passage by `RAG_SNIPPET_CHARS` (2,400), what a short passage does not use handed back to passages
still truncated, and a rank falling below `RAG_SNIPPET_MIN_CHARS` (320) dropped rather than shown
unjudgeable. Truncation breaks on a nearby sentence end and reports `full_chars`.

**The grounding gate.** `rag.classify()` is `search()` plus a deterministic threshold, and it is what
stops six real Body E passages being cited at a question they do not answer. It returns `grounded` (a
passage clears the floor), `weak` (passages came back and none does — real Body E text, nearest
neighbours, not answers), `none` (the corpus matched nothing) or `unavailable` (it could not be
searched — a degradation, never evidence of absence). The floor is `RAG_GROUNDED_SCORE` on the
cross-encoder logit scale when the reranker ran and `RAG_GROUNDED_SCORE_COSINE` on the fused 0–1
scale when it did not; `search_knowledge` turns the level into a sentence written for the model and
emits it **above** the passages.

**Store availability.** Qdrant's local mode is single-writer. `store_state()` distinguishes
`available`, `missing`, `locked` and `error: <ExcType>`, because "two processes on one store" and
"the image shipped without its corpus" have nothing in common as fixes; `main._degradations` surfaces
`rag_store_unavailable` (one of the `BLOCKING_DEGRADATIONS` that make `/ready` answer 503),
`sparse_index_unavailable`, `reranker_unavailable` and `encoder_index_mismatch`.
`PLATFORM_RAG_VECTORS_PRIVATE_COPY=1` lets a second process work: the read-only store is copied once into
a per-process temp directory (Qdrant's `.lock` excluded) and dropped at exit, an abandoned copy being
swept by liveness of the owning PID and otherwise by `PLATFORM_RAG_VECTORS_COPY_MAX_AGE_S`, a failed copy
latched rather than retried. `reranker_state()` reports `True`/`False`/`None` **without
constructing** the model, so `/ready` — probed every 30 s — does not make the process's largest
allocation a side effect of a health check; `None` means "never asked", which reads as lazy.

**Who calls it.** `search_knowledge` calls `rag.available()` then `rag.classify(query, k, source)` —
the only tool that can source the standard; `k` is clamped to 1–12 and `source` filters to one
manifest label. `anchor_quantity` calls `rag.search(quantity, k)` as its corpus lane, joining the
passages against the workbook's own names (`passage_anchors`) and its value (`consistency`). Nothing
else retrieves from this corpus; `main.py` calls `rag.check_health()` for `/status`, `/health` and
`/ready`, and `rag.rewrite_query()` is an optional rewrite on the cheap LLM tier.

**A second retriever, deliberately apart.** External web knowledge is not part of this corpus and does
not pass through `rag.py`. `ai-svc/app/web_knowledge.py` runs its own hybrid search — a lexical
term-count over an owner/project/global-scoped SQLite store, merged with a dense pass over a separate
Qdrant collection (`platform_external_web_knowledge`, built by `ai-svc/app/web_knowledge_vector.py`) —
behind the `search_agent_knowledge` tool. It is kept apart from Brain B on purpose: a different scope,
a lower trust level (its passages land on the `web` lane, never `corpus`), and a
candidate-until-approved lifecycle. A figure it returns is external and untrusted, never a source for a
Passive House limit.

Only explicitly confirmed observations enter this reusable store through the agent
workflow. Fetching/crawling records temporary observations; preparing a save is not
authorization. SQLite is authoritative for both visibility and returned content:
semantic matches contribute chunk IDs and scores, never cached vector payload text,
URLs, scope or status. Rejected/deleted rows are excluded and visibility is rechecked
after the vector query, so a concurrent revocation wins. Vector cleanup/indexing is
best-effort and cannot restore revoked knowledge. Owner/project candidates remain
private; global candidates require separate operator approval for global visibility.

**It is readable with the web switch off**, and that is the point of it. Reading the store is a local
SQLite query with no provider and no egress, so `search_agent_knowledge` is offered on every turn while
the four policy-gated web-workflow tools stay behind the web switch. A prompt section aimed at the
case it exists for — a named supplier, a manufacturer's product, a datasheet — tells the model the store
is there; without it the tool was reachable and unmentioned, and research the reader had already paid for
was thrown away every time a later conversation started with the switch off.

### Settings

All in `ai-svc/app/settings.py`. An empty value in an env file is a real, different setting from an
absent key.

| Variable | Default | What it does |
|---|---|---|
| `PLATFORM_RAG_VECTORS_PATH` | `data/knowledge/vectors` | which store this process opens |
| `PLATFORM_RAG_VECTORS_PRIVATE_COPY` | `false` | copy the store per process so N workers can read |
| `PLATFORM_RAG_VECTORS_COPY_MAX_AGE_S` | `21600` | age fallback when reaping an abandoned copy |
| `PLATFORM_RAG_MODEL` | `BAAI/bge-small-en-v1.5` | dense encoder (384-d); also names the collection |
| `PLATFORM_RAG_HYBRID` | `true` | fuse BM25 with dense |
| `PLATFORM_RAG_SPARSE_MODEL` | `Qdrant/bm25` | sparse model |
| `PLATFORM_RAG_CANDIDATES` | `30` | first-stage pool per prefetch, reranked down to `k` |
| `PLATFORM_RAG_RERANK` | `true` | run the cross-encoder |
| `PLATFORM_RAG_RERANK_MODEL` | `BAAI/bge-reranker-base` | the judge |
| `PLATFORM_RAG_RERANK_ARENA` | `false` | ONNX Runtime CPU memory arena |
| `PLATFORM_RAG_MIN_SCORE` | `0.0` | drop passages below this fused/rerank score |
| `PLATFORM_RAG_GROUNDED_SCORE` | `0.0` | `grounded` floor on the cross-encoder logit scale |
| `PLATFORM_RAG_GROUNDED_SCORE_COSINE` | `0.5` | `grounded` floor when only the fused score exists |
| `PLATFORM_RAG_SNIPPET_CHARS` | `2400` | per-passage ceiling |
| `PLATFORM_RAG_SNIPPET_BUDGET_CHARS` | `4300` | total passage text one search may return |
| `PLATFORM_RAG_SNIPPET_MIN_CHARS` | `320` | below this a rank is dropped instead of shown |
| `PLATFORM_RAG_QUERY_INSTRUCTION` | derived from the encoder | query-side prefix |

`RAG_RERANK_ARENA` is off on memory grounds: `settings.py` records, on the production `linux/amd64`
image over three successive 30-passage rerank calls, a converged RSS of 3,298 MB with the arena on
against 1,471 MB with it off (−55 %), scores byte-identical, latency 5.2 s → 6.9 s.

---

## 4. Evaluation

The harness flushes a progress line before each retrieval and its duration after
completion, including when stdout is redirected on Windows. Per-question records
include `seconds`; each `run()` starts with a fresh record list. These diagnostics
do not alter ranking, MaxP, the gold set or the acceptance thresholds, and do not
claim to reduce retrieval latency.

**The gold set.** `data/rag/gold/gold_queries.py` holds 110 `GoldQuery` records: a query, a category,
a frozenset of `gold_chunk_ids`, an optional `known_miss` flag, a verification note. Every id was
frozen by reading the chunk and confirming it states the fact, and there is no keyword fallback, so a
hit means the retriever returned a chunk somebody read. **109 are scored**; one is a recorded
corpus-coverage gap, excluded from the arithmetic and reported separately. Thirteen categories, from
`CERTIFICATION_CRITERIA` and `METHODOLOGY` through `MULTILINGUAL_DE`/`_FR`/`_ES`/`_NL`/`_OTHER` to
`HARD_NEGATIVE` — lexically close to a gold chunk but answered by a different, specific one.

**The harness**, `data/rag/eval.py` (`PLATFORM_RAG_RERANK=0` for first-stage only, `PLATFORM_RAG_HYBRID=0` for
dense only), prints per-category recall@6 with a 95 % Wilson interval, MRR and a **uniformly-random
baseline over the same corpus and gold ids**, then its own verdict, `gate (recall@6>=0.8,
MRR>=0.6): PASS|FAIL`. A score that does not clear chance is not evidence retrieval works.
Whether the reranker ran is read *after* the run from `reranker_state()`, not from the header, which
is printed before the model is constructed. Run it with the backend stopped, since Qdrant is
single-writer — though when the live store is locked it evaluates a read-only copy and says so.

`data/knowledge/retrieval_env.json` records what it currently measures on the committed index
(5,998 chunks, 109 scored questions) and the environment those numbers belong to: encoder
`BAAI/bge-small-en-v1.5`, sparse `Qdrant/bm25`, reranker `BAAI/bge-reranker-base`, `fastembed 0.8.0`,
`qdrant-client 1.19.0`, Python 3.11.15 — a retrieval score without that manifest describes nobody's
machine.

| Configuration | recall@6 | MRR |
|---|---|---|
| reranker on, **MaxP windows on** (current) | **0.81 (88/109)** | 0.645 |
| reranker on, MaxP off | 0.78 (85/109) | 0.636 |
| reranker off | 0.69 (75/109) | 0.523 |

**The 0.80 gate passes, and what it cost.** Before MaxP, the 85/109 run missed 24 questions;
`data/rag/diagnose_misses.py` attributed that prior miss set by stage — the thing an aggregate
cannot tell you. This table describes that diagnosis, not the current 88/109 result:

| misses | stage | meaning |
|---|---|---|
| 11 | **reranker drop** | the gold chunk *was* in the 30-candidate pool, sometimes at position 1 or 2, and `bge-reranker-base` never read the relevant part of it: it sees ~1,800 characters and those chunks are 3,000–5,667 |
| 8 | pool cutoff | present in the dense or BM25 top-150 at ranks 29–97, outside the 30-candidate RRF window |
| 5 | pool pollution | neither half returns it in 150 — the structural one, below |

So the largest single cause was **truncation, not ranking**, which is why `PLATFORM_RAG_RERANK_MAXP` — built,
measured once, and left off — is now on: it splits a long chunk into overlapping 1,600-character windows
(stride 1,200), scores each, and keeps the best. Measured 2026-09-17: **fixed 4, broke 1, net +3**,
including *"What is the Passive House heating demand limit?"*, which was a miss and comes back at rank 5.
Raising `PLATFORM_RAG_CANDIDATES` 30 → 50 was measured in the same session and **rejected**: fixed 1, broke 2,
net −1.

The cost is latency, and it is real: a `search_knowledge` call goes from **2.3 s to 3.9 s** median on a
laptop CPU (×11.01841), because every long chunk becomes several reranker pairs. `search_knowledge` is priced
`cheap` and a recalculation is ~45 s, so this is small against a turn — but it is not free, and it is the
number to watch if the corpus grows longer chunks.

The one regression is on record rather than rounded away: *"We've missed the Passive House criteria on a
new build…"* went from rank 3 to a miss, becoming a pool-pollution case. Net +3 was judged worth it; the
frozen per-question vector is what makes that a judgement rather than an accident.

**The pytest guard.** `ai-svc/tests/test_retrieval_gate.py` makes the score enforceable — marked
`slow`, skipped when neither `vectors.npz` nor a local `vectors/` directory is present, one shared evaluation for all assertions. It
asserts a **floor**, not the target: `88/109` with the reranker and `75/109` first-stage, MRR
`0.60`/`0.50`, selected by the configuration the harness reports having actually run and written as
fractions, because a floor pinned to a rounded figure fails on the run it was written from. It also
asserts that the denominator is still 109, so recall cannot be improved by deleting the questions it
fails; that the reranker's state is a definite `True`/`False`; that retrieval clears the random
baseline by more than 0.5; that `CERTIFICATION_CRITERIA` ≥ 0.60 and
`MULTILINGUAL_DE` ≥ 0.45, so a collapse in the two weakest categories cannot hide behind an unchanged
total.

It **used** to carry a failing-when-fixed marker asserting recall was still below the 0.80 target, so
the floor could not quietly become the target. That marker has now done its job and been spent: MaxP
cleared 0.80, the test went red exactly as designed, and its own message — *"That is good news: raise
the floor to {recall} and delete this test"* — is what removed it. The mechanism worth keeping is not
that particular test but the shape of it: an invariant that fails when someone succeeds, so nobody has
to remember to raise the bar. `data/rag/eval_text_overlap.py` is the chunking-invariant
variant, fingerprinting each gold chunk's text instead of its id: use it, and only it, when
evaluating a chunking change.

---

## 5. Known limitations

- **The misses are a pool problem, not a ranking problem.** For the Spanish n50 question the
  first-stage pool comes back 150 of 150 Body E building records with the criterion chunk absent at any
  depth; the German heating-limit query is 116 of 150. No reranking reaches a chunk the retriever
  never returns. The cause is structural: 1,606 of 5,998 current chunks (27 %) are certified-building records,
  every one of which *has* an airtightness figure and a heating demand, so a question about what the
  standard *requires* embeds close to all of them — the two-brain confusion inside the corpus.
- **The encoder is English and the questions are not always.** `check_health()` reports this as
  `query_languages_supported: ["en"]` with a note that non-English retrieval degrades without failing
  loudly. Non-English retrieval is carried by BM25 and the cross-encoder, not the dense encoder.
- **A per-source cap on the pool is not the fix**, and is deliberately not applied: it rescues one of
  five misses, and only at a cap aggressive enough (two building records) to distort every query
  legitimately about built projects. **The real repair is a multilingual encoder and a re-index**,
  deferred for the history cost in [§2.4](#24-rebuilding). Not every multilingual encoder qualifies:
  `retrieval_env.json` records one that scores identical recall with worse ranking for 33× the size.
- **The int8 reranker is not used, and the reason is memory under load.** `retrieval_env.json` records
  that
  `onnx-community/bge-reranker-base-ONNX` matches quality (87/109 against 86/109, MRR 0.648 against
  0.652, `ENERPHIT_CLIMATE` unchanged) and is 728 MB smaller *before the first query* — but at the
  production 30-passage pool shape, after three real queries, measures **+545 MB more** than fp32,
  because the ONNX Runtime CPU arena is not quantised and never shrinks. A saving that reverses under
  load is not a saving. The best-scoring judge is meanwhile not licensable here:
  `jinaai/jina-reranker-v2-base-multilingual` clears 0.80/0.60 and is CC-BY-NC-4.0 — one
  `PLATFORM_RAG_RERANK_MODEL` away for anyone holding a commercial licence.

---

## 6. Structured reference data is not in this index

The other half of Brain B — 1,441 certified components, 6,388 certified buildings, 1,009 climate
datasets — lives in `body_e_extracted_data/`, is loaded once at startup by `ai-svc/app/data.py`, and is
queried as rows, not vectors. `lookup_reference_data` reads it, as does the harness tool
`get_thermal_bridge_data`; those rows land on the `reference_data` lane. Only the buildings'
free-text descriptions are vectorised. See [data.md](data.md).

`query_passivhaus_metric` reads **none** of it, and this paragraph used to say it did. It is
arithmetic (H_tr = U·A) over the A and U passed in the call, which on a knowledge-only turn is
whatever the model typed. It therefore mints no evidence at all — not a `reference_data` row and
no longer the `computed` ref it used to publish — and states `inputs_source: "caller_supplied"`
in its payload instead.

---

## 7. Adding a source

1. **Record it first.** Add the row to `data/knowledge/SOURCES.md` with its origin and licence. A
   source in the index and not in that table has no recorded permission.
2. **Write an acquire/ingest module** in `data/rag/` emitting normalized docs through
   `common.write_normalized(name, docs)`, and register it in `ingest_all._MODULES` with the right
   network flag.
3. **Build and embed**: `python -m data.rag.build_corpus`, reading its stderr (it names every chunk
   the guard refused and every duplicate dropped), then `python -m data.rag.embed_index`.
4. **Evaluate**: `python data/rag/eval.py` with the backend stopped, then
   `ai-svc/tests/test_retrieval_gate.py` (`slow`, so it needs `-m ""`).
5. **Commit the index** — `chunks.jsonl` and `vectors.npz` are tracked — and update `retrieval_env.json`
   with the new measurement and the environment it was made in. If the score moved, move the floors
   in `test_retrieval_gate.py` with it.
