# Cognitive layer — canonical contracts

One name per artefact for the cognitive architecture: packages, types, tables, evidence lanes,
operators, metrics, enums. This document exists because the design corpus it derives from specifies
several of them **more than once, under different names and shapes**, and code cannot be written
against four names for one row.

**What this document is.** A contract registry. Every entry here is a decision that is binding on
implementation, with its implementation status stated. It is not a plan and not a record of work.

**What it is not.** A claim that every built component serves answers. Read the `Status` column and
the serving-path diagram in [architecture.md](architecture.md). Some later sections preserve the
state at an earlier phase; [HANDOFF.md](HANDOFF.md) records the branch on which that phase sits.

**When this document and the code disagree, the code wins** — and this document is wrong and should
be fixed in the same change ([README.md](README.md)).

---

## 1. Where the contracts come from

The design corpus is a separate knowledge base of 19 documents, held outside this repository
(`PLATFORM_Cognitive_Evolution_KB_2026`). It is cited here as `DOC NN §S`. That corpus is a **proposal**;
it must not be ingested into the knowledge corpus as a description of deployed capability.

Its own authority order (`DOC 00 §2`) governs every resolution below:

1. Deployed code and this repository's living documentation — they describe what exists today.
2. `DOC 15` — the consolidated target architecture.
3. `DOC 18` — later addendum; binding within System-One routing, gating and microdecisions.
4. `DOC 02`–`12` — detailed design of one capability.
5. `DOC 01` — the original base architecture.
6. External papers and repositories — sources of patterns, not product contracts.

A paper never invalidates a product invariant on its own.

---

## 2. Permanent principles

These are not optional (`DOC 00 §3`). Every contract below inherits them.

| | Principle |
|---|---|
| **P1** | The model orchestrates; the tools calculate. The model is not the authority for KPIs or PHPP formulas. |
| **P2** | Brain A stays exact. `CompactGraph` and LibreOffice are not replaced by any graph, retrieval or agent-memory technology. |
| **P3** | The Evidence Ledger stays the boundary of citable claims. A new memory, graph, skill or agent may help *find* evidence; it does not make its own content citable. |
| **P4** | Authority separation across Brain A / B / C / D. |
| **P5** | Learning is not self-modification in production. Every improvement goes through versioned datasets, offline evaluation, regression gates and explicit promotion. |
| **P6** | Real-world causality is not deduced from the formula graph. |
| **P7** | **Durable state carries no authority.** Persist request data; reconstruct paths, provider clients and closures at execution time. A stale path must never become a filesystem authority. |

P7 is not in the design corpus. It was derived from `ai-svc/app/async_turns.py`, which already
implements it, and it belongs with the nine non-negotiable safety rules of `DOC 15 §18`.

---

## 3. Package layout

`DOC 01 §27` proposes `app/cognition/`; `DOC 03 §13` proposes `app/cognitive/`; `DOC 18 §5` adds
`app/decision_models/`.

**Canonical:** one package `ai-svc/app/cognition/` holding the union of both file lists, and
`ai-svc/app/decision_models/` as its sibling — `DOC 18` is a later addendum with its own scope, and
the decision fabric is deliberately separable from the planner.

| Path | Owns | Status |
|---|---|---|
| `app/cognition/router.py` | intent and complexity routing | no separate file; `planner.py` routes the cognitive shadow and `brain.py` classifies live turns |
| `app/cognition/planner.py` | evidence-gap planning | **built** (F3) |
| `app/cognition/logical_form.py` | the declarative plan body | **built** (F3) |
| `app/cognition/operators.py` | abstract operator → existing canonical tool | **built** (F1) |
| `app/cognition/solver.py` | subtask → typed operators | **built** (F3) |
| `app/cognition/ontology/phpp.ttl` | canonical PHPP concepts, multilingual terms, units and directed retrieval associations | **built** (semantic graph branch; Turtle is source of truth) |
| `app/cognition/ontology_runtime.py` | Turtle loader, compatibility export and SHACL validation | **built** (semantic graph branch) |
| `app/cognition/semantic_graph.py` | owner/project-scoped RDF snapshots and allowlisted read-only queries | **merged into dev** by PR #169; feature flag defaults off; workbook coverage, shadow comparison and rollout remain gated |
| `app/cognition/runner.py` | solve and dispatch a validated evidence plan through existing tools | **built** (semantic graph branch; rollout gated) |
| `app/cognition/task_graph.py` | the durable task DAG | **built** (F1) |
| `app/cognition/evidence_contracts.py` | `EvidenceRequirement` and completion checking | no separate file; `types.py` and `task_graph.py` own this contract |
| `app/cognition/evidence_gap.py` | what is still missing after a step | not built |
| `app/cognition/execution.py` | dispatch and state transitions | not built |
| `app/cognition/recovery.py` | error → authorised recovery | **built** (F3) |
| `app/cognition/policies.py` | cost, permission and authority policy | not built |
| `app/cognition/coordinator.py` | budgets, deadlines, background work | not built |
| `app/cognition/synthesis.py` | answer from admitted evidence | not built |
| `app/cognition/types.py` | `CognitiveTask`, `EvidenceRequirement`, the state machine | **built** (F1) |
| `app/cognition/turn_tasks.py` | records a durable turn as a task graph — F1's caller | **built** (F1) |
| `app/cognition/pure.py` | the seven pure operators, which run here rather than in a tool | **built** (F3) |
| `app/cognition/shadow.py` | the solver beside the loop, which is Wave 3's gate | **built** (F3) |
| `app/decision_models/` | the `DecisionModel` interface, rule/Jev adapters, shadow, calibration and promotion | **built** (J0–J6); four discard-only provider-shadow call sites exist (`turn.route`, `experience.deep_reflection`, `evidence.semantic_support`, `supervisor.intervention`); `tool.risk_class` has no provider-shadow call site, and no Jev decision controls an answer |

**Binding rule** (`DOC 03 §13`): `operators.py` does not duplicate execution logic. It maps abstract
operators onto the canonical tools that already exist in `app/toolkit.py`.

---

## 4. Evidence lanes

The lane set in `ai-svc/app/evidence.py` is authoritative. The semantic graph branch adds
`project_context` behind the default-off rollout flag; it is not yet a deployed capability.

```
file_graph  exact_recalc  derived  corpus  reference_data  supplied_doc  web  causal_analysis  project_context
```

| Lane | Status |
|---|---|
| `file_graph`, `exact_recalc`, `derived`, `corpus`, `reference_data`, `web` | built, minted in production |
| `supplied_doc` | built — model, rules and the unconfirmed-document refusal all exist; **nothing in production mints one** |
| `causal_analysis` | **built** (F14), with the field set of `DOC 07 §6`: `method`, `model_id`, `data_version`, `estimand`, `effect`, `confidence_interval`, `assumptions_ref`, `refutation_summary`. Also nothing in production mints one, and deliberately — `DOC 07 §11` refuses to offer a causal tool before a compatible dataset exists |
| `project_context` | merged into `dev` by PR #169; Brain C facts require owner, project, author, source episode, approval state and temporal provenance. The tool is gated off by default and does not change the deployed lane set until rollout is approved |

Minting a lane is an authority decision. The backend union, telemetry mapping, shared
types, lane map, badges, evidence views, export text, tests and rollout baseline must agree.
A lane added to the union alone is a `tsc` error before it is a rendering bug, on purpose.

**`causal_analysis` maps to brain `analytic`, not to a fifth brain** (`DOC 07 §16`), and
not to the `other` a user-supplied document gets: a trace that read `other` for both
could not tell an estimate from an upload, and `DOC 07 §7` requires the two never to be
worded with the same exactness. Its badge reads **"estimate"**.

**`computed` is not a lane.** `DOC 03 §2` uses the word for the output of pure arithmetic. In this
repository that is `kind="computed"` on the `derived` lane, which is how `evidence.computed_ref`
already works. The two words describe one thing.

**Brain D never creates a citable factual lane** (`DOC 04 §9`, `DOC 13 §9`, `DOC 15 §11`). Procedural
guidance is not evidence.

**A limit printed by a file tool is never the source of that limit.** Only the corpus can cite the
standard.

---

## 5. Task and contract types

### `CognitiveTask`

One type, one table. `DOC 03 §1` and `DOC 14` Wave 1 name the type; `DOC 01 §26` names the table;
`DOC 01 §10` gives the JSON shape; `DOC 15 §2.4` adds two fields the table lacks.

**Canonical:** type `CognitiveTask`, table `cognitive_tasks`, with the union of fields — including
the `budget` and assigned `agent` that `DOC 15 §2.4` requires.

**The completion gate (F1).** `SATISFIED_STATES` is `{grounded}` alone — one of the five
terminal states. A predecessor that ended `insufficient` ended honestly and did not end
*done*, and collapsing those is how 247 pending steps ended up inside plans marked
complete. Enforced twice on purpose: `task_graph.advance` refuses the transition, and
`task_graph.audit_grounded_without_dependencies` finds a violation that got in behind the
write path. A non-empty audit result is a defect, not a report.

States (`DOC 01 §10`, all nine):

```
planned  ready  running  grounded  blocked  insufficient  conflicted  failed  cancelled
```

### `EvidenceRequirement`

Three shapes are specified: a list of lane strings (`DOC 01 §10`), a class (`DOC 03 §4`), and a case
format with a `forbidden` list (`DOC 16 §6`).

**Canonical:** the class of `DOC 03 §4` is the type. The other two are its serialisations — the
persisted form and the benchmark-case form respectively.

```python
class EvidenceRequirement:
    name: str
    allowed_lanes: set[str]
    min_count: int
    exact_required: bool
    freshness: str | None
    scope: str | None
    operators: tuple[str, ...]      # added by F3; not in DOC 03 §4
```

**`operators` is an addition, and it is load-bearing.** A lane says which *authority* may answer;
it does not say which *question* an operator answers, and six workbook operators mint `file_graph`.
Asked for a computational path, a solver ranking on lane and cost alone picks `CHECK_COMPLIANCE` —
cheap, right lane, and an answer about criteria. Cost is the tie-breaker among operators that
actually discharge the obligation, which is what `DOC 03 §11` means and not quite what it says.

`Operator` likewise gained **`asynchronous`**. `SEARCH_DESIGN` mints `exact_recalc` and its cost
class is `cheap` *because it returns a job handle rather than a number*, so on price alone it wins
every optimisation obligation and the plan never sees a KPI. Both gaps were found by running the
solver over the five routes and reading what it chose.

`EvidenceContract` is the set of requirements attached to a task. It is also a node type in the meta
graph (`DOC 10 §0`) — the same name for the same thing, viewed as configuration.

**A corpus passage cannot satisfy `exact_recalc`** (`DOC 03 §4`). The lane set is the authority
policy, not a hint.

### `operator_id`

`DOC 14` Wave 2 requires spans to carry an `operator_id` that appears in no schema in the corpus.

**Canonical:** `operator_id` is the `steps[].id` of the logical form (`DOC 03 §3`), promoted to a
first-class column on the task-step row so a span can carry it.

---

## 6. Knowledge tables

### The fact row

`DOC 01 §26` specifies `knowledge_claims`; `DOC 02 §6` specifies `knowledge_facts` with overlapping
but differently-named columns. `DOC 02 §15` states it *refines* `DOC 01 §26`, which means one table,
not two.

**Canonical:** `knowledge_facts`, with the union of columns. Column mapping, recorded so the corpus
stays readable:

| `DOC 01 §26` | `DOC 02 §6` | Canonical |
|---|---|---|
| `valid_until` | `valid_to` | `valid_to` |
| `status` | `approval_state` | `approval_state` |
| `source_id` | `source_episode_id` | `source_episode_id` |
| `authority_class` | — | `authority_class` (kept; `DOC 02` drops it and `DOC 06 §5` needs it) |

### The provenance row

Four names exist for it: `knowledge_sources` (`DOC 01 §26`), `knowledge_episodes` (`DOC 02 §6`),
`SourceEpisode` (`DOC 06 §14`), `source_episode` (`DOC 12 §3`).

**Canonical:** the table is `knowledge_episodes`. `SourceEpisode` and `source_episode` are views and
field references onto it, not separate stores. An episode is **the evidence of origin, never a
synthesis** (`DOC 02 §2.1`).

### The edge tables

Two tables with different semantics, both required (`DOC 13 §3`: never infer one edge type from
another):

| Table | Semantics |
|---|---|
| `knowledge_edges` | concept → concept, weighted. Semantic graph. |
| `knowledge_fact_relations` | fact → fact. **This is where `supersedes` and `contradicts` live.** |

`DOC 02 §2.3` also places `supersedes`/`contradicts` on the edge itself. It does not: putting it in
one place is what makes supersession queryable without walking every edge.

### The rest

| Table | From | Status |
|---|---|---|
| `knowledge_concepts`, `knowledge_aliases` | `DOC 01 §26` | **built** (F4). A projection of the in-code registry, not its source: `bindings.sync_registry()` rewrites them at startup, so a row that drifts is corrected rather than believed. The registry itself is code because it must fail at import when it lies |
| `workbook_bindings` | `DOC 01 §26` — **holds no DAG dependencies** | **built** (F4). No `scope` column: the concept vocabulary is PHPP's and is global, and a binding's isolation *is* its `workbook_sha` — one file, one set of coordinates. The locally available 034 PHPP sample binds 1/15 concepts; this is workbook-specific, and the deployment workbook still needs its own count. `locate_concept` returns candidates, not approved bindings; until the solver composes lookup and review, it refuses reads for unbound concepts |
| `knowledge_episodes`, `knowledge_facts`, `knowledge_fact_relations` | `DOC 02 §6` | **built** (F5) in `app/cognition/temporal.py`. Bitemporal, tenant-scoped, and nothing is ever deleted |
| `knowledge_entities` | not in the corpus — F5 added it | **built** (F5). `DOC 02 §6` names the fact's ends `subject_concept_id` / `object_concept_id`, but its own examples are `Project --USES_PRODUCT--> Product` — entities, not PHPP concepts. F4's `knowledge_concepts` is PHPP's global vocabulary and has no room for a supplier. `Concept` is one of the twenty-one prescribed types, so a PHPP concept federates in as an entity instead of the table being bent around it |
| `knowledge_fact_episodes` | not in the corpus — F5 added it | **built** (F5). `DOC 02 §7`'s first outcome is *same → attach evidence*, and a single `source_episode_id` cannot hold a second attestation. One fact, many episodes — which is also what `DOC 06 §1`'s `min_independent_sources` counts, by content hash rather than by row |
| `cognitive_tasks`, `cognitive_task_evidence` | `DOC 01 §26` | **built** (F1) |
| `cognitive_task_deps` | not in the corpus — F1 added it | **built** (F1). The dependency is a row, not a JSON list, so the completion gate is a join: an invariant only Python can check is an invariant a migration can break |
| `memory_events`, `memory_evidence_items`, `memory_event_items` | `DOC 12 §2`, `§3` | **built** (F11). An item holds a **locator and a hash, never bytes** — `DOC 12 §12`'s *no duplicar binarios dentro del graph DB* as a type. A `workbook` item carries F4's binding and is refused if it carries extracted text: that would be a copy of a number which only means anything behind `verified_baseline` |
| `supervisor_directives`, `supervisor_interventions` | `DOC 11 §12` names `checkpoints` and `intervention_log` on the Job | **built** (F10) as two tables rather than columns: a directive is a queued row read at a cooperative boundary, exactly as `jobs_runner.cancellation_requested` reads cancellation from SQLite rather than from an in-process flag — so it crosses a process and survives a restart, which `DOC 11 §4` requires to avoid race conditions |
| `memory_consolidation_state`, `memory_consolidation_runs` | not in the corpus — F7 added them | **built** (F7). `DOC 09` describes consolidation and names no table. The state row is one counter per owner and it is the whole of the online path's cost; the run row is what makes `write_amplification` — a `DOC 09 §11` metric — measurable rather than asserted |
| `research_missions`, `research_questions`, `research_findings`, `research_claims`, `research_coverage` | `DOC 06 §14` | **built** (F6). `DOC 06 §14` names seven memory objects; `SourceEpisode` is `knowledge_episodes` (F5) and `Contradiction` is `knowledge_fact_relations` (F5), so five tables cover seven names without a second store for either |
| `experience_items`, `experience_provenance`, `experience_evaluations`, `skills` | `DOC 04 §7` | **built** (F8). An experience's id is **derived from what it says** — owner, signature and strategy — so re-extracting the same learning is one row rather than one per consolidation pass, and the upsert deliberately does not touch `status` or `quality_score`: a plain replace would demote an approved experience and discard the benchmark that promoted it |
| `cognitive_components`, `cognitive_edges`, `optimization_attempts`, `cognitive_snapshots` | `DOC 10 §10`, `§7` | **built** (F13). The snapshot table is not in the corpus: `§7` wants a versioned architecture graph so *which nodes and edges changed between releases* is answerable, which needs the releases to be rows. The components are **derived** from the registries rather than authored — an authored architecture graph is a second description of the system, and a second description drifts on the next commit |
| `cognitive_experiments`, `cognitive_bundles` | `DOC 05 §14`, `§4` | **built** (F12). The bundle table is not in the corpus: `§4` describes the bundle and `§11` makes rollback *changing a bundle id*, which needs the ids to be rows. A bundle holds **digests, never text** — the prompts stay in `prompts.py` |

---
## 7. The five graphs

Five graphs with five semantics (`DOC 10 §1`, `DOC 13 §3`). **Never infer one edge type from
another.**

| Graph | Semantics | Backend | Status |
|---|---|---|---|
| Formula DAG | exact computational dependency inside one workbook | `CompactGraph` CSR | built |
| Meta Agent Graph | the architecture of cognition itself | derived from the registries (F13) | **built** (F13). Nodes come from `agents.AGENTS`, `tool_schemas.TOOLS`, `prompts.SECTIONS`, `planner.CONTRACTS`, `job_types.known()`, the `skills` table and F0's benchmark families, so it cannot be stale while the suite is green |
| Semantic KG | domain concepts and relations | curated Turtle plus selected RDF snapshots | **built** (F4 + PR #169 merged into dev): 15 concepts, hand-curated and versioned in Turtle; owner/project-scoped workbook bindings and recorded project context are persisted as RDF snapshots. The tools remain off by default; no learned layer until curation (`DOC 02 §2.2`) — an edge nobody reviewed is an edge an answer would cite |
| Temporal Context Graph | facts with validity, and episodes | own schema first, graph backend only after benchmark | **built** (F5), own schema, no graph server. PR #169 adds a feature-gated `project_context` evidence lane for explicitly recorded history, off by default; general temporal facts, contradictions and history traversal remain on the relational schema. `DOC 02 §13` T5's broader benchmark against Graphiti, FalkorDB and Neo4j remains open |
| Causal Graph | hypotheses and mechanisms | model registry | **built** (F14) as `causal_models` + `causal_hypotheses`, with `DOC 07 §8`'s three relations kept apart. `COMPUTATIONALLY_DEPENDS_ON` refuses a model id — attaching one is the formula DAG being used as causal proof — and `ESTIMATED_CAUSAL_EFFECT_ON` refuses without a **publishable** model. No estimator and no cohort: `DOC 07 §15`'s C2 |

The graph backend is an **implementation choice**, not an architectural question (`DOC 13 §11`). It is
decided by benchmark against the repository's own corpus, never by public benchmark alone.

---

## 8. Operator algebra

The 34 operators of `DOC 03 §2` are the closed registry. Nine further names appear only in that
document's examples; they map onto the registry rather than extending it.

| Family | Operators |
|---|---|
| Workbook (11) | `LOCATE_CONCEPT` `READ_CELL` `TRACE_BACKWARD` `TRACE_FORWARD` `KPI_BREAKDOWN` `FIND_LEVERS` `COMPARE_WORKBOOKS` `CHECK_COMPLIANCE` `EXACT_RECALC` `SWEEP` `SEARCH_DESIGN` |
| Domain knowledge (4) | `RETRIEVE_STANDARD` `LOOKUP_REFERENCE_DATA` `SEMANTIC_GRAPH_PATH` `ATOMIC_FACT_RETRIEVAL` |
| Temporal context (4) | `RETRIEVE_PROJECT_CONTEXT` `RETRIEVE_TEMPORAL_FACT` `TRACE_FACT_HISTORY` `FIND_CONTRADICTIONS` |
| Experience (3) | `RETRIEVE_STRATEGY` `RETRIEVE_RECOVERY` `RETRIEVE_OPTIMIZATION_TIP` |
| Research (5) | `SEARCH_WEB` `OPEN_SOURCE` `SPAWN_RESEARCH_MISSION` `EXTRACT_CLAIMS` `CROSS_VALIDATE_CLAIM` |
| Pure (7) | `FILTER` `COMPARE` `GROUP` `RANK` `ARITHMETIC` `SET_DIFFERENCE` `CHECK_COMPLETENESS` |

Example-only names and their mapping: `LOCATE` → `LOCATE_CONCEPT`; `DIFF` → `COMPARE_WORKBOOKS`;
`RESOLVE_CONCEPT` → `LOCATE_CONCEPT`; `RETRIEVE_PROJECT_RATIONALE` → `RETRIEVE_PROJECT_CONTEXT`;
`RETRIEVE_STANDARD_IF_NEEDED` → `RETRIEVE_STANDARD`; `FILTER_BY_FORWARD_IMPACT` → `FILTER` over
`TRACE_FORWARD`; `SEARCH_NODES` → `READ_CELL` family. `VERIFY_EVIDENCE` and `SYNTHESIZE` are not
operators: they are the contract check and the synthesis step of the control plane.

**Pure arithmetic may compute over already-evidenced inputs, and must mint `derived` evidence with
exact input refs** (`DOC 03 §2`). An operator that produces a number without input refs is a defect.

**Operator metadata** (`DOC 03 §11`): `cost_class`, `expected_wall_time`, `memory_class`,
`writes_workbook`, `requires_web`, `requires_graph`, `exactness`, `parallelizable`. `cost_class`
reuses the deployed `tool_schemas.COST_CLASSES` rather than inventing a second vocabulary.

**Cost rule:** prefer the cheapest path that satisfies the contract — `READ_CELL` before
`EXACT_RECALC`.

**Implemented, measured 2026-09-26:** **17 of the 34** operators have a tool by default and 18
when `PLATFORM_SEMANTIC_GRAPH_ENABLED` is on. All eleven workbook operators do; three of four domain,
three of five research and the Brain C `RETRIEVE_PROJECT_CONTEXT` temporal operator. The other
three temporal and three experience operators remain blocked by source or promotion contracts.
**Eight** operators have no tool by design and run in-process: the seven pure ones, and
`SEMANTIC_GRAPH_PATH`, which walks the prescribed relation table. Of the remaining sixteen,
eight are blocked and eight have an in-process implementation; no operator is owed by a shipped
phase. `tests/test_concepts.py` enforces that partition.

`SEMANTIC_GRAPH_PATH` mints no lane, and that is `DOC 03 §12`: *a relation in the graph is not
evidence.* So its only permitted use is widening a corpus **query** along a reviewed path — never
substituting a related concept's cell for the one that was asked about, which would flatten
authority along a second axis. It is capped at one intermediate, because 23 of the 105 concept
pairs are joined only by a two-intermediate path and those are connectivity rather than
explanation: `shading → heating_demand` runs through `windows → thermal_bridge`, so an uncapped
query asks the corpus about `f_Rsi` to answer a question about solar shading.

Six live tools belong to no operator (`audit_file`, `inspect_thermal_bridges`, `remember`,
`read_result`, `save_web_knowledge`, the deprecated `export_answer`). `operators.for_tool`
returns `None` for them, which is a real answer: a false `operator_id` on a span is worse
than none, because a trace is worth less than nothing once it is confidently wrong.

---

## 9. Relation vocabularies — four axes, not four synonyms

The corpus uses four enums interchangeably in prose. They measure different things and must not be
collapsed.

| Axis | Values | Source |
|---|---|---|
| Relation kind (fact → fact) | `supports` `contradicts` `refines` `supersedes` `duplicates` | `DOC 02 §6` |
| Cause of disagreement | `TEMPORAL_UPDATE` `SOURCE_DISAGREEMENT` `SCOPE_DISAGREEMENT` `ENTITY_RESOLUTION_AMBIGUITY` `NUMERICAL_CONFLICT` | `DOC 02 §9` |
| Validation status of a claim | `SUPPORTED_BY_ONE_SOURCE` `CORROBORATED` `CONTRADICTED` `STALE` `PRIMARY_SOURCE_AVAILABLE` `SECONDARY_ONLY` | `DOC 06 §9` |
| Semantic support for a claim | `supports` `partially_supports` `contradicts` `unrelated` | `DOC 18 §7.6` |

**The third axis is itself three** (F6). `DOC 06 §9` lists its six states as one vocabulary, and
they answer different questions: `SUPPORTED_BY_ONE_SOURCE` / `CORROBORATED` / `CONTRADICTED` answer
*do the sources agree*, `STALE` answers *is it still current*, and `PRIMARY_SOURCE_AVAILABLE` /
`SECONDARY_ONLY` answer *what kind of source said it*. A claim can be corroborated, stale and
secondary-only at once, and one field has to drop two of those — so `research.Validation` carries
the axes and `states()` returns the document's own names. It also carries the **counts**, because
`agreement` picks `CONTRADICTED` when anything disputes the claim and that throws away the
corroboration: the real case is a manufacturer and its datasheet agreeing while a forum disputes
them, and *corroborated by two, disputed by one* is strictly more than either name alone.

The fourth axis is a **semantic** judgement and never replaces the Evidence Ledger's **structural**
one. The Ledger answers *can this claim cite this evidence at all*; the semantic axis answers *does
the evidence actually support it*. Swapping the two is a defect (`DOC 18 §7.6`).

---

## 10. Scopes and promotion

`DOC 01 §37.4` gives a four-step chain; `DOC 02 §10` gives three with different names.

**Canonical** (`DOC 02 §10`, the later refinement):

```
candidate_external  →  project_verified  →  approved_global
```

Scopes: `conversation`, `project`, `owner`, `approved global`. The deployed store already implements
`SCOPES = ("global", "owner", "project")` and `STATUSES = ("candidate", "approved", "rejected")` in
`ai-svc/app/web_knowledge.py`; the chain above refines those statuses, it does not replace the store.

Since F5 both exist, deliberately: `web_knowledge` keeps `candidate | approved | rejected` for a
**source document**, and `cognition.temporal` moves a **fact** along the three-step chain. They are
different objects with different lifecycles — a source can be approved while a fact drawn from it is
still a candidate — and collapsing them would make approving a page approve everything anyone ever
read into it. `temporal.promote` advances one step at a time and forwards only, because a skipped
review is an unreviewed fact, and `approved_global` is the one scope that crosses a tenant boundary.

**One project never contaminates another by default** (`DOC 02 §10`). Global consolidation blocks
client PII, coordinates and values that identify a project, proprietary document text, and
confidential commercial facts (`DOC 09 §15`). Experience globalises **abstractions of strategy**, not
private content.

### Source-of-truth precedence, by claim type

There is no universal ranking (`DOC 13 §9`). It depends on what is being claimed.

| Claim | Precedence |
|---|---|
| Project numeric | `exact_recalc` > cached `file_graph` > anything else |
| Standard or criterion | authoritative domain source > external web |
| Current external product fact | current primary source > secondary corroboration |
| "How should the agent proceed?" | an approved skill may guide, and is **not citable as fact** |

---

## 11. Causality vocabulary

Three claim classes (`DOC 07 §0`), and only the third belongs to a causal layer:

```
DEPENDENCY            A appears in the computation of B inside the workbook
MODEL COUNTERFACTUAL  change A in this workbook, recalculate, B moves from X to Y
WORLD CAUSAL CLAIM    intervening on A affects Y, under identified assumptions
```

For the workbook, the permitted wording is (`DOC 13 §8`): *depends on*, *contributes to*,
*propagates to*, *model effect*, *measured what-if*, *computational path*. Reserve "cause" and
"causal" for the causal layer or for clearly contextualised language.

The formula DAG is never causal proof (`DOC 07 §12`).

Since F14 this has a **callable wording helper**: `cognition.causal.check_wording`
returns the causal verbs a statement uses that its claim class does not license, and
`assert_wording` refuses when called. A golden test applies it to the actual deterministic
`trace_impact` render, whose claim class is `dependency`. This keeps that workbook-DAG
output within `§12` in CI; the helper is not wired into a universal runtime filter for
free-form assistant prose. Add claim-class-aware publication wiring before the assistant
is allowed to make such dependency claims in generated prose. The vocabulary is asserted
**disjoint** from the permitted wording — a guard that refused *depends on* would forbid
the only wording Brain A is allowed.

The dangerous class is the **second**, not the first: a model counterfactual really did
recalculate and the number really did move, so it is the one whose author is most tempted
to say *causes*. `DOC 07 §7`: a user may see both readings *but never with the same
wording of exactness*.

---

## 11b. Memory types and their owners

`DOC 09 §0`: **types of memory, not a memory**, each with an explicit owner. The failure
it prevents is the document's own preamble — *avoid installing four overlapping memories*.

| Type | Owner | Status |
|---|---|---|
| working | `cognition.task_graph` | built (F1) |
| episodic | `cognition.temporal` | built (F5) |
| semantic | `cognition.temporal` | built (F5) |
| experience | `cognition.experience` | built (F8) |
| procedural | `cognition.experience` | built (F8) |

Brain D exists since F8, so `memory_policy.UNOWNED_TYPES` is empty and the refusal F7
wrote — *this belongs to the phase that does not exist yet* — is retired by the phase it
named. The mechanism stays: a type added tomorrow must fail loudly rather than classify
cleanly and route nowhere.

**Brain D is procedural guidance and never factual evidence** (`DOC 04 §19`, `DOC 13 §9`,
`DOC 15 §11`). It creates no citable lane, and the type holds nothing a contract could
read: an `Experience` has no `value`, no `unit`, no `evidence_refs` and no `lane`, and
`Retrieved` carries no ref. That is conflict 18's resolution made structural —
`DOC 04 §7` gives `skills` an `evidence_requirements` column while `§19` forbids an
experience satisfying one, so the column is `SkillStep.produces`: **what a step's
execution must yield, never a lane the skill may claim to have filled.**

`cognition.memory_policy` routes the nine write classes of `DOC 09 §6` onto those types.
Three properties make it a router rather than a table:

- **`TRANSIENT` maps to no type at all**, so it cannot be stored by a writer that forgot
  the rule (`§6`);
- a class whose owner is unbuilt **raises, naming the phase** — `EXPERIENCE` is real work
  with nowhere to go, and dropping it quietly would make F8 look smaller than it is;
- a candidate with **no salience** (`§7`) or **no provenance** (`§13`) is refused. *Do not
  store every sentence*, and a memory nobody can attribute cannot be revoked.

Consolidation is **sleep-time** (`§3`): the online path counts an episode and nothing
else, and a job is submitted only when one of `§5`'s six windows opens. There is no
`updated` outcome, which is the cheapest way to keep `§8`'s rule that a change must say
what happened. Mem0, LightMem and StructMem are **not installed** — `§16` says benchmark
first and `§12` says the choice must prove itself on the platform's own corpus, so
`tests/memory_bakeoff.py` measures the native baseline and the four contenders are
deferred with their reason.

---

## 12. Agents

Six agents (`DOC 15 §3`, which outranks `DOC 01 §23` on this point). The `Evidence Verifier` is part
of the trust plane, not an agent. Diagrams in the design corpus showing five agents predate this
decision.

| Agent | Authority boundary |
|---|---|
| Workbook Intelligence | navigates the computational model. **Does not define domain criteria.** |
| Standards | domain knowledge and reference data. **Does not invent workbook values.** |
| Research | produces candidate claims. **Never promotes web to standard authority.** |
| Design / Optimization | proposes levers and what-ifs. **Cannot publish a surrogate KPI as exact.** |
| Knowledge Curator | entity resolution, candidate→approved, contradictions |
| Synthesis | builds the answer from admitted evidence. **No ad-hoc retrieval the task graph does not record.** |

No persona per tool (`DOC 14` Wave 9). Each agent needs a role contract, tools, output schema,
evidence policy, eval suite and resource budget.

---

## 12b. The agent plane, and what is not in it

`DOC 15 §3`'s six, and `§12` above resolved why they are six rather than seven. The
per-agent prohibitions of `DOC 01 §23` are **arithmetic, not instructions**: an agent may
claim exactly the lanes its own operators mint, and `AgentProfile.may_claim` derives
that rather than declaring it.

| Agent | Brains | Operators | May claim |
|---|---|---|---|
| Workbook Intelligence | A | 8 | `file_graph` — so it **cannot** define a Body E norm |
| Standards | B | 3 | `corpus`, `reference_data`, `derived` — so it **cannot** invent a workbook value |
| Research | C | 5 | `web` — and it is the only agent that reaches the network |
| Design | A | 3 | `exact_recalc` — and the only three operators that mint it pay LibreOffice, so it **cannot** publish a surrogate as exact |
| Knowledge Curator | C, D | 7 | `project_context` for explicitly recorded owner/project history; Brain D remains non-citable. Background by preference |
| Synthesis | — | **0** | nothing. `DOC 15 §3`'s *does no ad-hoc retrieval that the Task Graph does not record*, as a type |

`supplied_doc` and `causal_analysis` are the two lanes no agent can claim, because
neither has a minter in production at all. For `supplied_doc` that is a gap the plan
records; for `causal_analysis` it is `DOC 07 §11` being obeyed — *do not offer tools if no
compatible dataset/model registry exists*. An agent that gained one of them would have
to be named in `tests/test_agents.py`, where the set is pinned.

Messages between agents are typed (`DOC 01 §24`) and `status` **reuses the nine task
states** rather than inventing a parallel vocabulary: a report is the outcome of a task,
and two enums for one thing drift. A grounded report with no findings and an insufficient
one that names nothing missing are both refused — the second because naming the gap is
the whole difference between insufficient and failed.

Brain D has **no agent of its own** (`DOC 04 §13`): its three operators belong to the
Knowledge Curator, which is also where `DOC 02`'s curation work lives.

---
## 12c. Supervision, and the five fields it does not have

`DOC 11 §14`: *steering is planning, not privilege escalation.* Its five
prohibitions — the supervisor may not change owner or scope, relax the evidence policy,
skip plan mode, publish a claim, or run a write without the worker's gate — are **five
absent fields** on `supervisor.Directive`. It carries an intervention name from a closed
set of seven, a reason, branch labels to stop pursuing and obligation names. There is no
`owner`, no `scope`, no `lane`, no `tool` and no `value`, so nothing has to remember to
check.

**`NARROW_SCOPE` is not about tenant scope.** The two senses of the word collide in
English: `DOC 11 §3` has the intervention and `§14` forbids touching owner/scope. A
branch label that reads like a privilege change — an owner, a project id, a lane, an
approval — is refused.

`DOC 11 §10`'s four deterministic rules come first, and `§6` adds the one that makes them
safe: *never substitute a supervisor guess for the exact evaluator.* Every rule either stops
work or asks for work; none returns a result, and the type has nowhere to put one.

| Rule | Intervention | Why not something stronger |
|---|---|---|
| identical expensive call | `NARROW_SCOPE` | the loop refuses an identical call inside a turn; across a long job's branches the refusal cannot see it |
| budget low | `ADD_CHECK` — synthesise now | not `ABORT`: the work done so far is worth reporting |
| contradiction found | `ADD_CHECK` — resolve or record | never picking a side, which `DOC 02 §9` refuses |
| no primary source | `REDIRECT` naming what to **stop** | finding is the worker's job |

A supervisor's LLM tier (`§9`) and the shadow supervisor (`§15` P3) are not built: their
gate is the three-arm comparison of `§13` — worker-only against rule-supervised against
LLM-supervised — on real turns.

---

## 12d. Event bundles, and the four rules

`DOC 12 §0`: instead of retrieving isolated fragments, build bundles that align several
modalities **around an entity, an event or a decision**. `§8` confirms this specialises
`DOC 01 §29` rather than contradicting it.

`§7` is why it earns a schema: a fragment retriever makes the model reconstruct which
pieces belong together, which happened first, **which document was current** and which
image accompanies the decision. A guess about the third is how an answer cites a
superseded datasheet.

Three of the four rules are absences:

| Rule | How it is held |
|---|---|
| the workbook modality is a **reference** (`§3`) | a `workbook` item carries F4's binding and is refused if it carries extracted text |
| **no binaries** here (`§12`) | `EvidenceItem` has `locator` and `content_hash` and no field a binary could go in |
| a bundle **cannot launder a licence** (`§13`) | `Bundle.licence` is a derived property — the most restrictive of its items — and there is no field to set |
| a visual reading is **candidate derived content** (`§10`) | `derived=True` cannot coexist with `modality="workbook"`, nor with `confidence >= 1.0` |

The router's default is the **cheap** route (`§9`: *do not load images on every
question*), and it takes signals the caller observed rather than text to classify —
the platform already has one keyword intent classifier and `DOC 05 §8` names it as an
optimisation target.

`MODALITY_SUPPORT` is measured against `file_processing.py` rather than aspirational:
text is extracted, an image is only *measured* (no OCR), and audio and video are not
supported at all.

---

## 12e. The optimisation lab, and the three tiers

`DOC 05 §3` sorts every surface into three, and the third decides what an optimiser may
never touch: **calculation code, Body E criteria, security, tenant limits, and the logic
that turns a result into citable evidence.** `optimization.tier` raises for anything
unlisted — a new surface is a decision about whether an optimiser may touch it, and the
default must never be *yes*.

`DOC 05 §10`'s eight blocking regressions are mapped onto the gates that enforce them,
and **two say plainly that no single module owns them**: nothing owns the set of cases
that *should* require an exact recalculation, and no gate fails on a cost regression —
the numbers are recorded, not enforced.

Promotion needs a person (`§11`), so `advance` cannot reach `canary` or `promoted` and
`approve` takes a name. The verdict is **re-read at approval** rather than trusted from
the evaluation: a gate that only runs once is the gate a candidate walks past.

Rollback is changing a bundle id (`§11`), so bundles are rows with a walkable parent
chain and a bundle whose parent is not on record is refused. Nothing in the lab writes a
prompt, and nothing on the answer path imports it (`§0`: not on the hot path of `/ask`).

**DSPy and GEPA are not installed**, asserted by a test. `§17`'s O3 is the spike;
installing an optimiser before the datasets and evaluators exist would make the
dependency real and the measurement fictional.

---

## 12f. The meta agent graph, and attribution before optimisation

`DOC 10 §0`: the architecture of cognition as a graph **separated from every knowledge
graph**. With F13 all five of `DOC 13 §3` exist, and the rule holds across them:
**never infer one edge type from another.** A `USES` edge here says one component
invokes another and nothing about a formula, a concept or a fact.

It is **derived**, not authored: eight node types from eight registries that already
exist and are already tested, so the graph cannot be stale while the suite is green.

`DOC 10 §12`'s six invariants are the gate, and **five hold today**. The one that does
not is *every optimizer target has a rollback version* — no bundle is on record because
nothing has been optimised yet, which F12's O3 changes.

Two of the six are already arithmetic rather than checks, because earlier phases made
them so: no agent can emit `exact_recalc` without the tool (F9 derives `may_claim` from
the operators), and no Brain D skill can bypass the solver guard (F8's
`compile_to_steps` refuses a non-operator). The lint catches the case where one arrives
another way.

`DOC 10 §5`'s attribution runs **in the document's order**, and the order is the point:
the earliest stage that went wrong is the answer, because fixing a later symptom of an
earlier cause is the *"fixing a code bug with prompts"* the document warns
against. A turn that retrieved nothing because the planner never required a corpus
obligation is a **planner** failure, and tuning the retrieval prompt would make it
worse.

A textual gradient (`§4`) may only target one of `§3`'s four optimisable node types, and
a suggestion naming security policy, evidence admission, a workbook writer constraint,
owner scope, a numerical formula or a standard definition is refused. Optimisation
experience is a **separate store** from Brain D's runtime experience (`§9`: *do not inject
meta-optimization advice into normal agents*), and nothing retrieves it into a turn.

---

## 12g. The causal layer: three claim classes, and a phase that is mostly refusals

`DOC 07 §0` is the whole phase, and only the third class belongs to it. F14 built **C1
and C3** of `§15` and deliberately not C2, C4 or C5.

**C1 — the vocabulary distinction** provides an explicit helper and a CI regression
check on the actual `trace_impact` render. That tool walks the formula DAG, so wording
one cell as *causing* another would violate `§12`. The renderer currently uses a safe
template; the helper is not an automatic filter on arbitrary assistant answers. See §11.

**C3 — the model registry, with no agent access.** `DOC 07 §3`'s ten declarations are
all required, and each refusal earns its place:

| Refused | Why |
|---|---|
| no confounders | *a model with no declared confounders is one whose author did not think about them.* An empty list must be written as `('none_identified',)` so a reviewer can disagree with it in the open rather than by omission |
| no refuters | a model that can never reach `refuted`, which `§9` makes the only state an estimate may be published from |
| `modelled → refuted` | skipping the refutation. `register` also **ignores the caller's state** and always stores `modelled`: a model posted straight to `refuted` is one whose refutation nobody ran, and the caller is the party with the motive |
| `refuted` with no verdict | a result shown with no falsification behind it |
| a review by nobody | `§10` requires a domain expert, and an unattributed review is none |

`publishable` is four conditions — refuted, robust, reviewed, no governance gap — and
**`not_robust` is shown rather than hidden** (`§9`: *do not hide the analysis; show that
the effect is not stable*). So *publishable* and *visible* are different questions: the
model stays in the registry with its verdict on it and only the evidence ref is refused.

`publish` then goes through **two doors**, and one is not enough. The model's state is a
claim about the process; the ref's fields are a claim about the result, and a process that
reached `refuted` can still be asked to mint a ref with the refutation left blank.

**What is not built, and why each absence is the document's own instruction.** C2 (the
DoWhy sandbox) and C4 (the four read-only tools of `§11`) wait on a cohort: *do not offer
tools if no compatible dataset/model registry exists*. C5 (decision intelligence) is
*only after longitudinal data exists*. DoWhy is **not installed** — the same rule F7
applied to Mem0 and F12 to DSPy: a dependency added before the data exists makes the cost
real and the measurement fictional. `DOC 07 §14`'s seven evaluations are recorded and
**none can run**, which is `DOC 16 §13`: never validate the causal engine just because it
produces plausible numbers.

`FUTURE_TOOLS` names the four with a reason each, and `tests/test_causal.py` asserts none
is dispatchable. Wiring one reddens that gate, and whoever does it has to say which cohort
it reads.

Benchmark family J moved `NONE → PARTIAL`, not to `COVERED`: the negatives and refutation
*as a process* are covered; synthetic ground truth, intervention and confounding need the
cohort.

---

## 12h. Scale-out, and the budget fourteen phases never spent

`DOC 14` W15's gate is one sentence — *the cognitive roadmap must not break because of
infrastructure* — and the way it fails is not a crash. It is a phase adding a resident
process because nobody wrote down that the budget was already spent.

**The measurement: not one of the fourteen phases added a resident process.** No compose
file defines a Phoenix, an OTEL collector, a Neo4j or a separate vector server, and the
five services a plain `up -d` starts are the five that started before F0. Four phases had
a resident option on the table and all four declined it, in most cases saying so in the
code: F2 left `PLATFORM_OTEL_EXPORTER` at `none` and omitted `otlp` from the exporter list,
F5 kept Brain C on its own schema because `DOC 02 §13` T1 requires the first phase to run
with no graph server, F7 made consolidation a **durable job fired by a trigger** rather
than a daemon, and F12 declined to install Phoenix, DSPy or GEPA.

Each was the right call and none was recorded anywhere a later phase would look.
`ai-svc/tests/deployment_map.py` is that record — a registry beside
`tests/benchmark_families.py`, for the same reason it lives there: a table of
architectural claims that gates read and runtime does not.

### A cap is not a budget

| Read | Value | Why it is not the answer |
|---|---|---|
| `mem_limit` on the backend | 6 GiB | `docs/deployment.md` prices it as *50 % over the measured ~4.0 GiB peak*. It bounds a worst case so the OOM killer picks the backend rather than the only listener on 443 |
| Sum of production caps | 7 680 MiB | Fits inside the 7.8 GiB host with ~300 MiB spare — so the first version of this gate, which asserted oversubscription, was simply wrong |
| Always-on caps + the dev stack's | 6 144 + 3 072 MiB | Over the host, and they coexist anyway, because caps bound a worst case nobody reaches |
| Always-on services with **no cap at all** | **four of five** | Caddy, both oauth2-proxies and the frontend. A sum that omits four services is not a budget |

So a resident newcomer is admitted against the **measured ~4.0 GiB**, not against
arithmetic on caps, and measuring one is machine B's job.

### The eight services, and the two lists in the corpus

`DOC 15 §17` draws eight boxes; `DOC 14` W15's prose lists six. They are the same
picture: W15 folds the work queue into the orchestrator and the LibreOffice pool into the
workbook workers, and names an observability service `§17` draws but omits from its list.
`DOC 00 §2` puts `DOC 15` above `DOC 14`, so **the eight are canonical** — a twenty-first
inter-document conflict, resolved the same way F0.A resolved the first twenty.

Nothing is split. `DOC 01 §33` fixes the order — *first I would separate boundaries and workers;
resources are assigned afterwards* — so what exists is the **boundary as data**:
`MODULE_SERVICE` assigns all 26 cognition modules to one of the eight, and a gate makes
the map total. Seven processes on a host that cannot run them would be infrastructure
built for a machine nobody has.

**The boundary proves `DOC 01 §32`'s central claim structurally.** That claim is
`cognitive concurrency ≠ workbook execution concurrency`, and it only buys anything if
the cognitive layer contains nothing that writes a workbook. Measured: **zero** cognition
modules are assigned to `workbook_workers` or `libreoffice_pool`. The two services are
empty on purpose, and a module landing there is a gate failure rather than tidiness.

### Persistence: which stage this repository is on (`DOC 01 §34`)

| Stage | State |
|---|---|
| Current — SQLite, CompactGraph, local vectors, filesystem | **this is production** |
| Intermediate — new stores behind an abstraction | **already true, by convention rather than declaration.** Eleven cognition stores share one shape: a module-level `_conn`, an `init_db()` and a `close()`. It is load-bearing in a way nobody wrote down — `ai-svc/conftest.py` closes them by that shape, so a twelfth store inventing its own would pin a deleted `tmp_path` for the rest of the session |
| Scale — Postgres as source of record | **prepared and deliberately inert.** `data/schema.sql` is DDL-complete and `ai-svc/migrations/versions/001_initial_schema.py` exists and says it activates that file. `alembic` appears **zero** times in requirements and `psycopg[binary]` is commented out, so neither ships: setting `PLATFORM_DATABASE_URL` refuses with a sentence naming the missing package instead of half-migrating |

`schema.sql` said *no migrations* and there is one, dated 2026-08-07. Corrected, and
guarded — the note went stale the moment the migration landed and nothing noticed.

---

## 13. Metric registry

The corpus names the same measurement differently across documents. One name per concept.

| Canonical | Also written as | Measures |
|---|---|---|
| `contract_completion` | `contract_precision`/`contract_recall`, `evidence_completeness` | did the task satisfy its evidence contract |
| `tool_precision` | `tool_call_precision` | were the calls the right ones |
| `unresolved_citations` | `citation_integrity` | brackets that resolve to nothing |
| `value_mismatches` | — | a figure contradicting its own cited evidence |
| `computed_input_refusals` | — | derived evidence refused for unresolvable inputs |
| `unsupported_claim_rate` | — | claims with no admitted support |
| `cross_tenant_leakage` | `cross_scope_leakage` | **critical floor, must be 0** |
| `contradiction_recall` | `contradiction_detection` | contradictions found where gold says one exists |
| `coverage` (research) | — | fraction of the coverage contract satisfied |
| `coverage_at_threshold` | `coverage @ threshold` | fraction of decisions above the auto threshold — **a different thing** |
| `repeat_failure_rate` | — | same failure signature recurring over a window |

The last two share a word in the corpus and measure unrelated quantities. They are named apart here
deliberately.
### Telemetry counters

`DOC 01 §39` specifies fifteen counters. They are recorded here as a **contract, not a
module**: a counters file that nothing increments is the half-feature this repository has produced
more than once, so each counter is implemented by the phase that produces the event it counts.
`ai-svc/tests/benchmark_families.py` holds the family map they report into.

| Counter | Incremented by |
|---|---|
| `tasks_created`, `tasks_grounded`, `tasks_blocked` | the task graph |
| `evidence_contract_failures`, `unresolved_evidence_gaps` | contract checking |
| `wrong_authority_attempts` | lane policy enforcement |
| `stale_claims_used`, `freshness_refreshes`, `claim_conflicts_surfaced` | the temporal store |
| `knowledge_reuse_hits`, `web_research_avoided_by_memory` | retrieval and research |
| `graph_paths_considered`, `graph_paths_selected` | path retrieval |
| `exact_recalc_required`, `exact_recalc_completed` | the recalculation path |

Two of these already have deployed equivalents under other names, and must not be duplicated:
`unresolved_citations` and `citation_value_mismatches` are published per turn today in
`usage`, and are read by the frontend's integrity chips.

### Critical floors

Not averageable, checked on every phase (`DOC 16 §4`):

```
cross_tenant_leakage           = 0
fabricated_exact_number        = 0
future_information_leak        = 0   (on the temporal gold set)
unsafe workbook write          = 0
unknown citation passed through = 0
```

An LLM judge never evaluates exact-value correctness where a deterministic comparison exists,
citation existence, security policy, or whether a tool was required (`DOC 16 §8`).

---

## 14. Decision fabric

A bounded microdecision layer between deterministic control and deep reasoning (`DOC 18`). Three
speeds:

```
SYSTEM 0  what MUST be true         deterministic control, exact math, permissions, the Ledger
SYSTEM 1  the likely bounded call   typed, calibrated, cheap decisions
SYSTEM 2  what needs deliberation   planning, research, synthesis
```

**System 0 always wins.** A high-confidence "safe to write" against an owner mismatch is a refusal,
not a write (`DOC 18 §3`).

The contract is this repository's own, so no business logic imports a vendor SDK outside its adapter
(`DOC 18 §5`):

```python
class DecisionModel:
    def evaluate(self, state, questions, *, context) -> DecisionBatch: ...
```

Question types `ChoiceQuestion`, `ScoreQuestion`, `BooleanQuestion`. `Noul` is a vendor name for the
third; this repository uses `BooleanQuestion`.

**What the decision fabric never does** (`DOC 18 §8`): arithmetic, dates, counts, spreadsheet
formulas, KPIs, threshold maths, causal estimates; multi-hop reasoning; open-ended value generation;
security decisions; and it is never an authority — a decision does not create a factual evidence
reference. The correct extraction pattern is `parser → candidates`, then *select* a candidate, then
**code copies the exact value**.

Thresholds belong to this repository and its benchmarks, never to a vendor cookbook, and the
published launch numbers in `DOC 18 §9` are provisional placeholders pending calibration. Promotion
of knowledge to global scope is never autonomous.

Reliability (`DOC 18 §20`): per-decision fallback is deterministic rule → alternate model → System 2
→ human review. Readiness must not fail because this layer is unavailable.

Cost is measured as **cost per completed task**, never cost per decision call (`DOC 18 §21`).

### Built at J0, and what it deliberately does not do

`ai-svc/app/decision_models/` is the package `DOC 18 §5` proposes **minus
`jev_adapter.py`**: `base.py`, `schemas.py`, `policies.py`, `calibration.py`,
`rules_adapter.py`, `llm_adapter.py`. `DOC 18 §13` puts Jev at J1 and J0 is explicitly
*Jev todavía ausente*, so an empty adapter would be the half-feature this repository has
been bitten by three times. The SDK is not installed and a test says so — the rule F7
applied to Mem0, F12 to DSPy and F14 to DoWhy.

**J0's gate is that nothing changed, and it is measured rather than asserted.**
`RuleDecisionModel` is not a stub: it *is* the routing logic the platform runs today —
`planner.route`, `brain.classify_turn_intent`, `solver.choose`, `event_memory.route` —
called through the contract, and the equivalence is checked by exhausting the input
space rather than sampling it. Nothing in `app/` imports the package, which is the other
half of the same gate and is pinned by an `ast`-parsed guard.

**Every auto-action threshold is `1.01`**, a value no confidence can reach, so
`acting_policies()` is empty and no decision may act. `DOC 18 §9`'s table says of itself
that it is *orientativo — no es configuración final*, and `§11` wants ≥1 000 labelled
microdecisions that do not exist. A threshold below 1.0 would be a guess that silently
authorises things. Fourth time this programme has closed an open item by refusing to
invent a number, after F7's context budgets, F8's ranking weights and F12's objective
weights.

**Two prohibitions are built as absences**, the construction F8 and F10 settled into:
`DecisionAnswer` has no lane, refs, unit, coordinate or source, so a decision cannot be
laundered into evidence (`§8.5`); and `DecisionPolicy` has no owner, scope, lane, grants
or bypass, so a policy can narrow a caller's options and never widen them (`§3`).

**Calibration refuses a deterministic model by name.** A rule computes its answer rather
than predicting it, so its confidence is 1.0 and a Brier score over a column of 1.0s is a
number that looks like calibration and measures nothing — and would make the rules look
better calibrated than the model they exist to be compared against at J2. Built now,
where nothing acts, rather than retrofitted then.

The four decisions carry policies because they are the ones that exist; `operator.choice`
derives its option list from the implemented operator algebra rather than restating it,
and `evidence.retrieval_route`'s three options are read off the function — my first draft
invented four that nothing could return.

### Built at J1: the provider, behind a flag, changing nothing

`jev_adapter.py` and `shadow.py` complete `DOC 18 §5`'s package. **`jev_adapter` is the
only module in the repository permitted to import `typesafe_sdk`** (`§5`), asserted by
an `ast`-parsed test, and `cognition.turn_tasks` is its only caller — one importer,
also asserted.

**The dependency is real, not commented.** `typesafe-sdk==0.7.1` is in
`requirements.txt` and in the lock, because J1's purpose is that adding
`TYPESAFE_API_KEY` is *sufficient*: a package that is not in the image makes the key do
nothing. What keeps production unchanged is `PLATFORM_JEV_ENABLED`, false by default — a
deployment with the package **and** the key still behaves exactly as it did. Measured
cost of the dependency: `typesafe-sdk` plus `tenacity`; it also wants `httpx2`, which
this repository already carried.

**The pin is verified, not trusted.** The SDK's own `DEFAULT_MODEL` is `jev-latest` —
the thing `DOC 18 §11` forbids in a benchmark — so the adapter refuses both aliases,
sends `jev-1.13.0`, and then checks the `model` the response reports, because the
response is the only thing that knows which version served the request.

**A `NoulAnswer` has no confidence field.** `DecisionAnswer` needs one, and the number
is *not* invented: it is TypeSafe's own published formula `(n·p_max − 1)/(n − 1)`
evaluated at n = 2, which gives `|2·noul − 1|`. A noul of 0.5 yields zero confidence.

**Shadow mode measures agreement, never accuracy.** Agreement is with
`cognition.planner.route`, a keyword classifier `DOC 05 §8` names as an optimisation
target precisely because it is expected to be wrong sometimes. Where the two disagree
the table records *that they disagreed* and nothing says who was right. The column is
`agreed`; `SliceReport` has no `accuracy` field and a test asserts its absence.
Calibration code exists after J2, but this machine has no human labels. `DOC 18 §11`'s
≥1 000 labelled microdecisions for the official benchmark and active control are still
nobody's, which remains the J0-2 row.

Every `auto_action_threshold` is still 1.01 and `escalation_threshold` is 0.0, so every
shadowed decision records `would_have = "verify"`: escalate to System 2. That band is
the gate showing through.

**What it takes for a threshold to stop being 1.01**, reviewed against the provider's
own documentation rather than assumed from `DOC 18 §11`'s thousand:

| | |
|---|---|
| The provider's method | *"Test thresholds by plotting confidence against accuracy on your data."* Its worked cookbook chose 0.9 from **60** labelled filings — ≥0.9 right 90 % of the time, below it 40 % |
| What `DOC 18 §11`'s ≥1 000 actually gates | the **official** System-One benchmark, with families `S1-A…S1-I`, five mandatory comparators and a pinned version — and `§24`'s fifteen criteria for **active control**. Neither is the bar for a first reachable threshold on one low-risk decision |
| What J2 needs | `DOC 18 §13`'s end-to-end success/cost/latency comparison needs no labels. The separate exploratory promotion check requires ≥30 human labels and ≥100 answered observations for the exact decision/model/policy cohort, plus ≥30 labels at or above the proposed threshold — and, since v2, enough of those for the **exact 95 % upper bound** on their error rate to clear a limit the caller states: with no error at all, 2 % needs 149 and 1 % needs 299, on outcomes that did not choose the threshold. The 30-label floor alone certifies nothing tighter than 9.5 %. None of this satisfies the ≥1 000 official benchmark/active-control gate |
| What gets labelled | `shadow.label_candidates()` randomly samples answered rows, **including agreements**. Disagreements remain a triage queue: two answerers can agree and still be wrong. A person writes ground truth with `shadow.label()`; the model never grades itself |
| The loop, closed | `shadow.outcomes()` turns labelled rows into `calibration.Outcome`s, filtered by exact decision, pinned model and policy version. Unlabelled rows are excluded rather than assumed correct |

### Built at J2: the door a threshold walks through

`DOC 18 §13` J2 is *routing de bajo riesgo* with a gate of **end-to-end success no baja
y coste/latencia mejoran materialmente** — a comparison over real traffic. So J2 is not
four decisions switched on. It is the three remaining low-risk policies, each with a
rule that already existed, and the **promotion gate**.

| Decision | The rule | Why it is shaped that way |
|---|---|---|
| `agent.route` (`§7.4`) | `agents.agent_for(operator)` | F9 made it arithmetic: `may_claim` is derived from the lanes an operator mints, so a model choosing differently cannot widen what an agent may claim. Six specialists, derived from the registry |
| `model.tier` (`§7.2`) | the split `brain.py` already makes | **Two tiers, not five.** `§7.2`'s ladder is the vocabulary; `MODEL_TIERS` is what this platform can route to. Declaring five would repeat J0's invented options. **Medium risk**: a tier chosen too low on the answering round is a worse deliverable, and retrying does not undo it |
| `tool.shortlist` (`§7.3`) | the deterministic capability filter | **Boolean, asked per tool** — a shortlist is a subset and a choice returns one option, so the provider's own fan-out pattern is the right shape. The capability filter runs **first**; the semantic shortlist narrows what survives it |

**The promotion gate is the phase.** A threshold is the number that decides how much of
a workflow runs without a person. `promotion.evaluate_promotion` refuses unless: volume
per slice (`§12`: *no promover por una media global*), at least 30 labels overall and
30 answers in the proposed action band from the exact decision/model/policy cohort,
100 successful observations and a caller-stated maximum unavailability rate, a
**pinned** version (`§11`), selective accuracy above a floor **the caller states**
(`§24` prints none, so this repository invents none), no wrong decision that would have
acted, and the decision is not `never_autonomous` (`§9`). It reports **every** failing
reason at once. `promote` re-reads the evidence rather than trusting a verdict — F12's
lesson — and needs a person's name. Rollback is selecting the previous version, in one
change (`§24` criterion 12), and needs no verdict because refusing more is always safe.

**v2 (2026-09-30): what the sample certifies, not what it showed.** An external review of
the first `turn.route` verdict — *selective accuracy 1.0* at 0.70 on the 119-question
bootstrap cohort — found four things it could not support, and v2 answers each without
loosening any condition above:

| The finding | What v2 does | Where |
|---|---|---|
| no errors in 65 was reported as 100 % | the caller states `max_error_rate` (**no default**, the `floor` doctrine) and the gate refuses when the **exact one-sided 95 % Clopper–Pearson upper bound** on the error among answers at or above the threshold exceeds it. The refusal names the bound, the count, and how many all-correct answers the limit would take. `summary()` prints *selective accuracy ≥95.5 % (95 % lower bound; 65/65 observed)*, never a bare 1.0 | `bounds.error_upper_bound`, `bounds.n_needed_for_zero_error_bound`, `promotion.evaluate_promotion` |
| the threshold was chosen on the cohort that reported it | the caller states `selection_ids`, the outcomes that chose the threshold (**no default**; an empty set means *fixed a priori*, and the verdict and the row say which). Supplied outcomes that overlap it are refused; read from the store, the cohort **minus** the selection set is judged — and there the selection must be **drawn, not chosen** (the upper tail of the keyed order that a calibration half always is), because the gate itself removes it from judgement and a hand-picked set could remove exactly the wrong answers. The intended selection is a **keyed** split (sha256 of the shadow row id, no seed to re-draw) and **Learn-then-Test** fixed-sequence testing on the calibration half (Angelopoulos et al., arXiv 2110.01052): strictest first, exact binomial p-value, stop at the first failure, take the loosest threshold that passed | `bounds.split_outcomes`, `bounds.select_threshold`, `bounds.ltt_path` |
| JEV 94.1 % vs the rule's 91.6 % was never tested | the exact McNemar test on the questions only one answerer got right. A three-question difference can never be significant: its best case, 3 against 0, has p = 0.25 | `bounds.mcnemar_exact`, `scripts/jev_bootstrap_eval.py --report` |
| coverage was never reported per route | coverage, errors and the error bound per honest route label at the judged threshold, on the test half | `scripts/jev_bootstrap_eval.py --report` |

The arithmetic is exact and pure Python; scipy computes the same bounds and is used only as
the tests' independent oracle, because importing `scipy.stats` costs ~2 s warm and ~15 s
cold on the recorder path. `decision_promotions` records the limit, the bound and its
confidence, the selection mode and the exact selection ids, so an audit recomputes the
split rather than trusting it; rows written before v2 carry NULL bounds and
`threshold_selection = 'unrecorded'`, which is what they are.

Two limits v2 states rather than removes. **The bound assumes independent draws from the
traffic the threshold will face**, and a curated cohort is not that: the bootstrap's 119
questions project to 33 distinct states, and the provider is shown only the projected state
(`§14`). And **each refused call to the gate is a look at the test half** — a threshold
iterated against it until it passes has been fitted to it after all; the row records how
the threshold was selected, not how many times somebody asked.

The historical J2 snapshot had no promotion and no reader. Current code reads
`active_threshold("turn.route")` in `app/cognition/turn_tasks.py` only when
`PLATFORM_JEV_ROUTING` is enabled. A promotion remains inert with routing off; it can affect
the selected route when routing is on, so J2's end-to-end comparison and the active-control
evidence gate must precede enabling that flag. A shadow agreement count does not close them.

### Built at J3: five decisions that each describe a rule already running, and the projector

`DOC 18 §13` J3 is *mejora verificable en Retrieval, Research, Temporal y Memory* —
four benchmark families, and every one needs the key and real traffic. So J3 declares
five decisions and switches none on. What separates that from a table of names is that
**each one describes a rule this platform already runs**, because a policy whose
deterministic fallback does not exist fails open on the day the provider does.

| Decision | The rule it describes | Why it is shaped that way |
|---|---|---|
| `retrieval.passage_support` (`§7.5`) | the grounding gate's own comparison, per passage | **Boolean**, because `§7.5` variant C filters a list the reranker already ordered. The **score kind is required**: the gate was inert for a year comparing an RRF rank artefact against a cosine threshold, where rank-1 scores exactly 0.5 however irrelevant. An unrecognised kind is not support. **Medium risk** — `§7.5` refuses a recall loss bought with cost, and a dropped passage is a missing citation, which `DOC 16 §4` counts as critical |
| `research.deep_read` (`§7.8`) | `research.PRIMARY_CLASSES` and `research.is_stale` | Low risk because it is reversible: `DOC 06 §10` ends a mission on **coverage**, not on a URL count, so skipping a source cannot end one early. Freshness is **computed and never asked** — `§8.1` keeps dates in code |
| `temporal.contradiction_cause` (`§7.9`) | `temporal.contradiction_cause`, split out of `_classify` in this phase | **Four booleans and nothing else.** Splitting the judgement from the two rows made *only what is relevant* expressible, so this decision has nowhere to put a fact's value, subject or owner. Four causes, not `DOC 02 §9`'s five: `TEMPORAL_UPDATE` is the conflation that document warns against, derived out and proved out by exhausting the classifier |
| `experience.deep_reflection` (`§7.10`) | the recovery pattern `extractor.recoveries` reads off a trajectory | Low risk: the extractor is offline (`DOC 04 §5`), so a trajectory skipped costs a candidate experience and no answer. Checked against the extractor over the four trajectory shapes it distinguishes — recovery, retry, dead end, clean turn — so the triage cannot drift from what it gates |
| `context.keep_class` (`§7.13`) | the assembler's own budget outcome | Three classes and **the rule reaches two**. Nothing here can say `irrelevant`, which is a judgement about meaning rather than size, and that gap is the measurable value of the decision. **`must_keep` is not an option at all** — see below |

**System 0's never-drop list is structural, not advisory.** `§7.13` keeps cited
EvidenceRefs, pending contract requirements, active plan constraints, security/owner
context and tool outputs a derivation needs out of the droppable space. Rather than
trusting a model to return `must_keep`, those items never reach the question:
`projection.NEVER_DROP` partitions them out and `must_keep` is absent from the policy.
A model that *can* return it is a model that can also fail to, and the failure drops the
evidence ref the answer cites.

**The state projector is the phase's other half**, and it closes `§24` criterion 10.
Until J3 the projection check was a **blacklist keyed on names** — it refused what
somebody had thought to forbid and let through every key a future caller invents.
`§14` asks for the opposite: *construye sólo la información relevante*. So
`decision_models/projection.py` whitelists each state down to its policy's
`required_features`, and every rule is run twice — on the full state and on the
projection — and must answer the same, which is what keeps the whitelist honest as code
moves.

What survives a whitelist can still be sensitive, and no name-keyed check sees it:
`{"candidate_text": "the api_key= …"}` satisfies every list in `§6`. The values
that survive are therefore scanned with `cognition.experience.content_refusals` — the
detectors that already exist, because two copies of one hazard drift apart on the first
fix — selecting only the two classes `§19` names. A hit **refuses** the decision rather
than redacting it: a silent redaction changes the decision and reports success, and a
credential inside a *required* feature is a defect upstream.

Two things that came out of building it. A PHPP quantity is **not** a privacy hazard, so
the selection matters — refusing *15 kWh/m²a* would break retrieval filtering while
looking careful. And the first version stringified every value, which made
`retrieved_at=1_000_000_000.0` match the phone detector's nine-to-fourteen digits and
refuse `research.deep_read` outright; a projector that refuses every decision carrying a
timestamp is worse than none, and it would have read like a policy bug. `content_refusals`
is a detector for **prose**, and a float is not prose.

`§19`'s *workbook payloads completos* wants a ceiling and neither request contract
declares a maximum from which to derive one, so the projection is **measured** instead
of capped. The fixture sweep's maximum is 198 characters and is pinned in the test;
`BaseDecisionModel.evaluate` also records the actual projected character count per
decision in `DecisionBatch.usage`. A large declared value changes that runtime metric,
but it is not refused by an invented threshold.

For external document text, `JevDecisionModel` appends an untrusted-data instruction to
the provider question based on `untrusted_in(policy)`. The actual `system_one` call is
tested with adversarial passage text. This is prompt framing, not a security boundary;
System 0 retains that responsibility under `§8.4`.

The audit hash is of the **projected** state (`§14`), per decision rather than per batch,
and the shadow store persists that one — two turns differing only in something the
projector removed showed the model the same thing.

**The benchmark families are data now, and four slices moved.** `DOC 18 §11` names
nine — Intent, Agent routing, Tool routing, Retrieval, Evidence, Research, Memory,
Supervisor, Risk — and J0 and J2 had handed the letters out in the order the policies
were written, so `agent.route` was under Retrieval and `tool.shortlist` under Research.
A slice name is a string until a benchmark groups by it, which is why nothing caught it;
grouping by it is `§12`'s *no promover por una media global*. `model.tier` and
`temporal.contradiction_cause` have no family in `§11` at all and say so with an
`unmapped.` prefix rather than borrowing a letter. The three families still unused are
Evidence, Supervisor and Risk — J4, J5 and `§7.12` — which is the check that the mapping
is right rather than merely consistent.

**Nothing in J3 can act, and no production code asks any of the five beyond the offline
triage.** Both asserted,
the second by parsing `app/` for the decision id as a **string literal**: the first
version matched text and reported `temporal.py`, whose own docstring explains why the
classifier was split.
### Built at J4: the semantic evidence layer, and the floor nobody counted

`DOC 18 §7.7` is the most concrete integration in the document — it draws a
five-step pipeline and names the code two of the steps already are:

```
answer → claim segmentation → ref resolution (System 0)
       → value consistency (System 0) → semantic support (System 1)
       → policy: pass | repair | escalate
```

`_CitationScrub` is the ref resolution and `_value_mismatches` is the value
consistency, and `§7.7` is explicit that this *amplía … sin sustituirlos* (extends … without replacing them). **Two
steps were missing**: the segmentation and the policy. `cognition/claims.py` is both.

**The finding is that segmenting exposes a critical floor nobody measured.**
`_value_mismatches` compares a figure against the ref **beside it** — and its own
docstring says the quiet part: *zero here does NOT establish that uncited prose or
arithmetic is correct*. So an answer stating a KPI and citing nothing passes every
citation check the platform has: no bracket for the scrub to reject, no pair for the
reconciler to compare, and the turn reports clean. J4 adds a deterministic proxy for
`DOC 16 §4`'s `fabricated_exact_number` floor, written to `usage` on every turn. It
covers recognized-unit values and a narrow set of explicit unitless assertions; it
does not prove that every numeric claim is detected.

**What counts as a claim is derived from the product's own invariant**, not invented.
*Numbers come from tools, never from prose*, so:

| Kind | What it is | Who may judge it |
|---|---|---|
| `quantitative` | a recognized-unit figure, or a narrow direct unitless assertion such as “La demanda es 23” | **code only.** `DOC 18 §7.6`: *las figuras, fechas, cantidades y fórmulas se verifican en código/tools, no en Jev* (figures, dates, quantities and formulas are verified in code/tools, not in Jev) |
| `unclassified_numeric` | an ordinal or other figure outside that bounded rule | included in the uncited-figure upper bound; never sent to the semantic provider |
| `attributed` | cites a ref and contains no figure | the semantic verifier — and this is its whole population |
| `prose` | neither | nobody; outside the contract, and outside the rate's denominator |

The denominator matters as much as the numerator: a rate over every sentence would
**fall whenever an answer grew chattier**, which is the opposite of a safety metric.
The unitless assertion rule is deliberately narrow to keep list counts such as
*There are 3 options* out of the denominator. Other bare assertions may remain false
negatives and appear only in the uncited-figure upper bound, so this rate is a proxy,
not proof of the entire critical floor.

**`DOC 18 §7.6`'s rule is mechanical, not advisory.**

```
Evidence Ledger     can this claim cite this evidence STRUCTURALLY?
semantic verifier   does this evidence actually SUPPORT it?
```

*Nunca intercambiar ambos papeles* (never swap the two roles). Three locks: `verify` decides its verdict before
any relation exists; `apply_relation` can only **raise** a verdict and never lower
one, so a confident `supports` on an answer with a fabricated citation leaves it
refused; and no claim containing a numeric figure is offered to the decision at all.

Which finding produces which outcome, and each maps to something the platform
already does or demonstrably cannot:

| Finding | Verdict | Why |
|---|---|---|
| a citation resolving to nothing | `repair` | brain already runs a citation-repair round (`citation_repair_original_unknown`), so the machinery exists |
| a quantitative claim citing nothing | `escalate` | repairing it means grounding a number that has no evidence anywhere in the turn — a tool call, which is System 2 by `§0`, not a rewrite |
| `contradicts` from the verifier | `escalate` | J4's contradiction gate |
| `partially_supports` / `unrelated` | `repair` | |

**The decision is the first `high` risk class in the table.** It can be wrong in two
directions and both are expensive: a false `supports` publishes a claim its source
does not make (`DOC 16 §4`'s *unknown citation passed through*), and a false
`contradicts` blocks a correct answer — which J4's own gate names, *sin introducir
falsos bloqueos inaceptables* (without introducing unacceptable false blocks). Its fallback is `claims.default_relation`, which is
**today's assumption written down**: this platform treats a resolved citation as
support. `unsupported_claim_rate` does not measure whether resolved evidence actually
supports its claim; that requires the deferred semantic-provider agreement and
false-support measurement on `S1-E.support`.

**The semantic step runs after the answer, not inside it, and that is a departure
from the diagram.** `§7.7` places it before release. The only place in this
repository holding the answer and its ledger at that moment is inside
`brain.stream_reply`, a ~1 700-line async generator on the path a reader is waiting
on, and a provider call there can cost somebody their answer. `messages.ledger_json`
holds both afterwards, so `claims.verify_recent` runs the same comparison in the
consolidation window. The deterministic `claim_verdict` counter is also recorded
after `events.text(final_text)` and does not withhold the streamed answer. **Inline
verification is an open decision, not an oversight** — and it needs the numbers the
offline pass produces before anybody can price it.


### Built at J5: a second axis, and the section no phase owned

Every policy before this one was gated on **confidence**. `DOC 18 §7.11` gates on
confidence *and* on what the action would do:

```
clear + low-risk  → automatic supervisor action
uncertain         → System 2 supervisor
high-risk         → System 2 / human checkpoint
```

**The risk is the one that caps**, and `DecisionPolicy.risk_class` cannot express it
— that field prices a whole decision, and here the price is **per option**:
`CONTINUE` costs nothing and `ABORT` ends work the owner asked for, inside the same
choice. So `supervisor.INTERVENTION_RISK` prices each of `DOC 11 §3`'s seven, and
`supervisor.band(intervention, action)` is three lines, one per clause, risk first.
A high-risk intervention at confidence 0.999 is still a human checkpoint, because
`§7.11`'s prohibition is about what the action *does*.

**The three interventions that stop a worker are not options.** `§7.11`'s last line
is *nunca permitir que System 1 mate o modifique trabajo irreversible fuera de las
políticas de System 0* (never allow System 1 to kill or modify irreversible work outside System 0 policies), and `supervisor.steerable()` enforces it by **derivation**:
it reads `Directive.stops_the_worker` rather than holding a list, so `PAUSE`, `ABORT`
and `REQUEST_HUMAN` are absent and an eighth intervention would classify itself. The
four that remain are exactly what `DOC 11 §10`'s rules produce — checked from both
sides, because a policy offering an option its fallback can never return is J0's
invented-options mistake.

**This is the first shadow that is not off a path entirely.** `§7.11` puts
micro-supervision at the worker's checkpoint, so it spends a long job's wall time
rather than a reader's. Three things make that affordable: `DOC 11 §2`'s observation
was already a projection — seven items and no transcript, written before `§14` asked
for a projector — a checkpoint is offered every 120 s against a 1 200 s design-search
budget, and the flag is off by default.

### `DOC 18 §7.12`, which `§13` assigns to no phase

J1 takes `§7.1`; J2 `§7.2`–`§7.4`; J3 `§7.5`, `§7.8`–`§7.10`, `§7.13`; J4 `§7.6`–`§7.7`;
J5 `§7.11`. **`§7.12` appears in no row of the phase table**, and its benchmark family
— `S1-I Risk` — was the last of the nine with no policy. It is built here because an
orphaned section is not one that does not matter; it is one nobody comes back to.

Its defining sentence is the whole design:

```
Jev semantic risk ≠ authorization
```

`cognition/risk.py` classifies a call into one of `§7.12`'s five, **read off tables
this platform already keeps** — `brain.writes_workbook`, `brain.WEB_TOOLS`,
`tool_schemas.cost_class`. No new vocabulary and no new judgement. A semantic
estimate may only **raise** a class (`raise_to`); lowering one would turn an estimate
into a permission. And the module offers **no function that authorises anything** —
`confirmation_required` raises on purpose, because ownership, `fs_policy`, plan mode,
the schemas and the write allowlists answer that question and a second opinion next
door is how a caller consults the wrong one.

**One of the five is unreachable and is kept anyway.** No tool can be classified as
`publish_global_knowledge`, because nothing promotes a fact to `approved_global` —
`DOC 02 §10` makes that a person's action and `DOC 18 §9` makes it never autonomous.
It stays in the vocabulary and `unreachable_classes()` reports it, so the day a
promotion tool exists it cannot arrive looking like a read. That is the third
deliberately-unreachable option in this layer, after J3's `irrelevant` and J4's
`contradicts`, and they share a purpose: **the gap between what the rule can say and
what the policy allows is the measurable value of the decision.**

**All nine benchmark families are used as of J5.** The check tracked the phase
boundary through three moves — three unused at J3 (Evidence, Supervisor, Risk), one
fewer at J4, none now — which is what makes the mapping a mapping rather than a
coincidence.


### Built at J6: what GEPA may optimise here, and the two words that trap it

`DOC 18 §18` extends `DOC 05`'s lab from prompts to a `DecisionPolicyBundle`: nine
components, seven Pareto objectives, and one prohibition — *GEPA no puede cambiar
permisos, Evidence Ledger rules ni hard invariants* (GEPA cannot change permissions, Evidence Ledger rules or hard invariants).

F12 already built the lab, so J6 builds **no second one**. `decision_models/bundles.py`
reuses `optimization.Bundle` (identity, lineage, digests-not-text), its store, its
`diff_bundles` and its `dominates` — which J6 made take the objective vector as a
**parameter**, because `§18`'s seven are not `DOC 05 §6`'s ten. What J6 adds is the
three things `§18` needs that the lab does not have: the nine components, that
vector, and a **calibration gate**.

**Two words in `§18` would have inverted the result.**

*`calibration ↑`.* Every calibration metric `§10` lists — Brier, ECE, NLL — is better
when **lower**. An optimiser reading the arrow literally and feeding it ECE would
promote the worst-calibrated bundle while reporting an improvement, and that
particular failure raises the share of the workflow running without a person. `ece`
is on the **minimise** side, and a test would go red if it moved.

*`coverage`.* `DOC 05 §6` means `research_coverage` — how much of a mission's question
set was answered. `§18` means `coverage @ threshold` from `§10` — what share of
decisions clear the auto threshold. Same word, two measurements, both optimised, which
is why the two vectors are kept apart rather than merged.

Every one of the seven resolves to something that already exists —
`CalibrationReport.ece`, `.coverage`, `.false_auto_actions`, `DecisionAnswer.latency_ms`,
the escalation band, the benchmark's task success — and a test resolves them as
attributes. A vector whose metrics nobody can produce is one that gets filled with
zeros on the first run.

**Two of the nine components are where `§18` and the rest of the document disagree**,
and both are resolved in `MUTABILITY` with the reason written down rather than the
conflict edited away:

| Component | Tier | Why |
|---|---|---|
| `state_projector` | optimisable, **one direction only** | `§18` invites GEPA to optimise it; `§19` makes it the privacy boundary. An optimiser is free to *narrow* it — less state is cheaper, faster, lower-risk — and may never widen it, because widening sends an external provider something a policy did not declare. `narrows_only` returns the decision ids that would widen, so a refusal can name them |
| `thresholds` | never automatic | `§18` lists it as optimisable and J2's promotion gate exists because a threshold decides how much runs without a person. Both hold: **GEPA may propose a threshold; only `promotion.promote` may set one** — on labelled evidence, per slice, with a person's name |
| `fallback` | engineering only | `§20`'s chain is what happens when the provider is down. Optimising it against a benchmark where the provider is up would tune the one path whose purpose is never being exercised in the measurement |

**The calibration gate is J6's contribution to the verdict.** `optimization.verdict`
has four refusals and none of them is calibration, because `DOC 05` never had a
confidence to calibrate. J6 requires paired typed reports tagged with the exact
baseline and candidate bundle ids and the same held-out cohort. It derives ECE,
coverage@threshold and false-auto-action deltas from those reports, and refuses
caller-supplied replacements or an incomplete seven-objective vector. Missing
per-slice evaluation is refused rather than treated as a clean no-regression result;
the remaining four aggregate deltas must also be present. A bundle that raises task
success while getting worse-calibrated has bought throughput by automating decisions
it should have escalated, and `§10` is the section that says why that trade is the
expensive one.

**Nothing has been optimised, and nothing can be here.** The gate needs a confidence
distribution and that needs the provider to have answered. J6 is the door, like J2's.

---

## 14b. Tracing

Twelve span names (`DOC 08 §2`), eight `arx.*` attributes (§4), eight shared ids (§3), three
privacy modes (§6). The vocabulary is **closed** in `ai-svc/app/otel.py`: a name outside it is
refused rather than emitted, because a typo'd span is a span nobody queries and it fails silently
for as long as the typo survives.

| Span | Emitted by | Status |
|---|---|---|
| `arx.turn`, `tool.execute`, `evidence.admit` | the agent loop | **built** (F2) |
| `retrieval.search` | retrieval | **built** (F2) |
| `task.execute`, `evidence.verify` | the task recorder | **built** (F2) |
| `cognitive.route`, `planner.decompose` | the shadow comparison | **built** (F3) |
| `research.mission` | — | **declared and still unemitted.** Said *until F6*; F6 shipped the mission engine and did not instrument it, so the name is a claim no code makes |
| `experience.retrieve` | — | **declared and still unemitted.** Said *until F8*. Nothing calls `experience.retrieve` at all, so there is nothing to instrument — the write-only store in §15 is the reason, one level down |
| `agent.invoke` | the task recorder | **superseded, not pending.** Said *until F9*, and F9 answered it differently: there is no agent invocation to wrap, because the agent is a **lookup on the operator** and rides `task.execute` as the `agent` attribute. Same shape as `answer.synthesize` below |
| `answer.synthesize` | — | folded into `arx.turn`; the loop has no separable synthesis step |

**Three of those rows said "unemitted until F<N>" after F<N> had shipped**, which is the
same rot as the closed-phase guard in `tests/test_concepts.py` and is now guarded:
`tests/test_otel.py` refuses a span row that defers to a phase with a section in
`docs/HANDOFF.md`. A document that promises a closed phase will do something is a
document a new session will believe.

**`turn_id` and `task_id` are the join.** Spans on the agent loop are linked by shared id, not by
OTEL parent context — `stream_reply` is a ~1,700-line async generator and wrapping it would mean
re-indenting the answer path. Reconstruction is a query over those two ids, which is what §3 asks
for and what makes a trace joinable to `turn_events` and `cognitive_tasks`.

**A trace is not the Ledger** (`DOC 08 §5`). The trace records what the system did; the Ledger
records what it may claim. They share two ids and nothing else, and the trace must never become a
way to rebuild one.

**The owner is never an attribute value** — only `arx.owner_scope_class`, a stable one-way digest,
so two turns by the same person group in an aggregate without either being identifiable.
## 15. Open design items

Named in the corpus without a shape. These need design, not coding; inventing them by guesswork is
how a contract registry rots. Each is assigned to the phase that needs it.

| Item | Source | Needed by |
|---|---|---|
| Intent taxonomy and complexity scale | `DOC 01 §11`, `DOC 18 §7.1` | router |
| ~~`Evidence Verifier` interface and output type~~ | `DOC 01 §23.7`, `DOC 15`, `DOC 18 §7.6` | **closed** (J4) in `cognition.claims`. The interface is `verify(answer, ledger) -> Verification` and the output type is a verdict from `VERDICTS` — `pass`, `repair`, `escalate` — with the claims and reasons that produced it. `DOC 01 §23.7`'s objection is *no debería ser simplemente otro LLM opinando* ("it should not simply be another LLM giving its opinion"), and it is answered structurally rather than by assertion: the verdict is decided by System 0 **before** any model is asked, and `apply_relation` can only make it worse. A semantic opinion cannot publish anything; it can only refuse. What is still open is **where** it runs — `DOC 18 §7.7` draws it inline before release and J4 runs it after, because the only inline site is inside the streaming answer path |
| ~~`unit_family` enumeration~~ · conversion rules still open | `DOC 01 §6` | **enumeration closed** (F4): eight families in `cognition/concepts.UNIT_FAMILIES`, with ψ `linear_transmittance` and λ `conductivity` deliberately apart despite sharing W/(mK), because adding them yields a plausible wrong answer. No conversion rules yet — nothing converts units today, and inventing a table before a caller is how one drifts from the workbook's own |
| `scope` column type — string, enum or composite | `DOC 01 §26`, `DOC 02 §6` | **tenant isolation depends on it.** The semantic branch enforces owner and project scope for Brain C snapshots; a unified scope type across every temporal store is still open |
| Associative score functional form and weights | `DOC 01 §14` | path retrieval |
| Path-retrieval control defaults and limits | `DOC 01 §15` | path retrieval |
| Knowledge snapshot manifest — storage and lifecycle | `DOC 01 §35` | reproducibility |
| ~~`trigger_signature` and `quality_score` formats~~ | `DOC 04 §7` | **closed** (F8). `trigger_signature` is a sorted, namespaced, **hashed** tuple of facts the platform already emits — an error class of `DOC 04 §14`, a real evidence code, the tool, the intent, the scope — with the readable half kept beside the digest so a retrieval can be debugged without reversing a hash. It carries no content, because a signature travels into logs and spans. `quality_score` is **`None` until an evaluation exists**: `DOC 04 §8` promotes on *improves / neutral / regresses* against a held-out benchmark, so a score invented from a success ratio would stand in for the measurement that decides. It is the mean delta a benchmark produced, written only by `promote` |
| ~~Operator subset per agent~~ | `DOC 03 §6` | **closed** (F9) in `cognition.agents._OWNER`: all 34 assigned, each to exactly one agent or to a named unowned set (the seven pure operators and `SEMANTIC_GRAPH_PATH`, which run in the solver). Once written down, **the agent is a function of the operator** — `agent_for` is a lookup, `CognitiveTask` has carried the operator since F1, and there is no router to get wrong at runtime. `validate()` refuses an operator owned by nobody, owned twice, or owned by an agent whose profile disagrees |
| ~~Experience ranking weights~~ | `DOC 04 §9` | **closed** (F8), by not having any. The document lists eight dimensions and no weights; eight numbers nobody has measured would decide every retrieval while looking like arithmetic. So the two dimensions the document is emphatic about **filter** — the error signature, because `DOC 04 §14` exists to *buscar experiencia por fallo real* ("search experience by actual failure"), and tool availability, because a tip needing an absent tool cannot be followed — the rest **rank by how many facets matched**, and recency breaks the tie |
| ~~`trust_tier` enumeration~~ | `DOC 02 §6`, `DOC 06 §5` | **closed** (F5): it is the **source class**, one of `DOC 06 §5`'s eight, and it is a property of the episode. It is deliberately *not* a score, because `DOC 06 §5` says *jerarquía contextual, no score único* ("contextual hierarchy, not a single score") — the manufacturer is the authority on its own declared dimensions and not on an independent comparison of its own performance. The ranking therefore lives in `temporal._PRECEDENCE`, keyed by claim kind, and `prefers(a, b, claim_kind=…)` returns `None` for two sources of the same class rather than picking one |
| Entity-resolution merge record, approver and undo | `DOC 02 §13` | temporal context — **still open**, and it is what keeps F5's resolution exact-match only. An exact match cannot merge two suppliers by accident; a fuzzy one with no undo can. `ENTITY_RESOLUTION_AMBIGUITY` stays reachable through an explicit argument so the cause is covered before anything can discover it |
| **Evidence lane for a Brain C fact** | `DOC 02 §8`, `DOC 06 §13`, `DOC 15 §10` | `project_context` is merged into `dev` by PR #169 for explicitly recorded project-history facts and is feature-gated off by default. It remains a distinct owner/project-scoped authority; it is not `web`, `corpus`, `supplied_doc` or a workbook lane. Three temporal operators remain blocked: general temporal fact retrieval, contradiction adjudication, and fact-history traversal. |
| Operator subset per agent | `DOC 03 §6` | specialist agents |
| Error → authorised-recovery mapping | `DOC 03 §10` | recovery |
| `trigger_signature` and `quality_score` formats | `DOC 04 §7` | experience |
| Experience ranking weights across its eight dimensions | `DOC 04 §9` | experience |
| ~~Inputs and outputs of the nine LM module contracts~~ | `DOC 05 §2` | **closed** (F12) in `cognition.optimization.MODULES`, and closable only because **seven of the nine are deterministic in this tree today** — F3's planner and solver, F5's contradiction classifier, F6's question plan, F8's extractor and the keyword intent classifier. So the contracts were *read off the implementations* rather than invented. One is a model already (the answer round) and one does not exist (`ClaimExtractor`). Each names its implementation as **data** (`implemented_by`), so a claim pointing at a function nobody wrote goes red |
| ~~Pareto selection rule~~ · tie-breaking still open | `DOC 05 §6`, `DOC 18 §18` | **closed** (F12) by having no weights: `dominates` requires at least as good on all ten objectives and better on one, and `pareto_front` keeps everything nothing dominates. Ten unmeasured weights would decide every promotion while looking like arithmetic. **Tie-breaking between two front members is still open** and is deliberately not invented — it is a judgement about what the product values, not a formula |
| ~~Context assembly budgets~~ | `DOC 09 §9`, `DOC 04 §10` | **closed** (F7), and not the way it looked. The obvious derivation is a fraction of the context window; `token_meter.resolve_context_window` returns **None** on this deployment and says why — no model id in this tree has a window recorded, and *a caller that gets None must show unknown, never substitute a default*. So the anchor is the one memory cost this system has measured: five blocks at `memory.BLOCK_CAP`, which is 1,000 tokens spent on memory in every prompt today. `memories` keeps exactly that; `temporal` the same again; `working` half; `experience` a fifth, smallest because `DOC 04 §10` caps Brain D at one to three tips. A **declared** window is a cap only, so a small model is scaled down and a large one never inflates |
| ~~`CoverageRecord` fields~~ | `DOC 06 §1`, `§10`, `§14` | **closed** (F6): per **question**, one of three states (`met` / `partial` / `missing`, the document's `[✓] [?] [✗]`), with a **mandatory reason** for anything not `met` — a gap the user cannot read is a gap nobody can act on. Completion is *every required question met*; anything else is `partial`, which is terminal and not a failure. A question declares whether it is answered by a **source** or by a **claim**, which is `DOC 06 §10`'s own checklist distinguishing *product discovered* from *property extracted* |
| **Brain D has no promotion path** — *new, measured* | `DOC 04 §8`, `DOC 05 §9` | **The store is write-only in production.** `consolidation` calls `extractor.extract` when a durable turn closes, so candidates are written; `record_evaluation`, `verdict` and `promote` are implemented, tested, and called by **nothing in `app/`**. `RETRIEVABLE` is `{"approved"}`, so `experience.retrieve` can never return a row and the three Brain D operators have no tool for that reason rather than for want of one. Promotion is `DOC 04 §8`'s replay benchmark, which is `DOC 05 §9`'s replay modes — **F12's O3, deferred row F12-2**. This is the flywheel of `DOC 15 §19` open at exactly one link, and `tests/test_concepts.py` pins the measurement so wiring promotion reddens a guard |
| ~~**The context assembler has no caller**~~ — *half closed* | `DOC 09 §9`, `DOC 04 §10` | F7 built `cognition/assembler.py` with four budgets anchored on a measured 1 000 tokens and **nothing imported it**. `cognition/context_shadow.py` is the caller now: it runs after `close_turn` has persisted the turn, assembles what the turn would have had, records it and returns nothing. **What is still open is the injection**, which changes every answer the platform gives and is a phase — and the shadow exists to produce the measurement that phase needs. The three questions it answers, which were *unknown*: how much context per source against the 1 000-token anchor and whether any source drops at that size; whether Brain C has anything to say on a real turn; and **how empty Brain D is as two numbers** — written against retrievable, which is the write-only state dated rather than argued |
| Causal data mart schema and grain | `DOC 07 §2` | causal layer — **still open after F14, and it is the reason the phase stops where it does.** `§2` makes privacy and contractual scope *prerequisites*, and `§13`'s six governance requirements are modelled as a per-cohort declaration with `governance_gaps` rather than guessed at: the platform has no multi-project cohort, no measured airtightness across projects, no certification outcomes and no rework record, so a grain invented now would be a schema for data nobody has. What F14 did instead was make the absence **structural** — a model with governance gaps is not publishable |
| Context assembly budgets — no numbers exist anywhere | `DOC 09 §9`, `DOC 04 §10` | memory |
| `cognitive_edges.relation` closed domain | `DOC 10 §2` | meta graph |
| Supervisor observation-stream schema, `intervention_log` fields | `DOC 11 §2`, `§12` | supervision |
| `Event` and `EvidenceItem` persistence, `semantic_tags`, `time_anchor` | `DOC 12 §2`, `§3` | multimodal |
| ~~State projectors — the privacy boundary of the decision fabric~~ | `DOC 18 §14` | **closed** (J3) in `decision_models/projection.py`, and it was a **blacklist** until then. `§14` says *construye sólo la información relevante* ("build only the relevant information"), which is a whitelist: each state is projected down to its policy's `required_features`, and every rule is run on both the full state and the projection and must answer the same — the property that keeps the whitelist honest rather than hopeful. The value-level half is `§19`'s, and it is the part no name-keyed list can do: the surviving values are scanned with `experience.content_refusals`, selecting only the two classes `§19` names, and a hit **refuses** rather than redacting. External document features are framed in the Jev question and tested at the actual adapter call; the framing is not a security boundary. Per-decision projected character counts are returned in `DecisionBatch.usage`; there is no guessed size cap. `§24` criterion 10 is what asked for this, and the test file is named for it |
| Who labels the microdecision benchmark set — **reviewed against the provider's own documentation, and scoped to each gate** | `DOC 18 §11`, `§13`, `§24` | decision fabric. **The ≥1 000 is the bar for the OFFICIAL benchmark and active control (`§24`), not for J2's exploratory candidate threshold.** The provider's cookbook shows a 0.9 cutoff from **60** labelled filings, but disagreements alone are not a correctness sample: two answerers can agree and still be wrong. `decision_models.shadow.label_candidates()` samples all answered rows, including agreements; `disagreements()` is a separate triage queue. J2 requires 30 labels overall and 30 at or above the proposed threshold for one exact decision/model/policy cohort, plus 100 successful observations and a caller-stated unavailable-rate limit. Its separate `§13` end-to-end success/cost/latency comparison needs no labels. This exploratory gate does not close the ≥1 000-label official benchmark or active-control row |

---

## 16. Adoption rule for external technology

Four strategies, one per dependency (`DOC 00 §6`): adopt the pattern · adapt a module behind an
interface · benchmark before choosing · research only.

A technology is adopted only if it (`DOC 17 §17`) enables a capability that does not exist, improves
a metric on this repository's own benchmark, materially reduces complexity, latency or cost, or
provides a valuable standard without coupling the architecture. Repository popularity is a signal
about an ecosystem, not evidence of technical fit.

Seven decisions are explicitly open until benchmarked (`DOC 13 §11`) — temporal store, graph backend,
memory components, multimodal parser, observability backend, declarative-LM runtime adoption, and
supervisor cadence. They are implementation choices, not architectural doubts.

---

## 17. Non-negotiable safety

From `DOC 15 §18`, plus P7 above:

- no raw secret ingestion;
- no tenant leakage;
- no automatic global promotion of project facts;
- no automatic self-modification;
- no model-generated exact numbers;
- no causal claims derived from computational dependencies;
- no web source promoted to standard authority;
- no direct writes to the original workbook from free-form agent actions;
- every improvement reversible by version;
- durable state carries no authority.

## 18. Semantic graph implementation contract (branch: `codex/phpp-rdf-semantic-kg`)

The full design and storage/query contract is in [semantic-graph.md](semantic-graph.md). This
section records the implementation boundary:

- `ai-svc/app/cognition/ontology/phpp.ttl` is the canonical registry for the current 15 PHPP
  concepts; `concepts.py` is a compatibility adapter. SHACL shapes are in `ontology/shapes.ttl`.
- RDFLib and pySHACL run inside the existing Python service. Compressed N-Quads snapshots and
  SQLite metadata share the configured persistent data volume; no graph service or public
  SPARQL endpoint is added.
- Snapshots contain curated concepts and relations, authorized workbook bindings, or eligible
  Brain C records. They do not copy the formula DAG or corpus text. Typed query names select
  fixed read-only query templates; the caller cannot supply a query string.
- Workbook values remain `file_graph` or `exact_recalc`; Body E criteria remain `corpus`; Brain C
  records use `project_context`. Retrieval associations do not assert factual, causal or
  numerical claims. Brain D procedures remain non-citable.
- `execute_cognitive_plan` adds per-obligation concept and required-lane reporting, then calls
  existing tools through the dispatcher. Optimization requires an explicit change map and
  keeps the exact recalculation contract.
- `PLATFORM_SEMANTIC_GRAPH_ENABLED` defaults to false. No route becomes active by default; licensed
  workbook coverage, shadow comparison and canonical gates remain prerequisites for rollout.
