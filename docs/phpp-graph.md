# The Workbook Brain — formula graph and exact recalculation

Brain A is the uploaded PHPP workbook treated as the model. The platform compiles its formula dependency DAG,
reads its cells, writes design levers into a **copy**, has LibreOffice recalculate that copy headlessly, and
reads the KPIs back exactly. Nothing here estimates: the customer's own formulas produce every number. Brain B —
the corpus and the Body E datasets — is [rag.md](rag.md) and [data.md](data.md); the ISO 52016-1 engine
(`ai-svc/app/engine.py`) is a *different* system, off the answer path: [physics-engine.md](physics-engine.md).
The lane vocabulary (`file_graph`, `exact_recalc`, `derived`) is defined in [architecture.md](architecture.md).

## 1. The verification gate

A recalculated KPI is reported only when the **unmodified** copy reproduces the values Excel itself last cached
in the file. `verified_baseline(source_path, coords)` in `phpp_graph_eval.py` is that gate.

| Element | What it is |
|---|---|
| `_BASELINE_TOL = 0.005` | 0.5 % relative tolerance, scaled by the larger magnitude. Excel and LibreOffice differ in IEEE-754 accumulation order, so an exact `==` would reject healthy files |
| `status: "verified"` | proceed; the recalculated baseline file is kept, so a change's "before" comes from the same pass as its KPIs |
| `status: "unverified"` | **no KPI is reported at all**; the mismatching rows are returned instead |
| `status: "failed"` | the recalculation could not run (`phpp_bridge.RecalcUnavailable`) — the tool refuses rather than substituting an approximation |

The gate is cached on `(path, mtime_ns, size)`, so one recalculation pays for every what-if against that file.
Element-U probes ride it but are not part of it: a U-value rounding must not make a workbook "unverified". KPI
coordinates come from the workbook's own defined names (`_VALIDATION_OUTPUT_RANGES` in `phpp_importer.py`, the
`Output_*` family), never hard-coded.

## 2. The graph library — `ai-svc/phpp-graph/phpp/`

`phpp-graph` is a copied sub-project, not a pip install. **`ai-svc/app/phpp_bridge.py` is the only module under
`ai-svc/app/` that may import `phpp.*`**; it puts the sub-project on `sys.path` and raises `BrainUnavailable` /
`RecalcUnavailable` when the brain or LibreOffice is absent.

| Module | One line | On the app path? |
|---|---|---|
| `extract.py` | semantic extraction — named ranges, labels, validations, sheet knowledge (`KnowledgeModel`) | **yes**, imported by the bridge |
| `graph_engine.py` | OpenXML ingestion and DAG compilation; classifies every cell into the taxonomy | **yes**, imported by the bridge |
| `analysis.py` | the "brain answers": traces, cones, sheet condensation, membership routing | **yes**, imported by the bridge |
| `recalc.py` | LibreOffice headless recalculation plus python-calamine read-back | **yes**, bridge and `app/component_select.py` |
| `validate.py` | per-sheet completeness validation | **yes**, imported by the bridge |
| `compact_graph.py` | the columnar node store and CSR graph behind the `nx.DiGraph` interface | yes, via `graph_engine` / `analysis` |
| `formula_parse.py` | tokenizer-based dependency extraction, named-range resolution, range expansion | yes, via `graph_engine` / `recalc` / `validate` |
| `formula_eval.py` | cached-value formula evaluator, used to verify value-mediated join hops | yes, via `analysis` |
| `config.py` | paths, `Taxonomy`, `KPI_MAP`, `SAFEGUARDS`, diagnostic rules | yes, lazily inside bridge functions |
| `models.py` | Pydantic contracts (`DesignInputs`, `ComplianceReport`, `SheetSchema`, …) | sub-project only |
| `physics.py` | the sub-project's own ISO 13790/52016 monthly recomputation | sub-project only |
| `compliance.py` | a KPI vector against Body E limits | sub-project only |
| `optimizer.py` | its optimisation loop | sub-project only |
| `orchestrator.py` | its supervisor over agents, compliance and the optimizer | sub-project only |
| `agents.py` | its model-agnostic specialist agents | sub-project only |
| `sessions.py` | in-memory optimization-session store | sub-project only |
| `api.py` | its own FastAPI/WebSocket gateway | sub-project only |
| `build.py` | build-time pre-compilation of the reference workbook; `--if-stale` rebuilds only when the manifest disagrees (the canonical gate's compile step) | sub-project only |
| `build_manifest.py` | what `build/` was compiled from — `phpp/` source, workbook, parser and schema digests plus each artefact's sha256 — and whether that still holds | sub-project only |
| `reports.py` | multi-markdown report generator | sub-project only |
| `docs_gen.py` | per-sheet knowledge documentation generator | sub-project only |
| `schema_gen.py` | automated `SheetSchema` generation | sub-project only |
| `change_plan.py` | the original change-plan implementation; `app/change_plan.py` is the port actually used | sub-project only |

`Taxonomy` (`config.py`) classifies every cell structurally (`LEAF_INPUT` / `INTERMEDIATE` / `TARGET_KPI`) and
by role (`CATEGORY_A` mandatory input / `CATEGORY_B` contextual default / `CATEGORY_C` inferred equational
cell). `formula_parse.RANGE_CAP = 40`: a reference wider than 40 cells becomes one **collapsed range node**
(`Sheet!A1:Z99`) — the graph's most consequential property, see §11.

### `compact_graph.py`

The compiled DAG is held as CSR arrays and per-field columns instead of dicts, which is what makes a workbook
of this size fit in a container. The module's own docstring records the reference EN V10.6 cache at 592,804
nodes and 1,422,635 edges, resident in roughly 273 MB after load.

| Surface | Contract |
|---|---|
| `CompactGraph(nx.DiGraph)` | backs `_adj` / `_pred` / `_node` with read-only CSR views, so read-only NetworkX generics still work; `node_ids()` is the shared index-aligned id list |
| `NodeStore.field(coord, key, default)` | one field of one row without materialising the row — replaces `(nodes.get(c) or {}).get(k)`; `field_at(i, coord, key)` is the same for an already-resolved index |
| `NodeStore.column(key, default)` | one whole column, for scans |
| `FieldView.value_at(coord)` / `NodeStore.value_at(coord)` | the single value read the formula evaluator performs millions of times per cold cone |
| `NodeRow` | `model.nodes[coord]` still returns a real `dict`, built lazily and writing through to the columns; node and edge attribute dicts are one shared read-only `MappingProxyType` |

Two families **raise `NotImplementedError` on purpose**: *mutators* (`add_node`, `add_edge`, `remove_*`,
`update`, `clear`), because a compiled workbook is immutable; and *rebuilding generics* (`subgraph`,
`edge_subgraph`, `reverse`, `to_undirected`, `to_directed`), because the view-making ones build a bare graph of
this class and filter its `_node`/`_adj` while the fast methods answer from CSR arrays empty on it — zero nodes
reported, nothing raised. `copy()` is the way out.

## 3. App-side modules

| Module | What it does | Production importers |
|---|---|---|
| `phpp_bridge.py` | the anti-corruption layer; also the LibreOffice circuit breaker (`ENGINE_COOLDOWN_S = 120`), the recalc canary and the temp reaper | `main`, `toolkit`, `phpp_brain`, `phpp_graph_eval`, `phpp_importer`, `phpp_graph_store`, `component_select`, `derivation`, `kpi_breakdown`, `concept_index`, `error_scanner` |
| `phpp_brain.py` | the session cache and query dispatcher; enforces "aggregate, rank, cap" so no raw cone reaches the model | `toolkit`, `brain`, `main`, `jobs_runner`, `cert_review`, `error_scanner`, `phpp_importer`, `harness/*` |
| `phpp_graph_store.py` | cross-turn persistence of the compiled `GraphModel` + `KnowledgeModel` (SQLite rows, gzip blobs under `GRAPHS_DIR` = `data/phpp_graphs/`); also the raw-XML validation extractor openpyxl loses | `phpp_brain`, `main`, `component_select`, `variants`, `resolve_input` |
| `phpp_graph_eval.py` | the exact oracle: copy, write levers, recalculate, read back, verify | `toolkit`, `change_plan`, `design_search`, `jobs_runner`, `main`, `component_select`, `harness/patch_engine` |
| `lever_spec.py` | the lever vocabulary; a leaf contract importing nothing from `app`, validated at import | `phpp_graph_eval` (sole) |
| `resolve_input.py` | resolves a display cell down the mirror → HLOOKUP → variant-column chain to the real write address, and says whether the user may edit it | `kpi_breakdown`, `component_select`, `change_plan`, `phpp_graph_eval` |
| `variants.py` | the `Variants` sheet manifest — the triple-column trap (mirror `E`, lookup `F`, real slots `G..DA`) | `component_select` |
| `component_select.py` | categorical component picks: enumerate the workbook's own certified catalogue and find every cell validated against it | `toolkit`, `phpp_graph_eval` |
| `derivation.py` | `explain_number` — the layered reverse cone with collapsed-table membership | `toolkit` |
| `kpi_breakdown.py` | the whole contributor table behind a KPI in one call, with each row's driving inputs | `toolkit` |
| `energy_balance.py` | the annual heating balance (the Sankey), every flow a cell of the user's file | `main` |
| `criteria_standards.py` | the Body E criteria matrix and EnerPHit component table **as the workbook holds them** | `toolkit` |
| `change_plan.py` | turns an intent ("U ≤ 0.15") into the specific writable cells, since a U-value is not an input | `toolkit`, `phpp_graph_eval` |
| `cert_review.py` | requirement-by-requirement certification-submission review citing real coordinates; never a verdict | `toolkit` |
| `certification_pack.py` | the certifier `.zip` submission pack and the PH pre-check | `main` (lazy, one site) |
| `workbook_writer.py` | surgical OOXML cell writes that preserve the parts they do not touch | `artefact`, `main` |
| `artefact.py` | the deliverable workbook, built by diffing the evaluator's copy | `main` |
| `design_search.py` | the background search for the smallest change set that meets a limit | `jobs_runner`, `toolkit` |
| `error_scanner.py` | 37 error-pattern rules in five categories over a workbook or an Platform Building | `main`, `toolkit` |
| `junction_catalog.py` | the module-junction thermal-bridge library (ψ linear, χ point) | `error_scanner` (lazy, one site) |
| `phpp_export.py` | writes Platform `engine.Building` designs into PHPP 10 templates via the integration map | `main` |
| `phpp_importer.py` | reads a PHPP workbook's INPUT named ranges into an `engine.Building` dict | `error_scanner`, `phpp_graph_eval`, `phpp_export` |

**Modules with no caller under `ai-svc/app/`**, present and tested but unreached by any request:
`phpp_parity.py` (§13) is test-only. `phpp_intelligent_extractor.py` had no importer at all and was deleted on 2026-09-08 (W4.14).

## 4. Sessions, cache and concurrency

| Knob | Default | Where |
|---|---|---|
| `PLATFORM_PHPP_MAX_SESSIONS` | 2 (production sets 1) | `phpp_brain._MAX_SESSIONS`; a session is **evicted before** the next is compiled, so the peak is one session plus the compile's working set |
| in-memory session cache | content-keyed LRU, oldest evicted; concurrent compiles of one content key are deduplicated by an `Event` | `phpp_brain._sessions`, `_inflight` |
| on-disk graph cache | `ai-svc/data/graph_cache/{key}.json.gz`, **newest 8 kept** | `phpp_brain._CACHE_DIR`, `_prune_disk_cache` |
| persisted graph artefacts | `data/phpp_graphs/{key}.json.gz` + `.knowledge.json.gz` | `phpp_graph_store.GRAPHS_DIR` |
| `PLATFORM_RECALC_MAX_CONCURRENCY` | 6 (production sets 1; dev compose keeps its configured value) | `phpp_graph_eval.RECALC_MAX_CONCURRENCY`, a `BoundedSemaphore` |
| default query limit / hard cap | 25 / 50 | `phpp_brain._DEFAULT_LIMIT`, `_HARD_LIMIT` |

Compiling is a background job on the `workbook` lane (`jobs_runner.JOB_GRAPH_COMPILE`, one FIFO worker gated on
the single session slot); `GET /files/graph-status` reports readiness and the job register's verdict. `POST
/jobs` accepts `graph_compile` and `design_search` (`app/job_types.py`).

### IronCalc as a third opinion — measured, and refused (X7.1)

The plan asked for a three-way cross-check: Excel's cache, LibreOffice's recalculation, and a third
engine that is permissive, active and pure Rust. IronCalc 0.8.3 is the only candidate covering PHPP's
function set. Measured 2026-09-09 on the reference 9.73 MB workbook with
`python ai-svc/scripts/spike_ironcalc.py --strip-data-tables`:

| | |
|---|---|
| Loads the reference workbook | **No.** One `dataTable` formula — `Variants!F10:L366` — refuses the whole file |
| With that single `<f>` element stripped | loads in 13.1 s, 234 MB |
| `evaluate()` on the default stack | **kills the process**: `0xC00000FD` STACK_OVERFLOW, no traceback |
| `evaluate()` on a 64 MB stack | 7.06 s, 526 MB peak |
| 42 sheets, 2,268 defined names, 1,993 CSE arrays | all accepted |
| Cell mapping against openpyxl | 99.79 % identical formula text (73.8 % raw — the gap is `@` and parentheses) |
| Agreement over 302,108 formula cells | **92.03 %** |
| Heating demand, `Verification!I36` | IronCalc **0.0**, Excel **80.99** |
| Primary energy, `Verification!I55` | IronCalc **20.36**, Excel **119.42** |
| n50 0.6 → 0.4, the movement `recalc.py` records | **not reproduced** — 0.0 → 0.0, though the write itself propagates to **417** cells |

**And the reason is not that it cannot recalculate.** Writing n50 moves 417 cells across Summer,
Cooling, Heating and Verification, and the written cell reads back 0.4. The KPI stays 0.0 because it
was already 0.0 — which is worth separating, because "the lever did nothing" and "the lever worked and
the KPI is broken" are different verdicts and the first draft of this measurement could not tell them
apart.

Two root causes, both inside the monthly energy balance rather than in some corner of the file:
`Ground!E200` yields `#VALUE!` and carries the ISO 13370 ground term away with it (`Heating!T102`,
then every month of `T113:AE118`); and `Windows!AW23` yields `""` where Excel has 2.63, collapsing the
area-weighted gains through `Windows!V10` and `Areas!Z35`. Both fail **low**, so a building that misses
the criteria would be reported as passing — the one failure shape this platform cannot tolerate.

**Refused.** Not adopted, and not adopted as a cross-check either: an engine that computes the headline
KPI as zero cannot corroborate the engine that computes it as 80.99.

**The transferable finding is not the 92 %.** 278,023 cells agreeing says nothing about the two the
product sells. An aggregate agreement rate is not a safety property, the same way an aggregate recall@6
cannot see a swap (see [rag.md](rag.md) and `tests/test_retrieval_gate.py`). Any future engine
cross-check must assert on the KPIs by name *before* it reports a percentage — which is why the spike
script ends with a lever movement rather than a table.

Two IronCalc properties worth keeping even if it is never revisited: the loader rejects a whole workbook
for one unimplemented feature, and the evaluator aborts the process instead of raising when its
recursion outgrows the stack. Either would be an outage rather than a tool failure.

### Where a cold compile actually spends its time (X7.3)

`phpp_brain` has instrumented five stages since Wave 4 and nothing had put the numbers beside the
plan's premise. Measured 2026-09-09 on the reference 9.73 MB workbook (589,838 nodes), with **both**
caches cold — a run with the on-disk graph cache present reads a file in the `graph` stage and the
whole shape misleads:

| stage | seconds | share |
|---|---:|---:|
| `reading` (the store lookup, not the workbook) | 0.03 | 0.0 % |
| `graph` — `compile_graph` | **55.70** | 39 % |
| `knowledge` — `build_knowledge` | **40.22** | 28 % |
| `validations` | 18.89 | 13 % |
| `saving` — the cross-turn store | **26.70** | 19 % |
| **total** | **141.55** | |

Reproduce with `python ai-svc/scripts/spike_graph_load.py --cold-compile`.

**The calamine question is answered, and the answer is no.** X7.3 asked whether a ~50-line PyO3 shim
over `worksheet_formula()` would pay. Timed separately on the same workbook: `openpyxl.load_workbook`
**8.14 s**, walking every cell for formula strings **3.63 s**, and `openpyxl.formula.Tokenizer` over
the 301,326 formulas it finds (7,910,456 tokens, 4 of them unparseable and skipped) **8.11 s**.

Calamine reads formula *strings*; it does not parse them. So a shim replaces the first two —
**11.77 s of 141.55, or 8.3 %** — and touches neither the Tokenizer nor the ~36 s of the `graph`
stage that is dependency extraction and graph construction. The plan quoted "openpyxl's
`load_workbook` and the Tokenizer phase in the 73 s" as though they were most of it; together they
are 16.25 s, **11.5 %**.

**Where the effort actually belongs**, in order: `graph` (55.7 s, and only a fifth of that is
reading), `knowledge` (40.2 s), `saving` (26.7 s).

**The cache format, measured but not adopted.** Over columnar data shaped like a compiled graph
(300k nodes, 900k edges), gzipped JSON — what the store writes — against `numpy.savez_compressed`:

| format | size | write | read |
|---|---:|---:|---:|
| gzip + JSON | 9.38 MB | 4.33 s | 0.21 s |
| `.npz` | 9.26 MB | **1.02 s** | **0.04 s** |

Same size, 4.25× faster to write and 5.25× to read, and **both preserve `node_ids` order** — which is
the property that matters more than either, because the graph's edges are indices into that list and
a format that reorders is not a faster cache but a corrupt one.

That is a serialisation benchmark on synthetic columns, **not** a measurement of `_save_to_store`,
and the difference is the reason nothing changed here: the store's 26.7 s covers building the payload
as well as writing it, so the 4.25× is an upper bound on the part a format swap could reach. Changing
the on-disk format is a migration with a compatibility question attached; this spike's output is the
number and the recommendation, which is that `saving` is worth attacking and `reading` is not.

## 5. Levers

`ai-svc/app/lever_spec.py` is the one place that says what a design change *is*. It imports nothing from `app`,
and `_validate()` runs at import, so a malformed vocabulary fails the process at start.

| Kind | Write semantics |
|---|---|
| `scalar` | a number into the cell a defined name resolves to |
| `column` | a number into the populated rows of a column range |
| `area_scale` | scale a pair of dimension columns |
| `climate` | a station **name** into a list-validated cell — its own kind, not a scalar, because the class-wide guard forbids a numeric-write lever targeting text |
| `component` | a certified component **name**, written into every slot the workbook validates against that catalogue |
| `u_value` | a **target** U in W/(m²K); the insulation thickness is solved and written, λ unchanged |
| `insulation_lambda` · `insulation_thickness` | λ in W/(mK), a different material at the same thickness · thickness in mm, the same material, more of it |
| `not_an_input` | refuses, and names the lever that does the job (`instead`) |

| Lever | Kind | Target / catalogue |
|---|---|---|
| `n50` | scalar | `Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel` |
| `overhang_depth_m` | column | `Verschattung_Tiefe_Ueberstand` |
| `summer_temp_increase_k` | scalar | `Klima_Temperaturerhoehung_Sommer` |
| `climate_dataset` | climate | `Klima_Standort` (validated at `Climate!D12`) |
| `window_area_scale` | area_scale | `Fenster_Rohbaumasze_Breite`, `Fenster_Rohbaumasze_Hoehe` |
| `wall_u` · `roof_u` · `floor_u` | u_value | roles `wall` / `roof` / `floor` |
| `wall_insulation_lambda` · `roof_…` · `floor_…` | insulation_lambda | same roles |
| `wall_insulation_thickness_mm` · `roof_…` · `floor_…` | insulation_thickness | same roles |
| `glazing_component` | component | `PHPP_Komponenten_Liste_Verglasung` |
| `window_frame_component` | component | `PHPP_Komponenten_Liste_Fensterrahmen` |
| `ventilation_unit_component` | component | `PHPP_Komponenten_Liste_Waermerueckgewinnungsgeraet` |
| `certification_standard` | component | `PHPP_Daten_Zertifizierungstyp`, pinned to `Nachweis_Zertifizierungstyp` |
| `new_build_or_retrofit` | component | `PHPP_Daten_Neubau_Modernisierung`, pinned to `Nachweis_Neubau_Modernisierung` |
| `window_uw` · `glazing_g` | not_an_input | → `glazing_component` |
| `ventilation_hr_efficiency` | not_an_input | → `ventilation_unit_component` |
| `climate_country` | not_an_input | → `climate_dataset` |

**Rules the vocabulary enforces**

- **PHPP does not translate its defined names.** They are German on an English workbook while the sheet names
  are English, so the German table is the *correct* table. **Never add English aliases** — they would match
  nothing and would invite rewriting levers that work.
- **A `scalar` lever whose named range resolves to text is silent corruption, not a bad input.** Such a write is
  accepted, reports `applied`, and returns a *verified* recalculation of an impossible building.
  `TEXT_VALUED_NAMED_RANGES` registers names measured to hold text, and `_validate` refuses any numeric-write
  lever reaching for one at declaration time.
- **A refusal must be constructive.** `not_an_input` must name an `instead` lever that exists, is reachable and
  does not itself refuse, and carries no write targets. Heat-recovery efficiency is an *output*
  (`Output_Effektiver_Waermebereitstellungsgrad`) derived from the certified unit, as Uw is derived from the
  glazing and frame.
- **Described equals executed.** `_ACTION_MUST_NAME` requires a `u_value` action to say `TARGET U`, an
  `insulation_lambda` action to say `λ`, an `insulation_thickness` action to say `mm`.
- **A component lever writes one slot per window type** — every cell the catalogue's dropdown validates (§6).
  Every write reports `write_details`: cell, old value, new value, per lever.
- **`new_build_or_retrofit` needs `confirm_relabel: true`** — re-labelling a new build as a retrofit is a
  certification-pathway claim, not a design change, and the answer must say it happened.
  `certification_standard` changes what the file is *checked against* and moves no KPI; its EnerPHit options are
  blank on a new-build file by PHPP's own formula, which is why the two travel in one change-set.

## 6. Evaluating a change

`evaluate_design` / `evaluate_designs` (`phpp_graph_eval.py`) is the whole what-if path: copy the workbook →
resolve and write the levers with openpyxl → recalculate the copy with LibreOffice → read back with
python-calamine → diff against the verified baseline.

| Report field | Meaning |
|---|---|
| `write_details` · `not_writable` | per lever: cell, before, after · levers the workbook does not express, each with its `action` sentence |
| `extra_coords` / `extra` | caller-chosen coordinates read from the **same** recalculation pass as the KPIs; `before_source` says whether the "before" came from the recalculated baseline or fell back to Excel's cache |
| `blank` vs `unreadable` | a missing extra cell empty before, versus one that had a value and is absent now — LibreOffice writes no readable `#DIV/0!`, so absence is the only evidence a change broke a cell; `unreadable_cells` reports them per sheet for a broken recalculation |
| `partial_write` | a component write that had to leave a slot alone: slots written, slots skipped, and the note that the measurement covers the written slots only |
| `element_u` · `verdicts` | assembly U-values before and after · per-standard pass/fail rows built from `criteria_standards.required_coords()` — both read from the **recalculated copy** |

**Per-slot diagnosis.** On some workbooks one slot breaks the model for any value — KPIs go unreadable and a
primary-energy figure "improves" absurdly. `_rescue_broken_variant` diagnoses the write slot by slot in
parallel, records the culprit **per file and per value** (`_BREAKING_SLOTS`, keyed on path + mtime + size +
catalogue + value) and re-measures without it; `breaking_snapshot` / `seed_breaking` carry that memory into pool
workers.

## 7. Tools built on Brain A

The catalogue belongs to [ai-agent.md](ai-agent.md); these read or write the workbook.

| Tool | One line |
|---|---|
| `read_file` | brief on the loaded workbook: KPI values, sheet structure, size, structural integrity |
| `explain_number` | walk the formula graph backwards from one cell or KPI to its input cells |
| `kpi_breakdown` | the whole contributor table behind a KPI in one call, with each row's driving inputs |
| `find_levers` | the input cells in *this* file that can move a given KPI |
| `trace_impact` | forward through the graph: which KPIs and sheets an input reaches |
| `find_cells` · `locate_concept` | filter cells structurally (sheet, taxonomy, label, named range, value presence) · turn a word into coordinates, ranked so writable cells come first |
| `inspect_thermal_bridges` | read the Areas-sheet PSI schedule as row-scoped groups; each populated field carries its coordinate, unit and evidence ref |
| `audit_file` | circular references, crashed cells, unresolved names, rule violations |
| `change_plan` | map an intent onto the real writable cells and the steps to reach it |
| `list_component_options` | the component choices a cell legally accepts, and the catalogue they come from |
| `evaluate_change` | one change-set: copy, write, recalculate, read back exact KPIs |
| `sweep_changes` | several change-sets, each on its own copy, all against one verification gate, ranked |
| `check_compliance` | KPI values against a standard's criteria, with margins and the binding constraint |
| `review_certification_submission` | requirement by requirement, is the certifier's evidence in the workbook |
| `compare_files` | cell-by-cell diff of two workbooks this conversation is grounded in |
| `anchor_quantity` | resolve a quantity in the file **and** retrieve how the standard defines it |
| `search_design` | start the background search for the smallest change set that meets a limit |

Six more sit behind the default-on harness flags: `search_nodes`, `trace_cell`, `get_node_neighbors` (paged
graph reads), `query_passivhaus_metric` (H_tr = U·A, Q = U·A·ΔT), `get_thermal_bridge_data` (the junction
catalogue) and `propose_change`.

## 8. Compliance — the workbook's own criteria

`ai-svc/app/criteria_standards.py` knows *which cells* PHPP's criteria live in and *how* PHPP's own selection,
masking and rounding rules combine them; every number comes from a caller-supplied coordinate→value map. **No
Body E figure is a Python literal in that module.**

| `check_compliance` standard | Reads |
|---|---|
| `file` | the active limit column `K` beside each KPI — whichever standard `Verification!T11` selects |
| `passive_house` | columns `AM` / `AN`, regardless of `T11` |
| `enerphit` | columns `AO` / `AP` — the energy-demand method, heating demand included |
| `enerphit_component` | the same columns plus the building-component block, with **no** heating-demand or heating-load criterion |
| `body_e_low_energy_building` | columns `AQ` / `AR` |

The criteria tools are offered for localized PHPP 10.6 workbooks as well as
English ones. Metadata is used to block an explicitly incompatible PHPP version,
but language alone is not a refusal: the workbook's `Verification` anchors are
checked before a compliance verdict is produced. A localized file with the same
structural layout can therefore be measured safely; a file whose anchors do not
match receives `UNSUPPORTED_LAYOUT` instead of a guessed result. A workbook with
no stored template metadata keeps the historical `standard="file"` path, while
explicit standards still require structural validation.

### The EnerPHit cell map

Verified against `ai-svc/app/criteria_standards.py` and `ai-svc/tests/fixtures/enerphit-cells.json`.

| Cell | Defined name | Meaning |
|---|---|---|
| `Verification!T11` | `Nachweis_Zertifizierungstyp` | the standard selector, list-validated from `PHPP_Daten_Zertifizierungstyp` |
| `Verification!T9` | `Nachweis_Neubau_Modernisierung` | new build / retrofit, from `PHPP_Daten_Neubau_Modernisierung` |
| `Verification!AC11` · `AD11` | — | `=VALUE(LEFT(T11,1))` — 1 PH, 2 EnerPHit, 3 LEB, 4 Other · `=VALUE(LEFT(T11,2))` — 10 / 21 / 22 / 30 / 40 |
| `Verification!AA18` · `AC9` | — | `=AD11=21`, the component-method flag · `=VALUE(LEFT(T9,1))`, 1 = new build |
| `Verification!T10` · `E59` | — | the selector's label `"Planned energy standard"` and the `"EnerPHit …"` section header — the two cells `check_layout` value-verifies before any number is trusted |
| `Climate!D13` | — | `"<index>: <name>"`, the climate zone; **computed**, never chosen |

**The criteria matrix — rows 36–56.** KPI value `I{r}`, active limit `K{r}`, active alternative `L{r}`. Rows: 36
heating demand, 37 heating load, 39 cooling & dehumidification demand, 40 overheating frequency, 41
excess-humidity frequency, 43 n50, 53 PE demand, 55 PER demand. Each standard owns a criterion/alternative
**column pair** in `AL:AT` indexed by `AC11` — Passive House `AM`/`AN`, EnerPHit `AO`/`AP`, Body E Low Energy
Building `AQ`/`AR`, Other `AS`/`AT` — with `Z{r} = INDEX(AL{r}:AT{r},1,$AC$11*2)` selecting the active limit and
`K{r} = IF(ISNUMBER(Z{r}),ROUND(Z{r},d),Z{r})` rounding it. Row 36's EnerPHit cell is **zone-indexed** (`AO36 =
IF(AG36,"-",INDEX($AV$36:$BB$36,1,VALUE(LEFT(Climate!D13,1))))`), so `AV36..BB36` (zones 1–7) are read directly
— `AG36 = AD11=21` masks `AO36` to `"-"` under the component method. Row 55's PER limits are read per class, not
through the class-selected `AO55`/`AM55`: `AY55`/`AZ55`/`BA55` EnerPHit, `AV55`/`AW55`/`AX55` Passive House.

**The EnerPHit component-method block — rows 61–78**, gated by `Verification!AA18`. Value `I{r}`, zone-resolved
limit `Z{r} = INDEX(AM{r}:AS{r},1,zone)`, displayed limit `K{r}`.

| Row | Criterion | Compare |
|---|---|---|
| 61 · 62 · 63 | envelope to exterior air (U) · envelope towards ground (heat loss) · wall with interior insulation to exterior air (U) | ≤ |
| 64–66 · 67–69 | envelope to temperature zones X/Y/Z (U) · wall with interior insulation to zones X/Y/Z (U) | ≤ |
| 70 · 71 | flat roof (SRI) · inclined and vertical external surface (SRI) | ≥ |
| **72** | **Windows/Entrance doors (U<sub>W/D,installed</sub>) — the mean installed U of windows *and* entrance doors** | ≤ |
| 73 · 74 | windows installed, inclined ≤ 60° · horizontal ≤ 30° | ≤ |
| 75 · 76 | glazing (g-value) · glazing/sun protection (max. solar load) | ≥ · ≤ |
| 77 · 78 | ventilation: effective heat-recovery efficiency · humidity-recovery efficiency | ≥ |

**The limit that must come from the recalculated copy.** The EnerPHit primary-energy criterion is `AO53 =
IF(AA15, IF(AE16,AG53,BL53) + MAX((I36-15)*1.2,0) + IF(AB30, MAX(I39-MAX(AM39:AN39),0), 0), "-")` — a function
of `I36` (heating demand) and `I39` (cooling demand); the PER alternative `AP55` reads `$I$55`. After a what-if
those limits belong to the **variant**, so `evaluate_change`/`sweep_changes` read `required_coords()` out of the
same recalculated copy the KPIs came from.

**Exactness and the one fallback.** `cooling_demand`, `primary_energy` and `per_demand` are selector-dependent
through `Verification!Z43`; `exactness_predicate` states the rule — exact iff `Z43 == AO43`, or `NOT AB30` (no
mechanical cooling) **and** `AE16` (the standard, not project-specific, PE/PER criterion) — otherwise the row is
`limit_exactness: "selector_dependent"` with its reason, never `limit_source: "workbook"`. Zones 6–7 carry a
`zone_dependent` caveat on the component rows, whose path-3/path-4 gates this module does not chase. On the
`file` path only, where the workbook states no limit beside a KPI, `ai-svc/app/toolkit.py` substitutes a Passive
House Classic constant from `_PH_CRITERIA`; those rows are labelled `limit_source: "body_e_constant"` and
`limit_exactness: "not_from_workbook"` and carry no `limit_cell`. Either way, a limit printed by a file tool is
never a citation for that limit — only the corpus can cite the standard. Verdicts use PHPP's own rounded
comparison (`judge`: `ROUND(I,d) ≤/≥ ROUND(K,d)`), one rule on every path.

**Every row's figures are citable refs, and each row names them** (`ref_ids`). A workbook limit is a `cell` ref
at its own criteria cell (`limit_source: "workbook"` on the ref); a Body E constant is a `record` ref
(`"platform Body E Classic fallback limits"`, `limit_source: "body_e_constant"`, `limit_exactness: "not_from_workbook"`)
and never a cell — `evidence.cell_ref` and `record_ref` refuse the crossed shapes. A judged row's margin is a
`computed` ref over exactly its limit and value (`toolkit._margin_refs`), and a failing row also publishes
`beyond_limit`, the same distance as a positive figure — read_file's `kpi_value_above_limit` shape. Limit and
margin labels name the standard (`"per_demand passive_house limit"`), because a computed ref's id is not seeded
by its inputs. The render prints each id beside its figure. Measured cause (live agent eval, 2026-09-30):
C2/C5/C7 were withheld as `integrity_fallback` for citing a limit that had no ref of its own.
`material_claims.descriptor_for_ref` publishes a `body_e_constant` ref as the platform's constant — never as a
workbook value and never as the standard — and refuses a ref whose kind cannot carry the provenance it claims.

## 9. Deliverables

**`workbook_writer.py` — the surgical writer.** An `.xlsx` is a zip of XML parts, so changing N cells means
rewriting only the `xl/worksheets/sheetK.xml` parts that hold them plus one attribute on `xl/workbook.xml`, and
copying every other part byte for byte at its original compression and order (`parts_copied` / `parts_total` per
build). It drops `xl/calcChain.xml` and its content-type override, which Excel rebuilds, and sets
`fullCalcOnLoad="1"` — only inputs are ever written, so the reader's application computes the rest. It **refuses
a formula cell** unless the caller says so in as many words, and **refuses a merged range's continuation cell**,
naming the anchor: OOXML keeps content only in a merged range's top-left cell, so a value written elsewhere is
on disk and absent from the building. **The evaluator's copy is not deliverable** — its openpyxl round trip
drops charts, drawings, print settings and media, so there are two write paths on purpose.

**`artefact.py` — the diff.** It does not re-resolve levers; it diffs the original against the evaluator's
recalculated copy, so the deliverable cannot drift from the measurement. Formula cells are excluded from the
diff (belt) and refused by the writer (braces). A **materiality filter** (`_same`) discards round-trip noise —
`'' → None`, floats differing in the seventeenth significant digit — at `rel_tol=1e-9`, with booleans compared
before the equality shortcut so a `True` written over a `0` survives; `MAX_CHANGED_CELLS = 500` refuses a diff
that has found something other than the platform's own writes. Builds are serialised by
`PLATFORM_ARTEFACT_MAX_CONCURRENCY` (default 1, blocking) under `PLATFORM_ARTEFACT_TIMEOUT_S` (default 300) and happen
**only from a verified recalculation** — a file is a stronger claim than a number. Served owner-scoped by `POST
/files/{file_id}/artefact` and `GET /files/{file_id}/download`.

## 10. Design search

`ai-svc/app/design_search.py` answers "what should I change", and it is a **job**, not a tool call: one exact
evaluation is measured at 30–56 s against a 600 s turn deadline, so it runs on the `workbook` lane.

**Two tiers run.** A per-file first-order surface proposes — each surviving lever measured once on *this* file
at a probe step, giving `dKPI/dlever` for *this* building — and the exact recalculation disposes. **A surrogate
number is never reported**: the surface only decides what to measure; every number a human sees came from
LibreOffice behind `verified_baseline`.

**Probes are deltas on the workbook's own value**, never absolutes. `PROBE_DELTAS` holds `+50 mm` insulation,
`−0.1 h⁻¹` n50, `+0.3 m` overhang, `−0.05` window-area scale; `PROBE_FLOOR` clamps each to a physical minimum
and records the clamp. Absolutes would write a negative air change rate and remove 125 mm from a 175 mm wall.

**A baseline is a value or a reason.** `Baseline` carries either the lever's current value or the sentence
explaining why there is none, and the reason reaches the reader. A lever the workbook holds at two different
values — two wall assemblies — is **pruned and says so**: the writer writes one absolute into every row, so a
"+50 mm" probe on a 175/300 pair would thin the 300 by 75.

**`EXCLUDED`** names four writable levers the search will not touch: `certification_standard` and
`new_build_or_retrofit` (relabelling is not meeting a standard), `climate_dataset` and `summer_temp_increase_k`
(assumptions, not things anyone builds). Of the envelope's three levers it uses **thickness**, what a builder
prices.

**The graph pruner is defined and deliberately unwired.** `_reaches` would ask `collapsed_table_impact` whether
a lever reaches the KPI, but the compiled graph carries no cell-to-collapsed-range membership edges (§11), so a
`False` is not evidence of no influence: `grep -rn "_reaches(" ai-svc/app/` finds its own `def` and no call
site. `PLATFORM_SEARCH_MAX_SECONDS` (default 1200) is checked **between** calls; the search then stops and reports
what it measured.

## 11. Graph design note — the missing membership edges

`has_path("U-values!R55", "Verification!I36")` is `False` on the compiled graph, and that is a **decision, not
an omission**. Materialising cell-to-collapsed-range membership edges would multiply the edge count several
times over, and the great majority of the edges it added would be true. That is precisely the problem: almost
all of them land on the reference catalogues, so the graph would assert that a building's heating demand
depends on every climate cell in the workbook — true, unfalsifiable and useless. The heating cone would grow by
more than an order of magnitude, at which point heating demand and peak load become indistinguishable and four
different questions collapse into one answer. **A dependency edge earns its place by discriminating, not by
being true.** What the platform does instead is in §10: `derivation.derive` opens the collapsed tables it can
under a member gate and tags each admitted node, so a claim is made about the node it is made about.

`derivation.py` handles the consequence during traversal instead: `explain_number` opens a collapsed range to
its member cells under the graph brain's own gate (`analysis.MEMBERSHIP_MAX_MEMBERS_PER_RANGE = 600`) and tags
every admitted node `via: "table"` with `via_range` naming the range it came through. Anything reached from such
a member by real formula edges inherits the tag; a node reachable by real formula edges is never downgraded; and
**no mediated edge is added to `edges`**. Exact and mediated stories get separate per-layer budgets (`_LAYER_CAP
= 24`, `_TABLE_LAYER_CAP = 12`, under `_NODE_CAP = 300`, `_DEFAULT_DEPTH = 6`).

## 12. LibreOffice

| Fact | Where |
|---|---|
| binary | `PLATFORM_PHPP_SOFFICE_BIN` (default `soffice`), resolved once in `phpp-graph/phpp/recalc._soffice_bin`; `phpp_bridge.soffice_available` asks that same function rather than re-deriving it |
| invocation | `soffice --headless --convert-to xlsx`, with `-env:UserInstallation` pointing at a throwaway profile |
| forced recalculation | that profile sets `OOXMLRecalcMode` and `ODFRecalcMode` to 0 ("always"). Without it LibreOffice trusts Excel's cached values and writes them straight back out — and for a workbook whose cache openpyxl has stripped, every formula cell converts to 0 |
| read-back | python-calamine, because openpyxl rejects LibreOffice's chart XML |
| timeout · reaping | `recalc_with_libreoffice(..., timeout=600)`; throwaway profiles and output dirs are reaped by owner PID and age, `_REAP_AGE_S = 6 * 3600` |
| concurrency | `PLATFORM_RECALC_MAX_CONCURRENCY`, a `BoundedSemaphore` (default 6, deployed 1) |
| circuit breaker | one abort-class failure opens it (`ENGINE_COOLDOWN_S = 120`); the next call after the cooldown is a probe. `recalc_canary()` proves the engine *works* by recalculating a two-cell workbook and checking the arithmetic |

What-if sweeps also write up to three variants in a bounded process pool using the same
`PLATFORM_RECALC_MAX_CONCURRENCY` ceiling. Production runs one LibreOffice recalculation at a time
to protect the 6 GiB backend limit. The loop prices a sweep from its actual variant count and
refuses it before dispatch when the remaining turn budget cannot contain it. If a worker dies, the sweep keeps one
failed row per affected variant instead of discarding the whole call. The
operational failure is classified as `RECALC_PROCESS_FAILED`,
`TEMP_STORAGE_EXHAUSTED`, or `LIBREOFFICE_BUSY`; these describe the runtime,
not the workbook. Workbook findings remain `RECALC_UNVERIFIED` or
`BROKEN_WRITE_SLOT`. Check the conversation trajectory and `/ops/turns` for
the tool name, code and variant before retrying a failed sweep.

## 13. Import into the physics model

Four modules bridge a PHPP workbook into the ISO 52016-1 engine's `Building` model, a separate lane from
everything above. `phpp_importer.py` reads a `.xlsx`/`.xlsm`, extracts the INPUT named ranges and maps them to
an `engine.Building` dict — it also owns `_VALIDATION_OUTPUT_RANGES`, the `Output_*` map the exact lane resolves
its KPI coordinates through. `phpp_bridge.py` is the anti-corruption layer over the graph and the recalculation.
`phpp_parity.py` is a tiered comparator between recalculated `Output_*` values and `engine.calculate()`, never
collapsed to a single ±0.1 % claim, with no production caller. `phpp_intelligent_extractor.py` was a
version-agnostic structural extractor with no caller at all, deleted 2026-09-08 (W4.14). See [physics-engine.md](physics-engine.md).

## 14. Where to change things

| Task | Do this |
|---|---|
| **Add a lever** | add the entry to `LEVER_SPECS` in `ai-svc/app/lever_spec.py`; `_validate()` refuses it at import unless the action describes what its `kind` writes and it names a catalogue (`component`), a defined name (`scalar`/`column`/`area_scale`/`climate`) or a known role (`u_value`/`insulation_*`). Then add or reuse the write branch in `_apply_changes` in `ai-svc/app/phpp_graph_eval.py` — the dispatch's final `else` is the *scalar* path, so an unhandled kind is silently written as a number. A new `LeverKind` without its branch is caught by `ai-svc/tests/test_lever_spec.py`. |
| **Add a standard** | extend `_STANDARD_COLUMNS` (the criterion/alternative column pair), `_STANDARD_NAME_BY_INDEX` and `STANDARDS` in `ai-svc/app/criteria_standards.py`; add any new coordinates to `required_coords()` so both the cached-graph read and the recalculated read fetch them; extend the `standard` enum in `ai-svc/app/tool_schemas.py` and the dispatch in `ai-svc/app/toolkit.py`. If the new limits are selector-dependent they belong in `_PATH1_CRITERIA` and must carry `exactness_predicate`'s verdict. Never add a Body E figure as a Python literal. |
| **Change the materiality filter** | `_same` and `MAX_CHANGED_CELLS` in `ai-svc/app/artefact.py`. Loosening `rel_tol` risks dropping a real change; tightening it re-admits the openpyxl round-trip noise. |
| **Tune the caps** | sessions and disk cache: `_MAX_SESSIONS`, `_prune_disk_cache` in `ai-svc/app/phpp_brain.py`. Recalc parallelism: `PLATFORM_RECALC_MAX_CONCURRENCY`. Derivation breadth: `_LAYER_CAP`, `_TABLE_LAYER_CAP`, `_NODE_CAP` in `ai-svc/app/derivation.py`. Search clock: `PLATFORM_SEARCH_MAX_SECONDS`. Artefact builds: `PLATFORM_ARTEFACT_MAX_CONCURRENCY`, `PLATFORM_ARTEFACT_TIMEOUT_S`. Model payload budgets live with the agent loop — see [ai-agent.md](ai-agent.md). |
| **Change what a tool returns** | the executor in `ai-svc/app/toolkit.py`, its schema in `ai-svc/app/tool_schemas.py` and its spec in `ai-svc/app/tool_specs/` must move together; `ai-svc/tests/test_wave2_wiring.py` asserts all three agree. |
