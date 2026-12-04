# RDF semantic graph for Passive House Copilot

**Status:** merged into `dev` by PR #169 at `849e991c2190758ca59914e6e6b63645ff79e090`.
`PLATFORM_SEMANTIC_GRAPH_ENABLED` defaults to `false`, so the new tools are not in the default serving
catalogue. This document describes code present in `dev`; it does not claim production rollout or
that the licensed-workbook and shadow-comparison gates have passed.

## Purpose and authority boundary

The RDF layer supplies a versioned semantic vocabulary and a scoped index across selected
authoritative records. It helps the platform resolve concepts, navigate retrieval associations,
and find recorded project context. It complements the workbook formula graph, recalculation,
Body E corpus, structured reference data, uploaded documents and the Evidence Ledger. It does not
replace them.

The Evidence Ledger remains the only authority for citable claims. An RDF relation is not evidence
of a value, criterion, causal effect or source agreement. A model proposal does not become a fact
by being written to RDF. Brain D procedures can guide tool choice but never become factual
citations.

## Canonical ontology

- Namespace: `https://example.com/ontology/phpp/`.
- Canonical file: `ai-svc/app/cognition/ontology/phpp.ttl`.
- Constraints: `ai-svc/app/cognition/ontology/shapes.ttl`.
- Runtime adapter and SHACL validation: `ai-svc/app/cognition/ontology_runtime.py`.
- Compatibility API for existing callers: `ai-svc/app/cognition/concepts.py`.

The Turtle vocabulary owns the current 15 concept identities, canonical labels, concept types,
unit families, display units, English/German workbook aliases, corpus terms, Spanish user terms,
PHPP named ranges and directed retrieval associations. Workbook language and user language remain
separate fields. The Python adapter presents the existing `Concept` API without maintaining a
second hand-authored registry.

An association states its direction and retrieval purpose. It may widen a search query through
the existing concept resolution path; it does not assert that one concept causes another or that
either concept is present in a particular workbook. Unit-family membership is not a conversion
rule.

## Runtime and persistence

`ai-svc/app/cognition/semantic_graph.py` uses RDFLib `Dataset` and SPARQL internally, with pySHACL
validation before a snapshot is accepted. It stores compressed N-Quads snapshots under
`<configured database directory>/semantic_graphs/` and snapshot metadata in SQLite. Metadata
records owner/project scope, source identity and hash, ontology and mapping versions, graph hash,
validation result and snapshot path. The configured database volume is the persistence boundary;
no extra graph service is deployed.

The graph materializes only:

1. Curated concept metadata and directed associations.
2. Authorized workbook bindings, keyed by the exact workbook content hash.
3. Explicit Brain C project-history records that meet the source and provenance requirements.

It does not duplicate the large PHPP formula DAG, complete corpus chunks, or arbitrary user text.
Those remain in their existing stores and are retrieved through their existing paths.

The query API accepts only `concept_profile`, `related_concepts`, `binding_status` and
`project_context`. Each name selects a prebuilt read-only query. There is no public SPARQL endpoint,
no caller-supplied query string, and no model-provided owner, project, file hash or source path.
Owner and project scope come from the authenticated request context. Workbook scope comes from the
selected file and the server-recorded hash.

## Source bindings and lanes

| Source | Materialized data | Authority retained |
|---|---|---|
| Brain A / workbook | Reviewed concept-to-cell or named-range bindings for a workbook hash | Workbook reads remain `file_graph`; verified what-if values remain `exact_recalc` |
| Brain B / Body E corpus | No corpus text or mutable chunk IDs copied into RDF; concept terms guide a fresh corpus retrieval | `corpus` passage refs remain the citation authority |
| Brain C / project history | Explicit project records with owner, project, author, source episode, approval state and valid/recorded times | `project_context`, isolated to that owner and project |
| User-supplied documents | Not copied into the shared graph | Existing `supplied_doc` lane and owner rules |
| Web research | Not promoted into project facts or Body E authority by RDF | `web` refs cite the primary retrieved source |
| Brain D / approved experience | No facts asserted by procedural guidance | No factual evidence lane |

Lexical ConceptIndex matches are proposals. The binding store refuses `BY_INDEX`; authorized
bindings use a declared named range, a reviewed ConceptIndex match with reviewer identity, or an
operator-produced resolution. Binding records are validated for concept identity, workbook hash,
coordinate, method, confidence and reviewer/named-range requirements. Missing or ambiguous
bindings cause a refusal or incomplete plan, never a guessed coordinate.

Brain C snapshots include only `RECORDS_*` facts for the authenticated owner and project. Rejected
facts are excluded. Carried evidence is rechecked for matching owner, project, dataset, author,
approval state, source episode and temporal provenance. This prevents an old citation from
surviving a scope or approval change.

## Planner, execution and answer path

`planner.py` declares the obligations for an intent; each obligation has its own concept and
allowed lane. `solver.py` chooses a supported operator and produces a validated logical form.
`runner.py` executes each step through the existing `toolkit.dispatch`, stops on the first error,
deduplicates identical calls, retains original evidence references and reports unmet obligations.
Each returned step identifies its requirement, concept, tool and required evidence lanes.

The routed intents cover explanation, compliance comparison, cross-source retrieval, project
history and optimization. The `project_context` intent reads recorded Brain C decisions without
requiring a workbook and cites only the project-context lane. A compliance plan treats the workbook
value/verdict and Body E criterion as separate obligations and separate authorities. Optimization
requires a non-empty explicit `changes` map;
the result can claim a new KPI only through the existing verified LibreOffice recalculation tool.
The response reports partial completion when a required source fails. Research remains on the
existing web workflow until independent-source corroboration is represented and verified in the
plan contract.

The tool is available to the authenticated chat surface only when
`PLATFORM_SEMANTIC_GRAPH_ENABLED=true`. The setting defaults to `false`. The current unauthenticated
MCP transport deliberately does not advertise either scoped semantic tool.

## Validation and rollout

Automated coverage includes ontology parsing and SHACL validation, adapter round-trip, authorized
binding rules, compressed snapshots, owner/project isolation, typed-query allowlisting, evidence
lane parity, Brain C provenance, planner/solver contracts and feature-gated tool wiring.

Before enabling in a shared `dev` deployment:

1. Run the complete fast suite and the canonical gate with every licensed workbook mounted.
2. Measure concept-binding coverage for each supported workbook profile. Every declared required
   anchor must resolve or be reported unavailable; ambiguous matches stay unresolved.
3. Run the cognitive route in shadow and compare it with current answers and gold responses.
4. Measure RDF build, load and query latency and snapshot growth under the service's existing
   resource budget. The formula DAG must not be copied into RDF.
5. Review exact-number, lane, owner-isolation, Brain D exclusion, source citation and abstention
   gates before setting the flag in `dev`.

The feature is merged into `dev` but remains disabled by default. It has no production rollout,
public SPARQL surface, causal inference, or universal connector for arbitrary databases and file
formats.

## Known limits and next work

- The ontology currently covers the curated 15 PHPP concepts, not the whole workbook vocabulary.
- Workbook binding coverage has not yet been measured against all licensed profiles in the release
  environment. Local unit tests do not establish production workbook coverage.
- Snapshot retention, cleanup policy and operational size/latency limits need measured service
  data before they are tuned.
- The cognitive route consumes existing tools. It does not yet infer new facts, automatically
  promote relations, or perform causal reasoning.
- The current project-context query supports explicit Brain C history. General bitemporal fact
  retrieval, contradiction presentation and independent web-source corroboration remain separate
  follow-up work.
