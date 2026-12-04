/**
 * Wire types for the Passive House Copilot backend contract.
 * Derived verbatim from ai-svc/app/events.py and ai-svc/app/evidence.py.
 * Do not add speculative fields — every field here is in the backend contract.
 */

// ── Source lanes ──────────────────────────────────────────────────────────────
export type Lane =
  | "file_graph"
  | "exact_recalc"
  | "corpus"
  | "reference_data"
  | "derived"
  | "supplied_doc"
  | "web"
  | "causal_analysis"
  | "project_context";

export type WebMode = "off" | "search" | "research";

// Server-owned observation + immutable human approval. Model prose is never a receipt.
export interface KnowledgeSaveReceipt {
  source_id: string;
  chunk_id: string;
  status: string;
  scope: "owner" | "project" | "global";
  content_hash: string;
  verification: "persisted";
  created: boolean;
  replayed: boolean;
}

export interface KnowledgeSaveIntent {
  intent_id: string;
  intent_version: string;
  observation_id: string;
  state: "pending" | "confirmed" | "cancelled" | "expired" | "revoked";
  scope: "owner" | "project" | "global";
  project_id: string | null;
  url: string;
  title: string;
  text: string;
  content_hash: string;
  retrieved_at: string;
  source_type: string;
  terms_status: string;
  expires_at: number;
  truncated: boolean;
  receipt: KnowledgeSaveReceipt | null;
}

// ── Evidence ref ──────────────────────────────────────────────────────────────
export interface EvidenceRef {
  ref_id: string;
  /** FIVE, and `"document"` was the missing one for three waves.
   *
   *  `evidence.EvidenceRef.kind` has always had it — Wave 3 added the kind and
   *  the `supplied_doc` LANE together, and this union was not updated. It stayed
   *  inert because every rendering decision in `web/src` routes on `lane`, so a
   *  `document` ref rendered correctly while carrying a kind this interface did
   *  not admit.
   *
   *  Closed 2026-09-01, when `export-answer.ts` became the first module to read a
   *  `.kind` at all and the guard that had been holding the drift open fired.
   *  Parity with the backend is asserted in `tests/test_wiring_invariants.py`
   *  beside the lane one, so it cannot drift again silently. */
  kind: "cell" | "passage" | "record" | "computed" | "document" | "estimate";
  lane: Lane;
  label: string;
  // cell
  coordinate?: string;
  sheet?: string;
  formula?: string;
  named_range?: string;
  // passage
  document?: string;
  section?: string;
  score?: number;
  text?: string;
  // web source provenance
  url?: string;
  canonical_url?: string;
  domain?: string;
  retrieved_at?: string;
  source_type?: string;
  terms_status?: string;
  content_hash?: string;
  /** The permission the quoted text is held under, carried from the corpus chunk:
   *  `"bodye-licensed-internal"`, `"mosart-licensed-internal"`, `"public"`,
   *  `"passipedia-free"`, `"internal"`.
   *
   *  Present on passage refs from 2026-09-07. Optional because every ref minted
   *  before that date has none, and a replayed old turn must still render. */
  licence?: string;
  // record
  dataset?: string;
  record_id?: string;
  // explicitly recorded Brain C project context
  source_owner?: string;
  project_id?: string;
  author?: string;
  valid_from?: string;
  valid_to?: string;
  recorded_at?: string;
  approval_state?: string;
  source_episode?: string;
  // computed
  method?: string;
  inputs?: string[];
  // compliance limit: `evidence.EvidenceRef.limit_source` / `limit_exactness`.
  // `"workbook"` only on a `cell`, `"bodye_constant"` only on a `record`.
  limit_source?: "workbook" | "bodye_constant";
  limit_exactness?: string;
  // any kind
  value?: unknown;
  unit?: string;
  group_id?: string;
  field?: string;
}

// ── Streaming event types (events.py) ─────────────────────────────────────────
export type EventType =
  | "status"
  | "reasoning"
  | "text"
  | "tool_call"
  | "tool_result"
  | "evidence"
  | "error"
  | "done";

export type Stage = "reading" | "thinking" | "working" | "answering";

export interface StatusEvent {
  type: "status";
  stage: Stage;
  detail: string;
}

export interface ReasoningEvent {
  type: "reasoning";
  text: string;
}

export interface TextEvent {
  type: "text";
  text: string;
}

// ── The additive optional fields on tool_call / tool_result ───────────────────
//
// `round`, `t` and `ms` have been on the wire since Wave 0 and were declared by
// no TypeScript type until now, so the client parsed them off every stream and
// discarded them at this boundary. They are the only record of a turn's SHAPE —
// which round a call belonged to, when it ran, how long it took — and once the
// stream is consumed there is nowhere else to read it from.
//
// Every one is optional, and that mirrors the backend rather than being
// defensive padding: `events.py`'s constructors OMIT an unsupplied optional
// field instead of emitting `null` (its own words: an event built without it is
// "byte-identical to the event that shipped before the field existed"). So
// `undefined` here means "this producer did not supply it", never "it was zero".
// Do not tighten any of these to required — an older server, a turn replayed
// from `StoredMessage.tool_calls`, and `narrate.test.ts`'s fixtures all
// legitimately carry none of them.

export interface ToolCallEvent {
  type: "tool_call";
  id: string;
  name: string;
  args: Record<string, unknown>;
  /** The agent loop's own round index, 0-based — `round=round_i` at
   *  brain.py:4474. Pairs a call with the `tool_result` of the same round. */
  round?: number;
  /** When the call was ANNOUNCED (before dispatch), as epoch **seconds**, float.
   *  Measured off the emitter rather than taken from its docstring:
   *  brain.py:4473 is `time.time()`, so this is seconds — `new Date(t)` yields
   *  1970, and a consumer wanting a JS timestamp must use `t * 1000`. */
  t?: number;
}

/** The view a tool's payload belongs in: `events.CardKind` / `CARD_KINDS` in
 *  ai-svc/app/events.py, mirrored here by hand.
 *
 *  THIRTEEN. Verified against the backend, 2026-09-09:
 *  `sorted(events.CARD_KINDS)` → ['cells', 'compliance', 'findings', 'generic',
 *  'graph', 'kpis', 'options', 'passages', 'plan', 'recalc', 'run',
 *  'submission', 'text'].
 *
 *  The newest, `submission`, exists because `cert_review.review_submission` had
 *  begun ORDERING ITS OWN RETURN DICT around this client's 2,000-character
 *  fallback slice — a producer working around a debugging aid.
 *
 *  The three newest — `cells`, `passages`, `findings` — take 7 of the 19 tools
 *  that reached the reader as raw JSON. Their arguments live beside the Literal
 *  in `events.py` and are not repeated here; what matters on this side is that
 *  a kind with no entry in `TOOL_VIEWS` renders nothing, so this union and that
 *  registry move together.
 *
 *  Not the six frozen by the superseded DSH-CORDIS integration plan — that list
 *  is stale on this point. Its `cell` names no tool (`read_cell` is not among the 27 in
 *  `toolkit.EXECUTORS`), and it has no key for `kpi_breakdown` or `read_result`,
 *  both of which have working views today; adopting it verbatim would re-key
 *  those two to `generic` and delete two working views. */
/** The same twelve, as a VALUE.
 *
 *  The union below cannot be iterated at runtime — types are erased — so a test
 *  that wanted to check "every kind has a view" had to type the list again, and
 *  the copy it typed had EIGHT of the twelve. Four kinds sat outside the guard
 *  and a thirteenth would have too.
 *
 *  So the list lives here once, and `CardKind` is derived from it with
 *  `typeof ALL_CARD_KINDS[number]`. Adding a kind to this array adds it to the
 *  type AND to every runtime check in one edit; there is no second place to
 *  forget. `as const` is what makes the derivation a union of literals rather
 *  than `string`.
 */
export const ALL_CARD_KINDS = [
  "kpis",
  "recalc",
  "options",
  "graph",
  "text",
  "compliance",
  "plan",
  "cells",
  "passages",
  "findings",
  "run",
  "submission",
  "web",
  "generic",
] as const;

export type CardKind = (typeof ALL_CARD_KINDS)[number];

export interface ToolResultEvent {
  type: "tool_result";
  id: string;
  name: string;
  ok: boolean;
  summary: string;
  data: unknown;
  evidence: EvidenceRef[];
  error?: string;
  guidance?: string;
  /** The round this result belongs to — the same index as its `ToolCallEvent`. */
  round?: number;
  /** When the call COMPLETED, epoch **seconds** (float): `time.time()` at
   *  brain.py:4691, or :4585 for a refusal. Same unit caveat as
   *  `ToolCallEvent.t` — seconds, not milliseconds. */
  t?: number;
  /** Wall-clock duration of the call in **milliseconds**, float —
   *  `(finished_at - call_started) * 1000.0` at brain.py:4700. Note the unit
   *  differs from `t` directly beside it, which is why both are spelled out.
   *
   *  A near-zero `ms` is a fact, not missing data: it is what separates a call
   *  that RAN and failed from one REFUSED before dispatch, and brain.py:4589
   *  emits it for exactly that reason. Prefer it over subtracting the two `t`s,
   *  since it is measured around the call itself. */
  ms?: number;
  /** The failure's machine name, drawn from `evidence.ERROR_CODES` (18 members,
   *  measured: `len(evidence.ERROR_CODES)` → 18). Emitted only on a failure, and
   *  only when the producer had a classified fact — so three states stay
   *  distinguishable: success (no `code`, no `error`), a classified failure
   *  (`code` present) and an unclassified one (`error` present, `code` absent).
   *
   *  Typed `string`, NOT an 18-member union, for a measured reason: **no
   *  production call site passes `code=` to `events.tool_result` today.** All
   *  four `code=` occurrences in brain.py (:3806, :4595, :4709, :5081) are
   *  `tlog.emit` calls writing the DURABLE `turn_events` row, not the wire
   *  constructor — the parameter is accepted by the emitter and supplied by
   *  nobody. Enumerating a vocabulary that nothing emits would be a second
   *  hand-kept copy with no gate holding it to the first, which is the drift
   *  this file's header warns against. Narrow it when a producer sends it. */
  code?: string;
  /** The view this payload belongs in, declared by the tool that produced it
   *  (`ToolSpec.presentation_meta`), so the client can dispatch on a key the
   *  PRODUCER chose instead of on the tool's NAME — which today is
   *  ToolResultView.tsx's `TOOL_VIEWS`, five entries against 27 tools, a list
   *  somebody has to remember to edit when the 28th tool arrives.
   *
   *  Emitted only on success, and only when it is one of the eleven: `events.py`
   *  DROPS an unrecognised card server-side rather than forwarding it. Absence
   *  therefore means "this tool declares no view" and the client renders
   *  `generic` — which is not a degraded path bolted on for safety but the path
   *  EVERY tool takes today: 0 of the 27 specs declare a `presentation_meta`.
   *
   *  `(string & {})` widens the union to admit any string while keeping the
   *  eleven as editor completions. That is deliberate and must not be "tidied"
   *  to a bare `CardKind`: the frozen contract requires an unrecognised or
   *  malformed card to FALL BACK to `generic` rather than throw, and a type
   *  that cannot represent an unknown value turns that runtime fallback into a
   *  compile error — which is how someone ends up widening it under pressure,
   *  or casting the check away. The type must not contradict the contract it
   *  exists to describe. */
  card?: CardKind | (string & {});
}

export interface EvidenceEvent {
  type: "evidence";
  refs: EvidenceRef[];
}

export interface ErrorEvent {
  type: "error";
  message: string;
  guidance?: string;
}

/** What a turn is WAITING ON, having stopped: `events.ReviewKind` /
 *  `REVIEW_KINDS` in ai-svc/app/events.py, mirrored here by hand.
 *
 *  One member, and the honest reading of that is that exactly one producer is
 *  planned — A4's `exit_plan_mode`, which concludes the turn so the plan can BE
 *  the answer and the next user message the decision. It is a string rather than
 *  an `awaitingReview: boolean` because the second reason to stop and ask
 *  (`confirm_relabel: true` is the one already in the tree) then extends this
 *  field instead of adding a second boolean beside it, at which point both can be
 *  true and nobody has defined what that means.
 *
 *  Verified against the backend: `sorted(events.REVIEW_KINDS)` → ['plan']. */
export type ReviewKind = "plan";

/** Server-rendered material claims. `validated` verifies the claim contract,
 * not the building, the source's scientific accuracy, or certification. */
export interface MaterialClaim {
  claim_id: string;
  authority: "workbook_cached" | "workbook_recalculated" | "derived" |
    "structured_reference" | "source_quotation" | "supplied_input" |
    "recorded_project_statement";
  subject: { key: string; label: string; coordinate?: string; dataset?: string; record_id?: string };
  value?: string;
  unit?: string;
  quote?: string;
  evidence: { ref_id: string; snapshot_hash: string }[];
  context: Record<string, unknown>;
  derivation?: Record<string, unknown>;
  assumptions: string[];
  /** Where a compliance LIMIT came from, from `material_claims._limit_provenance`.
   *  Absent on every claim that is not a limit, and on limits published before
   *  2026-09-30. `bodye_constant` is a Passive House constant the platform applies
   *  because the workbook states no limit: authority `structured_reference`,
   *  exactness `not_from_workbook`. `workbook` is the file's own criteria cell,
   *  with a workbook authority and `criteria_standards`' exactness word. The label
   *  comes from this field, never from `authority` alone (`claimAuthorityLabel`). */
  limit?: { source: "workbook" | "bodye_constant"; exactness: string };
}

export interface PublishedResult {
  version: 1;
  status: "validated" | "partial" | "blocked" | "unverified";
  rendered_text: string;
  claims: MaterialClaim[];
  unresolved: { code: string; index?: number }[];
  limitations: string[];
  content_hash: string;
}

export interface DoneEvent {
  type: "done";
  ledger: EvidenceRef[];
  lanes: Record<string, number>;
  usage: Record<string, unknown>;
  /** Set by the agent loop (never the model) whenever the answer rests on the
   *  uploaded workbook. Empty string for knowledge-only answers. */
  disclaimer: string;
  /** Untrusted JSON at this boundary; narrowed once by publicationView. */
  publication?: unknown;
  /** The review channel: present when the turn ended holding for the reader
   *  rather than concluding, absent otherwise. This is the ONLY field that tells
   *  the two apart — `usage.turn_cut` means a limit ended the turn and
   *  `usage.answer_source` names who wrote the text, and a turn that presented a
   *  plan and stopped on purpose was cut by nothing and its answer was the
   *  model's, so it reads as an ordinary answer in both.
   *
   *  That matters for one concrete affordance. Measured 2026-08-31, "Continue"
   *  is `(turn_cut && answer_source !== "model") || pending_calls > 0 ||
   *  background_tasks > 0` (Conversation.tsx:174 and :383) — and a plan presented
   *  for review is false on all four, which is correct and is precisely why the
   *  ending needs a field of its own. Offering Continue here would invite the
   *  reader to spend a turn re-deciding what the platform stopped to ask them.
   *
   *  `(string & {})` widens the union to admit any string while keeping the
   *  vocabulary as editor completions — deliberate, and the same call
   *  `ToolResultEvent.card` makes for the same reason. The runtime rule is that
   *  an unrecognised kind renders NO review (the backend drops one server-side,
   *  so an unknown value can only reach here from a newer server), and a type
   *  that cannot represent the unknown value turns that runtime fallback into a
   *  compile error — which is how someone ends up casting the check away.
   *
   *  No producer sends it yet: `grep -rn "review=" ai-svc/app/brain.py` is empty,
   *  measured 2026-08-31. The wire and both mirrors land first so A4 has a
   *  contract to write against — the sequence `card` shipped in. */
  review?: ReviewKind | (string & {});
}

/** Per-turn reasoning effort, Harness vocabulary (off | low | high | max).
 *  Sent on POST /ask reasoning_effort; omitted lets the server knob decide. */
export type ReasoningEffort = "off" | "low" | "high" | "max";

export type StreamEvent =
  | StatusEvent
  | ReasoningEvent
  | TextEvent
  | ToolCallEvent
  | ToolResultEvent
  | EvidenceEvent
  | ErrorEvent
  | DoneEvent;

// ── Briefing ──────────────────────────────────────────────────────────────────
export interface KPI {
  kpi: string;
  label: string;
  coordinate: string;
  value: unknown;
  sheet: string;
  unit: string | null;
  /** The workbook's own limit (its column K) when it states one, otherwise the
   *  platform's Passive House Classic constant. Null where neither sets one. */
  limit: number | null;
  /** Which of the two `limit` is (`read_file`, toolkit.py): `"workbook"` or
   *  `"bodye_constant"`, null with no limit. Absent on older backends. */
  limit_source?: "workbook" | "bodye_constant" | null;
  /** `"exact"` for a workbook limit, `"not_from_workbook"` for a constant. */
  limit_exactness?: string | null;
  /** Null when there is no limit, or when the workbook left the cell blank. */
  verdict: "pass" | "fail" | null;
  /** Margin computed by the backend (limit − value, or value − limit for a
   *  ">=" criterion — see _verdict/_margin in toolkit.py). The backend's own
   *  comment is explicit: "the margin is the only arithmetic this payload
   *  trusts", so the client must render this verbatim and never re-derive it.
   *  Absent on older backends; the client falls back to its own derivation. */
  margin?: number | null;
  /** Provenance class of this KPI. Absent today: every briefing KPI is a
   *  direct graph read, i.e. file_graph — which is exactly what the UI shows.
   *  Optional so a backend that can distinguish exact_recalc / derived can
   *  send it without a client contract change. */
  lane?: Lane;
}

export interface BriefingData {
  file: string;
  kpis: KPI[];
  sheets: string[] | null;
  integrity: {
    cycles: number;
    crashed: number;
    unresolved: number;
  };
  graph: {
    cells: number;
    named_ranges: number;
  };
  disclaimer?: string;
}

export interface BriefingResponse {
  data: BriefingData;
  evidence: EvidenceRef[];
}

// ── Cell inspector ─────────────────────────────────────────────────────────────

/** One node of the derivation cone, exactly as `derivation.derive` emits it. */
export interface GraphNode {
  coordinate: string;
  sheet: string;
  cell: string;
  value: unknown;
  formula: string | null;
  label: string | null;
  named_range: string | null;
  taxonomy: string | null;
  depth: number;
  is_input: boolean;
  is_table: boolean;
}

/** Dependency edge. The backend speaks `from`/`to`; React Flow's
 *  `source`/`target` naming is applied at the layout boundary, not here. */
export interface GraphEdge {
  from: string;
  to: string;
}

export interface CellStats {
  node_count: number;
  edge_count: number;
  depth_reached: number;
  input_count: number;
  depth_limit: number;
}

export interface CellData {
  target: string;
  value?: unknown;
  label?: string | null;
  formula?: string | null;
  /** Provenance class of the target cell. Absent today — the inspector derives
   *  it from the response's own evidence refs (the first ref for the target
   *  coordinate carries the real lane). Optional for the same reason as
   *  KPI.lane: a backend that knows better can say so. */
  lane?: Lane;
  /** Pre-rendered, indentation-encoded narration — one line per hop. */
  chain: string[];
  inputs: GraphNode[];
  stats?: CellStats;
  /** What the derivation walk SHED, one entry per layer that lost cells.
   *
   *  A LIST, not a boolean, and the difference was a live defect: this was
   *  declared `boolean?` and read as `{data.truncated && …}`. In JavaScript an
   *  EMPTY ARRAY IS TRUTHY, so the "truncated at depth N" badge fired on every
   *  chain the backend had not truncated at all — and where it HAD, the badge
   *  named a depth from elsewhere and threw away the three numbers
   *  `derivation.py:401` had measured. */
  truncated?: { depth: number; shown: number; total: number; omitted: number }[];
  graph_view?: {
    nodes: GraphNode[];
    edges: GraphEdge[];
  };
}

export interface CellResponse {
  data: CellData;
  evidence: EvidenceRef[];
}

// ── Energy balance (Sankey) ───────────────────────────────────────────────────
export interface EnergyFlowNode {
  key: string;
  label: string;
  value: number;
  unit: string;
  ref_id: string;
  coordinate: string | null;
}

export interface EnergyFlowLink {
  source: string;
  target: string;
  value: number;
}

export interface EnergyBalanceData {
  nodes: EnergyFlowNode[];
  links: EnergyFlowLink[];
  totals: {
    losses: number;
    gains: number;
    usable_gains: number;
    heating_demand: number;
    utilisation_factor: number;
    treated_floor_area: number;
    specific_heating_demand: number | null;
  };
  unit: string;
  basis: string;
}

export interface EnergyBalanceResponse {
  data: EnergyBalanceData;
  evidence: EvidenceRef[];
}

// ── Conversation summaries (ai-svc/app/conversations.py) ────────────────────────
// Moved here (was declared inline in api.ts) so PhppProjectDetail can reference
// it without api.ts importing from itself — types.ts is the one place wire
// shapes live; api.ts re-exports this name so existing call sites are unchanged.
export interface ConversationSummary {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  message_count?: number;
  total_tokens?: number;
  owner?: string;
  /** Present when the row belongs to a phpp_projects project; null/absent for
   *  a loose conversation with no workbook attached. Only phpp_projects.py's
   *  DB column is locked by the contract, not a promise that every listing
   *  route echoes it back — ProjectSidebar.tsx uses it as a fast path and
   *  falls back to GET /phpp-projects/{pid}'s own conversation list whenever
   *  a project's expected threads don't turn up here. */
  project_id?: string | null;
}

// ── Conversation persistence (ai-svc/app/conversations.py) ─────────────────────
// GET /conversations/{cid} returns the conversation plus its stored messages.
// Fixed for test 7 (conversation 787d964f7cff): the backend now persists
// {role, content, reasoning, tool_calls, usage, ledger} per assistant message —
// a reloaded thread's turns carry their tool-call log, ledger and usage dict
// alongside the answer text, not just the text (that used to be true before
// Lote A; this comment is the correction, not a restatement of it).
export interface StoredMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  // main.py persists {name, args} per call (tool_log.append at main.py:1071) —
  // no id, ok, summary, data or evidence, because those live on the
  // tool_result event and main.py never captures tool_result at all. Kept as
  // `unknown[]` rather than a narrower shape: Conversation.tsx's replay path
  // validates each entry defensively before trusting it.
  tool_calls: unknown[];
  reasoning: string;
  tokens: unknown;
  cost_usd: number;
  created_at: number;
  /** The turn's `done` event usage dict ({} if none — an older row, or a turn
   *  whose stream never reached `done`). Drives replayed turnCut / disclaimer
   *  derivation the same way the live "done" handler does — see
   *  Conversation.tsx's reload-restore effect. */
  usage: Record<string, unknown>;
  /** The turn's ledger list ([] under the same conditions as `usage` above). */
  ledger: EvidenceRef[];
  publication?: unknown;
  /** The server withheld a corrupt stored publication instead of replaying it. */
  publication_error?: string;
}

export interface ConversationDetail {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  design_context: Record<string, unknown>;
  message_count: number;
  total_tokens: number;
  total_cost_usd: number;
  messages: StoredMessage[];
  /** The project this thread is grounded on, or absent for a knowledge-only one.
   *
   *  `_row_to_conversation` has always returned it and this type never declared
   *  it, so the client could not tell a thread WITH a workbook from one without —
   *  which is exactly the state the plan switch has to distinguish, because
   *  selecting a thread from the project sidebar sets the conversation id and
   *  nothing else while the server still grounds the turn on the project files. */
  project_id?: string | null;
  /** The durable per-conversation plan-mode record. Absent on an older server. */
  plan_mode?: { active?: boolean; since?: string; source?: string } | null;
  /** The standing plan's own state — a reader returning to a thread has to be
   *  able to see that a plan is waiting on them, not only that the mode is on. */
  plan_status?: string;
}

// ── Jobs ──────────────────────────────────────────────────────────────────────

/** A job as `GET|POST /jobs` shows it. `args` is deliberately not here: the
 *  server drops it because it carries an absolute path on the server's disk and
 *  the workbook's sha256, which is a known-plaintext oracle over a building's
 *  PHPP file. */
export interface JobView {
  id: string;
  name: string;
  status: "queued" | "running" | "done" | "failed" | "cancelled";
  conversation_id: string | null;
  started_at: number | null;
  ended_at: number | null;
  updated_at?: number | null;
  progress?: Record<string, unknown>;
  cancel_requested?: boolean;
  exit_detail: string | null;
}

// ── Graph status ───────────────────────────────────────────────────────────────

/** What the backend's job register says about this workbook's compile.
 *
 * `GET /files/graph-status` has attached this since Wave 4 and nothing read it:
 * `GraphStatus` declared three fields, the server sent four, and there was not
 * one `.compile` access anywhere in `web/src`. The cost of dropping it was not
 * cosmetic — a compile the backend already knew had FAILED was polled for the
 * full ten-minute ceiling and then reported to the user as "did not finish
 * within 600 s. The workbook may be unusually large", which blames the file for
 * something the server had known since the first poll.
 *
 * `queued` and `running` are also different facts, and on this deployment the
 * difference is the whole explanation: the workbook lane is ONE worker, so
 * `queued` means somebody else's workbook is compiling and yours has not
 * started. A progress bar that cannot say that leaves the user watching a
 * spinner for a wait that is not theirs. */
export interface CompileState {
  /** The register's VERDICT, which is not quite the `jobs.status` column.
   *
   *  `stuck` is the one that is not stored: the row still says `running`, and
   *  `jobs_runner.stuck_for` turns a `running` row older than
   *  `settings.JOB_MAX_RUN_S` into this word. Reporting, never killing — a job
   *  body that hangs holds the single workbook lane until the backend restarts,
   *  and a horizon that reaped a merely-slow job would be worse than the hang. */
  status: "absent" | "queued" | "running" | "done" | "failed" | "cancelled" | "stuck";
  job_id: string | null;
  detail: string | null;
  started_at: number | null;
  ended_at: number | null;
  /** Seconds PAST the horizon, present only when `status` is `stuck`. The age
   *  past it rather than the total, because that is the number that decides
   *  anything; the total is `started_at`. */
  stuck_for_s?: number;
}

/** The five steps `phpp_brain._compile_session` actually takes, in order.
 *
 *  MACHINE NAMES, and the wording is this client's. The server sends the name
 *  so a Spanish reader is not shown an English stage because the server picked
 *  the string. The tuple is mirrored from `phpp_brain.COMPILE_STAGES`; a stage
 *  the client does not recognise falls back to the generic "compiling", which
 *  is why this is a union with a `string` escape rather than a closed one. */
export const COMPILE_STAGES = [
  "reading",
  "graph",
  "knowledge",
  "validations",
  "saving",
] as const;

export type CompileStage = (typeof COMPILE_STAGES)[number];

export interface GraphStatus {
  ready: boolean;
  node_count: number | null;
  error?: string;
  compile?: CompileState;
  /** Which step a running compile is on. ABSENT when nothing is compiling —
   *  a queued job has not started, and "reading" would describe work nobody
   *  has begun. Never a percentage: `phpp_brain` cannot honestly produce one. */
  stage?: CompileStage | string;
}

// ── Upload ────────────────────────────────────────────────────────────────────
export interface UploadResult {
  file_id: string;
  original_name: string;
  size_bytes: number;
  mime_type: string;
  /** What `file_processing._preview_xlsx` saw when openpyxl opened the bytes:
   *  `{ type: "spreadsheet", sheets: string[], first_rows: string[][] }`, or a
   *  `warning` when it could not. Up to 20 sheet names and the first 5 rows of
   *  the first sheet. Typed loosely because the shape is the server's and a
   *  `.xls` returns the warning branch instead. */
  preview: Record<string, unknown>;
  preview_text: string;
  macros_warning?: string;
  pii_redactions?: number;
  phpp_graph_status?: string;
  /** Added when phpp_projects.resolve runs on upload (see phpp_projects.py):
   *  the project this workbook belongs to, keyed on the sha256 of its bytes —
   *  a re-upload of the same file always resolves to the SAME project. */
  project_id?: string;
  /** True only the first time this owner's content hash is seen. False means
   *  the upload JOINED an existing project — the UI must say so plainly
   *  (Alvaro, 2026-08-24: a silent join looks like a bug). */
  project_created?: boolean;
}

// ── PHPP projects (ai-svc/app/phpp_projects.py) ─────────────────────────────────
//
// A project groups the workbook(s) a user attached with every conversation
// that reasons over them — NOT the same concept as ai-svc/app/projects.py's
// saved designs (dead, pre-rebuild studio). One workbook fingerprint always
// resolves to the same project for its owner (UNIQUE(owner, fingerprint) in
// the schema), which is what makes re-attaching idempotent instead of
// spawning a duplicate project per upload.

export interface ProjectFileRef {
  file_id: string;
  filename: string;
}

export interface PhppProject {
  id: string;
  name: string;
  files: ProjectFileRef[];
  conversation_count: number;
  created_at: number;
  updated_at: number;
}

/** GET /phpp-projects/{pid} — the project plus the conversations that belong
 *  to it. `conversations` is typed as the full `ConversationSummary[]`
 *  (same shape /conversations returns) per the locked contract's own words:
 *  "the project + files + its conversations". ProjectSidebar.tsx still
 *  treats a shape mismatch defensively (`detail.conversations ?? []`) since
 *  a wire contract can drift, but the type itself makes no looser a promise
 *  than the contract does. */
export interface PhppProjectDetail extends PhppProject {
  conversations: ConversationSummary[];
}

export interface ResolveProjectResult {
  project: PhppProject;
  created: boolean;
}

export interface ChunkedInitResult {
  session_id: string;
  total_chunks: number;
  chunk_size: number;
}
